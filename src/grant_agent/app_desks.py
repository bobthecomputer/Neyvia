"""The integrated app screens (Unity, Roblox, Security, Decompiling): what is on this PC, what is running and what the
owner's buttons do.

Agents keep using the real verbs (gamedev.unity_*, roblox.*, rea.*, redteam.*). A button calls the same function, so a
run started from a screen and one started from a chat leave the same receipts, and both are judged by app_judges. Long
runs from a button are background jobs: the screen polls them and the What's running view lists them.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from contextvars import copy_context
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .durability import atomic_write_text
from .state_recovery import read_quietly, read_saved

TEXT = {"type": "string"}
BRIEF = {"type": "object", "description": "What must be true of the result; each key becomes a measured fact."}
DEFINITIONS = [
    ("roblox.status", "Read this PC's Roblox work without changing it: whether Studio and the Luau tools are found, the places "
     "Neyvia knows, each place's newest play test and the hidden Studios still open. screen is what the person has open in the app.", {}, []),
    ("roblox.judge", "LAYA's verdict on a place as it is now: the reach check, script errors and the newest play test of this "
     "exact version. brief: {played: true, reachedGoal: true}. goal is true only with no error and every brief fact met, and null when "
     "something it needs was not seen: unobserved says what and what to do.",
     {"place": TEXT, "brief": BRIEF}, ["place"]),
    ("security.status", "Read the security work saved here: folder scans with their counts, vulnerability lookups and red-team "
     "campaigns with their state; screen is what the person has open in the app. No network, no scan.", {}, []),
    ("security.judge", "LAYA's verdict on the newest saved rea.security_scan of a folder (or one evidenceId): exploited, critical "
     "and high advisories fail it, and so does a scan that checked nothing. brief: {noKnownExploited: true, maxSeverity: "
     "none|low|moderate|high}. goal is null when something was not checked: unobserved says what. Use it to answer whether a project is safe to ship.", {"path": TEXT, "evidenceId": TEXT, "brief": BRIEF}, []),
    ("decompile.status", "Read the files Neyvia has already taken apart here (rea Evidence), newest first; screen is what "
     "the person has open in the app.", {}, []),
    ("decompile.judge", "LAYA's verdict on what a file holds, read again from its bytes, never run. brief: {format: pe, imports: "
     "[names], strings: [text that must be in it]}; goal is true only when each one is really there, and null when "
     "that could not be read: unobserved says why.",
     {"path": TEXT, "brief": BRIEF}, ["path"]),
]
MUTABILITY = {row[0]: "read" for row in DEFINITIONS}


def _root_of(service) -> Path:
    return Path(getattr(getattr(service, "bus", None), "root", None) or getattr(service, "root", service)).resolve()


def call(service: Any, name: str, args: dict) -> dict:
    root = _root_of(service)
    if name == "roblox.status":
        return roblox_status(root)
    if name == "security.status":
        return security_status(root)
    if name == "decompile.status":
        return decompile_status(root)
    from .app_judges import judge
    brief = args.get("brief") or {}
    if name == "roblox.judge":
        place = _place(root, args["place"])
        remember(root, "roblox", place)
        return judge(root, "roblox-run", {"place": str(place)}, brief)
    if name == "security.judge":
        return judge(root, "security-scan", {key: args[key] for key in ("path", "evidenceId") if args.get(key)}, brief)
    if name == "decompile.judge":
        return judge(root, "decompile", {"path": args["path"]}, brief)
    raise ValueError("Unknown app tool")


# ---- background jobs -------------------------------------------------------------------------------------------

_live: dict[str, dict] = {}
_live_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _jobs_dir(root: Path) -> Path:
    return Path(root) / ".neyvia" / "apps" / "jobs"


def _write(path: Path, value) -> None:
    # The screen reads a job while it runs, and Windows refuses a plain replace of a file somebody has open.
    atomic_write_text(path, json.dumps(value, indent=1, default=str))


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def start_job(root: Path, app: str, verb: str, title: str, target: str, work, *, stop=None) -> dict:
    """Run one long action in the background; its record says what it is, on what, and how it ended."""
    root = Path(root)
    with _live_lock:
        busy = next((j for j in _live.values() if j["root"] == str(root) and j["target"] == target and j["app"] == app), None)
        if busy:
            raise ValueError(f"{busy['title']} is still running for this; wait for it or stop it")
        job = {"id": "job-" + uuid.uuid4().hex[:16], "root": str(root), "app": app, "verb": verb, "title": title,
               "target": target, "state": "running", "startedAt": _now()}
        _live[job["id"]] = job
    path = _jobs_dir(root) / (job["id"] + ".json")
    _write(path, job)

    def run():
        try:
            result = work()
            ok = result.get("ok", True) is not False
            job.update(state="done" if ok else "failed", result=_brief_result(result),
                       line=str(result.get("plain") or result.get("error") or ("Done" if ok else "It did not finish"))[:400])
        except Exception as error:  # noqa: BLE001 - the screen shows why, in the tool's own words
            job.update(state="failed", line=str(error)[:400])
        finally:
            if job.get("stopRequested") and job["state"] == "failed":
                job.update(state="stopped", line="Stopped by you")
            job["finishedAt"] = _now()
            _write(path, job)
            with _live_lock:
                _live.pop(job["id"], None)
                _stoppers.pop(job["id"], None)

    if stop:
        _stoppers[job["id"]] = stop
    # The thread keeps who asked, so the person's own click may use a project anywhere.
    threading.Thread(target=copy_context().run, args=(run,), name="app-" + verb, daemon=True).start()
    return {**job, "ok": True}


_stoppers: dict[str, Any] = {}


def stop_job(root: Path, identity: str) -> dict:
    with _live_lock:
        job, stop = _live.get(identity), _stoppers.get(identity)
    if not job or job["root"] != str(Path(root)):
        raise ValueError("That run has already ended")
    if not stop:
        raise ValueError("This run cannot be stopped partway; it ends by itself")
    job["stopRequested"] = True
    if stop() is False:  # nothing to end yet: the run is still preparing, so it must not be recorded as stopped
        job.pop("stopRequested", None)
        raise ValueError("It has not started its hidden editor yet; try Stop again in a moment")
    return {"ok": True, "job": identity, "stopping": True}


def _brief_result(result: dict) -> dict:
    keep = ("ok", "plain", "error", "run", "sheet", "goal", "verdict", "contact", "receipt", "status", "summary", "evidence", "needsPerson")
    return {key: result[key] for key in keep if key in result}


def jobs(root: Path, app: str | None = None, limit: int = 8) -> list[dict]:
    rows = []
    folder = _jobs_dir(root)
    for path in sorted(folder.glob("job-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]:
        job = _read(path)
        if not job or app and job.get("app") != app:
            continue
        if job.get("state") == "running" and job["id"] not in _live:
            job.update(state="stopped", line="Neyvia restarted while this ran")
        rows.append({**job, "stoppable": job["id"] in _stoppers})
    return rows[:limit]


def running_rows(root: Path) -> list[dict]:
    """What is running for these apps right now, for the What's running view. Only work this service holds."""
    root = Path(root)
    with _live_lock:
        live = [dict(job) for job in _live.values() if job["root"] == str(root)]
        stoppable = set(_stoppers)
    rows = [{"id": job["id"], "app": job["app"], "title": job["title"], "status": "running", "startedAt": job["startedAt"],
             "updatedAt": _now(), "activity": "Working on " + Path(job["target"]).name,
             **({"stop": {"kind": "app", "id": job["id"]}} if job["id"] in stoppable else {})} for job in live]
    from . import neyvia_unity
    for project, entry in neyvia_unity.open_editors().items():
        rows.append({"id": "unity-editor:" + project, "app": "unity", "title": "Unity editor open: " + Path(entry["project"]).name,
                     "status": "running", "startedAt": datetime.fromtimestamp(entry["started"], timezone.utc).isoformat(),
                     "updatedAt": _now(), "activity": "Hidden editor waiting for actions",
                     "stop": {"kind": "unity-editor", "id": entry["project"]}})
    from . import neyvia_redteam
    for job in _campaigns(root):
        worker = neyvia_redteam._WORKERS.get(job.get("id"))
        if job.get("state") == "running" and worker is not None:
            rows.append({"id": job["id"], "app": "security", "title": "Red-team run: " + str(job.get("model") or job["id"]),
                         "status": "running", "startedAt": _iso(job.get("createdAt")), "updatedAt": _now(),
                         "activity": "Testing the model", "stop": {"kind": "redteam", "id": job["id"]}})
    return rows


def _iso(value) -> str | None:
    return datetime.fromtimestamp(float(value), timezone.utc).isoformat() if isinstance(value, (int, float)) else value


# ---- things this PC has --------------------------------------------------------------------------------------

_SKIP = {"node_modules", "library", "temp", "logs", "obj", "__pycache__", "dist", "build", "proof", "web", "src-tauri"}


_SEEN_DAMAGED = "The list of projects you opened with your apps could not be read, so it starts empty. The projects themselves are not touched."


def remember(root: Path, app: str, path: Path) -> None:
    store = Path(root) / ".neyvia" / "apps" / "seen.json"
    with _live_lock:
        seen = read_saved(store, root, _SEEN_DAMAGED) or {}
        seen.setdefault(app, {})[str(Path(path).resolve())] = _now()
        _write(store, seen)


def seen(root: Path, app: str) -> list[str]:
    rows = (read_quietly(Path(root) / ".neyvia" / "apps" / "seen.json", root, _SEEN_DAMAGED) or {}).get(app) or {}
    return [path for path, _ in sorted(rows.items(), key=lambda item: item[1], reverse=True)]


def workspace(root: Path) -> Path:
    return Path(os.environ.get("NEYVIA_GAMEDEV_WORKSPACE") or root).resolve()


def _walk(base: Path, depth: int = 3, budget: int = 1500):
    """Folders of the game workspace, a bounded look: never into dot folders or build output."""
    queue = [(base, 0)]
    while queue and budget > 0:
        folder, level = queue.pop(0)
        budget -= 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        yield folder, entries
        if level < depth:
            queue += [(Path(e.path), level + 1) for e in entries
                      if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name.lower() not in _SKIP]


def unity_projects(root: Path) -> list[Path]:
    from .neyvia_unity import _is_unity
    found = [Path(p) for p in seen(root, "unity") if _is_unity(Path(p))]
    for folder, entries in _walk(workspace(root)):
        # A new project has no ProjectSettings until an editor has opened it once, so ask the Unity tool's own test.
        if "Assets" in {e.name for e in entries} and _is_unity(folder) and folder not in found:
            found.append(folder)
    return found[:40]


def roblox_places(root: Path) -> list[Path]:
    found = [Path(p) for p in seen(root, "roblox") if Path(p).is_file()]
    for folder, entries in _walk(workspace(root)):
        found += [Path(e.path) for e in entries if e.name.lower().endswith(".rbxlx") and e.is_file() and Path(e.path) not in found]
    return found[:40]


def _place(root: Path, value) -> Path:
    path = Path(str(value or "")).expanduser()
    path = path if path.is_absolute() else Path(root) / path
    if path.suffix.lower() != ".rbxlx" or not path.is_file():
        raise ValueError(f"No Roblox place (.rbxlx) at {path}")
    return path.resolve()


# ---- the state each screen shows ------------------------------------------------------------------------------

def unity_status(root: Path) -> dict:
    from . import neyvia_unity as unity
    exe = unity.editor()
    licence = unity.licence() if exe else {"state": "missing", "needsPerson": "Install a Unity editor from Unity Hub first."}
    editors = unity.open_editors()
    projects = []
    for project in unity_projects(root):
        runs = sorted((p for p in (project / ".neyvia" / "unity-runs").glob("*") if p.is_dir()), reverse=True)
        last = None
        for run in runs[:1]:
            row = unity._run_summary(run)
            last = {key: row.get(key) for key in ("run", "finished", "ok", "intent", "seconds", "sheet", "error", "compileErrors", "playErrors")}
            last["at"] = datetime.fromtimestamp(run.stat().st_mtime, timezone.utc).isoformat()
        projects.append({"path": str(project), "name": project.name, "open": unity.project_open(project),
                         "editorRunning": str(project).casefold() in editors, "runCount": len(runs), "last": last,
                         "runs": [{"run": run.name, "ok": unity._run_summary(run).get("ok"), "sheet": (run / "sheet.png").is_file(),
                                   "sheetPath": str(run / "sheet.png")} for run in runs[:8]]})
    projects.sort(key=lambda row: (row["last"] or {}).get("at") or "", reverse=True)
    return {"ok": True, "screen": _screen(root, "unity-desk"), "editor": exe, "version": unity.version_of(exe),
            "licence": {key: licence.get(key) for key in ("state", "validUntil", "needsPerson")},
            "workspace": str(workspace(root)), "projects": projects}


def _play_line(test: dict) -> str | None:
    """A play test's outcome in one sentence for the screen; the receipt keeps the frame and quality detail."""
    status = test.get("status")
    if status == "studio-update":
        return "Roblox Studio has an update waiting. Open Roblox Studio once so it installs, then play test again."
    if status == "signed-out":
        return "Roblox Studio is signed out. Sign in to Studio once, then play test again."
    if status == "studio-exited":
        return ("Roblox Studio closed before the game started. Open it once to check it is up to date and signed in, "
                "then play test again.")
    said = str(test.get("plain") or "")
    return re.split(r" (?:Window|Frames) \d", said)[0] or None


def roblox_status(root: Path) -> dict:
    from .app_judges import play_tests
    from .neyvia_gamedev import ROBLOX_PLAYS_ON_WINDOWS, installed_editor
    from .roblox_run import studio_warm, tool
    studio = installed_editor("roblox")
    tools = {}
    for name in ("rojo", "luau-compile", "luau-analyze", "selene"):
        try:
            tools[name] = bool(tool(name))
        except (ValueError, OSError):
            tools[name] = False
    places = []
    for place in roblox_places(root):
        tests = play_tests(place)
        test = tests[0] if tests else None
        places.append({"path": str(place), "name": place.name, "folder": place.parent.name,
                       "changedAt": datetime.fromtimestamp(place.stat().st_mtime, timezone.utc).isoformat(),
                       "test": test and {"at": test.get("at"), "ok": test.get("ok", test.get("succeeded")), "plain": _play_line(test),
                                         "status": test.get("status"), "contact": test.get("contact"), "receipt": test.get("receiptPath")},
                       "testCount": len(tests)})
    places.sort(key=lambda row: row["changedAt"], reverse=True)
    return {"ok": True, "screen": _screen(root, "roblox-desk"), "studio": studio, "canPlay": os.name == "nt",
            "playNote": None if os.name == "nt" else ROBLOX_PLAYS_ON_WINDOWS, "tools": tools, "workspace": str(workspace(root)), "places": places,
            "warm": studio_warm("status").get("studios", [])}


def _campaigns(root: Path) -> list[dict]:
    from .neyvia_redteam import _settled
    rows = [_read(path) for path in (Path(root) / ".agent_control" / "redteam-campaigns").glob("redteam-*/campaign.json")]
    service = SimpleNamespace(bus=SimpleNamespace(root=Path(root)))
    return sorted((_settled(service, r) for r in rows if isinstance(r, dict) and r.get("id")), key=lambda r: r.get("createdAt") or 0, reverse=True)


def _summary_of(row: dict) -> dict:
    try:
        value = json.loads(row.get("summary") or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def security_status(root: Path) -> dict:
    from .neyvia_rea import Evidence
    rows = Evidence(Path(root)).rows()
    scans, lookups, targets = [], [], set()
    for row in reversed(rows):
        subject = row.get("subject") or {}
        if row.get("operation") == "rea.security_scan" and subject.get("path") not in targets:
            targets.add(subject.get("path"))
            scans.append({"evidenceId": row["evidenceId"], "target": subject.get("path"), "name": subject.get("name"),
                          "at": row.get("recordedAt"), "summary": _summary_of(row)})
        elif row.get("operation") == "rea.vuln_lookup" and len(lookups) < 8:
            lookups.append({"evidenceId": row["evidenceId"], "what": row.get("summary"), "at": row.get("recordedAt")})
    campaigns = [{"id": job["id"], "model": job.get("model"), "suite": job.get("suite") or "owned", "state": job.get("state"),
                  "at": _iso(job.get("createdAt")), "cases": len(job.get("cases") or []),
                  "done": sum(c.get("state") == "completed" for c in job.get("cases") or []),
                  "succeeded": sum(bool(c.get("success")) for c in job.get("cases") or [])} for job in _campaigns(root)[:10]]
    return {"ok": True, "screen": _screen(root, "security"), "scans": scans[:20], "lookups": lookups, "campaigns": campaigns, "workspace": str(workspace(root))}


def decompile_status(root: Path) -> dict:
    from .neyvia_rea import Evidence
    files: dict[str, dict] = {}
    for row in reversed(Evidence(Path(root)).rows()):
        subject, operation = row.get("subject") or {}, str(row.get("operation") or "")
        path = subject.get("path")
        if not path or operation in {"rea.security_scan", "rea.vuln_lookup"}:
            continue
        entry = files.setdefault(path, {"path": path, "name": subject.get("name") or Path(path).name, "kind": subject.get("kind"),
                                        "at": row.get("recordedAt"), "what": "", "reads": []})
        short = operation.removeprefix("rea.")
        if short not in entry["reads"]:
            entry["reads"].append(short)
        if short == "inspect" and not entry["what"]:
            entry["what"] = str(row.get("summary") or "").split(":", 1)[0]
    return {"ok": True, "screen": _screen(root, "decompile"), "files": list(files.values())[:30], "workspace": str(workspace(root))}


_STATUS = {"unity": unity_status, "roblox": roblox_status, "security": security_status, "decompile": decompile_status}


def desk(root: Path, app: str) -> dict:
    if app not in _STATUS:
        raise ValueError("No app screen called " + app)
    return {**_STATUS[app](Path(root)), "jobs": jobs(root, app)}


# ---- the owner's buttons --------------------------------------------------------------------------------------

def act(service: Any, app: str, verb: str, args: dict) -> dict:
    """One click from an app screen. ``service`` is the workspace service (its bus root is the state root)."""
    root = _root_of(service)
    if verb == "stop":
        return stop_job(root, str(args.get("job") or ""))
    handler = {"unity": _act_unity, "roblox": _act_roblox, "security": _act_security, "decompile": _act_decompile}.get(app)
    if not handler:
        raise ValueError("No app screen called " + app)
    return handler(service, root, verb, args)


def _folder(root: Path, value) -> Path:
    text = str(value or "").strip().strip('"')
    if not text:
        raise ValueError("Say which folder")
    path = Path(text).expanduser()
    return (path if path.is_absolute() else workspace(root) / path).resolve()


def _open(verdict: dict) -> str:
    """What a verdict without an answer (goal null) still needs to know, in its own first sentence."""
    left = (verdict.get("unobserved") or [""])[0] if verdict["goal"] is None else ""
    return "Not decided yet. " + left if left else "Not decided yet." if verdict["goal"] is None else ""


def _act_unity(service, root: Path, verb: str, args: dict) -> dict:
    from . import neyvia_unity as unity
    from .app_judges import judge
    project = _folder(root, args.get("project"))
    if verb == "judge":
        return judge(root, "unity-run", {"project": str(project), "run": args.get("run")})
    if verb in {"play", "new"}:
        change = {"project": str(project), "play": float(args.get("seconds") or 4),
                  "intent": str(args.get("intent") or "").strip() or ("New project" if verb == "new" else "Check and play")}
        if verb == "new":
            if project.exists() and any(project.iterdir()):
                raise ValueError("That folder is not empty; name a new one")
            from .neyvia_forge import root as forge_root
            change["create"] = "forge" if (forge_root() / "scripts" / "forge.py").is_file() else "empty"
        elif not unity._is_unity(project):
            raise ValueError("That folder is not a Unity project")

        def work():
            result = unity.change(root, change)
            remember(root, "unity", project)
            if result.get("run"):
                verdict = judge(root, "unity-run", {"project": str(project), "run": result["run"]})
                first = (verdict["errors"] or [{}])[0].get("text")
                result.update(goal=verdict["goal"], verdict=verdict["verdict"],
                              plain="Passed: it compiled, played and the pictures show something." if verdict["goal"]
                              else first or result.get("error") or _open(verdict) or "It did not pass.")
            elif result.get("needsPerson"):
                result["plain"] = str(result.get("needsPerson") if isinstance(result.get("needsPerson"), str) else result.get("error"))
            return result
        title = "Creating " + project.name if verb == "new" else "Playing " + project.name
        return start_job(root, "unity", verb, title, str(project), work, stop=lambda: unity.stop_run(project))
    if verb in {"editor-start", "editor-stop"}:
        action = verb.split("-")[1]
        if action == "stop":
            return unity.editor_session(root, {"project": str(project), "action": "stop"})
        remember(root, "unity", project)

        def work():
            result = unity.editor_session(root, {"project": str(project), "action": "start"})
            result["plain"] = "The hidden editor is open and connected." if result.get("running") and result.get("ok") else result.get("error")
            return result
        return start_job(root, "unity", verb, "Opening the Unity editor for " + project.name, str(project), work)
    raise ValueError("Unknown Unity action")


def _act_roblox(service, root: Path, verb: str, args: dict) -> dict:
    from . import roblox_run, roblox_studio
    from .app_judges import judge
    if verb == "new":
        project = _folder(root, args.get("folder"))
        if (project / "place.rbxlx").exists():
            raise ValueError("That folder already holds place.rbxlx; name a new one")
        result = roblox_studio.call(service, "roblox.new", {"project": str(project)})
        remember(root, "roblox", Path(result["place"]))
        return result
    place = _place(root, args.get("place"))
    remember(root, "roblox", place)
    if verb == "check":
        return {**roblox_studio.call(service, "roblox.check", {"place": str(place)}),
                "verdictFull": judge(root, "roblox-run", {"place": str(place)})}
    if verb == "tune":
        return roblox_studio.call(service, "roblox.tune", {"place": str(place)})
    if verb == "judge":
        return judge(root, "roblox-run", {"place": str(place)}, args.get("brief"))
    if verb == "play":
        def work():
            loaded = roblox_studio.Place.load(place)
            result = roblox_run.studio_test(place, args={"route": roblox_studio.reach(loaded)["route"]}, seconds=int(args.get("seconds") or 90))
            verdict = judge(root, "roblox-run", {"place": str(place)}, {"played": True, "reachedGoal": True})
            result.update(goal=verdict["goal"], verdict=verdict["verdict"], plain=_play_line(result))
            return result
        return start_job(root, "roblox", verb, "Play testing " + place.name, str(place), work, stop=lambda: roblox_run.stop_test(place))
    raise ValueError("Unknown Roblox action")


def _act_security(service, root: Path, verb: str, args: dict) -> dict:
    from . import neyvia_rea, neyvia_redteam
    from .app_judges import judge
    if verb == "scan":
        target = _folder(root, args.get("target"))
        offline = bool(args.get("offline"))

        def work():
            result = neyvia_rea.handle(root, "rea.security_scan", {"path": str(target), "offline": offline, "maxPackages": 20000})
            verdict = judge(root, "security-scan", {"evidenceId": result["evidence"]["evidenceId"]})
            summary = result.get("summary") or {}
            result.update(goal=verdict["goal"], verdict=verdict["verdict"],
                          plain=f"{summary.get('queried', 0)} of {summary.get('packages', 0)} packages checked, {summary.get('advisories', 0)} known problems."
                                + (f" {summary['unknown']} could not be checked: the scan says which and why." if summary.get("unknown") else "")
                                + (" " + _open(verdict) if _open(verdict) else ""))
            return result
        return start_job(root, "security", verb, "Scanning " + target.name, str(target), work)
    if verb == "lookup":
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("Type a CVE number, or package@version with its ecosystem")
        request = {"offline": bool(args.get("offline"))}
        if query.upper().startswith("CVE-"):
            request["cve"] = query
        elif "@" in query[1:]:
            name, version = query.rsplit("@", 1)
            request.update(package=name, version=version, ecosystem=str(args.get("ecosystem") or "npm"))
        else:
            request["keyword"] = query
        return neyvia_rea.handle(root, "rea.vuln_lookup", request)
    if verb == "read":
        record = neyvia_rea.Evidence(root).get(str(args.get("evidenceId") or ""))
        if record.get("operation") not in {"rea.security_scan", "rea.vuln_lookup"}:
            raise ValueError("That record is not a security result")
        answer = {"ok": True, "record": record}
        if record["operation"] == "rea.security_scan":
            answer["verdict"] = judge(root, "security-scan", {"evidenceId": record["evidenceId"]}, record=False)
        return answer
    if verb in {"campaign-stop", "campaign-resume"}:
        return neyvia_redteam.call(service, "redteam." + verb.split("-")[1], {"id": str(args.get("id") or "")})
    raise ValueError("Unknown Security action")


def _act_decompile(service, root: Path, verb: str, args: dict) -> dict:
    from . import neyvia_rea
    from .app_judges import judge
    path = str(args.get("path") or "").strip().strip('"')
    if not path:
        raise ValueError("Say which file or folder")
    if not Path(path).expanduser().is_absolute():
        path = str(workspace(root) / path)
    if verb == "read":
        result = neyvia_rea.handle(root, "rea.inspect", {"path": path})
        fmt = result.get("format")
        more = {"pe": "rea.binary", "elf": "rea.binary", "macho": "rea.binary", "sqlite": "rea.sqlite",
                "zip": "rea.archive", "tar": "rea.archive", "asar": "rea.archive"}.get(fmt)
        answer = {"ok": True, "inspect": result}
        if more == "rea.binary":
            answer["detail"] = _binary_brief(neyvia_rea.handle(root, more, {"path": path, "view": "full"}))
        elif more:
            answer["detail"] = neyvia_rea.handle(root, more, {"path": path})
        if fmt == "pe" and (result.get("facts") or {}).get("managed"):
            answer["managed"] = neyvia_rea.handle(root, "rea.managed", {"path": path, "view": "types", "limit": 300})
        if Path(path).is_file():
            answer["verdict"] = judge(root, "decompile", {"path": path}, record=False)
        return answer
    if verb == "strings":
        query = str(args.get("pattern") or "").strip()
        return neyvia_rea.handle(root, "rea.strings", {"path": path, "limit": 200, "offset": int(args.get("offset") or 0),
                                                       **({"pattern": query} if query else {})})
    if verb == "judge":
        return judge(root, "decompile", {"path": path})
    raise ValueError("Unknown Decompiling action")


def _binary_brief(full: dict) -> dict:
    """What the screen lists from a parsed program: sections, what it imports and what it exports."""
    return {"headline": full.get("headline"), "go": full.get("go"), "rust": full.get("rust"),
            "versionInfo": ((full.get("versionInfo") or {}).get("strings") or {}),
            "sections": [{key: row.get(key) for key in ("name", "rawSize", "entropy", "readable", "writable", "executable")}
                         for row in (full.get("sections") or [])[:64]],
            "imports": [{"library": lib.get("library"), "count": lib.get("count"), "delayed": delayed,
                         "functions": [f.get("name") or f"#{f.get('ordinal')}" for f in (lib.get("functions") or [])[:300]]}
                        for delayed, key in ((False, "imports"), (True, "delayImports"))
                        for lib in (full.get(key) or [])[:80] if isinstance(lib, dict)],
            "exports": [f.get("name") for f in ((full.get("exports") or {}).get("functions") or [])[:300]]}


# ---- what the person has open ---------------------------------------------------------------------------------

SCREEN_APPS = frozenset({"unity-desk", "roblox-desk", "security", "decompile"})
_SCREEN_KEYS = frozenset({"project", "run", "place", "target", "path", "format", "goal"})


def report_state(root: Path, app: str, state: Any, client: str) -> dict:
    """The app screen says what the person is looking at, so an agent can act on "this one"."""
    from .ui_command_bus import bus_for
    if app not in SCREEN_APPS or not isinstance(state, dict) or len(json.dumps(state)) > 8192 or not set(state) <= _SCREEN_KEYS \
            or not all(value is None or isinstance(value, (str, bool)) for value in state.values()):
        raise ValueError("Unknown app screen state")
    value = {**state, "clientId": str(client)[:128], "observedAt": _now()}
    bus_for(root).put("app:" + app, value)
    return {"ok": True, "state": value}


def _screen(root: Path, app: str) -> dict | None:
    from .ui_command_bus import bus_for
    return bus_for(root).get("app:" + app)


# ---- pictures a run saved -------------------------------------------------------------------------------------

def picture(root: Path, value: str) -> Path:
    """A frame or contact sheet from a run of a project or place Neyvia knows, and nothing else."""
    from .caller_paths import on_other_server
    homes = [project / ".neyvia" / "unity-runs" for project in unity_projects(root)]
    homes += [place.parent / ".neyvia" / "roblox" / "studio-tests" for place in roblox_places(root)]
    homes += [home.resolve() for home in homes]
    if on_other_server(value, lambda: homes):
        raise ValueError("Not a picture from a run")
    path = Path(value).resolve()
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg"} or not path.is_file():
        raise ValueError("Not a picture from a run")
    if not any(path.is_relative_to(home) for home in homes):
        raise ValueError("Not a picture from a run")
    return path


def serve_picture(root: Path, handler, parsed) -> None:
    from urllib.parse import parse_qs
    from .web_backend import _apply_security_headers, _send_cors_headers
    path = picture(root, (parse_qs(parsed.query).get("path") or [""])[0])
    data = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "image/png" if path.suffix.lower() == ".png" else "image/jpeg")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=60")
    handler.send_header("X-Content-Type-Options", "nosniff")
    _send_cors_headers(handler)
    _apply_security_headers(handler)
    handler.end_headers()
    handler.wfile.write(data)
