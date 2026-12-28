"""Normal-use observations in LAYA's ledger; missing proof remains unknown.

The small index is an observation cache, never execution authority. Receipt checks
must name the files' current SHA256 values, be fresh, and cover every contract.
Automatic follow-up is a daemon (one per workspace per ten minutes); the evaluator
also has a 250 ms wall budget. No model, user labels, or service is required.
"""
from __future__ import annotations

import fnmatch
import hashlib
from itertools import islice
import os
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
import subprocess
import threading
import time

from ..state_recovery import database_address, read_saved

REPO = Path(__file__).resolve().parents[3]
SETTLE_SECONDS = 30
_AUTO = {}
_GUARD = threading.Lock()
_FOLLOWUPS = {}


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def git(root, *args, timeout=.08):
    try:
        from ..git_look import run
        result = run(root, *args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return result.stdout.rstrip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def hashes(root, files):
    root = Path(root).resolve()
    result = {}
    for name in (files or [])[:80]:
        path = (root / str(name)).resolve()
        if not path.is_relative_to(root):
            continue
        # Source files, not large media or credentials.
        if ".agent_control" in path.parts or path.name.startswith(".env"):
            continue
        result[path.relative_to(root).as_posix()] = (
            hashlib.sha256(path.read_bytes()).hexdigest()
            if path.is_file() and path.stat().st_size <= 2_000_000 else None)
    return result


@lru_cache(maxsize=8)
def _contract_specs(repo_string, stamp):
    repo = Path(repo_string)
    result = []
    for path in sorted((repo / "manuals").glob("*.manual.json")):
        value = read_json(path, {})
        for contract in value.get("proofs", {}).get("contracts", []):
            result.append((contract["id"], path.relative_to(repo).as_posix(),
                           json.dumps([contract.get("checkedAt"), contract.get("impact")]).replace("\\\\", "/")))
    return result


def covering_contracts(repo, files):
    needles = {str(p).replace("\\", "/") for p in files}
    needles |= {"grant_agent." + Path(p).stem for p in files if str(p).endswith(".py")}
    repo = Path(repo)
    stamp = max((p.stat().st_mtime_ns for p in (repo / "manuals").glob("*.manual.json")), default=0)
    return {identity: path for identity, path, text in _contract_specs(str(repo), stamp)
            if any(needle in text for needle in needles)}


def _index(root):
    return Path(root) / ".neyvia/options-engine/outcomes.json"


def _saved(root):
    """What is added to: a damaged one is kept as a copy, and one that is refused raises, so nothing is written over it."""
    return read_saved(_index(root), root, "How your earlier choices between ideas turned out could not be read, so that list starts again.",
                      instead={"rows": []}, whole=lambda saved: isinstance(saved.get("rows"), list)) or {"rows": []}


def _mechanism(selected, judged):
    return str((judged or {}).get("mechanism") or (selected or {}).get("mechanism") or
               ((selected or {}).get("artifact") or {}).get("mechanism") or "unspecified")


def record_pick(root, options_id, choice, *, session_id="", selected=None, files=None, judged=None):
    """Keep the task-memory choice even if any optional engine/ledger path fails."""
    from .. import laya_ledger
    from ..transition_memory import atomic_json
    from ..harness_jobs import _exclusive_job_lock
    root = Path(root).resolve()
    selected, judged = selected or {}, judged or {}
    files = files or judged.get("files") or selected.get("files") or []
    before = hashes(root, files)
    dirty = git(root, "status", "--porcelain", "--untracked-files=no")
    dirty_names = [line[3:] for line in dirty.splitlines() if len(line) > 3]
    domain = judged.get("domain", selected.get("domain", "architecture"))
    row = {"id": str(options_id), "optionsId": str(options_id), "choice": choice,
           "selected": selected, "sessionId": session_id, "root": str(root),
           "domain": domain, "mechanism": _mechanism(selected, judged),
           "receiptRoot": str(judged.get('receiptRoot') or root),
           "files": list(before), "beforeHashes": before, "pickedAt": time.time(),
           "head": git(root, "rev-parse", "HEAD"), "status": "pending",
           "dataLevel": judged.get("dataLevel", "repo map only"),
           "contracts": covering_contracts(REPO, before), "evidence": []}
    row['dirtyBaseline'] = hashes(root, dirty_names)
    path = _index(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _exclusive_job_lock(path, timeout_seconds=.03):
        state = _saved(root)
        existing = next((r for r in state["rows"] if r["id"] == row["id"]), None)
        if existing:
            return {"ok": True, "row": existing, "duplicate": True}
        row["ledger"] = laya_ledger.record(root, task="options.pick", path="options.card",
            decision=choice + ": " + str(selected.get("title", choice)), outcome="deterministic",
            optionsId=str(options_id), sessionId=session_id, domain=domain,
            mechanism=row["mechanism"], files=row["files"], dataLevel=row["dataLevel"])
        state["rows"] = (state["rows"] + [row])[-200:]
        atomic_json(path, state)
    engine = "core missing"
    try:
        from .core import pick
        # Sibling API: card identity may not be a core proposal identity.
        import inspect
        option_id = selected.get('engineOptionId', choice)
        try:
            from .core import sync_picks
            synced = sync_picks(root)
            linked = next((r for r in synced.get('learned', []) if r.get('event', {}).get('id') == str(options_id)), None)
            if linked:
                option_id = linked['optionId']
        except ImportError:
            pass
        kwargs = {"root": root, "options_id": str(options_id), "choice": choice,
                  "option_id": option_id, "session_id": session_id, "selected": selected,
                  "files": row["files"], "judged": judged}
        params = inspect.signature(pick).parameters
        engine = pick(**{k: v for k, v in kwargs.items() if k in params})
    except Exception as exc:
        engine = "core missing" if isinstance(exc, ImportError) else "core unavailable: " + str(exc)[:200]
    try:
        from ..taste_memory import harvest_options
        harvest_options(root)
    except (OSError, ValueError, TypeError):
        pass  # The durable explicit pick above wins even if its taste cache is unavailable.
    return {"ok": True, "row": row, "engine": engine}


def _receipts(root):
    # No recursive crawl of releases or credentials on the chat path.
    paths = []
    for folder in (root / ".neyvia/options-engine/receipts", root / ".agent_control/options/receipts",
                   root / '.agent_control/proofs', root / '.neyvia/manual-runs'):
        if folder.is_dir():
            with os.scandir(folder) as entries:
                matches = (folder / e.name for e in entries if fnmatch.fnmatch(e.name, "*.json"))
                paths.extend(islice(matches, 80))
            if folder.name == 'proofs':
                paths.extend(islice(folder.glob('*/execution.json'), 40))
    return sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)[:80]


def _evaluate(root, row, now, receipts, deadline):
    database = Path(row.get('receiptRoot') or root) / '.agent_control/connected_chats.sqlite3'
    if database.is_file() and row.get('sessionId'):
        try:
            from ..project_privacy import plain_tables, time_limit
            # The row, and with it this place, can come with a downloaded project.
            with sqlite3.connect(database_address(database), uri=True, timeout=.01) as db, time_limit(db, .2):
                runs = db.execute('SELECT data FROM connected_session_runs WHERE session_key=? AND updated>=? ORDER BY updated DESC LIMIT 3',
                                  (row['sessionId'], row['pickedAt'])).fetchall() if plain_tables(db, 'connected_session_runs') else []
            for (encoded,) in runs:
                data = json.loads(encoded)
                names = [item.get('path') for item in data.get('outputs', []) if isinstance(item, dict) and item.get('path')]
                names += [item.get('path') for item in (data.get('impact') or {}).get('files', []) if item.get('path')]
                if names:
                    row['files'] = list(hashes(root, names))
                    row['fileDiscovery'] = str(database) + ': own turn outputs/impact'
                    break
        except (OSError, ValueError, sqlite3.Error, TypeError):
            pass
    # Turn receipts win over repository-wide dirty files (other sessions may edit).
    for path in receipts:
        value = read_json(path, {})
        if (value.get("sessionId") == row.get("sessionId") and row.get("sessionId")
                and float(value.get("verifiedAt", 0)) >= row["pickedAt"]):
            changed = value.get("changedFiles", [])
            if changed:
                row["files"] = list(hashes(root, changed))
    if not row["files"] and time.monotonic() < deadline:
        names = git(root, "log", "--since=@" + str(int(row["pickedAt"])), "--format=", "--name-only")
        # No attribution from a shared dirty tree: the pick baseline must be known.
        if names:
            row["files"] = list(hashes(root, names.splitlines()))
        else:
            dirty = git(root, "status", "--porcelain", "--untracked-files=no")
            names = [line[3:] for line in dirty.splitlines() if len(line) > 3]
            observed = hashes(root, names)
            row['files'] = [p for p, h in observed.items() if h != row.get('dirtyBaseline', {}).get(p)]
            row["discovery"] = "Git fallback since pick; concurrent edits cannot be attributed with certainty"
    current = hashes(root, row["files"])
    if not current:
        return "unknown", [str(_index(root)) + ": changed files not yet attributable"], current
    previous = row.get("observedHashes", {})
    missing = [p for p, h in {**row.get("beforeHashes", {}), **previous}.items() if h and p in current and current[p] is None]
    if missing:
        return "failed", [str(root / p) + ": recorded source removed" for p in missing], current
    log = ""
    if time.monotonic() < deadline:
        log = git(root, "log", "-12", "--format=%h%x09%s", "--since=@" + str(int(row["pickedAt"])), "--", *row["files"])
    evidence = []
    if any("revert" in line.lower() for line in log.splitlines()):
        return "failed", [str(root / row["files"][0]) + ": git " + log[:600]], current
    if previous and previous != row.get("beforeHashes") and current == row.get("beforeHashes"):
        return "failed", [str(_index(root)) + ": observed change returned to pre-pick hashes"], current
    if sum("fix" in line.lower() for line in log.splitlines()) > 1:
        evidence.append(str(root / row["files"][0]) + ": repeated fixes: " + log[:600])
    contracts = row.get("contracts") or covering_contracts(REPO, current)
    row["contracts"] = contracts
    observations = {}
    for path in receipts:
        if time.monotonic() >= deadline:
            break
        value = read_json(path, {})
        bound = value.get('fileHashes') or value.get('sourceBindings')
        if not bound and value.get('sourceStable') is True:
            bound = {name: item.get('sha256') for name, item in value.get('files', {}).items() if isinstance(item, dict)}
        checked_at = value.get('verifiedAt', value.get('finishedAt', 0))
        if (isinstance(bound, dict) and all(bound.get(p) == h for p, h in current.items())
                and isinstance(checked_at, (int, float)) and checked_at < row['pickedAt']):
            historical = [str(c.get('contract', c.get('id', ''))) for c in value.get('checks', []) if isinstance(c, dict)]
            evidence.append(str(path) + ': historical checks predate pick: ' + ', '.join(historical))
        if (not isinstance(bound, dict) or not all(current.values())
                or any(bound.get(p) != h for p, h in current.items())
                or not isinstance(checked_at, (int, float)) or checked_at < row["pickedAt"]):
            continue
        checks = list(value.get('checks', []))
        if value.get('sourceStable') is True:
            checks += [{'contract': c, 'ok': value.get('ok') is True} for c in value.get('contracts', []) if isinstance(c, str)]
        for check in checks:
            if not isinstance(check, dict):
                continue
            identity = check.get("contract", check.get("id"))
            if identity in contracts and identity not in observations:
                observations[identity] = check.get("ok", check.get("passed"))
                evidence.append(str(path) + ": " + str(identity) + " = " + str(observations[identity]))
    if any(v is False for v in observations.values()):
        return "failed", evidence, current
    if contracts and all(observations.get(c) is True for c in contracts):
        return "worked", evidence, current
    return "unknown", evidence + [str(_index(root)) + ": no complete fresh proof for current files"], current


def _follow_up(root, *, now=None, limit=20):
    """Bounded evaluator; unknown rows are revisited, never silently promoted."""
    from .. import laya_ledger
    from ..harness_jobs import _exclusive_job_lock
    from ..transition_memory import atomic_json
    started = time.monotonic()
    root = Path(root).resolve()
    now = time.time() if now is None else float(now)
    path = _index(root)
    # Recover a pick if a process exited while its optional daemon was writing.
    # The task-memory/host choice is already durable; never infer a new choice.
    known = {r.get('optionsId') for r in read_json(path, {'rows': []}).get('rows', [])}
    for packet_path in list((root / '.agent_control/options').glob('*.json'))[-40:]:
        packet = read_json(packet_path, {})
        choice, value = packet.get('choice'), packet.get('options')
        if not choice or not value or packet.get('id') in known:
            continue
        selected = value.get('original') if choice == 'original' else next((a for a in value.get('alternatives', []) if a.get('id') == choice), {})
        engine = packet.get('engine') or {}
        judged = next((r for r in engine.get('results', []) if r.get('id') == choice), {})
        record_pick(root, packet['id'], choice, session_id=packet.get('sessionId', ''), selected=selected,
                    files=judged.get('files'), judged={**judged, 'dataLevel': engine.get('dataLevel', 'repo map only'),
                                                     'receiptRoot': packet.get('receiptRoot', str(root))})
        if time.monotonic() - started >= .23:
            break
    if not path.is_file():
        return {"ok": True, "outcomes": [], "pending": 0, "elapsedMs": 0}
    updated = []
    try:
        with _exclusive_job_lock(path, timeout_seconds=.01):
            state = _saved(root)
            receipts = _receipts(root)
            # IO itself may stall; the public wrapper remains bounded while this
            # worker finishes a single observation and saves its receipt.
            deadline = time.monotonic() + .23
            candidates = [r for r in state["rows"] if now - r["pickedAt"] >= SETTLE_SECONDS]
            candidates.sort(key=lambda r: r.get("checkedAt", 0))
            for row in candidates[:max(0, min(int(limit), 20))]:
                if time.monotonic() >= deadline:
                    break
                status, evidence, current = _evaluate(root, row, now, receipts, deadline)
                changed = row["status"] != status or row.get("observedHashes") != current or row.get('evidence') != evidence
                row.update(status=status, evidence=evidence, checkedAt=now, observedHashes=current)
                if changed:
                    row["outcomeLedger"] = laya_ledger.record(root, task="options.outcome", path="options.card",
                        decision=status, outcome="deterministic", optionsId=row["optionsId"],
                        domain=row["domain"], mechanism=row["mechanism"], files=row["files"],
                        dataLevel=row["dataLevel"], evidence=evidence)
                    updated.append(dict(row))
            atomic_json(path, state)
        return {"ok": True, "outcomes": updated,
                "pending": sum(r["status"] in {"pending", "unknown"} for r in state["rows"]),
                "elapsedMs": round((time.monotonic() - started) * 1000, 2)}
    except Exception as exc:
        return {"ok": False, "outcomes": updated, "error": str(exc)[:250],
                "elapsedMs": round((time.monotonic() - started) * 1000, 2)}


def follow_up(root, *, now=None, limit=20):
    """Return within 280 ms even when the filesystem stalls in flush/replace.

    One bounded worker per root retains the real observation; a later call reads
    its completed result. Deferred is never represented as a successful outcome.
    """
    started = time.monotonic()
    key = str(Path(root).resolve())
    with _GUARD:
        job = _FOLLOWUPS.get(key)
        if job is None:
            job = {'done': threading.Event(), 'result': None}
            _FOLLOWUPS[key] = job
            def run():
                try:
                    job['result'] = _follow_up(root, now=now, limit=limit)
                except Exception as exc:
                    job['result'] = {'ok': False, 'error': str(exc)[:240], 'outcomes': []}
                finally:
                    job['done'].set()
            threading.Thread(target=run, daemon=True, name='options-outcome-observer').start()
    if not job['done'].wait(.26):
        return {'ok': True, 'deferred': True, 'outcomes': [], 'reason': 'Observation still pending; no outcome inferred',
                'elapsedMs': round((time.monotonic() - started) * 1000, 2)}
    with _GUARD:
        if _FOLLOWUPS.get(key) is job:
            _FOLLOWUPS.pop(key)
    result = job['result']
    return {**result, 'evaluationMs': result.get('elapsedMs'),
            'elapsedMs': round((time.monotonic() - started) * 1000, 2)}


def schedule_follow_up(root):
    key = str(Path(root).resolve())
    with _GUARD:
        if time.monotonic() - _AUTO.get(key, -1e9) < 600:
            return
        _AUTO[key] = time.monotonic()
    threading.Thread(target=follow_up, args=(root,), daemon=True, name="options-outcomes").start()
