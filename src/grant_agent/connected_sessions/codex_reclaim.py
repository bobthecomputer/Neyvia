"""Bring a Codex chat back from the Codex app on this Mac (24 Dec: a chat opened there could not be continued here).

The app keeps a chat's writer lock for as long as it runs, even idle, and has no way to let go of one chat. So the app is
asked to quit, the way macOS asks at log-out, and only when: it is the process that holds this chat, and none of its
chats is working. Nothing is killed by force, and a terminal is never closed.
"""
from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .registry import ConnectedError, bounded

# The app itself, never the codex program inside its bundle: Neyvia's own host runs that one too.
APP_PROGRAM = re.compile(r"^/(?:[^/]+/)*(?:ChatGPT|Codex)\.app/Contents/MacOS/[^/]+$")
WAIT_SECONDS = 15.0
log = logging.getLogger(__name__)


def processes() -> dict[int, tuple[int, str]]:
    rows = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, errors="replace", timeout=10, check=True).stdout
    found = {}
    for line in rows.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            found[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return found


def holders(path: Path) -> set[int]:
    """Processes with the lock file open, without this one.

    Not lsof: it first asks every mounted disk, and a network drive that sleeps can keep it there for minutes. Codex's
    own programs are looked at first; a look at every program of a busy Mac can take longer than release() waits."""
    import psutil
    lock = os.path.realpath(path)
    codex, others = [], []
    for process in psutil.process_iter(["name"]):
        if process.pid != os.getpid():
            (codex if "codex" in str(process.info["name"] or "").lower() else others).append(process)
    for programs in (codex, others):
        found = set()
        for process in programs:
            try:
                if any(file.path == lock for file in process.open_files()):
                    found.add(process.pid)
            except (psutil.Error, OSError):
                continue  # it ended meanwhile, or belongs to someone else
        if found:
            return found
    return set()


def app_above(pid: int, table: dict[int, tuple[int, str]]) -> int | None:
    """The app a process runs under: the topmost match, since a helper can carry the app's own name."""
    seen, found = set(), None
    while pid in table and pid not in seen:
        seen.add(pid)
        parent, program = table[pid]
        if APP_PROGRAM.match(program):
            found = pid
        pid = parent
    return found


def release(adapter: Any, thread: dict[str, Any]) -> dict[str, Any]:
    from .codex_writer import _lock_path, active_writer
    found = adapter._elsewhere(thread)
    if not found:
        return {"released": True, "closedApp": False}
    if sys.platform != "darwin":
        raise ConnectedError("not_supported", "Close this chat in the Codex app to continue it here.", 409)
    thread_id, rollout = str(thread["id"]), thread.get("path")
    try:
        held = bounded(lambda: holders(_lock_path(thread_id, rollout)), 20, "who holds this chat")
        table = processes()
    except Exception:  # noqa: BLE001 - not known who holds it: the answer below says what to do
        log.warning("could not see which program holds chat %s", thread_id, exc_info=True)
        held, table = set(), {}
    apps = {app_above(pid, table) for pid in held}
    if not apps:
        raise ConnectedError("holder_unknown", "Neyvia couldn't see which program holds this chat. Quit the Codex app, then try again.", 409)
    if None in apps or len(apps) != 1:
        raise ConnectedError("held_by_terminal", "A program other than the Codex app holds this chat, probably a terminal. Close the chat there to continue it here.", 409)
    busy = [row for row in adapter.running_sessions() if row.live_owner == "app" and row.status != "idle"]
    if found.get("working") or busy:
        count = max(1, len(busy))
        raise ConnectedError("app_busy", f"The Codex app is still working on {'a chat' if count == 1 else f'{count} chats'}. Try again when it has finished.", 409)
    os.kill(apps.pop(), signal.SIGTERM)
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if active_writer(thread_id, rollout) is False:
            return {"released": True, "closedApp": True}
        time.sleep(0.25)
    raise ConnectedError("still_held", "The Codex app was asked to close but still holds this chat. It may be showing a question; answer it there.", 409)
