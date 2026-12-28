"""Long jobs of the agent team, kept in the service so they outlive the chat that runs them.

31 Oct: the overseer's timers lived only in its own chat and died with it at 02:27, and six job chats had
each ended a turn on "I'll pick up when it finishes". Nothing woke them until Paul looked at 15:00.

A job opens when the agent team starts a turn (a message from the overseer or an agent, never from the
person) or when a chat calls ``job.start``. It closes when a team turn in that chat finishes and its reply is
not waiting on something, or when the person stops the turn. Otherwise it stays open, and the broker's tick
watches it: after ``STALL_SECONDS`` with no activity in its chat, Neyvia sends the chat one message asking it to
check its state and continue; after another ``STALL_SECONDS`` with no activity, it tells the person once.
Night Shift and plan workers watch their own turns, so their turns open no job here. Rows live next to the runs
in ``.agent_control/connected_chats.sqlite3``.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ..state_recovery import repeats, watched


def _stall_seconds() -> float:
    try:
        configured = float(os.environ.get("NEYVIA_JOB_STALL_SECONDS") or 0)
    except ValueError:
        configured = 0.0
    return configured if configured > 0 else 600.0


STALL_SECONDS = _stall_seconds()  # 10 minutes with no activity in the job's chat
CHECK_SECONDS = 30.0
NUDGE = ("Neyvia note: your job \"{title}\" has had no activity for {minutes} minutes. Check its state now "
         "(files, git, PRs, what you started), then continue it. Do not end the turn waiting on background work: "
         "finish the step, or say plainly what is blocked. When the job is finished, say so.")
NUDGE_PREFIX = "job-nudge-"
# A reply that ends the turn while still waiting for something (31 Oct: "I'll pick up when it finishes").
_WAITING = re.compile(
    r"\b(?:i['’]?ll|i will|will)\s+(?:pick (?:it|this|that) (?:back )?up|check back|come back|report back|resume|continue)\b"
    r"[^.\n]{0,80}\b(?:when|once|after)\b"
    r"|\bwhen (?:it|that|this|the [\w-]+(?: [\w-]+)?) (?:finishes|completes|is done|lands|returns|merges)\b"
    r"|\b(?:i['’]?ll|i will) be notified\b"
    # A character or object in a finished story can be waiting. Only a
    # first-person update or a standalone status indicates pending work.
    r"|(?:^[ \t]*|(?<=[.!?])[ \t]+|\b(?:i['’]m|i am|we['’]re|we are|(?:i|we)(?:['’]ll| will) be)\s+)"
    r"(?:(?:still|currently|now|just)\s+)?waiting (?:for|on) (?:it|the|that|a|an|\w+['’]s)\b",
    re.IGNORECASE | re.MULTILINE)


def waiting_reply(text: str) -> bool:
    """True when the last part of a reply says the agent is waiting for something to finish."""
    # Search in place so the cutoff cannot create a false start of line.
    reply = str(text or "")
    return bool(_WAITING.search(reply, max(0, len(reply) - 600)))


@repeats()
class JobStore:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS connected_session_jobs (job_id TEXT PRIMARY KEY, session_id TEXT, "
                       "status TEXT NOT NULL, stage TEXT NOT NULL, opened REAL, progress REAL, data TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS connected_session_jobs_open ON connected_session_jobs(status)")

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return json.loads(row["data"])

    def _write(self, db, job: dict[str, Any]) -> None:
        db.execute("INSERT OR REPLACE INTO connected_session_jobs VALUES (?,?,?,?,?,?,?)",
                   (job["id"], job.get("sessionId"), job["status"], job["stage"], job["openedAt"], job["progressAt"],
                    json.dumps(job)))

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM connected_session_jobs WHERE job_id=?", (job_id,)).fetchone()
        return self._row(row) if row else None

    def list(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT data FROM connected_session_jobs" + (" WHERE status=?" if status else "")
                              + " ORDER BY opened DESC LIMIT ?", ((status, limit) if status else (limit,))).fetchall()
        return [self._row(row) for row in rows]

    def open_for(self, session_id: str | None, run_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as db:
            row = None
            if session_id:
                row = db.execute("SELECT data FROM connected_session_jobs WHERE status='open' AND session_id=? "
                                 "ORDER BY opened DESC LIMIT 1", (session_id,)).fetchone()
            if row is None and run_id:
                row = db.execute("SELECT data FROM connected_session_jobs WHERE status='open' AND "
                                 "json_extract(data,'$.runId')=? LIMIT 1", (run_id,)).fetchone()
        return self._row(row) if row else None

    def open(self, *, session_id: str | None, title: str, source: str, run_id: str | None = None,
             now: float | None = None) -> dict[str, Any]:
        """Open a job for a chat, or renew the one it already has (a new assignment restarts its watch)."""
        now = time.time() if now is None else now
        title = " ".join(str(title or "").split())[:160] or "Agent job"
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = None
            if session_id:
                row = db.execute("SELECT data FROM connected_session_jobs WHERE status='open' AND session_id=? "
                                 "ORDER BY opened DESC LIMIT 1", (session_id,)).fetchone()
            elif run_id:  # a first turn that begins again after a restart has its job already
                row = db.execute("SELECT data FROM connected_session_jobs WHERE status='open' AND "
                                 "json_extract(data,'$.runId')=? LIMIT 1", (run_id,)).fetchone()
            job = self._row(row) if row else {"id": "job-" + uuid.uuid4().hex[:16], "openedAt": now, "status": "open"}
            job.update(sessionId=session_id or job.get("sessionId"), title=title, source=source, stage="armed",
                       progressAt=now, runId=run_id or job.get("runId"), nudgedAt=None, nudgeRunId=None)
            self._write(db, job)
        return job

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM connected_session_jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                return None
            job = self._row(row)
            job.update(fields)
            self._write(db, job)
        return job


def watch(store: JobStore, now: float, *, activity: Callable[[str], tuple[bool, float | None]],
          nudge: Callable[[dict[str, Any]], str], tell: Callable[[dict[str, Any], str], None],
          stall: float | None = None) -> list[tuple[str, str]]:
    """One watchdog pass over open jobs; returns (job id, action) for what it did.

    ``activity(session)`` gives (a turn is running in it, when it last changed). ``nudge(job)`` sends the
    chat its one continue message and returns the run id (raises when it cannot). ``tell(job, why)`` tells
    the person once."""
    stall = STALL_SECONDS if stall is None else stall
    done: list[tuple[str, str]] = []
    for job in store.list("open", limit=200):
        session = job.get("sessionId")
        if not session:
            continue
        running, changed = activity(session)
        progress = max(float(job.get("progressAt") or 0), float(changed or 0))
        if running:
            progress = now
        if progress > float(job.get("progressAt") or 0):
            job = store.update(job["id"], progressAt=progress) or job
        if now - progress < stall:
            continue
        minutes = max(1, round((now - progress) / 60))
        span = "1 minute" if minutes == 1 else f"{minutes} minutes"
        if job["stage"] == "armed":
            try:
                run_id = nudge(dict(job, minutes=minutes))
                store.update(job["id"], stage="nudged", nudgedAt=now, nudgeRunId=run_id, progressAt=now)
                done.append((job["id"], "nudged"))
                continue
            except Exception as exc:  # noqa: BLE001 - a chat that cannot be reached is the person's to look at
                reason = " ".join(str(exc).split()).replace(". ", "; ").rstrip(".") or type(exc).__name__
                why = f"Nothing has happened in this chat for {span}, and Neyvia could not ask it to continue ({reason})."
        else:
            why = f"Nothing has happened in this chat for {span}, even after Neyvia asked it once to continue."
        tell(dict(job, minutes=minutes), why)
        store.update(job["id"], status="stalled", stage="told", toldAt=now, reason=why[:300])
        done.append((job["id"], "told"))
    return done


# -- tools ----------------------------------------------------------------------------------

S = {"type": "string"}
DEFINITIONS = [
    ("job.start", "Register a long job for a chat so it outlives that chat's turn: if the chat shows no activity for "
     "10 minutes, Neyvia asks it once to continue, then tells the owner. Use it for anything you start and must come back to.",
     {"chat": S, "title": S}, ["chat", "title"]),
    ("job.progress", "Record progress on a job (resets its 10-minute watch).", {"id": S, "chat": S, "note": S}, []),
    ("job.done", "Close a job when it is finished or no longer needed.", {"id": S, "chat": S, "outcome": S}, []),
    ("job.list", "List jobs: open, stalled or done.", {"status": {"type": "string", "enum": ["open", "stalled", "done"]}}, []),
]


def call(service, name: str, args: dict[str, Any]) -> dict[str, Any]:
    broker = service.broker()
    store: JobStore = broker.jobs
    if name == "job.list":
        return {"ok": True, "jobs": store.list(args.get("status"))}
    if name == "job.start":
        broker.require_summary(str(args["chat"]))  # an existing chat on this PC
        return {"ok": True, "job": store.open(session_id=str(args["chat"]), title=str(args["title"]), source="tool")}
    job = store.get(str(args["id"])) if args.get("id") else store.open_for(str(args.get("chat") or "")) if args.get("chat") else None
    if job is None:
        raise ValueError("No such open job. Pass its id, or the chat it belongs to.")
    if name == "job.progress":
        note = str(args.get("note") or "")[:300]
        return {"ok": True, "job": store.update(job["id"], progressAt=time.time(), stage="armed", note=note, status="open")}
    if name == "job.done":
        return {"ok": True, "job": store.update(job["id"], status="done", closedAt=time.time(),
                                                outcome=str(args.get("outcome") or "")[:300])}
    raise ValueError(f"Unknown job tool {name}")
