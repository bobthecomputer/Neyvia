"""One destination policy for the composer, CLI tools and every chat adapter.

Preview is read-only. Creation happens only when the broker admits a send, and
the request id retains the chosen destination across retries.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections import Counter
from datetime import date
from pathlib import Path

from ..platform_config import default_projects_folder, known_folder
from .registry import ConnectedError

MODES = ("none", "match", "new")
DEFAULTS = {"mode": "none", "root": str(default_projects_folder())}
SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "mode": {"type": "string", "enum": list(MODES)}, "root": {"type": "string", "maxLength": 2000}}}
_SKIP = re.compile(r"^(?:\..*|scratch.*|proof.*|test.*|tmp.*|temp.*|artifacts?|capacity|staging|nx17-.*|.*worktrees?)$", re.I)
_STOP = set("the a an and or to in on for with of is it this that my your make build create working project folder chat question please about what how can new use update fix add want need help don't choose files file tools tool code reply exactly without modify explain existing user mentioned task only change changes run start test testing proof setting settings".split())


def validate(current, patch):
    if not isinstance(patch, dict) or set(patch) - {"mode", "root"}:
        raise ValueError("Folder choices have a mode and a parent folder only.")
    value = {**DEFAULTS, **current, **patch}
    if value["mode"] not in MODES:
        raise ValueError("Choose No folder, Best matching folder or New folder.")
    root = value["root"]
    if not isinstance(root, str) or not root.strip() or len(root) > 2000 or not Path(root).expanduser().is_absolute():
        raise ValueError("Choose an absolute parent folder for new chats.")
    value["root"] = str(Path(root).expanduser().resolve())
    return value


def _system_places():
    """Where the system keeps itself. A folder for chats there cannot be made, or gets lost among the system's own."""
    if os.name == "nt":
        drive = os.environ.get("SystemDrive", "C:") + "\\"
        named = (os.environ.get(name) for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"))
        return Path(drive), [Path(place) for place in (*named, drive + "Windows") if place]
    return Path("/"), [Path(place) for place in (
        "/bin", "/sbin", "/usr", "/etc", "/dev", "/proc", "/sys", "/boot", "/lib", "/lib64", "/System", "/Library", "/Applications", "/cores",
        "/private/etc", "/var/db", "/var/log", "/var/root", "/var/lib", "/var/run")]


def choose(current, patch):
    """What the person saves now. A place that was saved before this check stays and goes on working as it did."""
    value = validate(current, patch)
    root = Path(value["root"])
    top, places = _system_places()
    own = [Path.home().resolve(), Path("/usr/local").resolve()]
    if ("root" in patch and value["root"] != validate({}, current)["root"]
            and (_key(root) == _key(top) or not any(root.is_relative_to(place) for place in own)
                 and any(Path(_key(root)).is_relative_to(_key(place)) for place in places))):
        raise ValueError(f"{root} belongs to the system. Choose a folder of your own for new chats, for example {DEFAULTS['root']}.")
    return value


def preferences(root):
    from ..ui_command_bus import bus_for
    return validate({}, (bus_for(root).get("settings", {}) or {}).get("newChatFolder", {}))


def _key(path):
    return os.path.normcase(str(Path(path).resolve()))


def _tokens(text):
    # Camel-case and punctuation both separate words; numbered project names stay intact.
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))
    return set(t for t in re.findall(r"[^\W_]+", text.casefold()) if len(t) > 2 and t not in _STOP)


def _candidates(broker, words):
    from ..ui_command_bus import bus_for
    from .folders import projects_root
    bus = bus_for(broker.root)
    rows = {}
    for path, item in (bus.get("projects", {}) or {}).items():
        if isinstance(item, dict):
            rows[path] = {"name": item.get("name") or Path(path).name, "titles": []}
    with broker._lock:
        summaries = list(broker._summaries.values())
        for _, cached in broker._list_cache.values():
            summaries.extend(cached)
    saved = bus.get("sessions", {}) or {}
    busy = [Path(r["workspaceRoot"]).resolve() for r in broker.store.active() if r.get("workspaceRoot")]
    from ..neyvia_awareness import board_list
    for claim in board_list(broker.root)["claims"]:
        if not claim["stale"]:
            busy.extend(Path(p).resolve() if Path(p).is_dir() else Path(p).resolve().parent for p in claim["files"])
    for row in summaries:
        if row.host_device_id and row.host_device_id != broker.host["deviceId"]:
            continue
        path = (saved.get(row.id) or {}).get("executionFolder") or row.cwd
        if not path:
            continue
        item = rows.setdefault(path, {"name": Path(path).name, "titles": []})
        if len(item["titles"]) < 12:
            item["titles"].append(row.title or "")
        if row.status in {"working", "running", "waiting"}:
            busy.append(Path(path).resolve())
    parent = projects_root()
    if parent.is_dir():
        for child in list(parent.iterdir())[:300]:
            if child.is_dir():
                rows.setdefault(str(child), {"name": child.name, "titles": []})
    result, seen, shown = [], set(), [known_folder(name) for name in ("Documents", "Downloads", "Desktop")]
    # Read only local candidates; abandoned UNC/WSL chat paths can block for a
    # network timeout. Name/title cues come before bounded document inspection.
    ranked = sorted(rows.items(), key=lambda entry: (-len(words & _tokens(Path(entry[0]).name + " " + entry[1]["name"])),
                                                    -len(words & _tokens(" ".join(entry[1]["titles"])))))
    for raw, item in ranked[:160]:
        lexical = Path(raw)
        if not lexical.is_absolute() or str(raw).startswith(("\\\\", "//")) or any(_SKIP.fullmatch(part) for part in lexical.parts):
            continue
        if any(_tokens(part) & {"scratch", "fixture", "fixtures", "temp", "tmp", "staging"} or re.search(r"(?:^|[-_])proof(?:[-_]|$)", part, re.I) for part in lexical.parts):
            continue
        if re.search(r"[\\/]Documents[\\/]Codex[\\/]", str(raw), re.I):
            continue  # Codex-managed disposable task homes, not user project folders.
        path = lexical.resolve()
        if path in {Path.home().resolve(), projects_root().resolve(), Path.home() / "Documents", Path.home() / "Downloads", Path.home() / "Desktop",
                    *shown} or path.parent == path:
            continue
        key = _key(path)
        if key in seen or not path.is_dir() or any(_SKIP.fullmatch(part) for part in path.parts):
            continue
        seen.add(key)
        # A .git file denotes a linked worktree. Never auto-route into it.
        if (path / ".git").is_file() or any(path == b or path.is_relative_to(b) or b.is_relative_to(path) for b in busy):
            continue
        names = _tokens(path.name + " " + item["name"])
        titles = _tokens(" ".join(item["titles"]))
        docs = set()
        for filename in ("README.md", "README", "MANUAL.md"):
            doc = path / filename
            if doc.is_file() and not doc.is_symlink():
                try:
                    with doc.open(encoding="utf-8", errors="replace") as stream:
                        docs |= _tokens(stream.read(16000))
                except OSError:
                    pass
        result.append({"path": str(path), "name": item["name"], "names": names, "titles": titles, "docs": docs})
        if len(result) >= 80:
            break
    return result


def _match(broker, message):
    words = _tokens(message)
    if not words:
        return None
    candidates = _candidates(broker, words)
    frequency = Counter(word for row in candidates for word in row["names"] | row["titles"] | row["docs"])
    ranked = []
    for row in candidates:
        name_hits = {w for w in words & row["names"] if len(w) >= 4 or any(c.isdigit() for c in w)}
        rare = {w for w in words & (row["titles"] | row["docs"]) if frequency[w] == 1}
        # Names provide a clear cue; otherwise require two independent, distinctive words.
        score = sum(8 if frequency[w] == 1 else 4 for w in name_hits) + 2 * len(rare)
        if name_hits or len(rare) >= 2:
            ranked.append((score, row, sorted(name_hits or rare)))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]["path"]))
    if not ranked or ranked[0][0] < 4 or len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 3:
        return None
    _, row, hits = ranked[0]
    return {"path": row["path"], "name": row["name"], "reason": "matched from '" + "', '".join(hits[:3]) + "'"}


CANNOT_MAKE = ("Neyvia cannot make folders in the place you chose for new chats. Check that it is connected and that you may "
               "write there, or choose another one in Settings, Basics, When I don't choose a folder.")


def _cannot_make(folder):
    """Whether making this folder would certainly fail now. Nothing is made to find out."""
    if str(folder).startswith("\\\\"):
        return False  # a network folder can take a long time to answer
    nearest = Path(folder)
    try:
        while not nearest.exists() and nearest.parent != nearest:
            nearest = nearest.parent
        return not nearest.is_dir() or not os.access(nearest, os.W_OK | os.X_OK)
    except OSError:  # a folder on the way may not be opened, or a name is too long
        return True


def preview(broker, app, message, request_id, *, cwd=None, mode=None):
    from .projectless import _chats_base
    from .registry import normalize_app
    app = normalize_app(app or "neyvia")
    prefs = preferences(broker.root)
    mode = mode or prefs["mode"]
    if mode not in MODES:
        raise ConnectedError("invalid_folder_mode", "Choose No folder, Best matching folder or New folder.")
    if cwd:
        path = Path(cwd).expanduser().resolve()
        if not path.is_dir():
            raise ConnectedError("invalid_cwd", "That folder is no longer here. Choose another folder.")
        return {"mode": "chosen", "path": str(path), "name": path.name, "reason": "chosen by you", "private": False}
    if mode == "match" and str(message or "").strip():
        match = _match(broker, message)
        if match:
            return {"mode": mode, **match, "private": False}
    if mode == "new":
        slug = "-".join(re.findall(r"[^\W_]+", str(message).casefold())[:7])[:56].strip("-") or "quick-chat"
        suffix = hashlib.sha256(str(request_id).encode()).hexdigest()[:6]
        path = Path(prefs["root"]) / f"{date.today().isoformat()}-{slug}-{suffix}"
        return {"mode": mode, "path": str(path), "name": path.name, "reason": "new folder under " + prefs["root"], "private": False,
                **({"warning": CANNOT_MAKE} if _cannot_make(path.parent) else {})}
    # Same derivation as projectless.home, without mkdir: typing must never create folders.
    base = _chats_base(str(broker.root))
    if base is None:
        raise ConnectedError("no_chat_folder", "Private chat storage points outside Neyvia's files.")
    name = hashlib.sha256((str(app) + "\0" + str(request_id)).encode()).hexdigest()[:24]
    return {"mode": mode, "path": str(base / name), "name": "No folder", "private": True,
            "reason": "no clear, available match; using a private chat folder" if mode == "match" else "private chat folder managed by Neyvia"}


def resolve(broker, app, message, request_id, *, cwd=None, mode=None, route_id=None, expected_path=None):
    from ..ui_command_bus import bus_for
    from .projectless import home
    bus = bus_for(broker.root)
    identity = "chat.folder." + hashlib.sha256(str(request_id).encode()).hexdigest()
    intent = hashlib.sha256(json.dumps([app, cwd, message, mode, route_id, expected_path], ensure_ascii=False).encode()).hexdigest()
    with broker._lock:
        saved = bus.get(identity)
        if saved:
            if saved["intent"] != intent:
                raise ConnectedError("request_id_conflict", "This request already chose a destination for a different message.", 409)
            return saved["route"]
        route = preview(broker, app, message, route_id or request_id, cwd=cwd, mode=mode)
        if expected_path and _key(expected_path) != _key(route["path"]):
            raise ConnectedError("folder_changed", "The announced folder is no longer available. Check the destination and send again.", 409)
        path = Path(route["path"])
        if route["private"]:
            route["path"] = home(broker.root, app, route_id or request_id)
            if app == "claude-code":
                from .claude_trust import trust_folder
                if not trust_folder(route["path"]):
                    raise ConnectedError("folder_trust", "The private chat folder is ready, but Claude Code's folder access could not be saved. Check access to its settings before retrying.")
        elif route["mode"] == "new":
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                there = path.exists()
            except OSError as exc:
                raise ConnectedError("folder_unavailable", CANNOT_MAKE) from exc
            marker = path / ".neyvia-project.json"
            if there:
                try:
                    owned = not path.is_symlink() and json.loads(marker.read_text(encoding="utf-8")).get("request") == identity
                except (OSError, ValueError):
                    owned = False
                if not owned:
                    raise ConnectedError("folder_exists", "That new folder already exists. Choose another destination so nothing is overwritten.", 409)
            else:
                try:
                    path.mkdir()
                    marker.write_text(json.dumps({"name": path.name, "createdBy": "neyvia", "request": identity}), encoding="utf-8")
                except OSError as exc:
                    # A folder made without its marker would read as somebody else's on the next try.
                    for undo in (marker.unlink, path.rmdir):
                        try:
                            undo()
                        except OSError:
                            pass
                    raise ConnectedError("folder_unavailable", CANNOT_MAKE) from exc
            from .claude_trust import trust_folder
            if not trust_folder(path):
                raise ConnectedError("folder_trust", "Neyvia made the folder but could not save Claude Code's trust. Check access to its settings before retrying.")
            bus.update("projects", {str(path): {"path": str(path), "name": path.name}})
        bus.put(identity, {"intent": intent, "route": route})
        return route


def must_be_there(root, cwd):
    """A chat works in its own folder. One that is gone is never made again: the agent would work in an empty folder with
    the old name while the person's files lie somewhere else (seen 24 Dec after a rename)."""
    from .projectless import owns
    if not cwd or not os.path.isabs(cwd):
        return
    try:
        if stat.S_ISDIR(os.stat(cwd).st_mode):
            return
    except (FileNotFoundError, NotADirectoryError):
        pass
    except (OSError, ValueError):
        return  # it does not say that it is gone
    if owns(root, cwd):
        return  # Neyvia's own private chat folder
    try:
        from ..folder_moves import place_now
        found = place_now(root, cwd)
    except Exception:  # noqa: BLE001 - the answer is the same without it
        found = None
    raise ConnectedError("folder_gone", f"The folder of this chat, {cwd}, is not there. It was renamed, moved or deleted, or its disk is not "
                         "connected. Nothing was sent. " + (f"It looks like it is {found} now. " if found else "")
                         + "Choose the folder at the message box, then send again.", 409, folder=str(cwd),
                         **({"foundAt": str(found)} if found else {}))


def needs_yes(service, session_id, target):
    """An agent below Full access that moves a chat with writing rights to another folder asks the person for that folder
    first, as one that starts a chat there does. The card that waits, their no, or None."""
    from .. import folder_rights
    if not target or not folder_rights.asks_first(service.bus.root):
        return None
    from .program_rights import own_mode
    broker = service.broker()
    session_id = broker.settled_id(session_id)
    named = folder_rights.right(own_mode(broker._own_turn(session_id)) or "")
    path = service.safe_path(target)
    if named is None or not path.is_dir():
        return None
    own = broker.require_summary(session_id).cwd
    if not folder_rights.outside(broker.root, path, own, folder_rights.turn_folder(broker, session_id, own)):
        return None
    return folder_rights.ask(service, path, named, {"id": session_id})


def change_folder(broker, session_id, target):
    """Change execution as well as sidebar placement; never relocate existing files."""
    from ..ui_command_bus import bus_for
    from .projectless import home, owns
    session_id = broker.settled_id(session_id)
    summary = broker.require_summary(session_id)
    with broker._lock:
        # A chat that is still starting is in a turn too: that turn has its folder already.
        if any(session_id in (run.get("sessionId"), run.get("pendingSessionId")) for run in broker.store.active()):
            raise ConnectedError("chat_busy", "Wait for this reply to finish before changing its next working folder.", 409)
        path = Path(target).expanduser().resolve() if target else Path(home(broker.root, summary.app, "move:" + session_id))
        if not path.is_dir():
            raise ConnectedError("invalid_cwd", "Choose an existing folder on this PC.")
        private = owns(broker.root, str(path))
        if private and summary.app == "claude-code":
            from .claude_trust import trust_folder
            if not trust_folder(path):
                raise ConnectedError("folder_trust", "Claude Code's access to this private chat folder could not be saved. Your current folder is unchanged.")
        bus = bus_for(broker.root)
        if not private:
            bus.update_row("projects", str(path), {"name": path.name, "path": str(path)})  # the person's own choices for it stay
        patch = {"executionFolder": str(path), "project": None if private else str(path)}
        bus.update_row("sessions", session_id, patch)
        broker._publish({"type": "session.updated", "session": {**summary.public(), "cwd": str(path), "project": patch["project"]}})
        bus.emit("session.moved", {"id": session_id, **patch, "folder": str(path)})
        return {"ok": True, "id": session_id, "path": str(path), "private": private,
                "message": "Next messages run here. Existing files stay where they are."}


def choose_folder(broker, session_id, target):
    """The person changes the folder of a chat. When its earlier one is gone they are asked whether its notes come along."""
    from ..folder_moves import asked_for_chat
    before = broker.require_summary(broker.settled_id(session_id)).cwd
    answer = change_folder(broker, session_id, target)
    asked = None if answer["private"] else asked_for_chat(broker, answer["id"], before, answer["path"])
    if asked and asked.get("approvalId"):
        answer["message"] += " Neyvia asks you whether its notes of the earlier folder come along."
        answer["notesQuestion"] = asked["approvalId"]
    return answer


def observe(broker, request_id, wait_seconds=0):
    """An observer of a real provider run, not a caller-supplied success receipt."""
    import time
    from .projectless import owns
    from .runs import ACTIVE_STATES
    deadline = time.monotonic() + min(120, max(0, int(wait_seconds)))
    while True:
        run = broker.get_run(request_id)
        if run["state"] not in ACTIVE_STATES or time.monotonic() >= deadline:
            break
        time.sleep(.5)
    sid = run.get("sessionId") or run.get("pendingSessionId")
    page = broker.read(sid, recent=True, limit=80) if sid else {}
    summary = broker.require_summary(sid) if sid else None
    path = summary.cwd if summary else run.get("workspaceRoot")
    replies = [str((item.get("data") or {}).get("text") or "") for item in page.get("items", []) if item.get("kind") == "assistant"]
    return {"requestId": request_id, "runId": run["runId"], "sessionId": sid, "state": run["state"],
            "path": path, "startedPath": run.get("workspaceRoot"), "private": owns(broker.root, path),
            "projectMarker": bool(path and (Path(path) / ".neyvia-project.json").is_file()),
            "route": run.get("folderRoute"), "reply": "\n".join(replies)[-12000:], "error": run.get("error")}
