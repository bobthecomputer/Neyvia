"""The host's own check for a change no effect module covers, so `do x(...)` alone is enough for every granted tool.

Before 15 Dec such a change was refused twice: the direct call sent the caller to neyvia.cl, and neyvia.cl answered "no
grounded observer" (267 of 1,194 tool actions). The caller cannot fix that; only the host can. So the host looks for
what the change left behind, without asking anyone to write a goal:

- files the call names: are they there, written since it began;
- the tool's own read-only neighbours (list, get, status ...): does the thing now show, change or go;
- the workspace's event log and the tool family's own store on disk.

What it finds is told as "seen". When nothing outside the tool can be read back, the change is told as "reported": only
the tool's own answer says so. A file the answer names that is not there fails the check. Permission is decided before
this, by the gateway's grants; nothing here widens them.
"""
from __future__ import annotations

from contextvars import copy_context
import json
import os
from pathlib import Path
import re
import threading
import time

LOOK_SECONDS = 4.0
# Neighbours that wait on an app, a browser or another machine: never called just to check someone else's change.
SLOW_FAMILIES = {"agents", "session", "sidebar", "browser", "cua", "devices", "nas", "cloud", "gamedev", "unity", "roblox",
                 "mobile", "remote", "perception", "update", "verify", "usage", "nightshift"}
LOOKS = ("get", "list", "status", "state", "read", "show", "timeline", "board", "jobs", "ledger", "history", "catalog")
WRITES = re.compile(r"(?i)^(out|output|outputs|outputpath|outputdir|saved|savedto|written|wrote|dest|destination|artifact|export|rendered|report)$")
REMOVES = re.compile(r"(?i)(remove|delete|forget|stop|close|cancel|undo|clear|trash|revert|release|dismiss)$")


def _strings(value, depth=0):
    if isinstance(value, str):
        yield value
    elif depth < 6 and isinstance(value, dict):
        for item in value.values():
            yield from _strings(item, depth + 1)
    elif depth < 6 and isinstance(value, (list, tuple)):
        for item in value[:200]:
            yield from _strings(item, depth + 1)


def _path(root, text):
    """The file or folder a string names, or None when it is not a path."""
    if not 2 < len(text) < 400 or "\n" in text or "://" in text or not ("/" in text or "\\" in text or re.search(r"\.\w{1,6}$", text)):
        return None
    try:
        path = Path(text)
        return (path if path.is_absolute() else Path(root) / path).resolve()
    except (OSError, ValueError):
        return None


def _stamp(path):
    try:
        state = path.stat()
        return [state.st_mtime_ns, state.st_size if path.is_file() else -1]
    except (OSError, ValueError):
        return None


def named_files(root, args):
    """The files and folders a call names, with what is there now (plan() shows it before the call runs)."""
    said = []
    for text in dict.fromkeys(_strings(args)):
        path = _path(root, text)
        if path is not None:
            now = _stamp(path)
            said.append(path.name + (' is new' if now is None else ' is there' + ('' if now[1] < 0 else ', ' + str(now[1]) + ' bytes')))
    return ', '.join(said[:4])


def _store(root, name):
    """The newest write in the tool family's own folder or file under Neyvia's state, over a small bound."""
    family = name.removeprefix("neyvia.").split(".")[0].replace("_", "-")
    newest, left = 0, 400
    for base in (Path(root) / ".neyvia", Path(root) / ".agent_control"):
        try:
            entries = [entry for entry in os.scandir(base) if entry.name.replace("_", "-").lower().startswith(family)]
        except OSError:
            continue
        while entries and left:
            entry, left = entries.pop(), left - 1
            try:
                newest = max(newest, entry.stat().st_mtime_ns)
                if entry.is_dir(follow_symlinks=False):
                    entries.extend(os.scandir(entry.path))
            except OSError:
                continue
    return newest


def _neighbours(protocol, name, known):
    """Read-only tools beside this one that can be called with what is known, the most exact first."""
    family = name.rsplit(".", 1)[0] + "."
    if name.removeprefix("neyvia.").split(".")[0] in SLOW_FAMILIES or family == "neyvia.":
        return []
    rows = []
    for tool, spec in protocol.gateway.native._specs.items():
        verb = tool.rsplit(".", 1)[-1]
        if tool == name or not tool.startswith(family) or tool.count(".") != name.count(".") or verb not in LOOKS:
            continue
        needs = spec.input_schema.get("required") or []
        if (spec.mutability_class not in {"read", "none"} or protocol._mutating(tool, {}) or not set(needs) <= set(known)
                or protocol.scope is not None and tool not in protocol.scope):
            continue
        rows.append((-len(needs), LOOKS.index(verb), tool, {key: known[key] for key in needs}))
    return [(tool, args) for _, _, tool, args in sorted(rows)[:2]]


def _look(protocol, tool, args):
    """One neighbour's answer, or None when it fails or takes longer than LOOK_SECONDS."""
    from .protocol import unwrap
    held = []

    def read():
        try:
            held.append(unwrap(protocol.action_output(tool, protocol.gateway.call_native(tool, args))))
        except Exception:  # noqa: BLE001 - a neighbour that cannot answer is no evidence either way
            pass
    thread = threading.Thread(target=copy_context().run, args=(read,), name="cl-look " + tool, daemon=True)
    thread.start()
    thread.join(LOOK_SECONDS)
    return held[0] if held else None


def _known(args, value=None):
    """What a neighbour can be asked with: the call's own scalar arguments and the ids its answer gave."""
    known = {key: item for key, item in args.items() if isinstance(item, (str, int)) and not isinstance(item, bool)}
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and (key == "id" or key.endswith("Id")):
                known.setdefault(key, item)
                known.setdefault("id", item)
            elif isinstance(item, dict) and isinstance(item.get("id"), str):
                known.setdefault("id", item["id"])
    return known


def _rows_with(value, subject):
    """The smallest records that mention the subject, as text."""
    found = []

    def walk(item):
        if isinstance(item, dict):
            before = len(found)
            for child in item.values():
                if isinstance(child, (dict, list)):
                    walk(child)
            if len(found) == before and any(subject == child or isinstance(child, str) and subject in child for child in item.values()
                                            if not isinstance(child, (dict, list))):
                found.append(json.dumps(item, sort_keys=True, default=str, ensure_ascii=False))
        elif isinstance(item, list):
            for child in item:
                walk(child) if isinstance(child, (dict, list)) else (found.append(str(child)) if child == subject else None)
    walk(value)
    return found


def _events(protocol):
    from ..ui_command_bus import bus_for
    with bus_for(protocol.gateway.root).connect() as db:
        return db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]


def _new_events(protocol, since):
    from ..ui_command_bus import bus_for
    with bus_for(protocol.gateway.root).connect() as db:
        return [" ".join(str(cell) for cell in tuple(row)) for row in db.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT 60", (since,))]


def snapshot_for(protocol, name, args):
    root = protocol.gateway.root
    files = {str(path): _stamp(path) for path in (_path(root, text) for text in list(_strings(args))[:60]) if path}
    looks = [(tool, asked, _look(protocol, tool, asked)) for tool, asked in _neighbours(protocol, name, _known(args))]
    return {"files": files, "looks": looks, "events": _events(protocol), "store": _store(root, name), "began": time.time_ns(), "seen": []}


def _written(protocol, args, value, before):
    """(what was written, what the answer names that is not there)."""
    root, seen, missing = protocol.gateway.root, [], []
    named = []
    if isinstance(value, dict):
        named = [(key, item) for key, item in value.items() if isinstance(item, str) and WRITES.match(key)]
        named += [(key, item) for key, items in value.items() if WRITES.match(key) and isinstance(items, (list, dict)) for item in _strings(items)]
    places = {text: None for text in [*_strings(args), *_strings(value)][:400]}
    for text in places:
        path = _path(root, text)
        now = _stamp(path) if path else None
        if now and now != before["files"].get(str(path)) and now[0] >= before["began"] - 2_000_000_000:
            said = "folder" if now[1] < 0 else str(now[1]) + " bytes"
            seen.append(f"{path} written ({said})")
    busy = isinstance(value, dict) and str(value.get("status") or value.get("state") or "").lower() in {"running", "queued", "pending", "started", "starting"}
    for _, text in named:
        path = _path(root, text)
        if path and not busy and path.suffix and _stamp(path) is None:
            missing.append(str(path))
    return seen, missing


def observe(protocol, name, args, value, before):
    """Fill before["seen"] and answer False only when the change's own answer is contradicted."""
    seen, missing = _written(protocol, args, value, before)
    if missing and not REMOVES.search(name):
        before["missing"] = missing
        return False
    known = _known(args, value)
    subjects = [text for text in dict.fromkeys([*[v for k, v in known.items() if isinstance(v, str)], *[str(v) for v in known.values()]])
                if 3 <= len(text) <= 300]
    if not seen:
        old = {(tool, json.dumps(asked, sort_keys=True, default=str)): answer for tool, asked, answer in before["looks"]}
        for tool, asked in _neighbours(protocol, name, known):
            now, was = _look(protocol, tool, asked), old.get((tool, json.dumps(asked, sort_keys=True, default=str)))
            if now is None:
                continue
            for subject in subjects:
                after, earlier = _rows_with(now, subject), _rows_with(was, subject) if was is not None else []
                if after and after != earlier:
                    seen.append(f"{tool.removeprefix('neyvia.')} now shows {json.dumps(subject[:80], ensure_ascii=False)}")
                elif earlier and not after:
                    seen.append(f"{tool.removeprefix('neyvia.')} no longer shows {json.dumps(subject[:80], ensure_ascii=False)}")
                else:
                    continue
                break
            if seen:
                break
    if not seen:
        event = next((row for row in _new_events(protocol, before["events"]) if any(subject in row for subject in subjects)), None)
        if event:
            seen.append("the workspace log has it: " + " ".join(event.split())[:140])
    if not seen and _store(protocol.gateway.root, name) > max(before["store"], before["began"] - 2_000_000_000):
        seen.append("its own store was written")
    before["seen"] = seen[:4]
    return True


def checks_for(protocol, name, args):
    row = {"name": "seen", "observer": True, "effect": True, "host": True, "observerTool": "host", "subject": {"tool": name},
           "subjectKey": name + ":" + json.dumps(args, sort_keys=True, default=str)[:300]}

    def check(arguments, value, before):
        if "checked" not in before:  # done() asks again later; the evidence was read when the change ran
            before["checked"] = observe(protocol, name, arguments, value, before)
            before["looks"] = []  # compared once; the neighbours' whole answers do not belong in the saved task
        row["name"] = "seen" if before["seen"] else "missing" if before.get("missing") else "reported"
        return before["checked"]
    row["check"] = check
    return [row]


def told(before):
    """What the host saw, as one plain line."""
    if before.get("missing"):
        return "its answer names " + ", ".join(before["missing"][:3]) + ", which is not there"
    if before.get("seen"):
        return "; ".join(before["seen"])
    return "only its own answer says so; nothing outside the tool could be read back"
