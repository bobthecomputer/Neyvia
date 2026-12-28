"""Whether anybody wrote to a SQLite file since the last look, for loops that would otherwise read it on a timer.

``PRAGMA data_version`` answers from SQLite's shared counter: it sees every commit by any other connection, in this
process or another, and reads no table. The look keeps one read-only connection open, and Windows cannot delete an
open file, so only the running service's loops use it.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .state_recovery import database_address


class DatabaseChanges:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self._seen: int | None = None

    def version(self) -> int | None:
        """A number that stays the same until somebody commits; None when the file cannot be looked at."""
        with self._lock:
            try:
                if self._db is None:
                    self._db = sqlite3.connect(database_address(self.path.resolve()), uri=True, timeout=5,
                                               check_same_thread=False, isolation_level=None)
                return int(self._db.execute("PRAGMA data_version").fetchone()[0])
            except (OSError, sqlite3.Error):
                self._drop()
                return None

    def changed(self) -> bool:
        """True on the first look, after any commit, and whenever the file cannot be looked at."""
        now = self.version()
        before, self._seen = self._seen, now
        return now is None or now != before

    def _drop(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def close(self) -> None:
        with self._lock:
            self._drop()
            self._seen = None
