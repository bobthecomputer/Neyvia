from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable


_APPEND_LOCK = threading.Lock()
_FILE_LOCKS: dict[str, threading.RLock] = {}
_FILE_LOCKS_GUARD = threading.Lock()
_FILE_TRANSACTIONS = threading.local()


@contextmanager
def file_transaction(path: Path, *, long_lived: bool = False, seconds: float | None = None):
    """Serialize file access across threads and processes.

    Use a per-record guard for transactions that span other file mutations.
    All callers for a given path should use the same guard type.
    ``seconds``: how long to wait for another program that holds it (RuntimeError after that); the usual time without it.
    """
    from .harness_jobs import _exclusive_job_lock
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    if os.name == 'nt':
        key = key.casefold()
    with _FILE_LOCKS_GUARD:
        lock = _FILE_LOCKS.setdefault(key, threading.RLock())
    with lock:
        held = getattr(_FILE_TRANSACTIONS, 'held', None)
        if held is None:
            held = _FILE_TRANSACTIONS.held = set()
        if key in held:
            yield
            return
        with _exclusive_job_lock(path, long_lived=long_lived, timeout_seconds=seconds):
            held.add(key)
            try:
                yield
            finally:
                held.remove(key)


class ChangedMeanwhile(ValueError):
    """Another program saved the file while Neyvia waited to replace it."""


def _replace_complete_file(temporary: Path, target: Path, recheck: Callable[[], None] | None = None) -> None:
    # Windows readers and scanners can briefly deny deletion of the old name.
    # Preserve the complete sibling bytes while retrying; permanent denial
    # still raises within this bounded half-second publication window.
    # The program that held it may have been saving: ``recheck`` looks again
    # after each wait, and raises when the old file is no longer the expected one.
    # A file it may not even read yet is still held, so the wait goes on.
    for attempt in range(21):
        if attempt:
            time.sleep(.025)
            if recheck is not None:
                try:
                    recheck()
                except PermissionError:
                    if attempt == 20:
                        raise
                    continue
        try:
            os.replace(temporary, target)
            return
        except PermissionError as error:
            if os.name != "nt" or getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 20:
                raise


def atomic_write_text(path: str | Path, text: str, *, encoding: str = "utf-8") -> Path:
    """Replace a file only after its complete new contents reach the filesystem."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_complete_file(temporary, target)
        _sync_directory(target.parent)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    try:
        return atomic_write_text(
            path,
            json.dumps(payload, ensure_ascii=False, indent=indent) + "\n",
        )
    except UnicodeEncodeError:  # half an emoji has no UTF-8 form; written as an escape, JSON keeps it
        return atomic_write_text(path, json.dumps(payload, indent=indent) + "\n")


def atomic_write_bytes(path: str | Path, payload: bytes) -> Path:
    """Replace a file durably without altering its byte representation."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_complete_file(temporary, target)
        _sync_directory(target.parent)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def append_jsonl_durable(path: str | Path, payload: Any) -> Path:
    """Append one complete JSONL record and flush it before returning. A last line that a power cut left unfinished is
    ended first, so it does not take the new record with it."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n"
    with _APPEND_LOCK:
        with target.open("a+b") as handle:
            if handle.seek(0, os.SEEK_END):
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    line = "\n" + line
            handle.write(line.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
    return target


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """The records of such a file, none when it is not there. A line that cannot be read hides only itself."""
    try:
        lines = Path(path).read_bytes().splitlines()
    except FileNotFoundError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
