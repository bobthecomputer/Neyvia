"""What Neyvia has switched on for the person, and the Remove that keeps finished or held rows out of What's running.

What's running lists work: chats, helpers, Autopilot, routines, Night Shift, timers. Paul also needs to see what Neyvia
keeps switched on in the background (a speech model on the GPU, scheduled follow-ups, an app shared with another PC,
the Claude Code add-on, Night Shift taking queued tasks, Local-only, Danger mode...) and to turn each off in one click,
without remembering the tutorial.

Every item is read from the owner's own record, never guessed, and carries a plain-words line saying what it does
for the person. `switch` acts only through the owner's own stop/cancel/toggle; anything that is the person's own
setting (Local-only, Danger mode, Night Shift pause, auto-archive, CLI updates) is changed by the person in Settings,
so `switch` refuses it and the pane opens that Settings card or saves it through the owner's Settings call.

Remove (`dismiss`) hides one row of What's running that is not working (held, waiting, failed, finished) until that
row does something new. It is remembered on this PC (`.agent_control/agents_removed.json`), survives reloads and
restarts, and can be undone (`restore`). Nothing is deleted: the chat stays in the sidebar, the task in Night Shift.
An Autopilot run is removed through Autopilot's own Remove (`neyvia_autopilot.dismiss`, the chat card's button), which
also clears the checklist and Goal card it mirrored into its chat; that run never resumes, so it is not put back.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .state_recovery import database_address, read_quietly, read_saved

_lock = threading.Lock()
GROUPS = {"services": "Running in the background", "scheduled": "Scheduled for later", "sharing": "Shared with other PCs",
          "jobs": "Jobs in progress", "switches": "Switched on in Settings"}
DEFINITIONS = [
    ("agents.switched_on", "Read everything Neyvia has switched on for the person: background programs it started (speech "
                           "engine, LAYA, Codex app server), scheduled follow-ups and routines, run watches, apps shared with "
                           "other PCs, Image Studio jobs, the Claude Code add-on, Night Shift, Local-only, Danger mode, fading "
                           "chat history, auto-archive, CLI updates, nightly self-improvement and what asks a model by itself with the "
                           "person's own plan: recaps, answers while they are away, the second look (listed on or off). Each item says in plain words what it does and how to "
                           "turn it off. Read-only.", {}, []),
    ("agents.switch", "Turn one switched-on item off (or the Claude Code add-on back on) through its owner: stop a background "
                      "program, cancel a scheduled follow-up or watch, end an app share, cancel an image job. The person's own "
                      "settings (Local-only, Danger mode, Night Shift pause...) are refused here; they change in Settings. Nightly "
                      "self-improvement turns off here at once; turning it on needs the person (their click or approval). Turning on "
                      "answers while they are away, and either way the second look, needs the person's click.",
     {"id": {"type": "string", "minLength": 1, "maxLength": 300}, "on": {"type": "boolean"}}, ["id"]),
    ("agents.dismiss", "Remove one What's running row that is not working (held, waiting, failed or finished). It stays "
                       "removed after a reload and returns only when it does something new. Nothing is deleted. An Autopilot run is removed "
                       "for good through Autopilot's own Remove, which also clears its chat checklist.",
     {"id": {"type": "string", "minLength": 1, "maxLength": 300}}, ["id"]),
    ("agents.restore", "Put a removed What's running row back.", {"id": {"type": "string", "minLength": 1, "maxLength": 300}}, ["id"]),
]


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _iso(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return value if isinstance(value, str) else None


def _stamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ Remove (dismiss)

def _removed_path(service) -> Path:
    return Path(service.bus.root) / ".agent_control" / "agents_removed.json"


_DAMAGED = "The list of rows you removed from What's running could not be read, so they show again. Remove them again."


def _read_removed(service) -> dict:
    return read_saved(_removed_path(service), service.bus.root, _DAMAGED) or {}


def _write_removed(service, value: dict) -> None:
    path = _removed_path(service)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=1, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def _dismissed_autopilot(service) -> set:
    """Autopilot runs the person removed from their chat card (NxAutopilot "Remove") are removed here too."""
    try:
        from .neyvia_autopilot import storage
        paths = sorted(storage(service).glob("*.json"))
    except Exception:  # noqa: BLE001 - an unreadable store hides nothing
        return set()
    found = set()
    for path in paths:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(run, dict) and run.get("dismissed") and isinstance(run.get("runId"), str):
            found.add("autopilot:" + run["runId"])
    return found


def hide_removed(service, rows: dict) -> list:
    """Drop removed rows (and their helpers) from the overview; mark the rest removable. Returns what is hidden."""
    with _lock:
        saved = read_quietly(_removed_path(service), service.bus.root, _DAMAGED) or {}
    autopilot = _dismissed_autopilot(service)
    hidden, changed = [], False
    for identity in list(rows):
        row = rows[identity]
        if row.get("parentId"):
            continue
        record = saved.get(identity)
        removed = identity in autopilot and row.get("state") != "working"
        if record and not removed:
            fresh = (_stamp(row.get("lastActivityAt")) or 0) > (_stamp(record.get("lastActivityAt")) or 0) + 1
            if row.get("state") == "working" or fresh:
                saved.pop(identity)  # it did something new: back in the list, and the old Remove is spent
                changed = True
            else:
                removed = True
        if removed:
            hidden.append({"id": identity, "title": row.get("title"), "source": row.get("source"), "state": row.get("state"),
                           "removedAt": (record or {}).get("at"), "by": "autopilot" if identity in autopilot and not record else "you"})
    gone = {row["id"] for row in hidden}
    for identity in list(rows):
        parent, seen = rows[identity].get("parentId"), set()
        while parent and parent not in seen:
            if parent in gone:
                gone.add(identity)
                break
            seen.add(parent)
            parent = (rows.get(parent) or {}).get("parentId")
    for identity in gone:
        rows.pop(identity, None)
    for row in rows.values():
        if not row.get("parentId") and isinstance(row.get("actions"), dict):
            row["actions"]["remove"] = row.get("state") != "working"
    if changed:
        with _lock:
            current = _read_removed(service)
            for identity in list(current):
                if identity not in saved:
                    current.pop(identity)
            _write_removed(service, current)
    return hidden


def dismiss(service, identity: str) -> dict:
    from .agents_overview import overview
    rows = {row["id"]: row for row in overview(service).get("nodes") or []}
    row = rows.get(identity)
    if row is None:
        raise ValueError("That row is not in What's running any more")
    if row.get("parentId"):
        raise ValueError("Remove the run it belongs to; a helper goes with it")
    if row.get("state") == "working":
        raise ValueError("It is still working. Stop it first, then remove it")
    if identity.startswith("autopilot:"):
        # Autopilot owns its Remove (neyvia_autopilot.dismiss, the chat card's button): it also clears the checklist
        # and Goal card the run mirrored into its chat, and the run never resumes. One Remove, the same everywhere.
        from .neyvia_autopilot import dismiss as autopilot_dismiss, load
        result = autopilot_dismiss(service, load(service, identity.split(":", 1)[1]))
        if not result.get("ok"):
            raise ValueError(result.get("error") or "Autopilot refused to remove this run")
        _refresh(service)
        return {"ok": True, "removed": {"id": identity, "at": result["run"].get("dismissedAt"), "title": row.get("title"),
                                        "source": row.get("source"), "state": row.get("state"), "by": "autopilot",
                                        "clearedChecklist": result.get("clearedChecklist")}}
    with _lock:
        saved = _read_removed(service)
        saved[identity] = {"at": _now(), "lastActivityAt": row.get("lastActivityAt"), "title": row.get("title"),
                           "source": row.get("source"), "state": row.get("state")}
        _write_removed(service, saved)
    _refresh(service)
    return {"ok": True, "removed": {"id": identity, **saved[identity]}}


def restore(service, identity: str) -> dict:
    if identity in _dismissed_autopilot(service):
        raise ValueError("A removed Autopilot run stays removed and never resumes. Start a new run from the chat instead")
    with _lock:
        saved = _read_removed(service)
        record = saved.pop(identity, None)
        _write_removed(service, saved)
    _refresh(service)
    return {"ok": True, "restored": bool(record), "id": identity}


def _refresh(service):
    """Rebuild the overview before replying, so the pane's next read and an agent's observer both see the change."""
    from . import agents_overview
    key = str(Path(service.bus.root).resolve())
    reader = agents_overview._services.get(key)
    if reader is not None:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with reader.lock:
                if not reader.refreshing:
                    reader.refreshing = True
                    break
            time.sleep(0.05)
        else:
            with reader.lock:
                reader.built = 0  # a stuck rebuild: the next read starts another
            reader = None
    if reader is not None:
        reader.refresh()  # its finally clears refreshing and stamps built
    try:
        service.bus.emit("agents.overview.changed", {"at": _now()})
    except Exception:  # noqa: BLE001 - a missing bus leaves the next read to pick it up
        pass


# ------------------------------------------------------------------ Switched on

def _item(identity, group, name, what, *, on=True, state=None, detail="", since=None, control=None, settings=None, pane=None):
    return {"id": identity, "group": group, "groupName": GROUPS[group], "name": name, "what": what, "on": bool(on),
            "state": state or ("On" if on else "Off"), "detail": detail or "", "since": _iso(since),
            "control": control, "settings": settings, "pane": pane}


def _services(service, items):
    root = Path(service.bus.root)
    # The speech engine starts detached so it survives a release switch; its health answer is the authority.
    try:
        from .neyvia_dictation import read_settings, status as dictation
        settings = read_settings(root)
        speech = dictation(root)
    except Exception:  # noqa: BLE001
        speech, settings = None, {}
    covered = set()
    if speech and speech.get("provider") == "local" and speech.get("localState") not in {None, "off", "missing", "error"}:
        idle = settings.get("idleExitMinutes")
        device = {"cuda": "your graphics card", "cpu": "the processor"}.get(str(speech.get("device") or ""), speech.get("device") or "this PC")
        items.append(_item("service:dictation", "services", "Speech engine for dictation",
                           f"Keeps a speech model loaded on {device} so dictation starts at once. It unloads itself after "
                           f"{int(float(idle)) if idle else 20} idle minutes; the next dictation loads it again in a few seconds.",
                           state="Loading" if speech.get("localState") == "starting" else "Running",
                           detail=f"Served {speech.get('served')} dictations" if isinstance(speech.get("served"), int) else "",
                           control={"op": "off", "label": "Stop now", "by": "service"}, settings="voice"))
        covered.add("Dictation engine")
    try:
        from .laya_host import status as laya_status
        laya = laya_status(root)
    except Exception:  # noqa: BLE001
        laya = None
    if laya is not None:
        running = laya.get("state") in {"ready", "starting", "warming"} or bool(laya.get("ready"))
        items.append(_item("service:laya", "services", "LAYA, Neyvia's checker",
                           "Looks at pages, images and videos to judge whether a result is right, and steers the browser. "
                           "While it is stopped nothing is judged by it; start it again here." if running else
                           "LAYA is not running. Start it to have work checked."
                           + (f" It last said: {laya['reason']}" if laya.get("problem") and laya.get("reason") else ""),
                           on=running, state={"ready": "Running", "starting": "Starting"}.get(laya.get("state"), "Running" if running else "Stopped"),
                           since=laya.get("startedAt"),
                           control={"op": "off" if running else "on", "label": "Stop" if running else "Start", "by": "service"}, pane="laya"))
        covered.add("LAYA service")
    from . import local_network_policy as policy
    with policy._lock:
        children = list(policy._idle_children.items())
    plain = {"LAYA service": ("LAYA, Neyvia's checker", "Runs LAYA, which looks at pages, images and videos to judge whether "
                              "a result is right. Stopping it is safe; it starts again the next time something is judged."),
             "Codex app server": ("Codex connection", "Keeps one Codex program ready so Codex chats answer at once. Stopping "
                                  "it is safe while no Codex chat is working; the next Codex message starts it again."),
             "Mission watchdog": ("Mission watchdog", "Looks after long tasks and picks one up again when it stalls. If you stop "
                                  "it, it comes back the next time Neyvia starts."),
             "Self-check": ("Neyvia's check of itself", "Checks once after each start that Neyvia's own parts work. Stopping it is safe."),
             "Chat worker": ("Chat helper", "Keeps one Neyvia program ready so a chat answers at once. Stopping it is safe; "
                             "Neyvia starts another when it is needed."),
             "Learning from past chats": ("Learning from past chats", "Reads your past chats on this PC and keeps what is worth "
                                          "remembering. Stopping it is safe; it goes on the next time."),
             "Searching what Neyvia learned": ("Memory search", "Prepares what Neyvia learned so a chat finds it at once. Stopping it is safe."),
             "Reading a file": ("File reader", "Reads files in a program of its own, so a damaged one cannot stop Neyvia. "
                                "Stopping it is safe."),
             "Dictation engine": ("Speech engine for dictation", "Keeps a speech model loaded so dictation starts at once.")}
    listed = []  # the Codex server and our line to it stop together: one row
    for pid, (process, kind, busy, stop) in children:
        if kind in covered or stop in listed or process.poll() is not None:
            continue
        listed.append(stop)
        name, what = plain.get(kind, (kind, f"A helper program Neyvia started ({kind})."))
        try:
            working = bool(busy())
        except Exception:  # noqa: BLE001
            working = True
        items.append(_item(f"child:{pid}", "services", name, what, state="Working" if working else "Running",
                           detail=f"Program {pid}", control=None if working else {"op": "off", "label": "Stop now", "by": "service"}))


def _scheduled(service, items):
    schedules = service.bus.get("schedules", {}) or {}
    for row in schedules.values():
        if not isinstance(row, dict) or row.get("status") != "waiting":
            continue
        scope = row.get("scope") or {}
        when = _iso(row.get("due")) or row.get("when")
        local = datetime.fromtimestamp(float(row["due"])).strftime("%a %d %b, %H:%M") if isinstance(row.get("due"), (int, float)) else str(when)
        if scope.get("workflow"):
            name = "Scheduled routine: " + str(row.get("prompt") or scope["workflow"]).removeprefix("Run workflow ")[:120]
            what = f"Runs this routine by itself at {local}. Cancel it and nothing runs."
        elif scope.get("app"):
            name = "Scheduled chat: " + str(row.get("prompt") or "")[:120]
            what = f"Starts a read-only {scope['app']} chat with this request at {local}."
        else:
            name = "Reminder: " + str(row.get("prompt") or "")[:120]
            what = f"Shows you this reminder at {local}."
        items.append(_item("schedule:" + str(row["id"]), "scheduled", name, what, state="Waiting",
                           control={"op": "off", "label": "Cancel", "by": "service"}))
    try:
        from .neyvia_run_watches import rows as watches
        armed = watches(service, "armed")
    except Exception:  # noqa: BLE001
        armed = []
    for row in armed:
        items.append(_item("watch:" + str(row.get("id")), "scheduled", "Tell me when a run ends",
                           f"Shows “{str(row.get('message') or '')[:140]}” when that run finishes or needs you.",
                           state="Watching", since=row.get("createdAt"), control={"op": "off", "label": "Cancel", "by": "service"}))


def _sharing(service, items):
    from . import neyvia_remote
    key = str(Path(service.bus.root).resolve())
    remote = neyvia_remote._SERVICES.get(key)  # never start the remote service just to read it
    if remote is None:
        return
    state = remote.state()
    for grant in state.get("sessions") or []:
        if grant.get("status") == "stopped":
            continue
        expires = _iso(grant.get("expiresAt"))
        items.append(_item("share:" + str(grant["id"]), "sharing", f"{grant.get('name') or 'A PC'} can use an app here",
                           "Another PC can see and use the app windows you allowed, until the share ends or you stop it. "
                           "Passwords stay on this PC.", state="Shared", detail=f"Ends {expires}" if expires else "",
                           control={"op": "off", "label": "Stop sharing", "by": "service"}, pane="remote-share"))
    for connection in state.get("connections") or []:
        if connection.get("status") != "connected":
            continue
        items.append(_item("using:" + str(connection["id"]), "sharing", "You are using an app on another PC",
                           "This PC is connected to an app window shared by another PC.", state="Connected",
                           control={"op": "off", "label": "Disconnect", "by": "service"}, pane="remote-share"))


def _jobs(service, items):
    rows = service.bus.get("image:jobs", {}) or {}
    for job in rows.values() if isinstance(rows, dict) else []:
        if not isinstance(job, dict) or job.get("status") not in {"running", "queued"}:
            continue
        steps = job.get("steps") or []
        last = steps[-1] if steps and isinstance(steps[-1], dict) else {}
        items.append(_item("image-job:" + str(job.get("id")), "jobs", "Image Studio: " + str(job.get("kind") or job.get("op") or "image job"),
                           "Making or editing an image. It uses model calls until it finishes or you cancel it.",
                           state="Queued" if job.get("status") == "queued" else "Working", detail=str(last.get("text") or "")[:160],
                           since=job.get("startedAt"), control={"op": "off", "label": "Cancel", "by": "service"}, pane="tool-app:image-studio"))
    from .neyvia_evolver import active_jobs  # the Improve app: an evolution run uses model calls (or this PC) until it ends
    for row in active_jobs(service.bus.root):
        items.append(_item("evolver-job:" + row["id"], "jobs", "Improve: " + str(row["domain"]).replace("_", " "),
                           "Trying a shorter version of a built-in text against the current one on locked tests. Stop ends it now; "
                           "the trial is recorded as interrupted and the current version stays.",
                           state="Queued" if row["state"] == "queued" else "Working", since=row["created"],
                           control={"op": "off", "label": "Stop", "by": "service"}, pane="tool-app:hill-climb"))
    from .neyvia_mobile_studio import _job_list as mobile_jobs  # Mobile Studio: a build or install runs programs until it ends
    platform_names = {"android": "Android", "ios": "iPhone", "ipados": "iPad", "macos": "Mac"}
    for job in mobile_jobs(service):
        if job.get("status") != "running":
            continue
        doing = {"build": "Building", "install": "Installing", "setup": "Setting up"}.get(job.get("kind"), "Working on")
        where = platform_names.get(job.get("platform"), str(job.get("platform") or "the"))
        stoppable = job.get("kind") != "setup"  # the compiler download checks every byte and can't stop halfway
        items.append(_item("mobile-job:" + str(job["id"]), "jobs", f"Mobile Studio: {doing.lower()} the {where} app",
                           f"{doing} your app in {Path(str(job.get('project') or '')).name or 'its folder'}. "
                           + ("Stop ends every program it started; what was already built is kept." if stoppable else
                              "This download can't stop halfway: it checks every byte and never keeps a half-written file."),
                           state="Working", detail=str(job.get("step") or "")[:160], since=job.get("startedAt"),
                           control={"op": "off", "label": "Stop", "by": "service"} if stoppable else None, pane="app:mobile-studio"))


def _switches(service, items):
    from .neyvia_settings import get as settings_get
    record = settings_get(service)
    settings, revision = record.get("settings") or {}, record.get("revision")
    from .claude_code_mods import settings as mods
    mod = mods(service.bus)
    items.append(_item("switch:claude-mod", "switches", "Neyvia add-on for Claude Code",
                       "Claude Code sessions start with Neyvia's tools, manuals and the live checklist, so they show up here "
                       "and can use Neyvia." if mod.get("available") else
                       "Would give Claude Code sessions Neyvia's tools and manuals, but the add-on isn't installed here: "
                       + str(mod.get("reason") or "not found"), on=mod.get("enabled"),
                       control={"op": "off" if mod.get("enabled") else "on", "label": "Turn off" if mod.get("enabled") else "Turn on", "by": "service"},
                       settings="agents"))
    night = settings.get("nightShift") or {}
    try:
        import sqlite3
        path = Path(service.bus.root) / ".agent_control" / "nightshift.sqlite3"
        queued = 0
        if path.exists():
            with sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2) as db:
                queued = db.execute("SELECT count(*) FROM tasks WHERE status IN ('queued','waiting')").fetchone()[0]
    except Exception:  # noqa: BLE001
        queued = None
    paused = bool(night.get("paused"))
    items.append(_item("switch:nightshift", "switches", "Work on its own takes queued tasks",
                       ("Paused: queued tasks wait until you resume it." if paused else
                        "Works through tasks you queued for it, within the limits you set, and reports in the morning."),
                       on=not paused, state="Paused" if paused else "On",
                       detail="" if queued is None else f"{queued} task{'' if queued == 1 else 's'} queued",
                       control={"op": "settings", "label": "Resume" if paused else "Pause", "by": "settings",
                                "patch": {"nightShift": {"paused": not paused}}, "revision": revision}, settings="nightshift", pane="nightshift"))
    cleanup = settings.get("cleanup") or {}
    items.append(_item("switch:auto-archive", "switches", "Tidy old chats by itself",
                       f"Archives chats left idle for {cleanup.get('noFolderDays', 7)} days (no folder) or "
                       f"{cleanup.get('projectDays', 30)} days (in a project). Archived chats can be restored.",
                       on=cleanup.get("autoArchive"),
                       control={"op": "settings", "label": "Turn off" if cleanup.get("autoArchive") else "Turn on", "by": "settings",
                                "patch": {"cleanup": {"autoArchive": not cleanup.get("autoArchive")}}, "revision": revision}, settings="cleanup"))
    update = settings.get("toolAutoUpdate")
    items.append(_item("switch:cli-updates", "switches", "Keep Claude Code, Codex and OpenCode up to date",
                       {"allow": "Installs new versions of these apps by itself when they come out.",
                        "ask": "Asks you before installing a new version of these apps.",
                        "off": "Never updates these apps; you update them yourself."}.get(update, "Updates for these apps."),
                       on=update == "allow", state={"allow": "On", "ask": "Asks first", "off": "Off"}.get(update, str(update)),
                       control={"op": "settings", "label": "Ask first" if update == "allow" else "Turn on", "by": "settings",
                                "patch": {"toolAutoUpdate": "ask" if update == "allow" else "allow"}, "revision": revision}, settings="updates"))
    local_only = bool(settings.get("localOnly"))
    items.append(_item("switch:local-only", "switches", "Local-only",
                       "Blocks Neyvia's connections to the internet; only models on this PC work. If a program here passes your messages "
                       "on to a model on the internet without saying so, Neyvia cannot tell." if local_only else
                       "When on, Neyvia blocks every connection to the internet and uses only models on this PC.",
                       on=local_only, control={"op": "open", "label": "Change in Settings", "by": "pane"}, settings="privacy"))
    from .neyvia_workspace_tools import danger_mode
    danger = bool(danger_mode(service.bus.root))
    items.append(_item("switch:danger", "switches", "Danger mode",
                       "Agents act without asking first, including on files outside their folder. Turn it off when you are done."
                       if danger else "When on, agents act without asking first. Turn it on in a chat: press the agent's name in the message box, then More settings.",
                       on=danger, control={"op": "off", "label": "Turn off", "by": "service"} if danger else None))
    try:
        from .fading_history import history_setting
        fading = history_setting(service.bus.root)
    except Exception:  # noqa: BLE001
        fading = {}
    if fading:
        on = fading.get("mode") != "full"
        items.append(_item("switch:fading-history", "switches", "Shorter history in long Neyvia chats",
                           "Long Neyvia chats send older steps as short summaries to save tokens (about a fifth fewer). The "
                           "full record stays saved and agents can look back into it." if on else
                           "Off: Neyvia chats send their whole history every turn. Uses more tokens.",
                           on=on, control={"op": "off" if on else "on", "label": "Turn off" if on else "Turn on", "by": "service"}))
    try:
        from .neyvia_suggest import policy as suggest_policy
        take = suggest_policy(service.bus.root).get("take")
    except Exception:  # noqa: BLE001
        take = None
    if take:
        items.append(_item("switch:nightshift-take", "switches", "Work on its own takes safe suggestions",
                           {"auto": "Besides the tasks you give it, it starts suggestions that an agent marked safe and LAYA "
                                    "approved, one at a time, within the limits you set.",
                            "given": "It takes only the suggestions you hand over, in the mode you chose.",
                            "off": "It takes no suggestions."}.get(take, str(take)),
                           on=take == "auto", state={"auto": "On", "given": "Only what you give it", "off": "Off"}.get(take, str(take)),
                           control={"op": "off", "label": "Only what I give it", "by": "service"} if take == "auto" else
                           {"op": "open", "label": "Change in Work on its own", "by": "pane"}, pane="nightshift"))


def _own_plan(service, items):
    """What asks a model by itself, with the person's own plan at Claude or OpenAI. Listed on or off, so it is never a
    surprise in their usage and the switch is found here."""
    import os
    from .chat_sharing import NAMES
    from .neyvia_settings import get as settings_get
    record = settings_get(service)
    recaps = bool((record.get("settings") or {}).get("storyRecaps"))
    stopped = os.environ.get("NEYVIA_SUMMARY_FILL", "1") == "0"  # how this Neyvia was started; no setting changes it
    items.append(_item("switch:story-recaps", "switches", "Recaps of recent chats",
                       "Writes a short recap of your recent Codex chats before you open them, and of other chats only where you allow "
                       "sharing between companies. Uses your own Codex plan, up to 60 recaps a day." if recaps and not stopped else
                       "Off: a chat gets its recap when you open its Story. Turned on, recent chats get theirs beforehand, with "
                       "your own Codex plan.", on=recaps and not stopped,
                       control=None if stopped else {"op": "settings", "label": "Turn off" if recaps else "Turn on", "by": "settings",
                                                     "patch": {"storyRecaps": not recaps}, "revision": record.get("revision")}, settings="privacy"))
    from .waiting_agents import settings as waiting_settings
    waiting = waiting_settings(service.bus.root)
    helper, alone = waiting["enabled"], waiting["answerApprovals"] and waiting["approvalsAlone"]
    items.append(_item("switch:question-helper", "switches", "Answers questions while you are away",
                       "When an agent's question gets no answer, another model checks whether the agent may go on with a choice that can be "
                       "undone. Money, access, taste and anything that leaves this PC wait for you. Uses your own Claude plan." if helper else
                       "Only permission questions: another model checks whether a low-risk step may be allowed once. Every other question waits "
                       "for you. Uses your own Claude plan." if alone else
                       "Off: an agent's question waits for you. Turned on, another model may let the agent go on with a choice that can "
                       "be undone, with your own Claude plan.", on=helper or alone,
                       control={"op": "off" if helper or alone else "on", "label": "Turn off" if helper or alone else "Turn on", "by": "service"}, settings="agents"))
    from .trajectory_judge import DEFAULTS as JUDGE
    from .trajectory_judge.model import receiver
    judge = {**JUDGE, **(service.bus.get("judge.settings", {}) or {})}
    to = receiver(service.bus.root, judge["modelApp"])
    plan = "Uses the model on this PC you chose" if to == "local" else f"Uses your own {'Claude' if to == 'anthropic' else NAMES.get(to, 'model')} plan"
    items.append(_item("switch:side-judge", "switches", "A second look at long work",
                       "While an agent works for a long time, another model checks now and then whether it is still on track. "
                       f"{plan}, at most {judge['maxCalls']} checks for one answer." if judge["enabled"] else
                       "Off: nothing checks long work while it runs. Turned on, another model does now and then. " + plan + ".",
                       on=judge["enabled"], control={"op": "off" if judge["enabled"] else "on",
                                                     "label": "Turn off" if judge["enabled"] else "Turn on", "by": "service"}, settings="agents"))


def _self_improvement(service, items):
    """Nightly self-improvement (plan 36 B6): the owner's policy, off until they turn it on; listed on or off so the
    owner finds the switch here. Turn on is their click; Turn off stops every later run."""
    from .rsi_policy import view
    policy = view(service.bus.root)
    on = bool(policy.get("enabled"))
    hours = policy.get("watchEveryHours")
    detail = []
    if on and policy.get("nextRunAt"):
        when = datetime.fromisoformat(str(policy["nextRunAt"]).replace("Z", "+00:00")).astimezone()
        detail.append("Next run " + when.strftime("%a %d %b, %H:%M"))
    last = policy.get("lastRun") or {}
    if last.get("finishedAt"):
        detail.append("last night: " + ("turned off before it ran" if last.get("skipped") else
                                        f"{len(last.get('proposed') or [])} proposed, {len(last.get('built') or [])} waiting for you in Work on its own"))
    watching = policy.get("watching") or []
    if watching:
        detail.append(f"checking {len(watching)} change{'' if len(watching) == 1 else 's'} it made")
    items.append(_item("switch:rsi-nightly", "switches", "Nightly self-improvement",
                       f"Every night at {policy.get('nightlyAt')} Neyvia looks at what went wrong in normal use, proposes fixes and "
                       f"prepares each one as a task in Work on its own that waits for you to start it. Changes it already made are checked "
                       f"again every {hours} h and undone if their checks fail." if on else
                       "Off: Neyvia does not look for its own weaknesses at night. Turned on, it proposes fixes each night and "
                       "prepares them as tasks in Work on its own that wait for you; nothing changes until you start one.",
                       on=on, state="On" if on else "Off", detail=" · ".join(detail), since=policy.get("changedAt") if on else None,
                       control={"op": "off" if on else "on", "label": "Turn off" if on else "Turn on", "by": "service"}, pane="nightshift"))


def switched_on(service) -> dict:
    items, errors = [], []
    for name, reader in (("services", _services), ("scheduled", _scheduled), ("sharing", _sharing), ("jobs", _jobs), ("switches", _switches),
                         ("own-plan", _own_plan), ("self-improvement", _self_improvement)):
        try:
            reader(service, items)
        except Exception as exc:  # noqa: BLE001 - one unreadable owner never hides the others
            errors.append({"group": name, "error": str(exc)[:300]})
    on = [item for item in items if item["on"]]
    return {"ok": True, "at": _now(), "items": items, "on": len(on), "groups": GROUPS, "errors": errors}


def switch(service, identity: str, on: bool = False) -> dict:
    items = {item["id"]: item for item in switched_on(service)["items"]}
    item = items.get(identity)
    if item is None:
        raise ValueError("Nothing by that id is switched on any more")
    control = item.get("control") or {}
    if control.get("by") != "service":
        raise PermissionError("This is your own setting; change it in Settings (" + str(item.get("settings") or "Settings") + ")")
    kind, _, key = identity.partition(":")
    if kind == "switch" and key == "claude-mod":
        from .claude_code_mods import call as mods
        result = mods(service, "claude.mods", {"enabled": bool(on)})
    elif kind == "switch" and key == "danger":
        # Off from anywhere in one click; on only from a chat's permission menu, where it asks once more.
        if on:
            raise PermissionError("Turn Danger mode on from the permission menu under a chat's message box")
        from .neyvia_workspace_tools import danger_mode_command
        result = {"ok": True, **danger_mode_command(service.bus.root, {"enabled": False})}
    elif kind == "switch" and key == "fading-history":
        # Kept with the PC's state (fading_history.history_setting reads it first), never written into config/.
        path = Path(service.bus.root) / ".agent_control" / "neyvia_context_history.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"history": "fading" if on else "full", "changedAt": _now()}) + "\n", encoding="utf-8")
        result = {"ok": True, "history": "fading" if on else "full"}
    elif kind == "service" and key == "laya":
        from . import laya_host
        if on:
            host = laya_host.restart(service.bus.root)
        else:
            host = laya_host.host_for()
            if host is None:
                raise ValueError("LAYA is not running")
            host.stop()
        result = {"ok": True, "state": host.status().get("state")}
    elif kind == "switch" and key == "rsi-nightly":
        # The owner's nightly self-improvement policy: off is always allowed; on needs the person's own click (or
        # their approval of that exact change when an agent asks; the reply then says approval_required and it stays off).
        from .neyvia_sidebar_cleanup import PERSON_ACTION
        from .rsi_policy import set_policy
        result = set_policy(service, {"enabled": bool(on)}, person=PERSON_ACTION.get())
    elif kind == "switch" and key in {"question-helper", "side-judge"}:
        # Both ask a model with the person's own plan, so only their click turns one on. The second look checks the
        # agents, so no agent turns it off either.
        from .neyvia_sidebar_cleanup import PERSON_ACTION
        if (on or key == "side-judge") and not PERSON_ACTION.get():
            raise PermissionError(f"Only the person can switch this, in What's running: {item['name']}")
        if key == "question-helper":
            from .waiting_agents import save_settings
            result = {"ok": True, "settings": save_settings(service.bus.root, {"enabled": bool(on)})}
        else:
            from .trajectory_judge import service_for as judge_for
            result = {"ok": True, **judge_for(service.bus.root, service.broker()).configure({"enabled": bool(on)})}
    elif on:
        raise ValueError("Only the Claude Code add-on, LAYA, shorter history, questions while you are away and the second look "
                         "can be turned back on from here")
    elif kind == "switch" and key == "nightshift-take":
        from .neyvia_suggest import set_policy
        result = {"ok": True, "policy": set_policy(service.bus.root, {"take": "given"})}
    elif kind == "service" and key == "dictation":
        from .neyvia_dictation import stop
        result = stop(service.bus.root)
    elif kind == "child":
        from . import local_network_policy as policy
        with policy._lock:
            child = policy._idle_children.get(int(key))
        if child is None:
            raise ValueError("That program has already stopped")
        process, name, busy, stop = child
        if busy():
            raise ValueError(name + " is working; wait for it to finish")
        result = {"ok": stop() is not False}
    elif kind == "schedule":
        result = service.schedule("schedule.cancel", {"id": key})
    elif kind == "watch":
        from .neyvia_run_watches import call as watch
        result = watch(service, "watch.cancel", {"id": key})
    elif kind == "share":
        from .neyvia_remote import service_for
        result = service_for(service.bus.root).request("kill", {"sessionId": key})
    elif kind == "using":
        from .neyvia_remote import service_for
        result = service_for(service.bus.root).request("disconnect", {"connectionId": key})
    elif kind == "image-job":
        result = service.call("image.job_cancel", {"id": key})
    elif kind == "evolver-job":
        from .neyvia_evolver import cancel
        result = cancel(service.bus.root, key)
    elif kind == "mobile-job":
        from .neyvia_mobile_studio import stop as mobile_stop
        result = mobile_stop(service, {"job": key})
        if not result.get("ok"):
            raise ValueError(result.get("error") or "That build could not be stopped")
    else:
        raise ValueError("Unknown switched-on item")
    deadline = time.monotonic() + 3
    after = None
    while time.monotonic() < deadline:
        after = {item["id"]: item for item in switched_on(service)["items"]}.get(identity)
        if after is None or bool(after["on"]) == bool(on):
            break
        time.sleep(0.25)
    return {"ok": True, "id": identity, "requested": bool(on), "result": result, "item": after, "on": bool(after and after["on"])}


def call(service, name, args):
    if name == "agents.switched_on":
        return switched_on(service)
    identity = args.get("id")
    if not isinstance(identity, str) or not identity.strip():
        raise ValueError("id is required")
    if name == "agents.switch":
        if "on" in args and type(args["on"]) is not bool:
            raise ValueError("on must be true or false")
        return switch(service, identity, bool(args.get("on", False)))
    if name == "agents.dismiss":
        return dismiss(service, identity)
    if name == "agents.restore":
        return restore(service, identity)
    raise ValueError("Unknown agents action")
