"""Display attribution for admitted messages, independent of provider role.

Overseer still sends a user-role provider message. This receipt identifies who
supplied it; it grants no permissions. Read decoration never creates a database.
Only the broker's successful admission/event path writes attribution receipts.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
import re
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from ..kept_databases import database
from ..state_recovery import CannotRepair, database_address, lost_of, once_more, shows_damage, use_wal

log = logging.getLogger(__name__)
RECEIPTS_LOST = "The record of who sent each message was damaged. What could still be read is kept, and your chats are complete."


@dataclass(frozen=True)
class Sender:
    """Server-owned provenance. Never constructed from a message's options."""
    author: str
    identity: str
    channel: str
    name: str = ""

    def __post_init__(self):
        if self.author not in {"person", "overseer", "agent", "neyvia"} or not self.identity or not self.channel:
            raise ValueError("A sender needs an author, identity and channel.")


_SENDER = ContextVar("connected_message_sender", default=None)
# Who wrote the message of the turn a thread runs for a connected chat, for what the turn learns from it. It names no
# sender: what the turn's own agent starts is the agent's.
TURN_AUTHOR = ContextVar("connected_turn_author", default="person")
# What they wrote of it, without the notes Neyvia puts around it. "": a message of Neyvia's own in this turn, such as the one
# that goes on after a busy model; None: nobody said, so it is read from the message.
TURN_WORDS = ContextVar("connected_turn_words", default=None)


def person(identity="local-desktop", channel="app"):
    return Sender("person", identity or "local-desktop", channel)


def automation(channel, identity=None):
    # The unscoped service channel survives a host restart; a process id does not.
    return Sender("overseer", str(identity or f"{channel}:service"), channel)


def display_name(sender=None):
    sender = current_sender(sender)
    if sender.author == "agent" and sender.name:
        return sender.name
    return {"person": "You", "overseer": "Overseer", "neyvia": "Neyvia", "agent": "Agent"}[sender.author]


def http_sender(headers, account, command=None, payload=None):
    """Display provenance only; authentication and owner checks remain unchanged.

    A browser request carries Origin or Sec-Fetch-Site; a script calling the HTTP
    API does not, so its messages show as Overseer rather than as the person.
    Payload fields never choose the sender."""
    payload = payload if isinstance(payload, dict) else {}
    if (command == "connected_session_send_command" and str(payload.get("requestId") or "").startswith("apply-resume-")
            and is_resume_note(payload.get("message"))):
        return Sender("neyvia", "apply-update", "service")
    # No request headers at all is an in-process call, treated like the API's own _quiet flag (not scripted).
    if headers is not None and not (headers.get("Origin") or headers.get("Sec-Fetch-Site")):
        return automation("api")
    return person(account, "session")


def is_resume_note(text):
    # Exact host template prefix, also used to repair old display receipts without
    # rewriting history. This classification is never used for permissions.
    return bool(re.match(r"^Neyvia restarted its service at \d{2}:\d{2} to apply an update \(release [\w.-]+\)\. That ended your turn mid-step;", str(text or "")))


def current_sender(sender=None):
    if sender is not None and not isinstance(sender, Sender):
        raise TypeError("Sender must be supplied by the server, not message options.")
    return sender or _SENDER.get() or person()


@contextmanager
def sender_scope(sender, *, replace=True):
    token = _SENDER.set(current_sender(sender) if replace or _SENDER.get() is None else _SENDER.get())
    try:
        yield
    finally:
        _SENDER.reset(token)


def _hash(text):
    from ..memory_recall import visible_chat_text
    return hashlib.sha256(str(visible_chat_text(text) or "").strip().encode()).hexdigest()


def _path(root):
    return Path(root) / ".agent_control" / "connected_message_authors.sqlite3"


def _unrecorded(root):
    return _path(root).with_suffix(".incomplete")


def _incomplete(db, root):
    """Whether a receipt may be missing, because damage took it or because a message was sent that could not be recorded."""
    return _unrecorded(root).exists() or db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='incomplete'").fetchone() is not None


def _labels_only(use):
    """Put above each use of the receipts. Damage is put right and the use done again; when that does not help, the chat
    goes on without the label: this store never decides whether a message is sent or shown."""
    again = once_more(lambda root, *args, **kwargs: _path(root))(use)

    @wraps(use)
    def used(root, *args, **kwargs):
        try:
            return again(root, *args, **kwargs)
        except sqlite3.DatabaseError as error:
            if not shows_damage(error) and not isinstance(error, CannotRepair):
                raise
            log.warning("who sent a message is not known here: %s", error)
            if use.__name__ == "admit":  # said beside the file, which does not take it: see _incomplete
                _unrecorded(root).touch()
            # Nobody can say now that the person wrote a text, so none counts as theirs.
            return {"decorate": lambda session_id=None, items=(), **_: items, "from_person": lambda *_, **__: []}.get(
                use.__name__, lambda *_, **__: None)(*args, **kwargs)
    return used


def note_lost(damaged, fresh):
    """For the repair of a damaged file (state_recovery): the receipt of a message another agent sent may be among the lost
    ones, so ``from_person`` must be able to tell."""
    if lost_of(damaged, ("authors",)):
        with closing(sqlite3.connect(fresh)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS incomplete (at REAL NOT NULL)")
            db.execute("INSERT INTO incomplete VALUES (?)", (time.time(),))


def hold_receipts(root):
    """Keep the WAL open for a broker's lifetime, without holding a transaction.

    Short receipt connections can then close promptly without forcing the last
    connection's checkpoint onto every steer. FULL durable commits still apply.
    """
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    try:
        use_wal(db)
        db.execute("PRAGMA schema_version").fetchall()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='authors'").fetchone():
            db.execute("SELECT max(rowid) FROM authors").fetchone()
        return db
    except BaseException:
        db.close()
        raise


def _make_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS authors (receipt TEXT PRIMARY KEY, run_id TEXT, session_id TEXT, text_hash TEXT, author TEXT, sent REAL, item_id TEXT)")
    columns = {row[1] for row in db.execute("PRAGMA table_info(authors)")}
    for column in ("sender_identity", "sender_channel", "sender_name", "reading"):
        if column not in columns:
            db.execute(f"ALTER TABLE authors ADD COLUMN {column} TEXT")
    if "delivered" not in columns:
        db.execute("ALTER TABLE authors ADD COLUMN delivered REAL")
    db.execute("CREATE INDEX IF NOT EXISTS authors_session_item ON authors(session_id, item_id)")
    db.execute("CREATE INDEX IF NOT EXISTS authors_run_text ON authors(run_id, text_hash)")


def make_table(root):
    """After a repair: the first page may have taken the table with it."""
    with closing(sqlite3.connect(_path(root), timeout=10)) as db, db:
        _make_table(db)


@_labels_only
def admit(root, receipt, run_id, session_id, text, author, sender_identity="", sender_channel="", sender_name=""):
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    text_hash = _hash(text)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        # Readers decorate live transcripts while steers write their receipts.
        # WAL keeps those reads from holding up an acknowledged correction.
        use_wal(db)
        db.execute("BEGIN IMMEDIATE")
        _make_table(db)
        db.execute("INSERT OR IGNORE INTO authors (receipt, run_id, session_id, text_hash, author, sent, item_id, sender_identity, sender_channel, sender_name) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)", (receipt, run_id, session_id, text_hash, author, time.time(), sender_identity, sender_channel, sender_name))


@_labels_only
def from_person(root, texts, session_id=None, *, sure=False):
    """The texts no receipt says another chat, a script or Neyvia sent (into ``session_id``, when given); without a receipt
    the app's own record stands. ``sure``, for what a text may allow: once damage took receipts away, only a text with a
    receipt that names the person counts."""
    path = _path(root)
    if not texts or not path.exists():
        return list(texts)
    with closing(sqlite3.connect(database_address(path), uri=True, timeout=2)) as db:
        try:
            others = {row[0] for row in db.execute("SELECT text_hash FROM authors WHERE author != 'person' AND (? IS NULL OR session_id = ?)",
                                                   (session_id, session_id))}
            known = None
            if sure and _incomplete(db, root):
                known = {row[0] for row in db.execute("SELECT text_hash FROM authors WHERE author='person'")}
        except sqlite3.OperationalError as error:
            if shows_damage(error):
                raise
            if sure and _incomplete(db, root):
                return []
            return list(texts)  # the first admission has created the file, not yet its table
    return [text for text in texts if _hash(text) not in others and (known is None or _hash(text) in known)]


def _apply(item, row):
    data = item.setdefault("data", {})
    data["author"] = row["author"]
    if "reading" in row.keys() and row["reading"] and row["author"] == "person":
        data["turnReading"] = row["reading"]
    if str(row["run_id"] or "").startswith("apply-resume-") and is_resume_note(data.get("text")):
        data["author"] = "neyvia"
    if "delivered" in row.keys() and row["delivered"] is not None:
        data["steered"] = True
        data["deliveredAt"] = datetime.fromtimestamp(row["delivered"], timezone.utc).isoformat()
    if "sender_identity" in row.keys() and row["sender_identity"]:
        data["sender"] = {"identity": row["sender_identity"], "channel": row["sender_channel"]}
        if "sender_name" in row.keys() and row["sender_name"]:
            data["sender"]["name"] = row["sender_name"]


@_labels_only
def confirm_steer(root, receipt, at):
    """Persist the provider acknowledgement, independently of transcript arrival."""
    with closing(sqlite3.connect(_path(root), timeout=10)) as db, db:
        db.execute("UPDATE authors SET delivered=? WHERE receipt=?", (at, receipt))


@_labels_only
def discard(root, receipt, *, pending_only=False):
    path = _path(root)
    if path.exists():
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.execute("DELETE FROM authors WHERE receipt=?" + (" AND item_id IS NULL" if pending_only else ""), (receipt,))


@_labels_only
def bind_event(root, run_id, session_id, item, *, reading=None):
    path = _path(root)
    if item.get("kind") != "user" or not path.exists() or not session_id:
        return
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='authors'").fetchone() is None:
            return  # no message was ever sent from here (the app started this turn by itself), so none has an author to add
        existing = db.execute("SELECT * FROM authors WHERE session_id=? AND item_id=? AND text_hash=?", (session_id, item.get("id"), _hash(item.get("data", {}).get("text")))).fetchone()
        row = existing or db.execute("SELECT * FROM authors WHERE run_id=? AND text_hash=? AND item_id IS NULL ORDER BY sent LIMIT 1", (run_id, _hash(item.get("data", {}).get("text")))).fetchone()
        if row:
            if not existing:
                db.execute("UPDATE authors SET session_id=?, item_id=? WHERE receipt=?", (session_id, item.get("id"), row["receipt"]))
                # Bind only the original, exactly matched, person-authored send.
                # A steer, retry or a helper in the same run must never inherit it.
                if (reading and row["author"] == "person" and row["receipt"] == run_id
                        and "reading" in row.keys()):
                    db.execute("UPDATE authors SET reading=? WHERE receipt=?", (reading, row["receipt"]))
                    row = dict(row, reading=reading)
            _apply(item, row)


@_labels_only
def decorate(root, session_id, items, *, runs=None):
    path = _path(root)
    if not path.exists():
        return items
    # mode=ro is intentional: opening a real chat must never write attribution.
    with database(path, lambda **options: sqlite3.connect(database_address(path), uri=True, timeout=10, **options),
                  kind="read-only") as db:
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute("SELECT * FROM authors WHERE session_id=? ORDER BY sent", (session_id,)).fetchall()
        except sqlite3.OperationalError as exc:
            # The first admission creates the file before its schema commits.
            # Until then there are no receipts to add to provider attribution.
            if str(exc) != "no such table: authors":
                raise
            return items
    bound = {row["item_id"]: row for row in rows if row["item_id"]}
    observed = []
    legacy = []
    for item in items:
        if item.get("kind") == "user" and item.get("at"):
            try:
                observed.append((item.get("id"), _hash(item.get("data", {}).get("text")), datetime.fromisoformat(item["at"].replace("Z", "+00:00")).timestamp()))
            except (TypeError, ValueError):
                pass
    for item in items:
        if item.get("kind") != "user":
            continue
        row = bound.get(item.get("id"))
        if row and row["text_hash"] != _hash(item.get("data", {}).get("text")):
            row = None  # provider reused an item id; never reattribute different text
        if row is None and item.get("at"):
            try:
                at = datetime.fromisoformat(item["at"].replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                continue
            # Claude's queued steer can receive a different id when the stream is flushed to disk.
            # Recover its admitted automation attribution from exact text and a two-second timestamp match;
            # ordinary authored messages retain the existing unbound-receipt/ambiguity rules.
            candidates = [r for r in rows if r["text_hash"] == _hash(item.get("data", {}).get("text"))
                          and -2 <= at - r["sent"] <= 120
                          and (not r["item_id"] or (item.get("data", {}).get("queued")
                               and r["author"] != "person" and abs(at - r["sent"]) <= 2))]
            # Missing/ambiguous evidence is left as the provider reported it.
            if len(candidates) == 1 and sum(text_hash == candidates[0]["text_hash"] and -2 <= stamp - candidates[0]["sent"] <= 120 for _, text_hash, stamp in observed) == 1:
                row = candidates[0]
        if row:
            _apply(item, row)
            # Old script starts were recorded as the person; a quiet (scripted) run was not typed by them.
            if (runs and row["author"] == "person" and row["receipt"] == row["run_id"]
                    and "sender_channel" in row.keys() and row["sender_channel"] == "session"):
                legacy.append((item, row["run_id"]))
    if legacy:
        quiet_runs = runs([run_id for _, run_id in legacy])
        for item, run_id in legacy:
            if run_id in quiet_runs and item["data"]["author"] != "neyvia":
                item["data"]["author"] = "overseer"
    return items
