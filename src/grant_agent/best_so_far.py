"""Immutable runtime versions, fact-first comparison and bounded delivery.

No absence of a finding counts as a passed brief check. Callers supply observed
passes as findings with ``passed=True`` and ``check`` equal to the brief check/ID.
Silenced and unusual findings never block. Ties use recording order.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .state_recovery import database_address, in_order


THIN_DAYS = 7                  # a run quiet for this long has its beaten versions stored smaller (thin)
PACK_MIN_BYTES = 8 * 1024      # a smaller file takes the same room on the disk either way
_SMALL_ALREADY = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".mov", ".mp3", ".ogg", ".flac", ".zip", ".gz", ".7z",
                  ".docx", ".pptx", ".xlsx", ".woff2"}
_REBUILT = {"node_modules", "__pycache__", ".npm-cache", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache",
            ".turbo", ".parcel-cache"}


def runtime_root() -> Path:
    from .ui_command_bus import state_root
    default = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Neyvia/state"
               if os.name == "nt" else Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "neyvia")
    return state_root(default)


def store_in(root) -> Path:
    """Where the versions of one state folder are. A state folder that is also a source checkout (Neyvia started from its
    source) keeps them with its other private data, never among the source files. Versions that are already in either place
    stay the ones that are read, whichever way Neyvia was started since."""
    root = Path(root)
    beside, private = root / "intent-versions", root / ".agent_control" / "intent-versions"
    for kept in (beside, private):
        if (kept / "versions.sqlite3").is_file():
            return kept
    repo = Path(__file__).resolve().parents[2]
    source = root.is_relative_to(repo) or (root / "src/grant_agent/best_so_far.py").is_file()
    return private if source else beside


def folder() -> Path:
    path = store_in(runtime_root())
    path.mkdir(parents=True, exist_ok=True)
    return path


@in_order(lambda store=None: ((store or folder()) / "versions.sqlite3", runtime_root()),
          "The record of earlier versions of agents' work was damaged. What could still be read is kept, and the files themselves are untouched.")
@contextmanager
def database(store=None):
    db = sqlite3.connect((store or folder()) / "versions.sqlite3", timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS versions(id TEXT PRIMARY KEY, run TEXT NOT NULL, data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS intent_versions_run ON versions(run);
            CREATE TABLE IF NOT EXISTS artifact_index(sha256 TEXT PRIMARY KEY, path TEXT NOT NULL);
        """)
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _run(db, run_id):
    row = db.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
    return json.loads(row[0]) if row else {"id": run_id, "started": time.time(), "best": None,
        "versions": [], "brief": {}, "roundBudget": 8, "timeBudget": 1200, "pauses": [], "deliveries": []}


def _save(db, run):
    db.execute("INSERT INTO runs VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
               (run["id"], json.dumps(run, ensure_ascii=False)))


def configure(run_id, *, brief=None, session_id=None, round_budget=None, time_budget=None):
    if brief is None and session_id:
        try:
            from .intent_brief import load
            brief = load(session_id)
        except ImportError:
            pass
    with database() as db:
        run = _run(db, run_id)
        if brief is not None:
            if brief != run["brief"]:
                run["comparisons"] = {}
                run["best"] = run["versions"][0] if run["versions"] else None
            run["brief"] = brief
        if session_id:
            run["sessionId"] = session_id
        for key, value in (("roundBudget", round_budget), ("timeBudget", time_budget)):
            if value is not None:
                if value <= 0:
                    raise ValueError(key + " must be positive")
                run[key] = value
        _save(db, run)
    return run


def run_state(run_id):
    with database() as db:
        return _run(db, run_id)


def active_findings(findings, brief):
    on_purpose = set(brief.get("onPurpose") or [])
    return [f for f in findings if not f.get("silenced") and f.get("check") not in on_purpose]


def facts(findings, brief):
    active = active_findings(findings, brief)
    broken = [f for f in active if f.get("kind") == "broken" and f.get("passed") is not True]
    passed = []
    for item in brief.get("done") or []:
        names = {item.get("id"), item.get("check")} - {None, ""}
        # Contradictory observations fail closed, even when another row says pass.
        if (any(f.get("check") in names and f.get("passed") is True for f in findings)
                and not any(f.get("check") in names for f in broken)):
            passed.append(item["id"])
    return {"brokenCount": len(broken), "passed": passed, "passedCount": len(passed),
            "doneCount": len(brief.get("done") or []), "findings": findings}


FAILED_CHECKS = frozenset({"failed-run", "edit-failed", "shell", "acceptance", "task-result"})


def rank(version, brief):
    """Keep gaps visible for the next check, without rewarding a round for checking less.

    The completion gate reports both observed failures and missing evidence as
    broken. Only the former and explicit passes are evidence for selection.
    """
    findings = version["findings"]
    active = active_findings(findings, brief)
    broken = {f["check"] for f in active if f["kind"] == "broken" and f.get("passed") is not True}
    failed = bool(broken & FAILED_CHECKS)
    # Outside a brief a named, observed pass still distinguishes a working
    # version from one where that check stopped passing. Count it only once.
    passes = (facts(findings, brief)["passedCount"] if brief.get("done") else
              len({f["check"] for f in active if f.get("passed") is True} - broken))
    return not failed, passes


def credential_like(path) -> bool:
    """True for a file whose place or name says it may hold a secret; such a file is never copied into history.

    The rule is by name only, so it also covers source code such as ``auth.py``: callers that snapshot a turn's
    changed files leave these out (and say so) instead of failing the turn (18 Nov, robot24)."""
    path = Path(path).expanduser().resolve()
    return bool(any(part.casefold() in {"secrets", "vault", ".ssh", ".gnupg"} for part in path.parts) or
                path.name.lower().startswith(".env") or path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"} or
                re.search(r"credential|password|api[_-]?key|secret|licen[cs]e[_-]?key|(?:^|[_.-])(?:auth|oauth|tokens?)(?:[_.-]|$)", path.name, re.I))


def _safe_artifact(path):
    path = Path(path).expanduser().resolve()
    if credential_like(path):
        raise ValueError("Cannot snapshot credential material")
    if not path.is_file():
        raise ValueError("An artifact must be an existing file: " + str(path))
    return path


def rebuildable(path) -> bool:
    """True for a file a package manager or a compiler makes again; keeping every round of those is what fills a disk."""
    return bool(_REBUILT.intersection(part.lower() for part in Path(path).parts))


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _link_snapshot(root, previous, dest, digest):
    """Only share immutable copies inside this store. Never link to the editable source."""
    if not previous:
        return False
    try:
        path = Path(previous)
        relative = path.relative_to(root)
        if (len(relative.parts) != 3 or not re.fullmatch("[0-9a-f]{64}", relative.parts[0])
                or not re.fullmatch("[0-9a-f]{32}", relative.parts[1])
                or path.resolve(strict=True) != path or not path.is_file()
                or path.stat().st_mode & 0o222 or _digest(path) != digest):
            return False
        os.link(path, dest)
        return True
    except (OSError, ValueError):
        return False  # missing history, unsupported filesystem, or the NTFS link limit


def record(run_id, artifact_paths: list[str], findings: list[dict], note: str = "", *, verification=False):
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id is required")
    if any(f.get("kind") not in {"broken", "unusual"} for f in findings):
        raise ValueError("Every finding must declare kind: broken or unusual")
    if any(not isinstance(f.get("check"), str) or not f["check"] for f in findings):
        raise ValueError("Every finding must name its observed check")
    findings = [{"where": "", "value": "not recorded", "limit": None, "medium": "screen", "at": None, **f} for f in findings]
    run = run_state(run_id)
    if not run["brief"]:
        try:
            from .intent_brief import load
            from .chat_work import CALLER_CHAT
            session_id = run.get("sessionId") or CALLER_CHAT.get() or run_id
            brief = load(session_id)
            if brief is not None:
                configure(run_id, brief=brief, session_id=session_id)
        except ImportError:
            pass
    paths = [_safe_artifact(p) for p in artifact_paths]
    version_id = uuid.uuid4().hex
    root = folder()
    target = root / hashlib.sha256(run_id.encode()).hexdigest() / version_id
    target.mkdir(parents=True)
    artifacts = []
    # Do not hold the writer lock while reading media. The index is a hint, never a proof.
    indexed = {}
    with closing(sqlite3.connect(root / "versions.sqlite3", timeout=30, isolation_level=None)) as reader:
        for i, source in enumerate(paths):
            dest = target / (str(i) + "-" + source.name)
            digest = _digest(source)
            prior = indexed.get(digest)
            if not prior:
                row = reader.execute("SELECT path FROM artifact_index WHERE sha256=?", (digest,)).fetchone()
                prior = row[0] if row else None
            if not _link_snapshot(root, prior, dest, digest):
                shutil.copyfile(source, dest)
                dest.chmod(0o444)
                digest = _digest(dest)  # source may have changed since the lookup
            indexed[digest] = str(dest)
            artifacts.append({"source": str(source), "path": str(dest), "sha256": digest,
                              "role": "payload" if source.parent == root and source.name.endswith("-payload.json") else "artifact"})
    with database() as db:
        run = _run(db, run_id)
        value = {"version": version_id, "at": datetime.now(timezone.utc).isoformat(), "verification": verification,
                 "artifacts": artifacts, "note": str(note), **facts(findings, run["brief"])}
        db.execute("INSERT INTO versions VALUES (?,?,?)", (version_id, run_id, json.dumps(value, ensure_ascii=False)))
        db.executemany("INSERT OR REPLACE INTO artifact_index VALUES (?,?)", indexed.items())
        run["versions"].append(version_id)
        if run["best"] is None:
            run["best"] = version_id
        _save(db, run)
    return version_id


def _delete_kept(path):
    """Delete one saved copy. It is read-only, and clearing that would clear it on every version sharing the bytes."""
    if os.name != "nt":
        return os.unlink(path)
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x00010000, 7, None, 3, 0x00200000, None)  # DELETE; a link itself, not its target
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = wintypes.DWORD(0x1 | 0x2 | 0x10)  # delete, at once, read-only or not (FileDispositionInfoEx)
        if not kernel.SetFileInformationByHandle(handle, 21, ctypes.byref(flags), 4):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def beaten(store, *, now=None, days=THIN_DAYS):
    """(run id, record) of every version that is not its run's best, was never delivered and is not the newest, in a
    run that has been quiet for ``days``. Only reads."""
    quiet = datetime.fromtimestamp((time.time() if now is None else now) - days * 86400, timezone.utc).isoformat()
    with closing(sqlite3.connect(database_address(store / "versions.sqlite3"), uri=True, timeout=30)) as db:
        for (text,) in db.execute("SELECT data FROM runs").fetchall():
            run = json.loads(text)
            kept = {run["best"], *run["versions"][-1:], *(delivery["version"] for delivery in run["deliveries"])}
            # A previous handover may still point the person to this alternative.
            kept.update(delivery.get("best") for delivery in run["deliveries"])
            kept.update(delivery.get("latestVersion") for delivery in run["deliveries"])
            old = [version_id for version_id in run["versions"] if version_id not in kept]
            if old and _version(db, run["id"], run["versions"][-1])["at"] < quiet:
                for version_id in old:
                    yield run["id"], _version(db, run["id"], version_id)


def thin(store, *, remove=False, now=None, days=THIN_DAYS, dry=False):
    """Make beaten versions (``beaten``) take less. By itself this deletes only files a package manager or a compiler
    makes again and lets Windows store the rest compressed: an earlier page or game can exist nowhere else. With
    ``remove``, because the person asked, their own files go too. The record of what was found always stays, and the
    best, delivered and newest versions are never touched. Yields {kind: (count, bytes given back, bytes held)} per
    version; ``dry`` only counts."""
    store = Path(store).resolve()
    if not (store / "versions.sqlite3").is_file():
        return
    from .state_retention import pack
    stamp = datetime.now(timezone.utc).isoformat()
    for run_id, entry in list(beaten(store, now=now, days=days)):
        if entry.get("tidied") == "removed" or entry.get("tidied") and not remove:
            continue
        found, gone, left = {}, [], 0

        def add(kind, count, size, holds):
            old = found.get(kind, (0, 0, 0))
            found[kind] = (old[0] + count, old[1] + size, old[2] + holds)
        if remove:
            add("beaten-version", 1, 0, 0)
        for artifact in entry["artifacts"]:
            path = Path(artifact["path"])
            if artifact.get("removedAt") or path.parent.parent.parent != store:
                continue  # gone already, or not a copy of this store
            try:
                info = path.lstat()
                freed = info.st_size if info.st_nlink == 1 else 0
                again = rebuildable(artifact["source"])
                if again or remove:
                    if not dry:
                        _delete_kept(path)
                        gone.append(artifact)
                    add("rebuilt-file" if again else "beaten-version", int(again), freed, info.st_size)
                elif info.st_size >= PACK_MIN_BYTES and path.suffix.lower() not in _SMALL_ALREADY:
                    add("packed-version", 1, 0 if dry else pack(str(path)) or 0, info.st_size)
            except FileNotFoundError:
                gone.append(artifact)
            except OSError:
                left += 1  # open in another program: the next sweep takes it
        if not dry:
            for artifact in gone:
                artifact["removedAt"] = stamp
            if not left:
                entry["tidied"] = "removed" if remove else "packed"
            with database(store) as db:
                db.execute("UPDATE versions SET data=? WHERE id=?", (json.dumps(entry, ensure_ascii=False), entry["version"]))
                db.executemany("DELETE FROM artifact_index WHERE path=?", [(artifact["path"],) for artifact in gone])
            try:
                (store / hashlib.sha256(run_id.encode()).hexdigest() / entry["version"]).rmdir()
            except OSError:
                pass  # it still holds files
        if found:
            yield found


def _version(db, run_id, version_id):
    row = db.execute("SELECT data FROM versions WHERE id=? AND run=?", (version_id, run_id)).fetchone()
    if not row:
        raise ValueError("Unknown version for this run")
    return json.loads(row[0])


def version(run_id, version_id):
    with database() as db:
        return _version(db, run_id, version_id)


def kind_of(brief, findings=(), artifacts=()):
    if brief.get("kind"):
        return brief["kind"]
    media = {f.get("medium") for f in findings}
    for medium, kind in (("video", "video"), ("sound", "sound"), ("model3d", "3D"), ("image", "image"), ("screen", "interface")):
        if medium in media:
            return kind
    for artifact in artifacts:
        suffix = Path(artifact["path"]).suffix.lower()
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".svg"}:
            return "image"
        if suffix in {".wav", ".mp3", ".ogg", ".flac"}:
            return "sound"
        if suffix in {".mp4", ".webm", ".mov"}:
            return "video"
    return "writing"


def _selection(db, run_id):
    """Invalidate the old ranking cache once. Historical pairs and deliveries are receipts."""
    run = _run(db, run_id)
    if run.get("comparisonPolicy") != "newest":
        if run["versions"]:
            run["best"] = run["versions"][0]
            run["comparisons"] = {}
        run["comparisonPolicy"] = "newest"
        _save(db, run)
    return run


def best(run_id):
    with database() as db:
        run = _selection(db, run_id)
    for version_id in run["versions"][1:]:
        if version_id not in run.get("comparisons", {}):
            compare(run_id, version_id)
    return run_state(run_id)["best"]


def compare(run_id, new_version_id):
    with database() as db:
        run = _selection(db, run_id)
        new = _version(db, run_id, new_version_id)
        old = _version(db, run_id, run["best"])
        prior = run.get("comparisons", {}).get(new_version_id)
        if prior and prior["winner"] == run["best"]:
            return prior
        # Recompute against the current brief if it changed since recording.
        old.update(facts(old["findings"], run["brief"]))
        new.update(facts(new["findings"], run["brief"]))
        a, b = rank(old, run["brief"]), rank(new, run["brief"])
        winner = max((old["version"], new["version"]), key=run["versions"].index)
        by, why = "tie", "Facts tie. Keep the newest version."
        if a != b:
            winner, by = (new["version"] if b > a else old["version"]), "facts"
            why = ("An observed operation failed in the other round." if a[0] != b[0]
                   else "More of the requested checks passed.")
        # A verification pass is not a creative contest. Never ask a model to
        # rejudge legacy versions (which predate the verification flag) either.
        elif (old["version"] != new["version"] and old["brokenCount"] == new["brokenCount"]
              and old.get("verification") is False and new.get("verification") is False):
            try:
                from . import taste_judge_pair
                kind = kind_of(run["brief"], new["findings"], new["artifacts"])
                if taste_judge_pair.proven(kind):
                    from .chat_sharing import held_back_for
                    brief = run["brief"]
                    # A run that was never bound to a chat is judged by the chat that asks now.
                    chat = {"session_id": str(run["sessionId"])} if run.get("sessionId") else None
                    if held_back_for(runtime_root(), "openai", chat):
                        brief = {**(brief or {}), "judgementPoint": False}  # learned picks still compare; no model is asked
                    judgement = taste_judge_pair.judge(old, new, brief)
                    if judgement.get("better") in {"a", "b"}:
                        winner = new["version"] if judgement["better"] == "b" else old["version"]
                        by, why = "taste", str(judgement.get("why") or "Proven pair preference.")
            except Exception:  # Optional taste cannot erase a fact tie or break delivery.
                pass
        result = {"winner": winner, "by": by, "why": why}
        run["best"] = winner
        run.setdefault("comparisons", {})[new_version_id] = result
        run.setdefault("pairs", []).append({"a": old["version"], "b": new["version"], **result,
                                           "at": datetime.now(timezone.utc).isoformat()})
        _save(db, run)
    return result


def history(run_id):
    best(run_id)
    with database() as db:
        run = _run(db, run_id)
        rows = [_version(db, run_id, v) for v in run["versions"]]
    return [{"version": v["version"], "at": v["at"],
             "brokenCount": facts(v["findings"], run["brief"])["brokenCount"], "isBest": v["version"] == run["best"]}
            for v in rows]


def plateau(run):
    """Choosing newer bytes on a tie doesn't buy another round of work."""
    if len(run["versions"]) < 3:
        return False
    for version_id in run["versions"][-2:]:
        decision = run.get("comparisons", {}).get(version_id)
        if not decision or (decision["winner"] == version_id and decision["by"] != "tie"):
            return False
    return True


def stop_rule(run_id, *, elapsed=None, exhausted=False):
    best(run_id)
    run = run_state(run_id)
    rows = history(run_id)
    chosen = version(run_id, run["best"]) if run["best"] else None
    measured = facts(chosen["findings"], run["brief"]) if chosen else {}
    reason = ""
    if chosen and measured["doneCount"] > 0 and measured["passedCount"] == measured["doneCount"] and not measured["brokenCount"]:
        reason = "Every brief item passed and there are no broken findings."
    elif plateau(run):
        reason = "Two rounds in a row did not improve the best version."
    elif exhausted or len(rows) >= run["roundBudget"]:
        reason = "The round budget is spent."
    elif (time.time() - run["started"] if elapsed is None else elapsed) >= run["timeBudget"]:
        reason = "The time budget is spent."
    return {"stop": bool(reason), "version": run["best"], "why": reason}


def deliver(run_id, reason="", *, on_disk=None):
    """Record the handover of the best version. ``on_disk``: the version a chat's folder holds when the turn ends; it is
    what the person has, better or not, so it is recorded as handed over next to the best one."""
    decision = stop_rule(run_id)
    with database() as db:
        run = _run(db, run_id)
        if not run["best"]:
            return {"version": None, "why": "No version exists to deliver."}
        if on_disk:
            _version(db, run_id, on_disk)  # it must be one of this run's
        else:
            chosen = _version(db, run_id, run["best"])
            chosen_rank = rank(chosen, run["brief"])
            if any(rank(_version(db, run_id, v), run["brief"]) > chosen_rank for v in run["versions"]):
                raise RuntimeError("A delivery is never worse than an earlier version of the same run")
        result = {"version": on_disk or run["best"], "best": run["best"], "why": decision["why"] or reason or "The authorized work round ended."}
        if not on_disk and result["version"] != run["versions"][-1]:
            result.update(latestVersion=run["versions"][-1],
                          deliveryNote="The earlier round is recommended. Both rounds are saved so you can choose. "
                                       "The folder was left as it was.")
        run["deliveries"].append({**result, "brief": run["brief"], "at": datetime.now(timezone.utc).isoformat()})
        _save(db, run)
        delivered = _version(db, run_id, result["version"])
    try:  # T8 variety learns from delivered results only, never drafts; optional, so it cannot break delivery.
        from .taste_memory import record_delivery
        record_delivery(kind_of(run["brief"], delivered["findings"], delivered["artifacts"]), delivered,
                        delivery_id=f"{run_id}:{result['version']}")
    except Exception:
        pass
    return result


def save_pause(run_id, verdict):
    with database() as db:
        run = _run(db, run_id)
        run["pauses"].append(verdict)
        run.pop("pauseInFlight", None)
        _save(db, run)


def claim_pause(run_id, version_id):
    with database() as db:
        run = _run(db, run_id)
        if run.get("pauseInFlight") == version_id or run["pauses"] and run["pauses"][-1].get("version") == version_id:
            return False
        run["pauseInFlight"] = version_id
        _save(db, run)
    return True


def contracts(run_id):
    run = run_state(run_id)
    snapshots = [version(run_id, v) for v in run["versions"]]
    intact = all(Path(a["path"]).is_file() and hashlib.sha256(Path(a["path"]).read_bytes()).hexdigest() == a["sha256"]
                 for v in snapshots for a in v["artifacts"] if not a.get("removedAt"))
    regressed = False
    for delivery in run["deliveries"]:
        brief = delivery.get("brief", run["brief"])
        chosen = next((v for v in snapshots if v["version"] == delivery.get("best", delivery["version"])), None)
        if chosen is None:
            regressed = True
            continue
        regressed |= any(rank(v, brief) > rank(chosen, brief) for v in snapshots if v["at"] <= delivery["at"])
    return {"hasVersions": bool(snapshots), "artifactsIntact": intact, "deliveryNeverRegresses": not regressed,
            "pauseCallBound": all(p.get("modelCalls", 0) <= 1 for p in run["pauses"])}
