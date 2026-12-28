"""Small shared decision/outcome record for the existing learning loops.

Original receipts remain authoritative. This bounded index links them; it never
turns a chosen option, process exit or model answer into verified success.
Work never waits for it: a damaged file is set aside and a new one started, and
``advisory`` lets a plan go on when the record cannot be used just then.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
from inspect import signature
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import urllib.request

from .durability import file_transaction
from .project_privacy import database_in_project, plain_tables, time_limit
from .state_recovery import CannotRepair, damaged, database_address, move_aside, open_again, report, say_once, sound, use_wal, watched

log = logging.getLogger(__name__)
MAX_DECISIONS = 2000
MAX_EVENTS = 8000


def now():
    return datetime.now(timezone.utc).isoformat()


def key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:32]


def _on_a_share(path):
    r"""Whether the project lies on a Windows network folder (\\nas\work, a mapped drive once resolved, \\wsl.localhost).
    SQLite's write-ahead log needs memory its users share, which such a folder does not give (sqlite.org/wal.html)."""
    return str(path).startswith('\\\\')


@watched(lambda root, **_: Path(root).resolve() / '.neyvia' / 'learning' / 'results.sqlite3')
@contextmanager
def database(root, *, write=False):
    path = Path(root).resolve() / '.neyvia' / 'learning' / 'results.sqlite3'
    if not database_in_project(path, root):
        say_once(root, path, f'Neyvia does not learn from the work in the folder {path.parents[2].name}, because its record of '
                             'earlier results leads out of that folder, is not an ordinary file or is far too large.')
        if write:
            raise sqlite3.OperationalError(f'{path} leads out of the project, is not an ordinary file or is far too large, so nothing is written there')
        yield None
        return
    if not write and (not path.exists() or not path.stat().st_size):
        yield None
        return
    if path.exists():
        _only_ours(path, root)
        if not write and not path.exists():
            yield None
            return
    if write:
        from .project_privacy import private_folder
        private_folder(path.parent.parent)
        path.parent.mkdir(parents=True, exist_ok=True)
    _whole_or_new(path, root)
    db = sqlite3.connect(path if write else database_address(path), uri=not write, timeout=3 if write else .2)
    db.row_factory = sqlite3.Row
    try:
        if write:
            if not _on_a_share(path):
                use_wal(db, 3)
            db.executescript('''
                CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY, loop TEXT, scope TEXT,
                    question TEXT, options TEXT, chosen TEXT, source TEXT, observed_at TEXT);
                CREATE TABLE IF NOT EXISTS outcomes(id TEXT PRIMARY KEY, decision_id TEXT REFERENCES decisions(id),
                    kind TEXT, evidence TEXT, observed_at TEXT);
                CREATE INDEX IF NOT EXISTS outcome_decision ON outcomes(decision_id);
                CREATE TABLE IF NOT EXISTS memory_state(scope TEXT, id TEXT, digest TEXT,
                    status TEXT, replacement TEXT, observed_at TEXT, PRIMARY KEY(scope,id,digest));
                CREATE TABLE IF NOT EXISTS recall_feedback(id TEXT PRIMARY KEY, scope TEXT, memory_id TEXT,
                    input TEXT, label TEXT, evidence TEXT, observed_at TEXT, delivered INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS recall_scopes(scope TEXT PRIMARY KEY, context TEXT, observed_at TEXT);
                CREATE TABLE IF NOT EXISTS mod_recall(session TEXT, scope TEXT, context TEXT, packet TEXT,
                    observed_at TEXT, PRIMARY KEY(session,scope));
                CREATE TABLE IF NOT EXISTS erased(id TEXT PRIMARY KEY);
            ''')
        elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='decisions'").fetchone():
            yield None  # started again a moment ago: nothing in it yet
            return
        with time_limit(db, 20 if write else 5), db:
            yield db
    finally:
        db.close()


def _only_ours(path, root, what='The record of earlier results', goes_on=' It goes on learning.'):
    """A project can bring this file along, with views, triggers or computed columns that somebody else wrote and that
    never end. Neyvia makes none of these: such a file is set aside as a whole, and learning starts a new one."""
    def ours():
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=3)) as db, time_limit(db, 3):
            try:
                return plain_tables(db)
            except sqlite3.OperationalError as error:
                if 'interrupted' in str(error):
                    return False  # a list of tables that takes seconds to read is not Neyvia's
                raise
    try:
        try:
            made_here = ours()
        except sqlite3.OperationalError:
            if not Path(str(path) + '-journal').exists():
                raise
            # A write was cut off. SQLite puts the file back in order only for somebody who may write.
            with closing(sqlite3.connect(path, timeout=3)) as db:
                db.execute('SELECT count(*) FROM sqlite_master').fetchone()
            made_here = ours()
        if made_here:
            return
        from .cue_memory import close_readers
        close_readers(path)
        with file_transaction(path.with_name(path.name + '.recovery')):
            if not path.exists() or ours():
                return  # another program set it aside while this one waited
            kept = move_aside(path)
    except sqlite3.DatabaseError as error:
        if damaged(error) or 'locked' in str(error) or 'busy' in str(error):
            return  # the next step looks after damage; a busy one waits its turn
        raise
    except OSError as error:
        raise sqlite3.OperationalError(f'{path} was not made by Neyvia and could not be moved aside ({error.strerror or error})') from error
    report(root, path, kept, f'{what} in the folder {path.parents[2].name} came with parts that Neyvia '
                             'never writes, so Neyvia did not use it and started a new one.' + goes_on)


def database_of_ours(path, root, what, after=None):
    """Make sure of one of Neyvia's databases in a project before it is opened for writing, and make its folder."""
    from .project_privacy import private_folder
    private_folder(Path(root) / '.agent_control')
    if not database_in_project(path, root):
        raise sqlite3.OperationalError(f'{path} leads out of the project or is not an ordinary file, so nothing is written there')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _only_ours(path, root, what, '')
        sound(path, root, what + ' was damaged. What could still be read is kept.', after=after)


def _whole_or_new(path, root):
    """A damaged record is kept beside the new one under a dated name, with every row that can still be read copied over."""
    def read():
        if path.exists():
            db = sqlite3.connect(path, timeout=3)
            try:
                db.execute('SELECT count(*) FROM sqlite_master').fetchone()
            finally:
                db.close()
    try:
        open_again(path, root, read, f'The record of earlier results in the folder {path.parents[2].name} was damaged, so Neyvia '
                                     'started a new one with what could still be read. It goes on learning.')
    except CannotRepair:
        raise
    except sqlite3.OperationalError:
        pass  # busy: the use itself waits its turn


class UnknownDecision(ValueError):
    """An outcome of a decision this record does not hold, for example after a damaged one was set aside."""


def advisory(call, *args, default=None, **named):
    """One use of this record by work that must go on without it. A wrong use still raises."""
    try:
        return call(*args, **named)
    except (sqlite3.Error, OSError, UnknownDecision) as error:
        log.warning('The record of earlier results was not used (%s: %s)', type(error).__name__, error)
        return default


def _json(value):
    from .task_memory import _clean
    return json.dumps(_clean(value), ensure_ascii=False, allow_nan=False)


def decide(root, *, loop, question, options, chosen, source, scope='repository', decision_id=None):
    """Idempotent receipt identity; repeated writes must describe the same choice."""
    identity = decision_id or key([loop, scope, source])
    values = (identity, str(loop)[:80], str(scope)[:200], _json(question), _json(options),
              _json(chosen), _json(source), now())
    with database(root, write=True) as db:
        old = db.execute('SELECT * FROM decisions WHERE id=?', (identity,)).fetchone()
        if old and tuple(old)[:-1] != values[:-1]:
            raise ValueError('Decision identity already records a different choice')
        db.execute('INSERT OR IGNORE INTO decisions VALUES(?,?,?,?,?,?,?,?)', values)
        db.execute('DELETE FROM decisions WHERE id IN (SELECT id FROM decisions ORDER BY observed_at DESC LIMIT -1 OFFSET ?)', (MAX_DECISIONS,))
        db.execute('DELETE FROM outcomes WHERE decision_id NOT IN (SELECT id FROM decisions)')
    return identity


def observe(root, decision_id, kind, evidence, *, event_id=None):
    if kind not in {'cited', 'acted', 'ignored', 'contract-passed', 'contract-failed',
                    'promoted', 'rejected', 'blocked', 'survived', 'reverted', 'user-kept', 'completed', 'failed', 'superseded', 'consolidated'}:
        raise ValueError('Unknown learning outcome')
    identity = event_id or key([decision_id, kind, evidence])
    with database(root, write=True) as db:
        if not db.execute('SELECT 1 FROM decisions WHERE id=?', (decision_id,)).fetchone():
            if db.execute('SELECT 1 FROM erased WHERE id=?', (decision_id,)).fetchone():
                return identity  # the person had it forgotten while its work went on, so its end is not kept either
            raise UnknownDecision('Unknown learning decision')
        db.execute('INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?,?)', (identity, decision_id, kind, _json(evidence), now()))
        db.execute('DELETE FROM outcomes WHERE id IN (SELECT id FROM outcomes ORDER BY observed_at DESC LIMIT -1 OFFSET ?)', (MAX_EVENTS,))
    return identity


def read(root, *, loop=None, scope='repository', limit=30, decision_id=None):
    """Bounded read API used by all loops; scope must come from the host."""
    with database(root) as db:
        if db is None:
            return []
        where, args = ['scope=?'], [scope]
        if loop:
            where.append('loop=?'); args.append(loop)
        if decision_id:
            where.append('id=?'); args.append(decision_id)
        args.append(max(1, min(200, int(limit))))
        rows = []
        for raw in db.execute('SELECT * FROM decisions WHERE ' + ' AND '.join(where) + ' ORDER BY observed_at DESC LIMIT ?', args):
            row = dict(raw)
            try:
                for field in ('question', 'options', 'chosen', 'source'):
                    row[field] = json.loads(row[field])
                row['outcomes'] = [{**dict(event), 'evidence': json.loads(event['evidence'])}
                                   for event in db.execute('SELECT * FROM outcomes WHERE decision_id=? ORDER BY observed_at LIMIT 100', (row['id'],))]
            except (ValueError, TypeError):
                continue  # one broken row hides only itself
            rows.append(row)
        return rows


def relevant(root, query, *, scope='repository', limit=3):
    """Small dated examples, shared across loops; never success/authority for a new task."""
    from .memory_recall import words
    terms = words(str(query))
    ranked = []
    for row in read(root, scope=scope, limit=100):
        overlap = len(terms & words(json.dumps([row['question'], row['chosen']], default=str, ensure_ascii=False)))
        if overlap and row['outcomes']:
            ranked.append((overlap, row))
    ranked.sort(key=lambda pair: (pair[0], pair[1]['observed_at']), reverse=True)
    from .chat_reading import from_readable_chats
    ranked = from_readable_chats(ranked, lambda pair: pair[1]['source'], max(1, min(5, limit)))
    return [{'id': r['id'], 'loop': r['loop'], 'asOf': r['observed_at'],
             'question': str(r['question'])[:160], 'chosen': str(r['chosen'])[:240],
             'outcomes': [{'kind': e['kind'], 'asOf': e['observed_at'], 'receiptId': e['id']} for e in r['outcomes'][-2:]],
             'advisoryOnly': True} for _, r in ranked[:max(1, min(5, limit))]]


def memory_states(root, scope):
    with database(root) as db:
        return {(r['id'], r['digest']): dict(r) for r in db.execute(
            'SELECT * FROM memory_state WHERE scope=?', (scope,))} if db is not None else {}


def mark_memories(root, scope, rows):
    with database(root, write=True) as db:
        for row in rows:
            db.execute('INSERT OR REPLACE INTO memory_state VALUES(?,?,?,?,?,?)',
                       (scope, row['id'], row['digest'], row['status'], row.get('replacement', ''), now()))
        db.execute('DELETE FROM memory_state WHERE rowid IN (SELECT rowid FROM memory_state ORDER BY observed_at DESC LIMIT -1 OFFSET 8000)')


def feedback(root, *, scope, memory_id, input, label, evidence):
    identity = key([scope, memory_id, evidence])
    with database(root, write=True) as db:
        db.execute('INSERT OR IGNORE INTO recall_feedback VALUES(?,?,?,?,?,?,?,0)',
                   (identity, scope, memory_id, _json(input), label, _json(evidence), now()))
        db.execute('DELETE FROM recall_feedback WHERE id IN (SELECT id FROM recall_feedback ORDER BY observed_at DESC LIMIT -1 OFFSET 500)')
    return identity


def deliver_feedback(root):
    """Night Shift retries the durable outbox; no inference/encoder load on turn completion."""
    from .laya_instant import store
    with database(root) as db:
        pending = [dict(row) for row in db.execute('SELECT * FROM recall_feedback WHERE delivered=0 ORDER BY observed_at LIMIT 100')] if db else []
    delivered, errors = 0, []
    for row in pending:
        try:
            store(root).learn('memory-relevance:' + row['scope'], json.loads(row['input']), row['label'],
                             'recall:' + row['id'], evidence=json.loads(row['evidence']),
                             weight=.25 if row['label'] == 'ignore' else 1)
            with database(root, write=True) as db:
                db.execute('UPDATE recall_feedback SET delivered=1 WHERE id=?', (row['id'],))
            delivered += 1
        except (OSError, ValueError, ImportError, sqlite3.Error) as exc:
            errors.append(type(exc).__name__ + (': ' + str(exc) if str(exc).startswith('Proof authority') else ''))
            break
    if delivered:
        executable = store(root)
        with executable.lock:
            executable.refresh()
            rows = [r for r in executable.rows if r['domain'].startswith('memory-relevance:')]
        old = dict.fromkeys(row['source'] for row in sorted(rows, key=lambda r: r['at'])[:-500])
        # In one call and without the lock where LAYA takes many sources: every call rewrites its files.
        many = any(p.kind is p.VAR_POSITIONAL for p in signature(executable.forget).parameters.values())
        for sources in ([tuple(old)] if old else []) if many else ((source,) for source in old):
            executable.forget(*sources)
    return {'delivered': delivered, 'pending': len(pending) - delivered, 'errors': errors}


def register_scope(context):
    """Server-selected scopes, for the existing background maintenance worker."""
    from dataclasses import asdict
    identity = key(list(context.identity))
    with database(context.project_path, write=True) as db:
        db.execute('INSERT OR REPLACE INTO recall_scopes VALUES(?,?,?)',
                   (identity, json.dumps(asdict(context), default=str), now()))
        db.execute('DELETE FROM recall_scopes WHERE scope IN (SELECT scope FROM recall_scopes ORDER BY observed_at DESC LIMIT -1 OFFSET 100)')


def remember_mod_packet(context, packet):
    """Keep only feedback references until the existing Claude mod reports its answer."""
    from dataclasses import asdict
    minimal = {k: packet[k] for k in ('decisionId', 'feedbackRecords')}
    with database(context.root, write=True) as db:
        db.execute('INSERT OR REPLACE INTO mod_recall VALUES(?,?,?,?,?)',
                   (context.source_id, key(list(context.identity)), json.dumps(asdict(context), default=str),
                    json.dumps(minimal), now()))
        db.execute('DELETE FROM mod_recall WHERE rowid IN (SELECT rowid FROM mod_recall ORDER BY observed_at DESC LIMIT -1 OFFSET 100)')


def finish_mod_turn(root, session, answer, complete=True):
    from .cue_memory import MemoryContext
    from .memory_intelligence import finish_turn
    with database(root, write=True) as db:
        pending = [dict(row) for row in db.execute('SELECT * FROM mod_recall WHERE session=?', ('claude-code:' + session,))]
        db.execute('DELETE FROM mod_recall WHERE session=?', ('claude-code:' + session,))
    for row in pending:
        context = MemoryContext(**json.loads(row['context']))
        finish_turn(context, json.loads(row['packet']), {'runId': row['observed_at'] + ':' + session,
                    'state': 'completed' if complete else 'failed'}, answer, answer_complete=False)
        from .task_memory_maintenance import schedule
        schedule(context.project_path, 'recall')
    return {'packets': len(pending), 'absenceSignal': 'not inferred from truncated mod answer'}


# What LAYA was taught. Its settings, its log and perhaps its model are in the same folder, and stay.
LAYA_LEARNED = ('outcomes', 'route-outcomes', 'browser-outcomes', 'improve', 'glance-images', 'calibration', 'heads', 'decisions.jsonl')


def forget_everything(root):
    """The person's own button: what LAYA learned in this workspace, and this record of results. No tool leads here.

    Their notes, the answers they gave (such as which websites may open) and LAYA itself stay."""
    root = Path(root).resolve()
    folder, counts, left = root / '.neyvia' / 'laya', {}, []

    def step(name, forget, what):
        try:
            counts[name] = forget()
        except (OSError, ValueError, ImportError, sqlite3.Error):
            left.append(what)
    # The files first: what still waits in them would be taught again.
    step('files', lambda: sum(_delete(folder / name) for name in LAYA_LEARNED), "some of LAYA's files")
    step('lessons', lambda: _forget_lessons(root), "LAYA's lessons")
    step('memory', lambda: _forget_service(root, folder), "LAYA's own memory")
    step('results', lambda: _forget_results(root), 'the record of results')
    return {'ok': not left, 'lessons': counts.get('lessons', 0), 'results': counts.get('results', 0), 'left': left,
            'message': 'LAYA forgot everything it learned in this workspace.' if not left else
                       'This could not be forgotten: ' + ', '.join(left) + '. Close other Neyvia windows and try again.'}


def _delete(path):
    """Delete a file or folder, never through a link. A program that just stopped can hold its file for a moment."""
    from .neyvia_browser import remove_owned_tree
    if not os.path.lexists(path):
        return 0
    for _ in range(10):
        remove_owned_tree(path)
        if not os.path.isdir(path) or os.path.islink(path):
            try:
                os.unlink(path)
            except OSError:
                pass
        if not os.path.lexists(path):
            return 1
        time.sleep(.3)
    raise OSError('Still in use: ' + str(path))


def _wipe_free_space(connect):
    """Deleted text must not stay readable in the file. Another program that reads it now can hold this up; then SQLite
    has at least overwritten the rows."""
    for statement in ('VACUUM', 'PRAGMA wal_checkpoint(TRUNCATE)'):
        try:
            db = connect()
            try:
                db.execute(statement).fetchall()
            finally:
                db.close()
        except sqlite3.OperationalError:
            pass


def _forget_lessons(root):
    """Every lesson goes. A mark for each source stays: other running copies drop their lessons by it, and a label file
    that is still there is not read again."""
    from . import laya_instant
    from .runs_root import runs_root
    memory = laya_instant.store(str(root))
    mark = getattr(laya_instant, '_mark', str)
    inbox = Path(os.environ.get('NEYVIA_INSTANT_LABELS') or runs_root() / 'laya-labels')
    with memory.lock:
        memory.refresh()
        count = len(memory.rows)
        sources = {mark(source) for source in (*(row['source'] for row in memory.rows), *memory.forgotten,
                                               *(str(path.resolve()) for path in inbox.glob('*.jsonl')))}
        if not sources:
            return 0
        with memory.connect() as db:
            db.execute('PRAGMA secure_delete=ON')
            last = db.execute('SELECT max(id) FROM events').fetchone()[0] or 0
            db.executemany('INSERT INTO events(body) VALUES (?)', [(json.dumps(
                {'kind': 'forget', 'source': source, 'at': time.time()}, sort_keys=True, separators=(',', ':')),) for source in sorted(sources)])
            db.execute('DELETE FROM events WHERE id<=?', (last,))
        _wipe_free_space(lambda: sqlite3.connect(memory.path, timeout=2))
        memory.refresh()
    return count


def _forget_service(root, folder):
    from . import laya_host
    if os.environ.get('NEYVIA_LAYA_URL'):
        raise ValueError('That service belongs to the person, and Neyvia does not empty it')
    host, url = laya_host.host_for(), laya_host.current_url()
    if url and hasattr(laya_host, 'proven'):  # a LAYA that forgets by itself, older copies included
        found = laya_host.proven(root, timeout_s=2)  # its key must not go to a program that took its port
        request = urllib.request.Request(found['url'] + '/v1/forget', b'{"everything": true}',
                                         {'Content-Type': 'application/json', 'X-LAYA-Key': found['token']})
        with laya_host._LOOPBACK.open(request, timeout=20) as response:
            if json.load(response).get('forgotten') is not True:
                raise ValueError('LAYA did not confirm that it forgot')
        return 1
    running = host is not None and host.process is not None
    if url and not running:
        raise ValueError('Another program runs this LAYA')
    if running:
        laya_host.stop()
    try:
        return sum(_delete(path) for path in list(folder.glob('system[12].*')))
    finally:
        if running:
            laya_host.restart(root)


def _forget_results(root):
    """Marks that a note is out of date stay: they are about the person's notes, and hold no text."""
    with database(root) as db:
        if db is None:
            return 0
    with database(root, write=True) as db:
        db.execute('PRAGMA secure_delete=ON')
        count = db.execute('SELECT count(*) FROM decisions').fetchone()[0]
        db.execute('INSERT OR IGNORE INTO erased SELECT id FROM decisions')
        db.execute('DELETE FROM erased WHERE rowid IN (SELECT rowid FROM erased ORDER BY rowid DESC LIMIT -1 OFFSET ?)', (MAX_DECISIONS,))
        for table in ('outcomes', 'decisions', 'recall_feedback', 'mod_recall'):
            db.execute('DELETE FROM ' + table)
    _wipe_free_space(lambda: sqlite3.connect(root / '.neyvia' / 'learning' / 'results.sqlite3', timeout=2))
    return count
