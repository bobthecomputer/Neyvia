"""Process-local CUA registration; never changes a user's CLI settings."""
from __future__ import annotations
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger(__name__)

# Agents can control apps on Windows only (cua_upstream.WINDOWS_ONLY). Elsewhere just the ports of the development
# hosts carry these tools; in any other chat they could only say no.
PORTS_OUTSIDE_WINDOWS = frozenset((47881, *range(48171, 48180), *range(48701, 48710), *range(48751, 48760),
                                   *range(49031, 49040), *range(49095, 49099)))


def valid_backend_url(url):
    """A Neyvia service on this PC, on whichever port it runs; never a remote origin."""
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"} and parsed.port
                    and not (parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment))
    except (TypeError, ValueError):
        return False


# The small program that starts these tools without a console window is compiled on this PC (cua_native._compile). Where
# that is not possible (antivirus, a company or school rule, no .NET), chats run without computer use.
HOST_RETRY_SECONDS = 600
NO_COMPUTER_USE = ("This chat runs without computer use, because the small helper program for it could not be built on this PC. "
                   "Everything else works. If an antivirus or a company rule blocks new programs, allow Neyvia's folder there; "
                   "Neyvia tries again by itself.")
_host_lock = threading.Lock()
_failed_at = None  # this process's own memory of the mark below, for a folder that cannot be written to
_told = set()


def _mark():
    """Beside the helper: its age tells every Neyvia process when building it last failed."""
    from .cua_native import NativeWorker
    return NativeWorker.build_folder() / "stdio-host.failed"


def _failed_for():
    """Seconds since the helper could not be built, or None."""
    try:
        return max(0.0, time.time() - _mark().stat().st_mtime)
    except OSError:
        return None if _failed_at is None else time.monotonic() - _failed_at


def _failed(reason):
    global _failed_at
    _failed_at = time.monotonic()
    try:
        _mark().parent.mkdir(parents=True, exist_ok=True)
        _mark().write_text(reason, encoding="utf-8")
    except OSError:
        pass


def _build_host(again=False):
    global _failed_at
    from .cua_native import NativeWorker
    with _host_lock:
        if not again and _failed_for() is not None:  # another chat just waited for the same thing
            return None
        try:
            host = NativeWorker.stdio_host()
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:500]}"
            if not again:
                log.warning("Chats run without computer use: the helper program could not be built (%s)", reason)
            _failed(reason)
            return None
        _failed_at = None
        try:
            _mark().unlink(missing_ok=True)
            _told_file().unlink(missing_ok=True)
            _told.clear()
        except OSError:
            pass
        return host


def _host():
    """The helper, or None where this PC does not let it be built. Only the first chat waits for the compiler; after a
    failure it is tried again now and then, off to the side."""
    failed = _failed_for()
    if failed is None:
        return _build_host()
    if failed >= HOST_RETRY_SECONDS:
        _failed("trying again")
        threading.Thread(target=_build_host, args=(True,), name="cua-host-retry", daemon=True).start()
    return None


def _told_file():
    return _mark().with_name("stdio-host.told")


def missing_note(chat_id):
    """What a chat says, once, when this PC let it start only without computer use; otherwise ""."""
    chat_id = str(chat_id or "")
    if not chat_id or chat_id in _told or _failed_for() is None:
        return ""
    if len(_told) > 5000:
        _told.clear()
    _told.add(chat_id)
    try:  # some chats start a program of their own for every message, so it is remembered beside the mark too
        file = _told_file()
        if file.is_file() and chat_id in file.read_text(encoding="utf-8").splitlines():
            return ""
        with file.open("a" if not file.is_file() or file.stat().st_size < 200_000 else "w", encoding="utf-8") as told:
            told.write(chat_id + "\n")
    except (OSError, UnicodeError):
        pass
    return NO_COMPUTER_USE


def server_spec(chat_id, app, title=""):
    url = os.environ.get("NEYVIA_UI_BACKEND_URL", "")  # the service writes its own address here when it starts
    if not valid_backend_url(url):
        return None
    source = Path(__file__).resolve().parents[1]
    if os.name == "nt":
        host = _host()
        if host is None:
            return None
        command, args = str(host), [sys.executable]
    elif urlparse(url).port not in PORTS_OUTSIDE_WINDOWS:
        return None
    else:
        command, args = sys.executable, ["-B", "-P", "-m", "grant_agent.neyvia_cua_mcp"]  # -P: never the project's own modules
    return {"command": command, "args": args,
            "env": {"PYTHONPATH": str(source), "NEYVIA_UI_BACKEND_URL": url, "NEYVIA_CHAT_ID": str(chat_id), "NEYVIA_APP": app, "NEYVIA_CHAT_TITLE": title[:120]}}


def claude_args(chat_id, title=""):
    spec = server_spec(chat_id, "claude", title)
    return ["--mcp-config", json.dumps({"mcpServers": {"neyvia-cua": spec}}, ensure_ascii=True)] if spec else []


def codex_config(chat_id, app="codex"):
    spec = server_spec(chat_id, app)
    return {"mcp_servers.neyvia-cua": {**spec, "enabled": True, "startup_timeout_sec": 30, "tool_timeout_sec": 610}} if spec else {}


# Words that mean the person wants something done in a desktop app or on the screen. Broad on purpose: a miss
# leaves the turn without computer-use tools, a false hit only costs the old start-up wait.
_COMPUTER_USE_WORDS = re.compile(
    r"\b(?:computer[- ]?use|cua|laya|desktop|screen(?:shot)?s?|windows?|apps?|applications?|programs?|"
    r"click(?:s|ed|ing)?|double[- ]click|right[- ]click|scroll|drag|mouse|cursor|keyboard|hotkey|type (?:in|into)|"
    r"launch(?:es|ed|ing)?|open (?:up )?(?:the |my |a |an )?[a-z]+ (?:app|window|program)|"
    r"preview|grants?|browser|edge|chrome|firefox|explorer|notepad|paint|blender|unity|godot|luanti|minetest|"
    r"steam|game|play(?:ing)?)\b", re.IGNORECASE)


def turn_wants_computer_use(state_root, chat_id, message):
    """Whether this chat turn starts the neyvia-cua MCP server (its tool list waits on the live service, often
    seconds, and every turn would wait for it). Yes when the chat already has a computer-use session (open or
    ended: a follow-up such as "resume" says nothing about apps), when the message names a granted app, or when
    it uses computer-use words. Anything unreadable counts as yes."""
    try:
        directory = Path(state_root) / ".neyvia" / "cua"
        apps = set()
        sessions = directory / "sessions.json"
        if sessions.is_file():
            for row in json.loads(sessions.read_text(encoding="utf-8")).get("sessions", []):
                if str((row.get("owner") or {}).get("chatId") or "") == str(chat_id):
                    return True
                apps.update(str(item.get("name") or item.get("app") or "").lower() for item in row.get("allow") or [])
        permissions = directory / "app-permissions.json"
        if permissions.is_file():
            apps.update(str(key).lower() for key in json.loads(permissions.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, AttributeError):
        return True
    text = str(message or "")
    if _COMPUTER_USE_WORDS.search(text):
        return True
    words = set(re.findall(r"[a-z0-9][a-z0-9_.-]*", text.lower()))
    return any(app and app in words for app in apps)
