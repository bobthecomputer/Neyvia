"""Count delivered facts that later appear in actions; no model judgement.

Only name/number/identifier anchors are stored, never whole source documents.
Matches show literal reuse, not semantic understanding or causal attribution.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import unquote

from .state_recovery import in_order

_TURN = ContextVar("information_turn", default=None)
_FAILURES = {}


def _failed(root, operation, exc):
    key = str(root)
    reason = operation + ": " + type(exc).__name__ + ": " + str(exc)[:200]
    if _FAILURES.get(key) != reason:
        logging.getLogger(__name__).warning("info-used unavailable: %s", reason)
    _FAILURES[key] = reason


def _measurement(default=None):
    """A failed counter never turns a completed tool action into a failed one."""
    def decorate(function):
        @wraps(function)
        def call(root, *args, **kwargs):
            try:
                return function(root, *args, **kwargs)
            except (OSError, sqlite3.Error, UnicodeError) as exc:
                _failed(root, function.__name__, exc)
                return default
        return call
    return decorate
_SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, session TEXT, at REAL, previous REAL);
CREATE INDEX IF NOT EXISTS turns_session_at ON turns(session, at);
CREATE TABLE IF NOT EXISTS aliases (name TEXT PRIMARY KEY, turn TEXT);
CREATE TABLE IF NOT EXISTS facts (turn TEXT, source TEXT, id TEXT, anchors TEXT, handed REAL, used REAL, via TEXT,
 PRIMARY KEY(turn,source,id));
CREATE TABLE IF NOT EXISTS seen (turn TEXT, id TEXT, PRIMARY KEY(turn,id));
CREATE TABLE IF NOT EXISTS maintenance (name TEXT PRIMARY KEY, through_id INTEGER NOT NULL);
"""


def _file(root):
    from .ui_command_bus import state_root
    return state_root(Path(root)) / ".agent_control" / "information.sqlite3"


@in_order(lambda root: (_file(root), root))  # counts only: they start again
@contextmanager
def database(root):
    path = _file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    try:
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            try:
                db.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError as exc:
                if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise  # Another connection may still be using the old journal.
        db.executescript(_SCHEMA)
        with db:
            yield db
    finally:
        db.close()


@_measurement("unknown")
def start_turn(root, session, turn, at=None):
    at = time.time() if at is None else at
    from .ui_command_bus import state_root
    _TURN.set((str(state_root(Path(root))), turn))
    with database(root) as db:
        row = db.execute("SELECT previous FROM turns WHERE id=?", (turn,)).fetchone()
        if row is None:
            prior = db.execute("SELECT at FROM turns WHERE session=? ORDER BY at DESC LIMIT 1", (session,)).fetchone()
            previous = prior[0] if prior else None
            db.execute("INSERT INTO turns VALUES (?,?,?,?)", (turn, session, at, previous))
        else:
            previous = row[0]
        for key in {session, turn, unquote(str(session).rsplit(":", 1)[-1])}:
            db.execute("INSERT OR REPLACE INTO aliases VALUES (?,?)", (key, turn))
    return previous


@_measurement("")
def current(root, session=""):
    from .ui_command_bus import state_root
    bound = _TURN.get()
    if not session and bound and bound[0] == str(state_root(Path(root))):
        return bound[1]
    keys = [session, os.environ.get("NEYVIA_PROOF_CONVERSATION_ID"), os.environ.get("NEYVIA_NATIVE_TURN_ID")]
    if not any(keys):
        return ""
    with database(root) as db:
        for key in filter(None, keys):
            row = db.execute("SELECT turn FROM aliases WHERE name=? OR name=?", (key, "neyvia:" + key)).fetchone()
            if row:
                return row[0]
    return ""


def normalize(value):
    text = re.sub(r"(?<=\d)[,_](?=\d)", "", str(value)).casefold()
    return " ".join(text.split())


def anchors(text):
    """Whole names, numbers with units, and IDs; no substring-number matches."""
    strong = list(re.finditer(r"\b[A-ZÀ-Ý][\w’'-]+(?:\s+[A-ZÀ-Ý][\w’'-]+){1,4}\b|\b[\w]+(?:[_./:#-][\w]+)+\b", text))
    values = {m[0] for m in strong}
    for match in re.finditer(r"(?<![\w.])\d[\d,_.]*(?:\s*(?:%|ms|km|kg|USD|EUR|seconds?|million|billion))?(?!\w)", text):
        if not any(m.start() <= match.start() < m.end() for m in strong):
            values.add(match[0])
    return sorted({normalize(v).rstrip(".") for v in values if len(v.strip()) > 1 or v.strip().isdigit()})[:40]


def fact_lines(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key not in {"resultStamp", "receiptHash", "sha256", "contentSha256", "textSha256", "uiVisibility", "whatPersonSees", "inputSchema"}:
                yield from fact_lines(child)
    elif isinstance(value, list):
        for child in value[:100]:
            yield from fact_lines(child)
    elif isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                yield from fact_lines(json.loads(value))
                return
            except (ValueError, TypeError):
                pass
        for part in re.split(r"\n+|(?<=[.!?])\s+", value[:100000]):
            if part.startswith(("R ", "Q ", "S ", "L ", "T ", "F ", "C ", "P ", "A ", "X ", "J ")):
                continue  # CL control/handle lines are not delivered facts.
            if len(part.strip()) >= 8:
                yield part.strip()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield str(value)


@_measurement()
def hand(root, turn, source, value):
    if not root or not turn:
        return
    with database(root) as db:
        for text in fact_lines(value):
            # "replace": half an emoji in a tool's output made the live chat drop that tool's result.
            identity = hashlib.sha256(normalize(text).encode("utf-8", "replace")).hexdigest()
            db.execute("INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,NULL,NULL)",
                       (turn, source, identity, json.dumps(anchors(text)), time.time()))


@_measurement()
def consume(root, turn, value, *, via="answer"):
    if not root or not turn:
        return
    text = normalize(json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value)
    with database(root) as db:
        for source, identity, raw in db.execute("SELECT source,id,anchors FROM facts WHERE turn=? AND used IS NULL", (turn,)).fetchall():
            found = [a for a in json.loads(raw) if re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", text)]
            if found:
                db.execute("UPDATE facts SET used=?,via=?,anchors='[]' WHERE turn=? AND source=? AND id=?", (time.time(), via, turn, source, identity))


def report(root, turn=None):
    try:
        with database(root) as db:
            query = "SELECT source,count(*),sum(used IS NOT NULL) FROM facts"
            rows = db.execute(query + (" WHERE turn=?" if turn else "") + " GROUP BY source", (turn,) if turn else ()).fetchall()
    except (OSError, sqlite3.Error) as exc:
        _failed(root, "report", exc)
        rows = []
    sources = [{"source": s, "handed": n, "used": u, "share": u / n if n else None} for s, n, u in rows]
    sources.sort(key=lambda r: (r["share"], r["source"]))
    handed, used = sum(r["handed"] for r in sources), sum(r["used"] for r in sources)
    return {"metric": "info-used", "handed": handed, "used": used, "share": used / handed if handed and str(root) not in _FAILURES else None,
            "sources": sources, "failures": [_FAILURES[str(root)]] if str(root) in _FAILURES else [],
            "method": "Later whole name, number or identifier match; source-local deduplication per turn; facts lacking anchors count as handed/unused; literal reuse, not entailment"}


@_measurement()
def rendered_result(root, name, args, text, *, session_id="", stamp_line=""):
    if not root:
        return
    turn = current(root, session_id)
    if not turn:
        return
    consume(root, turn, args, via="tool.arguments")
    hand(root, turn, str(name).removeprefix("neyvia."), text)
    if stamp_line:
        hand(root, turn, "stamp:" + str(name).removeprefix("neyvia."), stamp_line)


@_measurement()
def observe_event(root, run, event):
    """Read normalized provider items before UI clipping, across all adapters."""
    item = event.get("item")
    if not isinstance(item, dict) or event.get("type") not in {"item.added", "item.updated", "item.completed", "item.upsert"}:
        return
    data, turn = item.get("data") or {}, run.data["runId"]
    kind, identity = item.get("kind"), str(item.get("id", ""))
    if kind == "tool":
        with database(root) as db:
            fresh_input = db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (turn, identity + ":input")).rowcount
        if fresh_input:
            consume(root, turn, data.get("args", data.get("input", {})), via="tool.arguments")
        if data.get("status") not in {"ok", "error", "completed", "failed"}:
            return
        key = identity + ":output"
        value, source = data.get("output", ""), str(data.get("name") or data.get("title") or "tool")
    elif kind == "assistant":
        consume(root, turn, data.get("text", ""), via="answer")
        return
    else:
        return
    with database(root) as db:
        if db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (turn, key)).rowcount == 0:
            return
    hand(root, turn, source.removeprefix("neyvia."), value)


def _compact_spent_anchors(db):
    # Once used is set, consume never matches this fact again. Keep its identity,
    # timestamps and attribution for deduplication and historical reports.
    row = db.execute("SELECT through_id FROM maintenance WHERE name='spent-anchors'").fetchone()
    after = row[0] if row else 0
    end = db.execute("SELECT max(rowid) FROM (SELECT rowid FROM facts WHERE rowid>? "
                     "ORDER BY rowid LIMIT 2048)", (after,)).fetchone()[0]
    if end is not None:
        db.execute("UPDATE facts SET anchors='[]' WHERE rowid>? AND rowid<=? "
                   "AND used IS NOT NULL AND anchors!='[]'", (after, end))
        db.execute("INSERT OR REPLACE INTO maintenance VALUES('spent-anchors',?)", (end,))


@_measurement()
def finished(root, data):
    """Use the app's already captured edit snapshots; never scan user files."""
    # A new provider chat gets its permanent id during its first turn. Bind
    # that id before the next turn, or it would incorrectly look like 'first'.
    session = data.get("sessionId")
    if session:
        with database(root) as db:
            _compact_spent_anchors(db)
            db.execute("UPDATE turns SET session=? WHERE id=?", (session, data["runId"]))
            for key in {session, unquote(str(session).rsplit(":", 1)[-1])}:
                db.execute("INSERT OR REPLACE INTO aliases VALUES (?,?)", (key, data["runId"]))
    consume(root, data["runId"], data.get("outputSnapshots", {}), via="written.files")
    return report(root, data["runId"])


def cut_order(root, recent):
    """Least-used measured source first, preserving the newest result/error.

    Unknown sources keep chronological order. Ten prior facts are required;
    low literal reuse alone never deletes an archive or changes a live ref.
    """
    if not root or len(recent) < 2:
        return list(range(len(recent)))
    measured = {r["source"]: r for r in report(root)["sources"] if r["handed"] >= 10 and not r["source"].startswith("stamp:")}
    def priority(index):
        if index == len(recent) - 1 or recent[index].get("error"):
            return (2, index)
        text = recent[index].get("content", "")
        match = re.search(r"(?m)^R ([\w.-]+) ", text)
        source = match[1].removeprefix("neyvia.") if match else ""
        row = measured.get(source)
        return (row["share"] if row else 1, index)
    return sorted(range(len(recent)), key=priority)
