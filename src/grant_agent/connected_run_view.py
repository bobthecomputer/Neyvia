"""What a chat's run is doing, read for the chat screen (orchestration lives in the chat).

One harness-agnostic view of any connected chat (Codex, Claude Code, Neyvia, OpenCode):

- ``agents``: every sub-agent the chat started, of any kind. Claude Code Agent/Task calls (``data.agent``),
  Codex collab spawns and Codex sub-agent activity rows (``agentThreadIds``, one row per thread even when the
  provider never reports the spawn call), Neyvia and OpenCode agent tools. Each row has its state (running,
  done, interrupted, failed), its task name, its last action and last output, and where its own transcript
  is read (a chat of its own, or a Claude Code sidechain).
- ``assets``: the images the chat and its sub-agents made or looked at: attachments (view_image, Image
  Studio, generated images), image files named in commands, outputs and edits, and the newest images in a
  folder an item named (game frames, samples). Only files that exist and that the PC's file route serves. A picture
  or clip outside the places agents work in, that the agent neither made nor opened, is a ``file``: it is not loaded,
  the person can open it.
- ``madeFiles``: every file their own recorded edits created that is still there, whatever its type.
- ``preview``: the newest viewable output (an image, a web page file, or a local dev server address) and the
  last few before it, for the live preview pane.
- ``laya``: the steps where the agent used LAYA (the screen and vision layer), so the chat can show it.

Read-only: it reads the chat through the broker, the sub-agents' own transcripts, and file metadata.
Thumbnails are written under ``.agent_control/run-view/thumbs`` so the gallery never loads full frames.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import socket
import urllib.request
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v")
PAGE_EXT = (".html", ".htm")
_EXT = r"(?:png|jpe?g|webp|gif|bmp|html?|mp4|webm|mov|m4v)"
# Absolute Windows or POSIX paths, and relative ones with at least one folder (resolved against the chat's folder).
# Path segments never contain a separator, so the patterns cannot backtrack across them.
_SEG = r"[^\s\"'<>|*?`;,()\[\]{}\\/]+"
_ABS = re.compile(r"(?<![\w.~\\/:-])(?:\\\\\?\\)?(?:[A-Za-z]:[\\/]|/(?=[\w.~-]))(?:" + _SEG + r"[\\/])*" + _SEG + r"\." + _EXT + r"\b", re.I)
_REL = re.compile(r"(?<![\w:/\\.~-])(?:[\w.-]+[\\/])+[\w.-]+\." + _EXT + r"\b", re.I)
# A folder an item named (where frames or samples were written): absolute paths only, no dots in its names.
_DSEG = _SEG  # dots allowed (.codex, v1.2); a file path that matches is dropped by the is_dir check
_DIR = re.compile(r"(?<![\w.~\\/:-])(?:[A-Za-z]:[\\/](?:" + _DSEG + r"[\\/])*|/(?=[\w.~-])(?:" + _DSEG + r"/)+)" + _DSEG + r"[\\/]?")
# A backslash ends the address too: chat text often carries JSON-escaped quotes (http://127.0.0.1:5199/\").
_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d{1,5})?(?:/[^\s\"'<>)\]`\\]*)?", re.I)

HOUSEKEEPING = re.compile(r"(^|[._-])(sub_agent|wait|wait_agent|send_input|send_message|interrupt_agent|close_agent|resume_agent|list_agents|followup_task)$", re.I)
SPAWN = re.compile(r"(^|[._-])(agent|task|spawn|spawn_?agent|delegate|delegate_task|subagent|create_agent)$", re.I)
NOT_AGENT = re.compile(r"(ask_user|question|request_user_input|goal|mission[._]create)", re.I)
APP_LABEL = {"claude-code": "Claude Code", "codex": "Codex", "neyvia": "Neyvia", "opencode": "OpenCode"}

# LAYA, the screen and vision layer: its own tools, CL calls into it, and programs that run it.
LAYA_NAME = re.compile(r"(^|[._/-])(laya|computer[_-]?use|screen[._-]?(?:look|read|see|glance)|vision[._-]?look)([._/-]|$)", re.I)
# A call into LAYA names one of its tools (neyvia.laya.glance, laya.native.capabilities, neyvia.computer.start);
# words like "LAYA proof" in a description, or a laya_*.py file being read, are not a call.
LAYA_TOOL = re.compile(r"(?<![\w.])(?:neyvia\.)?(?:laya(?:3d)?|computer|screen)(?:\.[a-z]\w*)+", re.I)
LAYA_PROGRAM = re.compile(r"-m\s+grant_agent\.laya\w*|(?:import|from)\s+grant_agent\.laya\w*|(?:^|[\s;&|(])laya[_-](?:cli|drive|glance|look|watch)(?:\.exe)?\b"
                          r"|neyvia(?:\.exe)?\s+laya\b|python\w*(?:\.exe)?\s+(?:-\w+\s+)*\S*laya\w*\.py\b", re.I)
# Reading, searching or diffing LAYA's own files is not running it.
READ_ONLY = re.compile(r"^\s*(?:&\s*)?(?:git|rg|grep|findstr|cat|type|head|tail|less|more|sed|awk|ls|dir|wc|diff|code|Get-Content|gc|Select-String|sls|Get-ChildItem|gci)\b", re.I)
# Looking LAYA up is not using it: a tool search or catalog read that mentions LAYA stays an ordinary step.
LAYA_LOOKUP = re.compile(r"(^|[._/-])(search|find|list|describe|catalog|help|schema|docs?)([._/-]|$)", re.I)

MAX_ASSETS = 80
MAX_PARENT_ITEMS = 1200
MAX_THUMBS_PER_READ = 24
THUMB_EDGE = 320
LAYA_LIVE_S = 180
CHILD_SETTLED_S = 60
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_details: dict[str, dict] = {}


_building: dict[str, threading.Event] = {}


def _cached(key: str, ttl: float, make):
    """``make()`` at most once per ``ttl``; callers that arrive while it runs wait for that one build instead of
    starting their own (several screens polling one big chat must never stack builds and starve the service)."""
    while True:
        now = time.monotonic()
        with _cache_lock:
            hit = _cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
            running = _building.get(key)
            if running is None:
                running = _building[key] = threading.Event()
                break
        running.wait(120)
        with _cache_lock:
            hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < max(ttl, 30.0):
            return hit[1]  # the build this caller waited for (its failure falls through to a build of its own)
    try:
        value = make()
        with _cache_lock:
            _cache[key] = (time.monotonic(), value)
            if len(_cache) > 400:
                for stale in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                    _cache.pop(stale, None)
        return value
    finally:
        with _cache_lock:
            _building.pop(key, None)
        running.set()


_digests: dict[str, tuple[int, int, bytes, str]] = {}
_SMALL_FILE = 256 * 1024
_SAMPLE = 16 * 1024


def _fingerprint(path: Path, size: int) -> bytes:
    """Three 16 KB windows (start, middle, end): a rewrite at the same size and mtime still changes one of them."""
    with path.open("rb") as handle:
        parts = []
        for offset in (0, max(0, size // 2 - _SAMPLE // 2), max(0, size - _SAMPLE)):
            handle.seek(offset)
            parts.append(handle.read(_SAMPLE))
    return hashlib.sha1(b"".join(parts)).digest()


def _digest(path: Path, stat: os.stat_result | None = None) -> tuple[str, bytes | None]:
    """SHA-256 of a file. Small files are hashed every time (content defines the version, even at the same mtime);
    a large one is read in full again only when its size, mtime or sampled bytes changed. Returns (hex, bytes if read)."""
    stat = stat or path.stat()
    if stat.st_size <= _SMALL_FILE:
        data = path.read_bytes()
        return hashlib.sha256(data).hexdigest(), data
    key = os.path.normcase(str(path))
    sample = _fingerprint(path, stat.st_size)
    with _cache_lock:
        known = _digests.get(key)
    if known and known[:3] == (stat.st_mtime_ns, stat.st_size, sample):
        return known[3], None
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    with _cache_lock:
        _digests[key] = (stat.st_mtime_ns, stat.st_size, sample, digest)
        if len(_digests) > 4000:
            for name in list(_digests)[:1000]:
                _digests.pop(name, None)
    return digest, None


# -- small readers ---------------------------------------------------------------------------------

def _text(value: Any, limit: int = 20000) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    # Commands often carry JSON-escaped paths ("C:\\\\Users"): read them as written on disk.
    text = value[:limit]
    while "\\\\" in text:
        text = text.replace("\\\\", "\\")
    return text


def _parsed(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    try:
        result = json.loads(str(value or ""))
        return result if isinstance(result, dict) else {}
    except (TypeError, ValueError):
        return {}


def _first_line(text: Any, last: bool = False, limit: int = 220) -> str:
    lines = [re.sub(r"^[#>*\-\s]+|\*+$", "", line).strip() for line in re.split(r"\n+", str(text or ""))]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    line = lines[-1] if last else lines[0]
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _tail(text: Any, limit: int = 400) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


def _action_of(item: dict) -> str:
    data = item.get("data") or {}
    if data.get("category") == "command":
        command = data.get("command") or data.get("input") or ""
        parsed = _parsed(command)
        command = parsed.get("command") or parsed.get("cmd") or command
        if isinstance(command, list):
            command = " ".join(map(str, command))
        return _first_line(_unwrap(_text(command, 4000)))
    return _first_line(data.get("title") or data.get("name") or "")


# The shell may be a quoted path with spaces ("C:\Program Files\PowerShell\7\pwsh.exe"), as Codex sends it on Windows.
_WRAPPER = re.compile(r"^\s*(?:\"[^\"]*?(?:pwsh|powershell|bash|sh|zsh|cmd)(?:\.exe)?\"|[^\"\s]*?(?:pwsh|powershell|bash|sh|zsh|cmd)(?:\.exe)?)"
                      r"\s+(?:-(?:NoProfile|NoLogo|NonInteractive)\s+)*(?:-Command|-lc|-c|/c)\s+", re.I)
_HEREDOC = re.compile(r"^\$\w+\s*=\s*@['\"]\s*", re.S)


def _unwrap(command: str) -> str:
    """The command itself, not the shell that ran it: 'pwsh.exe -Command 'python x.py'' -> 'python x.py'."""
    text = _WRAPPER.sub("", command, count=1).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    text = _HEREDOC.sub("", text.lstrip("'\"")).strip()
    # The first line that says something (not a here-string opener or a lone quote).
    for line in (text or command).splitlines():
        line = line.strip()
        if len(re.findall(r"[A-Za-z0-9]", line)) >= 3 and not re.fullmatch(r"\$\w+\s*=\s*@['\"]", line):
            return line
    return text or command


def task_name(path_or_title: str) -> str:
    """'/root/boot_route' -> 'Boot route'; a title stays as written."""
    raw = str(path_or_title or "").strip()
    if raw.startswith("/") and " " not in raw:
        raw = raw.rstrip("/").split("/")[-1] or raw
        raw = re.sub(r"[_-]+", " ", raw).strip()
        return raw[:1].upper() + raw[1:] if raw else "Sub-agent"
    return raw or "Sub-agent"


# -- the roster ------------------------------------------------------------------------------------

def _sibling(parent_id: str, thread: str) -> str | None:
    if str(thread).startswith("external:"):
        return thread
    parts = str(parent_id or "").split(":")
    return f"external:{parts[1]}:{parts[2]}:{thread}" if len(parts) >= 4 and parts[0] == "external" and thread else None


def _activity_status(previous: str | None, activity: str) -> str:
    """Codex reports each sub-agent's life as activity rows; an 'interrupted' after 'completed' is it being closed."""
    if activity in ("started", "interacted"):
        return "running"
    if activity == "completed":
        return "done"
    if activity == "interrupted":
        return "done" if previous == "done" else "interrupted"
    if activity in ("failed", "errored"):
        return "error"
    return previous or "unknown"


def _is_spawn(data: dict) -> bool:
    if data.get("category") != "agent":
        return False
    name = str(data.get("name") or "")
    if isinstance(data.get("agent"), dict):
        return True
    if HOUSEKEEPING.search(name) or NOT_AGENT.search(name) or NOT_AGENT.search(str(data.get("title") or "")):
        return False
    return bool(SPAWN.search(name)) or bool(data.get("agentThreadIds"))


def roster(items: list[dict], *, parent_id: str, app: str) -> list[dict]:
    """Every sub-agent in these items, one row each, in the order they started."""
    rows: dict[str, dict] = {}
    parent_thread = str(parent_id).split(":")[-1]

    def row_for(key: str, at: str | None) -> dict:
        row = rows.get(key)
        if row is None:
            row = rows[key] = {"id": key, "title": "Sub-agent", "path": None, "harness": APP_LABEL.get(app, app or "Agent"), "app": app,
                               "status": "unknown", "startedAt": at, "lastAt": at, "endedAt": None, "toolId": None, "threadId": None,
                               "childId": None, "readable": False, "brief": "", "model": None, "type": None, "lastAction": "",
                               "lastOutput": "", "toolCount": None, "tokens": None, "durationMs": None, "events": 0, "parentAgent": None, "sawStart": False}
        return row

    for item in items:
        if item.get("kind") != "tool":
            continue
        data = item.get("data") or {}
        at = item.get("at")
        threads = [str(value) for value in data.get("agentThreadIds") or [] if value and str(value) != parent_thread]
        activity = data.get("agentActivity")
        if activity:
            for thread in threads:
                row = row_for(f"thread:{thread}", at)
                row.update(threadId=thread, lastAt=at or row["lastAt"], events=row["events"] + 1)
                row["status"] = _activity_status(row["status"], str(activity))
                row["observation"] = {"source": "lifecycle", "event": activity, "at": at}
                if activity == "started" and not row["sawStart"]:
                    row["sawStart"], row["startedAt"] = True, at
                if row["status"] in ("done", "interrupted", "error"):
                    row["endedAt"] = at
                path = str(data.get("input") or "")
                if path and not row["path"]:
                    row["path"] = path
                    if row["title"] == "Sub-agent":
                        row["title"] = task_name(path)
            continue
        if not _is_spawn(data):
            # A wait or a message to an agent still says it is alive.
            for thread in threads:
                if f"thread:{thread}" in rows:
                    rows[f"thread:{thread}"]["lastAt"] = at or rows[f"thread:{thread}"]["lastAt"]
            continue
        agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
        source = _parsed(data.get("input")) or _parsed(data.get("args"))
        title = str(agent.get("description") or source.get("description") or source.get("name") or source.get("agent_name") or "").strip()
        brief = str(source.get("prompt") or source.get("message") or source.get("task") or (data.get("input") if not source else "") or "").strip()
        keys = [f"thread:{thread}" for thread in threads] or [f"tool:{item.get('id')}"]
        for key in keys:
            row = row_for(key, at)
            row.update(toolId=row["toolId"] or item.get("id"), lastAt=at or row["lastAt"])
            if not row["sawStart"]:
                row["sawStart"], row["startedAt"] = True, at
            if key.startswith("thread:"):
                row["threadId"] = key.split(":", 1)[1]
            if title and row["title"] == "Sub-agent":
                row["title"] = title
            elif row["title"] == "Sub-agent" and brief:
                row["title"] = _first_line(brief, limit=80)
            row["brief"] = row["brief"] or brief[:2000]
            row["model"] = row["model"] or agent.get("model") or data.get("model") or source.get("model")
            if agent.get("childId"):
                row.update(childId=agent["childId"], app=agent.get("app") or app,
                           harness=APP_LABEL.get(agent.get("app") or app, agent.get("app") or app))
            row["type"] = row["type"] or agent.get("subagentType") or source.get("subagent_type")
            if agent:
                from .connected_task_progress import STATUS
                row["status"] = STATUS.get(str(agent.get("status")), str(agent.get("status") or row["status"]))
                row["childId"] = agent.get("childId") or agent.get("sessionId") or row["childId"]
                row["app"] = agent.get("app") or row["app"]
                row["harness"] = APP_LABEL.get(row["app"], row["harness"])
                row["startedAt"] = agent.get("startedAt") or row["startedAt"]
                row["endedAt"] = agent.get("endedAt") or row["endedAt"]
                row["toolCount"] = agent.get("toolCount") if isinstance(agent.get("toolCount"), int) else row["toolCount"]
                row["durationMs"] = agent.get("durationMs") if isinstance(agent.get("durationMs"), (int, float)) else row["durationMs"]
                tokens = [agent.get(key) for key in ("inputTokens", "outputTokens") if type(agent.get(key)) is int]
                row["tokens"] = sum(tokens) if tokens else row["tokens"]
                row["lastAction"] = _first_line(agent.get("lastTool") or "") or row["lastAction"]
            elif not key.startswith("thread:") or row["status"] == "unknown":
                status = str(data.get("status") or "")
                row["status"] = {"running": "running", "error": "error", "interrupted": "interrupted"}.get(status, row["status"])
            row.setdefault("observation", {"source": "agent result" if agent else "dispatch", "at": at, "event": agent.get("status") if agent else data.get("status")})
            output = str(data.get("output") or "")
            if output and data.get("status") != "running":
                row["lastOutput"] = _tail(re.sub(r"agentId:\s*\S+.*", "", output, flags=re.S).strip(), 600) or row["lastOutput"]
            match = re.search(r"agentId:\s*([A-Za-z0-9_-]{4,80})", output)
            if match:
                row["agentId"] = match.group(1)
    for row in rows.values():
        if row["threadId"] and (app == "codex" or row["threadId"].startswith("external:")):
            row["childId"] = _sibling(parent_id, row["threadId"])
        row["readable"] = bool(row["childId"]) or (app == "claude-code" and bool(row["toolId"]))
    return sorted(rows.values(), key=lambda row: str(row.get("startedAt") or ""))


# -- images, pages and local addresses named by items ----------------------------------------------

_named: dict[int, tuple[dict, tuple, tuple[list[str], list[str], list[str]]]] = {}


def _candidates(item: dict) -> tuple[list[str], list[str], list[str]]:
    """(file paths, folder paths, local URLs) an item names. Held items are the same objects from poll to poll
    (a re-read replaces them), so the text scan runs once per item version, not on every poll."""
    data = item.get("data") or {}
    stamp = (data.get("status"), len(_text(data.get("output"))), len(_text(data.get("text"))))
    known = _named.get(id(item))
    if known and known[0] is item and known[1] == stamp:
        return known[2]
    found = _scan_candidates(data)
    if len(_named) > 20000:
        _named.clear()
    _named[id(item)] = (item, stamp, found)
    return found


def _scan_candidates(data: dict) -> tuple[list[str], list[str], list[str]]:
    files: list[str] = [str(value) for value in data.get("files") or [] if isinstance(value, str)]
    for attachment in data.get("attachments") or []:
        if isinstance(attachment, dict) and isinstance(attachment.get("path"), str):
            files.append(attachment["path"])
    texts = [_text(data.get(field)) for field in ("input", "command", "args", "output", "text", "result") if data.get(field)]
    blob = "\n".join(texts)
    files += _ABS.findall(blob)
    relatives = _REL.findall(blob)
    folders = [match.rstrip("\\/") for match in _DIR.findall(blob) if len(match) > 6]
    urls = _URL.findall("\n".join(_text(data.get(field)) for field in ("output", "text") if data.get(field)))
    return files + [f"rel:{value}" for value in relatives], folders, urls


def _resolve(raw: str, cwd: str | None, root: Path | None = None) -> Path | None:
    value = raw[4:] if raw.startswith("rel:") else raw
    value = value.replace("\\\\?\\", "").strip().strip("'\"")
    if not value:
        return None
    path = Path(value)
    if raw.startswith("rel:") or not path.is_absolute():
        if not cwd:
            return None
        path = Path(cwd) / value
    from .caller_paths import on_other_server, own_places
    # A chat can name any place, also for a write that was refused. Only looking at another computer signs in there.
    return None if on_other_server(path, lambda: own_places(root, (cwd,)) if root else (cwd,) if cwd else ()) else path


def _servable(root: Path, path: Path) -> bool:
    """Inside the places the PC's file route serves (pages open in the artifact pane only from there)."""
    try:
        from .local_caller import asked_by_person
        from .neyvia_files_tools import guard
        with asked_by_person(True):  # the pane is the person's, whoever builds this view
            guard(root, str(path))
        return True
    except Exception:  # noqa: BLE001
        return False


# Images reach the screen through the chat's own media route (/api/connected/media and, in the desktop app,
# connected_session_media_command): only files this chat or its sub-agents named, granted per chat.
_granted: dict[str, dict[str, str]] = {}
_granted_lock = threading.Lock()
MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
MEDIA_TYPES.update({".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".m4v": "video/mp4"})
MAX_MEDIA_BYTES = 12 * 1024 * 1024
MAX_VIDEO_BYTES = 256 * 1024 * 1024
_pending_media: dict[str, dict[str, dict]] = OrderedDict()
_pending_seen: dict[str, float] = {}
MEDIA_SESSION_LIMIT = 8
MEDIA_IDLE_SECONDS = 600


def clear_media_session(session_id: str):
    """Retire transient authorization; displayed snapshots remain on disk."""
    with _granted_lock:
        _pending_media.pop(session_id, None)
        _pending_seen.pop(session_id, None)
        _granted.pop(session_id, None)
    with _cache_lock:
        for key in list(_cache):
            if key.startswith("view:") and key.endswith(":" + session_id):
                _cache.pop(key, None)


def _touch_media_session(session_id):
    now = time.monotonic()
    with _granted_lock:
        _pending_seen[session_id] = now
        _pending_media.setdefault(session_id, {})
        _pending_media.move_to_end(session_id)
        retired = [ident for ident, seen in _pending_seen.items() if ident != session_id and now - seen > MEDIA_IDLE_SECONDS]
        remaining = [ident for ident in _pending_media if ident not in retired]
        retired += remaining[:max(0, len(remaining) - MEDIA_SESSION_LIMIT)]
    for ident in retired:
        clear_media_session(ident)


def media_limit(path: Path) -> int:
    return MAX_VIDEO_BYTES if MEDIA_TYPES.get(path.suffix.lower(), "").startswith("video/") else MAX_MEDIA_BYTES


def _offer(session_id: str, asset: dict, root: Path, *, thumbnail: bool = False) -> str:
    """Authorize a named version without reading or copying it until it is displayed."""
    path = Path(asset["path"])
    stat = path.stat()
    stamp = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    full_ref = hashlib.sha256(f"{session_id}|{path}|{stamp}".encode()).hexdigest()
    token = hashlib.sha256(f"{full_ref}|thumb".encode()).hexdigest() if thumbnail else full_ref
    _touch_media_session(session_id)
    with _granted_lock:
        pending = _pending_media.setdefault(session_id, {})
        pending[token] = {"path": path, "stamp": stamp, "asset": {**asset, "mediaRef": full_ref}, "root": root, "thumbnail": thumbnail}
        while len(pending) > 30000:
            pending.pop(next(iter(pending)))
    return token


def _grant(session_id: str, path: str, root: Path) -> str:
    # Immutable bytes, not a mutable filename. Both thumbnail and full-size readers use this version.
    file = Path(path)
    stat = file.stat()
    if stat.st_size > media_limit(file):
        raise FileNotFoundError("That image is too large")
    digest, data = _digest(file, stat)  # unchanged files are not read or hashed again on every poll
    token = hashlib.sha256(f"{session_id}|{file}|{digest}".encode()).hexdigest()
    snapshot = root / ".agent_control" / "run-view" / "media" / (digest + file.suffix.lower())
    if not snapshot.exists():
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        temp = snapshot.with_name(f"{digest}.{threading.get_ident()}.tmp")
        copied = hashlib.sha256()
        with file.open("rb") as source, temp.open("wb") as target:
            while chunk := source.read(64 * 1024):
                copied.update(chunk)
                target.write(chunk)
        # Bind exactly the bytes copied, even if the source changed since hashing.
        digest = copied.hexdigest()
        token = hashlib.sha256(f"{session_id}|{file}|{digest}".encode()).hexdigest()
        snapshot = snapshot.with_name(digest + file.suffix.lower())
        os.replace(temp, snapshot)
    with _granted_lock:
        grants = _granted.setdefault(session_id, {})
        grants[token] = str(snapshot)
        # Bound authorization memory; old versions fail closed once retired.
        while len(grants) > 10000:
            grants.pop(next(iter(grants)))
    return token


def granted_media_file(broker, root: Path, session_id: str, media_id: str, *, rebuild: bool = False):
    """Resolve authorized media without reading its entire contents into memory."""
    with _granted_lock:
        path = (_granted.get(session_id) or {}).get(media_id)
        pending = (_pending_media.get(session_id) or {}).get(media_id)
        known = session_id in _granted or session_id in _pending_media
    if known:
        _touch_media_session(session_id)
    if path is None and rebuild and not known:
        try:
            run_view(broker, root, session_id)  # after a service restart: read the run once, then look again
        except Exception:  # noqa: BLE001
            return None
        with _granted_lock:
            path = (_granted.get(session_id) or {}).get(media_id)
            pending = (_pending_media.get(session_id) or {}).get(media_id)
    if path is None and pending:
        with _granted_lock:
            path = (_granted.get(session_id) or {}).get(pending["asset"]["mediaRef"])
        if path is None:
            file = pending["path"]
            stat = file.stat()
            if (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) != pending["stamp"]:
                raise FileNotFoundError("That recorded file has changed")
            ref = _grant(session_id, str(file), pending["root"])
            from .connected_story_media import bind
            with _granted_lock:
                path = _granted[session_id][ref]
                _granted[session_id][pending["asset"]["mediaRef"]] = path
                bind(pending["root"], session_id, [pending["asset"]], _granted[session_id])
        if pending.get("thumbnail"):
            snapshot = Path(path)
            thumb = _thumb(pending["root"], snapshot, snapshot.stat())
            if thumb:
                thumb_ref = _grant(session_id, thumb, pending["root"])
                with _granted_lock:
                    path = _granted[session_id][thumb_ref]
        with _granted_lock:
            _granted[session_id][media_id] = path
    if path is None:
        return None
    file = Path(path)
    mime = MEDIA_TYPES.get(file.suffix.lower())
    if not mime or not file.is_file() or file.stat().st_size > media_limit(file):
        raise FileNotFoundError("That image is missing or too large")
    return file, mime, file.name


def granted_media(broker, root: Path, session_id: str, media_id: str, *, rebuild: bool = False):
    found = granted_media_file(broker, root, session_id, media_id, rebuild=rebuild)
    return (found[0].read_bytes(), found[1], found[2]) if found else None


def _thumb(root: Path, path: Path, stat: os.stat_result) -> str | None:
    """A small WebP next to Neyvia's own state, made once per file version; None when Pillow can't read it."""
    digest = hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:24]
    target = root / ".agent_control" / "run-view" / "thumbs" / f"{digest}.webp"
    if target.is_file():
        return str(target)
    try:
        from PIL import Image
        from .image_budget import upright
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(path) as image:
            image.thumbnail((THUMB_EDGE, THUMB_EDGE))
            image = upright(image)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA")
            temp = target.with_suffix(".tmp")
            image.save(temp, "WEBP", quality=78)
            os.replace(temp, target)
        return str(target)
    except Exception:  # noqa: BLE001 - the gallery falls back to the image itself
        return None


def _folder_images(folder: Path, limit: int = 6) -> list[Path]:
    """The newest images directly inside a folder an item named (frames, samples); bounded."""
    found: list[tuple[float, Path]] = []
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries):
                if count > 4000:
                    break
                if entry.name.lower().endswith(IMAGE_EXT) and entry.is_file():
                    found.append((entry.stat().st_mtime, Path(entry.path)))
    except OSError:
        return []
    return [path for _, path in sorted(found, reverse=True)[:limit]]


def collect_assets(items: list[dict], *, root: Path, cwd: str | None, agent: str | None = None,
                   since: float | None = None) -> tuple[list[dict], list[dict]]:
    """(images and pages, local addresses) these items name, newest first. ``agent`` tags a sub-agent's."""
    assets: dict[str, dict] = {}
    urls: dict[str, dict] = {}
    folders_seen: set[str] = set()
    from .connected_chat_media import agent_places, in_agent_place
    places = agent_places(cwd)
    if isinstance(items, VersionedItems):
        if "assetItems" not in items.derived:
            items.derived["assetItems"] = [item for item in items if any(_candidates(item))]
        items = items.derived["assetItems"]
    for item in items:
        if item.get("kind") == "user" and not (item.get("data") or {}).get("brief"):
            continue  # Paul's own uploads are not outputs
        files, folders, found_urls = _candidates(item)
        at = item.get("at")
        for url in found_urls:
            data = item.get("data") or {}
            command = _unwrap(_text(data.get("command") or ""))
            launched = item.get("kind") == "tool" and data.get("category") == "command" and data.get("status") == "running" and bool(re.search(
                r"^(?:python\w*(?:\.exe)?\s+.*(?:http\.server|serve\w*\.py)|(?:npm|pnpm|yarn|npx)\s+.*(?:dev|start|vite|serve)|(?:uvicorn|vite)\b)", command, re.I))
            urls[url.rstrip(".,")] = {"url": url.rstrip(".,"), "at": at, "itemId": item.get("id"), "agent": agent,
                                     "launch": {"itemId": item.get("id"), "command": command, "status": "running", **(_parsed(data.get("execution")))} if launched and _parsed(data.get("execution")) else None}
        paths = [(_resolve(raw, cwd, root), "named") for raw in files]
        for folder in folders:
            key = os.path.normcase(folder)
            if key in folders_seen or len(folders_seen) > 40:
                continue
            folders_seen.add(key)
            try:
                if Path(folder).is_dir():
                    paths += [(path, "folder") for path in _folder_images(Path(folder))]
            except OSError:
                continue
        for path, how in paths:
            if path is None:
                continue
            suffix = path.suffix.lower()
            if suffix not in IMAGE_EXT + VIDEO_EXT + PAGE_EXT:
                continue
            key = os.path.normcase(str(path))
            data = item.get("data") or {}
            args = _parsed(data.get("input") or data.get("args"))
            named = str(args.get("path") or args.get("file_path") or "")
            write_path = _resolve(named, cwd, root) if named else None
            receipt = _parsed(data.get("outputReceipt"))
            receipt_path = _resolve(str(receipt.get("path") or ""), cwd, root) if receipt.get("path") else None
            digest = str(receipt.get("sha256") or "")
            bound = False
            if receipt_path is not None and os.path.normcase(str(receipt_path)) == key and re.fullmatch(r"[a-fA-F0-9]{64}", digest):
                try:
                    bound = path.stat().st_size <= media_limit(path) and _digest(path)[0] == digest.lower()
                except OSError:
                    pass
            generated = bound and data.get("generatedImage") is True and how == "named"
            written = (bound and item.get("kind") == "tool" and data.get("status") == "ok" and
                       str(data.get("name") or "").rsplit("__", 1)[-1] in ("write_file", "create_file", "save_image") and
                       write_path is not None and os.path.normcase(str(write_path)) == key)
            provenance = "generated" if generated else "written" if written else "discovered" if how == "folder" else "read" if data.get("name") == "view_image" else "mentioned"
            opened = how == "named" and data.get("name") == "view_image"  # that step of the chat shows it too
            if key in assets and not (generated or written or opened and assets[key]["kind"] == "file"):
                assets[key]["itemIds"].append(item.get("id"))
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if not path.is_file() or stat.st_size <= 0 or stat.st_size > media_limit(path):
                continue
            kind = "image" if suffix in IMAGE_EXT else "video" if suffix in VIDEO_EXT else "page"
            # A web page can make an agent write any path, so its words alone load no private picture (as in a reply).
            if kind != "page" and not (generated or written or opened or in_agent_place(path, cwd, places)):
                kind = "file"
            references = (assets.get(key) or {}).get("itemIds", []) + [item.get("id")]
            assets[key] = {"path": str(path), "name": path.name, "kind": kind,
                           "itemIds": references,
                           "at": at, "itemId": item.get("id"), "agent": agent, "how": how, "size": stat.st_size,
                           "modified": stat.st_mtime, "made": generated or written, "provenance": provenance,
                           "folder": str(path.parent) if how == "folder" else None, "contentSha256": digest.lower() if bound else None, "_stat": stat}
    # Images go through the chat's media route; a page opens in the artifact pane, which serves the PC's places only.
    rows = [row for row in assets.values()
            if row["kind"] == "file" or (row["kind"] in ("image", "video") and Path(row["path"]).suffix.lower() in MEDIA_TYPES) or (row["kind"] == "page" and _servable(root, Path(row["path"])))]
    rows.sort(key=lambda row: row["modified"], reverse=True)
    return rows, sorted(urls.values(), key=lambda row: str(row.get("at") or ""), reverse=True)


def made_files(items: list[dict], cwd: str | None, agent: str | None = None) -> list[dict]:
    """The files these items' own recorded edits created and that are still there, newest first, whatever their type."""
    if isinstance(items, VersionedItems) and "createdFiles" in items.derived:
        named = items.derived["createdFiles"]
    else:
        named = []  # what the history says; the folder and the agent belong to who asks, so they are not kept with it
        for item in items:
            data = item.get("data") or {}
            names = [row.get("path") for row in data.get("files") or [] if isinstance(row, dict) and row.get("kind") == "add"] if item.get("kind") == "diff" else []
            if item.get("kind") == "tool" and data.get("category") == "edit" and data.get("status") == "ok":
                # Neyvia's own agent has no diff rows: its write tool answers "created" and names the file.
                answer = str(data.get("output") or "")
                path = re.search(r'"path":\s*("(?:[^"\\]|\\.)*")', answer)
                names = (data.get("files") or [])[:1] or ([json.loads(path.group(1))] if path else []) if re.search(r'"status":\s*"created"', answer) else []
            named += [(str(name or ""), item.get("at"), item.get("id")) for name in names]
        if isinstance(items, VersionedItems):
            items.derived["createdFiles"] = named
    rows, seen = [], set()
    for name, at, identity in reversed(named):
        path = _resolve(name, cwd)
        if path is None or os.path.normcase(str(path)) in seen:
            continue
        seen.add(os.path.normcase(str(path)))
        try:
            if path.is_file():
                rows.append({"path": str(path), "name": path.name, "at": at, "itemId": identity, "agent": agent, "size": path.stat().st_size})
        except (OSError, ValueError):
            continue
        if len(rows) >= MAX_ASSETS:
            break
    return rows


def _http_page(url: str) -> dict:
    """Bounded exact-path HTTP observation; a TCP listener or redirect is not a usable page."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    parsed = urlparse(url)
    if parsed.hostname not in ("localhost", "127.0.0.1", "::1") or parsed.scheme != "http":
        return {"ok": False, "basis": "unconfirmed address"}
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(urllib.request.Request(url, headers={"Range": "bytes=0-4095"}), timeout=0.6) as response:
            sample = response.read(4096)
            mime = response.headers.get_content_type()
            ok = response.status in (200, 206) and mime in ("text/html", "application/xhtml+xml") and bool(sample.strip())
            return {"ok": ok, "status": response.status, "mime": mime, "path": parsed.path or "/", "observedAt": time.time()}
    except Exception:
        return {"ok": False, "basis": "HTTP page unconfirmed", "observedAt": time.time()}


def _launch_matches(url: str, receipt: dict | None) -> bool:
    """A port must belong to the process in the typed dispatch receipt; unknown stays unconfirmed."""
    if not receipt or not receipt.get("itemId") or type(receipt.get("pid")) is not int or not isinstance(receipt.get("createdAt"), (float, int)):
        return False
    try:
        import psutil
        process = psutil.Process(receipt["pid"])
        if abs(process.create_time() - receipt["createdAt"]) > 0.01:
            return False  # PID reuse is not the original launch
        port = urlparse(url).port or 80
        return any((connection.status == psutil.CONN_LISTEN or (connection.status == psutil.CONN_NONE and not connection.raddr))
                   and connection.laddr.port == port for connection in process.net_connections(kind="tcp"))
    except Exception:
        return False


def _alive(url: str) -> bool:
    return bool(_http_page(url)["ok"])


# -- LAYA ------------------------------------------------------------------------------------------

def laya_dispatch(data: dict) -> tuple[str, str] | None:
    # Typed tool dispatch only. Shell text, titles, echoed code and imports are not receipts.
    name = str(data.get("name") or "")
    args = _parsed(data.get("input") or data.get("args"))
    called = str(args.get("tool") or "")
    if (name.startswith(("neyvia.", "mcp__neyvia", "neyvia_")) or data.get("category") == "mcp") and LAYA_TOOL.fullmatch(called) and not LAYA_LOOKUP.search(called):
        return "neyvia", called
    if data.get("category") != "command" and LAYA_NAME.search(name) and not LAYA_LOOKUP.search(name):
        return "tool", name
    return None


def laya_steps(items: list[dict], agent: str | None = None) -> list[dict]:
    steps = []
    for item in items:
        data = item.get("data") or {}
        dispatch = laya_dispatch(data) if item.get("kind") == "tool" else None
        if not dispatch:
            continue
        how, called = dispatch
        status = str(data.get("status") or "unknown")
        outcome = "succeeded" if status == "ok" else "failed" if status in ("error", "failed", "refused") else "attempted"
        visual = bool(re.search(r"(?:^|[._])(?:look|glance|watch|screenshot|see|read_screen)(?:$|[._])", called, re.I))
        steps.append({"itemId": item.get("id"), "at": item.get("at"), "how": how, "agent": agent,
                      "what": _laya_words(how, str(data.get("name") or ""), called), "outcome": outcome,
                      "visual": visual, "running": status == "running"})
    return steps


def _laya_words(how: str, name: str, called: str) -> str:
    """'LAYA · glance contracts' from mcp__plugin_neyvia_neyvia__laya_glance_contracts or neyvia.laya.glance_contracts."""
    raw = called or (name if how == "tool" else "")
    if how == "tool":
        raw = raw.rsplit("__", 1)[-1]
    if not raw:
        return ""
    words = re.sub(r"^(?:neyvia[._])?(?:native[._])?(?:laya(?:3d)?[._])?(?:native[._])?", "", raw, flags=re.I)
    words = re.sub(r"[._]+", " ", words).strip()
    return f"LAYA · {words}" if words else "LAYA"


def _epoch(stamp: Any) -> float | None:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


# -- a sub-agent's own transcript -------------------------------------------------------------------

# Held transcripts, least recently read first. A Claude item carries up to 200 KB of text and a history holds up to
# HOLD_FACTOR x budget of them, so an unbounded map of every chat and sidechain ever shown grew the service by
# ~1.4 GB a minute on a busy day (7-8 Dec: 22.9 GB, commit nearly exhausted, C: filled through the pagefile).
_histories: OrderedDict[str, dict] = OrderedDict()
_history_locks: dict[str, threading.RLock] = {}
MAX_HISTORIES = 40  # transcripts held at once; the Agents view shows far fewer than this at a time
HISTORY_IDLE_S = 600.0  # a transcript no view has read for this long is let go; the next read starts it again
BUSY_WAIT_S = 6.0  # the chat screen's own read of the same chat holds the per-chat read slot for a few seconds
HOLD_FACTOR = 5  # a chat's held history stops growing at this many times its budget
FORCE_READ_S = 30.0  # an unchanged transcript is still read again this often (session state, run state)
BACKFILL_QUIET_S = 30.0  # a quiet chat with a change marker pages back through its older history this often
_rollouts: dict[str, Path] = {}


_versions = itertools.count(1)  # never reused: a transcript let go and read again is not mistaken for its old self


class VersionedItems(list):
    """Immutable published history, with the earliest changed offset from its predecessor."""
    def __init__(self, rows, version, previous_version=None, changed_from=0):
        super().__init__(rows)
        self.version = version
        self.previous_version = previous_version
        self.changed_from = changed_from
        self.derived = {}


def _marker(session_id: str):
    """A cheap change marker for a transcript, or None when there is none (then every poll reads it).
    A Codex chat is its rollout file: same size and mtime means nothing new was written."""
    parts = str(session_id).split(":", 3)
    if len(parts) != 4 or parts[0] != "external" or parts[1] != "codex":
        return None
    path = _rollouts.get(parts[3])
    try:
        if path is None or not path.is_file():
            path = _rollout_of(parts[3])
            if path is None:
                return None
            _rollouts[parts[3]] = path
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _earlier(page: dict) -> bool:
    return bool(page.get("has_earlier") or page.get("hasEarlier"))


def _page(reader, session_id: str, **kwargs) -> dict:
    """One page of a transcript. When another read of this chat is still running (adapter_busy: the chat screen
    reading it at the same moment), wait for that read to finish instead of failing the whole view."""
    deadline = time.monotonic() + BUSY_WAIT_S
    while True:
        try:
            return reader(session_id, **kwargs)
        except Exception as error:  # noqa: BLE001 - only a busy slot is waited out
            if getattr(error, "code", None) != "adapter_busy" or time.monotonic() > deadline:
                raise
            time.sleep(0.12)


def _history(broker, session_id: str, budget: int, reader=None, *, backfill=True) -> tuple[list[dict], dict, dict]:
    key = f"{id(broker)}:{session_id}"
    with _cache_lock:
        guard = _history_locks.setdefault(key, threading.RLock())
        _let_go_of_old_histories(keep=key)
    with guard:
        return _refresh_history(broker, session_id, budget, reader, backfill=backfill)


def _let_go_of_old_histories(keep: str) -> None:
    """Drop the least recently read transcripts beyond MAX_HISTORIES, and any idle past HISTORY_IDLE_S.
    Called under _cache_lock; a transcript being read right now (its lock is held) is skipped."""
    now = time.monotonic()
    if keep in _histories:
        _histories[keep]["usedAt"] = now
        _histories.move_to_end(keep)
    for key in list(_histories):
        if key == keep:
            continue
        if len(_histories) <= MAX_HISTORIES and now - _histories[key].get("usedAt", now) < HISTORY_IDLE_S:
            break  # oldest first: once the oldest is recent and the count fits, the rest are too
        lock = _history_locks.get(key)
        if lock is not None and not lock.acquire(blocking=False):
            continue
        try:
            _histories.pop(key, None)
            _history_locks.pop(key, None)
        finally:
            if lock is not None:
                lock.release()


def _refresh_history(broker, session_id: str, budget: int, reader=None, *, backfill=True) -> tuple[list[dict], dict, dict]:
    """A transcript held across reads. The first read takes ``budget`` items; every later read takes the newest page,
    fills a gap when more than a page arrived, and at most one older page while the history is incomplete (so old
    spawns are found over a few reads). A long chat is never paged through again on every poll."""
    key = f"{id(broker)}:{session_id}"
    history = _histories.setdefault(key, {"items": {}, "before": None, "complete": False})
    history["usedAt"] = time.monotonic()
    own = reader is None  # the chat's own transcript, read through the broker (it may have a change marker)
    reader = reader or broker.read
    held = history["items"]
    seq = lambda item: item.get("seq", 0)  # noqa: E731
    changed_seq = None
    def keep(rows):
        nonlocal changed_seq
        for item in rows:
            key = item.get("seq", item.get("id"))
            if held.get(key) != item:
                # Readers may reuse mutable dictionaries; hold our own snapshot.
                import copy
                held[key] = copy.deepcopy(item)
                value = seq(item)
                changed_seq = value if changed_seq is None else min(changed_seq, value)
    first = not held
    previous_max = history.get("maxSeq")
    mark = _marker(session_id) if own else None
    quiet = (mark is not None and history.get("mark") == mark and history.get("page") is not None
             and time.monotonic() - history.get("readAt", 0.0) < FORCE_READ_S)
    if quiet:
        # Nothing was written since the last read: reuse it (a long chat's read costs seconds) with the run as it is now.
        page = dict(history["page"])
        latest = getattr(broker, "latest_run", None)
        if callable(latest):
            page["run"] = latest(session_id)
    else:
        page = _page(reader, session_id, limit=min(budget, 200), **({"recent": True} if own else {}))
        history.update(mark=mark, readAt=time.monotonic(), page={key: value for key, value in page.items() if key != "items"})
    newest = [] if quiet else page.get("items") or []
    keep(newest)
    if newest:
        low = min(seq(item) for item in newest)
        if history["before"] is None:
            history["before"], history["complete"] = low, not _earlier(page)
        elif previous_max is not None and low > previous_max and _earlier(page):
            # More arrived since the previous read than one page holds: read back to what is already held.
            cursor, spent = low, 0
            while cursor > previous_max and spent < budget:
                rows = _page(reader, session_id, before_seq=cursor, limit=200).get("items") or []
                lowest = min((seq(item) for item in rows), default=cursor)
                if not rows or lowest >= cursor:
                    break
                keep(rows)
                cursor, spent = lowest, spent + len(rows)
    elif not quiet and not _earlier(page):
        history["complete"] = True
    # Older pages, a few per read so the first answer comes quickly: one with the first read, then two per read until
    # the budget is held, then one up to the hold cap: on every read for a transcript without a change marker, at
    # most every BACKFILL_QUIET_S for a quiet one (a long chat's page costs seconds). A busy chat's polls cost one
    # read each and a quiet one's none once its history is held.
    allow_backfill = backfill
    backfill = mark is None or (quiet and time.monotonic() - history.get("backfillAt", 0.0) >= BACKFILL_QUIET_S)
    if backfill and mark is not None:
        history["backfillAt"] = time.monotonic()
    remaining = 200 if first else 400 if len(held) < budget else 200 if backfill and len(held) < budget * HOLD_FACTOR else 0
    if not allow_backfill:
        remaining = 0
    while not history["complete"] and history["before"] is not None and remaining > 0:
        older = _page(reader, session_id, before_seq=history["before"], limit=min(remaining, 200))
        rows = older.get("items") or []
        if not rows:
            history["complete"] = not _earlier(older)
            break
        before = min(seq(item) for item in rows)
        if before >= history["before"]:
            break
        keep(rows)
        history["before"] = before
        history["complete"] = not _earlier(older)
        remaining -= len(rows)
    ordered = history.get("ordered")
    if changed_seq is not None or ordered is None:
        from bisect import bisect_left
        previous_version = ordered.version if ordered is not None else None
        changed_from = bisect_left(ordered, changed_seq, key=seq) if ordered and changed_seq is not None else 0
        ordered = VersionedItems(sorted(held.values(), key=seq), next(_versions),
                                 previous_version, changed_from)
        history.update(ordered=ordered, maxSeq=seq(ordered[-1]) if ordered else None)
    coverage = {"observedItems": len(ordered), "complete": history["complete"],
                "beforeSeq": None if history["complete"] else history["before"], "sessionId": session_id}
    return ordered, page, coverage


def _child_items(broker, parent_id: str, row: dict):
    if row.get("childId"):
        items, page, coverage = _history(broker, row["childId"], 120)
        return items, page.get("session"), page.get("plan"), coverage
    if row.get("app") == "claude-code" and row.get("toolId"):
        from .agents_subthread import read as read_subagent
        def reader(_, **kwargs):
            return read_subagent(broker, parent_id, row["toolId"], agent_hint=row.get("agentId"), **kwargs)
        items, page, coverage = _history(broker, f"{parent_id}:sidechain:{row['toolId']}", 120, reader)
        return items, None, page.get("plan"), coverage
    return [], None, None, {"complete": False, "source": "unreadable"}


MAX_POINTS = 8


def progress_points(items: list[dict], plan: dict | None) -> dict:
    """An agent's progress as real points: its own plan's steps when it keeps one, else each report it made (the
    first sentence of every reply, at the time it said it), newest last. Nothing is estimated."""
    steps = [step for step in (plan or {}).get("items") or [] if isinstance(step, dict) and str(step.get("text") or "").strip()]
    if steps:
        return {"kind": "plan", "points": [{"text": _first_line(step.get("text"), limit=140), "status": str(step.get("status") or "pending"),
                                            "active": _first_line(step.get("active") or "", limit=140) or None} for step in steps]}
    points = []
    for item in items:
        data = item.get("data") or {}
        if item.get("kind") != "assistant" or not str(data.get("text") or "").strip():
            continue
        first = re.split(r"(?<=[.!?])\s+|\n", re.sub(r"[`*_]|\[([^\]]{0,500}+)\]\([^)]*\)", r"\1", str(data["text"]).strip()), maxsplit=1)[0]
        points.append({"text": _first_line(first, limit=140), "at": item.get("at"), "status": "completed"})
    return {"kind": "reports", "points": points[-MAX_POINTS:]}


_profiles: dict[str, dict] = {}


_rollout_index: dict[tuple[str, str], Path] = {}
_rollout_index_at = 0.0
_rollout_lock = threading.Lock()
_THREAD_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ROLLOUT_RESCAN_S = 2.0


def _rollout_of(thread_id: str) -> Path | None:
    """A Codex thread's rollout file. One scan of the Codex session folders answers every chat: the cold chat list
    globbed every day folder once per Codex chat, about half of its 10 s (2 Nov, scratch 48423). A thread the index
    does not know, or a file that moved, rescans at most every ROLLOUT_RESCAN_S; threads that ask during a scan wait
    for it. Off: NEYVIA_ROLLOUT_INDEX=0 globs once per thread as before."""
    global _rollout_index_at
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if os.environ.get("NEYVIA_ROLLOUT_INDEX", "1") == "0" or not _THREAD_ID.fullmatch(str(thread_id)):
        return _rollout_glob(home, thread_id)
    key = (str(home), str(thread_id))
    with _rollout_lock:
        hit = _rollout_index.get(key)
        if hit is not None and hit.is_file():
            return hit
        if time.monotonic() - _rollout_index_at < ROLLOUT_RESCAN_S and hit is None:
            return None
        index: dict[tuple[str, str], Path] = {}
        # Later entries win, in the same order the glob used to look: sessions over archived, day folders over flat.
        for folder in ("archived_sessions", "sessions"):
            base = home / folder
            if base.is_dir():
                for path in [*base.glob("rollout-*.jsonl"), *base.glob("*/*/*/rollout-*.jsonl")]:
                    found = _THREAD_ID.search(path.name[-48:])
                    if found and path.name.endswith(f"-{found.group(0)}.jsonl"):
                        index[(str(home), found.group(0))] = path
        _rollout_index.clear()
        _rollout_index.update(index)
        _rollout_index_at = time.monotonic()
        return index.get(key)


def _rollout_glob(home: Path, thread_id: str) -> Path | None:
    for folder in ("sessions", "archived_sessions"):
        base = home / folder
        if base.is_dir():
            hits = list(base.glob(f"*/*/*/rollout-*-{thread_id}.jsonl")) or list(base.glob(f"rollout-*-{thread_id}.jsonl"))
            if hits:
                return hits[0]
    return None


def codex_profile(thread_id: str) -> dict:
    """A Codex sub-agent's nickname and what it set out to do, from its own rollout. Codex keeps the task its lead
    sent encrypted, so the agent's first words of its own (after the history it was forked with) say it plainly."""
    known = _profiles.get(thread_id)
    if known and known.get("opening"):
        return known
    path = _rollout_of(thread_id)
    profile: dict[str, Any] = {}
    if path is None:
        return profile
    own, started = None, False
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for index, line in enumerate(handle):
                if index > 4000:
                    break
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                payload = entry.get("payload") or {}
                if index == 0 and entry.get("type") == "session_meta":
                    profile["nickname"] = payload.get("agent_nickname") or None
                    profile["role"] = payload.get("agent_role") or None
                    own = payload.get("agent_path")
                    continue
                kind = payload.get("type")
                if not started:
                    # Its own life starts when its settings apply or its lead's task reaches it.
                    started = kind == "thread_settings_applied" or (kind == "agent_message" and (not own or payload.get("recipient") == own))
                    continue
                if kind == "message" and payload.get("role") == "assistant":
                    text = " ".join(str(part.get("text") or "") for part in payload.get("content") or []
                                    if isinstance(part, dict) and part.get("type") in ("output_text", "text")).strip()
                    if text:
                        profile["opening"] = _tail(re.split(r"\n\s*\n", text)[0], 600) if len(text) > 600 else text
                        break
    except OSError:
        return profile
    _profiles[thread_id] = profile
    return profile


def _summarise_child(broker, root: Path, parent_id: str, row: dict, cwd: str | None, since: float | None) -> dict:
    try:
        items, session, plan, coverage = _child_items(broker, parent_id, row)
    except Exception as error:  # noqa: BLE001 - one unreadable agent never hides the others
        return {"error": str(getattr(error, "message", None) or error)[:200]}
    from .connected_task_progress import child_progress
    summary: dict[str, Any] = {"itemCount": len(items), "coverage": coverage, **child_progress(items, session, plan)}
    if row.get("app") == "codex" and row.get("threadId"):
        try:
            summary.update(codex_profile(str(row["threadId"])))
        except Exception:  # noqa: BLE001 - a name is a nicety; the card shows without it
            pass
    for item in reversed(items):
        kind, data = item.get("kind"), item.get("data") or {}
        if "lastAction" not in summary and kind == "tool" and not data.get("agentActivity"):
            summary["lastAction"] = _action_of(item)
            summary["lastActionAt"] = item.get("at")
            summary["lastActionRunning"] = data.get("status") == "running"
        if "lastOutput" not in summary and kind == "assistant" and str(data.get("text") or "").strip():
            summary["lastOutput"] = _tail(data.get("text"), 600)
            summary["lastOutputAt"] = item.get("at")
        if "lastAction" in summary and "lastOutput" in summary:
            break
    summary["toolCount"] = sum(1 for item in items if item.get("kind") == "tool" and not (item.get("data") or {}).get("agentActivity"))
    if session:
        summary["sessionStatus"] = session.get("status")
        summary["updatedAt"] = session.get("updated_at")
    summary["assets"], summary["urls"] = collect_assets(items, root=root, cwd=cwd, agent=row["id"], since=since)
    summary["madeFiles"] = made_files(items, cwd, agent=row["id"])
    summary["laya"] = laya_steps(items, agent=row["id"])
    # Its own sub-agents (an agent that delegates further) show under it. Codex also logs messages between
    # siblings in each agent's thread; only agents under its own path ('/root/a' -> '/root/a/b') are its children.
    own = str(row.get("path") or "").rstrip("/")
    summary["children"] = [child for child in roster(items, parent_id=row.get("childId") or parent_id, app=row.get("app") or "")
                           if child.get("threadId") != str(parent_id).split(":")[-1]
                           and (not child.get("path") or (own and str(child["path"]).startswith(own + "/")))
                           and (child.get("path") or not child.get("threadId"))]
    return summary


# -- the view --------------------------------------------------------------------------------------

def _read_parent(broker, session_id: str):
    items, page, coverage = _history(broker, session_id, MAX_PARENT_ITEMS)
    return items, page.get("session") or {}, page.get("run"), coverage


def build(broker, root: Path, session_id: str) -> dict:
    _touch_media_session(session_id)
    items, session, run, parent_coverage = _read_parent(broker, session_id)
    app = str(session.get("app") or (session_id.split(":")[1] if ":" in session_id else ""))
    cwd = session.get("cwd")
    since = _epoch(session.get("created_at"))
    working = bool(run and run.get("state") in ("running", "starting", "waiting", "waiting_approval", "waiting_input")) \
        or session.get("status") in ("working", "waiting_approval", "waiting_input")
    import copy
    derived = items.derived if isinstance(items, VersionedItems) else {}
    if "roster" not in derived:
        derived["roster"] = roster(items, parent_id=session_id, app=app)
        derived["laya"] = laya_steps(items)
        derived["itemIds"] = {item.get("id") for item in items}
    agents = copy.deepcopy(derived["roster"])
    from .connected_task_progress import delegated_roster
    known = {row.get("childId") for row in agents if row.get("childId")}
    agents += [row for row in delegated_roster(broker, session_id) if not row.get("childId") or row["childId"] not in known]

    assets, urls = collect_assets(items, root=root, cwd=cwd, since=since)
    parent_assets = list(assets)
    files = made_files(items, cwd)
    laya = copy.deepcopy(derived["laya"])

    def apply(row: dict, summary: dict) -> list[dict]:
        """Fold an agent's own thread into its row; returns the agents it started."""
        nonlocal assets, urls, laya, files
        if summary.get("error"):
            row["readError"] = summary["error"]
        row["lastAction"] = summary.get("lastAction") or row["lastAction"]
        row["lastActionRunning"] = bool(summary.get("lastActionRunning"))
        row["lastActionAt"] = summary.get("lastActionAt")
        row["coverage"] = summary.get("coverage", {"complete": False})
        row["lastOutput"] = summary.get("lastOutput") or row["lastOutput"]
        row["toolCount"] = summary.get("toolCount", row["toolCount"])
        row["progress"] = summary.get("progress") or row.get("progress")
        row["plan"] = summary.get("plan")
        row["blocker"] = summary.get("blocker") or row.get("blocker") or ""
        row["nickname"] = summary.get("nickname") or row.get("nickname")
        row["opening"] = summary.get("opening") or row.get("opening") or ""
        heard = [stamp for stamp in (summary.get("lastActiveAt"), summary.get("lastActionAt"), summary.get("lastOutputAt"), (row.get("plan") or {}).get("updatedAt"), row.get("endedAt")) if stamp]
        row["lastActiveAt"] = max(heard, key=lambda stamp: _epoch(stamp) or 0) if heard else None
        status = summary.get("sessionStatus")
        if row["status"] not in ("done", "interrupted", "error") and status in ("working", "waiting_approval", "waiting_input", "blocked", "idle", "error", "failed", "stopped"):
            row["status"] = {"working": "running", "waiting_approval": "blocked", "waiting_input": "blocked", "failed": "error", "stopped": "interrupted"}.get(status, status)
            row["observation"] = {"source": "child session", "event": status, "at": summary.get("updatedAt")}
        if row["status"] != "running":
            row["lastActionRunning"] = False
        assets += [{**asset, "agent": row["id"]} for asset in summary.get("assets") or []]  # the cached summary stays as read
        urls += [{**url, "agent": row["id"]} for url in summary.get("urls") or []]
        files += [{**file, "agent": row["id"]} for file in summary.get("madeFiles") or []]
        laya += [{**step, "agent": row["id"], "running": bool(step.get("running")) and row["status"] == "running"} for step in summary.get("laya") or []]
        row["images"] = len(summary.get("assets") or [])
        return [{**child, "id": f"{row['id']}>{child['id']}", "parentAgent": row["id"], "readable": bool(child.get("childId"))}
                for child in summary.get("children") or []]

    details = _details.setdefault(f"{id(broker)}:{session_id}", {})
    all_agents, queue, visited, pending = [], list(agents), {session_id}, []
    reads = 0
    while queue:
        # New / least recently read children go first. No first-64 starvation on later polls.
        queue.sort(key=lambda row: details.get(row.get("childId") or row["id"], {}).get("at", 0))
        row = queue.pop(0)
        identity = row.get("childId") or row["id"]
        if identity in visited:
            continue
        visited.add(identity)
        entry = details.get(identity)
        # A finished agent's thread does not change: read it again only now and then, not on every poll.
        settled = entry and row["status"] in ("done", "interrupted", "error") and not (entry.get("summary") or {}).get("error") \
            and time.time() - entry["at"] < CHILD_SETTLED_S
        if row.get("readable") and reads < 64 and not settled:
            summary = _summarise_child(broker, root, session_id, row, cwd, since)
            if summary.get("error") and entry:
                summary = {**entry.get("summary", {}), **summary}
            entry = details[identity] = {"at": time.time(), "summary": summary}
            reads += 1
        elif not entry:
            pending.append(row)
        summary = (entry or {}).get("summary", {})
        children = apply(row, summary)
        row["detailReadAt"] = (entry or {}).get("at")
        if row["status"] == "running" and (summary.get("error") or not entry or time.time() - entry["at"] > 15):
            row["status"] = "unknown"
            row["lastActionRunning"] = False
        all_agents.append(row)
        queue.extend(children)
    queue = pending
    seen, merged = set(), []
    for asset in sorted(assets, key=lambda row: (row["modified"], bool(row.get("made")), row["kind"] != "file"), reverse=True):
        key = os.path.normcase(asset["path"])
        if key not in seen:
            seen.add(key)
            merged.append(asset)
    observed_assets = len(merged)
    # A finished helper's list is kept for a while, so look again whether its files are still there.
    files = [file for file in {os.path.normcase(file["path"]): file for file in sorted(files, key=lambda file: _epoch(file.get("at")) or 0)}.values()
             if os.path.isfile(file["path"])][::-1]
    for index, asset in enumerate(merged):
        asset.pop("_stat", None)
        asset["thumbRef"] = None
        if asset["kind"] in ("image", "video"):
            try:
                asset["mediaRef"] = _offer(session_id, asset, root)
                if asset["kind"] == "image" and index < MAX_ASSETS:
                    asset["thumbRef"] = _offer(session_id, asset, root, thumbnail=True)
            except OSError:
                asset["mediaRef"] = None
    for asset in assets:
        asset.pop("_stat", None)
    counts = {state: sum(1 for row in all_agents if row["status"] == state) for state in ("running", "done", "interrupted", "error", "unknown", "idle", "blocked")}
    previews = _previews(merged, urls)
    laya.sort(key=lambda step: str(step.get("at") or ""))
    from .connected_story_store import publish
    # Keep all observed media in Story. The board's gallery retains its bounded view.
    granted = {asset["path"]: asset for asset in merged}
    parent_assets = [asset for asset in parent_assets if asset["kind"] != "file"]  # the story shows pictures, it opens nothing
    story_assets = [{**granted.get(asset["path"], asset), "itemIds": asset.get("itemIds")} for asset in parent_assets]
    for asset in merged:
        if asset.get("agent") and asset["kind"] != "file":
            owner = next((row for row in all_agents if row["id"] == asset["agent"]), {})
            if owner.get("toolId"):
                story_assets.append({**asset, "itemIds": [owner["toolId"]]})
    from .connected_story_media import bind as bind_story_media
    with _granted_lock:
        saved = bind_story_media(root, session_id, [], _granted.setdefault(session_id, {}), item_ids=derived["itemIds"])
    # Saved versions win for moments already displayed; undisplayed files remain lazy.
    saved_keys = {(asset.get("itemId"), asset.get("path")) for asset in saved}
    saved_keys |= {(ident, asset.get("path")) for asset in saved for ident in asset.get("itemIds", [])}
    story_assets = [{**asset, "itemIds": [ident for ident in asset.get("itemIds") or [asset.get("itemId")] if (ident, asset.get("path")) not in saved_keys]} for asset in story_assets]
    story_assets = [asset for asset in story_assets if asset["itemIds"]] + saved
    return {
        "sessionId": session_id, "app": app, "working": working, "cwd": cwd,
        "agents": all_agents, "counts": {**counts, "total": len(all_agents)},
        "assets": [{k: v for k, v in asset.items() if k != "itemIds"} for asset in merged[:MAX_ASSETS]],
        # Every file the chat and its helpers created that is still there (the chat's Files made); pictures also stand in "assets".
        "madeFiles": files[:MAX_ASSETS], "preview": previews[0] if previews else None, "previews": previews[:12],
        "story": publish(broker, root, session_id, items, story_assets, parent_coverage["complete"],
                         models=(session.get("model"), (run or {}).get("model")), provider=session.get("model_provider") or ""),
        "laya": {"steps": laya[-40:], "count": len(laya), "lastAt": laya[-1]["at"] if laya else None,
                 "attempted": len(laya), "succeeded": sum(step["outcome"] == "succeeded" for step in laya),
                 "failed": sum(step["outcome"] == "failed" for step in laya),
                 "active": any(step["running"] and step["visual"] for step in laya)},
        "coverage": {"parent": parent_coverage, "children": [row.get("coverage") for row in all_agents],
                     "pendingAgents": [row.get("childId") or row["id"] for row in queue],
                     "complete": parent_coverage["complete"] and not queue and all((row.get("coverage") or {}).get("complete") for row in all_agents),
                     "assets": {"observed": observed_assets, "shown": min(len(merged), MAX_ASSETS), "truncated": observed_assets > MAX_ASSETS, "folderLimit": 6, "folderScanLimit": 4000}},
        "readAt": time.time(), "reading": __import__("grant_agent.reading_freshness", fromlist=["reading"]).reading(time.time(), "preview"),
    }


def _previews(assets: list[dict], urls: list[dict]) -> list[dict]:
    """Viewable outputs, newest first: images and pages the run made, and local servers that still answer."""
    rows = [{"kind": asset["kind"], "target": asset["path"], "label": asset["name"], "at": asset.get("at"), "modified": asset["modified"],
             "agent": asset.get("agent"), "provenance": asset.get("provenance"), "mediaRef": asset.get("mediaRef"), "thumbRef": asset.get("thumbRef")}
            for asset in assets if asset.get("made")]
    live = []
    from .local_pages import observe
    for url, observation in zip(urls[:6], observe([url["url"] for url in urls[:6]], _http_page)):
        confirmed = bool(observation["ok"] and _launch_matches(url["url"], url.get("launch")))
        live.append({"kind": "url", "target": url["url"], "label": urlparse(url["url"]).netloc, "at": url.get("at"),
                     "modified": _epoch(url.get("at")) or 0, "agent": url.get("agent"), "mediaRef": None, "thumbRef": None,
                     "confirmed": confirmed, "launch": url.get("launch"), "http": observation,
                     "basis": "Run dispatch process owns listener + exact HTTP page" if confirmed else "Mentioned local address — HTTP page reachable" if observation["ok"] else "Mentioned local address — HTTP unconfirmed"})
    seen, result = set(), []
    for row in sorted(rows + live, key=lambda row: row.get("modified") or 0, reverse=True):
        if row["target"] not in seen:
            seen.add(row["target"])
            result.append(row)
    return result


def run_view(broker, root: Path, session_id: str) -> dict:
    """The chat screen's view of a run; read at most every 2 s per chat however many screens ask."""
    if not isinstance(session_id, str) or not session_id.startswith("external:"):
        from .connected_sessions.broker import ConnectedError
        raise ConnectedError("invalid_request", "id is a chat id (external:<app>:<device>:<chat>).")
    return _cached(f"view:{id(broker)}:{Path(root).resolve()}:{session_id}", 2.0, lambda: build(broker, Path(root), session_id))
