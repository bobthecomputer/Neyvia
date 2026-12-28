"""Bounded durable judge ledger, not a second trajectory recorder."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from ..chat_sharing import clean
from ..kept_databases import database
from ..state_recovery import database_address, in_order, use_wal

MAX_RUNS = 100
MAX_ENTRIES = 48  # 12 normal calls and at most two contests each, plus unavailable/budget receipts.


def public(entry):
    return {key: value for key, value in entry.items() if key not in {'fingerprints', 'trajectory', 'personMessages', 'checks', 'proposedAnswer'}}


def recorded_runs(root):
    """Read-only replay source; never reinterpret judge checkpoints as versions."""
    path = (Path(root) / '.neyvia/judge/ledger.sqlite3').resolve()
    if not path.is_file():
        return []
    with sqlite3.connect(database_address(path), uri=True) as db:
        rows = db.execute('SELECT run,data FROM entries ORDER BY at').fetchall()
    grouped = {}
    for run_id, data in rows:
        grouped.setdefault(run_id, []).append(public(json.loads(data)))
    return [{'runId': run_id, 'entries': entries} for run_id, entries in grouped.items()]


class Store:
    def __init__(self, root):
        self.path = Path(root) / '.neyvia' / 'judge' / 'ledger.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute('PRAGMA auto_vacuum=INCREMENTAL')
            use_wal(db)
            db.execute('PRAGMA max_page_count=60000')  # ~240 MB hard disk bound for this ledger.
            db.executescript('''
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, session TEXT NOT NULL, at REAL NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 0, cost REAL NOT NULL DEFAULT 0, exhausted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, run TEXT NOT NULL, session TEXT NOT NULL,
                    at REAL NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS judge_entries_run ON entries(run,at);
                CREATE INDEX IF NOT EXISTS judge_entries_session ON entries(session,at);
            ''')

    @in_order(lambda self: (self.path, self.path.parents[2]), 'The record of how Neyvia judged earlier work was damaged. What could still be read is kept.',
              after=lambda self: self.__init__(self.path.parents[2]))
    @contextmanager
    def db(self):
        def opened(**options):
            db = sqlite3.connect(self.path, timeout=.2, **options)
            db.row_factory = sqlite3.Row
            return db

        with database(self.path, opened) as db:
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def reserve(self, run, session, settings):
        """Reserve a call and its entire permitted cost before dispatch; atomic across concurrent tool calls."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO runs(id,session,at) VALUES (?,?,?)', (run, session, time.time()))
            row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
            remaining = settings['maxCostUsd'] - row['cost']
            if row['calls'] >= settings['maxCalls'] or remaining < .005:
                first = not row['exhausted']
                db.execute('UPDATE runs SET exhausted=1 WHERE id=?', (run,))
                return None, first
            allowance = min(.10, remaining)
            db.execute('UPDATE runs SET calls=calls+1,cost=cost+?,at=? WHERE id=?', (allowance, time.time(), run))
            return allowance, False

    def ensure(self, run, session):
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO runs(id,session,at) VALUES (?,?,?)', (run, session, time.time()))

    def settle(self, run, allowance, actual):
        # Unknown provider cost keeps the full reservation; never pretend unknown usage was free.
        charge = max(0, actual) if isinstance(actual, (int, float)) else allowance
        with self.db() as db:
            db.execute('UPDATE runs SET cost=MAX(0,cost-?+?) WHERE id=?', (allowance, charge, run))

    def append(self, entry):
        # The record of a check keeps the work it read, never a key or password that stood in it. Step hashes stay as they are.
        encoded = json.dumps({**clean(entry), **{key: entry[key] for key in ('fingerprints', 'stepIndex') if key in entry}},
                             ensure_ascii=False)
        if len(encoded.encode()) > 900_000:
            raise ValueError('judge ledger entry exceeds its hard size bound')
        with self.db() as db:
            db.execute('INSERT INTO entries VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                       'run=excluded.run,session=excluded.session,data=excluded.data',
                       (entry['id'], entry['runId'], entry['sessionId'], time.time(), encoded))
            db.execute("DELETE FROM runs WHERE id LIKE 'unresolved-%' AND id NOT IN (SELECT DISTINCT run FROM entries)")
            db.execute('DELETE FROM entries WHERE run=? AND id NOT IN (SELECT id FROM entries WHERE run=? ORDER BY at DESC LIMIT ?)',
                       (entry['runId'], entry['runId'], MAX_ENTRIES))
            db.execute('DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY at DESC LIMIT ?)', (MAX_RUNS,))
            db.execute('DELETE FROM entries WHERE run NOT IN (SELECT id FROM runs)')
            db.execute('PRAGMA incremental_vacuum(64)')

    def entry(self, identity):
        with self.db() as db:
            row = db.execute('SELECT data FROM entries WHERE id=?', (identity,)).fetchone()
        return json.loads(row['data']) if row else None

    def mutate(self, identity, change):
        """Update delivery metadata without overwriting another thread's verdict or acknowledgement."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT data FROM entries WHERE id=?', (identity,)).fetchone()
            if row is None:
                return None
            entry = json.loads(row['data'])
            change(entry)
            encoded = json.dumps(entry, ensure_ascii=False)
            if len(encoded.encode()) > 900_000:
                raise ValueError('judge ledger entry exceeds its hard size bound')
            db.execute('UPDATE entries SET data=? WHERE id=?', (encoded, identity))
        return entry

    def pending_sessions(self):
        with self.db() as db:
            return {row['session'] for row in db.execute(
                "SELECT DISTINCT entries.session FROM entries,json_each(entries.data,'$.pendingSteers') AS pending "
                "WHERE json_extract(pending.value,'$.state')='pending'")}

    def entries(self, *, run='', session='', raw=False):
        clause, value = ('run', run) if run else ('session', session)
        if not value:
            return []
        with self.db() as db:
            rows = db.execute('SELECT data FROM entries WHERE ' + clause + '=? ORDER BY at DESC LIMIT ?', (value, MAX_ENTRIES)).fetchall()
        entries = [json.loads(row['data']) for row in reversed(rows)]
        return entries if raw else [public(entry) for entry in entries if entry.get('phase') not in {'requested', 'judging'}]

    def reserve_contest(self, entry, verdict_id):
        """Count and persist a contest round in one transaction across host/MCP processes."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            count = db.execute("SELECT count(*) FROM entries WHERE json_extract(data,'$.contestOf')=?", (verdict_id,)).fetchone()[0]
            if count >= 2:
                return None
            entry.update(contestOf=verdict_id, round=count + 1)
            changed = db.execute('UPDATE entries SET data=? WHERE id=?',
                                 (json.dumps(entry, ensure_ascii=False), entry['id'])).rowcount
            if changed != 1:
                raise ValueError('contest request receipt is no longer retained')
            return count + 1

    def rounds(self, verdict_id):
        with self.db() as db:
            return db.execute("SELECT count(*) FROM entries WHERE json_extract(data,'$.contestOf')=?", (verdict_id,)).fetchone()[0]

    def budget(self, run):
        with self.db() as db:
            row = db.execute('SELECT calls,cost,exhausted FROM runs WHERE id=?', (run,)).fetchone()
        return {'calls': row['calls'], 'costUsd': round(row['cost'], 6), 'exhausted': bool(row['exhausted'])} if row else {'calls': 0, 'costUsd': 0, 'exhausted': False}
