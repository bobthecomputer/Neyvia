"""Connected history retention and lookup. No provider calls or inferred authority.

The broker owns identity. Capture runs after turns on a coalesced background
worker; only the first scan walks old pages. Subsequent scans stop at saved seq.

The copy carries a chat past a compaction and answers its agent's questions about its own past. It is made for a chat a
person opens or writes in here, or whose agent asks; a chat that is only listed is read and never copied. Earlier versions
copied every listed chat: ``drop_unopened_copy`` takes those back once their originals are proved to hold all of it.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
import hashlib
import heapq
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from .connected_sessions.model import TRANSCRIPT_UNAVAILABLE
from .continuity_capsule import _ARCHIVE_LOCK, _ARCHIVES, ContinuityCapsule, SCHEMA, START, _clean, _json, capture_direct
from .state_recovery import database_address

log = logging.getLogger(__name__)
_WORK = {}
_DONE = {}
_LOCK = threading.Lock()
_DEFERRED_BOUNDARIES = {}  # only event IDs, scoped to the chat's own archive
GONE = '.gone'  # a copy on its way out; the clean-up removes what a closed Neyvia left of one
_SEEN = {}  # chat -> its last-activity clock when a capture was last queued for it, and whether it was opened by then
_OPENED = set()  # chats opened or written in since this process started: only these get a first copy


def enabled():
    return os.environ.get('NEYVIA_COMPACT_RECALL', '1') != '0'


def _state(capsule):
    if capsule.legacy_history or (capsule.archive_dir / 'connected.sqlite3').is_file():
        return capsule.connected_archive().state()
    path = capsule.directory / 'connected.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def _kept(capsule):
    """Whether this chat's copy was asked for: the chat was opened or written in here, or its agent looked something up.
    Read without opening the archive for writing, so a look never holds on to a copy nobody wants."""
    folder = capsule.archive_dir
    if capsule.legacy_history or (folder / 'index.json').is_file() or (capsule.directory / 'connected.json').is_file():
        return True
    if not (folder / 'connected.sqlite3').is_file():
        return False
    with closing(sqlite3.connect(database_address((folder / 'connected.sqlite3').resolve()), uri=True, timeout=5)) as db:
        row = db.execute("SELECT value FROM state WHERE key='connected'").fetchone()
        state = json.loads(row[0]) if row else {}
        # A compaction that is an item of the chat says nothing; one that only Neyvia noted was started from here.
        return any(state.get(sign) for sign in ('kept', 'restoredGeneration', 'lastHarness', 'initialized')) or any(
            db.execute('SELECT 1 FROM provider_items WHERE source=?', (f"{state.get('app')}:{key}",)).fetchone() is None
            for key in state.get('boundaries') or ())


def boundary_key(item):
    """Only a completed provider compaction is a boundary, never a token guess."""
    row = item.public() if hasattr(item, 'public') else item
    if not isinstance(row, dict):
        return None
    if row.get('kind') == 'compaction' and row.get('data', {}).get('state') == 'completed':
        return str(row.get('id') or '') or None
    return None


def mark_boundary(capsule, key):
    if not enabled() or not key:
        return
    archive = capsule.connected_archive()
    with archive.transaction():
        state = _state(capsule)
        # The durable set also deduplicates an old boundary seen on later pages.
        seen = state.setdefault('boundaries', [])
        if key in seen:
            return
        seen.append(key)
        state['generation'] = state.get('generation', 0) + 1
        archive.set_state(state)


def completed_compaction(root, session_id, cwd, key):
    """The provider already compacted. A failed local write cannot undo it."""
    if not enabled() or not key or not session_id or not cwd:
        return
    capsule = ContinuityCapsule(cwd, session_id, state_root=root)
    for attempt in range(2):
        try:
            mark_boundary(capsule, key)
            return
        except (OSError, ValueError, sqlite3.Error) as exc:
            if attempt:
                # The event may never appear in the provider's paged history.
                # Keep its ID until a later capture or send can save it.
                with _LOCK:
                    _DEFERRED_BOUNDARIES.setdefault(capsule.archive_dir, set()).add(key)
                log.warning("Compaction marker deferred for %s (%s)", session_id, type(exc).__name__)


def _retry_boundaries(capsule):
    with _LOCK:
        due = tuple(_DEFERRED_BOUNDARIES.get(capsule.archive_dir, ()))
    if not due:
        return
    for key in due:
        mark_boundary(capsule, key)  # idempotent, including after a partial save
    with _LOCK:
        remaining = _DEFERRED_BOUNDARIES.get(capsule.archive_dir)
        if remaining:
            remaining.difference_update(due)
            if not remaining:
                del _DEFERRED_BOUNDARIES[capsule.archive_dir]


class HistoryUnreadable(ValueError):
    """The provider's own record of the chat could not be read, so nothing was archived."""


def capture_connected(root, adapter, session_id, cwd, *, first=True):
    """Incremental synchronous worker body, also callable by scratch benchmarks. Without ``first`` it only goes on with a
    copy that was asked for before."""
    if not enabled() or not session_id or not cwd:
        return {'status': 'disabled'}
    if not Path(cwd).is_dir():
        # A chat whose folder is gone (an unplugged drive, a deleted worktree) has nowhere to keep its archive: each
        # finished turn raised and logged a traceback while trying to create it (10 Dec: D:\\NeyviaRuns).
        return {'status': 'folder-missing'}
    capsule = ContinuityCapsule(cwd, session_id, state_root=root)
    if not first and not _kept(capsule):
        return {'status': 'not-opened'}
    _retry_boundaries(capsule)
    started = time.perf_counter()
    archive = capsule.connected_archive()
    with archive.transaction():
        state = _state(capsule)
        through = state.get('throughSeq', -1)
        reader = adapter
        if getattr(adapter, 'app', None) == 'opencode' and callable(getattr(adapter, '_database', None)):
            from .connected_recall_opencode import OpenCodeHistoryReader
            reader = OpenCodeHistoryReader(adapter, session_id, cwd, state)
            through = reader.through
        before, pages, app, newest = None, [], None, through
        while True:
            page = reader.read(session_id, before_seq=before, limit=200)
            app = page.session.app
            missing = next((item for item in page.items if item.id == TRANSCRIPT_UNAVAILABLE), None)
            if missing:  # the Codex adapter says so in the chat's place; it is no history, and nothing of this read is kept
                raise HistoryUnreadable(str(missing.data.get('text') or ''))
            # Most work is selected by seq; compare only the overlapping page
            # for a tool/boundary completed later at its existing sequence.
            items = []
            for item in page.items:
                source = app + ':' + item.id
                fingerprint = hashlib.sha256(_json(item.public()).encode()).hexdigest()
                prior = archive.db.execute(f'SELECT fingerprint FROM {archive.fingerprint_table} WHERE source=? LIMIT 1', (source,)).fetchone()
                if item.seq > through or prior is None or prior[0] != fingerprint:
                    items.append(item)
                    archive.db.execute('INSERT INTO provider_items VALUES(?,?) ON CONFLICT(source) DO UPDATE SET fingerprint=excluded.fingerprint',
                                       (source, fingerprint))
            if items:
                newest = max(newest, max(i.seq for i in items))
                # Projected tool rows may clip output for display; archive the
                # adapter's full saved result where that seam is available.
                expanded = []
                for item in items:
                    if item.kind == 'tool' and item.data.get('outputTruncated'):
                        full = getattr(adapter, 'tool_output', None)
                        if callable(full):
                            item = deepcopy(item)
                            output = full(session_id, item.id)
                            if isinstance(output, str):
                                item.data.update(output=output, outputTruncated=False)
                    expanded.append(item)
                pages.append(expanded)
            oldest = min((i.seq for i in page.items), default=None)
            if not page.has_earlier or oldest is None or (oldest <= through and not getattr(reader, 'incremental_updates', False)):
                break
            if before is not None and oldest >= before:
                raise ValueError('History capture pagination did not advance')
            before = oldest
        added = 0
        for items in reversed(pages):
            capture_direct(capsule, items, source=app)
            added += len(items)
            for item in items:
                mark_boundary(capsule, boundary_key(item))
        elapsed = (time.perf_counter() - started) * 1000
        state = _state(capsule)
        if added or not state.get('app') or not state.get('kept') or state.get('capturedGeneration', 0) < state.get('generation', 0):
            state.update(kept=True, throughSeq=newest, app=app, captureMs=round(elapsed, 3), capturedItems=added,
                         capturedGeneration=state.get('generation', 0))
            if getattr(reader, 'incremental_updates', False):
                state.update(seqKind='opencode-rowid', updatedClock=reader.latest_clock)
            archive.set_state(state)
    archive.shrink_log()
    return {'status': 'captured', 'items': added, 'throughSeq': newest,
            'elapsedMs': (time.perf_counter() - started) * 1000}


def _capture_key(root, session_id, cwd):
    # ContinuityCapsule resolves both paths. In particular /var and
    # /private/var on a Mac must refer to the same worker and wait event.
    return str(Path(root).resolve()), session_id, str(Path(cwd).resolve())


def note_opened(root, session_id, cwd):
    """A chat was opened while its agent still works: its first copy is made once it is idle."""
    if enabled() and session_id and cwd:
        key = _capture_key(root, session_id, cwd)
        with _LOCK:
            _OPENED.add(key)


def schedule_capture(root, adapter, session_id, cwd, stamp=None, *, opened=True, opened_before=None):
    """One worker per chat; coalesce finishes without blocking reply or reads.

    ``stamp`` is the chat's last-activity clock: a chat read again with the same clock has nothing new to archive,
    yet every open of a finished chat hashed and looked up its latest 200 items again (10 Dec).
    Without ``opened`` the chat was only read for a list or by another part of Neyvia: a copy it has is kept up to date,
    a first one is not made (with months of chats, an open window copied them all). ``opened_before`` answers whether
    the chat was opened or written in here at any time: earlier versions did not write that into the copy.
    """
    if not enabled() or not session_id or not cwd:
        return
    key = _capture_key(root, session_id, cwd)
    with _LOCK:
        if opened:
            _OPENED.add(key)
        opened = key in _OPENED
        if stamp is not None:
            if _SEEN.get(key) in ((stamp, True), (stamp, opened)):
                return
            _SEEN[key] = (stamp, opened)
    if not opened:
        if not ContinuityCapsule(cwd, session_id, state_root=root).has_history():
            return
        if opened_before is not None and opened_before():
            with _LOCK:
                _OPENED.add(key)
    with _LOCK:
        if key in _WORK:
            _WORK[key] = True
            return
        _WORK[key] = False
        done = _DONE[key] = threading.Event()

    def retire():
        if _DONE.get(key) is done:
            _WORK.pop(key, None)
            _DONE.pop(key, None)
        done.set()

    def work():
        try:
            while True:
                try:
                    capture_connected(root, adapter, session_id, cwd, first=key in _OPENED)
                except HistoryUnreadable as exc:
                    log.warning('Connected history of %s was not archived: %s', session_id, exc)
                except Exception:
                    log.warning('Connected history capture failed for %s; saved cursor retained', session_id, exc_info=True)
                with _LOCK:
                    if not _WORK.get(key):
                        retire()
                        return
                    _WORK[key] = False
        finally:
            with _LOCK:
                retire()
    try:
        threading.Thread(target=work, name='connected-history-capture', daemon=True).start()
    except (RuntimeError, OSError) as exc:
        # A failed launch has no worker to release the waiters. Leave the
        # boundary due so even the same chat activity can be tried again.
        with _LOCK:
            _SEEN.pop(key, None)
            retire()
        log.warning("Could not start history capture for %s (%s)", session_id, type(exc).__name__)


def _capture_now(root, adapter, session_id, cwd, seconds=20):
    """The first copy of a chat whose own agent asks about its past, waited for as long as an answer may take."""
    if not enabled() or not cwd or not Path(cwd).is_dir() or _kept(ContinuityCapsule(cwd, session_id, state_root=root)):
        return
    schedule_capture(root, adapter, session_id, cwd)
    key = _capture_key(root, session_id, cwd)
    with _LOCK:
        done = _DONE.get(key)
    if done is not None:
        done.wait(seconds)


def _original_holds(capsule, adapter, session_id, cwd):
    """Whether the chat as its own app has it now still says everything this copy says."""
    with closing(sqlite3.connect(database_address((capsule.archive_dir / 'connected.sqlite3').resolve()), uri=True, timeout=5)) as db:
        missing = dict(db.execute('SELECT source,fingerprint FROM provider_items'))
        for (metadata,) in db.execute('SELECT metadata FROM records'):
            source = str(json.loads(metadata).get('source') or '')
            if source not in missing and source.removesuffix(':metadata') not in missing:
                return False  # something that Neyvia added itself: no other place has it
    reader, before = adapter, None
    if getattr(adapter, 'app', None) == 'opencode' and callable(getattr(adapter, '_database', None)):
        from .connected_recall_opencode import OpenCodeHistoryReader
        reader = OpenCodeHistoryReader(adapter, session_id, cwd, {})
    while missing:
        page = reader.read(session_id, before_seq=before, limit=200)
        for item in page.items:
            if item.id == TRANSCRIPT_UNAVAILABLE:
                raise HistoryUnreadable(str(item.data.get('text') or ''))
            source = page.session.app + ':' + item.id
            if missing.get(source) == hashlib.sha256(_json(item.public()).encode()).hexdigest():
                del missing[source]
        oldest = min((item.seq for item in page.items), default=None)
        if not page.has_earlier or oldest is None or (before is not None and oldest >= before):
            break
        before = oldest
    return not missing


def drop_unopened_copy(root, adapter, session_id, cwd, *, dry=False):
    """Remove the copy of a chat that was only ever listed, once its original is proved to hold all of it. True when it
    went, or with ``dry`` when it could go. A copy that holds more than the original stays for good."""
    key = _capture_key(root, session_id, cwd)
    capsule = ContinuityCapsule(cwd, session_id, state_root=root)
    folder, archive = capsule.directory, capsule.archive_dir

    def unwanted():
        if key in _OPENED or key in _WORK:
            return False
        with _ARCHIVE_LOCK:
            if str(archive) in _ARCHIVES:
                return False
        names = {path.name for path in folder.iterdir()} | {path.name for path in archive.iterdir()}
        return names <= {'history', 'connected.sqlite3', 'connected.sqlite3-wal', 'connected.sqlite3-shm'} and not _kept(capsule)

    if not (archive / 'connected.sqlite3').is_file() or not unwanted():
        return False
    if dry:
        return True
    if not _original_holds(capsule, adapter, session_id, cwd):
        # Never looked at again: from here on it is a copy somebody may need.
        saved = capsule.connected_archive()
        with saved.transaction():
            saved.set_state({**saved.state(), 'kept': True})
        return False
    gone = folder.with_name(folder.name + GONE)
    with _LOCK, _ARCHIVE_LOCK:  # nobody opens this chat's copy between the last look and the rename
        if not unwanted():
            return False
        try:
            os.rename(folder, gone)
        except OSError:
            return False  # another program reads it: the next clean-up tries again
    from .agent_cleanup import remove_tree
    remove_tree(str(gone))
    return True


def restore(capsule, message, *, harness=None, adapter=None):
    """Atomically consume one completed boundary or an actual harness change."""
    if not enabled():
        return message
    _retry_boundaries(capsule)
    pending = _state(capsule)
    if pending.get('generation', 0) > pending.get('restoredGeneration', 0):
        key = (str(capsule.state_root), capsule.scope, str(capsule.root))
        with _LOCK:
            done = _DONE.get(key)
        if done is None and adapter is not None and pending.get('capturedGeneration', 0) < pending['generation']:
            # A failed worker leaves the boundary due. Reading that same state
            # again cannot repair it. Retry the copy on the usual worker.
            schedule_capture(capsule.state_root, adapter, capsule.scope, capsule.root)
            with _LOCK:
                done = _DONE.get(key)
        # Ordinary sends never wait. A restore following compaction must not
        # overtake the background capture of the turn that just finished.
        if done is not None and not done.wait(1 if harness == 'codex' else 30):
            raise TimeoutError('The preceding history is still being saved; compaction recall was not consumed')
    if not capsule.has_history():
        return message
    if not pending and not capsule.legacy_history and not (capsule.archive_dir / 'index.json').is_file():
        with _LOCK:
            if any(work[1:2] == (capsule.scope,) for work in _WORK):
                return message  # its first copy is being made, so nothing is due yet: a send never waits for that
    prior_harness = pending.get('lastHarness') or pending.get('app')
    if pending and pending.get('generation', 0) <= pending.get('restoredGeneration', 0) and not (
            harness and prior_harness and harness != prior_harness):
        return message  # no writer lock, packet build or disk write on ordinary sends
    archive = capsule.connected_archive()
    with archive.transaction():
        state = _state(capsule)
        generation = state.get('generation', 0)
        if state.get('capturedGeneration', 0) < generation:
            raise ValueError('The preceding history has not finished saving; compaction recall was not consumed')
        switched = bool(harness and (state.get('lastHarness') or state.get('app')) and harness != (state.get('lastHarness') or state.get('app')))
        # An archive predating this mechanism is the existing C2 handoff seam.
        legacy = not state and capsule.has_history()
        due = generation > state.get('restoredGeneration', 0) or switched or legacy
        if not due and state.get('initialized') and (not harness or state.get('lastHarness') == harness):
            return message
        result = message
        # A turn clock and writer line have the same fence as a capsule. A
        # clock by itself must not suppress recall on the direct retry.
        if due and not (START in message and f'"schema":"{SCHEMA}"' in message):
            packet = capsule.packet()['content']
            if packet:
                result = packet + '\n' + message
                state['restoredGeneration'] = generation
        if harness:
            state['lastHarness'] = harness
        state['initialized'] = True
        archive.set_state(state)
        return result


def _words(text):
    return _related(set(re.findall(r'[\w.-]+', text.casefold())))


def _related(words):
    # Small, deterministic concept expansion; no embedding downloads or calls.
    groups = (('error', 'failed', 'failure', 'exception', 'traceback'),
              ('file', 'files', 'path', 'edited', 'changed'),
              ('decision', 'decided', 'choose', 'chose', 'selected'),
              ('pending', 'unfinished', 'remaining', 'todo', 'blocked'))
    for group in groups:
        if words.intersection(group):
            words.update(group)
    return words


_REMOVED = '[redacted private key] [redacted auth] [redacted]'  # what strip_secrets leaves in place of a secret


def recall_arm(history_items, query, *, limit=5, chars=700):
    """Pure benchmark seam: exact phrase + expanded word relevance, cited excerpts.

    Accepts dictionaries (id/handle, seq/sequence, data/content) or public Items.
    Does not mutate, read files, call models, or choose a conversation.
    """
    if not isinstance(query, str) or not query.strip() or len(query) > 4000:
        raise ValueError('query must contain 1..4000 characters')
    limit, chars = max(1, min(int(limit), 20)), max(100, min(int(chars), 2000))
    terms, phrase = _words(query), query.casefold()
    # Taking secrets out of a text costs far more than looking for words in it. It only removes text and leaves the words
    # of _REMOVED, so what the unstripped text contains is the most a row can score: only rows that can still be among
    # the best are stripped and scored. The answer is the same as scoring every row.
    possible = []
    for index, value in enumerate(history_items):
        row = value.public() if hasattr(value, 'public') else value
        content = row.get('content', row.get('data', row))
        saved = isinstance(content, str)
        text = content if saved else _json(_clean(content))
        folded = text.casefold()
        found = _related({term for term in terms if term in folded or term in _REMOVED}) & terms
        exact = phrase in folded or phrase in _REMOVED or '[' in phrase or ']' in phrase
        if found or exact:
            possible.append((1000 * exact + len(found) / max(1, len(terms)), index, row, text, saved))
    best = []
    for most, index, row, text, saved in sorted(possible, key=lambda r: (r[0], r[1]), reverse=True):
        if len(best) == limit and (most, index) < best[0][:2]:
            break
        if saved:
            text = _clean(text)
        folded = text.casefold()
        overlap = terms.intersection(_words(text))
        exact = phrase in folded
        if not exact and not overlap:
            continue
        positions = [folded.find(word) for word in terms if word in folded]
        at = folded.find(phrase) if exact else min(positions, default=0)
        start = max(0, at - chars // 4)
        heapq.heappush(best, (1000 * exact + len(overlap) / max(1, len(terms)), index,
                       {'step': row.get('handle') or row.get('id') or str(index + 1),
                        'sequence': row.get('sequence', row.get('seq', index + 1)),
                        'offset': start, 'text': text[start:start + chars],
                        'excerpted': len(text) > chars}))
        if len(best) > limit:
            heapq.heappop(best)
    return [row for _, _, row in sorted(best, key=lambda r: (r[0], r[1]), reverse=True)]


def _refuse_other_chat(args):
    if not enabled():
        raise ValueError('Connected history recall is disabled (NEYVIA_COMPACT_RECALL=0)')
    if any(k in args for k in ('sessionId', 'conversationId', 'root', 'project')):
        raise ValueError('History identity is supplied by Neyvia; omit chat and folder arguments')


def nothing_recorded(name, args):
    """The whole answer for a chat with nothing recorded, as in its first turn: empty, and shaped like any other answer."""
    _refuse_other_chat(args)
    row = {'ok': True, 'historical': True, 'status': 'not_captured', 'snippets': [],
           'message': 'Nothing of this chat is recorded yet. Its earlier steps can be looked up after a turn has ended.'}
    if name.endswith('zoom'):
        row.update(step=args.get('step', ''), text='', nextOffset=None)
    return row


def history_tool(capsule, name, args):
    """The caller supplies a host-bound capsule, never a prompt-selected chat."""
    _refuse_other_chat(args)
    if not capsule.has_history():
        return nothing_recorded(name, args)
    archive = capsule._archive()
    if name.endswith('zoom'):
        step = args.get('step')
        if not (archive.has(step) if hasattr(archive, 'has') else any(row['handle'] == step for row in archive.records)):
            raise ValueError('That step does not belong to this chat')
        result = json.loads(archive.read(step, start=args.get('offset', 0), count=args.get('chars', 8000)))
        return {'ok': True, 'step': step, **result, 'nextOffset': result['nextStart'], 'historical': True}
    query, limit = args.get('query') or args.get('pattern', ''), args.get('limit', 5)
    if hasattr(archive, 'contents'):
        snippets = recall_arm(archive.contents(), query, limit=limit)
        for snippet in snippets:  # every step that is shown is checked; the ones that did not match are only read
            archive._load(snippet['step'])
    else:
        snippets = recall_arm([archive._load(row['handle']) | {'handle': row['handle']} for row in archive.records], query, limit=limit)
    return {'ok': True, 'historical': True,
            'method': 'exact phrase and expanded word overlap; no embedding model',
            'snippets': snippets}


def bound_history(backend, name, args, *, context=None):
    """Authenticated mod sender or private launcher binding; no project-wide scan."""
    from .connected_sessions.authors import current_sender
    sender = current_sender()
    if sender.author == 'agent':
        from .connected_sessions.broker import broker_for
        broker = broker_for(backend.root, backend)
        from .connected_sessions.registry import ConnectedError
        try:
            summary = broker.require_summary(sender.identity)
        except ConnectedError as exc:
            if exc.code != 'session_not_found':
                raise
            return nothing_recorded(name, args)  # a chat's first turn: its app does not list it yet
        if not summary.cwd:
            return nothing_recorded(name, args)  # steps are recorded per folder, and this chat has none
        capsule = ContinuityCapsule(summary.cwd, summary.id, state_root=backend.root)
        _capture_now(broker.root, broker._adapter(summary.app), summary.id, summary.cwd)
    else:
        from .chat_work import CALLER_CHAT
        scope = CALLER_CHAT.get() or os.environ.get('NEYVIA_PROOF_CONVERSATION_ID')
        if not scope or context is None:
            raise ValueError('This lookup needs a chat identity supplied by Neyvia')
        capsule = ContinuityCapsule(context.project_path, scope, state_root=context.root)
    return history_tool(capsule, name, args)


def launched_history(caller, name, args):
    """The history of the chat this tool process was started for (chat_work_team.BOARD_CALLER, from the launcher). A chat
    that asks before each change holds no credential the service could know it by, so it is read here, in its own process."""
    from .connected_sessions.registry import parse_session_id
    from .learned_rules import bound_chat
    state, folder, session = caller
    if not parse_session_id(session):  # a first turn has the name of its run until the app names the chat
        session = (bound_chat(state, folder, session) or {}).get('chat')
    if not session:
        return nothing_recorded(name, args)
    return history_tool(ContinuityCapsule(folder, session, state_root=state), name, args)


def native_history(registry, name, args):
    """Return a connected result, or None for the existing native fading path.

    The private launcher binding takes priority over the auto-filled sessionId;
    prompt arguments cannot choose a different chat even on the fading fallback.
    """
    from .chat_work import CALLER_CHAT
    from .native_spawn_contracts import SPAWN_PARENT
    scope = SPAWN_PARENT.get() or CALLER_CHAT.get() or os.environ.get('NEYVIA_PROOF_CONVERSATION_ID')
    if not scope or str(scope).startswith('http-owner:'):
        return None
    claimed = args.get('sessionId')
    if claimed is not None and claimed != scope:
        raise ValueError('History lookup is limited to the current chat')
    capsule = ContinuityCapsule(registry.root, scope, state_root=os.environ.get('NEYVIA_PROOF_ROOT') or os.environ.get('NEYVIA_QUESTION_ROOT') or os.environ.get('NEYVIA_UI_STATE_ROOT'))
    if not capsule.has_history():
        return None
    # Native chats also have file-based continuity capsules. Their existing
    # numeric fading steps must not be mistaken for connected step handles.
    from .connected_sessions.registry import parse_session_id
    if not (capsule.archive_dir / 'connected.sqlite3').is_file() and not (
            parse_session_id(scope) or str(scope).startswith('codex-run:')):
        return None
    return history_tool(capsule, name, {k: v for k, v in args.items() if k != 'sessionId'})
