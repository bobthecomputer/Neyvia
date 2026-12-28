"""Content-addressed TurnContext records in one durable connected-turn commit.

The record and handle format is identical to TurnContext; SQLite WAL avoids
fsyncing a separate file and index for every provider item. Existing file
archives are imported once, without changing or deleting their source files.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import re
import sqlite3
import threading
from weakref import finalize

from .cl.turn_context import TurnContext, _encoded, _saved
from .state_recovery import MendingConnection, PutRight, WholeRecords, database_address, mend, once_more, open_again, use_wal

LOG_BYTES = 4 * 1024 * 1024


def _create(path):
    with closing(sqlite3.connect(path, timeout=30)) as db:
        use_wal(db)
        db.executescript('''CREATE TABLE IF NOT EXISTS records(
            sequence INTEGER PRIMARY KEY, handle TEXT UNIQUE NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, metadata TEXT NOT NULL,
            sha256 TEXT NOT NULL, source_hash TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS provider_items(source TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);''')


# A use of its own; one inside a transaction ends with that (see ConnectedHistoryArchive.transaction).
_again = once_more(lambda self, *_, **__: () if self.lock._is_owned() and self.depth else self.archive_dir / 'connected.sqlite3')


def _close_on_release(archive, connection):
    cleanup = finalize(archive, connection.close)
    # Exit callbacks run even for live archives. A daemon can still be inside SQLite.
    cleanup.atexit = False
    return cleanup


class ConnectedHistoryArchive:
    def __init__(self, directory, *, legacy_directory=None, cached=False):
        self.archive_dir = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.depth = 0
        open_again(directory / 'connected.sqlite3', directory, lambda: _create(directory / 'connected.sqlite3'), 'The saved history of one chat was damaged. What could still be read is kept, and the chat goes on.',
                   fill=WholeRecords(state='value'))
        self.db = sqlite3.connect(database_address((directory / 'connected.sqlite3').resolve(), 'rwc'), uri=True, timeout=30, check_same_thread=False, factory=MendingConnection)
        # A standalone caller can own the raw connection after letting go
        # of this object. Cache users hold the archive itself. Close those
        # handles on last use without waiting for SQLite's reference cycles.
        self._close_writer = _close_on_release(self, self.db) if cached else self.db.close
        use_wal(self.db)
        self.db.execute('PRAGMA synchronous=FULL')
        self.record_table = 'main.records'
        self.fingerprint_table = 'main.provider_items'
        legacy_db = legacy_directory / 'connected.sqlite3' if legacy_directory else None
        if legacy_db and legacy_db.is_file():
            self.db.execute('ATTACH DATABASE ? AS prior', (database_address(legacy_db.resolve()),))
            # Historical records stay in place. New records and all checkpoints go to the central writer.
            self.db.execute('CREATE TEMP VIEW history_records AS SELECT * FROM main.records UNION ALL SELECT * FROM prior.records')
            self.db.execute('CREATE TEMP VIEW history_items AS SELECT * FROM main.provider_items UNION ALL SELECT * FROM prior.provider_items')
            self.record_table = 'history_records'
            self.fingerprint_table = 'history_items'
        if not self.db.execute('SELECT 1 FROM state WHERE key=?', ('imported',)).fetchone():
            with self.transaction():
                file_source = directory
                if legacy_directory and self.record_table == 'main.records' and (legacy_directory / 'index.json').is_file():
                    file_source = legacy_directory
                if (file_source / 'index.json').is_file():
                    legacy = TurnContext('Historical continuity data for this conversation.', '', archive_dir=file_source)
                    for row in legacy.records:
                        record = legacy._load(row['handle'])
                        self._insert(record, row['handle'])
                if self.record_table == 'history_records':
                    self.db.execute("INSERT OR IGNORE INTO main.state SELECT key,value FROM prior.state WHERE key='connected'")
                if state := _saved(file_source.parent / 'connected.json'):
                    self.set_state(state)
                self.db.execute('INSERT OR IGNORE INTO state VALUES(?,?)', ('imported', 'true'))
        self.reader_lock = threading.Lock()
        self.reader = sqlite3.connect(database_address((directory / 'connected.sqlite3').resolve()),
                                     uri=True, timeout=1, check_same_thread=False, factory=MendingConnection)
        self._close_reader = _close_on_release(self, self.reader) if cached else self.reader.close

    @contextmanager
    def transaction(self):
        with self.lock:
            outer = self.depth == 0
            if outer:
                self.db.execute('BEGIN IMMEDIATE')
            self.depth += 1
            try:
                yield self
                if outer:
                    self.db.commit()
            except BaseException as error:
                if outer:
                    self.db.rollback()
                    if mend(self.archive_dir / 'connected.sqlite3', error):
                        raise PutRight() from error
                raise
            finally:
                self.depth -= 1

    @property
    @_again
    def records(self):
        with self.lock:
            return [{'handle': h, 'role': role, 'error': role in {'failure', 'error'}}
                    for h, role in self.db.execute(f'SELECT handle,role FROM {self.record_table} ORDER BY sequence')]

    @_again
    def has(self, handle):
        with self.lock:
            return self.db.execute(f'SELECT 1 FROM {self.record_table} WHERE handle=?', (str(handle),)).fetchone() is not None

    @_again
    def contents(self):
        """Every step's saved text for one search, oldest first. Nothing is checked here: _load checks the steps shown."""
        with self.lock:
            rows = self.db.execute(f'SELECT handle,sequence,content FROM {self.record_table} ORDER BY sequence').fetchall()
        return [{'handle': handle, 'sequence': sequence, 'content': content} for handle, sequence, content in rows]

    def _insert(self, record, handle=None):
        digest = hashlib.sha256(_encoded(record).encode('utf-8')).hexdigest()
        handle = handle or 't' + str(record['sequence']) + '-' + digest[:16]
        self.db.execute('INSERT OR IGNORE INTO records VALUES(?,?,?,?,?,?,?)',
                        (record['sequence'], handle, record['role'], record['content'],
                         _encoded(record['metadata']), digest, record['metadata'].get('sourceHash')))
        return handle

    @_again
    def remember_many(self, records):
        from .continuity_capsule import _clean, _hash, _json
        handles = []
        with self.transaction():
            seq = self.db.execute(f'SELECT coalesce(max(sequence),0) FROM {self.record_table}').fetchone()[0]
            for role, value, source in records:
                value = _clean(value)
                digest = _hash([role, value, source])
                found = self.db.execute(f'SELECT handle FROM {self.record_table} WHERE source_hash=?', (digest,)).fetchone()
                if found:
                    handles.append(found[0])
                    continue
                seq += 1
                handles.append(self._insert({'sequence': seq, 'role': role, 'content': _json(value),
                    'metadata': {'sourceHash': digest, 'source': _clean(source)}}))
        return handles

    def _load(self, handle):
        if not isinstance(handle, str) or not re.fullmatch(r't[1-9][0-9]*-[a-f0-9]{16}', handle):
            raise ValueError('Invalid history handle')
        with self.lock:
            row = self.db.execute(f'SELECT sequence,role,content,metadata,sha256 FROM {self.record_table} WHERE handle=?', (handle,)).fetchone()
        if row is None:
            raise ValueError('That step does not belong to this chat')
        record = {'sequence': row[0], 'role': row[1], 'content': row[2], 'metadata': json.loads(row[3])}
        digest = hashlib.sha256(_encoded(record).encode('utf-8')).hexdigest()
        if digest != row[4] or not handle.endswith('-' + digest[:16]):
            raise ValueError('History record integrity check failed')
        return record

    @_again
    def read(self, handle, start=0, count=4000):
        if type(start) is not int or start < 0 or type(count) is not int or not 1 <= count <= 16000:
            raise ValueError('offset must be nonnegative and chars must be 1..16000')
        record = self._load(handle)
        text = record['content']
        end = min(len(text), start + count)
        return _encoded({'handle': handle, 'role': record['role'], 'start': start,
                         'totalCharacters': len(text), 'nextStart': end if end < len(text) else None,
                         'text': text[start:end]})

    @_again
    def state(self):
        # WAL readers must not wait behind background capture/provider paging.
        if self.lock._is_owned():
            found = self.db.execute('SELECT value FROM state WHERE key=?', ('connected',)).fetchone()
        else:
            with self.reader_lock:
                found = self.reader.execute('SELECT value FROM state WHERE key=?', ('connected',)).fetchone()
        return json.loads(found[0]) if found else {}

    def set_state(self, state):
        self.db.execute('INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        ('connected', _encoded(state)))

    def shrink_log(self):
        """The first copy of a long chat is one commit, and SQLite's log then keeps the size of the whole chat on disk.
        Give that space back. A reader in the way is never waited for; the next long copy tries again."""
        log = self.archive_dir / 'connected.sqlite3-wal'
        with self.lock:
            try:
                if log.stat().st_size <= LOG_BYTES:
                    return
                self.db.execute('PRAGMA busy_timeout=0')
                try:
                    self.db.execute('PRAGMA main.wal_checkpoint(TRUNCATE)').fetchall()
                finally:
                    self.db.execute('PRAGMA busy_timeout=30000')
            except (OSError, sqlite3.Error):
                pass  # only disk space: the history itself is saved

    def close(self):
        with self.lock, self.reader_lock:
            self._close_reader()
            self._close_writer()
