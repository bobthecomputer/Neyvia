"""Project OpenCode's saved native parts without losing tools or edit receipts."""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from pathlib import Path

from ..state_recovery import database_address
from .model import Item
from .transparency import bounded_text, normalize_item, reasoning_data


_ACTIVITY: dict[str, tuple[tuple, dict]] = {}
_ACTIVITY_LOCK = threading.Lock()


def _stamp_of(database: Path) -> tuple:
    """The database and its write-ahead log as (size, mtime) pairs: any committed write changes one of them."""
    out = []
    for path in (database, database.with_name(database.name + "-wal")):
        try:
            info = path.stat()
            out.append((info.st_size, info.st_mtime_ns))
        except OSError:
            out.append(None)
    return tuple(out)


def activity_times(database: Path) -> dict[str, tuple[str | None, str | None, str | None]]:
    """Message/part clocks from either side, not the session's rename clock.

    The scan reads every message's JSON, so it runs again only when OpenCode has written since the last one; every
    sidebar listing used to repeat it (10 Dec: the second busiest path of the idle service)."""
    key, stamp = str(database), _stamp_of(database)
    with _ACTIVITY_LOCK:
        cached = _ACTIVITY.get(key)
        if cached is not None and cached[0] == stamp:
            return dict(cached[1])
    result = _activity_times(database)
    if result:
        with _ACTIVITY_LOCK:
            _ACTIVITY[key] = (stamp, result)
    return dict(result)


def _activity_times(database: Path) -> dict[str, tuple[str | None, str | None, str | None]]:
    from ..external_chat_inventory import _stamp
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            def clock(value):
                return value if isinstance(value, (int, float)) else 0  # one odd time must not stop the whole list
            messages = {sid: [max(clock(created), clock(updated)), user, assistant] for sid, created, updated, user, assistant in conn.execute(
                "SELECT session_id, MAX(time_created), MAX(time_updated), "
                "MAX(CASE WHEN json_extract(data, '$.role')='user' THEN time_created END), "
                "MAX(CASE WHEN json_extract(data, '$.role')='assistant' THEN time_created END) FROM message GROUP BY session_id")}
            for sid, created, updated in conn.execute("SELECT session_id, MAX(time_created), MAX(time_updated) FROM part GROUP BY session_id"):
                if sid in messages:
                    messages[sid][0] = max(messages[sid][0], clock(created), clock(updated))
            return {sid: (_stamp(last), _stamp(user) if user else None, _stamp(assistant) if assistant else None)
                    for sid, (last, user, assistant) in messages.items()}
    except (sqlite3.Error, OSError):
        return {}  # older schemas retain their reported session timestamp


def latest_model(database: Path, native_id: str) -> str | None:
    """Model identity from this session's own saved assistant metadata."""
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            for (raw,) in conn.execute('SELECT data FROM message WHERE session_id=? ORDER BY time_created DESC', (native_id,)):
                info = json.loads(raw)
                if info.get("role") == "assistant" and info.get("modelID") and info.get("providerID"):
                    return str(info["providerID"]) + "/" + str(info["modelID"])
    except (sqlite3.Error, OSError, ValueError, TypeError):
        pass
    return None


def providers_used(session_id: str) -> list[str]:
    """Every provider this session's messages named: a chat may have changed models on the way."""
    from ..external_chat_inventory import opencode_database
    from .registry import parse_session_id
    parsed = parse_session_id(session_id)
    database = opencode_database(parsed[2]) if parsed else None
    if database is None or not database.is_file():
        return []
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            return [str(name) for (name,) in conn.execute(
                "SELECT DISTINCT coalesce(json_extract(data, '$.providerID'), json_extract(data, '$.model.providerID')) "
                "FROM message WHERE session_id=?", (parsed[2],)) if name]
    except (sqlite3.Error, OSError):
        return []


def _opencode_limit(provider: str, model: str) -> dict:
    """The model's limits from OpenCode's own copy of the models.dev catalog (~/.cache/opencode/models.json)."""
    path = Path.home() / ".cache" / "opencode" / "models.json"
    try:
        stamp = path.stat().st_mtime_ns
        if _LIMITS.get("stamp") != stamp:
            _LIMITS.clear()
            _LIMITS.update(stamp=stamp, catalog=json.loads(path.read_text(encoding="utf-8")))
        limit = ((_LIMITS["catalog"].get(provider) or {}).get("models", {}).get(model) or {}).get("limit")
        return limit if isinstance(limit, dict) else {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


_LIMITS: dict = {}


def saved_context(database: Path, native_id: str):
    """What fills this chat's context now, from OpenCode's own figures: the latest step's tokens, the model's window
    from models.dev, and OpenCode's auto-compact point (window minus the reply reserve, at most 32k).
    An empty ContextUsage when nothing was saved yet."""
    from .context_parts import opencode_parts
    from .model import ContextUsage
    from ..external_chat_inventory import _stamp
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            row = conn.execute('''SELECT p.data, m.data, p.time_created FROM part p JOIN message m ON m.id=p.message_id
                WHERE p.session_id=? AND json_extract(p.data,'$.type')='step-finish'
                ORDER BY p.time_created DESC, p.id DESC LIMIT 1''', (native_id,)).fetchone()
        if row is None:
            return ContextUsage()
        part, message, created = json.loads(row[0]), json.loads(row[1]), row[2]
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return ContextUsage()
    used, parts = opencode_parts(part.get("tokens"))
    if message.get("summary") and isinstance(part.get("tokens"), dict):
        # The last step was OpenCode's compaction summary: what stays in context is the summary it wrote.
        output = part["tokens"].get("output")
        used, parts = (output if type(output) is int and output > 0 else None), None
    if not used:
        return ContextUsage()
    limit = _opencode_limit(str(message.get("providerID") or ""), str(message.get("modelID") or ""))
    window = limit.get("context") if type(limit.get("context")) is int and limit["context"] > 0 else None
    output = limit.get("output") if type(limit.get("output")) is int and limit["output"] > 0 else 32_000
    return ContextUsage(used_tokens=used, window_tokens=window,
                        auto_compact_tokens=window - min(output, 32_000) if window and window > 32_000 else None,
                        source="OpenCode saved step usage", updated_at=_stamp(created) or None,
                        window_source="models.dev (OpenCode)" if window else None, parts=parts)


def tool_output(database: Path, native_id: str, item_id: str) -> str | None:
    """Exact saved native output for either a part id or a streamed ACP call id."""
    suffix = item_id.rsplit("#", 1)[-1] if "#" in item_id else item_id.split(":", 1)[-1]
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            rows = conn.execute('SELECT p.id,p.data FROM part p JOIN message m ON m.id=p.message_id WHERE m.session_id=? AND (p.id=? OR json_extract(p.data,\'$.callID\')=?)',
                                (native_id, suffix, suffix))
            for _, raw in rows:
                part = json.loads(raw)
                if part.get("type") == "tool":
                    state = part.get("state") or {}
                    return str(state.get("error") or state.get("output") or "")
    except (sqlite3.Error, OSError, ValueError):
        return None
    return None


# Projected items per chat, reused while the chat's saved rows are unchanged. Big OpenCode chats hold
# thousands of parts (100+ MB); re-parsing them on every poll starved the service.
_CACHE: "OrderedDict[tuple[str, str, str], tuple[tuple, list[Item]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_SIZE = 12


def _fingerprint(database: Path, native_id: str) -> tuple | None:
    """Row counts and last-update times of the chat's messages and parts: changes whenever OpenCode saves to it."""
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            parts = conn.execute("SELECT count(*), max(time_updated), max(time_created) FROM part WHERE session_id=?", (native_id,)).fetchone()
            messages = conn.execute("SELECT count(*), max(time_updated), max(time_created) FROM message WHERE session_id=?", (native_id,)).fetchone()
            return tuple(parts) + tuple(messages)
    except (sqlite3.Error, OSError):
        return None  # an older schema (no part.session_id / time_updated) is simply read every time


def read_items(database: Path, native_id: str, session_id: str) -> list[Item] | None:
    """None means an older schema: the caller keeps its legacy message reader."""
    if not database.is_file():
        return None
    key = (str(database), native_id, session_id)
    mark = _fingerprint(database, native_id)
    if mark is not None:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit and hit[0] == mark:
                _CACHE.move_to_end(key)
                return deepcopy(hit[1])
    items = _read_items(database, native_id, session_id)
    if mark is not None and items is not None:
        with _CACHE_LOCK:
            _CACHE[key] = (mark, deepcopy(items))
            _CACHE.move_to_end(key)
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
    return items


OVERWRITTEN = "OpenCode does not record what a file held before it wrote the whole file, so it cannot be put back."


def _written(tool: str, inputs: dict, meta: dict) -> list[dict]:
    """The files of a tool call that has no diff of its own: a whole file, several files of one patch, or the texts before
    and after that older versions kept."""
    from ..chat_changes import change_data

    def of(path, before, after):
        try:
            before, after = (None if text is None else text.encode() for text in (before, after))
        except UnicodeEncodeError:  # half of a character, which no file holds
            return None
        row = change_data(str(path), before, after, tool)
        return row and {**row, "provider": "opencode"}

    found = []
    if tool == "write" and isinstance(inputs.get("content"), str) and inputs.get("filePath") and not meta.get("diff"):
        path = meta.get("filepath") or inputs["filePath"]
        found.append(of(path, None, inputs["content"]) if meta.get("exists") is False else
                     {"files": [{"path": str(path), "kind": "update"}], "patch": None, "truncated": False, "reason": OVERWRITTEN})
    for row in (meta.get("files") if tool == "apply_patch" and isinstance(meta.get("files"), list) else []):
        path = isinstance(row, dict) and (row.get("filePath") or row.get("relativePath"))
        if not path:
            continue
        before, after, kind = row.get("before"), row.get("after"), row.get("type")
        if isinstance(before, str) and isinstance(after, str) and not row.get("movePath"):
            found.append(of(path, None if kind == "add" else before, None if kind == "delete" else after))
        else:
            patch, truncated = bounded_text(str(row.get("patch") or row.get("diff") or ""))
            found.append({"files": [{"path": str(row.get("movePath") or path), "kind": {"add": "create", "delete": "delete"}.get(kind, "update")}],
                          "patch": patch or None, "truncated": truncated,
                          **({"reason": "This edit also moved the file, so undo it by hand."} if row.get("movePath") else {})})
    old = meta.get("filediff") or {}
    if tool != "apply_patch" and not old.get("patch") and isinstance(old.get("before"), str) and isinstance(old.get("after"), str):
        found.append(of(old.get("file") or inputs.get("filePath"), old["before"], old["after"]))
    return [row for row in found if row]


def _read_items(database: Path, native_id: str, session_id: str) -> list[Item] | None:
    from ..external_chat_inventory import _stamp

    if not database.is_file():
        return None
    items: list[Item] = []

    def add(identity, kind, data, created):
        normalize_item("opencode", kind, data)
        items.append(Item(id=f"{session_id}#{identity}", seq=len(items) + 1,
                          kind=kind, at=_stamp(created) or None, data=data))

    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
            for table, required in (("message", {"id", "session_id", "data", "time_created"}),
                                    ("part", {"id", "message_id", "data", "time_created"})):
                if not required <= {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}:
                    return None
            no_reasoning = {row[0] for row in conn.execute('''SELECT m.id FROM message m WHERE m.session_id=?
                AND json_extract(m.data,'$.role')='assistant' AND NOT EXISTS
                (SELECT 1 FROM part p WHERE p.message_id=m.id AND json_extract(p.data,'$.type')='reasoning')''', (native_id,))}
            noticed = set()
            rows = conn.execute('''SELECT p.id, p.data, p.time_created, m.data, m.id FROM part p
                JOIN message m ON m.id=p.message_id WHERE m.session_id=?
                ORDER BY m.time_created, m.id, p.time_created, p.id''', (native_id,))
            for identity, raw, created, message, message_id in rows:
                try:
                    part, metadata = json.loads(raw), json.loads(message)
                except (ValueError, TypeError):
                    continue
                if not isinstance(part, dict) or not isinstance(metadata, dict):
                    continue
                kind, role = part.get("type"), metadata.get("role")
                if message_id in no_reasoning and message_id not in noticed:
                    noticed.add(message_id)
                    add(message_id + ":reasoning-availability", "reasoning", reasoning_data("opencode", None, source="native-parts"), created)
                if kind == "compaction":
                    # OpenCode writes this part on the request preceding its
                    # assistant summary. Pending requests are not completion.
                    completed = conn.execute("SELECT 1 FROM message WHERE session_id=? AND "
                        "json_extract(data,'$.parentID')=? AND json_extract(data,'$.summary')=1 "
                        "AND json_extract(data,'$.time.completed') IS NOT NULL AND json_extract(data,'$.error') IS NULL LIMIT 1",
                        (native_id, message_id)).fetchone()
                    if completed:
                        add(identity, "compaction", {"state": "completed", "trigger": "auto" if part.get("auto") else "manual"}, created)
                elif kind == "text" and role in {"user", "assistant"}:
                    if str(part.get("text") or "").strip():
                        add(identity, role, {"text": str(part["text"]), "attachments": []}, created)
                elif kind == "step-finish" and part.get("reason") == "length":
                    from ..failure_words import CUT_ANSWER
                    add(identity, "notice", {"text": CUT_ANSWER, "level": "warning"}, created)
                elif kind == "reasoning":
                    add(identity, "reasoning", reasoning_data("opencode", str(part.get("text") or ""), source="native-parts"), created)
                elif kind == "tool":
                    state = part.get("state") or {}
                    native_status = state.get("status")
                    name = str(part.get("tool") or "tool")
                    category = {"edit": "edit", "write": "edit", "apply_patch": "edit", "bash": "command",
                                "read": "read", "grep": "search", "glob": "search", "webfetch": "web"}.get(name, "other")
                    inputs = state.get("input") or {}
                    tool_meta = state.get("metadata") or {}
                    path = inputs.get("filePath") if isinstance(inputs, dict) else None
                    args, input_truncated = bounded_text(inputs)
                    output, output_truncated = bounded_text(str(state.get("error") or state.get("output") or ""))
                    command = inputs.get("command") if isinstance(inputs, dict) else None
                    timing = state.get("time") or {}
                    start, end = timing.get("start"), timing.get("end")
                    duration = end - start if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start else None
                    add(identity, "tool", {"name": name, "category": category, "title": state.get("title") or name,
                        "input": bounded_text(command)[0] if isinstance(command, str) else args, "args": args,
                        "command": bounded_text(command)[0] if isinstance(command, str) else None, "inputTruncated": input_truncated,
                        "output": output, "outputTruncated": output_truncated,
                        "exitCode": tool_meta.get("exit", tool_meta.get("exitCode")), "durationMs": duration, "durationSource": "native-parts",
                        "status": {"completed": "ok", "error": "error"}.get(native_status, "running"),
                        "files": [path] if path else []}, created)
                    # A cancelled/failed edit must never become a successful diff.
                    if native_status == "completed":
                        native_diff = tool_meta.get("filediff") or {}
                        patch = native_diff.get("patch") or tool_meta.get("diff")
                        inputs = inputs if isinstance(inputs, dict) else {}
                        written = _written(name, inputs, tool_meta)
                        for number, change in enumerate(written):
                            add(identity + (":diff" if len(written) == 1 else f":diff-{number}"), "diff", {**change, "source": "native-parts"}, created)
                        if not written and isinstance(patch, str) and patch:
                            file = {"path": native_diff.get("file") or path}
                            for metric in ("additions", "deletions"):
                                if isinstance(native_diff.get(metric), int):
                                    file[metric] = native_diff[metric]
                            bounded, truncated = bounded_text(patch)
                            add(identity + ":diff", "diff", {"files": [file], "patch": bounded, "truncated": truncated, "source": "native-parts",
                                **({"trimmed": inputs["oldString"]} if isinstance(inputs.get("oldString"), str)
                                   and len(inputs["oldString"]) < 20_000 else {})}, created)
        return items
    except (sqlite3.Error, OSError):
        return None
