"""Durable run records for connected sessions, in ``.agent_control/connected_chats.sqlite3``.

One row per run: idempotent by request id, at most one active run per session, and a run whose
owner process is gone is marked ``interrupted`` and never resent. The store knows nothing about
threads or adapters; the broker tells it which runs it still owns (``is_live``).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..chat_run_control import process_replaced, process_started_at
from ..kept_databases import database
from ..state_recovery import WholeRecords, mend, repeats, watched
from .registry import ConnectedError

log = logging.getLogger("neyvia.connected_sessions")

ACTIVE_STATES = frozenset({"queued", "running", "waiting_approval", "waiting_input"})
TERMINAL_STATES = frozenset({"completed", "failed", "interrupted", "cancelled", "stop_unconfirmed"})
_ACTIVE_SQL = ",".join(f"'{state}'" for state in sorted(ACTIVE_STATES))
_RETENTION_SECONDS = 30 * 24 * 3600
SAVE_AGAIN_SECONDS = 3.0  # how soon the end of a turn that could not be written is tried again
INTERRUPTED_BY_RESTART = ("Interrupted by a Neyvia restart before the reply finished. Neyvia did not resend it; "
                          "check the chat, then continue or try again.")
# Added when it waited for the person: the question lived in the program that asked it (Codex works on, and asks it again).
QUESTION_GONE = (" It was waiting for your answer, and that question ended with it. Send a message to let it go on; it asks "
                 "again if it still needs to know.")
_OLD_INTERRUPTED_BY_RESTART = ("The service that was running this turn stopped before it finished. "
                               "Neyvia did not resend it; check the session before trying again.")
# A turn whose final reply had arrived when the service stopped: only the after-turn work (checks, judge, memory,
# proof) was cut off, so it ends completed with this note, never failed or interrupted (18 Nov, robot24).
AFTER_TURN_CUT_OFF = ("The reply finished. Neyvia restarted before its after-turn checks were done, "
                      "so those checks did not run for this turn.")
# A turn whose agent process exited without the turn ending (ConnectedBroker._reap_agentless, 22 Oct).
AGENT_GONE = ("The agent process running this turn (process {pid}) ended, but Neyvia never got the turn's result, "
              "so it closed the turn. Check the chat before trying again.")
AGENT_GONE_STOPPED = "Stopped. The agent process running this turn (process {pid}) had already ended."
# A turn cut off by a service or app-server restart is continued once in the same chat (30 Oct: the Codex
# app-server restarted at 22:00 and 9 interrupted turns sat idle for 43 minutes). The original message is
# never resent; the agent gets this note and checks what already happened.
RESUME_NOTE = ("Neyvia note: your previous turn in this chat was cut off before it finished (Neyvia's service, the "
               "app-server or your own process stopped). Check the current state first (files, git status, running "
               "commands, what you already reported) and do not repeat work that already finished. Then continue the task.")
RESUMED_AFTER_RESTART = ("This turn was cut off before it finished. "
                         "Neyvia continued it once in this chat and asked the agent to check its state first.")
RESUME_FAILED = "This turn was cut off before it finished. Neyvia could not continue it: {reason}"
# A turn that was admitted but still waited (for room, or for its app) when Neyvia stopped. Its agent never got a word, so
# nothing can be done twice: it begins again from its own message, once.
NEVER_STARTED = ("This did not start: Neyvia restarted while it was still waiting. The agent did not get your message, so it is "
                 "safe to try again.")
NEVER_STARTED_KEPT = ("This did not start: Neyvia restarted while it was still waiting, and the agent got nothing. If it is "
                      "still needed, it starts again from the work it belongs to, not from this chat.")
NOT_DELIVERED = ("Neyvia closed before it was certain that your agent had this message, and did not find it in the agent's chat. "
                 "Neyvia did not send it again by itself. Send it again if you still need it.")
BEGUN_AGAIN = "Neyvia restarted before the agent had this message, and then started it again from the beginning."
RESUME_PREFIX = "resume-"
RESUME_WINDOW_SECONDS = 2 * 3600  # a turn cut off longer ago than this is left for the person
# An agent process that dies sooner than this is failing to start (30 Oct: an invalid CLI argument ended every
# Claude Code turn at once); continuing it would only fail again.
RESUME_MIN_WORK_SECONDS = 60.0
# A program from before the restart that would not end: a second one in the same folder would mix its work with it.
AGENT_LEFT = ("Neyvia restarted before the reply finished. The agent from before (process {pid}) is still working in this "
              "folder and could not be stopped, so the chat was not continued. Stop that process or restart the computer, "
              "then send your message again.")
# Work that says on its card that it stopped, and goes on only when the person asks there: a routine, a shared goal,
# Autopilot, a red team campaign.
GOES_ON_WHEN_ASKED = frozenset({"workflow", "conductor", "autopilot", "redteam"})
# Work whose own keeper starts it again: that, and Night Shift and plans, which follow their agents by themselves. Its turns
# never begin again or go on by themselves as well, or two agents would work on the same thing.
KEPT_BY_ITS_WORK = GOES_ON_WHEN_ASKED | {"nightshift", "chat-work"}
# Work that Neyvia starts by itself, at its hour or when its turn has come. Two of these never change files in one folder at
# once, and none begins beside an agent that already does (resource_admission._has_folder).
STARTS_BY_ITSELF = GOES_ON_WHEN_ASKED | {"nightshift"}
_RESTART_CAUSES = (INTERRUPTED_BY_RESTART, NEVER_STARTED, NEVER_STARTED_KEPT, _OLD_INTERRUPTED_BY_RESTART, "Codex app-server stopped before this turn finished",
                   "The turn ended while Neyvia was restarting", "Neyvia could not reconnect to this turn after restarting")
# 31 Oct: an agent's own Claude Code turn ended this way when its session restarted, and nothing continued it.
_AGENT_EXIT_CAUSES = ("Claude Code stopped before finishing this turn", "The agent process running this turn (process")


def reconcile_cut_off(data: dict[str, Any], previous_state: str) -> tuple[str, str | None, str | None]:
    """How a run left active by a stopped service ends: (state, error, note).

    A running turn whose final reply had arrived (``finalReplyAt``, written when the broker saw it) lost only its
    after-turn work, so it is completed with a plain note. Anything else was cut off mid-turn and is interrupted by
    the restart; it is never resent, and the chat offers Restart (or continues it once by itself)."""
    if previous_state == "running" and data.get("finalReplyAt"):
        return "completed", None, AFTER_TURN_CUT_OFF
    if never_sent(data, previous_state):
        return "interrupted", NEVER_STARTED_KEPT if data.get("senderChannel") in KEPT_BY_ITS_WORK else NEVER_STARTED, None
    waited = previous_state in ("waiting_approval", "waiting_input")
    return "interrupted", INTERRUPTED_BY_RESTART + (QUESTION_GONE if waited else ""), None


def starts_by_itself(data: dict[str, Any]) -> bool:
    return data.get("senderChannel") in STARTS_BY_ITSELF


def only_reads(data: dict[str, Any]) -> bool:
    """Whether this turn's agent may change nothing in its folder. Codex's "ask" may, once somebody says yes."""
    scope = data.get("toolScope")
    return data.get("permissionMode") in ("read-only", "plan") or isinstance(scope, dict) and scope.get("name") == "read-only"


def is_pending(session_id: Any) -> bool:
    """The id a new chat goes by until its agent has given it one of its own."""
    return isinstance(session_id, str) and ":pending%3A" in session_id


def never_sent(data: dict[str, Any] | None, state: str | None = None) -> bool:
    """True only when it is certain that this turn's message never reached its agent.

    A queued turn has not come to its agent. One that was already being prepared says so only when its row was written
    before the message went out (``startRecorded``, from 25 Dec); a row of an older build may lag behind what was sent."""
    data = data or {}
    before = state or (data.get("interruption") or {}).get("previousState") or data.get("state")
    # ``handedOver``: the program was started for it, and this is written before the message itself goes out.
    kept = data.get("adapterStarted") is False or data.get("handedOver") is False
    return kept and data.get("kind", "turn") == "turn" and (before == "queued" or data.get("startRecorded") is True)


def unconfirmed(data: dict[str, Any] | None) -> bool:
    """The message was sent, and the program never said that it has it (``ConnectedBroker._handover``)."""
    return bool(data) and data.get("handedOver") is True and not data.get("receivedAt") and data.get("kind", "turn") == "turn"


def begins_again(data: dict[str, Any], state: str, updated: float) -> bool:
    """A turn that a stopped service left waiting and that the next one may begin again by itself, once: its agent certainly
    got nothing, what it was asked with is saved, nobody stopped it, and it is not older than a cut-off turn may be."""
    return (state in ("queued", "running") and never_sent(data, state) and isinstance(data.get("beginAgain"), dict)
            and not data.get("begunAgain") and not data.get("stopSource") and not data.get("toolScope")
            and data.get("senderChannel") not in KEPT_BY_ITS_WORK
            and not data.get("planRecoveryScope") and not data.get("recoveryPolicy") and not data.get("recoveryParentRunId")
            and not any(row.get("images") for row in data.get("correctionsBeforeStart") or [])  # only their number is saved
            and time.time() - float(updated or 0) < RESUME_WINDOW_SECONDS)


def restart_interrupted(data: dict[str, Any]) -> bool:
    """True when a run ended ``interrupted`` because its service or app-server restarted (not Stop, not idle)."""
    return data.get("state") == "interrupted" and str(data.get("error") or "").startswith(_RESTART_CAUSES)


def agent_exited(data: dict[str, Any]) -> bool:
    """True when a run ended because its agent process exited mid-turn while the service kept running."""
    return data.get("state") in ("failed", "interrupted") and str(data.get("error") or "").startswith(_AGENT_EXIT_CAUSES)


def resume_request_id(run_id: str) -> str | None:
    """The one request id that continues ``run_id``; None for a run that already is a resume (only once)."""
    import hashlib
    if run_id.startswith(RESUME_PREFIX):
        return None
    wanted = RESUME_PREFIX + run_id
    return wanted if len(wanted) <= 160 else RESUME_PREFIX + hashlib.sha256(run_id.encode()).hexdigest()[:40]


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def persistent_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the live event and a subsequent reload on the same clock and evidence."""
    if data.get("effort") != "persistent" and not data.get("persistentMinutes"):
        return {}
    return {key: data[key] for key in ("persistentMinutes", "persistentDeadlineMs", "limitReached",
            "firstAssistantDeltaMs", "verifiedOutcome", "reportedError") if key in data}


def person_stop(data: dict[str, Any]) -> dict[str, str]:
    """``personStop``: "stop" or "pause" when the person ended this turn, for whoever would otherwise look for it in the words."""
    if data.get("state") != "cancelled" or data.get("stopSource") != "person":
        return {}
    return {"personStop": "pause" if data.get("paused") else "stop"}


def reports_error(reply: str) -> bool:
    """Recognize a structured error reply. Never interpret quoted prose or execute a suggestion."""
    text = reply.strip()
    if text.startswith(('```json\n', '```\n')) and text.endswith('```'):
        text = text.split('\n', 1)[1][:-3].strip()
    if not text.startswith('{') or len(text) > 4000:
        return False
    try:
        result = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return bool(isinstance(result, dict) and result.get("error")
                and (set(result) == {"error"} or result.get("ok") is False
                     or result.get("status") in ("error", "failed")))


def mode_kept(run: dict[str, Any] | None) -> str | None:
    """The access a chat keeps from this turn. One that began in Plan left it when the person said yes to "Start work on
    this plan?". Claude Code then asks before it changes files, as it does here: the card named no wider access."""
    run = run or {}
    mode = run.get("permissionMode")
    planned = run.get("planApproved") is True and run.get("app") == "claude-code" and str(mode or "").rpartition(":")[2] == "plan"
    return "manual" if planned else mode


def public_run(data: dict[str, Any]) -> dict[str, Any]:
    """A stored run as the ``RunRecord`` clients see; only an active run can be stopped or steered."""
    active = data.get("state") in ACTIVE_STATES
    return {"runId": data["runId"], "sessionId": data.get("sessionId") or data.get("pendingSessionId"), "pendingSessionId": data.get("pendingSessionId"), "parentSessionId": data.get("parentSessionId"), "app": data.get("app"), "state": data["state"],
            "startedAt": data.get("startedAt"), "updatedAt": data.get("updatedAt"), "lastActivityAt": data.get("lastActivityAt"),
            "pendingRequest": data.get("pendingRequest"), "error": data.get("error"),
            "canStop": bool(active and data.get("canStop")), "canSteer": bool(active and data.get("canSteer")),
            "usage": data.get("usage"), "model": data.get("model"), "effort": data.get("effort"),
            **persistent_fields(data),
            "permissionMode": data.get("permissionMode"),
            # It began in Plan and the person said yes to its plan: the next message does not plan again (mode_kept).
            **({"planApproved": True} if data.get("planApproved") is True else {}),
            # "danger": it had full access only because Danger mode was on, and the chat's own is chatAccess ("" nothing chosen).
            **({key: data[key] for key in ("accessFrom", "chatAccess", "dangerSince", "accessBefore") if key in data}
               if data.get("accessFrom") == "danger" else {}),
            # What the app says this turn may do. Only to show where permissionMode, the choice, is empty: never a permission.
            # "": none of the accesses that are listed ("As set in Codex").
            **({"effectiveMode": data["effectiveMode"]} if data.get("effectiveMode") is not None else {}), "promptCharacters": data.get("promptCharacters"),
            "options": data.get("options"), "optionsGate": data.get("optionsGate"), "lastSteer": data.get("lastSteer"),
            "correctionsBeforeStart": data.get("correctionsBeforeStart"),
            # Messages sent into this turn that its agent never began on: [{id, at, text, images, author}].
            **({"notTaken": data["notTaken"]} if data.get("notTaken") else {}),
            "delivery": data.get("delivery"), "resourceNote": data.get("resourceNote"), "resourcePriority": data.get("resourcePriority"),
            "workspaceRoot": data.get("workspaceRoot"), "folderRoute": data.get("folderRoute"),
            "impact": data.get("impact"), "feedback": data.get("feedback"), "secondLook": data.get("secondLook"),
            "proof": data.get("proof"), "turnLoop": data.get("turnLoop"),
            "memoryRecall": data.get('memoryRecall'), "memoryWrite": data.get('memoryWrite'),
            "memoryCandidate": data.get('memoryCandidate'), "waiting": data.get("waiting") if active else None,
            "phase": data.get("phase") if active else None, "note": data.get("note"),
            "capacityRetry": data.get("capacityRetry"), "held": data.get("held"), "toolScope": data.get("toolScope"),
            "modelRouting": data.get("modelRouting"), "attempts": data.get("attempts"), "judge": data.get("judge"),
            # Paul's Pause (a stop kept as paused): the chat offers Resume until its next turn starts.
            "paused": bool(data.get("paused")) and not active, **person_stop(data),
            # A restart ended it before its agent got anything: whoever asked for it may ask again without doing it twice.
            # Not for a program that ended by itself while it started: asked again and again, it might never come to an end.
            **({"neverSent": True} if data.get("state") == "interrupted" and never_sent(data)
               and (data.get("adapterStarted") is False or data.get("interruption")) else {}),
            # It may not have reached the agent; the chat shows it as not delivered, and sending it again is up to the person.
            **({"undelivered": True} if data.get("undelivered") else {}),
            # Its stop could not be proven: what it started may still work, and another Stop tries again.
            **({"stopUnproven": True} if data.get("stopUnproven") else {})}


def request_fingerprint(kind, identity, message, options):
    import hashlib
    from dataclasses import asdict
    fields = asdict(options)
    if fields.get("persistent_minutes") is None:
        fields.pop("persistent_minutes", None)  # old unbounded sends must still deduplicate
    for name in ("access_from", "chat_access", "danger_since"):  # whose access it is; the access itself is in there
        fields.pop(name, None)
    fields.pop("sender_name", None)  # a display name is not an idempotency identity
    if fields.get("author") == "person":
        fields.pop("author", None)  # preserve existing person-send idempotency fingerprints
        fields.pop("sender_identity", None)
        fields.pop("sender_channel", None)
    if fields.get("parent_session_id") is None:
        fields.pop("parent_session_id", None)  # preserve existing request fingerprints
    if fields.get("max_turns") is None:
        fields.pop("max_turns", None)
    if fields.get("tool_scope") is None:
        fields.pop("tool_scope", None)  # unscoped turns keep the fingerprints they had before scopes existed
    fields.pop("model_picked", None)  # derived from the model; old fingerprints stay valid
    if fields.get("routing") is None:
        fields.pop("routing", None)
    if fields.get("attempts") is None:
        fields.pop("attempts", None)  # turns without several attempts keep their fingerprints
    if fields.get("recovery_policy") is None:
        fields.pop("recovery_policy", None)
    return hashlib.sha256(json.dumps([kind, identity, message, fields],
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# What this file must hold readable, also after its repair (see state_recovery.open_or_replace).
whole_records = WholeRecords(connected_session_runs="data", connected_session_jobs="data", runs="data")


@repeats()
class RunStore:
    def __init__(self, path: Path, token: str, is_live: Callable[[str], bool]):
        self.path, self.token, self._is_live = path, token, is_live
        self.adopting: set[str] = set()  # runs whose turn outlived their service; not interrupted while being taken over
        # Ended runs whose end could not be written yet (disk full, file held by another program): how they ended.
        self.unsaved: dict[str, dict[str, Any]] = {}
        # Who starts waiting turns again after a restart: the service, once it is up (``begin_again``). Until then every
        # process leaves them as they are. ``not_again``: those that could not begin; they end like any other.
        self.leaves_waiting, self.not_again = False, set()
        self._unsaved_lock, self._closing = threading.RLock(), threading.Event()
        self._saver: threading.Thread | None = None
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            # Live sidebar/history reads must not delay control receipts. Keep
            # SQLite's durable commit policy, with concurrent WAL readers.
            self._use_wal(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS connected_session_runs (run_id TEXT PRIMARY KEY, session_key TEXT NOT NULL, "
                "app TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL, pid INTEGER, owner_token TEXT, "
                "owner_started REAL, started REAL, updated REAL, data TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS connected_session_runs_session ON connected_session_runs(session_key, updated)")
            db.execute("CREATE INDEX IF NOT EXISTS connected_session_runs_started ON connected_session_runs(session_key, started DESC)")
            # A chat finds the helpers it launched by this expression on every read (NeyviaAdapter._child_items):
            # without the index each read decoded every saved run, 28 MB and 109 ms on 10 Dec.
            db.execute("CREATE INDEX IF NOT EXISTS connected_session_runs_parent ON connected_session_runs("
                       "json_extract(data, '$.parentSessionId'))")
            db.execute("DELETE FROM connected_session_runs WHERE state NOT IN (" + _ACTIVE_SQL + ") AND updated < ?",
                       (time.time() - _RETENTION_SECONDS,))
        # Keep the WAL open between short transactions. Otherwise SQLite's
        # last-connection close checkpoints the database on the control path.
        # This connection holds no transaction and changes no durability rule.
        self._wal_anchor = sqlite3.connect(path, check_same_thread=False)
        self._wal_anchor.execute("SELECT run_id FROM connected_session_runs LIMIT 1").fetchall()

    @staticmethod
    def _use_wal(db: sqlite3.Connection) -> None:
        """SQLite does not wait for this one: two processes opening a new file at once get "locked" right away."""
        until = time.monotonic() + 2
        while True:
            try:
                db.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError:
                if time.monotonic() > until:
                    raise
                time.sleep(0.05)

    def close(self):
        self._closing.set()
        self._save_unsaved()  # a last try: the next service would call such a turn interrupted
        anchor, self._wal_anchor = self._wal_anchor, None
        if anchor is not None:
            anchor.close()

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        def opened(**options):
            db = sqlite3.connect(self.path, timeout=10, **options)
            db.row_factory = sqlite3.Row
            return db

        with database(self.path, opened) as db:
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    def _owner_alive(self, row: sqlite3.Row) -> bool:
        if row["run_id"] in self.adopting or row["run_id"] in self.unsaved:
            return True
        return self._process_alive(row) or self._waits_to_begin(row)

    def _waits_to_begin(self, row: sqlite3.Row) -> bool:
        return (self.leaves_waiting and row["run_id"] not in self.not_again
                and begins_again(json.loads(row["data"]), row["state"], row["updated"]))

    def _process_alive(self, row: sqlite3.Row) -> bool:
        if row["owner_token"] == self.token:
            return self._is_live(row["run_id"])
        if int(row["pid"] or 0) == os.getpid():
            return False  # an earlier broker in this process is gone
        if process_started_at(row["pid"]) is None:
            return False
        # Older builds could not read a start time on a Mac and saved 0. The owner was running when it last wrote this
        # row, so a program that started after that is another one that was given the same number.
        return process_replaced(row["pid"], row["owner_started"], row["updated"]) is not True

    def carried_elsewhere(self, run_id: str) -> dict[str, Any] | None:
        """The record of a run that another program of Neyvia on this computer is carrying right now: a shared goal has a
        worker, and a broker, of its own. None as soon as the run ended, was stopped or waits for the person, and None unless
        it is certain that the very program that owns it still runs. This opens tools, so not knowing is a no."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
        if (row is None or row["state"] != "running" or row["owner_token"] == self.token or int(row["pid"] or 0) == os.getpid()
                # Last activity can rule out a stale owner, but cannot authorize tools.
                or process_replaced(row["pid"], row["owner_started"]) is not False):
            return None
        data = json.loads(row["data"])
        if (data.get("runId") != run_id or data.get("state") != "running" or data.get("pendingRequest") or data.get("stopSource")
                or data.get("paused")):
            return None
        return data

    def recover(self, *, session_key: str | None = None, run_id: str | None = None, session_keys: list[str] | None = None,
                ending: Callable[[list[dict[str, Any]]], dict[str, int]] | None = None) -> list[dict[str, Any]]:
        """Mark active runs whose owner is gone as ``interrupted``; returns their records.

        ``ending`` is given those runs while they still count as active, so nothing new starts in their chats, and
        before the file is locked. It stops what they left running and names what it could not: {run id: process}."""
        sql, args = "SELECT * FROM connected_session_runs WHERE state IN (" + _ACTIVE_SQL + ")", []
        if session_key is not None:
            sql, args = sql + " AND session_key=?", args + [session_key]
        if run_id is not None:
            sql, args = sql + " AND run_id=?", args + [run_id]
        if session_keys is not None:
            keys = list(dict.fromkeys(session_keys))
            if not keys:
                return []
            sql += " AND session_key IN (" + ",".join("?" for _ in keys) + ")"
            args += keys
        with self.connect() as db:  # the common case finds nothing stale and never takes the write lock
            stale = {row["run_id"]: row["data"] for row in db.execute(sql, args).fetchall() if not self._owner_alive(row)}
        if not stale:
            return []
        left = ending([json.loads(data) for data in stale.values()]) if ending is not None else {}
        recovered: list[dict[str, Any]] = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute(sql, args).fetchall():
                if row["run_id"] not in stale or self._owner_alive(row):
                    continue
                # The row's own id stands in for a record that lost it, so one bad row never stops the start.
                data = {"runId": row["run_id"], **json.loads(row["data"])}
                # The public pending request is cleared for a terminal run, but its
                # original state is evidence, not permission to retry. In particular,
                # never turn an approval or input wait into an apparently safe replay.
                data["interruption"] = {
                    "reason": "broker_owner_unavailable",
                    "previousState": row["state"],
                    "pendingRequest": data.get("pendingRequest"),
                    "waiting": data.get("waiting"),
                }
                state, error, note = reconcile_cut_off(data, row["state"])
                if state == "completed":
                    data["interruption"]["reason"] = "after_turn_cut_off"
                if state == "interrupted" and row["run_id"] in left:
                    error = AGENT_LEFT.format(pid=left[row["run_id"]])
                data.update(state=state, error=error, note=note, pendingRequest=None, updatedAt=iso(time.time()),
                            lastActiveAt=float(row["updated"] or 0))  # when it last changed: the resume window counts from it
                db.execute("UPDATE connected_session_runs SET state=?, updated=?, data=? WHERE run_id=?",
                           (state, time.time(), json.dumps(data), row["run_id"]))
                recovered.append(data)
        return recovered

    def survivors(self) -> list[dict[str, Any]]:
        """Active runs whose service is gone but whose turn ran on a detached app-server (``detachedHost``)."""
        with self.connect() as db:
            rows = db.execute("SELECT * FROM connected_session_runs WHERE state IN (" + _ACTIVE_SQL + ")").fetchall()
        found = []
        for row in rows:
            data = json.loads(row["data"])
            # A run still queued (held for resources, adapter never started) has no turn on the app-server to follow:
            # reattaching found the thread idle and ended it "completed", so its message was lost without a word
            # (7 Dec: two lane messages queued at 20:14Z, service crash 20:15Z). Such a run goes to recover() and
            # ends interrupted, which the chat shows with Restart.
            if (data.get("detachedHost") and data.get("sessionId") and not never_sent(data)
                    and data.get("adapterStarted") is not False and not self._owner_alive(row)):
                found.append(data)
        return found

    def waiting_to_begin(self) -> list[dict[str, Any]]:
        """The turns a stopped service left waiting, whose agents never got a word (``begins_again``), oldest first."""
        with self.connect() as db:
            rows = db.execute("SELECT * FROM connected_session_runs WHERE state IN ('queued','running') ORDER BY rowid").fetchall()
        return [json.loads(row["data"]) for row in rows
                if row["run_id"] not in self.adopting and not self._process_alive(row) and self._waits_to_begin(row)]

    def stop_waiting(self, run_id: str, notice: str, *, pause: bool = False) -> bool:
        """The person stopped a turn that waits to begin again: it is over. False when there is no such turn."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is not None and not self._process_alive(row) and begins_again(json.loads(row["data"]), row["state"], row["updated"]):
                now, data = time.time(), json.loads(row["data"])
                data.update(state="cancelled", error=notice, pendingRequest=None, updatedAt=iso(now), stopSource="person",
                            **({"paused": True, "pausedAt": now} if pause else {}))
                data.pop("waiting", None)
                db.execute("UPDATE connected_session_runs SET state='cancelled', updated=?, data=? WHERE run_id=?",
                           (now, json.dumps(data), run_id))
                return True
        return False

    def stopped_before(self, run_id: str) -> dict[str, Any] | None:
        """A turn the person stopped whose Neyvia ended before it saw that its program was done; None for any other."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM connected_session_runs WHERE run_id=? AND state='cancelled'", (run_id,)).fetchone()
        data = json.loads(row["data"]) if row is not None and not self._process_alive(row) else {}
        return data if (data.get("stopSource") == "person" and not data.get("stopConfirmedAt")
                        and "unconfirmed" in str(data.get("error") or "")) else None

    def begin_again(self, run_id: str, owner_started: float | None) -> dict[str, Any] | None:
        """Make this process the owner of such a turn, once. None when another process has it or it may not begin again.
        That it began again is written here, before anything runs, so a second restart never repeats it by itself."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None or self._process_alive(row):
                return None
            data = json.loads(row["data"])
            if not begins_again(data, row["state"], row["updated"]):
                return None
            now = time.time()
            data.update(state="queued", updatedAt=iso(now), _ownerStartedAt=owner_started, pendingRequest=None, error=None,
                        note=BEGUN_AGAIN, begunAgain={"at": iso(now), "previousState": row["state"]})
            if data.get("adapterStarted"):  # the program had begun to start; it is asked anew
                data["adapterStarted"] = False
            for left in ("waiting", "resourceNote", "phase", "handedOver", "cliProcess", "agentProcess"):
                data.pop(left, None)
            db.execute("UPDATE connected_session_runs SET state='queued', pid=?, owner_token=?, owner_started=?, updated=?, data=? "
                       "WHERE run_id=?", (os.getpid(), self.token, owner_started or 0.0, now, json.dumps(data), run_id))
        return data

    def take_over(self, run_id: str, owner_started: float | None) -> bool:
        """Make this process the owner of a surviving run; False when it is no longer active."""
        with self.connect() as db:
            changed = db.execute("UPDATE connected_session_runs SET pid=?, owner_token=?, owner_started=?, updated=? "
                                 "WHERE run_id=? AND state IN (" + _ACTIVE_SQL + ")",
                                 (os.getpid(), self.token, owner_started or 0.0, time.time(), run_id)).rowcount
        return bool(changed)

    def load(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
        return self._as_ended(json.loads(row["data"])) if row else None

    def _as_ended(self, data: dict[str, Any]) -> dict[str, Any]:
        """A run that ended without its end being written yet reads as ended, not as still running."""
        ended = self.unsaved.get(data.get("runId") or "")
        return json.loads(json.dumps(ended)) if ended else data

    def pending_chats(self):
        """Durable chat shells, including failures before a provider names a session, and recent first turns that stopped
        after it did: Claude Code names its session at launch, so a first message that never went in leaves a session id
        with no transcript (16 Nov: such a chat vanished from the sidebar). The broker keeps those only while their
        session has no history (ConnectedBroker._pending_target)."""
        since = time.time() - 14 * 86400
        with self.connect() as db:
            rows = db.execute("SELECT data FROM connected_session_runs WHERE session_key LIKE 'new:%' "
                              "OR (state IN ('failed', 'interrupted') AND started >= ?) ORDER BY started DESC LIMIT 500",
                              (since,)).fetchall()
        return [data for row in rows if (data := json.loads(row["data"])).get("pendingSessionId")
                and (not data.get("sessionId") or data.get("state") in ("failed", "interrupted"))]

    def last_folders(self, app: str) -> dict[str, str | None]:
        """The folder each chat of ``app`` last ran in, by session id."""
        with self.connect() as db:
            rows = db.execute("SELECT session_key, json_extract(data, '$.workspaceRoot') AS folder FROM connected_session_runs WHERE rowid IN "
                              "(SELECT max(rowid) FROM connected_session_runs WHERE app=? GROUP BY session_key)", (app,)).fetchall()
        return {row["session_key"]: row["folder"] for row in rows}

    def run_binding(self, run_id: str) -> dict[str, Any] | None:
        """Read the authoritative stored record, not a caller-supplied identity.

        Consumers must separately authenticate the caller and verify the binding;
        presence of a run or its display attribution is not an authority grant.
        """
        return self.load(run_id)

    def latest(self, session_key: str) -> dict[str, Any] | None:
        """The run that was added last. Rows are only ever added, so their order holds when the clock is put back; the
        saved start times do not."""
        with self.connect() as db:
            row = db.execute("SELECT data FROM connected_session_runs WHERE rowid="
                             "(SELECT max(rowid) FROM connected_session_runs WHERE session_key=?)", (session_key,)).fetchone()
        return self._as_ended(json.loads(row["data"])) if row else None

    def sent_image(self, session_key: str, digest: str) -> tuple[bytes, str, str] | None:
        """(bytes, mime, name) of the picture with this SHA-256 that went out with a message of this chat. One at a time,
        newest first: a chat can hold hundreds of megabytes of them, and a page asks for all of them at once."""
        with self.connect() as db:
            for row in db.execute("SELECT image.value AS image FROM connected_session_runs AS run, json_each(run.data, '$.startOptions.images') AS image "
                                  "WHERE run.session_key=? AND image.type='object' ORDER BY run.rowid DESC", (session_key,)):
                image = json.loads(row["image"])
                data = base64.b64decode(str(image.get("data") or ""))
                if hashlib.sha256(data).hexdigest() == digest:
                    return data, str(image.get("mime") or ""), str(image.get("name") or "image")
        return None

    def parent_of(self, session_key: str) -> str | None:
        """The chat that a chat was started for, as its first turn says."""
        with self.connect() as db:
            row = db.execute("SELECT json_extract(data, '$.parentSessionId') AS parent FROM connected_session_runs WHERE session_key=? "
                             "AND json_extract(data, '$.parentSessionId') IS NOT NULL ORDER BY rowid LIMIT 1", (session_key,)).fetchone()
        return str(row["parent"]) if row and row["parent"] else None

    def session_runs(self, session_key: str) -> list[dict[str, Any]]:
        """Every stored run of one session, oldest first (what it was allowed to do, what it changed)."""
        with self.connect() as db:
            rows = db.execute("SELECT data FROM connected_session_runs WHERE session_key=? ORDER BY rowid",
                              (session_key,)).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def not_delivered(self, session_key: str) -> list[dict[str, Any]]:
        """The newest ended turns of one session whose message did not go out, or was never confirmed, or into which the
        person sent something (``steers``) that the agent may not have taken in, oldest first."""
        with self.connect() as db:
            rows = db.execute("SELECT data FROM connected_session_runs WHERE rowid IN (SELECT rowid FROM connected_session_runs WHERE "
                              "session_key=? AND state IN ('failed','interrupted','cancelled') ORDER BY rowid DESC LIMIT 20) "
                              # A turn whose reply was there when Neyvia ended counts as completed, but nobody saw it take the rest in.
                              "OR (state='completed' AND instr(data,'\"steers\"')>0 AND rowid IN (SELECT rowid FROM connected_session_runs "
                              "WHERE session_key=? ORDER BY rowid DESC LIMIT 40)) ORDER BY rowid", (session_key, session_key)).fetchall()
        found = [json.loads(row["data"]) for row in rows]
        return [data for data in found if data.get("steers") or (
            data.get("taskAuthor") in (None, "person") and not data.get("startedAgainAs")
            and data.get("senderChannel") not in KEPT_BY_ITS_WORK and (never_sent(data) or unconfirmed(data)))]

    def not_taken(self, session_key: str) -> list[dict[str, Any]]:
        """The newest turns of one session that ended before their agent began on every message sent into them, oldest first."""
        with self.connect() as db:
            rows = db.execute("SELECT data FROM (SELECT rowid AS place, data FROM connected_session_runs WHERE session_key=? "
                              "ORDER BY rowid DESC LIMIT 20) WHERE json_extract(data,'$.notTaken') IS NOT NULL ORDER BY place",
                              (session_key,)).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def memory_facts(self, session_key: str) -> list[dict[str, Any]]:
        """What each run of one session says about the memories it was given, oldest first."""
        fields = {"recorded": "memoryGivenRecorded", "selected": "memoryRecall.selected", "wrote": "memoryWrite", "forkFrom": "startOptions.forkFrom",
                  "parent": "parentSessionId", "began": "pendingSessionId", "inherited": "memoryInherited"}
        with self.connect() as db:
            rows = db.execute("SELECT run_id, " + ", ".join(f"json_extract(data, '$.{path}') AS {name}" for name, path in fields.items())
                              + " FROM connected_session_runs WHERE session_key=? ORDER BY rowid", (session_key,)).fetchall()
        return [{**dict(row), "selected": json.loads(row["selected"] or "[]"), "wrote": json.loads(row["wrote"] or "{}")}
                for row in rows]

    def quiet_run_ids(self, session_key: str, run_ids: list[str]) -> set[str]:
        """Only the displayed legacy messages need provenance repair, not all history."""
        keys = list(dict.fromkeys(run_ids))
        found: set[str] = set()
        with self.connect() as db:
            for start in range(0, len(keys), 500):  # under SQLite's bound-parameter limit
                chunk = keys[start:start + 500]
                rows = db.execute("SELECT run_id, data FROM connected_session_runs WHERE session_key=? AND run_id IN ("
                                  + ",".join("?" for _ in chunk) + ")", [session_key, *chunk]).fetchall()
                found.update(row["run_id"] for row in rows if json.loads(row["data"]).get("quiet"))
        return found

    def first(self, session_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM connected_session_runs WHERE rowid="
                             "(SELECT min(rowid) FROM connected_session_runs WHERE session_key=?)", (session_key,)).fetchone()
        return json.loads(row["data"]) if row else None

    def first_many(self, session_keys: list[str]) -> dict[str, dict[str, Any]]:
        """One read for a whole listing; same ordering as first()."""
        keys = list(dict.fromkeys(session_keys))
        found: dict[str, dict[str, Any]] = {}
        with self.connect() as db:
            for start in range(0, len(keys), 500):  # under SQLite's bound-parameter limit
                chunk = keys[start:start + 500]
                rows = db.execute(
                    "SELECT session_key, data FROM connected_session_runs WHERE rowid IN (SELECT min(rowid) "
                    "FROM connected_session_runs WHERE session_key IN (" + ",".join("?" for _ in chunk) + ") "
                    "GROUP BY session_key)", chunk).fetchall()
                found.update((row["session_key"], json.loads(row["data"])) for row in rows)
        return found

    def latest_many(self, session_keys: list[str], *, fields: tuple[str, ...] | None = None) -> dict[str, dict[str, Any]]:
        """One read snapshot for a sidebar page; same ordering as latest(). ``fields``: only those keys of each run,
        picked inside SQLite. A run record is about 37 KB (its outputs, routing, judge); the chat list of 1,196 chats
        decoded 14 MB of them in Python on every read to use five small fields, 0.2 s of the one interpreter (18 Dec)."""
        keys = list(dict.fromkeys(session_keys))
        if not keys:
            return {}
        if fields and not all(field.isidentifier() for field in fields):
            raise ValueError("Run fields are plain names.")
        pick = "json_object(" + ", ".join(f"'{field}', json_extract(r.data, '$.{field}')" for field in fields) + ")" if fields else "r.data"
        with self.connect() as db:
            db.execute("BEGIN")
            found = {}
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                # The newest run per chat is chosen on row ids alone; only the winners' records are then read.
                query = ("SELECT r.run_id, r.session_key, {pick} AS data FROM connected_session_runs r WHERE r.rowid IN (SELECT max(rowid) "
                         "FROM connected_session_runs WHERE session_key IN (" + ",".join("?" for _ in chunk) + ") "
                         "GROUP BY session_key)")
                try:
                    rows = db.execute(query.format(pick=pick), chunk).fetchall()
                except sqlite3.OperationalError:
                    if not fields:
                        raise
                    rows = db.execute(query.format(pick="r.data"), chunk).fetchall()  # a record SQLite cannot read: Python's reading, as before
                    found.update((row["session_key"], {field: value for field, value in json.loads(row["data"]).items()
                                                       if field in fields and value is not None}) for row in rows)
                else:
                    found.update((row["session_key"], {field: value for field, value in json.loads(row["data"]).items() if value is not None}
                                  if fields else json.loads(row["data"])) for row in rows)
                for row in rows:
                    ended = self.unsaved.get(row["run_id"])
                    if ended:
                        found[row["session_key"]] = {field: ended[field] for field in fields if ended.get(field) is not None} \
                            if fields else self._as_ended(ended)
        return found

    def active(self) -> list[dict[str, Any]]:
        """Current persisted owners, including detached workers in other processes."""
        with self.connect() as db:
            rows = db.execute("SELECT run_id, data FROM connected_session_runs WHERE state IN (" + _ACTIVE_SQL + ")").fetchall()
        return [json.loads(row["data"]) for row in rows if row["run_id"] not in self.unsaved]

    def automatic_recovery_candidates(self, after_rowid: int = 0) -> list[tuple[int, str]]:
        """Bounded work list only; admission still verifies the complete stored record."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT r.rowid AS cursor, r.run_id FROM connected_session_runs r WHERE r.rowid>? AND r.app='neyvia' "
                "AND r.state IN ('failed','interrupted') "
                "AND json_extract(r.data,'$.recoveryPolicy.maxAttempts')=1 "
                "AND json_extract(r.data,'$.recoveryWorkerFinished')=1 "
                "AND json_extract(r.data,'$.runtimeRecovery.stage')='initialize' "
                "AND json_extract(r.data,'$.runtimeRecovery.processTreeVerified')=1 "
                "AND json_type(r.data,'$.recoveryMemoryOwner') IS NOT NULL "
                "AND json_type(r.data,'$.recoveryAttempts') IS NULL "
                "AND json_type(r.data,'$.recoveryParentRunId') IS NULL "
                "AND r.rowid=(SELECT max(s.rowid) FROM connected_session_runs s WHERE s.session_key=r.session_key) "
                "ORDER BY r.rowid LIMIT 128", (after_rowid,)).fetchall()
        return [(row["cursor"], row["run_id"]) for row in rows]

    def has_request(self, run_id: str, fingerprint: str) -> bool:
        """True when this request id was already used for the same request; a different one is refused."""
        with self.connect() as db:
            row = db.execute("SELECT fingerprint FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
        return self._matches(row, fingerprint)

    @staticmethod
    def _matches(row: sqlite3.Row | None, fingerprint: str) -> bool:
        if row is None:
            return False
        if row["fingerprint"] != fingerprint:
            raise ConnectedError("request_id_conflict", "This request ID was already used for a different message.", 409)
        return True

    def save(self, data: dict[str, Any]) -> bool:
        """Write a run's latest state. False when it could not be written: the end of a turn is then kept and written
        as soon as the file takes it again, so a finished turn is never called interrupted."""
        run_id = data["runId"]
        if run_id in self.unsaved:  # an older end of the same run may be on its way into the file
            with self._unsaved_lock:
                saved = self._write(data)
                if saved:
                    self.unsaved.pop(run_id, None)
                    return True
        elif self._write(data):
            return True
        if data["state"] not in ACTIVE_STATES:
            with self._unsaved_lock:
                self.unsaved[run_id] = data
                if self._saver is None and not self._closing.is_set():
                    self._saver = threading.Thread(target=self._save_later, name="connected-save-later", daemon=True)
                    self._saver.start()
        return False

    def _save_later(self) -> None:
        wait = SAVE_AGAIN_SECONDS
        while not self._closing.wait(wait):
            self._save_unsaved()
            with self._unsaved_lock:
                if not self.unsaved:
                    self._saver = None
                    return
            wait = min(wait * 2, 60.0)

    def _save_unsaved(self) -> None:
        for run_id in list(self.unsaved):
            with self._unsaved_lock:
                data = self.unsaved.get(run_id)
                if data is None or not self._write(data, again=True):
                    continue
                self.unsaved.pop(run_id, None)
                log.info("The end of run %s is saved now", run_id)

    def _write(self, data: dict[str, Any], *, again: bool = False) -> bool:
        key = data.get("sessionId") or f"new:{data['runId']}"
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (data["runId"],)).fetchone()
                if row:
                    current = json.loads(row["data"])
                    # A retiring worker may hold an older snapshot than a concurrent owner Stop
                    # or recovery admission. Neither durable decision may be overwritten.
                    if current.get("stopSource") == "person":
                        data["stopSource"] = "person"
                    if current.get("recoveryAttempts"):
                        data["recoveryAttempts"] = current["recoveryAttempts"]
                    if current.get("autoResume") and not data.get("autoResume"):
                        # Neyvia already continued (or tried to continue) this cut-off turn; a late snapshot keeps it.
                        data.update(autoResume=current["autoResume"], error=current.get("error"))
                db.execute("UPDATE connected_session_runs SET state=?, session_key=?, updated=?, data=? WHERE run_id=?",
                           (data["state"], key, time.time(), json.dumps(data), data["runId"]))
            return True
        except sqlite3.Error as error:
            if not again and mend(self.path, error) and self._write(data, again=True):
                return True
            if not again:
                log.exception("Could not record run %s", data["runId"])
            return False

    def cancel_plan_recovery(self, scope, run_ids):
        """Caller holds the plan fence. Atomically stop authority and revoke exact bindings."""
        from ..chat_work_recovery import assert_plan_fence
        assert_plan_fence(self.path.parent.parent, scope["workId"])
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            records = []
            for run_id in run_ids:
                row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
                if row is None:
                    raise ConnectedError("plan_recovery_refused", "A cancellation target is missing.", 409)
                data = json.loads(row["data"])
                if data.get("planRecoveryScope") != scope:
                    raise ConnectedError("plan_recovery_refused", "Cancellation scope changed.", 409)
                records.append(data)
            bindings = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_call_bindings'").fetchone()
            for data in records:
                data["stopSource"] = "person"
                data["updatedAt"] = iso(time.time())
                db.execute("UPDATE connected_session_runs SET data=?,updated=? WHERE run_id=?", (json.dumps(data), time.time(), data["runId"]))
                if bindings:
                    db.execute("UPDATE agent_call_bindings SET revoked=1 WHERE run_id=?", (data["runId"],))

    def note(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        """Add fields to a stored run's record (its state is unchanged); returns the updated record."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return None
            data = json.loads(row["data"])
            data.update(fields)
            db.execute("UPDATE connected_session_runs SET data=? WHERE run_id=?", (json.dumps(data), run_id))
        return data

    def chats_of_others(self, device: str) -> list[str]:
        """The chat ids in the runs that name another computer than ``device``."""
        with self.connect() as db:
            rows = db.execute("SELECT DISTINCT session_key FROM connected_session_runs WHERE session_key LIKE 'external:%'").fetchall()
        return [row["session_key"] for row in rows if row["session_key"].split(":")[2] != device]

    def move_chat(self, earlier: str, session_key: str) -> None:
        """The ended turns of a chat, and the helpers it started, under the id that it has now. A turn that still counts as
        running stays: whoever wrote it may be at work on it."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT run_id, data FROM connected_session_runs WHERE session_key=? AND state NOT IN ("
                                  + _ACTIVE_SQL + ")", (earlier,)).fetchall():
                db.execute("UPDATE connected_session_runs SET session_key=?, data=? WHERE run_id=?",
                           (session_key, json.dumps({**json.loads(row["data"]), "sessionId": session_key}), row["run_id"]))
            for row in db.execute("SELECT run_id, data FROM connected_session_runs WHERE json_extract(data, '$.parentSessionId')=?",
                                  (earlier,)).fetchall():
                db.execute("UPDATE connected_session_runs SET data=? WHERE run_id=?",
                           (json.dumps({**json.loads(row["data"]), "parentSessionId": session_key}), row["run_id"]))

    def mark_owner_stop(self, run_id: str) -> bool:
        """An owner Stop that reached a run already cancelled (Apply had just stopped it for its restart): record it,
        so the restart's resume does not start the chat again (8 Dec: a duplicate helper the lead stopped during an
        Apply came back as apply-resume-<run> minutes later)."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return False
            data = json.loads(row["data"])
            if data.get("state") != "cancelled":
                return False
            data["ownerStoppedAt"] = time.time()
            db.execute("UPDATE connected_session_runs SET data=?, updated=? WHERE run_id=?",
                       (json.dumps(data), time.time(), run_id))
            return True

    def revoke_terminal_recovery(self, run_id: str) -> bool:
        """Serialize an owner Stop against the parent snapshot used by admission."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return False
            data = json.loads(row["data"])
            if (data.get("state") not in ("failed", "interrupted") or
                not data.get("recoveryPolicy") or data.get("recoveryParentRunId")):
                return False
            data["stopSource"] = "person"
            data["updatedAt"] = iso(time.time())
            db.execute("UPDATE connected_session_runs SET data=?, updated=? WHERE run_id=?",
                       (json.dumps(data), time.time(), run_id))
            return True

    def claim(self, data: dict[str, Any], fingerprint: str, owner_started: float | None, *,
              is_free: Callable[[str], bool], register: Callable[[], None], unregister: Callable[[], None],
              recovery_parent: str | None = None, recovery_snapshot: dict[str, Any] | None = None) -> bool:
        """Record a new queued run unless its session already has an active one.

        Returns False for a replay of the same request. ``is_free`` says an active row is really
        over (it just ended in memory); ``register``/``unregister`` bracket the insert so the run is
        known to its owner before any other thread can look at the row.
        """
        run_id = data["runId"]
        key = data.get("sessionId") or f"new:{run_id}"
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._matches(db.execute("SELECT fingerprint FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone(),
                             fingerprint):
                return False
            active = [row["run_id"] for row in db.execute(
                "SELECT run_id FROM connected_session_runs WHERE session_key=? AND state IN (" + _ACTIVE_SQL + ")", (key,))]
            active = [other for other in active if not is_free(other)]
            if active:
                raise ConnectedError("session_busy", "This session already has a turn in progress. Stop it or wait for it to finish.",
                                     409, runId=active[0])
            if recovery_parent:
                row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (recovery_parent,)).fetchone()
                if row is None:
                    raise ConnectedError("recovery_refused", "Original recovery run is missing.", 409)
                parent = json.loads(row["data"])
                if parent != recovery_snapshot:
                    raise ConnectedError("recovery_refused", "The original run changed during admission; retry the request.", 409)
                newest = db.execute("SELECT run_id FROM connected_session_runs WHERE session_key=? ORDER BY rowid DESC LIMIT 1", (key,)).fetchone()
                if newest is None or newest["run_id"] != recovery_parent:
                    raise ConnectedError("recovery_refused", "A newer turn superseded the original intent.", 409)
                links = parent.get("recoveryAttempts") or []
                policy = parent.get("recoveryPolicy") or {}
                if parent.get("state") not in ("failed", "interrupted") or len(links) >= policy.get("maxAttempts", 0):
                    raise ConnectedError("recovery_refused", "The recovery attempt limit was reached or the original changed.", 409)
                links.append({"requestId": data["recoveryRequestId"], "runId": run_id})
                parent["recoveryAttempts"] = links
                db.execute("UPDATE connected_session_runs SET data=?, updated=? WHERE run_id=?",
                           (json.dumps(parent), now, recovery_parent))
            register()
            try:
                db.execute("INSERT INTO connected_session_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (run_id, key, data["app"], fingerprint, "queued", os.getpid(), self.token, owner_started or 0.0, now, now,
                            json.dumps(data)))
            except Exception:
                unregister()
                raise
        return True
