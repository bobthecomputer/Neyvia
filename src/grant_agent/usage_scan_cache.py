"""Private, disposable scan summaries. Only dates, identifiers and usage counts reach disk."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import zlib

from .state_recovery import MendingConnection, in_order


DAYS_VERSION = 2  # raise it when a record's day or cost is worked out differently: saved scans are then read anew


def _folder(root):
    from .ui_command_bus import state_root

    return state_root(Path(root)) / ".agent_control"


@in_order(lambda root: (_folder(root) / "usage_scan_v1.sqlite3", root), after=lambda root: _open(root).close())  # read again from the transcripts
def _open(root):
    folder = _folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "usage_scan_v1.sqlite3", timeout=.2, isolation_level=None, factory=MendingConnection)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS scans (
            path TEXT PRIMARY KEY, identity TEXT, size INTEGER, mtime INTEGER,
            boundary TEXT, rows BLOB)""")
        return db
    except sqlite3.Error:
        db.close()
        raise


def _boundary(handle, size):
    """Fingerprint both ends of a complete prefix without retaining transcript text."""
    if not size:
        return ""
    handle.seek(0)
    head = handle.read(min(size, 512))
    handle.seek(max(0, size - 512))
    tail = handle.read(min(size, 512))
    return hashlib.sha256(head + tail).hexdigest() if tail.endswith(b"\n") else ""


def _scan(db, path, size, signature, kind):
    from .usage_report import _claude_rows, _codex_history, _codex_summary

    mtime, device, inode = signature
    identity = repr((DAYS_VERSION, kind, device, inode, time.tzname, time.timezone, os.environ.get("TZ")))
    cached = None
    if db is not None:
        try:
            cached = db.execute("SELECT size,mtime,boundary,rows FROM scans WHERE path=? AND identity=?",
                                (path, identity)).fetchone()
        except sqlite3.Error:
            pass
    with open(path, "rb") as handle:
        found = {}
        if cached and cached[0] <= size:
            exact = cached[:2] == (size, mtime)
            append = cached[0] < size and cached[2] and _boundary(handle, cached[0]) == cached[2]
            resumed = False
            if exact or append:
                try:
                    found = json.loads(zlib.decompress(cached[3]))
                except (ValueError, zlib.error):
                    found = {}
                else:
                    if exact:
                        if kind == "codex":
                            found.pop("_history", None)
                        return found
                    if kind == "claude" or "_history" in found:
                        if kind == "codex":
                            found = found["_history"]
                        handle.seek(cached[0])
                        resumed = True
            if not resumed:
                handle.seek(0)
                found = {}
        if kind == "claude":
            data = _claude_rows(handle, found, True)
            saved = data
        else:
            history = _codex_history(handle, found)
            data = _codex_summary(history, True)
            # Old installs still read provider/rows after a rollback. A v1
            # entry lacking history gets upgraded on the first change.
            saved = {**data, "_history": history}
        stat = os.fstat(handle.fileno())
        if db is not None and (stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino) == (size, *signature):
            boundary = _boundary(handle, size)
            blob = zlib.compress(json.dumps(saved, separators=(",", ":")).encode(), level=1)
            try:
                db.execute("INSERT OR REPLACE INTO scans VALUES(?,?,?,?,?,?)",
                           (path, identity, size, mtime, boundary, blob))
            except sqlite3.Error:
                pass
        return data


def scan_files(root, files, claude, codex, progress, notify):
    from .usage_report import WINDOW_DAYS

    try:
        db = _open(root)
    except (OSError, sqlite3.Error):
        db = None
    try:
        for kind, listing in (("claude", claude), ("codex", codex)):
            for path, size, signature in listing:
                cached = files.get(path)
                if cached is None or cached[:2] != (size, signature):
                    try:
                        data = _scan(db, path, size, signature, kind)
                    except OSError:
                        files.pop(path, None)
                    else:
                        files[path] = (size, signature, kind, data)
                progress["done"] += 1
                if progress["done"] % 8 == 0:
                    notify(progress)
        if db is not None:
            try:
                db.execute("DELETE FROM scans WHERE mtime < ?", (time.time_ns() - WINDOW_DAYS * 86400 * 10**9,))
            except sqlite3.Error:
                pass
    finally:
        if db is not None:
            db.close()
