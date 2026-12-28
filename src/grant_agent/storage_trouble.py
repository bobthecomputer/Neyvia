"""What Neyvia says when it cannot save: the disk is full, its folder may not be changed, the disk itself fails, or one of
its files is damaged.

The systems' own words for this ("disk I/O error", "[Errno 28]") tell a person nothing, and a request that just ends tells
them less. ``reason`` recognises the trouble in an error, ``words`` says what to do, and ``state`` is for /api/health.
"""
from __future__ import annotations

import errno
import functools
import logging
import os
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

from . import state_recovery

log = logging.getLogger(__name__)

CODE = "storage_failed"
STATUS = 503
_WORDS = {
    "full": "Neyvia could not finish this because the disk of the computer it runs on is full: free some space there, then try again.",
    "read_only": "Neyvia could not finish this because it is not allowed to change its own files on the computer it runs on: allow it "
                 "in your security program or in the folder's settings there, then try again.",
    "failed": "Neyvia could not read or save one of its own files on the computer it runs on: check that the disk there works and that "
              "Neyvia may use its folder, then try again.",
    "repaired": "One of the files Neyvia keeps on the computer it runs on was damaged. Neyvia has repaired it and kept what could "
                "still be read. Please try again.",
    "damaged": "One of the files Neyvia keeps on the computer it runs on is damaged and could not be repaired just now. Close Neyvia "
               "there, start it again, then try again. Nothing was deleted.",
}
LOOK_AGAIN_SECONDS = 5.0  # anybody who reaches the port may ask for the health, so the disk is not tried each time
_lock = threading.Lock()
_looked: dict[str, tuple[float, str]] = {}
_FULL_WINDOWS, _HELD_WINDOWS, _PROTECTED_WINDOWS = {39, 112}, {32, 33}, 19


def words(why: str) -> str:
    return _WORDS[why]


class StorageTrouble(RuntimeError):
    """The same trouble, met by another program of Neyvia's that only left its words."""

    def __init__(self, why: str) -> None:
        super().__init__(words(why))
        self.why = why


def of_program(said: str) -> StorageTrouble | None:
    """The storage trouble that a program of Neyvia's names in the last line of ``said`` (cli.run)."""
    last = said.strip().rpartition("\n")[2].strip()
    return next((StorageTrouble(why) for why, sentence in _WORDS.items() if sentence == last), None)


def _try(folder: Path) -> str:
    """Save a little in the folder that holds most of Neyvia's files. Nothing stays behind, not even after a crash."""
    inside = folder / ".agent_control"
    probe = (inside if inside.is_dir() else folder) / f".neyvia-space-{uuid.uuid4().hex}"
    # Not tempfile: on Windows it goes on trying other names for hours where the folder refuses every new file.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_TEMPORARY", 0)
    try:
        handle = os.open(probe, flags, 0o600)
        try:
            if os.name != "nt":
                os.unlink(probe)  # Windows removes it on closing (O_TEMPORARY)
            left = memoryview(b"\x5a" * (256 * 1024))
            while left:
                left = left[os.write(handle, left):]
            os.fsync(handle)
        finally:
            os.close(handle)
    except OSError as error:
        return _of_file(error, None) or "failed"
    return ""


def _look(folder: str | Path, within: float = LOOK_AGAIN_SECONDS) -> str:
    key = os.path.abspath(folder)
    with _lock:
        now = time.monotonic()
        seen = _looked.get(key)
        if seen is None or now - seen[0] >= within:
            seen = _looked[key] = (now, _try(Path(key)))
        return seen[1]


def _within(name: object, folder: str | Path) -> bool:
    try:
        path, top = (os.path.normcase(os.path.realpath(os.fsdecode(item))) for item in (name, folder))
        return path == top or path.startswith(top.rstrip(os.sep) + os.sep)
    except (TypeError, ValueError, OSError):
        return False


def _of_file(error: OSError, folder: str | Path | None) -> str | None:
    """``folder``: the file must be one of Neyvia's own; a project's file the person keeps from Neyvia is something else."""
    windows = getattr(error, "winerror", None)
    if error.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)} or windows in _FULL_WINDOWS:
        return "full"
    if windows in _HELD_WINDOWS:
        return None  # another program has the file open for a moment
    refused = error.errno in {errno.EROFS, errno.EACCES, errno.EPERM} or windows == _PROTECTED_WINDOWS
    if not refused and error.errno != errno.EIO:
        return None
    if folder is not None and not (error.filename is not None and _within(error.filename, folder)):
        return None
    return "read_only" if refused else "failed"


def _said_by(error: BaseException | None) -> BaseException | None:
    """The error whose words another one only repeats, as ``raise ValueError(str(error))`` does. One with its own words
    has already explained itself."""
    for _ in range(8):
        inner = getattr(error, "__cause__", None) or getattr(error, "__context__", None)
        if inner is None or isinstance(error, (OSError, sqlite3.Error)) or not str(inner) or str(inner) not in str(error):
            break
        error = inner
    return error


def reason(error: BaseException | None, folder: str | Path) -> str | None:
    """Why this error means that Neyvia's own folder cannot be used: "full", "read_only", "failed", or that one of its
    files is "damaged" or was a moment ago and is now "repaired". None: another error."""
    error, found = _said_by(error), None
    if isinstance(error, StorageTrouble):
        return error.why
    if isinstance(error, sqlite3.DatabaseError) and not isinstance(error, state_recovery.ChatsUnreadable):
        if state_recovery.mend_all(error):
            return "repaired"
        if state_recovery.stays_damaged(error):
            return "damaged"
    if isinstance(error, sqlite3.OperationalError):
        code = getattr(error, "sqlite_errorcode", None)
        code = code & 255 if code is not None else None
        if code == sqlite3.SQLITE_FULL:
            found = "full"
        elif code in {sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN}:
            # SQLite does not say why. A full disk ends in any of the three, so the disk is asked.
            found = _look(folder, 1.0) or ("read_only" if code == sqlite3.SQLITE_READONLY else "failed")
    elif isinstance(error, OSError):
        found = _of_file(error, folder)
    return found


def state(folder: str | Path) -> dict[str, object]:
    """For /api/health: whether Neyvia can save in its folder now."""
    why = _look(folder)
    return {"ok": False, "reason": why, "message": words(why)} if why else {"ok": True}


def plain(error: BaseException, folder: str | Path | None) -> str:
    """The error's own words, or for storage trouble the ones a person understands."""
    why = reason(error, folder) if folder is not None else None
    return words(why) if why else str(error)


def _said(payload: object, why: str) -> dict[str, object]:
    """The refusal ``payload`` with the plain words in it, in the shape its reader expects."""
    said = dict(payload) if isinstance(payload, dict) else {}
    if isinstance(said.get("error"), dict):  # {"error": {"code", "message"}}, and the numbered codes of JSON-RPC
        named = {} if "jsonrpc" in said else {"code": CODE}
        return {**said, "error": {**said["error"], **named, "message": words(why)}}
    return {**said, "ok": False, "code": CODE, "error": words(why), "message": words(why)}


def said_plainly(handler, status: int, payload: object) -> tuple[int, object]:
    """A refusal sent while an error is being handled: when that error is storage trouble, the answer says so instead of
    repeating SQLite's or the system's words. Hundreds of routes answer with ``str(error)``; this is the one place."""
    folder = getattr(handler, "state_folder", None)
    if status < 400 or folder is None or isinstance(payload, dict) and payload.get("code") == CODE:
        return status, payload
    why = reason(sys.exc_info()[1], folder)
    return (STATUS, _said(payload, why)) if why else (status, payload)


def _read_the_rest(handler) -> None:
    """What the client is still sending: closing on it would take the answer away with it."""
    try:
        left = min(int(handler.headers.get("content-length") or 0), 64 * 1024 * 1024)
        handler.connection.settimeout(0.25)
        while left > 0 and (part := handler.rfile.read1(min(left, 1 << 16))):
            left -= len(part)
    except (OSError, ValueError, AttributeError):
        pass


def answers_storage_trouble(method):
    """For the methods of a request handler: an error that no route caught ended the connection without a word."""
    @functools.wraps(method)
    def run(self):
        try:
            try:
                return method(self)
            except sqlite3.DatabaseError as error:
                begun = getattr(self, "_answer_begun", None)
                if self.command not in {"GET", "HEAD"} or begun is not None and begun is self.headers or not state_recovery.mend_all(error):
                    raise
                self._headers_buffer = []
            return method(self)  # a page that only reads: it is read again from the repaired file
        except (sqlite3.DatabaseError, OSError) as error:
            folder, begun = getattr(self, "state_folder", None), getattr(self, "_answer_begun", None)
            if folder is None or isinstance(error, ConnectionError) or begun is not None and begun is self.headers:
                raise  # nobody is left to tell, or a part of another answer is already with them
            why = reason(error, folder)
            if not why:
                raise
            log.warning("%s %s was not answered: %s", self.command, str(self.path).split("?", 1)[0], error)
            from .web_backend import _json_response
            self._headers_buffer = []  # an answer that was only prepared
            _read_the_rest(self)
            self.close_connection = True
            _json_response(self, STATUS, _said({}, why))
    return run
