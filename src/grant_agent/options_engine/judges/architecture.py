"""Fast deterministic architecture comparison, grounded in existing source.

Context keys: repo (source checkout; defaults to this repo), root (observation
workspace; defaults to repo), files (fallback touched paths), session_id (ignore
own board claims), collision_plan, active_leases, receipt_paths (local history),
prototype (opt in), prototype_timeout (seconds, <=60), scratch (receipt folder).
Option artifact: files, mechanism (open vocabulary), prototype {script|procedure}.
Scores in [0,1], higher is better: reuse = covered existing mechanism; blast =
small dependency/contract/live-path surface; failure_safety = mitigations and
scoped outcomes; run_cost = low coordination/process/token cost. Overall is their
mean. These are auditable heuristics, not measured runtime performance. Missing
history lowers confidence only. Every evidence string starts with an existing
path; prose from the option is attributed to this evaluator, never fake history.
Blast = exp(-(.035*files + .075*log1p(dependants) + .055*log1p(contracts)
              + .18*live + .22*restart + .16*global_lock)). No saturation floor.
Contract/source indexes invalidate on file metadata; history remains live.
"""
from __future__ import annotations

from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from ...state_recovery import database_address

REPO = Path(__file__).resolve().parents[4]
FEATURE_AXES = ("mechanism", "blast")
_SELF = "src/grant_agent/options_engine/judges/architecture.py"
_HELPERS = ("execution_ownership.py", "harness_jobs.py", "transition_memory.py",
            "working_memory.py", "task_memory.py", "code_map.py", "project_wall.py")
_LIVE = ("web_backend.py", "web_backend_chat.py", "neyvia_agent.py", "connected_sessions/")
_BATCH_HISTORY = object()


def _read(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _text(path):
    try:
        stat = path.stat()
        return _source(str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return ""


@lru_cache(maxsize=128)
def _source(path, stamp, size):
    return Path(path).read_text(encoding="utf-8", errors="replace")[:400000]


def _cite(repo, path, message, line=None):
    path = Path(path).resolve()
    if not path.is_file():
        return None
    try:
        name = path.relative_to(repo).as_posix()
    except ValueError:
        name = path.as_posix()
    return name + (":" + str(line) if line else "") + " — " + message


def _mechanism(option):
    artifact = option.get("artifact") or {}
    if artifact.get("mechanism"):
        return str(artifact["mechanism"]).lower()[:100]
    text = (str(option.get("text", "")) + " " + str(option.get("title", ""))).lower()
    for pattern, name in ((r"independent.*leas|per.task.*leas", "independent lease"),
                          (r"restart|supervis", "restart/supervise"), (r"\bqueue|serialis|serializ", "queue"),
                          (r"\bleas", "lease"), (r"\block|\bguard", "lock"),
                          (r"\bcach", "cache"), (r"\bevent", "event")):
        if re.search(pattern, text):
            return name
    # Open vocabulary rather than an 'other' bucket.
    return " ".join(re.findall(r"[a-z][a-z0-9_-]+", text)[:3]) or "unspecified"


def _paths(option, context, repo):
    raw = (option.get("artifact") or {}).get("files") or context.get("files") or []
    if not isinstance(raw, list):
        raise ValueError("artifact.files must be a list")
    if not raw:
        raw = re.findall(r"(?:src|web|manuals)/[\w./-]+", str(option.get("text", "")))
    paths = []
    for name in raw[:40]:
        path = (repo / str(name)).resolve()
        if not path.is_relative_to(repo):
            raise ValueError("Touched files must stay in repo")
        paths.append(path.relative_to(repo).as_posix())
    return sorted(set(paths))


@lru_cache(maxsize=16)
def _coverage(repo_string, stamp):
    from ..outcomes import _contract_specs
    # One pass, rather than statting every manual once per helper and option.
    index = {}
    for identity, manual, text in _contract_specs(repo_string, stamp):
        for name in re.findall(r'(?:src|web)/[\w./-]+|grant_agent\.[\w.]+', text):
            index.setdefault(name, {})[identity] = manual
            if name.startswith('grant_agent.'):
                index.setdefault('.'.join(name.split('.')[:2]), {})[identity] = manual
    return index


def _contracts(index, files):
    return {identity: manual for name in files
            for key in (name, 'grant_agent.' + Path(name).stem)
            for identity, manual in index.get(key, {}).items()}


def _weight(line):
    """Decision weight, stable within each category; all inputs remain cited."""
    message = line.split(' — ', 1)[-1]
    if message.startswith('hard blocker:'):
        return 0
    if message.startswith(('choice ', 'prototype ')) or (message.startswith('recorded failure/') and 'mechanism unspecified' not in message):
        return 1
    if message.startswith('mechanism:') or 'sharded mutation guards' in message:
        return 2
    if message.startswith('active work-board'):
        return 3
    if message.startswith(('existing helper:', 'covers reused helper:')):
        return 4
    if message.startswith(('in change radius:', 'git ', 'episode ', 'recorded failure/')):
        return 5
    return 6


@lru_cache(maxsize=64)
def _observation_database(root_string):
    import hashlib
    from ..outcomes import git
    root = Path(root_string)
    if not any((folder / '.git').exists() for folder in (root, *root.parents)):
        return None
    common = git(root, 'rev-parse', '--git-common-dir', timeout=.08)
    if not common:
        return None
    identity = hashlib.sha256(str((root / common).resolve()).encode()).hexdigest()
    return Path.home() / '.neyvia/task-memory' / (identity + '.sqlite3')


def _git_observations(repo, files):
    from ..outcomes import git
    log = git(repo, 'log', '-12', '--format=%h%x09%s', '--name-only', '--', *files, timeout=.12) if files else ''
    records = []
    for line in log.splitlines():
        if '\t' in line:
            records.append((line, []))
        elif line.strip() and records:
            records[-1][1].append(line.strip())
    return records


def _history(repo, root, files, mechanism, context):
    """Only existing observations; scoped failures are not inferred from filenames."""
    evidence, failed, worked, count = [], 0, 0, 0
    index = root / ".neyvia/options-engine/outcomes.json"
    observations = {r.get('optionsId'): (r, index) for r in (_read(index, {}) or {}).get('rows', [])}
    try:
        from ...laya_ledger import rows
        ledger = root / '.neyvia/laya/decisions.jsonl'
        for row in rows(root, limit=200):
            if row.get('task') == 'options.outcome':
                observations[row.get('optionsId')] = ({**row, 'status': row.get('decision')}, ledger)
    except Exception:
        pass
    for row, source in observations.values():
        if not set(files).intersection(row.get("files", [])):
            continue
        if row.get("mechanism") != mechanism or row.get("status") not in {"failed", "worked"}:
            continue
        count += 1
        failed += row["status"] == "failed"
        worked += row["status"] == "worked"
        evidence.append(_cite(repo, source, "choice " + str(row.get("optionsId")) + " " + row["status"] + "; " + mechanism))
    # Transition/working records carry their own paths. Never read protected runbooks.
    folders = (root / ".neyvia/transitions", root / ".agent_control/working_memory")
    candidates = []
    for folder in folders:
        if folder.is_dir():
            candidates.extend(list(folder.glob("*.json"))[:12])
    candidates += [root / ".neyvia/efficiency/transitions.json"]
    receipt_folder = root / ".agent_control/options/receipts"
    if receipt_folder.is_dir():
        candidates += list(receipt_folder.glob("*.json"))[:12]
    # Known receipt names only: never crawl releases, credentials or runbooks.
    control = root / '.agent_control'
    if control.is_dir():
        from itertools import islice
        for folder in islice(control.iterdir(), 40):
            if folder.is_dir() and re.search(r'turn|proof|failure|incident', folder.name, re.I):
                for filename in ('final-receipt.json', 'failure.json', 'outcomes.json'):
                    if (folder / filename).is_file():
                        candidates.append(folder / filename)
    for name in context.get("receipt_paths", [])[:20]:
        path = Path(name).resolve()
        if any(word in path.name.lower() for word in ("credential", "password", "runbook", ".env")):
            continue
        if path.is_file() and path.suffix == ".json":
            candidates.append(path)
    for path in candidates:
        if not path.is_file():
            continue
        value = _read(path, {})
        rows = value if isinstance(value, list) else value.get("rows", [value]) if isinstance(value, dict) else []
        for row in rows[:80]:
            if isinstance(row, dict) and row.get('mechanism') and row['mechanism'] != mechanism:
                continue
            text = json.dumps(row).lower()
            if any(f.lower() in text for f in files) and any(w in text for w in ("failed", "failure", '"ok": false')):
                count += 1
                failed += int(row.get('mechanism') == mechanism and row.get('outcome', row.get('status')) == 'failed') if isinstance(row, dict) else 0
                evidence.append(_cite(repo, path, "recorded failure/decision mentioning the touched files" + ('; ' + mechanism if isinstance(row, dict) and row.get('mechanism') == mechanism else ' (mechanism unspecified)')))
    try:
        # database_path() can run two 15-second git commands for a new root.
        # Resolve the identical identity through our bounded read-only git helper.
        database = _observation_database(str(root))
        if database and database.is_file() and files:
            with sqlite3.connect(database_address(database), uri=True, timeout=.02) as db:
                from ...task_memory import kept_here
                stays = kept_here(db)
                rows = db.execute("SELECT e.id,e.outcome,e.summary FROM episodes e JOIN episode_files f ON f.episode_id=e.id WHERE f.path IN (" + ",".join("?" for _ in files) + ") AND e.outcome='failed' LIMIT 12", files).fetchall()
                rows = [r for r in rows if r[0] not in stays]
            count += len(rows)
            evidence += [_cite(repo, database, "episode " + r[0] + " failed: " + str(r[2])[:130]) for r in rows]
    except Exception:
        pass  # Scratch roots need no task-memory database.
    if files:
        records = context.get(_BATCH_HISTORY)
        if records is None:
            records = _git_observations(repo, files)
        failures = [(line, sorted(set(files).intersection(paths))[0]) for line, paths in records
                    if set(files).intersection(paths) and re.search(r"\b(revert|fix|hang|deadlock)\b", line, re.I)]
        count += len(failures)
        for line, path in failures[:4]:
            evidence.append(_cite(repo, repo / path, "git " + line))
    return list(filter(None, evidence)), failed, worked, count


def _prototype(option, context, repo):
    spec = (option.get("artifact") or {}).get("prototype") or {}
    if not context.get("prototype") or not spec:
        return None
    import sys
    scratch = Path(context.get("scratch") or root_scratch(context)).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    if spec.get("script"):
        script = (repo / str(spec["script"])).resolve()
        if not script.is_relative_to(repo) or not script.is_file() or script.suffix != ".py":
            raise ValueError("Prototype must name an existing repo Python script")
        source = _text(script)
        if "47881" in source or "run_web_backend" in source:
            raise ValueError("Prototype cannot touch the live listener; use scratch port 48297")
        command = [sys.executable, "-B", str(script)]
    elif spec.get("procedure"):
        # Existing manual runner, no shell interpolation.
        parts = str(spec['procedure']).split('/')
        if len(parts) != 3:
            raise ValueError('Prototype procedure must be manual/chapter/procedure')
        source = ('import json,sys; from grant_agent.native_tools import NativeToolRegistry; '
                  'r=NativeToolRegistry(sys.argv[1]).call("neyvia.manual.run",json.loads(sys.argv[2])); '
                  'print(json.dumps(r)); sys.exit(0 if r.get("ok") is True else 1)')
        command = [sys.executable, '-B', '-P', '-c', source, str(scratch),
                   json.dumps(dict(zip(('id', 'chapter', 'procedure'), parts)))]
    else:
        raise ValueError("Prototype needs script or procedure")
    receipt = scratch / ("prototype-" + str(time.time_ns()) + ".json")
    import os
    env = {**os.environ, "FLUXIO_WEB_BACKEND_PORT": "48297", "FLUXIO_WORKSPACE_ROOT": str(scratch)}
    try:
        result = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=max(.01, min(60., float(context.get("prototype_timeout", 60)))),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        value = {"passed": result.returncode == 0, "exitCode": result.returncode,
                 "stdout": result.stdout[-3000:], "stderr": result.stderr[-1000:]}
    except subprocess.TimeoutExpired:
        value = {"passed": False, "reason": "prototype timed out"}
    receipt.write_text(json.dumps(value), encoding="utf-8")
    return {**value, "receipt": str(receipt)}


def root_scratch(context):
    return Path(context.get("root", REPO)) / ".neyvia/options-engine/prototypes"


def judge(option: dict, context: dict) -> dict:
    started = time.perf_counter()
    evidence = []
    try:
        if not isinstance(option, dict) or not isinstance(context, dict):
            raise ValueError("option and context must be objects")
        if not isinstance(option.get("text"), str) or not option["text"].strip():
            raise ValueError("option.text must describe an approach")
        if not isinstance(option.get("artifact", {}), dict):
            raise ValueError("artifact must be an object")
        repo = Path(context.get("repo", REPO)).resolve()
        root = Path(context.get("root", repo)).resolve()
        mechanism = _mechanism(option)
        files = _paths(option, context, repo)
        text = option["text"].lower()
        cite = lambda path, message, line=None: _cite(repo, path, message, line)
        sources = [(repo / name, _text(repo / name)) for name in files]
        sources += [(repo / "src/grant_agent" / name, _text(repo / "src/grant_agent" / name)) for name in _HELPERS]
        terms = re.findall(r"[a-z_]{3,}", mechanism)
        if "lease" in mechanism:
            terms += ["ExecutionOwnership", "long_lived"]
        if "lock" in mechanism:
            terms += ["_exclusive_job_lock", "locked"]
        matches = []
        for path, source in sources:
            for number, line in enumerate(source.splitlines(), 1):
                if any(t.lower() in line.lower() for t in terms) and re.search(r"\b(def|class)\b", line):
                    matches.append((path, number, line.strip()[:140]))
                    break
        stamp = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in sorted((repo / "manuals").glob("*.manual.json")))
        coverage = _coverage(str(repo), stamp)
        covered = [p for p, _, _ in matches if _contracts(coverage, [p.relative_to(repo).as_posix()])]
        reuse = .85 if covered else .65 if matches else .25
        for path, number, symbol in matches[:3]:
            evidence.append(cite(path, "existing helper: " + symbol, number))
        for path in covered[:1]:
            for identity, manual in list(_contracts(coverage, [path.relative_to(repo).as_posix()]).items())[:2]:
                evidence.append(cite(repo / manual, "covers reused helper: " + identity))
        # The production API queues/caches its expensive map build; never scan it
        # synchronously in a chat turn. Its freshness is explicitly surfaced.
        map_status, dependents = "unavailable", set()
        try:
            from ...neyvia_impact import impact_enrichment
            mapped = impact_enrichment(files, repo=repo)
            map_status = mapped.get("freshness", mapped.get("status", "unavailable"))
            for row in mapped.get("files", []):
                dependents.update(row.get("dependents", []))
            evidence.append(cite(repo / "src/grant_agent/neyvia_impact.py", "impact map " + map_status + "; " + str(len(dependents)) + " observed dependants"))
        except Exception:
            pass
        # Direct import neighbours provide deterministic cold-start evidence.
        stems = {Path(f).stem for f in files}
        for path, source in sources:
            if any(re.search(r"(?:from|import).*\b" + re.escape(stem) + r"\b", source) for stem in stems):
                dependents.add(path.relative_to(repo).as_posix())
        contracts = _contracts(coverage, files)
        for identity, manual in list(contracts.items())[:3]:
            evidence.append(cite(repo / manual, "in change radius: " + identity))
        live = [f for f in set(files) | dependents if any(p in f for p in _LIVE)]
        restart = bool(re.search(r"restart|supervis", mechanism))
        global_lock = bool(re.search(r"global|whole.turn|entire turn", text)) and "lock" in mechanism
        if global_lock and any('HARNESS_JOB_LOCK_GUARD_SHARDS' in source for _, source in sources):
            reuse = max(.1, reuse - .25)
            evidence.append(cite(repo / 'src/grant_agent/harness_jobs.py', 'sharded mutation guards do not isolate unrelated tasks when held for an entire turn'))
        blast = math.exp(-(.035 * len(files) + .075 * math.log1p(len(dependents)) + .055 * math.log1p(len(contracts)) + .18 * bool(live) + .22 * restart + .16 * global_lock))
        if 'queue' in mechanism:
            for path, source in sources:
                for marker, finding in (
                    ('Atomically claim a queued job', 'Queued jobs already have an atomic claim before worker spawning; a shared start queue adds serial waiting'),
                    ('A queued acquire may finish after cancellation', 'Start queues must preserve cleanup when ownership arrives after cancellation'),
                    ('"state": "queued", "startedAt"', 'The session broker already records queued starts; adding a shared queue changes which chats wait')):
                    if marker in source:
                        number = source[:source.index(marker)].count('\n') + 1
                        evidence.append(cite(path, 'mechanism: ' + finding, number))
        if restart:
            evidence.append(cite(repo / 'src/grant_agent/execution_ownership.py', 'mechanism: Replacing a worker requires recovering its per-task ownership'))
            if any('web_backend.py' in f for f in files):
                evidence.append(cite(repo / 'src/grant_agent/web_backend.py', 'mechanism: Restarting this listener interrupts live chat handling'))
        if not files:
            blast = min(blast, .5)  # Unknown touched files cannot imply tiny blast.
        for name in files[:2]:
            evidence.append(cite(repo / name, "proposed change; " + str(len(contracts)) + " covering contracts; " + str(len(live)) + " observed live-service paths"))
        collision = []
        try:
            from ...neyvia_awareness import board_list, board_path
            claims = board_list(root, {"files": files})["claims"] if files else []
            collision = [r for r in claims if not r.get("stale") and not (context.get("session_id") and r.get("chat") == context["session_id"])]
            if collision:
                evidence.append(cite(board_path(root), "active work-board collision: " + ", ".join(str(r.get("id")) for r in collision)))
        except Exception:
            pass
        history, failed, worked, count = _history(repo, root, files, mechanism, context)
        evidence += history
        mitigations = len(set(re.findall(r"\b(timeout|bounded|rollback|recover|heartbeat|isolat|independent|atomic|crash)\w*", text)))
        failure_modes = len(set(re.findall(r"\b(hang|deadlock|starv|crash|fail|stuck|lost|collision)\w*", text)))
        safety = max(.02, min(.98, .5 + min(.22, .045 * mitigations) - .15 * global_lock - .12 * restart - .18 * min(3, failed) + .09 * min(3, worked)))
        tokens = bool(re.search(r"\b(model call|tokens|llm)\b", text))
        queue = "queue" in mechanism
        run_cost = max(.05, .95 - .25 * global_lock - .25 * queue - .5 * restart - .2 * tokens)
        evidence.append(cite(Path(__file__), "heuristic costs: " + mechanism + "; " + str(mitigations) + " stated safeguards, " + str(failure_modes) + " stated failure modes; extra process/restart=" + str(restart)))
        if failure_modes:
            evidence.append(cite(Path(__file__), "option states: " + option["text"][:220]))
        active = context.get("active_leases")
        if active is None:
            active = any('"status": "running"' in _text(p) or '"status":"running"' in _text(p)
                         for p in list((root / ".agent_control/execution_ownership").glob("*.json"))[:100])
        blocker = bool(restart and active or collision and not context.get("collision_plan"))
        if blocker:
            evidence.append(cite(Path(__file__), "hard blocker: live restart with active leases" if restart and active else "hard blocker: active file claim needs a collision plan"))
        prototype = _prototype(option, context, repo)
        if prototype:
            evidence.append(cite(Path(prototype["receipt"]), "prototype passed=True" if prototype['passed'] else "hard blocker: prototype failed"))
            blocker |= not prototype["passed"]
        scores = {"reuse": reuse, "blast": blast, "failure_safety": safety, "run_cost": run_cost}
        scores["overall"] = sum(scores.values()) / 4
        data_level = ("rich history" if count >= 10 else "some history") + " (" + str(count) + " records)" if count else "repo map only"
        return {"scores": {k: round(float(v), 4) for k, v in scores.items()}, "passed": not blocker,
                "evidence": sorted(dict.fromkeys(filter(None, evidence)), key=_weight), "dataLevel": data_level,
                "historyCount": count, "confidence": .45 if not count else min(.9, .55 + .02 * count),
                "mechanism": mechanism, "features": {"mechanism": mechanism, "blast": "small" if blast >= .7 else "medium" if blast >= .4 else "large"},
                "files": files, "domain": "architecture", "mapFreshness": map_status,
                "gain": "Builds on covered helpers" if covered else "Keeps coordination local" if not restart and not queue else "Centralises recovery" if restart else "Orders competing starts",
                "cost": "Restarts interrupt active work" if restart else "One slow start can hold the queue" if queue else "Unrelated turns can share a guard" if global_lock else "Needs scoped failure and recovery checks",
                "prototype": prototype, "elapsedMs": round((time.perf_counter() - started) * 1000, 2)}
    except Exception as exc:
        return {"scores": {k: 0. for k in ("reuse", "blast", "failure_safety", "run_cost", "overall")},
                "passed": False, "evidence": [str(Path(__file__).resolve()) + " — " + type(exc).__name__ + ": " + str(exc)[:240]],
                "dataLevel": "repo map only", "gain": "Needs a valid approach", "cost": "Could not judge this input"}


def judge_many(options, context=None):
    context = context or {}
    if not isinstance(options, list):
        options = [options]
    if isinstance(context, dict):
        repo = Path(context.get('repo', REPO)).resolve()
        files = set()
        for option in options[:12]:
            try:
                files.update(_paths(option, context, repo))
            except (AttributeError, TypeError, ValueError):
                pass  # Malformed options still go through judge's failure result.
        context = {**context, _BATCH_HISTORY: _git_observations(repo, sorted(files))}
    results = [{"id": str(o.get("id", i)) if isinstance(o, dict) else str(i), **judge(o, context)} for i, o in enumerate(options[:12])]
    candidates = []
    for result in results:
        lines = []
        for line in result['evidence']:
            if _weight(line) >= 6:
                continue
            path, _, message = line.partition(' — ')
            if message.startswith('existing helper:'):
                message = 'An existing coordination helper can be reused'
            elif message.startswith('recorded failure/decision'):
                message = 'A recorded failure involved these files' + ('; the approach was not recorded' if 'mechanism unspecified' in message else ' and this approach')
            else:
                message = message.removeprefix('mechanism: ').replace('hard blocker: ', 'Blocked: ', 1)
            lines.append(path + ' — ' + message)
        candidates.append(list(dict.fromkeys(lines)))
    shared = set.intersection(*(set(lines) for lines in candidates)) if len(results) > 1 else set()
    for result, lines in zip(results, candidates):
        result['highlights'] = [line for line in lines if line not in shared][:3]
    remaining, fronts = list(range(len(results))), []
    axes = ("reuse", "blast", "failure_safety", "run_cost")
    while remaining:
        front = [i for i in remaining if not any(
            (results[j]["passed"] and not results[i]["passed"]) or
            (results[j]["passed"] == results[i]["passed"] and all(results[j]["scores"][k] >= results[i]["scores"][k] for k in axes)
             and any(results[j]["scores"][k] > results[i]["scores"][k] for k in axes))
            for j in remaining if j != i)]
        front.sort(key=lambda i: (-results[i]["scores"]["overall"], results[i]["id"]))
        fronts.append([results[i]["id"] for i in front])
        remaining = [i for i in remaining if i not in front]
    count = max((r.get("historyCount", 0) for r in results), default=0)
    return {"results": results, "pareto": fronts, "ranking": [identity for front in fronts for identity in front],
            "dataLevel": ("rich history" if count >= 10 else "some history") + " (" + str(count) + " records)" if count else "repo map only",
            "engine": "architecture", "historyCount": count}


try:
    from . import register
    register("architecture", judge, feature_axes=FEATURE_AXES)
except Exception:
    pass


def _comparison_checks(root, check, context):
    """Round-one CL witnesses for ordering, contrast, radius and a fresh process."""
    import sys
    files = ['src/grant_agent/harness_jobs.py', 'src/grant_agent/execution_ownership.py']
    options = [
        {'id': 'lock', 'text': 'Global lock around entire turn; a stuck turn hangs unrelated chats',
         'artifact': {'files': files, 'mechanism': 'lock'}},
        {'id': 'queue', 'text': 'Queue turn starts with bounded timeout and cancellation recovery',
         'artifact': {'files': files + ['src/grant_agent/connected_sessions/broker.py'], 'mechanism': 'queue'}},
        {'id': 'restart', 'text': 'Restart the worker and live listener for crash recovery',
         'artifact': {'files': files + ['src/grant_agent/web_backend.py'], 'mechanism': 'restart/supervise'}}]
    compared = judge_many(options, {**context, 'active_leases': True})
    rows = compared['results']
    from ...neyvia_awareness import claim, release, board_path
    board_root = root / 'board-fixture'
    claimed = claim(board_root, {'agent': 'fixture-other', 'chat': 'fixture-other',
                                'files': files, 'intent': 'Check collision evidence ordering'})
    try:
        collision = judge(options[0], {**context, 'root': str(board_root)})
        board_cited = any(line.startswith(board_path(board_root).as_posix()) and 'active work-board collision:' in line for line in collision['evidence'])
    finally:
        release(board_root, {'id': claimed['claim']['id']})
    check(all(r['evidence'] == sorted(r['evidence'], key=_weight) for r in rows)
          and any('sharded mutation guards' in s for s in rows[0]['evidence'][:3])
          and 'hard blocker:' in rows[2]['evidence'][0]
          and not collision['passed'] and board_cited, 'evidence-order')
    common = set.intersection(*(set(r['evidence']) for r in rows))
    identical = judge_many([options[0], {**options[0], 'id': 'same-approach'}], context)
    check(all(0 < len(r['highlights']) <= 3 and not common.intersection(r['highlights']) for r in rows)
          and len({tuple(r['highlights']) for r in rows}) == 3
          and all(not r['highlights'] for r in identical['results']), 'highlights-differ')
    check(len({r['scores']['blast'] for r in rows}) == 3 and all(.05 < r['scores']['blast'] < 1 for r in rows), 'blast-range')
    empty_root = root / 'fresh-process-empty'
    empty_root.mkdir()
    source = '''import json,time,sys
start=time.perf_counter()
from grant_agent.options_engine.judges.architecture import judge_many
options,context=json.loads(sys.argv[1])
times=[]
for _ in range(2):
    result=judge_many(options,context); times.append((time.perf_counter()-start)*1000); start=time.perf_counter()
print(json.dumps({'coldMs':times[0],'warmMs':times[1],'passed':all(r['passed'] for r in result['results'])}))
'''
    measured = subprocess.run([sys.executable, '-B', '-P', '-c', source, json.dumps([options, {**context, 'root': str(empty_root)}])],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    timing = json.loads(measured.stdout)
    check(measured.returncode == 0 and timing['passed'] and timing['coldMs'] < 1350 and timing['warmMs'] < 1000, 'cold-warm-bound')
    return {'comparison': compared, 'freshProcess': timing}


def _enrichment_checks(root, check):
    import sys
    import threading
    from unittest.mock import patch
    from ... import better_options
    from ...proofs_better_options import sample, fenced
    from ..outcomes import read_json
    from ...harness_jobs import _exclusive_job_lock
    measured = {'engine': 'architecture', 'results': [{'id': 'practical', 'highlights': ['late proof']}], 'dataLevel': 'repo map only'}
    snapshots = []
    for picked in (False, True):
        packet, _ = better_options.prepare("Let's plan a guard for our late jobs", root=root, plan=True, proposer_allowed=False)
        value, release, ended = sample(packet['id']), threading.Event(), threading.Event()
        def blocked(*args, **kwargs):
            release.wait(8)
            return measured
        original_save = better_options._save_late_engine
        def saved(*args):
            try:
                return original_save(*args)
            finally:
                ended.set()
        with patch.object(sys.modules[__name__], 'judge_many', side_effect=blocked), patch.object(better_options, '_save_late_engine', side_effect=saved):
            try:
                finished = better_options.finish(fenced(value), packet, root=root)
                path = better_options._path(root, packet['id'])
                with _exclusive_job_lock(path):
                    before = read_json(path)
                    before['concurrentNote'] = 'preserve this newer field'
                    if picked:
                        before['choice'] = 'practical'
                    better_options.atomic_write_json(path, before)
                release.set()
                check(ended.wait(3), 'late-worker-finished' + ('-picked' if picked else ''))
                after = read_json(path)
                snapshots.append({'picked': picked, 'before': before, 'after': after})
                check(after == before if picked else
                      after['engine'] == measured and {k: v for k, v in after.items() if k != 'engine'} == {k: v for k, v in before.items() if k != 'engine'},
                      'late-choice-preserved' if picked else 'late-engine-only')
                check(better_options.displayed(fenced(value), root) == value, 'late-card-matches' + ('-picked' if picked else ''))
            finally:
                release.set()
    # No third worker when both slots are occupied; always restore the cap.
    slots = better_options._ENGINE_SLOTS
    held = [slots.acquire(timeout=3), slots.acquire(timeout=3)]
    try:
        check(all(held) and better_options._enrich(value, packet, root)['engine'] == 'judge busy', 'slot-cap')
    finally:
        for acquired in held:
            if acquired:
                slots.release()
    release, entered = threading.Event(), threading.Event()
    def warm(*args, **kwargs):
        entered.set()
        release.wait(3)
    with patch.object(sys.modules[__name__], 'judge', side_effect=warm), patch.object(better_options, '_WARM_AT', 0):
        try:
            start = time.perf_counter()
            better_options._warm_judge('A proposal to warm the judge', root)
            elapsed = time.perf_counter() - start
            check(elapsed < .1 and entered.wait(1), 'warm-background')
        finally:
            release.set()
    return snapshots


def self_check(scratch):
    """Executable CL contract witnesses, using disposable files and real ledger IO."""
    import copy
    import hashlib
    import threading
    from unittest.mock import patch
    from ... import better_options, laya_ledger
    from ...transition_memory import atomic_json
    from .. import outcomes
    root = Path(scratch) / ('architecture-' + str(time.time_ns()))
    root.mkdir(parents=True)
    checks = []
    def observe(**kwargs):
        deadline = time.monotonic() + 90
        while True:
            value = outcomes.follow_up(root, **kwargs)
            if not value.get('deferred'):
                return value
            if time.monotonic() > deadline:
                raise TimeoutError('Scratch drive did not complete the outcome write within 90 seconds')
            time.sleep(.05)
    def check(condition, name):
        if not condition:
            raise AssertionError('options.architecture.' + name)
        checks.append({'contract': 'options.architecture.' + name, 'ok': True})
    option = {'id': 'lease', 'domain': 'architecture', 'lens': 'reuse',
              'text': 'Independent per-task leases with bounded heartbeat and crash recovery',
              'artifact': {'files': ['src/grant_agent/execution_ownership.py'], 'mechanism': 'independent lease'}}
    context = {'root': str(root), 'repo': str(REPO)}
    cold = judge(option, context)
    check(cold['passed'] and set(cold['scores']) == {'reuse', 'blast', 'failure_safety', 'run_cost', 'overall'}
          and all(type(v) is float and 0 <= v <= 1 for v in cold['scores'].values()), 'interface')
    check(cold['passed'] and bool(cold['dataLevel']), 'cold-start')
    def exists(line):
        name = line.split(' — ', 1)[0]
        name = re.sub(r':\d+$', '', name)
        path = Path(name)
        return (path if path.is_absolute() else REPO / path).is_file()
    check(bool(cold['evidence']) and all(exists(line) for line in cold['evidence']), 'evidence-paths')
    bad = [None, [], '', {}, {'text': 42}, {'text': 'x', 'artifact': []}, {'text': 'x', 'artifact': {'files': ['../escape']}}]
    check(all(judge(o, context)['passed'] is False for o in bad) and not judge(option, None)['passed'], 'bad-input')
    atomic_json(outcomes._index(root), {'rows': [{'optionsId': 'failure', 'status': 'failed',
        'mechanism': 'independent lease', 'files': option['artifact']['files']}]})
    failure = judge(option, context)
    check(failure['scores']['failure_safety'] < cold['scores']['failure_safety'] and 'some history' in failure['dataLevel'], 'history')
    atomic_json(outcomes._index(root), {'rows': []})
    fixture = root / 'changed.txt'
    fixture.write_text('before', encoding='utf-8')
    picked = outcomes.record_pick(root, 'proof-pick', 'practical', session_id='own-turn',
        selected={'title': 'Independent leases'}, files=['changed.txt'], judged={'mechanism': 'independent lease'})
    check(picked['ok'] and any(r['task'] == 'options.pick' and r['optionsId'] == 'proof-pick' for r in laya_ledger.rows(root)), 'pick-ledger')
    state = outcomes.read_json(outcomes._index(root))
    state['rows'][0]['contracts'] = {'fixture.survives': 'disposable contract'}
    atomic_json(outcomes._index(root), state)
    fixture.write_text('after', encoding='utf-8')
    folder = root / '.neyvia/options-engine/receipts'
    folder.mkdir(parents=True)
    receipt = folder / 'proof.json'
    fresh = time.time() + 1
    atomic_json(receipt, {'fileHashes': outcomes.hashes(root, ['changed.txt']), 'verifiedAt': fresh,
                         'checks': [{'contract': 'fixture.survives', 'ok': True}]})
    worked = observe(now=fresh + 40)
    check(any(r['status'] == 'worked' for r in worked['outcomes']), 'outcome-worked')
    fixture.write_text('before', encoding='utf-8')
    failed = observe(now=fresh + 41)
    check(any(r['status'] == 'failed' for r in failed['outcomes']), 'outcome-failed')
    outcomes.record_pick(root, 'unknown-pick', 'original', files=['unknown.txt'])
    unknown = observe(now=time.time() + 40)
    check(any(r['status'] == 'unknown' for r in unknown['outcomes']) and
          {'worked', 'failed', 'unknown'} <= {r['decision'] for r in laya_ledger.rows(root) if r['task'] == 'options.outcome'}, 'outcome-ledger')
    check(max(worked['elapsedMs'], failed['elapsedMs'], unknown['elapsedMs']) < 300, 'followup-budget')
    # Prove content equality, not mere presence of the engine key.
    from ...proofs_better_options import sample, fenced
    packet, _ = better_options.prepare("Let's plan a guard for our jobs", root=root, session_id='preview', plan=True)
    value = sample(packet['id'])
    authored = copy.deepcopy(value)
    result = better_options.finish(fenced(value), packet, root=root)
    saved = outcomes.read_json(better_options._path(root, packet['id']))
    check(saved['options'] == authored and 'engine' not in saved['options'] and
          isinstance(saved.get('engine'), dict) and better_options.displayed(fenced(value), root) == authored, 'card-enrichment')
    from ...connected_sessions.api import handle_connected_command
    from types import SimpleNamespace
    with patch('grant_agent.connected_sessions.broker.broker_for', return_value=SimpleNamespace(session_cwd=lambda sid: str(root))):
        restored = handle_connected_command(SimpleNamespace(root=root), 'connected_session_options_command',
                                            {'id': 'preview', 'optionsId': value['id']})
    check(restored['options'] == authored and restored['engine'] == saved['engine'], 'card-restoration')
    # An actually blocked worker, not a fabricated timeout return value.
    release = threading.Event()
    timeout_packet, _ = better_options.prepare("Let's plan a guard for our other jobs", root=root, session_id='timeout', plan=True)
    timeout_value = sample(timeout_packet['id'])
    try:
        # Architecture uses judge_many; hold that actual path to test deadline.
        import sys
        enrichment_times = []
        original_enrich = better_options._enrich
        def measured_enrich(*args, **kwargs):
            before = time.perf_counter()
            answer = original_enrich(*args, **kwargs)
            enrichment_times.append(time.perf_counter() - before)
            return answer
        with patch.object(sys.modules[__name__], 'judge_many', side_effect=lambda *a, **kw: (release.wait(3), {})[1]), patch.object(better_options, '_enrich', side_effect=measured_enrich):
            finished = better_options.finish(fenced(timeout_value), timeout_packet, root=root)
        elapsed = enrichment_times[0]
        timed = finished['optionsGate']['engine']
        check(timed['engine'] == 'judge timeout' and elapsed < 1.5, 'card-timeout')
    finally:
        release.set()
    check(better_options.displayed(fenced(timeout_value), root) == timeout_value, 'timeout-card-visible')
    rejected = judge({**option, 'text': 'Restart the live listener', 'artifact': {'mechanism': 'restart/supervise'}}, {**context, 'active_leases': True})
    check(not rejected['passed'], 'active-lease-blocker')
    comparison = _comparison_checks(root, check, context)
    late = _enrichment_checks(root, check)
    rows = laya_ledger.rows(root)
    return {'ok': True, 'contracts': [r['contract'] for r in checks], 'checks': checks,
            'cold': cold, 'afterFailure': failure, 'ledgerRows': rows,
            'roundOne': comparison, 'lateEnrichment': late,
            'followupMs': [worked['elapsedMs'], failed['elapsedMs'], unknown['elapsedMs']], 'root': str(root)}
