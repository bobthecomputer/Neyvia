"""The part of the Night Shift board that is sent at once: every task that is not finished, and the newest finished ones.

Finished tasks stay on the board for good, so after months the whole of it was tens of megabytes at every window start.
Older ones are read a page at a time, and one task in full by its id."""
from __future__ import annotations

import json

RECENT, MOST = 200, 500
SHORT = 300  # letters of a text of a finished task that a list carries
_WHOLE = {"id", "title", "folder", "needs"}

# Finished: done, or ended with no check set, which waits for no one ("Finished. Nobody checked it"). A saved task that is
# not JSON has no fields; whoever reads its row says so.
_FIELD = "CASE WHEN json_valid({0}) THEN json_extract({0},'$.{1}') END"
FINISHED = f"(status='done' OR (status='needs_review' AND {_FIELD.format('body', 'completionEvidence')} IS NULL))"
OF_MISSION = _FIELD.format("body", "missionId") + "=?"


def _clip(value):
    if isinstance(value, str):
        return value if len(value) <= SHORT else value[:SHORT] + "\u2026"
    if isinstance(value, list):
        return [_clip(item) for item in value[:20]]
    if isinstance(value, dict):
        return {key: _clip(item) for key, item in value.items()}
    return value


def short(task):
    """A finished task for a list. ``shortened`` says that nightshift.task has more of it."""
    row = {key: value if key in _WHOLE else _clip(value) for key, value in task.items()}
    return row if row == task else {**row, "shortened": True}


def _place(cursor):
    try:
        updated, number = json.loads(cursor)
        return str(updated), int(number)
    except (ValueError, TypeError):
        raise ValueError("cursor is the 'earlier' of the answer before") from None


def page(service, args=None, *, whole=False):
    """``ids``: just those tasks, in full. ``cursor`` (the last answer's ``earlier``): the finished ones before. Otherwise
    the unfinished tasks in full, the newest finished ones, and what any of them starts after. ``whole``: nothing shortened."""
    args = args or {}
    ids, limit, cursor = args.get("ids"), args.get("limit"), args.get("cursor")
    limit = RECENT if limit in (None, "") else int(limit)
    if not 1 <= limit <= MOST:
        raise ValueError(f"limit is a number from 1 to {MOST}")
    if ids is not None:
        if not isinstance(ids, list) or len(ids) > MOST:
            raise ValueError(f"ids is a list of at most {MOST} task ids")
        return {"tasks": _named(service, ids)}
    before = _place(cursor) if cursor else None
    with service.connect() as db:
        db.execute("BEGIN")  # one view of the board: a task that ends or starts right now is on it once, and not missing or twice
        counts = {row[0]: row[1] for row in db.execute("SELECT status,count(*) FROM tasks GROUP BY status")}
        finished = db.execute("SELECT count(*) FROM tasks WHERE " + FINISHED).fetchone()[0]
        newest = db.execute(f"SELECT id,updated,rowid AS number FROM tasks WHERE {FINISHED}" + (" AND (updated,rowid)<(?,?)" if before else "")
                            + " ORDER BY updated DESC,rowid DESC LIMIT ?", (*(before or ()), limit + 1)).fetchall()
        unfinished = [] if before else service.saved(db, "NOT " + FINISHED)
        shown = [row["id"] for row in newest[:limit]]
        ended = service.saved(db, "id IN (" + ",".join("?" * len(shown)) + ")", shown)
    tasks, over = service.read(unfinished), service.read(ended)
    if not before:
        known = {*shown, *(row["id"] for row in unfinished)}
        over += _named(service, sorted({need for task in [*tasks, *over] for need in task["needs"]} - known))
    last = newest[limit - 1] if len(newest) > limit else None
    return {"tasks": [*tasks, *(over if whole else map(short, over))],
            "counts": {state: counts.get(state, 0) for state in ("waiting", "running", "done", "blocked", "needs_review")},
            "finished": finished, "earlier": json.dumps([last["updated"], last["number"]]) if last else None}


def _named(service, ids):
    found = []
    for start in range(0, len(ids), 500):  # SQLite takes a limited number of values at once
        part = ids[start:start + 500]
        found += service.tasks("id IN (" + ",".join("?" * len(part)) + ")", part)
    return found


def all_verified(service):
    """Whether every task that is done has a check that passed."""
    with service.connect() as db:
        return not db.execute(f"SELECT 1 FROM tasks WHERE status='done' AND {_FIELD.format('evidence', 'verified')} IS NOT 1 LIMIT 1").fetchone()
