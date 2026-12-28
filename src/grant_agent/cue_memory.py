"""Private cue memory. The caller must supply a server-bound scope, never tool args.

Legacy retrieval and mission working memory intentionally retain their contracts.
This store persists small claims and content-free lifecycle receipts, not chats.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG
import threading
import time
import uuid

from .state_recovery import PutRight, database_address, mending, repeats, watched


BOUND_MEMORY = ContextVar('neyvia_bound_memory', default=None)
KINDS = ('fact', 'preference', 'procedure', 'pitfall', 'intent', 'map', 'decision')
CUE_FIELDS = ('intent', 'app', 'layer', 'files', 'task', 'entities')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def lesson_expiry():
    return (datetime.now(timezone.utc) + timedelta(days=90)).isoformat().replace('+00:00', 'Z')


def auto_lesson(row):
    """Include older automatic pitfalls. A person editing a row takes control of its lifetime."""
    return row.get('kind') == 'pitfall' and (row.get('provenance') or {}).get('kind') == 'chat_capture'


class MemoryRefusal(ValueError):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.status = code, status


READ_WAIT_SECONDS = 5.0    # how long a read waits for another program's write, the same as a write does (connect)
WATCH_WAIT_SECONDS = .25   # the repeated look during a running turn: it comes back a moment later anyway
BUSY_WAIT_SECONDS = 30.0   # how long a message that has not gone out yet waits for a busy memory file


def file_busy(error):
    """True when another program or chat is writing the file right now. It says nothing about what the file holds."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, 'sqlite_errorcode', None)
    return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) if code else ' is locked' in str(error)


def patiently(call, *, seconds=None, stopped=None):
    """``call()``, tried again while its memory file is busy: what goes out next needs a real answer from it."""
    until = time.monotonic() + (BUSY_WAIT_SECONDS if seconds is None else seconds)
    while True:
        try:
            return call()
        except sqlite3.OperationalError as error:
            if not file_busy(error):
                raise
            if time.monotonic() > until or stopped is not None and stopped():
                raise MemoryRefusal('memory_busy', "Neyvia's memory file was in use by another program for too long, so your "
                                                   'message was not sent. Try again in a minute.', 503) from error
        time.sleep(.1)


# Neyvia's private folder for a chat started with no folder (neyvia_chat_folders / the composer's "No folder").
PRIVATE_CHAT_FOLDER = re.compile(r'[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}$', re.I)


@dataclass(frozen=True)
class MemoryContext:
    root: Path
    owner: str
    project_path: Path
    source_id: str = ''
    source_kind: str = 'agent_suggestion'
    explicit_write: bool = False
    provider_export_authorized: bool = False
    channel: str = 'local'

    def __post_init__(self):
        if not self.owner or not isinstance(self.owner, str):
            raise MemoryRefusal('memory_scope_unbound', 'Memory needs an authenticated user.', 403)
        object.__setattr__(self, 'root', Path(self.root).resolve())
        object.__setattr__(self, 'project_path', Path(self.project_path).resolve())
        object.__setattr__(self, 'owner', self.owner.casefold())

    @property
    def place(self):
        """The folder the memory is filed under. For the folder Neyvia's data moved out of, that is the data folder: a
        chat that began there and the person's memory outside any project stay one."""
        from .memory_scope import place_of
        return place_of(self.root, self.project_path)

    @property
    def project(self):
        from .memory_scope import repository_scope
        place = self.place
        if PRIVATE_CHAT_FOLDER.search(str(place)):
            # A "No folder" chat runs in its own private folder (.neyvia/chats/<id>). Those chats share one memory, the
            # person's memory outside any project: before, a line said in one of them never reached the next.
            return fingerprint(str(place.parent).casefold())[:24]
        return repository_scope(str(place)) or fingerprint(str(place).casefold())[:24]

    @property
    def identity(self):
        return self.owner, self.project


def require_context(context=None):
    context = context or BOUND_MEMORY.get()
    if not isinstance(context, MemoryContext):
        raise MemoryRefusal('memory_scope_unbound', "Neyvia's memory is not open to this run, so nothing was looked up or saved. Go on without it.", 403)
    return context


def agent_context(context=None):
    """An agent's own memory tool call. Memory is a tool the agent uses: what it saves is active at once and may be
    shared with its provider, and it stays in the Memory panel so the person can correct or forget it."""
    return replace(require_context(context), source_kind='agent', explicit_write=False, provider_export_authorized=True)


# The host's own writers: what they change is Neyvia adapting, not the person taking something back.
AUTOMATIC_WRITERS = frozenset(('agent', 'chat_capture', 'project_map', 'learned_rules', 'project_brief', 'task_outcome'))
MAX_REFRESHES = 200
CLOSED = ("This chat still holds something that was corrected or forgotten in Neyvia's memory since. "
          'Start a new chat to go on without it.')


def _given_as(item):
    """How a chat was given a memory; a memory's own row, whose kind is "fact" or "map", is its text."""
    return item['kind'] if item.get('kind') in ('said', 'name') else 'text'


def given_in(value):
    """What an answer of a memory tool gives its reader: the text or only the name of each memory in it."""
    found = {}

    def add(identity, revision, kind):
        if re.fullmatch(r'mem_[0-9a-f]{32}', str(identity)):
            old = found.get(identity)
            if (old is None or kind == 'text' and old['kind'] != 'text'
                    or kind == old['kind'] and old['revision'] is None and type(revision) is int):
                found[identity] = {'id': identity, 'revision': revision if type(revision) is int else None, 'kind': kind}

    def look(part):
        if isinstance(part, dict):
            # A full memory, what the past-work views show of one (memory_ladder), or what the agent itself just saved.
            words = {'content', 'approach', 'entry'} & part.keys() or part.get('status') in ('active', 'pending')
            add(part.get('id'), part.get('revision'), 'text' if words else 'name')
            for inner in part.values():
                look(inner)
        elif isinstance(part, (list, tuple)):
            for inner in part:
                look(inner)
        elif isinstance(part, str):
            for identity, revision in re.findall(r'\b(mem_[0-9a-f]{32}) r(\d+) ', part):
                add(identity, int(revision), 'text')
            for identity in re.findall(r'\bmem_[0-9a-f]{32}\b', part):
                add(identity, None, 'name')
    look(value)
    return list(found.values())


class Generation(int):
    """A project's memory generation which also carries the general-preferences generation it was read with.

    It is an ordinary number everywhere else. ``general`` lets the fence compare a general correction with what the
    chat really had; a plain number (an older binding) keeps the conservative comparison.
    """
    general = None

    def __new__(cls, value, general=None):
        self = super().__new__(cls, value)
        self.general = general
        return self


def writes_active(context):
    return context.explicit_write or context.source_kind in ('agent', 'chat_capture')


# Words, and signs like those of C++, C# or -5, that make another matter of a subject when they come or go.
_TURNS = frozenset("""no not never none nor cannot without except stop avoid instead old former previous obsolete outdated deprecated
    cancelled canceled wrong ne pas jamais sans sauf aucun aucune ancien ancienne obsol\u00e8te kein keine keinen nicht nie niemals ohne
    alt alte alter altes veraltet sin nunca excepto antiguo antigua anterior non mai senza vecchio vecchia niet geen nooit zonder oud
    oude n\u00e3o nunca sem antigo antiga""".split())
_TURNING_SIGNS = re.compile(r"""n['\u2019]t\b|-(?=\d)|[^\w\s.,:;!?()\[\]'"\u2019\u201c\u201d\u00ab\u00bb\u2013\u2014-]""", re.I)


def _still_says(previous, row):
    """Whether the person saved a memory again without taking anything of it back: the same words, kind and permission,
    with other cues, another expiry or a clearer subject. A subject that lost a word, or got a "not", names another thing."""
    if not previous or any(previous.get(name) != row.get(name) for name in ('content', 'kind', 'exportPolicy', 'status')):
        return False
    if previous['key'] == row['key']:
        return True
    from .search_words import pieces
    was, now_, said = (pieces(text) for text in (previous['key'], row['key'], row['content']))
    if (was ^ now_) & _TURNS or sorted(_TURNING_SIGNS.findall(previous['key'])) != sorted(_TURNING_SIGNS.findall(row['key'])):
        return False
    return not any(word for word in was - now_ - said if not any(  # "adress" became "address", "client" "clients"
        word[0] == other[0] and word.isalpha() and other.isalpha() and SequenceMatcher(None, word, other).ratio() >= .9 for other in now_))


# A file or folder changed this recently may change again inside the same file-system timestamp tick, so its
# stamp cannot prove "unchanged" yet (the racy-git rule); such reads are simply not cached.
_RACY_NS = 2_000_000_000
_FENCE_LOCK = threading.Lock()
_FENCE_ROOTS = {}   # root as given -> resolved legacy store path; launcher setting -> task-memory folder
_FENCE_DIRS = {}    # storage directory -> (stamp, cue store paths)
_FENCE_ROWS = {}    # (store path, user) -> (stamp, sessions bound by other accounts)


def _fence_stamp(path, *sidecars):
    """(mtime, size) of a store and its WAL; None while it changed too recently to trust; 'missing' when the store
    is absent or not a regular file."""
    parts = []
    for name in (path, *sidecars):
        try:
            stat = os.stat(name)
        except FileNotFoundError:
            if name == path:
                return 'missing'
            parts.append(None)
            continue
        if name == path and not S_ISREG(stat.st_mode):
            return 'missing'
        parts.append((stat.st_mtime_ns, stat.st_size))
    if time.time_ns() - max(part[0] for part in parts if part) < _RACY_NS:
        return None
    return tuple(parts)


def _fence_stores(directory):
    """The cue stores in the task-memory folder, listed again only when the folder's own stamp changes."""
    try:
        stamp = os.stat(directory).st_mtime_ns
    except FileNotFoundError:
        return ()
    with _FENCE_LOCK:
        cached = _FENCE_DIRS.get(directory)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        with os.scandir(directory) as entries:
            found = tuple(sorted(Path(entry.path) for entry in entries
                                 if entry.name.lower().startswith('cues-') and entry.name.lower().endswith('.sqlite3')))
    except FileNotFoundError:
        return ()
    if time.time_ns() - stamp >= _RACY_NS:
        with _FENCE_LOCK:
            _FENCE_DIRS[directory] = (stamp, found)
    return found


def _fence_directory():
    """task_memory.storage_directory(), resolved once per launcher setting rather than on every fence read."""
    key = (os.environ.get('NEYVIA_TASK_MEMORY_ROOT'), os.environ.get('SYNTELOS_TASK_MEMORY_ROOT'), os.environ.get('USERPROFILE'),
           os.environ.get('HOME'))
    with _FENCE_LOCK:
        found = _FENCE_ROOTS.get(key)
    if found is None:
        from .task_memory import storage_directory
        found = str(storage_directory())
        with _FENCE_LOCK:
            _FENCE_ROOTS[key] = found
    return found


_BINDINGS = [0]  # bumped after this process binds a chat to private memory; open event streams re-read the fence


def binding_changed():
    with _FENCE_LOCK:
        _BINDINGS[0] += 1


def bindings_version():
    return _BINDINGS[0]


def _pc_owner(root):
    """Who runs the chats on this PC, in lower case: only this account starts a chat or sends to one."""
    try:
        saved = json.loads((Path(root) / '.agent_control/neyvia_web_admin.json').read_text(encoding='utf-8-sig'))
        return str(saved.get('username') or 'admin').casefold()
    except (OSError, ValueError, AttributeError):
        return 'admin'


def _chats_of(root, path):
    """The chats (and first turns still without a chat id) that ran in the project whose memory is in ``path``."""
    from contextlib import closing
    from .memory_scope import repository_scope
    runs = Path(root).resolve() / '.agent_control/connected_chats.sqlite3'
    if not runs.is_file():
        return set()
    wanted = path.name[len('cues-'):-len('.sqlite3')] if path.name.lower().startswith('cues-') else None
    if wanted == 'private':
        wanted = None  # an isolated host keeps everything outside a repository there
    with closing(sqlite3.connect(database_address(runs), uri=True, timeout=5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='connected_session_runs'").fetchone():
            return set()
        rows = db.execute("SELECT DISTINCT session_key, CASE WHEN json_valid(data) THEN json_extract(data,'$.sessionId') END,"
                          " CASE WHEN json_valid(data) THEN json_extract(data,'$.workspaceRoot') END, run_id"
                          ' FROM connected_session_runs').fetchall()
    found = set()
    for key, session, folder, run in rows:
        # A folder that is gone names no repository any more: its chats are kept back too.
        if folder and Path(folder).is_dir() and repository_scope(folder) != wanted:
            continue
        found.update(name for name in (key, session, 'pending:' + run) if name)
    return found


def _memory_damaged(path):
    def sentence(copied):
        from contextlib import closing
        project = ''
        try:
            with closing(sqlite3.connect(path, timeout=5)) as db:
                row = db.execute('SELECT path FROM scopes LIMIT 1').fetchone()
                project = Path(row[0]).name if row else ''
        except (sqlite3.Error, TypeError):
            pass
        about = f'of the project {project}' if project else 'of one project'
        return (f"Neyvia's memory {about} was damaged, and what could still be read is kept. "
                'Look in the Memory panel and tell Neyvia again what is missing.')
    return sentence


def _count_as_given(db, root, path):
    chats, owner = _chats_of(root, path), _pc_owner(root)
    db.executemany("INSERT OR IGNORE INTO sessions VALUES(?,'recovered',?,0)", [(owner, chat) for chat in sorted(chats)])


def _look_after(root, path):
    """Put a damaged memory store aside and go on with what can still be read. Which chats were given private memory may
    be lost with it, so every chat of that project counts as given: other accounts never see one because of the damage."""
    from contextlib import closing
    from . import state_recovery

    def keep_private(_, fresh):
        with closing(sqlite3.connect(fresh)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS sessions(owner TEXT,project TEXT,session TEXT,generation INTEGER,PRIMARY KEY(owner,project,session))')
            _count_as_given(db, root, path)
            db.commit()
    if state_recovery.sound(path, root, _memory_damaged(path), fill=state_recovery.WholeRecords(keep_private, memories='data'), after=lambda: CueMemoryStore._ready.clear()):
        binding_changed()


def _bound_elsewhere(root, path, owner):
    """The chats this store gave private memory of another account than ``owner``."""
    from contextlib import closing
    from . import state_recovery
    for again in (True, False):
        _look_after(root, path)
        try:
            with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                    # Its first chat was cut off before the tables were there, or a power cut emptied it.
                    return frozenset() if owner == _pc_owner(root) else frozenset(_chats_of(root, path))
                return frozenset(row[0] for row in db.execute('SELECT DISTINCT session FROM sessions WHERE owner<>?', (owner,)))
        except sqlite3.DatabaseError as error:
            if not again or not state_recovery.damaged(error):
                raise
            state_recovery.look_again(path)


def private_sessions(root, user):
    """Server-only account fence for chats which received private memory.

    This reads content-free bindings; legacy unbound chats keep their policy.
    A store is read again only when it (or its WAL) changed, and the folder is listed again only when it changed,
    so the fence costs a few stat calls on the hot paths (each SSE event, each chat list) instead of a folder glob
    and a database open per store (2 Nov: 1361-entry folder, 1242 of 5515 live samples).
    """
    # Session fences must cover foreign project repos too, whose claims now live
    # in separate canonical stores. Read only content-free binding rows.
    with _FENCE_LOCK:
        legacy = _FENCE_ROOTS.get(root)
    if legacy is None:
        legacy = Path(root).resolve() / '.agent_control/private_memory/store.sqlite3'
        with _FENCE_LOCK:
            if len(_FENCE_ROOTS) > 64:
                _FENCE_ROOTS.clear()
            _FENCE_ROOTS[root] = legacy
    paths = {legacy, *_fence_stores(_fence_directory())}
    owner = str(user).casefold()
    found = set()
    for path in paths:
        stamp = _fence_stamp(str(path), str(path) + '-wal')
        if stamp == 'missing':
            continue
        key = (str(path), owner)
        with _FENCE_LOCK:
            cached = _FENCE_ROWS.get(key)
        if stamp is not None and cached is not None and cached[0] == stamp:
            found.update(cached[1])
            continue
        try:
            rows = _bound_elsewhere(root, path, owner)
        except (sqlite3.Error, OSError):
            # This one store cannot be read now (another program holds it, or its folder refuses). Only the chats of its
            # own project are kept back, and only from accounts that do not run the chats of this PC.
            found.update(cached[1] if cached is not None else ())
            if owner != _pc_owner(root):
                found.update(_chats_of(root, path))
            continue
        found.update(rows)
        if stamp is not None:
            with _FENCE_LOCK:
                if len(_FENCE_ROWS) > 512:
                    _FENCE_ROWS.clear()
                _FENCE_ROWS[key] = (stamp, rows)
    return found | _under_this_id(root, found)


def _under_this_id(root, chats):
    """The same chats under the id this computer has now: a chat that is private stays so when the id it was bound under
    is an earlier one of this computer, or that of the computer the folder was copied from."""
    if not chats:
        return set()
    from .external_chat_inventory import _host
    here = _host(root)['deviceId']
    parts = (str(chat).split(':', 3) for chat in chats)
    return {':'.join((part[0], part[1], here, part[3])) for part in parts if len(part) == 4 and part[0] == 'external'}


def text(body, key, maximum, required=True):
    value = body.get(key, '')
    if not isinstance(value, str) or len(value) > maximum or required and not value.strip():
        raise MemoryRefusal('invalid_memory', f'{key} must be text of at most {maximum} characters.', 400)
    return value.strip()


def claim_fields(body):
    key, content = text(body, 'key', 160), text(body, 'content', 2000)
    kind = body.get('kind', 'fact')
    if kind not in KINDS:
        raise MemoryRefusal('invalid_memory', 'Choose fact, preference, procedure, pitfall, intent, map or decision.', 400)
    if kind == 'pitfall':
        from .memory_capture import sensitive
        if sensitive(key) or sensitive(content) or sensitive(canonical(body.get('cues'))):
            raise MemoryRefusal('sensitive_memory', 'Keep private correspondence and credentials outside lessons.', 400)
    if kind == 'intent' and len(content) > 400:
        raise MemoryRefusal('invalid_memory', 'Sticky intent notes must stay short (400 characters).', 400)
    # Explicitly labelled credentials and common credential formats are refused,
    # including manually taught credentials; this is not a general PII classifier.
    if re.search(r'(?i)(?:password|passwd|api.?key|access.?token|private.?key|bearer\s+|sk-[a-z0-9]{16}|-----BEGIN.*PRIVATE)', key + '\n' + content):
        raise MemoryRefusal('sensitive_memory', 'Keep credentials in protected storage, outside memory.', 400)
    cues = body.get('cues', {'intent': [key]})
    if not isinstance(cues, dict) or set(cues) - set(CUE_FIELDS):
        raise MemoryRefusal('invalid_cues', 'Use intent, app, layer, files, task or entities cues.', 400)
    normalized = {}
    for field, values in cues.items():
        if not isinstance(values, list) or len(values) > 12 or any(not isinstance(v, str) or not v.strip() or len(v) > 160 for v in values):
            raise MemoryRefusal('invalid_cues', 'Each cue is a short string; at most 12 per field.', 400)
        if field == 'files' and any(Path(v).is_absolute() or '..' in v.replace('\\', '/').split('/') for v in values):
            raise MemoryRefusal('invalid_cues', 'File cues must stay relative to this project.', 400)
        normalized[field] = list(dict.fromkeys(v.strip().casefold() for v in values))
    if not any(normalized.values()):
        raise MemoryRefusal('invalid_cues', 'Give the memory at least one situation cue.', 400)
    expiry = body.get('expiresAt')
    if expiry is not None:
        try:
            parsed = datetime.fromisoformat(expiry.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                raise ValueError()
            expiry = parsed.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
        except (AttributeError, TypeError, ValueError):
            raise MemoryRefusal('invalid_expiry', 'Use an expiry date with timezone.', 400) from None
    export = body.get('exportPolicy', 'local')
    if export not in ('local', 'provider'):
        raise MemoryRefusal('invalid_memory', 'Choose local or provider context.', 400)
    from .memory_facts import fields
    return {'key': key, 'content': content, 'kind': kind, 'cues': normalized, 'expiresAt': expiry, 'exportPolicy': export,
            **fields(body)}



_READERS = {}
_READERS_LOCK = threading.Lock()


@contextmanager
def read_database(path, *, required=False, wait=READ_WAIT_SECONDS):
    """Bounded reusable read handles, never cached rows or permission decisions.

    Each transaction ends before reuse, so corrections are visible to the next
    query. Replacing a database file changes the inode and opens a new handle.
    This avoids repeated Windows SQLite close/flush stalls on Send.

    Optional ranking can skip a busy ledger. Privacy checks and required
    snapshots cannot. Give a commit ``wait`` seconds to finish, then propagate
    the same SQLite error if access is still blocked. Keep each busy
    timeout on its own handle even when the file is the same.
    """
    path = Path(path).resolve()
    key = (str(path), path.stat().st_ino, threading.get_ident(), wait if required else None)
    with _READERS_LOCK:
        entry = _READERS.get(key)
        if entry is None:
            db = sqlite3.connect(database_address(path), uri=True,
                                 timeout=wait if required else .005, check_same_thread=False)
            db.row_factory = sqlite3.Row
            entry = (db, threading.RLock())
            _READERS[key] = entry
        entry[1].acquire()
        if len(_READERS) > 64:
            for old_key, old in list(_READERS.items()):
                if old_key != key and old[1].acquire(blocking=False):
                    try:
                        old[0].close()
                        del _READERS[old_key]
                    finally:
                        old[1].release()
                    if len(_READERS) <= 64:
                        break
    with mending(path):
        try:
            yield entry[0]
        finally:
            try:
                if entry[0].in_transaction:
                    entry[0].rollback()  # Read transactions only; release their snapshot.
            finally:
                entry[1].release()


def close_readers(path):
    """Close the kept read handles of one database: Windows does not let a file be moved while one is open."""
    name = str(Path(path).resolve())
    with _READERS_LOCK:
        for key, (db, lock) in list(_READERS.items()):
            if key[0] == name and lock.acquire(blocking=False):
                try:
                    db.close()
                    del _READERS[key]
                finally:
                    lock.release()


def _complete_again(store):
    CueMemoryStore._ready.clear()
    store.__init__(store.context, wait=store.wait)


@repeats(_complete_again)
class CueMemoryStore:
    _ready = set()
    _ready_lock = threading.RLock()

    def __init__(self, context, *, wait=READ_WAIT_SECONDS):
        self.context, self.wait = require_context(context), wait
        from .memory_scope import earlier_store, store_path
        self.path = store_path(self.context)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Schema readiness is process-local, never a cached permission or
        # session binding. Every revocation/session query still reads SQLite.
        with self._ready_lock:
            stamp = self.path.stat() if self.path.exists() else None
            key = (str(self.path), self.context.identity, stamp.st_ino if stamp else None)
            empty = stamp is not None and not stamp.st_size
            if key in self._ready and not empty:
                return
            _look_after(self.context.root, self.path)
            earlier = earlier_store(self)
            if earlier is not None:
                _look_after(self.context.root, earlier)
            self._initialize(empty=empty)
            stamp = self.path.stat()
            if len(self._ready) >= 256:
                self._ready.clear()
            self._ready.add((str(self.path), self.context.identity, stamp.st_ino))

    def _initialize(self, *, empty=False):
        from .memory_scope import follow_moved_data, import_legacy
        with self.connect() as db:
            backfill = db.execute("SELECT 1 FROM sqlite_master WHERE name='revocations'").fetchone() is None
            db.executescript('''
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS scopes(owner TEXT,project TEXT,path TEXT,generation INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(owner,project));
                CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY,owner TEXT,project TEXT,key TEXT,status TEXT,revision INTEGER,data TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS active_memory_key ON memories(owner,project,key) WHERE status IN ('active','pending');
                CREATE TABLE IF NOT EXISTS requests(owner TEXT,project TEXT,request TEXT,intent TEXT,id TEXT,PRIMARY KEY(owner,project,request));
                CREATE TABLE IF NOT EXISTS events(owner TEXT,project TEXT,generation INTEGER,operation TEXT,id TEXT,revision INTEGER,at TEXT,previous_hash TEXT);
                CREATE TABLE IF NOT EXISTS sessions(owner TEXT,project TEXT,session TEXT,generation INTEGER,PRIMARY KEY(owner,project,session));
                CREATE TABLE IF NOT EXISTS revocations(owner TEXT,project TEXT,generation INTEGER);
                CREATE TABLE IF NOT EXISTS refreshes(owner TEXT,project TEXT,generation INTEGER,id TEXT);
                CREATE TABLE IF NOT EXISTS session_fences(owner TEXT,project TEXT,session TEXT,general INTEGER,told INTEGER,told_general INTEGER,PRIMARY KEY(owner,project,session));
                CREATE TABLE IF NOT EXISTS given(owner TEXT,project TEXT,session TEXT,id TEXT,kind TEXT,revision INTEGER,PRIMARY KEY(owner,project,session,id,kind));
                CREATE INDEX IF NOT EXISTS given_memory ON given(owner,project,id);
                CREATE INDEX IF NOT EXISTS events_generation ON events(owner,project,generation);
            ''')
            if backfill:
                db.execute("INSERT INTO revocations SELECT owner,project,generation FROM events WHERE operation IN ('correct','forget')")
            # The count goes on where the rest of the file left it, should damage have taken this row alone.
            db.execute('INSERT OR IGNORE INTO scopes(owner,project,path,generation) SELECT o,p,?,coalesce(max('
                       '(SELECT coalesce(max(generation),0) FROM events WHERE owner=o AND project=p),'
                       '(SELECT coalesce(max(generation),0) FROM sessions WHERE owner=o AND project=p)),0) FROM (SELECT ? AS o,? AS p)',
                       (str(self.context.place), *self.context.identity))
            if empty:  # whom it gave private memory is lost with it (see _look_after)
                _count_as_given(db, self.context.root, self.path)
            import_legacy(self, db)
            follow_moved_data(self, db)
            self._reclassify(db)

    def _reclassify(self, db):
        """Earlier versions recorded Neyvia's own updates as revocations, which closed the chats. Turn only those
        that are provably automatic into refreshes; anything unclear stays a revocation."""
        for row in db.execute('SELECT DISTINCT generation FROM revocations WHERE owner=? AND project=?', self.context.identity).fetchall():
            events = db.execute('SELECT operation,id,revision FROM events WHERE owner=? AND project=? AND generation=?',
                                (*self.context.identity, row[0])).fetchall()
            if len(events) != 1:
                continue
            event = events[0]
            automatic = event['operation'] in ('supersede', 'learn-pending', 'learn-expired')
            if not automatic and event['operation'] in ('remember', 'correct'):
                memory = db.execute('SELECT data FROM memories WHERE owner=? AND project=? AND id=?', (*self.context.identity, event['id'])).fetchone()
                data = json.loads(memory[0]) if memory else {}
                automatic = (data.get('revision') == event['revision']
                             and data.get('provenance', {}).get('kind') in AUTOMATIC_WRITERS)
            if automatic:
                db.execute('DELETE FROM revocations WHERE owner=? AND project=? AND generation=?', (*self.context.identity, row[0]))
                db.execute('INSERT INTO refreshes VALUES(?,?,?,?)', (*self.context.identity, row[0], event['id']))

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        db = sqlite3.connect(database_address(self.path, 'rwc'), uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA secure_delete=ON')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _row(self, db, identity):
        row = db.execute('SELECT * FROM memories WHERE owner=? AND project=? AND id=?', (*self.context.identity, identity)).fetchone()
        if row is None:
            raise MemoryRefusal('memory_not_found', 'This memory is unavailable in your project.', 404)
        return json.loads(row['data'])

    def inspect(self, identity):
        with read_database(self.path, required=True, wait=self.wait) as db:
            return self._row(db, identity)

    def last_written(self, requests):
        """The memory that the newest request of this kind (how its id begins) wrote here, also when it is forgotten by now."""
        with read_database(self.path, required=True, wait=self.wait) as db:
            row = db.execute('SELECT id FROM requests WHERE owner=? AND project=? AND substr(request,1,?)=? ORDER BY rowid DESC LIMIT 1',
                             (*self.context.identity, len(requests), requests)).fetchone()
            return self._row(db, row[0]) if row else None

    def request_memory(self, request):
        """Content-free request history also fences a forgotten capture after a replay."""
        with read_database(self.path, required=True, wait=self.wait) as db:
            row = db.execute('SELECT id FROM requests WHERE owner=? AND project=? AND request=?',
                             (*self.context.identity, request)).fetchone()
            if row is None:
                return None
            if self._lost(db, row[0]):
                return {'id': row[0], 'status': 'deleted'}  # it was kept once: what it said is not taken up again by itself
            return self._row(db, row[0])

    def learned_from_chats(self):
        """Whether something was ever learned in this project from a chat, also when it is forgotten by now."""
        with read_database(self.path, required=True, wait=self.wait) as db:
            return db.execute("SELECT 1 FROM requests WHERE owner=? AND project=? AND request LIKE 'capture:%'",
                              self.context.identity).fetchone() is not None

    def last_forgotten(self):
        """When the person last forgot a memory of this project or a general one; '' for never."""
        rows = self._read_shelves('events', "SELECT max(at) FROM events WHERE owner=? AND project=? AND operation='forget' "
                                  "AND (owner,project,generation) IN (SELECT owner,project,generation FROM revocations)")
        return max((str(row[0][0]) for row in rows if row and row[0][0]), default='')

    def _lost(self, db, identity):
        """Whether damage took this memory away while the request that made it is still known. Forgetting leaves its row."""
        return db.execute('SELECT 1 FROM memories WHERE owner=? AND project=? AND id=?', (*self.context.identity, identity)).fetchone() is None

    def _count(self, db):
        row = db.execute('SELECT generation FROM scopes WHERE owner=? AND project=?', self.context.identity).fetchone()
        if row is None:  # the file was damaged and has been put right, perhaps by another program: _complete_again
            raise PutRight()
        return row[0]

    def generation(self, db=None):
        if db is None:
            with read_database(self.path, required=True, wait=self.wait) as conn:
                return self.generation(conn)
        own = self._count(db)
        general = self.general_snapshot()['generation']
        return Generation(own + general, general)

    def _complete(self, path, context):
        """Whether the general store is there. One that is empty, or was damaged and lost its tables, gets them again first."""
        if not path.is_file():
            return False
        with read_database(path, required=True, wait=self.wait) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'scopes', 'memories', 'events', 'sessions', 'revocations'} <= tables:
            CueMemoryStore(context, wait=self.wait)._initialize()
        return True

    def general_snapshot(self):
        """Read the authenticated owner's explicitly general preferences; never create a store on Send."""
        from .memory_capture import global_context
        from .memory_scope import store_path
        context = global_context(self.context)
        empty = {'generation': 0, 'revocation': 0, 'memories': [], 'refreshes': []}
        if context.identity == self.context.identity:
            return empty
        path = store_path(context)
        if not self._complete(path, context):
            return empty
        with read_database(path, required=True, wait=self.wait) as db:
            scope = db.execute('SELECT generation FROM scopes WHERE owner=? AND project=?', context.identity).fetchone()
            if scope is None:
                return empty
            revoked = db.execute('SELECT coalesce(max(generation),0) FROM revocations WHERE owner=? AND project=?', context.identity).fetchone()[0]
            rows = [json.loads(r[0]) for r in db.execute(
                "SELECT data FROM memories WHERE owner=? AND project=? AND status='active' LIMIT 200", context.identity)]
            known = db.execute("SELECT 1 FROM sqlite_master WHERE name='refreshes'").fetchone()
            refreshes = [tuple(r) for r in db.execute('SELECT generation,id FROM refreshes WHERE owner=? AND project=? ORDER BY generation DESC LIMIT ?',
                                                      (*context.identity, MAX_REFRESHES))] if known else []
            return {'generation': scope[0], 'revocation': revoked, 'memories': rows, 'refreshes': refreshes}

    def snapshot(self, include_pending=False, limit=100):
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise MemoryRefusal('invalid_memory', 'Invalid bounded memory scan.', 400)
        with read_database(self.path, required=True, wait=self.wait) as db:
            db.execute('BEGIN')
            rows = db.execute('SELECT data FROM memories WHERE owner=? AND project=? AND status IN (?,?) ORDER BY id LIMIT ?',
                (*self.context.identity, 'active', 'pending' if include_pending else 'active', limit)).fetchall()
            current = now()
            return {'generation': self.generation(db), 'memories': [data for row in rows
                if (data := json.loads(row[0])) and (include_pending or not data.get('expiresAt') or data['expiresAt'] > current)],
                'scope': {'projectId': self.context.project, 'project': str(self.context.project_path), 'user': self.context.owner}}

    def mutate(self, operation, body):
        if operation not in ('remember', 'correct', 'forget'):
            raise MemoryRefusal('invalid_memory', 'Unknown memory operation.', 400)
        request = text(body, 'requestId', 200)
        from .task_memory import strip_secrets
        if strip_secrets(request) != request or strip_secrets(self.context.source_id) != self.context.source_id:
            raise MemoryRefusal('sensitive_memory', 'Request and source identifiers cannot contain credentials.', 400)
        fields = claim_fields(body) if operation != 'forget' else None
        evidence = body.get('captureEvidence')
        if evidence is not None:
            if self.context.source_kind != 'chat_capture' or not isinstance(evidence, dict):
                raise MemoryRefusal('invalid_memory', 'Only finished-turn capture supplies quoted evidence.', 403)
            if (set(evidence) != {'quote', 'chat', 'message', 'provider', 'at', 'scope', 'learnedAutomatically'}
                    or not all(isinstance(evidence[k], str) for k in ('quote', 'chat', 'message', 'provider', 'at', 'scope'))
                    or not 8 <= len(evidence['quote']) <= 600 or len(canonical(evidence)) > 2400
                    or strip_secrets(canonical(evidence)) != canonical(evidence)):
                raise MemoryRefusal('sensitive_memory', 'Invalid or sensitive capture source.', 400)
            if fields and fields['kind'] == 'pitfall':
                # The owner controls a summary, never a second copy of the message.
                evidence = dict(evidence)
                evidence['quoteHash'] = fingerprint(evidence.pop('quote'))
            fields['captureEvidence'] = evidence
        if fields and fields['exportPolicy'] == 'provider' and not self.context.provider_export_authorized:
            raise MemoryRefusal('memory_export_refused', 'Allow provider context explicitly for this memory.', 403)
        intent = fingerprint([operation, body])
        from .chat_reading import written_by
        writer = written_by(self.context) if operation != 'forget' else {}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            retry = db.execute('SELECT intent,id FROM requests WHERE owner=? AND project=? AND request=?', (*self.context.identity, request)).fetchone()
            if retry and self._lost(db, retry['id']):
                db.execute('DELETE FROM requests WHERE owner=? AND project=? AND request=?', (*self.context.identity, request))
                retry = None  # nothing is there any more that it would do twice
            if retry:
                if retry['intent'] != intent:
                    raise MemoryRefusal('memory_request_conflict', 'This request ID was already used for a different change.')
                return {'memory': self._row(db, retry['id']), 'generation': self.generation(db), 'replayed': True}
            previous = None
            fact_update = False
            if operation == 'remember':
                existing = db.execute("SELECT id FROM memories WHERE owner=? AND project=? AND key=? AND status IN ('active','pending')",
                    (*self.context.identity, fields['key'].casefold())).fetchone()
                if existing:
                    if fields['kind'] != 'fact' or 'factSource' not in fields:
                        raise MemoryRefusal('memory_key_exists', 'That subject already exists. Correct it using its current revision.')
                    previous = self._row(db, existing['id'])
                    if self.context.channel == 'provider' and previous.get('exportPolicy', 'local') != 'provider':
                        raise MemoryRefusal('memory_export_refused', 'This subject is local-only.', 403)
                    if previous['kind'] != 'fact':
                        raise MemoryRefusal('memory_key_exists', 'That subject is not a fact. Correct it using its current revision.')
                    # Exact-key publications are serialized in this same transaction.
                    # They cannot overwrite user preferences or any other subject.
                    fact_update = True
                count = db.execute("SELECT count(*) FROM memories WHERE owner=? AND project=? AND status IN ('active','pending')", self.context.identity).fetchone()[0]
                if count >= 10000 and not fact_update:
                    raise MemoryRefusal('memory_full', 'Review and forget unused memories before adding more.')
                if fields['kind'] == 'intent':
                    notes = db.execute("SELECT data FROM memories WHERE owner=? AND project=? AND status IN ('active','pending')", self.context.identity).fetchall()
                    if sum(json.loads(row[0]).get('kind') == 'intent' for row in notes) >= 8:
                        raise MemoryRefusal('memory_full', 'Keep at most eight lasting intent notes; edit an existing note.')
                identity, revision = (previous['id'], previous['revision'] + 1) if fact_update else ('mem_' + uuid.uuid4().hex, 1)
            else:
                identity = text(body, 'id', 80)
                previous = self._row(db, identity)
                expected = body.get('expectedRevision')
                if type(expected) is not int or expected != previous['revision'] or previous['status'] == 'deleted':
                    raise MemoryRefusal('memory_revision_conflict', 'Memory changed. Refresh before editing or deleting.')
                revision = expected + 1
            if fields:
                collision = db.execute("SELECT id FROM memories WHERE owner=? AND project=? AND key=? AND status IN ('active','pending') AND id<>?",
                    (*self.context.identity, fields['key'].casefold(), identity)).fetchone()
                if collision:
                    raise MemoryRefusal('memory_key_exists', 'Another memory already has that subject. Choose a different subject.')
            at = now()
            if operation == 'correct' and self.context.explicit_write:
                # Memory-panel edits may echo the old observation metadata.
                # The correction is a new user statement, observed by this host
                # now, not another claim about the old file's contents.
                fields = {**fields, 'observedAt': at,
                          'factSource': {'kind': 'user', 'ref': self.context.source_id or 'Memory panel correction'}}
            row = {'id': identity, 'revision': revision, 'status': 'deleted' if operation == 'forget' else
                   'active' if writes_active(self.context) else 'pending', 'updatedAt': at}
            if operation != 'forget':
                row.update(fields, createdAt=previous.get('createdAt', at) if previous else at,
                    provenance={'kind': self.context.source_kind, 'sourceId': self.context.source_id, **writer},
                    confidence={'value': 1 if self.context.explicit_write else None, 'basis': 'explicit-user' if self.context.explicit_write
                                else 'agent-written' if self.context.source_kind == 'agent' else 'unverified-candidate'},
                    supersedes={'id': identity, 'revision': previous['revision'], 'hash': fingerprint(previous)} if previous else None)
                if previous:
                    source = previous['provenance']
                    row['provenance']['origin'] = source.get('origin') or {key: source[key] for key in ('kind', 'sourceId')}
                    for usage_field in ('useCount', 'lastUsedAt'):
                        if usage_field in previous:
                            row[usage_field] = previous[usage_field]
                from .memory_facts import bind, reconcile
                row.update(bind(self.context, {**fields, 'observedAt': fields.get('observedAt', at)}))
                # The underlying correction was checked. The agent's summary of
                # a lesson has not yet been confirmed by the person.
                if evidence is not None and not evidence.get('quoteHash'):
                    row['verification'] = 'verified'  # quote checked against a person's message, not an external fact
                    row['confidence'] = {'value': 1, 'basis': 'user-quoted'}
                if previous and row['kind'] == 'fact':
                    if 'shared' not in fields:
                        row['shared'] = previous.get('shared', False)
                    reconciled = reconcile(previous, row)
                    # Revision and provenance describe the current transaction,
                    # while content/source describe the winning observation.
                    row = {**reconciled, 'id': identity, 'revision': revision, 'updatedAt': at,
                           'supersedes': row['supersedes']}
                if row.get('shared') and row.get('verification') != 'verified':
                    raise MemoryRefusal('fact_unverified', 'Verify a source before pinning a shared project fact.')
            # Deletion rewrites the body and cue fields. Requests/events never retain bodies.
            db.execute('INSERT OR REPLACE INTO memories VALUES(?,?,?,?,?,?,?)',
                (identity, *self.context.identity, fields['key'].casefold() if fields else '', row['status'], revision, canonical(row)))
            db.execute('UPDATE scopes SET generation=generation+1 WHERE owner=? AND project=?', self.context.identity)
            generation = self.generation(db)
            db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)', (*self.context.identity, generation, operation, identity, revision, at, fingerprint(previous) if previous else ''))
            db.execute('INSERT INTO requests VALUES(?,?,?,?,?)', (*self.context.identity, request, intent, identity))
            if evidence is not None:  # the chat it was said in knows it from the person
                db.execute('INSERT OR IGNORE INTO given VALUES(?,?,?,?,?,?)', (*self.context.identity, evidence['chat'], identity, 'said', revision))
            derived_refresh = operation == 'correct' and self.context.source_kind in ('learned_rules', 'project_brief')
            changed_fact = previous and previous.get('kind') == 'fact'
            if fact_update or changed_fact or operation != 'remember' and self.context.source_kind not in ('agent', 'project_map') and not derived_refresh:
                # Derived brief/rule refreshes retain their existing non-revoking
                # policy; a person's correction, deletion or learning-off revokes.
                # What Neyvia changes by itself (a learned preference, an agent's
                # own note), and what the person saved without taking anything back,
                # never closes a chat: its next turn gets the new version.
                kind = self.context.source_kind
                automatic = kind == 'agent' or operation != 'forget' and (kind in AUTOMATIC_WRITERS or _still_says(previous, row))
                self._withdraw(db, generation, identity, automatic)
            return {'memory': row, 'generation': generation, 'replayed': False}

    def record_use(self, identity, run_id):
        """An observed citation/action counts once per turn; ranking metadata is not a content revision."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._row(db, identity)
            if row['status'] != 'active':
                return False
            db.execute('CREATE TABLE IF NOT EXISTS memory_uses(owner TEXT,project TEXT,id TEXT,run TEXT,PRIMARY KEY(owner,project,id,run))')
            changed = db.execute('INSERT OR IGNORE INTO memory_uses VALUES(?,?,?,?)',
                                 (*self.context.identity, identity, str(run_id))).rowcount
            if changed:
                row['useCount'] = int(row.get('useCount', 0)) + 1
                row['lastUsedAt'] = now()
                if auto_lesson(row) and row.get('expiresAt') and row['lastUsedAt'] < row['expiresAt']:
                    # The automatic clock follows real use. An explicit edit has
                    # its own expiry and no captureEvidence, so it stays untouched.
                    row['expiresAt'] = lesson_expiry()
                db.execute('UPDATE memories SET data=? WHERE owner=? AND project=? AND id=?',
                           (canonical(row), *self.context.identity, identity))
            return bool(changed)

    def transition_candidate(self, identity, revision, status, evidence, *, export='provider'):
        """Host-only, revision-fenced admission/expiry; retains body and automatic provenance."""
        if status not in ('active', 'pending', 'expired'):
            raise MemoryRefusal('invalid_memory', 'Invalid automatic transition.', 400)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = self._row(db, identity)
            eligible = previous['status'] == 'pending' or status == 'pending' and previous['status'] == 'active' and previous.get('automaticLearning')
            if (previous['revision'] != revision or not eligible
                    or previous['kind'] != 'procedure' or previous['provenance']['kind'] != 'task_outcome'):
                raise MemoryRefusal('memory_revision_conflict', 'Candidate changed before maintenance.')
            at = now()
            row = {**previous, 'status': status, 'revision': revision + 1, 'updatedAt': at,
                   'automaticLearning': {**evidence, 'at': at},
                   'supersedes': {'id': identity, 'revision': revision, 'hash': fingerprint(previous)}}
            if status == 'active':
                row['exportPolicy'] = export  # 'local': the task was said in a chat with a model on this PC
                row['expiresAt'] = None
            elif status == 'expired':
                row['expiresAt'] = at
            else:
                row['exportPolicy'] = 'local'
                row['expiresAt'] = None
            db.execute('UPDATE memories SET status=?,revision=?,data=? WHERE owner=? AND project=? AND id=?',
                       (status, row['revision'], canonical(row), *self.context.identity, identity))
            db.execute('UPDATE scopes SET generation=generation+1 WHERE owner=? AND project=?', self.context.identity)
            generation = self.generation(db)
            db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)',
                       (*self.context.identity, generation, 'learn-' + status, identity, row['revision'], at, fingerprint(previous)))
            if previous['status'] == 'active':
                self._withdraw(db, generation, identity, True)
            return row


    def supersede(self, identity, expected_revision, replacement, replacement_revision, *, reason):
        """Revision-fenced, reversible end of validity; the original body remains inspectable.

        A normal explicit correct of this id reactivates it. A newer unverified
        assertion cannot withdraw a verified observation. This is Neyvia's own
        upkeep: open chats stay open and hear of it at their next turn.
        """
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous, newer = self._row(db, identity), self._row(db, replacement)
            from .memory_facts import project as project_fact
            replacement_freshness = project_fact(self.context, newer)['freshness']
            before = previous.get('observedAt', previous['updatedAt'])
            after = newer.get('observedAt', newer['updatedAt'])
            try:
                newer_time = datetime.fromisoformat(after.replace('Z', '+00:00'))
                older_time = datetime.fromisoformat(before.replace('Z', '+00:00'))
                later = newer_time > older_time
            except (ValueError, TypeError):
                later = False
            if (identity == replacement or previous['revision'] != expected_revision
                    or newer['revision'] != replacement_revision
                    or previous['status'] != 'active' or newer['status'] != 'active'
                    or replacement_freshness in {'stale', 'expired', 'verify-source'}
                    or not later or previous['kind'] != 'fact' or newer['kind'] != 'fact'
                    or previous['key'].casefold() == newer['key'].casefold()
                    or previous.get('verification') == 'verified' and newer.get('verification') != 'verified'):
                raise MemoryRefusal('memory_revision_conflict', 'Memory changed or the newer observation cannot replace it.')
            at = now()
            row = {**previous, 'status': 'superseded', 'revision': expected_revision + 1,
                   'validFrom': previous.get('validFrom', before), 'validTo': after,
                   'supersededBy': {'id': replacement, 'revision': replacement_revision},
                   'supersededReason': reason, 'updatedAt': at}
            db.execute('UPDATE memories SET status=?,revision=?,data=? WHERE owner=? AND project=? AND id=?',
                ('superseded', row['revision'], canonical(row), *self.context.identity, identity))
            db.execute('UPDATE scopes SET generation=generation+1 WHERE owner=? AND project=?', self.context.identity)
            generation = self.generation(db)
            db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)',
                (*self.context.identity, generation, 'supersede', identity, row['revision'], at, fingerprint(previous)))
            self._withdraw(db, generation, identity, True)
            return {'memory': row, 'generation': generation}

    def _withdraw(self, db, generation, identity, automatic):
        """Older copies of this memory are out of date: a refresh when Neyvia changed it, a revocation when the person did."""
        if automatic:
            db.execute('INSERT INTO refreshes VALUES(?,?,?,?)', (*self.context.identity, generation, identity))
        else:
            db.execute('INSERT INTO revocations VALUES(?,?,?)', (*self.context.identity, generation))

    # -- which chat was given which memory ------------------------------------------------------------------------
    # "text": the chat's agent got its words; "said": Neyvia learned it from this chat; "name": only its subject, in the
    # list of what can be opened. What a chat was given stays in its agent's history, so a chat that was given a memory's
    # words closes when the person corrects or forgets it. The other two hear with their next message that it no longer
    # applies, and no other chat is touched. General memories keep these rows beside themselves, in the store all
    # projects share.

    def _general_store(self):
        from .memory_capture import global_context
        from .memory_scope import store_path
        context = global_context(self.context)
        if context.identity == self.context.identity:
            return None
        self._complete(store_path(context), context)
        return store_path(context), context

    def _shelves(self):
        """(path, identity) of this project's store and of the general one, if it is there."""
        general = self._general_store()
        return [(self.path, self.context.identity)] + (
            [(general[0], general[1].identity)] if general and general[0].is_file() else [])

    def _read_shelves(self, table, query, args=()):
        rows = []
        for path, identity in self._shelves():
            with read_database(path, required=True, wait=self.wait) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    rows.append([tuple(row) for row in db.execute(query, (*identity, *args))])
                else:
                    rows.append([])
        return rows

    def held(self, names):
        """{memory id: {(kind, revision)}} of what these names of a chat were given."""
        found, names = {}, list(dict.fromkeys(name for name in names if name))
        for at in range(0, len(names), 400):
            part = names[at:at + 400]
            for rows in self._read_shelves('given', 'SELECT id,kind,revision FROM given WHERE owner=? AND project=? AND session IN ('
                                           + ','.join('?' * len(part)) + ')', part):
                for identity, kind, revision in rows:
                    found.setdefault(identity, set()).add((kind, revision))
        return found

    def holders(self, identity):
        """{name of a chat or run: kinds} for everyone who was given this memory."""
        found = {}
        for rows in self._read_shelves('given', 'SELECT session,kind FROM given WHERE owner=? AND project=? AND id=?', (identity,)):
            for session, kind in rows:
                found.setdefault(session, set()).add(kind)
        return found

    def _taken_back(self):
        """Per store: (generation, id, revision, operation) of every change by the person that withdrew older copies."""
        return self._read_shelves('revocations', 'SELECT e.generation,e.id,e.revision,e.operation FROM revocations r JOIN events e ON '
                                  'e.owner=r.owner AND e.project=r.project AND e.generation=r.generation '
                                  'WHERE r.owner=? AND r.project=? ORDER BY e.generation DESC')

    def _revision_at(self, identity, at):
        """The revision a memory had at a time, for a chat of which only the time is known."""
        for rows in self._read_shelves('events', 'SELECT max(revision) FROM events WHERE owner=? AND project=? AND id=? AND substr(at,1,26)<=?',
                                       (identity, str(at or '')[:26])):
            if rows and rows[0][0] is not None:
                return rows[0][0]
        return None

    def outdated(self, names=(), given=()):
        """Ids of the memories whose words a chat holds (by its names, or ``given``) that the person corrected or forgot since."""
        changes = [change for shelf in self._taken_back() for change in shelf]
        if not changes:
            return set()
        held, changed = self.held(names), {change[1] for change in changes}
        for item in given or ():
            if item['id'] in changed:
                revision = item['revision'] if item.get('revision') is not None else self._revision_at(item['id'], item.get('at'))
                if revision is not None:
                    held.setdefault(item['id'], set()).add((_given_as(item), revision))
        return {identity for _, identity, revision, _ in changes for kind, had in held.get(identity, ())
                if kind == 'text' and revision > had}

    def record_given(self, names, given):
        """Remember what these names of a chat were given, before it is."""
        rows = {(item['id'], _given_as(item)): item.get('revision') for item in given or ()
                if re.fullmatch(r'mem_[0-9a-f]{32}', str(item.get('id')))}
        names = list(dict.fromkeys(name for name in names if name))
        if not rows or not names:
            return
        for path, context in [(self.path, self.context), *filter(None, [self._general_store()])]:
            if not path.is_file():
                continue
            with read_database(path, required=True, wait=self.wait) as db:
                known = {row[0]: row[1] for row in db.execute(
                    'SELECT id,revision FROM memories WHERE owner=? AND project=? AND id IN (' + ','.join('?' * len({i for i, _ in rows})) + ')',
                    (*context.identity, *{i for i, _ in rows}))}
            if not known:
                continue
            store = self if path == self.path and context.identity == self.context.identity else CueMemoryStore(context, wait=self.wait)
            wanted = {(*context.identity, name, identity, kind, revision if revision is not None else known[identity])
                      for (identity, kind), revision in rows.items() if identity in known for name in names}
            with read_database(path, required=True, wait=self.wait) as db:
                wanted = [row for row in sorted(wanted) if not db.execute(
                    'SELECT 1 FROM given WHERE owner=? AND project=? AND session=? AND id=? AND kind=?', row[:5]).fetchone()]
            if wanted:
                with store.connect() as db:
                    db.executemany('INSERT OR IGNORE INTO given VALUES(?,?,?,?,?,?)', wanted)

    def inherit(self, names, heir):
        """A branch begins with everything the chat it is made from was given until now, and nothing that one gets later."""
        rows = {}
        for identity, had in self.held(names).items():
            for kind, revision in had:
                rows[identity, kind] = min(revision, rows.get((identity, kind), revision))
        self.record_given([heir], [{'id': identity, 'kind': kind, 'revision': revision} for (identity, kind), revision in rows.items()])

    def refreshes_for(self, session, *, names=(), near=(), recorded=False):
        """{id: whether the person changed it} of the memories that changed since this chat last heard of them, newest
        first. What Neyvia changed by itself is told to every chat that has memory. What the person changed is told to a
        chat that knows of it but is not closed: the one it was learned from, one that saw its subject, one started by a
        chat that had it (``near``), and any chat from before 25 Dec, when what a chat was given was not written down
        (not ``recorded``)."""
        knows = self.held([session, *names])
        for identity, rows in self.held(near).items():
            knows.setdefault(identity, set()).update(rows)

        def told_of(identity, revision, operation):
            return any(revision > had and (kind != 'name' or operation == 'forget') for kind, had in knows.get(identity, ()))
        with read_database(self.path, required=True, wait=self.wait) as db:
            bound = db.execute('SELECT generation FROM sessions WHERE owner=? AND project=? AND session=?', (*self.context.identity, session)).fetchone()
            if bound is None:  # this chat never received a memory, only a subject perhaps
                return {identity: True for shelf in (self._taken_back() if knows else ()) for _, identity, *change in shelf[:MAX_REFRESHES]
                        if told_of(identity, *change)}
            fence = db.execute('SELECT told,told_general FROM session_fences WHERE owner=? AND project=? AND session=?', (*self.context.identity, session)).fetchone()
            told = fence['told'] if fence else bound[0]
            own = [row[0] for row in db.execute('SELECT id FROM refreshes WHERE owner=? AND project=? AND generation>? ORDER BY generation DESC LIMIT ?',
                                                (*self.context.identity, told, MAX_REFRESHES))]
        told_general = fence['told_general'] if fence else None
        general = [identity for generation, identity in self.general_snapshot()['refreshes'] if generation > (told_general or 0)]
        changed = dict.fromkeys(own + general, False)
        for shelf, since in zip(self._taken_back(), (told, told_general or 0)):
            for generation, identity, *change in shelf[:MAX_REFRESHES]:
                if generation > since and (not recorded or told_of(identity, *change)):
                    changed[identity] = True
        return changed

    def mark_told(self, session, generation):
        """The chat finished a turn that carried every refresh up to ``generation``. The privacy fence is not moved."""
        general = getattr(generation, 'general', None)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM sessions WHERE owner=? AND project=? AND session=?', (*self.context.identity, session)).fetchone():
                db.execute('INSERT INTO session_fences VALUES(?,?,?,NULL,?,?) ON CONFLICT(owner,project,session) DO UPDATE SET '
                           'told=max(told,excluded.told),told_general=max(coalesce(told_general,0),coalesce(excluded.told_general,0))',
                           (*self.context.identity, session, int(generation), general))

    def revoked_since(self, generation, db=None):
        """Whether the person corrected or forgot a memory after ``generation``."""
        if db is None:
            with read_database(self.path, required=True, wait=self.wait) as conn:
                return self.revoked_since(generation, conn)
        own = db.execute('SELECT 1 FROM revocations WHERE owner=? AND project=? AND generation>? LIMIT 1',
                          (*self.context.identity, generation)).fetchone() is not None
        general = self.general_snapshot()
        if getattr(generation, 'general', None) is not None:
            return own or general['revocation'] > generation.general
        local = self._count(db)
        return own or bool(general['revocation'] and local + general['revocation'] > generation)

    def revocation(self, db=None):
        """A mark that changes only when the person corrects or deletes something here or in general (0 if never)."""
        if db is None:
            with read_database(self.path, required=True, wait=self.wait) as conn:
                return self.revocation(conn)
        own = db.execute('SELECT coalesce(max(generation),0) FROM revocations WHERE owner=? AND project=?',
                          self.context.identity).fetchone()[0]
        return own + self.general_snapshot()['revocation']

    def mark_session(self, session, generation, given=None):
        self.mark_sessions([session], generation, given)

    def mark_sessions(self, sessions, generation, given=None):
        """One durable privacy fence for all identities of this turn. ``given``: the memories the turn carries; without
        it nobody knows which they are, so any correction or deletion since ``generation`` refuses the turn."""
        if given is not None:
            if self.outdated(given=given):
                raise MemoryRefusal('memory_context_revoked', 'Memory changed before submission. Start a fresh turn.')
            self.record_given(sessions, given)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if given is None and self.revoked_since(generation, db):
                raise MemoryRefusal('memory_context_revoked', 'Memory changed before submission. Start a fresh turn.')
            general = getattr(generation, 'general', None)
            for session in sessions:
                first = db.execute('INSERT OR IGNORE INTO sessions VALUES(?,?,?,?)', (*self.context.identity, session, int(generation))).rowcount
                if first:
                    db.execute('INSERT OR IGNORE INTO session_fences VALUES(?,?,?,?,?,?)',
                               (*self.context.identity, session, general, int(generation), general))
        binding_changed()

    def prepare_sessions(self, sessions, generation, *, given=None, seconds=None):
        """Overlap durable binding with broker preparation; caller fences dispatch. A busy file is tried again."""
        from concurrent.futures import Future
        future = Future()
        def persist():
            try:
                patiently(lambda: self.mark_sessions(sessions, generation, given), seconds=seconds)
                future.set_result(None)
            except Exception as exc:
                future.set_exception(exc)
        threading.Thread(target=persist, name='memory-session-binding', daemon=True).start()
        return future

    def session_valid(self, session, *, names=(), given=()):
        """False when this chat was given a memory that the person corrected or forgot since. ``names``: what else the
        chat is called (its runs); ``given``: what its older runs say they were given."""
        return not self.outdated([session, *names], given)

    def events_since(self, generation):
        with self.connect() as db:
            rows = db.execute('SELECT generation,operation,id,revision FROM events WHERE owner=? AND project=? AND generation>? ORDER BY generation',
                (*self.context.identity, generation)).fetchall()
            return [dict(row) for row in rows]

class RevocationWatch:
    """A running turn's repeated "did the person correct or forget a memory this chat was given?" check (``names``: what
    the chat is called). Without names nobody knows which it was given: then any such change since ``generation`` counts.

    The store is opened once per turn, not once per provider event (each open was a write transaction and a legacy
    import), and the revocation table is read again only when the store or its WAL changed. A change in the last
    two seconds is always re-read, so a correction is never missed inside one file-system timestamp tick.

    A busy file raises (file_busy). Nobody can have saved a correction while it is held, so the caller keeps the turn
    and looks again.
    """

    def __init__(self, context, generation, names=(), given=()):
        self.context, self.generation, self.names, self.given = context, generation, tuple(names), tuple(given or ())
        self.store = CueMemoryStore(context, wait=WATCH_WAIT_SECONDS)
        self._stamp, self._revoked = None, False
        self._lock = threading.Lock()

    def revoked(self):
        if self._revoked:
            return True
        stamps = [_fence_stamp(str(path), str(path) + '-wal') for path, _ in self.store._shelves()]
        stamp, cacheable = stamps, not any(part in (None, 'missing') for part in stamps)
        with self._lock:
            if cacheable and stamp == self._stamp:
                return False
        result = bool(self.store.outdated(self.names, self.given)) if self.names or self.given else self.store.revoked_since(self.generation)
        with self._lock:
            if result:
                self._revoked = True
            elif cacheable:
                self._stamp = stamp
        return result
