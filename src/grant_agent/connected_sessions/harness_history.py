"""Read-only projections of public CLI transcript formats, never auth/config stores.

Pi/Prime: published v3 SessionHeader/SessionMessageEntry JSONL (active branch).
Kimi: documented sessions/*/*/agents/main/wire.jsonl, flat wire protocol 1.1.
gptme: Message.to_dict() rows in logs/*/conversation.jsonl.
No importer starts a CLI, upgrades a store, or grants native resume authority.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote

from .. import tool_discovery
from ..state_recovery import database_address

MAX_FILES = 128
MAX_ENTRIES = 4096
MAX_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_BYTES = 256 * 1024
MAX_TEXT = 128 * 1024

UNSUPPORTED = {
    "cursor": "Cursor stores history in graph-addressed blobs. A supported read-only export or replay schema has not been verified.",
}
SUPPORTED = frozenset({"pi", "prime-agent", "kimi-code", "gptme", "hermes", "openclaw", "grok-build", "deepseek-harness"})
_DSH_CACHE: dict = {}


def history_note(app: str) -> str:
    if app in SUPPORTED:
        scope = {"kimi-code": "Stored text from flat wire 1.1; native tool replay is not imported.",
                 "gptme": "Stored conversation messages; workspace configuration is not imported.",
                 "pi": "Version 3 text and tool results from the latest branch.",
                 "prime-agent": "Version 3 text and tool results from the latest branch.",
                 "hermes": "Stored visible text and tool results from Hermes' session database.",
                 "openclaw": "Version 3 JSONL history; newer database-only transcripts are not imported.",
                 "grok-build": "Stored model conversation; ACP-only activity is available in Grok.",
                 "deepseek-harness": "The installed DeepSeek persistence library reads its compressed logs without taking write ownership."}[app]
        return "Native history is read-only. " + scope + " Start a new chat here to work with this harness."
    return UNSUPPORTED.get(app, "Native history import is not available for this harness.")


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, "").strip() or default).expanduser().resolve()


def _root(app: str) -> Path:
    home = Path.home()
    if app == "pi":
        agent = _env_path("PI_CODING_AGENT_DIR", home / ".pi/agent")
        return _env_path("PI_CODING_AGENT_SESSION_DIR", agent / "sessions")
    if app == "prime-agent":
        agent = _env_path("PRIME_AGENT_CODING_AGENT_DIR", home / ".prime/agent")
        legacy = _env_path("PRIME_AGENT_CODING_AGENT_SESSION_DIR", agent / "sessions")
        return _env_path("PRIME_AGENT_SESSION_DIR", legacy)
    if app == "kimi-code":
        return _env_path("KIMI_CODE_HOME", home / ".kimi-code") / "sessions"
    if app == "hermes":
        return _env_path("HERMES_HOME", home / ".hermes")
    if app == "openclaw":
        return _env_path("OPENCLAW_STATE_DIR", home / ".openclaw") / "agents"
    if app == "grok-build":
        return _env_path("GROK_HOME", home / ".grok") / "sessions"
    if app == "deepseek-harness":
        return _env_path("DSH_HOME", home / ".dsh") / "sessions"
    if app == "gptme":
        legacy = home / ".local/share/gptme"
        platform = (Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "gptme/gptme"
                    if os.name == "nt" else home / ".local/share/gptme")
        data = _env_path("XDG_DATA_HOME", home / ".local/share") / "gptme" if os.environ.get("XDG_DATA_HOME", "").strip() else (legacy if legacy.exists() else platform)
        return _env_path("GPTME_LOGS_HOME", data / "logs")
    raise ValueError(history_note(app))


def _safe(root: Path, relative: str) -> Path:
    # Public ids are relative transcript paths, never arbitrary host paths.
    part = PurePosixPath(relative)
    if not relative or "\\" in relative or ":" in relative or part.is_absolute() or any(p in {".", ".."} for p in part.parts):
        raise ValueError("Invalid native session id.")
    target = root.joinpath(*part.parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Native session path leaves its history directory.")
    for ancestor in (target, *target.parents):
        if ancestor == root:
            break
        if ancestor.is_symlink() or (hasattr(ancestor, "is_junction") and ancestor.is_junction()):
            raise ValueError("Linked native session paths are not imported.")
    return target


def _matches(app: str, relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    if not parts:
        return False
    if app in {"pi", "prime-agent"}:
        return len(parts) <= 2 and parts[-1].endswith(".jsonl")
    if app == "gptme":
        return len(parts) == 2 and parts[-1] == "conversation.jsonl"
    if app == "openclaw":
        return len(parts) == 3 and parts[1] == "sessions" and parts[-1].endswith(".jsonl") and ".trajectory." not in parts[-1]
    if app == "grok-build":
        return len(parts) == 3 and parts[-1] == "chat_history.jsonl"
    return app == "kimi-code" and len(parts) == 5 and parts[-3:] == ("agents", "main", "wire.jsonl")


def _candidates(app: str, root: Path):
    pending, seen = [(root, 0)], 0
    while pending and seen < MAX_ENTRIES:
        folder, depth = pending.pop(0)
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    seen += 1
                    if seen > MAX_ENTRIES:
                        return
                    path = Path(entry.path)
                    if entry.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                        continue
                    relative = path.relative_to(root).as_posix()
                    if entry.is_file(follow_symlinks=False) and _matches(app, relative):
                        try:
                            safe = _safe(root, relative)
                        except ValueError:
                            continue  # a name that cannot be an id ("fix: the login" on a Mac) hides only itself
                        yield safe
                    elif entry.is_dir(follow_symlinks=False) and depth < ({"kimi-code": 4, "openclaw": 2, "grok-build": 2}.get(app, 1)):
                        pending.append((path, depth + 1))
        except OSError:
            continue


def _rows(path: Path, *, preview=False) -> list[dict]:
    limit = MAX_PREVIEW_BYTES if preview else MAX_BYTES
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        if not preview:
            raise ValueError("Native transcript exceeds the 8 MiB import limit; open it in its own app.")
        raw = raw[:limit].rsplit(b"\n", 1)[0]
    rows = []
    lines = raw.splitlines()
    if not preview and len(lines) > MAX_ENTRIES:
        raise ValueError("Native transcript exceeds the 4096-row import limit; open it in its own app.")
    for index, line in enumerate(lines[:MAX_ENTRIES]):
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
        except (ValueError, UnicodeError):
            if index != len(lines) - 1:
                raise ValueError("Native transcript contains a malformed committed row.") from None
            continue  # A torn append does not hide the complete preceding rows.
    return rows


def _time(value) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _seconds(value) -> str | None:
    """Hermes keeps seconds, and none for a session that never really started."""
    return _time(value * 1000) if isinstance(value, (int, float)) else None


def _text(content) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(str(block.get("text", "")) for block in content
                         if isinstance(block, dict) and block.get("type") == "text")
    else:
        return ""
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n[Native text truncated at 128K characters. Open this session in its own app for the full text.]"


def _branch(rows: list[dict]) -> list[dict]:
    indexed = {row["id"]: row for row in rows[1:] if isinstance(row.get("id"), str)}
    if not indexed:
        return rows
    current, selected = next(reversed(indexed)), set()
    while current in indexed and current not in selected:
        selected.add(current)
        current = indexed[current].get("parentId")
    return [rows[0], *(row for row in rows[1:] if row.get("id") in selected)]


def _messages(app: str, rows: list[dict]):
    if app in {"pi", "prime-agent", "openclaw"}:
        for row in _branch(rows):
            if row.get("type") == "message" and isinstance(row.get("message"), dict):
                yield row["message"], row.get("timestamp")
    elif app == "gptme":
        for row in rows:
            if not row.get("hide"):
                yield row, row.get("timestamp")
    elif app == "grok-build":
        for row in rows:
            if not row.get("synthetic_reason"):
                yield {**row, "role": row.get("type")}, None
    else:
        # The flat 1.1 journal stores user commits and assistant content parts.
        for row in rows:
            if row.get("type") == "context.append_message" and isinstance(row.get("message"), dict):
                message = row["message"]
                if message.get("role") == "user":
                    yield message, _time(row.get("time"))
            event = row.get("event")
            if row.get("type") == "context.append_loop_event" and isinstance(event, dict) and event.get("type") == "content.part":
                part = event.get("part")
                if isinstance(part, dict) and part.get("type") == "text":
                    yield {"role": "assistant", "content": [part]}, _time(row.get("time"))


def _validate(app: str, rows: list[dict]) -> None:
    if not rows:
        raise ValueError("Native transcript is empty or unreadable.")
    first = rows[0]
    if app in {"pi", "prime-agent", "openclaw"} and (first.get("type") != "session" or first.get("version") != 3):
        raise ValueError("Only the documented version 3 session format is supported.")
    if app == "kimi-code" and (first.get("type") != "metadata" or first.get("protocol_version") != "1.1"):
        raise ValueError("Only Kimi's documented flat wire protocol 1.1 is supported.")
    if app == "gptme" and first.get("role") not in {"system", "user", "assistant", "tool"}:
        raise ValueError("This file is not a gptme conversation transcript.")
    if app == "grok-build" and first.get("type") not in {"system", "user", "assistant", "tool"}:
        raise ValueError("This file is not a Grok model conversation.")


def list_sessions(app: str) -> list[dict]:
    if app not in SUPPORTED:
        return []
    root, result = _root(app), []
    if app == "hermes":
        return _hermes_sessions(root)
    if app == "deepseek-harness":
        return _dsh_query(root)
    def modified(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0
    for path in sorted(_candidates(app, root), key=modified, reverse=True):
        try:
            rows = _rows(path, preview=True)
            _validate(app, rows)
            first = rows[0]
            messages = list(_messages(app, rows))
            title = next((_text(m.get("content")) for m, _ in messages if m.get("role") == "user" and _text(m.get("content"))), path.parent.name)
            cwd = first.get("cwd")
            created = _time(first.get("timestamp", first.get("created_at")))
            if app in {"pi", "prime-agent", "openclaw"}:
                title = next((row["name"] for row in reversed(rows) if row.get("type") == "session_info" and isinstance(row.get("name"), str)), title)
            if app == "kimi-code":
                cwd = next((row.get("cwd") for row in rows if row.get("type") == "config.update"), None)
                metadata = _safe(root, (path.parent.parent.parent / "state.json").relative_to(root).as_posix())
                if metadata.is_file() and metadata.stat().st_size <= MAX_PREVIEW_BYTES:
                    state = json.loads(metadata.read_text(encoding="utf-8"))
                    title, created = state.get("title") or title, state.get("createdAt") or created
            if app == "grok-build":
                metadata = _safe(root, (path.parent / "summary.json").relative_to(root).as_posix())
                if metadata.is_file() and metadata.stat().st_size <= MAX_PREVIEW_BYTES:
                    state = json.loads(metadata.read_text(encoding="utf-8"))
                    title = state.get("generated_title") or state.get("session_summary") or title
                    cwd, created = (state.get("info") or {}).get("cwd"), _time(state.get("created_at"))
            native_id = path.relative_to(root).as_posix()
            result.append({"id": native_id, "nativeId": native_id, "title": str(title).splitlines()[0][:200],
                           "cwd": cwd, "createdAt": created,
                           "updatedAt": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()})
            if len(result) >= MAX_FILES:
                break
        except (OSError, ValueError, TypeError, IndexError, AttributeError, KeyError):
            continue
    return sorted(result, key=lambda row: row["updatedAt"], reverse=True)


def read_session(app: str, nativeId: str) -> list[dict]:
    if app not in SUPPORTED:
        raise ValueError(history_note(app))
    if app == "hermes":
        return _items(_hermes_messages(_root(app), nativeId))
    if app == "deepseek-harness":
        return _items(_dsh_messages(_dsh_query(_root(app), nativeId)))
    if not _matches(app, nativeId):
        raise ValueError("This path is not a supported native transcript.")
    rows = _rows(_safe(_root(app), nativeId))
    _validate(app, rows)
    return _items(_messages(app, rows))


def _items(messages) -> list[dict]:
    result = []
    for message, at in messages:
        role, text = message.get("role"), _text(message.get("content"))
        if role not in {"user", "assistant", "tool", "toolResult"} or not text:
            continue
        kind = "tool" if role in {"tool", "toolResult"} else role
        data = ({"name": message.get("toolName") or "Native tool", "category": "other", "output": text,
                 **({"status": "error" if message["isError"] else "ok"} if isinstance(message.get("isError"), bool) else {})}
                if kind == "tool" else {"text": text, "attachments": []})
        seq = len(result) + 1
        result.append({"id": f"native-{seq}", "seq": seq, "kind": kind, "at": _time(at), "data": data})
    return result


@contextmanager
def _database(path: Path):
    connection = sqlite3.connect(database_address(path), uri=True, timeout=1)
    try:
        connection.row_factory = sqlite3.Row
        connection.text_factory = lambda raw: raw.decode("utf-8", "replace")  # half an emoji must not cost the other chats
        connection.execute("PRAGMA query_only=ON")
        deadline = time.monotonic() + 2
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        yield connection
    finally:
        connection.close()


def _hermes_databases(root: Path):
    yield _safe(root, "state.db")
    profiles = root / "profiles"
    if profiles.is_dir() and not profiles.is_symlink():
        for index, profile in enumerate(profiles.iterdir()):
            if index >= MAX_FILES:
                break
            if profile.is_dir():
                try:
                    yield _safe(root, f"profiles/{profile.name}/state.db")
                except ValueError:
                    continue


def _hermes_sessions(root: Path) -> list[dict]:
    result = []
    for path in _hermes_databases(root):
        if not path.is_file():
            continue
        try:
            with _database(path) as database:
                rows = database.execute("SELECT id,title,cwd,started_at,last_activity_at FROM sessions WHERE hidden=0 ORDER BY COALESCE(last_activity_at,started_at) DESC LIMIT ?", (MAX_FILES,)).fetchall()
            for row in rows:
                native_id = path.relative_to(root).as_posix() + "#" + quote(str(row["id"]), safe="")
                result.append({"id": native_id, "nativeId": native_id, "title": str(row["title"] or "Hermes chat")[:200],
                               "cwd": row["cwd"], "createdAt": _seconds(row["started_at"]),
                               "updatedAt": _seconds(row["last_activity_at"] or row["started_at"])})
        except sqlite3.Error:
            continue
    return sorted(result, key=lambda row: row["updatedAt"] or "", reverse=True)[:MAX_FILES]


def _hermes_messages(root: Path, native_id: str):
    db_relative, separator, session_id = native_id.partition("#")
    parts = PurePosixPath(db_relative).parts
    if not separator or not session_id or not (parts == ("state.db",) or len(parts) == 3 and parts[0] == "profiles" and parts[2] == "state.db"):
        raise ValueError("Invalid Hermes native session id.")
    with _database(_safe(root, db_relative)) as database:
        cursor = database.execute("SELECT role,substr(content,1,?) AS content,tool_name,timestamp,display_metadata FROM messages WHERE session_id=? AND (active=1 OR compacted=1) ORDER BY COALESCE(display_order,id),id LIMIT ?", (MAX_TEXT + 1, unquote(session_id), MAX_ENTRIES + 1))
        rows, size = [], 0
        for row in cursor:
            size += len(str(row["content"]).encode("utf-8"))
            if len(rows) >= MAX_ENTRIES or size > MAX_BYTES:
                raise ValueError("Hermes transcript exceeds the 4096-row or 8 MiB import limit.")
            rows.append(row)
    for row in rows:
        metadata = json.loads(row["display_metadata"] or "{}")
        if metadata.get("model_only"):
            continue
        content = row["content"]
        if isinstance(content, str) and content.startswith("\x00json:"):
            content = json.loads(content[6:])
        yield {"role": row["role"], "content": content, "toolName": row["tool_name"]}, _seconds(row["timestamp"])


# Only the published persistence plugin is mounted: no DSH profile, provider,
# credential store, agent, or write handle. Its own format catalog owns decoding.
_DSH_READER = r"""
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
const [modules,root,nativeId,compression]=JSON.parse(process.argv[1]);
const load=name=>import(pathToFileURL(path.join(modules,'@deepseek-ai',name,'lib/index.js')).href);
const {Context}=await load('cordis');
const persistence=await load('dsh-session-persistence-jsonl');
const session=await load('dsh-session');
const context=new Context();
const fiber=context.plugin(persistence,{root,compression,listConcurrency:2});
await fiber.await();
try {
 const entries=(await context.sessionPersistence.list()).filter(row=>row.location?.kind==='jsonl');
 let value;
 if (!nativeId) value=entries.slice(0,128).map(row=>({
  nativeId:path.relative(root,row.location.path).split(path.sep).join('/'),
  title:'DeepSeek chat',cwd:row.header.cwd,createdAt:row.header.createdAt,
  updatedAt:fs.statSync(row.location.path).mtimeMs
 }));
 else {
  const entry=entries.find(row=>path.relative(root,row.location.path).split(path.sep).join('/')===nativeId);
  if (!entry || entry.sizeBytes>8388608) throw Error('Session missing or exceeds the 8 MiB native import limit.');
  const handle=await context.sessionPersistence.open(entry.header.id,'read');
  let events;
  try {events=(await handle.read(0,4097)).events;} finally {await handle.close();}
  if (events.length>4096) throw Error('Session exceeds the 4096-event native import limit.');
  value=events.filter(session.isAppendSurfaceEvent).flatMap(event=>{
   const message=session.deriveEventMessage(event);
   if (!message || !['user','assistant','tool'].includes(message.role)) return [];
   if (message.role==='user' && event.data.source?.kind!=='user') return [];
   return [{message,at:event.time}];
  });
 }
 const output=JSON.stringify(value);
 if (output.length>8388608) throw Error('Native reader output exceeds 8 MiB.');
 process.stdout.write(output);
} finally {await fiber.dispose();}
"""


def _dsh_modules() -> Path:
    from ..runtimes.base import runtime_which
    command = runtime_which("dsh", Path.home())
    if command:
        launcher = Path(command)
        # npm links the command to the script inside its package; pnpm and a person's own start script name it
        scripts = [launcher.resolve(), launcher, *(Path(file) for files in tool_discovery.programs_behind(command) for file in files)]
        if launcher.suffix.lower() in {".cmd", ".bat", ".ps1"} or os.name == "nt" and not launcher.suffix:  # on Windows a small file names that script
            text = launcher.read_text(encoding="utf-8", errors="replace")[:8192]
            scripts = [Path(re.sub(r"%~?dp0%?|\$basedir", lambda _: str(launcher.parent) + os.sep, entry)).resolve()
                       for entry in re.findall(r'"([^"\n]+\.js)"', text)] + [launcher]
        for script in scripts:
            for folder in script.parents:  # Node's own rule: the nearest node_modules folder above the script
                if (folder / "node_modules/@deepseek-ai/dsh-session-persistence-jsonl/lib/index.js").is_file():
                    return folder / "node_modules"
    raise ValueError("DeepSeek's installed native persistence library could not be located.")


def _dsh_query(root: Path, native_id: str = "") -> list[dict]:
    if not root.is_dir():
        return []
    if native_id:
        path = _safe(root, native_id)
        if not path.name.startswith("session") or not (path.name.endswith(".jsonl") or path.name.endswith(".jsonl.zstd")):
            raise ValueError("Invalid DeepSeek native session id.")
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("This DeepSeek session is above the 8 MiB import limit; open it in DeepSeek.")
        return _dsh_read(root, native_id)
    at, rows, failed = _DSH_CACHE.get(str(root), (float("-inf"), [], ""))
    if time.monotonic() - at < (60 if failed else 10):  # a reader that fails is not started again for every listing
        if failed:
            raise ValueError(failed)
        return rows
    try:
        rows = _dsh_read(root, "")
    except (OSError, ValueError) as error:
        _DSH_CACHE[str(root)] = time.monotonic(), [], str(error) or type(error).__name__
        raise
    _DSH_CACHE[str(root)] = time.monotonic(), rows, ""
    return rows


def _dsh_read(root: Path, native_id: str) -> list[dict]:
    compression = _dsh_preflight(root)
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("NEYVIA_", "NX_", "FLUXIO_"))}
    try:
        completed = subprocess.run([shutil.which("node") or "node", "--max-old-space-size=128", "--input-type=module", "-e", _DSH_READER,
                                    json.dumps([str(_dsh_modules()), str(root), native_id, compression])],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=environment,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if completed.returncode:
            raise ValueError("DeepSeek's native read-only session reader failed; open the session in DeepSeek for diagnostics.")
        value = json.loads(completed.stdout)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("DeepSeek's native history reader could not finish within its read budget.") from error
    if not native_id:
        listed = []
        for row in value:
            try:
                _safe(root, row["nativeId"])
            except ValueError:
                continue
            listed.append({**row, "id": row["nativeId"], "createdAt": _time(row.get("createdAt")), "updatedAt": _time(row.get("updatedAt"))})
        return listed
    return value


def _dsh_messages(events: list[dict]):
    for event in events:
        yield event["message"], _time(event.get("at"))


def _dsh_preflight(root: Path) -> str:
    pending, seen, encodings = [(root, 0)], 0, set()
    while pending:
        folder, depth = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                seen += 1
                if seen > MAX_ENTRIES:
                    raise ValueError("DeepSeek history exceeds the 4096-entry discovery budget.")
                try:
                    path = _safe(root, Path(entry.path).relative_to(root).as_posix())
                except ValueError:
                    continue  # a link or an odd name: never imported, and no reason to leave out the other chats
                if entry.is_dir(follow_symlinks=False) and depth < 2:
                    pending.append((path, depth + 1))
                elif entry.is_file(follow_symlinks=False) and path.name.startswith("session"):
                    if path.name.endswith((".jsonl", ".jsonl.zstd")):
                        encodings.add("zstd" if path.name.endswith(".zstd") else "none")
    if len(encodings) > 1:
        raise ValueError("DeepSeek's native backend does not support mixed compressed and plaintext roots.")
    return next(iter(encodings), "zstd")
