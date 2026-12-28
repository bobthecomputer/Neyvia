"""SQLite connections the running service keeps open between uses.

Reading one chat opened and closed 10 to 44 connections (17 Dec), each with a file open, its settings and a schema read
before the first query, and the last close of a file also folded its write-ahead log back in. Here a connection goes
back on a shelf and the next reader of the same file takes it, with its prepared statements still warm.

Nothing about a use changes: one caller holds a connection at a time; every use commits or rolls back itself; whatever
it left unfinished (an open transaction, a half-read answer holding an old view of the file) ends with it, as closing
did. Only the service does this, and only for its own folder (``keep``): Windows cannot delete an open file, so scratch
and proof folders keep one connection per use.

Off: NEYVIA_KEEP_DATABASES=0 before the service starts: every use opens and closes its own connection, as before.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

SHELF = 4  # connections one file keeps ready; more at once still open, and close after use
_lock = threading.Lock()
_folder: str | None = None
_ready: dict[tuple[str, str], list["KeptConnection"]] = {}


class KeptConnection(sqlite3.Connection):
    """Remembers its cursors, so a use that ends can end them too."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._used = weakref.WeakSet()

    def cursor(self, *args, **kwargs):
        made = super().cursor(*args, **kwargs)
        self._used.add(made)
        return made

    def end_use(self) -> None:
        for cursor in list(self._used):
            cursor.close()  # a half-read SELECT would hold its old view of the file for the next caller
        self._used.clear()


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def keep(folder: str | Path) -> None:
    """The service's own data folder: connections to files under it stay open between uses."""
    global _folder
    if os.environ.get("NEYVIA_KEEP_DATABASES", "1") == "0":
        return
    with _lock:
        _folder = _key(folder) + os.sep


def let_go(path: str | Path | None = None) -> None:
    """Close what is on the shelf for ``path``, or everything and stop keeping."""
    global _folder
    with _lock:
        if path is None:
            _folder = None
            closing = [db for shelf in _ready.values() for db in shelf]
            _ready.clear()
        else:
            name = _key(path)
            closing = [db for key in [key for key in _ready if key[0] == name] for db in _ready.pop(key)]
    for db in closing:
        db.close()


@contextmanager
def database(path: str | Path, opener: Callable[..., sqlite3.Connection], *, kind: str = "") -> Iterator[sqlite3.Connection]:
    """One use of ``path``. ``opener(**options)`` makes a connection with its settings when none is ready; ``kind`` keeps
    connections with different settings (read-only, another timeout) apart. The caller commits; nothing here does."""
    name = _key(path)
    kept = _folder is not None and name.startswith(_folder)
    if not kept:
        db = opener()
        try:
            yield db
        finally:
            db.close()
        return
    key = (name, kind)
    with _lock:
        shelf = _ready.get(key)
        db = shelf.pop() if shelf else None
    if db is None:
        db = opener(check_same_thread=False, factory=KeptConnection)  # the next user may be another thread
    rows = db.row_factory
    clean = False
    try:
        yield db
        clean = True
    finally:
        back = False
        try:
            db.end_use()
            if clean and not db.in_transaction:
                db.row_factory = rows
                with _lock:
                    if _folder is not None and len(_ready.setdefault(key, [])) < SHELF:
                        _ready[key].append(db)
                        back = True
        finally:
            if not back:
                db.close()
