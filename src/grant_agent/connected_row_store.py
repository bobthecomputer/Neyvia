"""What the chat list is made from, kept across restarts: the facts of every Claude transcript, and listed chats' rows.

The first chat list after a start read and cut down every listed transcript again, though hardly any had changed. One
row per chat holds the last result with the mark of the files it came from (``_change_marker``): the same mark means
the same transcript, and a chat whose files moved on is read as before. This is only a copy; a missing, old or damaged
store costs one read per chat and nothing else. In the same way the first list after a start opened every transcript
on this PC, 2,071 of them, for its title and dates; those are kept by file date and size.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import sqlite3
import time
import zlib
from contextlib import closing, contextmanager
from pathlib import Path

from .state_recovery import in_order

KEEP_DAYS = 30                 # since a chat was last listed
_log = logging.getLogger(__name__)


FACTS = ("connected_row_store", "memory_recall", *("connected_sessions/" + name for name in (
    "claude_items", "claude_transcript", "claude_context", "context_parts")))
ROWS = (*FACTS, "connected_story_store", "connected_story", "connected_task_facts", "connected_run_view",
        "neyvia_sidebar_projection", "summary_signals", *("connected_sessions/" + name for name in (
            "claude", "codex", "codex_items", "codex_rollout", "codex_rollout_record")))


@functools.lru_cache(2)
def _form(names: tuple[str, ...]) -> str:
    """Changes with the code that reads a transcript and cuts it down, so an update never shows what the old code made."""
    here = Path(__file__).parent
    return hashlib.sha256(b"".join(hashlib.sha256((here / (name + ".py")).read_bytes()).digest() for name in names)).hexdigest()[:16]


def _path(root) -> Path:
    return Path(root) / ".agent_control" / "chat_rows.sqlite3"


@in_order(lambda root: (_path(root), root))
@contextmanager
def _open(root):
    with closing(sqlite3.connect(_path(root), timeout=2)) as db:
        yield db


def transcript_facts(root) -> dict[str, dict]:
    """The kept facts of each transcript by its path."""
    if root is None or not _path(root).is_file():
        return {}
    try:
        with _open(root) as db:
            return {path: json.loads(facts) for path, facts in
                    db.execute("SELECT path, facts FROM transcripts WHERE form=?", (_form(FACTS),))}
    except (sqlite3.Error, ValueError) as error:
        if "no such table" not in str(error):
            _log.warning("The kept facts of the transcripts could not be read: %s", error)
        return {}


def keep_transcript_facts(root, facts: dict[str, dict], gone=()) -> bool:
    if root is None or not _path(root).parent.is_dir():
        return False
    try:
        with _open(root) as db, db:
            db.execute("PRAGMA synchronous=OFF")
            db.execute("CREATE TABLE IF NOT EXISTS transcripts(path TEXT PRIMARY KEY, form TEXT, facts TEXT)")
            db.executemany("DELETE FROM transcripts WHERE path=?", [(path,) for path in gone])
            db.executemany("INSERT OR REPLACE INTO transcripts VALUES(?,?,?)",
                           [(path, _form(FACTS), json.dumps(value)) for path, value in facts.items()])  # ASCII: half an emoji must not cost the others
        return True
    except (sqlite3.Error, TypeError, ValueError) as error:
        _log.warning("The facts of the transcripts could not be kept: %s", error)
        return False


def load(root, session_id: str, marker) -> dict | None:
    path = _path(root)
    if not path.is_file():
        return None
    try:
        with _open(root) as db:
            row = db.execute("SELECT page, at FROM rows WHERE id=? AND marker=? AND form=?",
                             (session_id, json.dumps(marker), _form(ROWS))).fetchone()
            if row is None:
                return None
            if time.time() - row[1] > 86400:
                with db:
                    db.execute("UPDATE rows SET at=? WHERE id=?", (time.time(), session_id))
            return json.loads(zlib.decompress(row[0]))
    except (sqlite3.Error, zlib.error, ValueError) as error:
        if "no such table" not in str(error):  # the file holds only the facts of transcripts so far: no row was kept yet
            _log.warning("A kept sidebar row could not be read: %s", error)
        return None


def save(root, session_id: str, marker, page: dict) -> bool:
    path = _path(root)
    if not path.parent.is_dir():
        return False
    try:
        packed = zlib.compress(json.dumps(page, ensure_ascii=False).encode("utf-8"), 3)
        with _open(root) as db, db:
            db.execute("PRAGMA synchronous=OFF")  # a copy: a lost write costs one read
            db.execute("CREATE TABLE IF NOT EXISTS rows(id TEXT PRIMARY KEY, marker TEXT, form TEXT, at REAL, page BLOB)")
            fresh = db.execute("INSERT OR REPLACE INTO rows VALUES(?,?,?,?,?)",
                               (session_id, json.dumps(marker), _form(ROWS), time.time(), packed)).lastrowid
            if fresh % 50 == 0:
                db.execute("DELETE FROM rows WHERE at<?", (time.time() - KEEP_DAYS * 86400,))
        return True
    except (TypeError, ValueError):
        return False  # something in the page is not plain data: that chat is read again after a start
    except sqlite3.Error as error:
        _log.warning("A sidebar row could not be kept: %s", error)
        return False
