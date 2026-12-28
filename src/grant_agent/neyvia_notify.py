"""Durable attention raised at state transitions, with event-driven waits and delivery."""
from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlencode

from .shown_text import shown_notice
from .state_recovery import WholeRecords, database_address, not_json, once_more, repeats, watched
from .ui_command_bus import bus_for, now

log = logging.getLogger(__name__)

KINDS = ("mission", "nightshift", "run", "workflow", "job")
STALE_DAYS = 7  # non-request notices only; pending questions/approvals never expire by age
SEEN_KEPT = 20000  # markers that stop a second notice; about a year of heavy use, then the oldest go
STATES = ("done", "failed", "needs_you")
DEFAULTS = {"webPush": True, "ntfyTopic": "", "ntfyServer": "https://ntfy.sh", "digest": False,
            "kinds": {kind: {"done": kind != "run", "failed": True, "needs_you": True} for kind in KINDS}}
SOURCE_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
UPDATE_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}"
DEFINITIONS = [
    ("attention.raise", "Tell the owner a concrete result, failure or question, durably in the bell and configured phone channels. Use a stable source and id (job:<source>:<id>); retries of the same state are deduplicated. At most 6 updates per source and 20 total per 10 minutes; a rate-limited call returns retryAfterSeconds without consuming the id. Use a new id for each milestone, never for chatter.",
     {"source": {"type": "string", "pattern": "^" + SOURCE_ID + "$"},
      "id": {"type": "string", "pattern": "^" + UPDATE_ID + "$"},
      "state": {"type": "string", "enum": list(STATES)}, "title": {"type": "string", "minLength": 1, "maxLength": 120, "description": "Short real project name, never a prompt or You are brief."},
      "detail": {"type": "string", "minLength": 1, "maxLength": 280, "description": "One or two plain sentences: what changed and what is next. Put the owner's required action first; no hashes, paths or run ids."},
      "chatSessionId": {"type": "string", "maxLength": 300}},
     ["source", "id", "state", "title", "detail"]),
    ("attention.feed", "Read durable attention, including events missed while Neyvia was closed. Save cursor for the next feed or wait.",
     {"since": {"type": ["string", "integer"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 500}}, []),
    ("attention.wait", "Block until a matching completion, failure or request for you arrives. Pass a saved sinceCursor to catch up; omit it to wait for the next event. Returns timedOut cleanly.",
     {"ref": {"type": "string", "description": "Exact event reference: mission:<id>, task:<id>, run:<id>, workflow:<runId>, or job:<source>:<id>."}, "kind": {"type": "string", "enum": list(KINDS)},
      "states": {"type": "array", "minItems": 1, "items": {"type": "string", "enum": list(STATES)}},
      "timeoutSeconds": {"type": "number", "minimum": 0, "maximum": 1800}, "sinceCursor": {"type": ["string", "integer"]}}, []),
]


# True in the thread that works on a chat turn for the connected broker: the broker tells about that run itself (_raise_run).
ANNOUNCED_BY_BROKER: ContextVar[bool] = ContextVar("neyvia_announced_by_broker", default=False)


def preferences(saved=None):
    saved = saved or {}
    return {**DEFAULTS, **saved, "kinds": {k: {**DEFAULTS["kinds"][k], **saved.get("kinds", {}).get(k, {})} for k in KINDS}}


def validate_preferences(current, patch):
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS):
        raise ValueError("Unknown notification setting")
    value = preferences(current)
    for key in ("webPush", "digest"):
        if key in patch and type(patch[key]) is not bool:
            raise ValueError(key + " must be boolean")
    for key in ("ntfyTopic", "ntfyServer"):
        if key in patch and (not isinstance(patch[key], str) or len(patch[key]) > 500):
            raise ValueError(key + " must be a short string")
    if "ntfyTopic" in patch:
        import re
        if patch["ntfyTopic"] and not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", patch["ntfyTopic"]):
            raise ValueError("Use an ntfy topic name, not a URL")
    if "ntfyServer" in patch:
        from urllib.parse import urlparse
        url = urlparse(patch["ntfyServer"])
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("ntfyServer must be an HTTP(S) server URL")
    kinds = patch.get("kinds", {})
    if not isinstance(kinds, dict) or set(kinds) - set(KINDS):
        raise ValueError("Unknown notification kind")
    for kind, states in kinds.items():
        if not isinstance(states, dict) or set(states) - set(STATES) or any(type(v) is not bool for v in states.values()):
            raise ValueError("Notification states must be boolean")
        value["kinds"][kind].update(states)
    return {**value, **{k: v for k, v in patch.items() if k != "kinds"}}


def route(kind, **query):
    target = {"surface": "agent", "mode": "agent", **query}
    if query.get("chatSessionId"):
        target["chat"] = query["chatSessionId"]
    elif kind in {"mission", "nightshift", "workflow", "job"}:
        target["view"] = "orchestra"
    return "/control?" + urlencode(target)


def plain(value, limit=240, *, first_sentence=True, links=True):
    """``links=False``: a question about something that will be done keeps both parts of ``[text](target)``."""
    import re
    from .summary_signals import card_words  # a card in a reply reads as its words, never its JSON
    text = " ".join(card_words(value).replace("`", "").split())
    if links:
        text = re.sub(r"\[([^]]{1,500}+)\]\([^)]+\)", r"\1", text)
    text = text.strip("#* ")
    if first_sentence:
        text = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
    from .owner_update_text import clip
    return clip(text, limit).rstrip(" .!?")


def _stamp(value):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def normalized(state):
    return {"completed": "done", "success": "done", "succeeded": "done", "ready": "done", "accepted": "done",
            "waiting_input": "needs_you", "waiting_approval": "needs_you", "approval_required": "needs_you",
            "needs_review": "needs_you", "needs_attention": "failed", "blocked": "failed", "uncertain": "failed",
            "interrupted": "failed"}.get(state, state if state in STATES else None)


def _each_once(damaged, fresh):
    """The notices that can be read are kept through a repair, each of them raised only once, and the list gets a new name,
    so an open window reads it again from the start."""
    with closing(sqlite3.connect(fresh)) as db, db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"feed", "seen_transition"} <= tables:
            db.execute("INSERT OR IGNORE INTO seen_transition SELECT json_extract(payload,'$.ref'), json_extract(payload,'$.transitionId'), "
                       "json_extract(payload,'$.state') FROM feed WHERE json_extract(payload,'$.ref') IS NOT NULL "
                       "AND json_extract(payload,'$.transitionId') IS NOT NULL AND json_extract(payload,'$.state') IS NOT NULL")
        if "metadata" in tables:
            db.execute("DELETE FROM metadata WHERE key='epoch'")
            db.execute(f"DELETE FROM {not_json(db, 'metadata', 'value')} AND key<>'version'")


_whole_notices = WholeRecords(_each_once, feed="payload", deliveries="payload")


@repeats(but=("deliver",))
class Attention:
    def __init__(self, bus):
        self.bus = bus
        self.path = bus.root / ".neyvia" / "attention.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A completion burst and its delivery worker share two SQLite files. Queue this
        # notifier's own transactions instead of spending the busy timeout competing with itself.
        self.db_lock = threading.RLock()
        self.delivery_lock = threading.Lock()
        self.recovery_lock = threading.Lock()
        self.expired_at = 0.0
        self.make_tables()
        self.kick()

    def make_tables(self):
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS feed (cursor INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS seen (ref TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(ref,state));
                CREATE TABLE IF NOT EXISTS deliveries (id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', lease REAL NOT NULL DEFAULT 0, error TEXT);
                CREATE TABLE IF NOT EXISTS desktop_claims (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS owner_update_rate (source TEXT NOT NULL, at REAL NOT NULL);
            """)
            # One process at a time from here: two that both miss a column would both add it, and one of them fail.
            db.execute("BEGIN IMMEDIATE")
            if "outcome" not in {row[1] for row in db.execute("PRAGMA table_info(deliveries)")}:
                db.execute("ALTER TABLE deliveries ADD COLUMN outcome TEXT")
            # Upgrade permanent (ref,state) markers without letting them suppress later attempts.
            db.execute("CREATE TABLE IF NOT EXISTS seen_transition (ref TEXT NOT NULL, transition TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(ref,transition,state))")
            # Once: a marker that was let go since (SEEN_KEPT) would come back as the newest and push out a recent one.
            if db.execute("INSERT OR IGNORE INTO metadata VALUES('legacySeen','1')").rowcount:
                db.execute("INSERT OR IGNORE INTO seen_transition SELECT ref, 'legacy', state FROM seen")
            db.execute("DELETE FROM feed WHERE json_extract(payload,'$.kind') IS NULL")  # not a notice raise_event wrote
            for row in db.execute("SELECT cursor,payload FROM feed").fetchall():
                event = json.loads(row["payload"])
                if event.get("kind") == "mission" and event.get("state") == "done" and event.get("body", "").lower() == "all task evidence is ready for review.":
                    event.update(state="needs_you", level="warning", phase="evidence_ready_for_review")
                    db.execute("UPDATE feed SET payload=? WHERE cursor=?", (json.dumps(event), row["cursor"]))
                    db.execute("UPDATE deliveries SET payload=? WHERE id=? AND status='pending'", (json.dumps(event), str(row["cursor"])))
                if event.get("state") == "needs_you" and "actionable" not in event:
                    event["actionable"] = bool(event.get("requestId") or event.get("ref", "").startswith("approval:") or event.get("phase") == "evidence_ready_for_review")
                    db.execute("UPDATE feed SET payload=? WHERE cursor=?", (json.dumps(event), row["cursor"]))
                    db.execute("UPDATE deliveries SET payload=? WHERE id=? AND status='pending'", (json.dumps(event), str(row["cursor"])))
            self._track_changes(db)

    @staticmethod
    def _track_changes(db):
        """A number that moves with every visible change of a notice, so a reader can ask for what changed.
        The database keeps it itself (triggers): every writer counts, this release or an older one. ``epoch``
        names this database, so a reader of a replaced database starts again from the full list."""
        if "version" not in {row[1] for row in db.execute("PRAGMA table_info(feed)")}:
            db.execute("ALTER TABLE feed ADD COLUMN version INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE INDEX IF NOT EXISTS feed_changed ON feed(version)")
        db.execute("INSERT OR IGNORE INTO metadata VALUES('version','0')")
        db.execute("INSERT OR IGNORE INTO metadata VALUES('epoch', lower(hex(randomblob(8))))")
        stamp = ("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='version';"
                 "UPDATE feed SET version=(SELECT CAST(value AS INTEGER) FROM metadata WHERE key='version') WHERE cursor={row};")
        for name, when, row in (
                ("feed_changed_insert", "AFTER INSERT ON feed", "NEW.cursor"),
                ("feed_changed_update", "AFTER UPDATE OF payload, read ON feed WHEN NEW.payload IS NOT OLD.payload OR NEW.read IS NOT OLD.read", "NEW.cursor"),
                ("feed_changed_delivery", "AFTER UPDATE OF status, outcome ON deliveries WHEN NEW.status IS NOT OLD.status OR NEW.outcome IS NOT OLD.outcome", "CAST(NEW.id AS INTEGER)")):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {name} {when} BEGIN {stamp.format(row=row)} END")

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        with self.db_lock:
            db = sqlite3.connect(self.path, timeout=30)
            try:
                db.row_factory = sqlite3.Row
                with db:
                    yield db
            finally:
                db.close()

    @once_more(lambda self, *_, **__: (self.path, self.bus.path))  # both take part in the one transaction below
    def raise_event(self, kind, ref, state, title, detail="", href=None, *, transition=None, phase=None,
                    request_id=None, session_id=None, run_id=None, reply=None,
                    rate_source=None, project=None, cwd=None, interrupt=None, report=None, exact=False):
        """``exact``: the detail names what will run, so not one sign of it is left out as if it were formatting."""
        state = normalized(state)
        if not state:
            return None
        title, detail = shown_notice(title), shown_notice(detail)
        if kind not in KINDS or not ref:
            raise ValueError("Attention needs a known kind and stable reference")
        if kind == "mission" and ref.startswith("mission:") and transition is None:
            # The mission verifier also raises notices directly: share its saved attempt fingerprint.
            path = self.bus.root / ".agent_control" / "nightshift.sqlite3"
            if path.is_file():
                try:
                    with closing(sqlite3.connect(database_address(path), uri=True, timeout=15)) as saved:
                        row = saved.execute("SELECT fingerprint,body FROM mission_check_results WHERE id=?", (ref[8:],)).fetchone()
                    if row:
                        phase = phase or json.loads(row[1])["state"]
                        transition = row[0] + ":" + phase
                except sqlite3.OperationalError:
                    pass  # No mission observation has been saved yet.
        if request_id or ref.startswith("approval:"):
            # A choice keeps its exact question; the title names the work and every surface shows the state.
            title = plain(title) or kind.capitalize()
            from .owner_update_text import clip
            result = (clip(" ".join(str(detail).split()), 240) if exact else
                      plain(detail, first_sentence=not bool(request_id), links=False)).rstrip(".")
            result = result[:1].upper() + result[1:] if result else {"done": "Turn ended" if kind == "run" else "Ended", "failed": "Failed", "needs_you": "Needs your answer"}[state]
            asks = str(detail or "").rstrip("*` ").endswith("?") if request_id else re.split(r"(?<=[.!?])\s+", " ".join(str(detail or "").split()), maxsplit=1)[0].rstrip("*` ").endswith("?")
            wording = {"title": title, "body": result + ("" if result[-1:] in ("?", "…") else "?" if asks else "."), "state": state, "interrupt": True}
        elif phase in {"reminder", "follow-up"}:
            # Not an agent's report: a reminder is the person's own words, so nothing is read into them.
            from .owner_update_text import clip
            wording = {"title": title, "body": clip(" ".join(str(detail).split()), 240), "state": state, "interrupt": True}
        else:
            # "Project: outcome", extractive and deterministic (owner_update_text.py): it describes the
            # report, never certifies it. Concrete results, failures and questions interrupt; turn endings stay in the bell.
            from .owner_update_text import notice
            wording = notice(title, detail, state, project=project, cwd=cwd, explicit=kind != "run", phase=phase)
            state = wording["state"]
        if interrupt is not None:
            wording["interrupt"] = bool(interrupt)
        # Plain reports (18 Nov): no internal words in a notice; a question keeps the agent's exact wording.
        from .plain_reports import plain_words, strength
        if not request_id and phase != "reminder":
            # A run notice's title is the chat's or project's own name, in Paul's words: only the body is reworded.
            if kind != "run":
                wording["title"] = plain_words(wording["title"])
            wording["body"] = plain_words(wording["body"])
        if report:
            # The turn's one plain summary and its checked / claimed / felt lines travel with the notice. A result the
            # agent only claims never reads as done: the title says it was not checked.
            wording["lines"] = report.get("lines") or []
            wording["summary"] = report.get("text") or ""
            wording["strength"] = strength(wording["lines"])
            if state == "done" and wording.get("outcome") not in {None, "progress"} and wording["strength"] != "checked":
                wording["title"] = wording["title"].rstrip(".") + ", not checked"
        if state != "needs_you":
            self.resolve(ref=ref)
        event = {"kind": kind, "ref": ref, **wording,
                 "href": href or route(kind), "at": now(),
                 "level": {"done": "info", "failed": "error", "needs_you": "warning"}[state]}
        event["transitionId"] = str(transition or "legacy")
        if phase:
            event["phase"] = phase
        if request_id:
            event.update(requestId=str(request_id), sessionId=session_id or "", runId=run_id or "")
        if reply is not None and request_id:
            event["reply"] = reply
        event["actionable"] = state == "needs_you" and bool(request_id or ref.startswith("approval:") or phase == "evidence_ready_for_review")
        # Feed, transition dedup marker and UI outbox commit together across processes.
        with self.db_lock, closing(sqlite3.connect(self.bus.path, timeout=30)) as db, db:
            db.execute("ATTACH DATABASE ? AS attention", (str(self.path),))
            db.execute("BEGIN IMMEDIATE")
            if phase == "owner-digest":
                saved = db.execute("SELECT value FROM attention.metadata WHERE key='digest'").fetchone()
                digest = json.loads(saved[0]) if saved else {}
                if time.time() - digest.get("sentAt", time.time()) < 7200:
                    return None
                digest.update(sentAt=time.time(), cursor=int(transition))
                db.execute("INSERT OR REPLACE INTO attention.metadata VALUES('digest',?)", (json.dumps(digest),))
            if db.execute("SELECT 1 FROM attention.seen_transition WHERE ref=? AND transition=? AND state=?",
                          (ref, event["transitionId"], state)).fetchone():
                return None  # a retry never spends the owner-update rate
            if rate_source:
                stamp = time.time()
                db.execute("DELETE FROM attention.owner_update_rate WHERE at<=?", (stamp - 600,))
                rates = db.execute("SELECT source,at FROM attention.owner_update_rate ORDER BY at").fetchall()
                source_rates = [row for row in rates if row[0] == rate_source]
                limited = source_rates if len(source_rates) >= 6 else rates if len(rates) >= 20 else []
                if limited:
                    return {"rateLimited": True, "retryAfterSeconds": max(1, math.ceil(limited[0][1] + 600 - stamp))}
                db.execute("INSERT INTO attention.owner_update_rate VALUES(?,?)", (rate_source, stamp))
            inserted = db.execute("INSERT OR IGNORE INTO attention.seen_transition VALUES(?,?,?)", (ref, event["transitionId"], state)).rowcount
            if not inserted:
                return None
            for table in ("seen_transition", "desktop_claims"):  # only a recent one is ever asked for again
                db.execute(f"DELETE FROM attention.{table} WHERE rowid<=(SELECT max(rowid) FROM attention.{table})-?", (SEEN_KEPT,))
            cursor = db.execute("INSERT INTO attention.feed(payload) VALUES('{}')").lastrowid
            event["id"] = str(cursor)
            encoded = json.dumps(event)
            db.execute("UPDATE attention.feed SET payload=? WHERE cursor=?", (encoded, cursor))
            db.execute("INSERT INTO events(ts,action,payload) VALUES(?, 'attention.raised', ?)", (event["at"], encoded))
            db.execute("INSERT INTO attention.deliveries(id,payload) VALUES(?,?)", (event["id"], encoded))
            db.execute("DELETE FROM attention.feed WHERE cursor NOT IN (SELECT cursor FROM attention.feed ORDER BY cursor DESC LIMIT 500) AND (json_extract(payload,'$.actionable') IS NOT 1 OR json_extract(payload,'$.resolvedAt') IS NOT NULL)")
        with self.bus.changed:
            self.bus.changed.notify_all()
        self.kick()
        return event

    def resolve(self, *, request_id=None, session_id=None, run_id=None, ref=None, reason=None):
        """Clear a delivered choice, never a choice the person merely looked at. ``reason`` is kept with the record."""
        changed = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT cursor,payload FROM feed WHERE json_extract(payload,'$.state')='needs_you' AND json_extract(payload,'$.resolvedAt') IS NULL").fetchall():
                event = json.loads(row["payload"])
                if ref and event.get("ref") != ref:
                    continue
                if request_id and event.get("requestId") != str(request_id):
                    continue
                if session_id and event.get("sessionId") != session_id:
                    continue
                if run_id and event.get("runId") != run_id:
                    continue
                if not any((ref, request_id, run_id)):
                    continue
                event.update(resolvedAt=now(), read=True, **({"resolvedReason": reason} if reason else {}))
                db.execute("UPDATE feed SET payload=?,read=1 WHERE cursor=?", (json.dumps(event), row["cursor"]))
                db.execute("UPDATE deliveries SET status='sent' WHERE id=? AND status='pending'", (str(row["cursor"]),))
                changed.append(event)
        for event in changed:
            self.bus.emit("attention.resolved", event)
        return changed

    def desktop_claim(self, args):
        """One desktop delivery across browser tabs and the desktop app, not one per window."""
        identity = str(cursor_value(args.get("id")))
        action = args.get("action", "claim")
        if action not in {"claim", "release"}:
            raise ValueError("Choose claim or release")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM feed WHERE cursor=?", (identity,)).fetchone()
            if row is None:
                raise ValueError("Unknown notification")
            event = json.loads(row[0])
            if action == "release":
                db.execute("DELETE FROM desktop_claims WHERE id=?", (identity,))
                return {"claimed": False}
            # A choice, or a result, failure or owner question that interrupts (PR #210).
            if event.get("resolvedAt") or not (event.get("actionable") or event.get("interrupt") is True):
                return {"claimed": False}
            claimed = db.execute("INSERT OR IGNORE INTO desktop_claims(id) VALUES(?)", (identity,)).rowcount
        return {"claimed": bool(claimed)}

    def expire_stale(self, *, days=STALE_DAYS, at=None, every=600):
        """Retire old non-request attention while preserving history. Explicit
        question/approval requests are reconciled only from their source state,
        never from their age alone. Question recovery also checks current run evidence.
        Runs at most every ``every`` seconds; returns retired notice identities.
        """
        current = time.time() if at is None else at
        if current - self.expired_at < every:
            return []
        self.expired_at = current
        ended = []
        runs = self.bus.root / ".agent_control" / "connected_chats.sqlite3"
        with self.connect() as db:
            pending = [json.loads(r["payload"]) for r in db.execute(
                "SELECT payload FROM feed WHERE json_extract(payload,'$.actionable')=1 AND json_extract(payload,'$.resolvedAt') IS NULL").fetchall()]
        for event in pending:
            # A request is not answered or withdrawn when its run ends or it ages.
            if event.get("requestId") or str(event.get("ref", "")).startswith(("question:", "approval:")):
                continue
            asked = _stamp(event.get("at"))
            reason = None
            if asked and current - asked > days * 86400:
                reason = f"Asked {int((current - asked) // 86400)} days ago and never answered, so it no longer counts as needing you."
            elif event.get("runId") and runs.is_file():
                try:
                    with closing(sqlite3.connect(database_address(runs), uri=True, timeout=3)) as store:
                        row = store.execute("SELECT state FROM connected_session_runs WHERE run_id=?", (event["runId"],)).fetchone()
                except sqlite3.Error:
                    row = None
                if row and row[0] in {"completed", "failed", "cancelled", "interrupted", "stopped", "ended"}:
                    reason = "The agent that asked has finished, so nobody is waiting for an answer."
            if reason:
                self.resolve(ref=event.get("ref"), reason=reason)
                if str(event.get("ref", "")).startswith("question:") and event.get("requestId"):
                    from .agent_questions import expire_question
                    expire_question(self.bus.root, event["requestId"], reason)
                ended.append({"ref": event.get("ref"), "title": event.get("title"), "reason": reason})
        return ended

    def feed(self, since=0, limit=500, after=None, epoch=""):
        """The notices. With ``after`` (a ``version`` from an earlier answer of the same ``epoch``) only the rows
        that changed since; ``full`` says which of the two this answer is."""
        since = cursor_value(since)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be 1–500")
        self.recover_questions()
        self.expire_stale()
        with self.connect() as db:
            # Read the version before the rows: a change that lands in between is sent again next time, never lost.
            meta = dict(db.execute("SELECT key,value FROM metadata WHERE key IN ('version','epoch','phoneSetup')").fetchall())
            version, current = int(meta["version"]), meta["epoch"]
            full = after is None or epoch != current or cursor_value(after) > version
            after = 0 if full else cursor_value(after)
            select = ("SELECT feed.*,deliveries.status AS delivery_status,deliveries.outcome FROM feed "
                      "LEFT JOIN deliveries ON deliveries.id=CAST(feed.cursor AS TEXT) ")
            if full:
                rows = db.execute(select + "WHERE feed.cursor>? ORDER BY feed.cursor " + ("DESC" if since == 0 else "ASC") + " LIMIT ?", (since, limit)).fetchall()
                if since == 0:
                    rows.reverse()
            else:
                rows = db.execute(select + "WHERE feed.version>? ORDER BY feed.cursor DESC LIMIT ?", (after, limit)).fetchall()
                rows.reverse()
                since = 0
            latest = db.execute("SELECT seq FROM sqlite_sequence WHERE name='feed'").fetchone()
            waiting = "FROM feed WHERE json_extract(payload,'$.actionable')=1 AND json_extract(payload,'$.resolvedAt') IS NULL"
            unread = db.execute("SELECT count(*) " + waiting).fetchone()[0]
            pending = db.execute("SELECT * " + waiting + " AND version>=? ORDER BY cursor", (0 if full else after + 1,)).fetchall()
        # The delivery is the furthest observed transport result (push-service acceptance), not proof a phone showed it.
        return {"events": [{**json.loads(r["payload"]), "read": bool(r["read"]),
                            **({"delivery": {"status": r["delivery_status"], **json.loads(r["outcome"] or "{}")}} if r["delivery_status"] else {})} for r in rows],
                "pending": [{**json.loads(r["payload"]), "read": bool(r["read"])} for r in pending],
                "cursor": str(rows[-1]["cursor"] if rows and full else max(since, latest[0] if latest else 0)), "unread": unread,
                "phoneSetup": json.loads(meta["phoneSetup"]) if meta.get("phoneSetup") else {"needed": False},
                "version": str(version), "epoch": current, "full": full}

    def phone_setup(self, *, needed=None, dismiss=False, reason=""):
        """One dismissible bell suggestion to connect a phone when an update had no accepting phone channel."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM metadata WHERE key='phoneSetup'").fetchone()
            value = json.loads(row[0]) if row else {"needed": False, "dismissed": False}
            if needed is not None:
                value.update(needed=needed, reason=reason)
            if dismiss:
                value["dismissed"] = True
            db.execute("INSERT OR REPLACE INTO metadata VALUES('phoneSetup',?)", (json.dumps(value),))
        return value

    def asks_now(self, run_id, request_id):
        """A run shows one question at a time. After a restart its app asks the open one again, under another id: the
        notice from before would stand beside the new one for ever."""
        with self.connect() as db:
            before = [json.loads(row["payload"]) for row in db.execute(
                "SELECT payload FROM feed WHERE json_extract(payload,'$.runId')=? AND json_extract(payload,'$.requestId')!=? "
                "AND json_extract(payload,'$.state')='needs_you' AND json_extract(payload,'$.resolvedAt') IS NULL", (run_id, request_id)).fetchall()]
        for event in before:
            if str(event.get("ref") or "").startswith("request:"):
                self.resolve(ref=event["ref"], run_id=run_id, reason="Asked again")

    def recover_questions(self):
        """Reconcile only explicitly recorded question states under the shared store lock."""
        path = self.bus.root / ".agent_control" / "agent_questions.json"
        if not path.is_file() or not self.recovery_lock.acquire(blocking=False):
            return
        try:
            from .agent_questions import _lock, _exclusive_job_lock, _read, _write
            # Hold the same lock through the outbox update: otherwise an answer can
            # be committed between the read and a recovered notification raise.
            with _lock(path), _exclusive_job_lock(path):
                rows = _read(path)
                counts = {}
                for row in rows:
                    identifier = row.get("questionId")
                    if isinstance(identifier, str) and identifier.startswith("q-"):
                        counts[identifier] = counts.get(identifier, 0) + 1
                changed = False
                # One read names the choices still open in the feed. An answered or expired question whose choice
                # is already cleared needs no write: before, every delivery pass took the feed's write lock and
                # scanned the whole feed once per settled question (10 Dec: 36 questions x 509 rows each pass).
                with self.connect() as db:
                    still_open = {str(json.loads(payload).get("requestId")) for (payload,) in db.execute(
                        "SELECT payload FROM feed WHERE json_extract(payload,'$.state')='needs_you' "
                        "AND json_extract(payload,'$.resolvedAt') IS NULL").fetchall()}
                for row in rows:
                    identifier = row.get("questionId")
                    if not isinstance(identifier, str) or counts.get(identifier) != 1:
                        continue  # Ambiguous or malformed identity is not authority.
                    status = row.get("status")
                    if status in {"answered", "expired"} and identifier not in still_open:
                        continue
                    if status == "pending":
                        from .connected_sessions.attention import request_attention
                        reading = request_attention(row, self._question_run(row))
                        if reading.get("reason"):
                            row.update(status="expired", supersededBecause=reading["reason"], expiredAt=now())
                            changed = True
                            self.resolve(request_id=identifier, reason=reading["reason"])
                        else:
                            self._reconcile_question(row)
                    elif status in {"answered", "expired"}:
                        self.resolve(request_id=identifier, reason=row.get("supersededBecause") or row.get("expiredReason") or "Question " + status)
                if changed:
                    _write(path, rows)
        finally:
            self.recovery_lock.release()

    def _question_run(self, question):
        """Read evidence without starting a broker or acquiring its locks during recovery."""
        from .connected_sessions.neyvia import NeyviaAdapter
        recorded = question.get("sessionId") or ""
        canonical = recorded if recorded.startswith("external:") else NeyviaAdapter._sid(question.get("conversationId") or recorded.removeprefix("neyvia:"))
        path = self.bus.root / ".agent_control" / "connected_chats.sqlite3"
        if not path.is_file():
            return None
        try:
            with closing(sqlite3.connect(database_address(path), uri=True, timeout=3)) as db:
                row = db.execute("SELECT data FROM connected_session_runs WHERE session_key IN (?,?) ORDER BY rowid DESC LIMIT 1",
                                 (canonical, recorded)).fetchone()
            return json.loads(row[0]) if row else None
        except sqlite3.Error:
            return None  # Unavailable evidence never invents an answer or an end.

    def _reconcile_question(self, question):
        """Keep one existing notice per canonical question, without re-alerting."""
        from .connected_sessions.neyvia import NeyviaAdapter
        identifier = question["questionId"]
        recorded_session = question.get("sessionId")
        session = recorded_session if isinstance(recorded_session, str) and recorded_session.startswith("external:") else question.get("conversationId") or recorded_session
        if not isinstance(session, str) or not session:
            return
        if not session.startswith("external:"):
            session = NeyviaAdapter._sid(session.removeprefix("neyvia:"))
        href = route("run", chatSessionId=session, runId="", requestId=identifier)
        changed = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT cursor,payload FROM feed WHERE json_extract(payload,'$.requestId')=? AND json_extract(payload,'$.state')='needs_you' AND json_extract(payload,'$.resolvedAt') IS NULL ORDER BY cursor", (identifier,)).fetchall()
            for index, saved in enumerate(rows):
                event = json.loads(saved["payload"])
                if index == 0:
                    event.update(href=href, sessionId=session)
                else:
                    event.update(resolvedAt=now(), read=True, resolvedReason="Duplicate question notification")
                    db.execute("UPDATE deliveries SET status='sent' WHERE id=? AND status='pending'", (str(saved["cursor"]),))
                    changed.append(event)
                encoded = json.dumps(event)
                db.execute("UPDATE feed SET payload=?,read=CASE WHEN ? THEN 1 ELSE read END WHERE cursor=?", (encoded, int(index > 0), saved["cursor"]))
                if index == 0:
                    db.execute("UPDATE deliveries SET payload=? WHERE id=? AND status='pending'", (encoded, str(saved["cursor"])))
        for event in changed:
            self.bus.emit("attention.resolved", event)
        if not rows:
            question_attention(self.bus.root, question)

    def read(self, args):
        ids = args.get("ids", [])
        if args.get("all") is not True and (not isinstance(ids, list) or not ids or len(ids) > 500):
            raise ValueError("Supply ids (1–500) or all:true")
        with self.connect() as db:
            if args.get("all") is True:
                db.execute("UPDATE feed SET read=1")
            else:
                db.executemany("UPDATE feed SET read=1 WHERE cursor=?", [(cursor_value(i),) for i in ids])
        return self.feed(after=args.get("after"), epoch=str(args.get("epoch") or ""))

    def wait(self, args):
        seconds = args.get("timeoutSeconds", 1800)
        states, kind = args.get("states", list(STATES)), args.get("kind")
        if type(seconds) not in {int, float} or not math.isfinite(seconds) or not 0 <= seconds <= 1800:
            raise ValueError("timeoutSeconds must be 0–1800")
        if not isinstance(states, list) or not states or any(s not in STATES for s in states) or kind is not None and kind not in KINDS:
            raise ValueError("Use known attention kinds and states")
        cursor = cursor_value(args["sinceCursor"]) if "sinceCursor" in args else int(self.feed(limit=500)["cursor"])
        deadline = time.monotonic() + seconds
        with self.bus.changed:
            while True:
                page = self.feed(cursor)
                for event in page["events"]:
                    cursor = int(event["id"])
                    if event["state"] in states and (not kind or event["kind"] == kind) and (not args.get("ref") or event["ref"] == args["ref"]):
                        return {"ok": True, "event": event, "summary": event["body"], "cursor": str(cursor), "timedOut": False}
                cursor = int(page["cursor"])
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"ok": True, "event": None, "summary": "No matching attention event before the timeout.", "cursor": str(cursor), "timedOut": True}
                # Same-process signals wake immediately; bounded recheck also sees other worker processes' commits.
                self.bus.changed.wait(min(remaining, .5))

    def kick(self):
        if self.delivery_lock.acquire(blocking=False):
            threading.Thread(target=self._drain, name="neyvia-attention-delivery", daemon=True).start()

    # Each step of the delivery is one use of the file, so damage that shows between two of them sends nothing twice.
    @once_more(lambda self: self.path)
    def _next_delivery(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM deliveries WHERE status='pending' OR (status='sending' AND lease<?) ORDER BY CAST(id AS INTEGER) LIMIT 1", (time.time(),)).fetchone()
            if row is not None:
                db.execute("UPDATE deliveries SET status='sending',lease=? WHERE id=?", (time.time() + 180, row["id"]))
                return row, None
            return None, db.execute("SELECT MIN(lease) FROM deliveries WHERE status='sending'").fetchone()[0]

    @once_more(lambda self, *_: self.path)
    def _delivered(self, identity, error, outcome):
        with self.connect() as db:
            db.execute("UPDATE deliveries SET status=?,error=?,outcome=? WHERE id=?",
                       ("error" if error else outcome["status"], error or outcome.get("reason", ""), json.dumps(outcome), identity))
            db.execute("DELETE FROM deliveries WHERE status NOT IN ('pending','sending') AND id NOT IN (SELECT id FROM deliveries ORDER BY CAST(id AS INTEGER) DESC LIMIT 500)")

    @once_more(lambda self: self.path)
    def _delivery_waits(self):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM deliveries WHERE status='pending' LIMIT 1").fetchone()

    @once_more(lambda self, _: self.path)
    def _still_open(self, cursor):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM feed WHERE cursor=?", (cursor,)).fetchone()
        return row is not None and not json.loads(row[0]).get("resolvedAt")

    def _drain(self):
        try:
            self.recover_questions()
            while True:
                row, left = self._next_delivery()
                if row is None:
                    if left:  # a restart ended this one half way: look again when its time is up, not at the next notice
                        again = threading.Timer(max(0, left - time.time()) + .1, self.kick)
                        again.daemon = True
                        again.start()
                    break
                error, outcome = "", {}
                try:
                    outcome = self.deliver(json.loads(row["payload"])) or {"status": "skipped", "reason": ""}
                except Exception as exc:
                    error = plain(exc, 500)
                    from .delivery_receipt import record_delivery_receipt
                    record_delivery_receipt(self.bus.root, mission_id=row["id"], channel="attention", destination="",
                                            event_kind="attention.raised", event_message="Notification delivery failed", status="error", error_message=error)
                self._delivered(row["id"], error, outcome)
                if outcome.get("channels") or error:
                    self.bus.emit("attention.delivery", {"id": row["id"]})
        finally:
            self.delivery_lock.release()
            # Close the enqueue-versus-worker-exit race without a polling timer.
            if self._delivery_waits():
                self.kick()

    def deliver(self, event):
        from .delivery_receipt import send_web_push_delivery_receipts, send_ntfy_delivery_receipt
        from .models import MissionEvent
        settings = preferences(self.bus.get("settings", {}).get("notifications"))
        if event.get("resolvedAt"):
            return {"status": "skipped", "reason": "resolved"}
        # An outstanding choice, a concrete result, a failure or an owner question reaches the phone.
        # Turn endings and routine progress stay in the bell, and so do older rows saved without the field.
        choice = event["state"] == "needs_you" and bool(event.get("actionable"))
        if not choice and event.get("interrupt") is not True:
            return {"status": "skipped", "reason": "progress_in_bell"}
        if not self._still_open(event["id"]):
            return {"status": "skipped", "reason": "resolved"}
        if not settings["kinds"][event["kind"]][event["state"]]:
            return {"status": "skipped", "reason": "kind_disabled"}
        receipts = []
        if settings["webPush"]:
            extra = {}
            if choice:
                from .notification_questions import reply_actions
                extra = {"notification_data": {"reply": event.get("reply")}, "notification_actions": reply_actions(event.get("reply"))}
            receipts.extend(send_web_push_delivery_receipts(root=self.bus.root, mission_id=event["ref"], title=event["title"], body=event["body"],
                                                           target_url=event["href"], event_kind="attention.raised", idempotency_key="attention:" + event["id"], **extra))
        if settings["ntfyTopic"]:
            receipts.append(send_ntfy_delivery_receipt(MissionEvent(mission_id=event["ref"], kind="attention.raised", message=event["body"], metadata={"title": event["title"]}),
                                                       root=self.bus.root, topic=settings["ntfyTopic"], server_url=settings["ntfyServer"], title=event["title"], click_url=event["href"]))
        accepted = sum(r.status == "delivered" for r in receipts)
        errors = sum(r.status == "error" for r in receipts)
        reason = next((r.error_message for r in receipts if r.error_message), "channels_disabled" if not receipts else "")
        if settings["webPush"]:
            self.phone_setup(needed=not accepted, reason=reason)
        # A push-service acceptance is the furthest observable transport result; it is not proof the phone displayed it.
        return {"status": "partial" if accepted and errors else "sent" if accepted else "error" if errors else "skipped",
                "accepted": accepted, "reason": reason,
                "channels": [{"channel": r.channel, "status": r.status, "reason": r.error_message} for r in receipts]}


def cursor_value(value):
    if isinstance(value, bool) or not str(value).isdigit():
        raise ValueError("Attention cursor must be a nonnegative integer")
    return int(value)


_lock = threading.Lock()
_notifiers = {}


def notifier(root):
    return _notifier_for_bus(bus_for(Path(root)))


def _notifier_for_bus(bus):
    """Use an already resolved owner bus without traversing its path again."""
    with _lock:
        if bus.root not in _notifiers:
            from .state_recovery import open_or_replace
            _notifiers[bus.root] = open_or_replace(
                bus.root / ".neyvia" / "attention.sqlite3", lambda: Attention(bus),
                "The list of notices was damaged. What could still be read is kept; some older notices may be missing.",
                fill=_whole_notices, after=lambda: bus.root in _notifiers and _notifiers[bus.root].make_tables())
        return _notifiers[bus.root]


def raise_attention(root, kind, ref, state, title, detail="", href=None, *, transition=None, phase=None, **request):
    return notifier(root).raise_event(kind, ref, state, title, detail, href, transition=transition, phase=phase, **request)


def request_attention(root, session_id, pending, *, run_id="", title="Agent needs your answer", kind="run", href=None):
    request_id = str(pending.get("requestId") or "")
    if not request_id:
        return None
    from .notification_questions import question_reply
    reply = question_reply(session_id, pending, run_id)
    questions = pending.get("questions") or []
    asked = next((q.get("question") for q in questions if q.get("question")), None)
    detail = asked or _what_runs(pending) or pending.get("detail") or "Approve this action?"
    ref = "question:" + request_id if request_id.startswith("q-") else "request:" + (run_id or session_id) + ":" + request_id
    return raise_attention(root, kind, ref, "needs_you", title, detail,
                           href or route(kind, chatSessionId=session_id, runId=run_id, requestId=request_id),
                           transition=request_id, request_id=request_id, session_id=session_id, run_id=run_id, reply=reply, exact=not asked)


MORE = "This is only the beginning of the command. Open Neyvia to read all of it."


def _what_runs(pending):
    """An approval's heading. It holds one line of the command: when there is more, the bell and the phone say so."""
    title, command = str(pending.get("title") or ""), " ".join(str(pending.get("command") or "").split())
    if not title.startswith("Run ") or not command or command in " ".join(title.split()):
        return title
    from .owner_update_text import clip
    return clip(title, 160) + " " + MORE


def question_attention(root, question):
    """All native/MCP/browser-policy questions enter the same durable outbox."""
    from .connected_sessions.neyvia import NeyviaAdapter, pending_request_for
    recorded_session = question["sessionId"]
    session = recorded_session if recorded_session.startswith("external:") else question.get("conversationId") or recorded_session
    if not session.startswith("external:"):
        session = NeyviaAdapter._sid(session.removeprefix("neyvia:"))
    return request_attention(root, session, pending_request_for(question))


def cua_attention(root, session):
    """Native computer-use approvals share the inbox, not a second toast route."""
    pending = {row["id"]: row for row in session.get("approvals", [])}
    previous = session.get("_attentionRequests", set())
    # Most session changes are routine input. No inbox event is due when the
    # same IDs are pending, so avoid resolving this machine's chat identity.
    if previous == pending.keys():
        return
    owner = notifier(root)
    for identity in previous - pending.keys():
        owner.resolve(request_id=identity, run_id="cua:" + session["id"])
    chat = (session.get("owner") or {}).get("chatId") or ""
    if chat in {"native", "obscura"}:
        chat = ""
    app = {"claude": "claude-code"}.get((session.get("owner") or {}).get("app"), (session.get("owner") or {}).get("app"))
    if chat and not chat.startswith("external:") and app:
        # The CUA owner keeps the short chat id; the chat screen opens only the full one (19 Nov: "This chat couldn't
        # be opened. That is not a connected session id."). Same conversion as question_attention.
        try:
            from .connected_sessions.registry import APPS, make_session_id
            from .external_chat_inventory import _host
            if app in APPS:
                chat = make_session_id(app, _host()["deviceId"], chat)
        except (ImportError, OSError, KeyError, ValueError):
            pass
    for identity in pending.keys() - previous:
        request_attention(root, chat, {"requestId": identity, "title": pending[identity]["summary"]},
                          run_id="cua:" + session["id"], title="Computer access requested",
                          href=route("run", chatSessionId=chat, cuaSessionId=session["id"], requestId=identity))
    session["_attentionRequests"] = set(pending)


def run_event(root, event, broker=None):
    """Provider-independent choice boundary, including quiet and background workers."""
    if event.get("type") != "run.state":
        return None
    pending = event.get("pendingRequest") or {}
    if pending.get("requestId") and event.get("state") in {"waiting_input", "waiting_approval"}:
        _record_question(root, event, pending, broker)
        summary = broker.find_summary(event["sessionId"], refresh=False) if broker is not None and event.get("sessionId") else None
        named = {"title": summary.title} if getattr(summary, "title", "") else {}  # the bell says which chat asks
        raised = request_attention(root, event.get("sessionId") or "", pending, run_id=event["runId"], **named)
        notifier(root).asks_now(event["runId"], str(pending["requestId"]))
        return raised
    if event.get("state") in {"completed", "failed", "interrupted", "cancelled"}:
        notifier(root).resolve(run_id=event["runId"])
        if broker is not None:
            from .agents_message import run_ended
            run_ended(broker, root, event["runId"])
    if not normalized(event.get("state")) or event.get("state") in {"waiting_input", "waiting_approval"}:
        return None
    # Turn endings stay in the bell; concrete results, failures and questions interrupt. Runs started
    # through the API (quiet) only report a concrete result, a failure or a question.
    event = {**event, "endedAt": now()}
    if broker is None:
        if event.get("quiet") and normalized(event.get("state")) == "done":
            return None  # no transcript evidence of a result
        return _raise_run(root, event, "Agent run", "")
    threading.Thread(target=_describe_run, args=(root, event, broker), name="neyvia-run-attention", daemon=True).start()
    return None


def _record_question(root, event, pending, broker):
    """A chat that stopped to ask Paul is one 'needs you' row in Recent and the come-back brief."""
    try:
        from .plain_reports import plain_words, record_turn
        questions = pending.get("questions") or []
        asked = next((q.get("question") for q in questions if q.get("question")), None) or pending.get("title") or "Approve this action?"
        summary_row = broker.find_summary(event.get("sessionId") or "", refresh=False) if broker and event.get("sessionId") else None
        line = plain_words("Asks you: " + " ".join(str(asked).split()))[:300]
        record_turn(root, session_id=str(event.get("sessionId") or ""), run_id=str(event.get("runId") or "") + ":ask",
                    title=getattr(summary_row, "title", "") or "Untitled chat", project=getattr(summary_row, "project", "") or "",
                    state="needs_you", summary={"text": line, "lines": [], "outcome": "needs_you"})
    except Exception:  # noqa: BLE001 - the question still reaches Paul through the bell
        log.exception("could not record the question for run %s", event.get("runId"))


def _raise_run(root, event, title, reply, *, project=None, cwd=None, report=None):
    pending = event.get("pendingRequest") or {}
    state = normalized(event.get("state"))
    if report and report.get("sentBack"):
        # The agent's own question went back to it (plain_reports.triage_question): a quiet bell line, never "Needs you".
        return raise_attention(root, "run", "run:" + event["runId"], "done", title,
                               "Asked something it can decide itself, so Neyvia sent the question back to it",
                               route("run", chatSessionId=event.get("sessionId") or "", runId=event["runId"]),
                               project=project, cwd=cwd, interrupt=False, report=report["summary"])
    if state == "needs_you" and pending.get("requestId"):
        return request_attention(root, event.get("sessionId") or "", pending, run_id=event["runId"], title=title)
    if report and report.get("state") == "needs_you" and state == "done" and not pending.get("requestId"):
        # The turn ended on a question only Paul can answer (plain_reports.triage_question): it needs him.
        state = "needs_you"
        event = {**event, "state": "waiting_input"}
    detail = (event.get("error") or "Stopped before it finished") if state == "failed" else (pending.get("title") or "It is waiting for your answer") if state == "needs_you" else (reply or "the response is ready")
    if report and report.get("question") and state == "needs_you" and not pending.get("requestId"):
        detail = "Needs you: " + report["question"]
    result = quiet_result(reply) if state == "done" else None
    if result:
        state = result[0]
        detail = reply
    quiet = event.get("quiet") and (result or state != "done")
    # A quiet run shares job:run:<id> with its overseer's saved handback, so the two paths raise one notice.
    return raise_attention(root, "job" if quiet else "run", ("job:run:" if quiet else "run:") + event["runId"], state, title, detail,
                           route("run", chatSessionId=event.get("sessionId") or "", runId=event["runId"]),
                           phase="run-result" if quiet else None, project=project, cwd=cwd,
                           interrupt=False if event.get("recovered") else None,
                           report=(report or {}).get("summary"))


def quiet_result(reply):
    """A reply's concrete result ("done"), failure or owner question, or None for ordinary progress."""
    from .owner_update_text import outcome, required_action
    action = required_action(reply)
    if action:
        return "needs_you", action
    category, sentence = outcome(reply)
    return None if category == "progress" else (category if category in {"needs_you", "failed"} else "done", sentence)


def _describe_run(root, event, broker):
    session_id = str(event.get("sessionId") or "")
    try:
        summary = broker.find_summary(session_id, refresh=False) if session_id else None
        if summary is None and session_id:
            # A chat started moments ago is not in the cached list yet: ask once more (this runs off the request path).
            try:
                summary = broker.find_summary(session_id, refresh=True)
            except Exception:  # noqa: BLE001 - an unknown chat keeps the old behaviour below
                summary = None
        if summary is None and session_id and normalized(event.get("state")):
            # Still unknown: no notice as before, but its turn still lands in Recent and the come-back brief.
            from types import SimpleNamespace
            saved = {}
            try:  # the run event carries no task text; the run store has the task and its folder
                saved = broker.store.load(str(event.get("runId") or "")) or {}
            except Exception:  # noqa: BLE001 - a stand-in broker or a missing run: the event's own fields are used
                saved = {}
            task = str(event.get("taskText") or saved.get("taskText") or "").strip().splitlines()
            folder = str(event.get("workspaceRoot") or saved.get("workspaceRoot") or "")
            stand_in = SimpleNamespace(title=(task[0][:140] if task else "") or "Untitled chat",
                                       project=Path(folder).name if folder else "", cwd=folder)
            try:
                from .plain_reports import on_turn_end
                on_turn_end(root, broker, event, stand_in, str(event.get("resultText") or ""))
            except Exception:  # noqa: BLE001 - a summary is never worth breaking the run
                log.exception("could not write the plain summary for run %s", event.get("runId"))
            return
        if summary is None or getattr(summary, "archived", False) or getattr(summary, "background", False) and not event.get("quiet"):
            return
        reply = str(event.get("resultText") or "")
        if normalized(event.get("state")) == "done" and not reply:
            for item in reversed(broker.read(session_id, limit=40).get("items") or []):
                text = str((item.get("data") or {}).get("text") or "").strip() if item.get("kind") == "assistant" else ""
                if text:
                    if event.get("startedAt"):
                        # Do not turn an older successful reply into this run's result.
                        try:
                            if _stamp(item["at"]) < _stamp(event["startedAt"]):
                                break
                            if _stamp(item["at"]) > _stamp(event["endedAt"]):
                                continue
                        except (KeyError, TypeError, ValueError):
                            break
                    reply = text
                    break
        # One plain summary per turn (plain_reports): stored for Recent and the come-back brief, carried by the notice.
        # Recorded first: an explicit update that replaces the automatic notice (the Claude Code mod's own turn notice)
        # must not leave the turn out of Recent and the brief.
        report = None
        try:
            from .plain_reports import on_turn_end, readable
            report = on_turn_end(root, broker, event, summary, reply)
            reply = readable(reply)  # a backticked file name stays in the notice's sentences
        except Exception:  # noqa: BLE001 - the notice still goes out without a summary
            log.exception("could not write the plain summary for run %s", event.get("runId"))
        if event.get("quiet") and event.get("startedAt"):
            # A completed turn can still contain an owner question.
            result = quiet_result(reply) if normalized(event["state"]) == "done" else None
            state = result[0] if result else normalized(event["state"])
            if report and report.get("state") == "needs_you":
                state = "needs_you"  # a "done" turn notice never hides the question that reaches Paul
            from urllib.parse import parse_qs, urlparse
            # An explicit neyvia.attention.raise about this chat during the run replaces its automatic notice.
            # Search the run's window directly so old bell history cannot hide that update.
            with notifier(root).connect() as db:
                updates = db.execute("""SELECT payload FROM feed
                    WHERE json_extract(payload, '$.phase') = 'owner-update'
                      AND json_extract(payload, '$.state') = ?
                      AND julianday(json_extract(payload, '$.at')) BETWEEN julianday(?) AND julianday(?)""",
                    (state, event["startedAt"], event["endedAt"])).fetchall()
            for update in updates:
                notice = json.loads(update["payload"])
                # The Claude Code mod names the chat by its raw id (2c0f78db-...), Neyvia by external:claude-code:<pc>:<id>.
                chat = (parse_qs(urlparse(notice["href"]).query).get("chat") or [""])[0]
                if chat and (chat == session_id or session_id.endswith(":" + chat)):
                    return
        _raise_run(root, event, summary.title or "Untitled chat", reply, project=summary.project, cwd=summary.cwd, report=report)
    except Exception:  # noqa: BLE001 - a notice must never break the run it describes
        log.exception("could not raise the notice for run %s", event.get("runId"))


def settle_task(service, identity):
    """The person dealt with this task themselves: an open question about it is answered, and nothing new is said."""
    notifier(service.root).resolve(ref="task:" + identity)


def task_event(service, task):
    """Task updates already follow the committed board transition, including mission tasks."""
    from .nightshift import person_stopped
    state = normalized(task["status"])
    if state is None:
        return
    by_person = person_stopped(task) or (task.get("evidence") or {}).get("ownerAccepted") is True
    said = task.get("reason") or ("Finished, and its check passed." if state == "done" else "")
    if task["status"] == "needs_review" and not task.get("completionEvidence"):
        # It ran to its end and nobody set a check: good news, unless another task cannot start before the person looks.
        after = [other for other in service.tasks("status='waiting' AND armed") if task["id"] in other["needs"]]
        if after:
            said = f"Finished. “{after[0]['title']}” starts when you mark this one done."
        elif not task.get("missionId"):  # a team says it once, when the whole team is ready
            state = "done"
    if task["status"] == "blocked" and task.get("runId"):
        try:
            run = service.broker.get_run(task["runId"])
        except Exception as exc:
            if getattr(exc, "code", None) != "run_not_found":
                raise
            run = {"state": "interrupted"}
        if run["state"] in {"failed", "interrupted"}:
            state = "failed"
    mission = task.get("missionId")
    kind = "mission" if mission else "nightshift"
    if by_person:
        settle_task(service, task["id"])
    else:
        raise_attention(service.root, kind, "task:" + task["id"], state, task.get("title") or "Task", said,
                        route(kind, missionId=mission or "", taskId=task["id"]),
                        transition=json.dumps([task.get("runId"), task.get("updatedAt"), task["status"]]), phase="task-completion" if state == "done" else None)
    if mission:
        from .neyvia_missions import records, acceptance
        record = next((r for r in records(service) if r["id"] == mission), None)
        if record:
            from .nightshift_board import OF_MISSION
            tasks = service.tasks(OF_MISSION, (mission,))
            accepted, verification = acceptance(service, record, tasks)
            final = ("done" if accepted == "accepted" else
                     "needs_you" if accepted in {"needs_owner", "evidence_ready_for_review"} else state if state != "done" and not by_person else None)
            if final:
                detail = ("All task evidence is ready for your review; mission acceptance is pending" if accepted == "evidence_ready_for_review" else
                          "The verifier accepted the result" if accepted == "accepted" else (verification or {}).get("reason"))
                raise_attention(service.root, "mission", "mission:" + mission, final, record["goal"], detail or task.get("reason"),
                                route("mission", missionId=mission), phase=accepted,
                                transition=None)


def call(service, name, args):
    # Owner updates land where the owner's bell lives, also from a connected chat's gateway.
    bus = service.owner_bus() if name == "attention.raise" and hasattr(service, "owner_bus") else service.bus
    owner = _notifier_for_bus(bus)
    if name == "attention.raise":
        source, identity = args.get("source"), args.get("id")
        if not isinstance(source, str) or not re.fullmatch(SOURCE_ID, source) or not isinstance(identity, str) or not re.fullmatch(UPDATE_ID, identity):
            raise ValueError("Use a short stable source and id containing letters, numbers, dots, underscores or hyphens")
        for key, limit in (("title", 120), ("detail", 280)):
            if not isinstance(args.get(key), str) or not args[key].strip() or len(args[key]) > limit:
                raise ValueError(f"{key} must be nonempty and at most {limit} characters")
        if args.get("state") not in STATES:
            raise ValueError("Use done, needs_you or failed")
        chat = args.get("chatSessionId", "")
        if not isinstance(chat, str) or len(chat) > 300:
            raise ValueError("chatSessionId must be a short string")
        event = owner.raise_event("job", f"job:{source}:{identity}", args["state"], args["title"], args["detail"],
                                  route("job", chatSessionId=chat), rate_source=source, phase="owner-update")
        if event and event.get("rateLimited"):
            return {"ok": False, "status": "rate_limited", **event}
        return {"ok": True, "status": "raised" if event else "duplicate", "event": event}
    if name == "attention.wait":
        return owner.wait(args)
    return {"ok": True, **owner.feed(args.get("since", 0), args.get("limit", 500))}
