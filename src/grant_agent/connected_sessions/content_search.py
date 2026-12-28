"""Account-isolated, bounded, process-local connected transcript search.

Each account's index is a private temporary database that SQLite removes when it is closed or the process ends. It is
on disk with a small cache: kept in memory it was up to 64 million characters three times over (the words, their folded
copy and the word index), for as long as the service ran (15 Dec). It is let go after KEEP_SECONDS without a search.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
import sqlite3
import threading
import time

from ..search_words import indexed, plain, quoted, readable, terms, unspaced

log = logging.getLogger("neyvia.connected_sessions")

_MAX_PAGES = 10
_PAGE_SIZE = 200
_MAX_CHARS = 256_000
_MAX_INDEX_CHARS = 64_000_000
_MAX_ACCOUNTS = 8
_RETRY_SECONDS = 30
_STALLED_SECONDS = 20
KEEP_SECONDS = 1800
_ACCESS = ContextVar("connected_search_access", default=None)


def query_parts(query):
    """A small literal query language, never SQL or user-authored FTS syntax."""
    value = str(query).strip()
    decision = bool(re.match(r"^decisions:\s*", value, re.I))
    if decision:
        value = re.sub(r"^decisions:\s*", "", value, count=1, flags=re.I)
    output = bool(re.match(r"^tool:\s*", value, re.I))
    if output:
        value = re.sub(r"^tool:\s*", "", value, count=1, flags=re.I)
    quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', '`')
    if quoted:
        value = value[1:-1]
    literal = quoted or bool(re.search(r"[/\\(){}\[\]=;<>.:]", value))
    return value, decision, output, literal


def title_match(query, needle, title):
    value, decision, output, literal = query_parts(query)
    return not (decision or output) and plain(value if literal else needle) in plain(title)


_DECISION = re.compile(r"\b(decid(?:e|ed|ing)|decision|agreed|chosen|we will|we'll|settled on)\b", re.I)


def _documents(item):
    """Only public transcript fields; exclude hidden reasoning and secret answers."""
    data = item.data
    if item.kind in ("user", "assistant"):
        text = data.get("text")
        if item.kind == "user":
            from ..memory_recall import visible_chat_text
            text = visible_chat_text(text)  # what Neyvia put around their words is not what they wrote
        if isinstance(text, str) and text:
            yield text, "message", bool(_DECISION.search(text))
    elif item.kind == "tool":
        # Do not search raw arguments: these can contain credentials. Public
        # command/file paths and the adapter's bounded visible output suffice.
        for key in ("command", "output", "files"):
            value = data.get(key)
            if isinstance(value, list):
                value = "\n".join(v for v in value if isinstance(v, str))
            if isinstance(value, str) and value:
                yield value, "tool", False
    elif item.kind == "goal":
        if isinstance(data.get("text"), str):
            yield data["text"], "decision", True


@contextmanager
def search_access(account, denied):
    """Only the authenticated server sets this; payload fields cannot grant access."""
    token = _ACCESS.set((str(account).casefold(), frozenset(denied)))
    try:
        yield
    finally:
        _ACCESS.reset(token)


def current_access():
    return _ACCESS.get()


def _revision(row):
    return (row.updated_at, row.status if row.status in ("working", "waiting_input", "waiting_approval") else None)


class ContentSearch:
    def __init__(self, adapter_for, may_read=None):
        self._adapter_for = adapter_for
        self._may_read = may_read or (lambda scope, sid: True)
        self._lock = threading.RLock()
        self._dbs = {}
        self._records = {}
        self._indexed_chars = {}
        # One pending revision per (account, chat); replacements do not grow the queue.
        self._queue = {}
        self._running = False
        self._active = None
        self._used = 0.0

    def rest(self, now):
        """Let the indexes go once nobody has searched for a while; the next search reads the chats again."""
        if not self._dbs or now - self._used < KEEP_SECONDS:
            return
        with self._lock:
            if self._running:
                return
            for db in self._dbs.values():
                db.close()
            for held in (self._dbs, self._records, self._indexed_chars):
                held.clear()

    @staticmethod
    def _forget(db, record):
        """A chat's rows were written together, so they are one range; finding them by name read the whole index."""
        if record and record.get("rows"):
            db.execute("DELETE FROM messages WHERE rowid BETWEEN ? AND ?", record["rows"])

    def _db(self, scope):
        if scope not in self._dbs:
            db = sqlite3.connect("", check_same_thread=False)
            db.execute("PRAGMA synchronous=OFF")
            db.execute("PRAGMA cache_size=-4096")
            db.execute("CREATE VIRTUAL TABLE messages USING fts5(session_id UNINDEXED, body, folded UNINDEXED, "
                       "source UNINDEXED, decision UNINDEXED, item_id UNINDEXED, seq UNINDEXED)")
            self._dbs[scope] = db
        return self._dbs[scope]

    def reconcile(self, rows, available, scope="internal", denied=()):
        present = {row.id for row in rows}
        with self._lock:
            removed = [key for key, record in self._records.items() if key[0] == scope and
                       (key[1] in denied or record["app"] in available and key[1] not in present)]
            db = self._dbs.get(scope)
            for key in removed:
                record = self._records.pop(key)
                self._indexed_chars[scope] = self._indexed_chars.get(scope, 0) - record.get("size", 0)
                self._queue.pop(key, None)
                if db:
                    self._forget(db, record)
            if removed and db:
                db.commit()

    def search(self, rows, query, available, scope="internal", *, locations=None):
        matches, counts = self._search_index(rows, query, available, scope, locations)
        value, decisions, outputs, literal = query_parts(query)
        if counts.get("limited") and counts.get("queryValid") and value and not outputs:
            with self._lock:
                short = {}  # chats whose words did not all fit here, by app
                for row in rows:
                    record = self._records.get((scope, row.id))
                    if row.app in available and row.id not in matches and record and record["state"] == "limited":
                        short.setdefault(row.app, []).append(row.id)
            for app, ids in short.items():
                try:  # Neyvia's own chats have a word index on disk; the other apps' chats have none
                    saved = getattr(self._adapter_for(app), "find_saved", None)
                    found = saved(ids, value, literal, _DECISION if decisions else None) if saved else {}
                    matches.update({sid: text for sid, text in found.items() if self._may_read(scope, sid)})
                except Exception:  # what is in the index here is still the answer; the coverage says it is not all
                    log.exception("the saved word index of %s could not be searched", app)
        return matches, counts

    def _make_room(self, db, scope, revision, wanted):
        """Newer chats keep their words: when the index is full, those of the chats that are older than this one go."""
        if wanted <= 0:
            return
        older = sorted((key for key, record in self._records.items() if key[0] == scope and record.get("size")
                        and record["state"] in ("ready", "limited") and str(record["revision"][0] or "") < str(revision[0] or "")),
                       key=lambda key: str(self._records[key]["revision"][0] or ""))
        for key in older:
            if wanted <= 0:
                return
            record = self._records[key]
            self._forget(db, record)
            self._indexed_chars[scope] -= record["size"]
            wanted -= record["size"]
            record.update(size=0, rows=None, state="limited")

    def _search_index(self, rows, query, available, scope, locations=None):
        value, decisions, outputs, literal = query_parts(query)
        valid = len(value) <= 4096
        tokens = terms(value) if valid else []
        if len(tokens) > 16 or any(len(token) > 128 for token in tokens):
            tokens = []
        inside = [token for token in tokens if unspaced(token)]  # found anywhere in a run of signs, the others from their beginning
        fts_query = " AND ".join(quoted(token) + ("" if token in inside else "*") for token in tokens)
        wanted = plain(value) if literal or not inside else inside[0]
        now = self._used = time.monotonic()
        with self._lock:
            if scope not in self._dbs and len(self._dbs) >= _MAX_ACCOUNTS:
                from .registry import APPS
                return {}, {"ready": 0, "pending": 0, "limited": 0, "failed": 0, "unavailable": len(rows),
                            "total": len(rows), "complete": False, "stalled": False,
                            "mode": "literal" if literal else "message-words-prefix" if tokens else "titles-only",
                            "reason": "Process-local account index capacity reached; no content search ran",
                            "providers": {app: {"ready": 0, "pending": 0, "limited": 0, "failed": 0,
                                "unavailable": sum(row.app == app for row in rows), "oldestPendingSeconds": 0,
                                "oldestSnapshotAgeSeconds": None, "sourceLagSeconds": None} for app in APPS}}
            db = self._db(scope)
            # The current/recent chats produce useful results first on a cold
            # index, regardless of provider inventory ordering.
            prioritized = sorted(rows, key=lambda row: (
                row.status in ("working", "waiting_input", "waiting_approval"), str(row.updated_at or "")), reverse=True)
            for row in prioritized:
                if row.app not in available:
                    continue
                key = (scope, row.id)
                revision = _revision(row)
                record = self._records.get(key)
                due = record is None or record["revision"] != revision
                if record and record["state"] == "failed" and now - record["at"] >= _RETRY_SECONDS:
                    due = True
                if record and record["state"] in ("ready", "limited") and revision[1] and now - record["at"] >= _RETRY_SECONDS:
                    due = True
                if record and record["state"] in ("ready", "limited") and not revision[0] and now - record["at"] >= 300:
                    due = True
                if due and (not record or record["state"] != "pending" or record["revision"] != revision):
                    self._records[key] = {"app": row.app, "revision": revision, "state": "pending", "at": now,
                                          "indexedAt": record.get("indexedAt") if record else None,
                                          "size": record.get("size", 0) if record else 0, "rows": record.get("rows") if record else None}
                    self._queue[key] = (row.app, revision)
            if self._queue and not self._running:
                self._running = True
                threading.Thread(target=self._work, name="connected-content-search", daemon=True).start()
            eligible = {row.id for row in rows if row.app in available}
            matches = {}
            if valid and (value or decisions or outputs):
                conditions, parameters = [], []
                if literal and value:
                    conditions.append("instr(folded, ?) > 0")
                    parameters.append(wanted)
                elif fts_query:
                    conditions.append("messages MATCH ?")
                    parameters.append(fts_query)
                    for token in inside:  # the index leaves out the vowel signs of some writing; the text has them
                        conditions.append("instr(folded, ?) > 0")
                        parameters.append(token)
                elif value:
                    conditions.append("0")
                if decisions:
                    conditions.append("decision = 1")
                if outputs:
                    conditions.append("source = 'tool'")
                # A word query shows FTS's matching excerpt (the words may not be adjacent);
                # a literal or filter-only query centres the excerpt on the literal text.
                excerpt_column = ("snippet(messages, 1, '', '', '…', 20)"
                                  if fts_query and not inside and not (literal and value) else "NULL")
                sql = (f"SELECT session_id, body, {excerpt_column}, item_id, seq FROM messages WHERE "
                       + " AND ".join(conditions))
                for sid, body, excerpt, item_id, seq in db.execute(sql, parameters):
                    record = self._records.get((scope, sid))
                    if sid not in matches and sid in eligible and record and record["state"] in ("ready", "limited"):
                        # The address belongs to the exact document that supplied this excerpt.
                        # A before-sequence request uses seq + 1 in the browser.
                        if locations is not None and item_id and isinstance(seq, int) and 0 <= seq < 2**53 - 1:
                            locations[sid] = {"id": item_id, "seq": seq}
                        if excerpt:
                            matches[sid] = readable(excerpt)
                            continue
                        body = readable(body)
                        position = plain(body).find(wanted) if value else 0
                        start = max(0, position - 80)
                        matches[sid] = body[start:start + 320]
            counts = {"ready": 0, "pending": 0, "limited": 0, "failed": 0, "unavailable": 0}
            providers = {}
            for row in rows:
                provider = providers.setdefault(row.app, {"ready": 0, "pending": 0, "limited": 0, "failed": 0,
                    "unavailable": 0, "oldestPendingSeconds": 0, "oldestSnapshotAgeSeconds": None,
                    "sourceLagSeconds": None, "toolOutputs": True})
                if row.app not in available:
                    counts["unavailable"] += 1
                    provider["unavailable"] += 1
                else:
                    record = self._records.get((scope, row.id))
                    state = record["state"] if record and record["revision"] == _revision(row) else "pending"
                    counts[state] += 1
                    provider[state] += 1
                    if record and state == "pending":
                        provider["oldestPendingSeconds"] = max(provider["oldestPendingSeconds"], round(now - record["at"], 1))
                    if record and record.get("indexedAt") is not None:
                        provider["oldestSnapshotAgeSeconds"] = max(provider["oldestSnapshotAgeSeconds"] or 0,
                            round(now - record["indexedAt"], 1))
            stalled = any(key[0] == scope and key[1] in eligible and record["state"] == "pending" and now - record["at"] >= _STALLED_SECONDS
                          for key, record in self._records.items())
            counts.update({"total": len(rows), "complete": not any(counts[k] for k in ("pending", "limited", "failed", "unavailable")),
                           "stalled": stalled, "mode": "literal" if literal else "message-words-prefix" if tokens else "filtered" if decisions or outputs else "titles-only",
                           "providers": providers, "filters": {"decisions": decisions, "toolOutputs": outputs},
                           "queryValid": valid and (literal or bool(tokens) or not value),
                           "limits": {"pagesPerChat": _MAX_PAGES, "charactersPerChat": _MAX_CHARS,
                                      "liveRefreshSeconds": _RETRY_SECONDS},
                           "freshness": "Process-local, lazy index of observed inventory. Pending rows are excluded. Snapshot age and queue delay are measured; provider ingestion lag is unknown.",
                           "decisions": "Heuristic explicit-decision language and goal records; no semantic inference.",
                           "toolOutputCoverage": "Public adapter output/commands/file paths only; truncation is limited. Hidden reasoning and raw tool arguments are excluded."})
            from .registry import APPS
            for app in APPS:
                providers.setdefault(app, {"ready": 0, "pending": 0, "limited": 0, "failed": 0, "unavailable": 0,
                    "oldestPendingSeconds": 0, "oldestSnapshotAgeSeconds": None, "sourceLagSeconds": None,
                    "toolOutputs": True})
            return matches, counts

    def _work(self):
        normal = False
        try:
            while True:
                with self._lock:
                    if not self._queue:
                        self._running = False
                        normal = True
                        return
                    key = next(iter(self._queue))
                    app, revision = self._queue.pop(key)
                    scope, sid = key
                    record = self._records.get(key)
                    if not record or record["revision"] != revision or record["state"] != "pending":
                        continue
                    self._active = (key, time.monotonic())
                try:
                    if not self._may_read(scope, sid):
                        raise PermissionError("Chat ownership changed")
                    texts, limited = self._read(sid, app)
                    if not self._may_read(scope, sid):
                        raise PermissionError("Chat ownership changed")
                    state = "limited" if limited else "ready"
                except Exception:  # An inaccessible chat must not stop the queue.
                    texts, state = [], "failed"
                with self._lock:
                    self._active = None
                    record = self._records.get(key)
                    if not record or record["revision"] != revision or record["state"] != "pending":
                        continue
                    db = self._db(scope)
                    try:
                        room = lambda: _MAX_INDEX_CHARS - (sum(self._indexed_chars.values()) - record.get("size", 0))
                        self._make_room(db, scope, revision, sum(len(doc[0]) for doc in texts) - room())
                        capacity = max(0, room())
                        bounded = []
                        for doc in texts:
                            value = doc[0]
                            if len(value) > capacity:
                                if capacity:
                                    bounded.append((value[:capacity], *doc[1:]))
                                state = "limited"
                                break
                            bounded.append(doc)
                            capacity -= len(value)
                        size = sum(len(doc[0]) for doc in bounded)
                        self._forget(db, record)
                        last = db.execute("SELECT max(rowid) FROM messages").fetchone()[0] or 0
                        db.executemany("INSERT INTO messages(session_id, body, folded, source, decision, item_id, seq) "
                                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                       ((sid, indexed(value), plain(value), source, int(decision), item_id, seq)
                                        for value, source, decision, item_id, seq in bounded))
                        db.commit()
                        self._indexed_chars[scope] = self._indexed_chars.get(scope, 0) + size - record.get("size", 0)
                        self._records[key] = {"app": app, "revision": revision, "state": state, "at": time.monotonic(), "indexedAt": time.monotonic(),
                                              "size": size, "rows": (last + 1, last + len(bounded)) if bounded else None}
                    except Exception:
                        db.rollback()
                        record.update(state="failed", at=time.monotonic())
        finally:
            if normal:
                return
            # A failed worker must never leave pending entries and _running stuck.
            with self._lock:
                self._active = None
                self._running = False
                for record in self._records.values():
                    if record["state"] == "pending":
                        record.update(state="failed", at=time.monotonic())
                self._queue.clear()

    def _read(self, sid, app):
        adapter = self._adapter_for(app)
        before = None
        texts, chars, limited = [], 0, False
        for _ in range(_MAX_PAGES):
            reader = getattr(adapter, "read_for_search", None) or getattr(adapter, "read_recent", None) or adapter.read
            page = reader(sid, before_seq=before, limit=_PAGE_SIZE)
            for item in page.items:
                limited |= any(item.data.get(key) is True for key in ("outputTruncated", "inputTruncated", "truncated"))
                for value, source, decision in _documents(item):
                    item_id = getattr(item, "id", None)
                    if not isinstance(item_id, str) or len(item_id) > 1024:
                        item_id = None
                    seq = getattr(item, "seq", None)
                    if not isinstance(seq, int) or not 0 <= seq < 2**53 - 1:
                        seq = None
                    remaining = _MAX_CHARS - chars
                    if remaining:
                        texts.append((value[:remaining], source, decision, item_id, seq))
                    if len(value) > remaining:
                        return texts, True
                    chars += len(value)
            if not page.has_earlier:
                return texts, limited
            if not page.items:
                return texts, True
            next_before = min(item.seq for item in page.items)
            if before is not None and next_before >= before:
                return texts, True
            before = next_before
        return texts, True
