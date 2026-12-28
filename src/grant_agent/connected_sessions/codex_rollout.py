"""Read completed Codex items without attaching to the process writing the chat.

An app-server may keep a loaded snapshot while a different app-server appends to
the same rollout. The durable item_completed events are the read-only source for
those turns. File size is checked on every read, including when Windows has not
updated the mtime of an open file. Only complete lines advance the cursor.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import threading
import time
import sqlite3
import tempfile
import weakref
from contextlib import contextmanager
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..connected_chat_media import plain_path
from ..state_recovery import shows_damage
from .codex_items import image_source, iso_from_ms
from .codex_rollout_record import ImageRecord


def _camel(key: str) -> str:
    return re.sub(r"_([a-z])", lambda m: m[1].upper(), key)


def thread_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Codex's persisted Rust enum to the public app-server ThreadItem shape.

    Convert fields of the item only, never arbitrary tool arguments or results.
    Those belong to the tool and can legitimately contain snake_case keys.
    """
    item = {_camel(k): v for k, v in raw.items()}
    kind = str(raw.get("type") or "")
    item["type"] = kind[:1].lower() + kind[1:]
    if kind == "AgentMessage":
        item["text"] = "\n".join(p["text"] for p in raw.get("content", [])
                                 if isinstance(p, dict) and isinstance(p.get("text"), str))
    elif kind == "UserMessage":
        content = []
        image_number = 0
        for part in raw.get("content", []):
            if not isinstance(part, dict):
                continue
            source = image_source(part)
            omitted = source.get("_rolloutImage") if isinstance(source, dict) else None
            if omitted:
                item.setdefault('_rolloutImageOmitted', []).append((len(content), image_number))
                mime, size = omitted["mime"], omitted["bytes"]
                suffix = mime.split("/")[-1] if "/" in mime else ""
                name = part.get("name") or part.get("filename") or (f"image.{suffix}" if suffix else "Image")
                content.append({"type": "text", "text": f"[Image omitted: {name}, {size:,} bytes]"})
            else:
                content.append({**part, "type": _camel(str(part.get("type", "")))})
            if source:
                image_number += 1
        item["content"] = content
    elif kind == "Reasoning":
        item["summary"] = raw.get("summary_text", [])
        item["content"] = raw.get("raw_content", [])
    elif kind == "CommandExecution":
        item["commandActions"] = raw.get("parsed_cmd", [])
        words = raw.get("command")
        if isinstance(words, list):  # the saved file keeps the argument list; people and checks read the command itself
            words = [str(word) for word in words]
            item["command"] = words[2] if len(words) == 3 and words[1] in ("-lc", "-c", "-Command") else shlex.join(words)
    elif kind == "FileChange" and isinstance(raw.get("changes"), dict):
        item["changes"] = [{"path": path, "kind": {"type": change.get("type", "update"),
                            "movePath": change.get("move_path")},
                            "diff": change.get("unified_diff", change.get("content", ""))}
                           for path, change in raw["changes"].items() if isinstance(change, dict)]
    elif kind == "Extension" and str(raw.get("kind", "")).startswith("web."):
        item["type"] = "webSearch"
    duration = raw.get("duration")
    if isinstance(duration, dict):
        item["durationMs"] = int(duration.get("secs", 0) * 1000 + duration.get("nanos", 0) / 1_000_000)
    return item


def record_payload(line: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(line).get("payload")
    except (ValueError, AttributeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def output_pictures(payload: dict[str, Any]) -> list[str]:
    """The pictures (data URLs) one tool output carries, in order."""
    output = payload.get("output") if str(payload.get("type") or "").endswith("_call_output") else None
    return [part["image_url"] for part in output if isinstance(part, dict) and part.get("type") == "input_image"
            and isinstance(part.get("image_url"), str)] if isinstance(output, list) else []


class ViewedPictures:
    """Which tool output holds the picture of each file Codex looked at, read line by line from a rollout.

    Codex logs a call, a view for each picture it opens, then the call's output. A lone view has the id of its call. A
    program that opens several gives one output with all pictures in order: it counts only when no other call was running
    and the numbers agree, so a picture is never shown under another one's name."""

    def __init__(self):
        self.places: dict[str, tuple[int, int]] = {}  # path -> (offset of the output's line, which of its pictures)
        self._calls: set[str] = set()
        self._views: list[tuple[str, str, frozenset[str]]] = []  # (view id, path, the calls running then)

    def feed(self, offset: int, line: bytes) -> None:
        if b'"task_started"' in line or b'"turn_started"' in line:
            if record_payload(line).get("type") in ("task_started", "turn_started"):
                self._calls, self._views = set(), []
        elif b'"ImageView"' in line:
            item = record_payload(line).get("item")
            if isinstance(item, dict) and item.get("type") == "ImageView" and isinstance(item.get("path"), str):
                self._views.append((str(item.get("id") or ""), plain_path(item["path"]), frozenset(self._calls)))
        elif b'_call"' in line or b'_call_output"' in line:
            payload = record_payload(line)
            kind, call = str(payload.get("type") or ""), str(payload.get("call_id") or "")
            if kind.endswith("_call") and call:
                self._calls.add(call)
            elif kind.endswith("_call_output"):
                self._calls.discard(call)
                own = [view for view in self._views if view[0] == call] or [view for view in self._views if view[2] == {call}]
                if own and len(output_pictures(payload)) == len(own):
                    self.places.update({path: (offset, number) for number, (_, path, _) in enumerate(own)})
                self._views = [view for view in self._views if view not in own]


# No payloads are retained in the cache. Only offsets and small metadata go to a
# disposable disk index. SQLite's *total* page-cache allowance is shared across
# connections; decoding also has a separate, explicit per-record bound.
CACHE_BYTE_BUDGET = 512 * 1024
CONNECTION_CACHE_BYTES = 128 * 1024
MAX_CONNECTIONS = CACHE_BYTE_BUDGET // CONNECTION_CACHE_BYTES
MAX_RECORD_BYTES = 2 * 1024 * 1024
MAX_INDEXES = 48  # offsets only, on disk; enough that the running chats on the dashboard are not re-indexed
UNAVAILABLE = "This transcript moved or is unavailable. Reopen this chat in Codex, then try again."


# A line the index keeps holds one of these words; the rest (most of a rollout, tool output twice over) is not parsed.
_INDEXED = (b"item_completed", b"task_started", b"turn_started", b"task_complete", b"turn_complete", b"turn_aborted",
            b"task_aborted")


class RolloutUnavailable(OSError):
    pass


def open_rollout(path):
    """Allow Codex to move an open rollout on Windows (FILE_SHARE_DELETE)."""
    if os.name != "nt":
        return Path(path).open("rb")
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(Path(path)), 0x80000000, 7, None, 3, 0x08000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def _identity(stat):
    return stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime", None)


def _close_all(connections):
    while connections:
        connections.pop().close()


class _Index:
    def __init__(self):
        self.lock = threading.RLock()
        self.directory = tempfile.TemporaryDirectory(prefix="neyvia-codex-index-")
        self.database = str(Path(self.directory.name) / "offsets.sqlite")
        self.ready: list[sqlite3.Connection] = []  # at most one, kept open for the next read (RolloutReader._db)
        weakref.finalize(self, _close_all, self.ready)  # made after the folder's own clean-up, so it runs before it
        self.identity = None
        self.offset = 0
        self.generation = 0
        self.skipping = False
        self.partial = None

    def reset(self, db, identity):
        db.executescript("""
            DROP TABLE IF EXISTS items; DROP TABLE IF EXISTS turns;
            DROP TABLE IF EXISTS summaries;
            CREATE TABLE summaries (offset INTEGER PRIMARY KEY, record TEXT);
            CREATE TABLE turns (id TEXT PRIMARY KEY, started TEXT, finished TEXT,
                                status TEXT DEFAULT 'inProgress', count INTEGER DEFAULT 0);
            CREATE TABLE items (turn TEXT, id TEXT, position INTEGER, offset INTEGER,
                                length INTEGER, kind TEXT, PRIMARY KEY(turn, id));
            CREATE UNIQUE INDEX item_position ON items(turn, position);
            CREATE INDEX item_id ON items(id);
            CREATE INDEX item_kind ON items(turn, kind, position);
        """)
        self.identity, self.offset = identity, 0
        self.skipping = False
        self.partial = None
        self.generation += 1

    def consume(self, db, row, offset, length):
        payload = row.get("payload")
        if row.get("type") != "event_msg" or not isinstance(payload, dict):
            return
        tid, kind = payload.get("turn_id"), payload.get("type")
        if not isinstance(tid, str) or not tid or kind not in {
            "task_started", "turn_started", "item_completed", "task_complete", "turn_complete",
            "turn_aborted", "task_aborted",
        }:
            return
        db.execute("INSERT OR IGNORE INTO turns(id) VALUES (?)", (tid,))
        at = row.get("timestamp")
        if kind in {"task_started", "turn_started"}:
            db.execute("UPDATE turns SET started=? WHERE id=?", (at, tid))
        elif kind == "item_completed":
            item = payload.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                return
            position = db.execute("SELECT position FROM items WHERE turn=? AND id=?", (tid, item["id"])).fetchone()
            if position is None:
                position = db.execute("SELECT count FROM turns WHERE id=?", (tid,)).fetchone()
                db.execute("UPDATE turns SET count=count+1 WHERE id=?", (tid,))
            db.execute("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?)",
                       (tid, item["id"], position[0], offset, length, item.get("type")))
        else:
            db.execute("UPDATE turns SET status=?, finished=? WHERE id=?",
                       ("interrupted" if kind.endswith("aborted") else "completed", at, tid))


class _Items(Sequence):
    """One turn's items, decoded on demand. Neighbours are read together: a page walks a turn item by item (newest
    first), and reading each item alone cost one index connection and one rollout open per item (15 Dec 2026: the
    largest single cost in the live service's samples while the sidebar loaded)."""
    WINDOW = 32

    def __init__(self, turns, tid, count):
        self.turns, self.tid, self.count = turns, tid, count
        self._window: dict[int, Any] = {}
        self._last: int | None = None

    def __len__(self):
        return self.count

    def __getitem__(self, position):
        if isinstance(position, slice):
            return [self[n] for n in range(*position.indices(self.count))]
        if position < 0:
            position += self.count
        if not 0 <= position < self.count:
            raise IndexError(position)
        if position not in self._window:
            # Walking down (the usual newest-first page) reads the items below; otherwise the items above.
            down = self._last is None or position < self._last
            low, high = (max(0, position - self.WINDOW + 1), position) if down else (position, min(self.count - 1, position + self.WINDOW - 1))
            with self.turns._db() as db:
                rows = db.execute("SELECT position,items.offset,length,record FROM items LEFT JOIN summaries USING(offset) "
                                  "WHERE turn=? AND position BETWEEN ? AND ?", (self.tid, low, high)).fetchall()
            # A saved chat can recover a full picture from the file itself.
            # Never expand a window of 32 large images to read one line.
            expands = self.turns.reader.decode_limit() > MAX_RECORD_BYTES
            self._window = self.turns._items({row[0]: row[1:] for row in rows
                                              if row[0] == position or not expands or row[2] <= MAX_RECORD_BYTES})
        self._last = position
        found = self._window.get(position)
        if found is None:
            raise RolloutUnavailable(UNAVAILABLE)
        if isinstance(found, Exception):
            raise found
        return found


class _Turns(Mapping):
    def __init__(self, reader, index, filename, thread_id):
        self.reader, self.index, self.filename, self.thread_id = reader, index, filename, thread_id
        self.identity, self.generation = index.identity, index.generation
        self.version = (index.identity, index.generation, index.offset)

    @contextmanager
    def _db(self):
        with self.reader._db(self.index) as db:
            if self.generation != self.index.generation:
                raise RolloutUnavailable(UNAVAILABLE)
            yield db

    def __iter__(self):
        # Only turn ids, never item payloads, are materialized for the RPC ordinal index.
        with self._db() as db:
            return iter([r[0] for r in db.execute("SELECT id FROM turns WHERE count>0 ORDER BY rowid")])

    def __len__(self):
        with self._db() as db:
            return db.execute("SELECT count(*) FROM turns WHERE count>0").fetchone()[0]

    def __getitem__(self, tid):
        with self._db() as db:
            row = db.execute("SELECT started,finished,status,count FROM turns WHERE id=? AND count>0", (tid,)).fetchone()
            if row is not None:
                last = db.execute("SELECT max(position) FROM items WHERE turn=? AND kind IN ('AgentMessage','agentMessage')", (tid,)).fetchone()[0]
                reasoning = db.execute("SELECT 1 FROM items WHERE turn=? AND kind IN ('Reasoning','reasoning') LIMIT 1", (tid,)).fetchone()
                return {"id": tid, "startedAtIso": row[0], "completedAtIso": row[1], "status": row[2],
                        "items": _Items(self, tid, row[3]), "_indexedItems": True,
                        "_lastMessage": last if last is not None else -1, "_hasReasoning": bool(reasoning)}
        # Missing legacy turns are ordinary Mapping misses, not failed index
        # transactions. Raise after closing it so the cursor stays valid.
        raise KeyError(tid)

    def _item(self, row):
        if row is None:
            raise RolloutUnavailable(UNAVAILABLE)
        found = self._items({0: row})[0]
        if isinstance(found, Exception):
            raise found
        return found

    def _items(self, rows):
        """Decode several index rows ({key: (offset, length, record)}) with one rollout open. A row that cannot be
        decoded maps to its RolloutUnavailable, raised only when that item is asked for."""
        out: dict[Any, Any] = {}
        if not rows:
            return out
        path = self.reader.resolve(self.filename, self.thread_id)
        with open_rollout(path) as handle:
            if _identity(os.fstat(handle.fileno())) != self.identity:
                raise RolloutUnavailable(UNAVAILABLE)
            for key, (offset, length, stored) in sorted(rows.items(), key=lambda pair: pair[1][0]):
                if length > self.reader.decode_limit():
                    if stored is None:
                        out[key] = RolloutUnavailable(UNAVAILABLE)
                        continue
                    data = stored
                else:
                    handle.seek(offset)
                    data = handle.read(length)
                try:
                    record = self.reader.event(json.loads(data), offset)
                    payload = record["payload"]
                    item = thread_item(payload["item"])
                    item["at"] = iso_from_ms(payload.get("completed_at_ms")) or record.get("timestamp")
                    out[key] = item
                except (ValueError, KeyError, TypeError) as exc:
                    failure = RolloutUnavailable(UNAVAILABLE)
                    failure.__cause__ = exc
                    out[key] = failure
        return out

    def find(self, item_id):
        with self._db() as db:
            row = db.execute("SELECT items.offset,length,record FROM items LEFT JOIN summaries USING(offset) WHERE id=? ORDER BY items.rowid DESC LIMIT 1", (item_id,)).fetchone()
            return self._item(row) if row else None


class RolloutReader:
    """Per-file disk indexes; no retained JSON and no shared lock during parsing."""

    indexed_words = _INDEXED

    @staticmethod
    def event(row, offset):
        return row

    @staticmethod
    def decode_limit():
        return MAX_RECORD_BYTES

    def __init__(self):
        self._lock = threading.Lock()  # registry only, never file IO or parsing
        self._files = OrderedDict()
        self._locations = OrderedDict()
        self._misses = OrderedDict()
        self._connections = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._resting = OrderedDict()  # id -> weak reference of an index holding an idle connection, oldest first
        self._open = 0  # connections in use and resting together, never over MAX_CONNECTIONS

    @contextmanager
    def _db(self, index):
        """One use of an index. Its connection then rests for the next one: a page asks the index 8 to 15 times, and
        opening a connection each time was most of a short read. Used and resting ones share one memory allowance."""
        with index.lock, self._connections:
            with self._lock:
                db = index.ready.pop() if index.ready else None
                self._resting.pop(id(index), None)
                while db is None and self._open >= MAX_CONNECTIONS and self._resting:
                    self._rest_over(self._resting.popitem(last=False)[1])
                if db is None:
                    self._open += 1
            try:
                if db is None:
                    db = sqlite3.connect(index.database, check_same_thread=False)  # index.lock: one thread at a time
                    db.execute(f"PRAGMA cache_size=-{CONNECTION_CACHE_BYTES // 1024}")
                    db.execute("PRAGMA mmap_size=0")
                    db.execute("PRAGMA temp_store=FILE")
                yield db
                db.commit()
            except BaseException as error:
                # The byte cursor must not outlive a rolled-back index transaction.
                index.identity = None
                if db is not None:
                    db.close()
                if isinstance(error, sqlite3.DatabaseError) and shows_damage(error):  # a copy of nothing but places in a file
                    for ending in ("", "-journal", "-wal", "-shm"):
                        Path(index.database + ending).unlink(missing_ok=True)
                with self._lock:
                    self._open -= 1
                raise
            with self._lock:
                if index.ready:  # a nested use already left one
                    db.close()
                    self._open -= 1
                else:
                    index.ready.append(db)
                    self._resting[id(index)] = weakref.ref(index)

    def _rest_over(self, reference):
        index = reference()
        if index is None or index.ready:  # an index dropped meanwhile closed its own
            self._open -= 1
        if index is not None:
            _close_all(index.ready)

    def resolve(self, filename, thread_id=None):
        """Always probe known paths; back off expensive discovery after a miss."""
        key = thread_id or filename
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        search_key = (key, str(filename), str(home))
        with self._lock:
            prior = self._locations.get(key)
        candidates = [Path(p) for p in (filename, prior) if p]
        for path in candidates:
            if path.is_file():
                return self._found(path, key, search_key)
        with self._lock:
            delay, retry_at = self._misses.get(search_key, (0, 0))
        if time.monotonic() < retry_at:
            raise RolloutUnavailable(UNAVAILABLE)
        for folder in ("sessions", "sessions-archive", "archived_sessions"):
            for path in (home / folder).rglob("*.jsonl"):
                if path.name == Path(filename).name or (thread_id and thread_id in path.stem):
                    return self._found(path, key, search_key)
        with self._lock:
            delay = min(30, delay * 2 if delay else 2)
            self._misses[search_key] = (delay, time.monotonic() + delay)
            self._misses.move_to_end(search_key)
            while len(self._misses) > 128:
                self._misses.popitem(last=False)
        raise RolloutUnavailable(UNAVAILABLE)

    def _found(self, path, key, search_key):
        with self._lock:
            # Known paths can become current again after an unarchive. Refresh
            # their location too, so status never retains the old archive path.
            self._locations[key] = str(path)
            self._locations.move_to_end(key)
            self._misses.pop(search_key, None)
            while len(self._locations) > 128:
                self._locations.popitem(last=False)
        return path

    def indexed(self, filename, thread_id=None):
        """Whether this rollout already has an index (reading it again costs only its new lines)."""
        with self._lock:
            index = self._files.get(thread_id or filename)
        return index is not None and index.identity is not None

    def location(self, filename, thread_id=None):
        with self._lock:
            return self._locations.get(thread_id or filename)

    def turns(self, filename: Any, thread_id=None):
        if not isinstance(filename, str) or not filename:
            return {}  # Legacy app-server sessions can have no rollout path at all.
        key = thread_id or filename
        with self._lock:
            index = self._files.get(key)
            if index is None:
                index = self._files[key] = _Index()
            self._files.move_to_end(key)
            while len(self._files) > MAX_INDEXES:
                dropped = self._files.popitem(last=False)[1]
                if self._resting.pop(id(dropped), None) is not None:
                    self._rest_over(lambda kept=dropped: kept)
        try:
            path = self.resolve(filename, thread_id)
            with self._db(index) as db, open_rollout(path) as handle:
                stat = os.fstat(handle.fileno())
                if index.identity != _identity(stat) or stat.st_size < index.offset:
                    index.reset(db, _identity(stat))
                handle.seek(index.offset)
                end = stat.st_size
                while handle.tell() < end:
                    start = handle.tell()
                    line = handle.readline(min(end - start, MAX_RECORD_BYTES + 1))
                    if index.skipping or len(line) > MAX_RECORD_BYTES:
                        # Reduce inline images in bounded chunks, preserving the
                        # user's text. A partial record keeps its reducer and cursor,
                        # never a file handle or the image bytes between polls.
                        if index.partial is None:
                            index.partial = ImageRecord(start, MAX_RECORD_BYTES)
                        index.partial.feed(line)
                        index.skipping = not line.endswith(b"\n")
                        index.offset = handle.tell()
                        if not index.skipping:
                            reduced = index.partial
                            row = reduced.record()
                            if row is not None:
                                index.consume(db, self.event(row, reduced.start), reduced.start, reduced.length)
                                if db.execute("SELECT 1 FROM items WHERE offset=?", (reduced.start,)).fetchone():
                                    db.execute("INSERT OR REPLACE INTO summaries VALUES (?,?)",
                                               (reduced.start, reduced.output.decode("utf-8")))
                            index.partial = None
                        continue
                    if not line.endswith(b"\n"):
                        break
                    try:
                        row = json.loads(line) if any(word in line for word in self.indexed_words) else None
                        if isinstance(row, dict):
                            index.consume(db, self.event(row, start), start, len(line))
                    except (ValueError, TypeError):
                        pass  # A damaged line must not hide later complete records.
                    index.offset = handle.tell()
            return _Turns(self, index, filename, thread_id)
        except OSError as exc:
            raise RolloutUnavailable(str(exc) if isinstance(exc, RolloutUnavailable) else UNAVAILABLE) from exc
