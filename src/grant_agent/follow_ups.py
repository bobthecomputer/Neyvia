"""Reminders, scheduled chats and scheduled routines: the ones that wait, and the ones that are over.

What waits is one saved record ("schedules"), which the timer reads every round and every change writes whole. One that is
over (shown, started, cancelled or refused) leaves it for a table of its own in the same file. Both change in one
transaction, so a follow-up is always in exactly one of the two, also when Neyvia is ended in between.
"""
from __future__ import annotations

import json
import sqlite3

RECORD = "schedules"
TABLE = ("CREATE TABLE IF NOT EXISTS follow_ups_over (number INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, "
         "value TEXT NOT NULL)")
PAGE, MOST = 100, 500


def _over(row) -> bool:
    return isinstance(row, dict) and row.get("status") != "waiting"


def _record(db) -> dict:
    row = db.execute("SELECT value FROM state WHERE key=?", (RECORD,)).fetchone()
    return (json.loads(row[0]) if row else None) or {}


def _write(db, rows) -> None:
    db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (RECORD, json.dumps(rows)))


def _keep(db, rows) -> None:
    db.executemany("INSERT OR REPLACE INTO follow_ups_over(id,value) VALUES(?,?)", ((key, json.dumps(row)) for key, row in rows))


def bring_over(bus) -> int:
    """Move the ones that are over out of the record, where older versions left them for good; how many went."""
    try:
        if not any(map(_over, (bus.get(RECORD) or {}).values())):
            return 0
        with bus.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = _record(db)
            over = sorted(((key, row) for key, row in rows.items() if _over(row)), key=lambda item: float(item[1].get("due") or 0))
            _keep(db, over)
            _write(db, {key: row for key, row in rows.items() if not _over(row)})
        return len(over)
    except (ValueError, TypeError, AttributeError, sqlite3.OperationalError):  # unreadable, or the disk is full: Neyvia still opens
        import logging
        logging.getLogger(__name__).warning("Finished follow-ups stay in the record until the next start", exc_info=True)
        return 0


def waiting(bus) -> dict[str, dict]:
    return {key: row for key, row in (bus.get(RECORD) or {}).items() if isinstance(row, dict) and row.get("status") == "waiting"}


def find(bus, identity) -> dict | None:
    """One follow-up by its request id, whether it waits or is over."""
    with bus.connect() as db:
        db.execute("BEGIN")  # one view of both places: it may be moving
        row = _record(db).get(identity)
        if row is None:
            saved = db.execute("SELECT value FROM follow_ups_over WHERE id=?", (identity,)).fetchone()
            row = json.loads(saved[0]) if saved else None
    return row


def add(bus, row) -> None:
    with bus.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _write(db, {**_record(db), row["id"]: row})


def change_scopes(bus, change) -> None:
    """``change(scope)`` for each one that waits (folder_moves: the folder it works in was renamed)."""
    with bus.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = _record(db)
        fresh = {key: {**row, "scope": change(row["scope"])} if isinstance(row, dict) and isinstance(row.get("scope"), dict) else row
                 for key, row in rows.items()}
        if fresh != rows:
            _write(db, fresh)


def finish(bus, identity, outcome, *, ran=None) -> dict | None:
    """It is over. ``ran``: the follow-up as it was when it started; what came of it is kept even if somebody cancelled it
    in the meantime. Without that, only one that still waits can end (None when it does not)."""
    with bus.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = _record(db)
        row = rows.pop(identity, None)
        if ran is None and (row is None or _over(row)):
            return None
        row = {**(row or ran), **outcome}
        _keep(db, [(identity, row)])
        _write(db, rows)
    return row


def listing(bus, args) -> dict:
    """Everything that waits and the newest that are over; with ``cursor`` (the last answer's nextCursor) the ones before."""
    limit, cursor = args.get("limit", PAGE), args.get("cursor")
    if type(limit) is not int or not 1 <= limit <= MOST or cursor is not None and type(cursor) is not int:
        raise ValueError(f"limit is a number from 1 to {MOST}, and cursor is the nextCursor of the answer before")
    with bus.connect() as db:
        db.execute("BEGIN")
        rows = list(_record(db).values())
        over = db.execute("SELECT number,value FROM follow_ups_over WHERE ? IS NULL OR number<? ORDER BY number DESC LIMIT ?",
                          (cursor, cursor, limit + 1)).fetchall()
        total = len(rows) + db.execute("SELECT count(*) FROM follow_ups_over").fetchone()[0]
    more = len(over) > limit
    return {"schedules": [*(rows if cursor is None else []), *(json.loads(row[1]) for row in over[:limit])],
            "total": total, "nextCursor": over[limit - 1][0] if more else None}
