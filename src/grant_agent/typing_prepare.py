"""While a person types in a chat: get that chat's project ready, without spending anything (plan 40 #34).

Three safe steps, each an existing mechanism:
- the project's warm interpreter (warm_sessions) is kept from idling out, or started again after it did, so the
  retained Codex connection it holds is still there at Send (a reaped one costs a cold start of 10-100 s);
- the tracked project files the draft names are read once, so the agent's first reads come from a warm disk cache;
- this service's token tables are loaded, which the first send would otherwise pay for.
The draft never leaves this PC's service and never reaches a model; nothing is written; a newer draft or another
project stops the work still running for the old one. Off: NEYVIA_TYPING_PREPARE=0, or the composer setting.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import git_look

MAX_FILES = 6
MAX_FILE_BYTES = 1024 * 1024
MAX_DRAFT_CHARS = 8000
LIST_SECONDS = 60.0  # how long one project's tracked-file list is reused
# Names that look like a file the person means (src/app.py, NxThread.jsx, `README.md`).
FILE_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/\\]*\.[A-Za-z0-9]{1,8}\b")
# Never read these, even when named and tracked: secrets stay closed until the agent is asked to open them.
PRIVATE = re.compile(r"(^|[\\/])(\.env[^\\/]*|[^\\/]*\.(pem|key|p12|pfx|kdbx)|id_[a-z0-9]+|[^\\/]*secret[^\\/]*|[^\\/]*credential[^\\/]*)$", re.I)

_lock = threading.Lock()
_lists: dict[str, tuple[float, list[str]]] = {}
_generations: dict[str, tuple[int, str]] = {}  # chat -> (latest generation, its project)


def enabled() -> bool:
    return os.environ.get("NEYVIA_TYPING_PREPARE", "1").strip().lower() not in {"0", "false", "off", "no"}


def named_files(draft: str) -> list[str]:
    seen: list[str] = []
    for match in FILE_WORD.finditer(draft[:MAX_DRAFT_CHARS]):
        word = match.group(0).replace("\\", "/").strip("./")
        if word and word.lower() not in {w.lower() for w in seen}:
            seen.append(word)
    return seen[:24]


def _tracked(project: Path) -> list[str]:
    key = str(project).casefold()
    with _lock:
        cached = _lists.get(key)
        if cached and time.monotonic() - cached[0] < LIST_SECONDS:
            return cached[1]
    try:
        done = git_look.run(project, "ls-files", "-z", capture_output=True, timeout=5)
        files = [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name] if done.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        files = []
    with _lock:
        _lists[key] = (time.monotonic(), files)
    return files


def likely_files(project: Path, draft: str) -> list[str]:
    """Tracked files the draft names, by path ending or by file name; never an untracked or private file."""
    words = named_files(draft)
    if not words:
        return []
    tracked = _tracked(project)
    by_name: dict[str, list[str]] = {}
    for name in tracked:
        by_name.setdefault(name.rsplit("/", 1)[-1].lower(), []).append(name)
    picked: list[str] = []
    for word in words:
        lower = word.lower()
        if "/" in lower:
            hits = [name for name in by_name.get(lower.rsplit("/", 1)[-1], []) if name.lower().endswith(lower)]
        else:
            hits = by_name.get(lower, [])
        for name in hits[:2]:  # an ambiguous name is not worth reading every copy of
            if name not in picked and not PRIVATE.search(name):
                picked.append(name)
        if len(picked) >= MAX_FILES:
            break
    return picked[:MAX_FILES]


def _current(chat: str, generation: int, project: str) -> bool:
    with _lock:
        return _generations.get(chat) == (generation, project)


def _read(project: Path, names: list[str], chat: str, generation: int, out: dict[str, Any]) -> None:
    started = time.perf_counter()
    for name in names:
        if not _current(chat, generation, str(project)):
            out["stopped"] = "a newer draft or another project"
            break
        path = (project / name).resolve()
        if not path.is_relative_to(project) or not path.is_file():
            continue
        try:
            with path.open("rb") as handle:
                size = len(handle.read(MAX_FILE_BYTES))
        except OSError:
            continue
        out["files"].append({"path": name, "bytes": size})
    out["readMs"] = round((time.perf_counter() - started) * 1000, 1)


def _tokens() -> str:
    """The token tables load beside the request (up to a second on a cold disk), once per service."""
    from .cl.tokens import _o200k
    if _o200k.cache_info().currsize:
        return "ready"
    def load():
        try:
            _o200k()
        except (RuntimeError, OSError, ValueError):
            pass
    threading.Thread(target=load, name="neyvia-typing-tokens", daemon=True).start()
    return "loading"


def prepare(chat: str, project: str | None, draft: str, generation: int, *, native: bool = True, wait: bool = False) -> dict[str, Any]:
    """One typing pause in one chat. ``native``: a Neyvia chat, whose turns run in the warm interpreters (the Claude and
    Codex apps run their own). Returns what was done; ``wait`` (for proofs) lets the file reads finish first."""
    if not enabled():
        return {"ok": True, "prepared": False, "reason": "off"}
    if not project or not Path(project).is_dir():
        return {"ok": True, "prepared": False, "reason": "no project folder"}
    root = Path(project).resolve()
    with _lock:
        before = _generations.get(chat)
        if before and before[1] == str(root) and before[0] > generation:
            return {"ok": True, "prepared": False, "reason": "an older draft"}
        _generations[chat] = (generation, str(root))
    from .warm_sessions import keep_warm
    result: dict[str, Any] = {"ok": True, "prepared": True, "session": keep_warm(root) if native else "runs in its own app", "tokens": _tokens(), "files": []}
    names = likely_files(root, str(draft or ""))
    if names:
        thread = threading.Thread(target=_read, args=(root, names, chat, generation, result), name="neyvia-typing-read", daemon=True)
        thread.start()
        if wait:
            thread.join(10)
    result["named"] = names
    return result


def stop(chat: str) -> dict[str, Any]:
    """The chat was left or its draft cleared: whatever still runs for it stops at its next file."""
    with _lock:
        _generations.pop(chat, None)
    return {"ok": True, "stopped": True}
