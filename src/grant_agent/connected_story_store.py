"""Bounded Story transport. The poll never serializes the transcript's tool details."""
from collections import OrderedDict
import hashlib
import json
import logging
from pathlib import Path
import threading
import secrets
import time
import traceback
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

from . import connected_row_store as row_store
from .connected_story import moments
from .connected_task_facts import task_history_facts
from .connected_story_account import account

PAGE_SIZE = 20
DETAIL_SIZE = 40
_stories = OrderedDict()
_task_histories = OrderedDict()  # Small navigation facts outlive the eight full Story snapshots.
_lock = threading.Lock()
_navigation = OrderedDict()
_navigation_locks = {}
# One worker: Python runs one thread's code at a time, and four filling histories took the open chat's turn (2 Nov, this
# PC's chats while 11 filled: its read 1.4-2.2 s with four workers, 0.55-0.92 s with one). Chats take turns a step each.
_backfill_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sidebar-history')
_backfilling = set()
_served_held = set()  # chats whose sidebar row was served the page already read while a read of them was running
_refreshers = OrderedDict()  # the sidebar's refresh for each chat it lists, told when such a read publishes
FILL_REST = 0.5  # between two earlier-history reads a fill rests as long as the read took, at most this long
_read_failures = OrderedDict()
_retry_timers = {}
_next_retry = None
READ_RETRY_DELAYS = (5, 30, 120)
UNCHANGED_S = 6 * 3600.0  # a listed chat whose files have not changed is not read again for this long
SETTLED_S = 60.0  # a transcript untouched for this long has its sidebar row kept for the next start
FULL_PAGES = 12  # listed chats whose read transcript stays in memory; the others keep what their sidebar row shows
_log = logging.getLogger(__name__)


def _arm_retries_locked():
    """One timer for all chats; waiting retries never need a thread per chat."""
    global _next_retry
    if not _retry_timers:
        if _next_retry:
            _next_retry[1].cancel()
        _next_retry = None
        return
    at = min(job['at'] for job in _retry_timers.values())
    if _next_retry and _next_retry[0] <= at:
        return
    if _next_retry:
        _next_retry[1].cancel()
    def wake():
        global _next_retry
        with _lock:
            if _next_retry is None or _next_retry[1] is not timer:
                return  # A cancelled timer can already have been waiting for this lock.
            _next_retry = None
            now = time.monotonic()
            due = [key for key, job in _retry_timers.items() if job['at'] <= now]
            jobs = [_retry_timers.pop(key)['run'] for key in due]
            _arm_retries_locked()
        for run in jobs:
            run()
    timer = threading.Timer(max(0, at - time.monotonic()), wake)
    timer.daemon = True
    _next_retry = (at, timer)
    timer.start()


def _read_reason(error):
    # Never put a provider's raw exception (which can contain chat text) in a row or log.
    error = _read_cause(error)
    if isinstance(error, FileNotFoundError):
        return 'History file moved or was deleted'
    if isinstance(error, PermissionError):
        return 'History file access was denied'
    if isinstance(error, (json.JSONDecodeError, UnicodeError)):
        return 'History file is incomplete or damaged'
    if isinstance(error, TimeoutError):
        return 'Chat service is not answering'
    return 'Earlier history is unavailable'


def _read_cause(error):
    # The broker wraps file and decoder errors in ConnectedError. Preserve the
    # useful classification without exposing its provider-authored message.
    seen = set()
    while error.__cause__ is not None and id(error) not in seen:
        seen.add(id(error))
        error = error.__cause__
    return error


def read_failure_fields(error):
    """Diagnostics safe for both logs and UI; never include exception messages."""
    cause = _read_cause(error)
    return {'class': type(cause).__name__, 'errno': getattr(cause, 'errno', None),
            'code': getattr(error, 'code', None), 'reason': _read_reason(error)}


def navigation_failed(broker, root, session_id, error, *, backfill=False):
    """Retain facts during recovery. Only repeated failed reads count as a read error."""
    key = _key(broker, root, session_id)
    fields = read_failure_fields(error)
    reason = fields['reason']
    cause = _read_cause(error)
    with _lock:
        previous = _read_failures.get(key)
        attempts = (previous['attempts'] if previous else 0) + 1
        _read_failures[key] = {'attempts': attempts, 'reason': reason, 'backfill': backfill,
                              'notify': previous.get('notify') if previous else None,
                              'retryAt': time.monotonic() + READ_RETRY_DELAYS[min(attempts - 1, len(READ_RETRY_DELAYS) - 1)]}
        _read_failures.move_to_end(key)
        while len(_read_failures) > 400:
            retired, _ = _read_failures.popitem(last=False)
            _retry_timers.pop(retired, None)
        _arm_retries_locked()
    locations = [f'{Path(frame.f_code.co_filename).name}:{line} ({frame.f_code.co_name})'
                 for frame, line in traceback.walk_tb(cause.__traceback__)][-8:]
    _log.warning('History read failed: session=%s exception=%s errno=%s code=%s reason=%s attempt=%s stack=%s',
                 session_id, fields['class'], fields['errno'], fields['code'], reason,
                 attempts, ' > '.join(locations))
    return _navigation_status(key)


def _navigation_status(key, page=None):
    with _lock:
        failure = _read_failures.get(key)
        held = _navigation.get(key, {}).get('page', {}) if page is None else page
        result = {k: v for k, v in held.items() if k not in ('readError', 'readErrorReason', 'readPending')}
        if 'taskHistory' not in result:
            result['taskHistory'] = deepcopy(_task_histories.get(key, {'incomplete': True}))
        if failure:
            confirmed = failure['attempts'] > len(READ_RETRY_DELAYS)
            result.update(readError=confirmed, readPending=not confirmed,
                          readErrorReason=failure['reason'] if confirmed else None)
            if failure['backfill'] and result['taskHistory'].get('recent'):
                # A requested fill that failed is still owed: the row says so until its retry reads the history.
                facts = {**result['taskHistory'], 'incomplete': True}
                facts.pop('recent', None)
                result['taskHistory'] = facts
        return result


def _navigation_succeeded(key, *, backfill=False):
    with _lock:
        failure = _read_failures.get(key)
        # A newest-page read cannot prove that an earlier-page failure was repaired.
        if failure and failure['backfill'] and not backfill:
            return
        _read_failures.pop(key, None)
        _retry_timers.pop(key, None)
        _arm_retries_locked()
    if failure and failure.get('notify'):
        _notify_navigation(failure['notify'], key)


def _notify_navigation(notify, key):
    try:
        notify()
    except Exception as error:
        # A disconnected UI must not turn a successful history read into a failed one.
        _log.warning('History refresh notification failed: session=%s exception=%s', key[2], type(error).__name__)


def helper_changed(broker, root, session_id):
    """A chat this one started began or ended: lists that show this one read it again, so they put that chat under it."""
    if not session_id:
        return
    key = _key(broker, root, session_id)
    with _lock:
        held, refresh = _navigation.get(key), _refreshers.get(key)
        if held is not None:
            held['checked'] = float('-inf')
    if refresh:
        _notify_navigation(refresh, key)


def navigation_preview(broker, root, session_id):
    """Sidebar read with bounded recovery, including failures on a chat's first open."""
    broker._host_check(session_id)
    key = _key(broker, root, session_id)
    with _lock:
        failure = _read_failures.get(key)
    if failure:
        # The background recovery owns retries, including when the deadline passes
        # while a poll is in flight. Polls cannot consume the retry budget.
        return _navigation_status(key)
    try:
        page = navigation_page(broker, root, session_id, wait=False)
        _navigation_succeeded(key)
        return _navigation_status(key, page)
    except Exception as error:
        return navigation_failed(broker, root, session_id, error)


def _key(broker, root, session_id):
    return (id(broker), str(Path(root).resolve()), session_id)


def _media(asset):
    # Never expose the unbounded list of every transcript item naming this file.
    return {key: str(asset[key])[:2048] for key in ("kind", "mediaRef", "url", "name", "mime") if asset.get(key)}


def short(row, media_limit=2):
    result = {key: row[key] for key in ("id", "itemId", "seq", "at", "kind", "title", "status", "replyTo", "reasoningCount") if key in row}
    result.update(text=row["text"][:400], media=[_media(asset) for asset in row["media"][-media_limit:]],
                  detailCount=len(row["details"]), mediaCount=len(row["media"]),
                  hasMoreText=len(row["text"]) > 400, hasAnswer=bool(row.get("answer")))
    return result


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).digest()


def _fingerprints(items, assets):
    media = {}
    for asset in assets:
        digest = _hash({key: value for key, value in asset.items() if key not in ("itemIds", "_stat")})
        for ident in asset.get("itemIds") or [asset.get("storyItemId") or asset.get("itemId")]:
            media.setdefault(ident, []).append(digest)
    return [(_hash(item), tuple(sorted(media.get(item.get("id"), [])))) for item in items]


def _resume(rows, mark):
    prefix = rows[:mark["rowCount"]]
    if prefix:
        prefix[-1] = {**prefix[-1], "details": prefix[-1]["details"][:mark["detailCount"]],
                      "media": prefix[-1]["media"][:mark["mediaCount"]], "reasoningCount": mark["reasoningCount"]}
    return {"rows": prefix, "pending": mark["pending"], "firstProgress": mark["firstProgress"]}


def publish(broker, root, session_id, items, assets, complete, *, models=(), provider=""):
    key = _key(broker, root, session_id)
    with _lock:
        previous = _stories.get(key)
    revision = getattr(items, "version", None)
    # Media can finish writing without a transcript edit. Compare its metadata,
    # never the transcript or the potentially large itemIds association lists.
    media_version = tuple(tuple((key, str(value)) for key, value in sorted(asset.items())
                                if key not in ("itemIds", "_stat")) for asset in assets)
    fingerprints = None if revision is not None else _fingerprints(items, assets)
    changed = 0
    unchanged = False
    if previous and revision is not None:
        same_media = previous.get("mediaVersion") == media_version
        unchanged = previous.get("itemVersion") == revision and same_media
        if same_media and previous.get("itemVersion") == getattr(items, "previous_version", None):
            changed = items.changed_from
    elif previous and previous.get("fingerprints") is not None:
        old = previous["fingerprints"]
        while changed < min(len(old), len(fingerprints)) and old[changed] == fingerprints[changed]:
            changed += 1
        unchanged = changed == len(fingerprints) == len(old)
    if unchanged:
        entry = previous
    else:
        start, state, checkpoints = 0, None, {}
        if previous:
            start = max(index for index in previous["checkpoints"] if index <= changed)
            mark = previous["checkpoints"][start]
            state = _resume(previous["rows"], mark)
            checkpoints = {index: value for index, value in previous["checkpoints"].items() if index < start}
        rows = moments(items[start:], assets, state=state, offset=start,
                       checkpoint=lambda index, value: checkpoints.__setitem__(index, value))
        # An opaque revision identifies a published snapshot. Hashing every row
        # duplicates extraction work and is unnecessary for refresh detection.
        version = secrets.token_hex(12)
        entry = {"rows": rows, "indices": {row["id"]: i for i, row in enumerate(rows)}, "version": version,
                 "taskHistory": task_history_facts(rows), "account": account(items, rows),
                 "fingerprints": fingerprints, "checkpoints": checkpoints,
                 "itemVersion": revision, "mediaVersion": media_version}
    if bool(entry['taskHistory'].get('incomplete')) != (not complete):
        facts = {**entry['taskHistory']}
        if complete:
            facts.pop('incomplete', None)
        else:
            facts['incomplete'] = True
        entry = {**entry, 'taskHistory': facts}
    retired = []
    with _lock:
        _stories[key] = entry
        _stories.move_to_end(key)
        _task_histories[key] = entry["taskHistory"]
        _task_histories.move_to_end(key)
        if key in _navigation:
            _navigation[key]['page'] = {**_navigation[key]['page'], 'taskHistory': entry['taskHistory']}
        while len(_task_histories) > 400:
            _task_histories.popitem(last=False)
        while len(_stories) > 8:
            retired.append(_stories.popitem(last=False)[0][2])
    if retired:
        from .connected_run_view import clear_media_session
        for ident in retired:
            clear_media_session(ident)
    if complete:
        _navigation_succeeded(key, backfill=True)
    summary = {**entry["account"], "complete": complete, "revision": entry["version"]}
    from .connected_story_summary import summary as story_summary
    summary["narrative"] = story_summary(root, session_id, items, entry["rows"], entry["account"], complete,
                                       notify=broker._publish, models=models, provider=provider)
    picture = entry["indices"].get(summary.get("mediaMoment"))
    summary["media"] = short(entry["rows"][picture], 1) if picture is not None else None
    return {"account": summary, "count": len(entry["rows"]), "moments": [short(row, 1) for row in entry["rows"][-3:]], "version": entry["version"],
            "complete": complete, "observedItems": len(items)}


def navigation_page(broker, root, session_id, *, backfill=False, wait=True):
    """Refresh parent facts without media discovery or reads of child agents.

    Share the run view's incremental transcript: unchanged local rollouts need
    only a stat; other providers get a newest-page read at most every two seconds.
    Cold rows explicitly remain incomplete while older history fills in.
    Without ``wait``, a chat being read already answers the page last read (still
    marked incomplete when it is) and its sidebar row is refreshed when that read
    publishes; a chat never read yet is always read.
    """
    broker._host_check(session_id)
    key = _key(broker, root, session_id)
    with _lock:
        guard = _navigation_locks.setdefault(key, threading.RLock())
        held = _navigation.get(key)
        # Tried and noted under _lock, released under _lock: a row served meanwhile is never missed by the refresh.
        busy = not wait and held is not None and not guard.acquire(blocking=False)
        if busy:
            _served_held.add(key)
            return held['page']
    if wait or held is None:
        guard.acquire()
    try:
        return _navigation_read(broker, session_id, key, backfill)
    finally:
        with _lock:
            guard.release()
            refresh = _refreshers.get(key) if key in _served_held else None
            _served_held.discard(key)
        if refresh:
            _notify_navigation(refresh, key)


def _change_marker(broker, session_id):
    """A cheap "has this chat been written to" mark: a Codex rollout's, else the app adapter's own. None when the
    app has none, so the chat is read every time."""
    from .connected_run_view import _marker
    marker = _marker(session_id)
    parts = str(session_id).split(':', 3)
    if marker is not None or len(parts) != 4 or parts[0] != 'external':
        return marker
    try:
        hook = getattr(broker._adapter(parts[1]), 'change_marker', None)
        return hook(session_id) if callable(hook) else None
    except Exception:  # noqa: BLE001 - without a mark the chat is simply read
        return None


def _navigation_read(broker, session_id, key, backfill):
    from .connected_run_view import _history
    from .neyvia_sidebar_projection import row_items
    marker = _change_marker(broker, session_id)
    previous = _navigation.get(key)
    if previous is None and marker is not None and not backfill:
        page = row_store.load(key[1], session_id, marker)
        if page is not None:
            previous = {'page': page, 'revision': page['storyRevision'], 'rows': None, 'checkpoints': {}, 'kept': True,
                        'checked': time.monotonic(), 'marker': marker, 'count': len(page['items'])}
            with _lock:
                _task_histories[key] = page['taskHistory']
                _navigation[key] = previous
    if backfill and previous and previous['rows'] is None:
        previous = None  # only its sidebar row was kept: read the newest page again before going further back
    if not backfill and previous and previous['marker'] == marker:
        age = time.monotonic() - previous['checked']
        _keep_row(key, marker, previous)
        if age < 2 and not previous.get('kept'):
            return previous['page']
        if marker is not None and age < UNCHANGED_S:
            # Reading 100 listed chats again on every request took 10 s (15 Dec). The run can still change.
            latest = getattr(broker, 'latest_run', None)
            return {**previous['page'], 'run': latest(session_id)} if callable(latest) else previous['page']
    if backfill and previous:
        def reader(identity, **kwargs):
            return broker.read(identity, **kwargs) if kwargs.get('before_seq') is not None else previous['page']
        # Moments are rebuilt from the first item whenever earlier history arrives, so one step reads as much again
        # as is held (a 20,000-item chat rebuilds 4 times, not 45 times at 400 items a step). It reads 400 items at
        # a time and rests as long as each read took, so the chat screen's own read of this chat goes in between.
        goal, count = previous['count'] + max(400, previous['count']), previous['count']
        while True:
            started = time.monotonic()
            items, page, coverage = _history(broker, session_id, goal, reader=reader)
            if coverage['complete'] or len(items) >= goal or len(items) <= count:
                break
            count = len(items)
            time.sleep(min(FILL_REST, time.monotonic() - started))
        if len(items) <= previous['count'] and not coverage['complete']:
            raise OSError("Couldn't read the complete chat history")
    else:
        items, page, coverage = _history(broker, session_id, 2000, backfill=False)
    revision = items.version
    held = previous if previous and previous['rows'] is not None else None
    if held and held['revision'] == revision:
        rows, checkpoints = previous['rows'], previous['checkpoints']
    else:
        start, state, checkpoints = 0, None, {}
        if held and held['revision'] == items.previous_version:
            start = max(i for i in previous['checkpoints'] if i <= items.changed_from)
            state = _resume(previous['rows'], previous['checkpoints'][start])
            checkpoints = {i: value for i, value in previous['checkpoints'].items() if i < start}
        rows = moments(items[start:], [], state=state, offset=start,
                       checkpoint=lambda i, value: checkpoints.__setitem__(i, value))
    facts = task_history_facts(rows)
    if not coverage['complete']:
        with _lock:
            known = _task_histories.get(key)
            filling = key in _backfilling
        if known and known.get('pending') and not facts.get('pending'):
            facts.update(pending=known['pending'], pendingCount=known['pendingCount'])
        if not facts.get('pending'):
            saved = _saved_question(broker, session_id)
            if saved:
                facts.update(pending=saved, pendingCount=1)
        if backfill or filling:
            facts['incomplete'] = True
        else:
            # "Needs you" is read from the recent turns plus the questions Neyvia saved. Earlier history is read only when this chat's task list opens: filling every listed chat
            # after each restart held a core and 1.8 GB for a 600 MB transcript and kept Home on "Checking".
            facts['recent'] = True
    preview = {**page, 'items': items[-2000:], 'has_earlier': len(items) > 2000,
               'taskHistory': facts, 'storyRevision': revision,
               'truncated': not coverage['complete']}
    for field in ('readError', 'readErrorReason', 'readPending'):
        preview.pop(field, None)
    with _lock:
        _task_histories[key] = facts
        _navigation[key] = {'page': preview, 'revision': revision, 'rows': rows,
                            'checkpoints': checkpoints, 'checked': previous['checked'] if backfill and previous else time.monotonic(),
                            'marker': marker, 'count': len(items)}
        _navigation.move_to_end(key)
        while len(_navigation) > 400:
            _navigation.popitem(last=False)
        for old in list(_navigation)[:-FULL_PAGES]:
            entry = _navigation[old]
            if entry['rows'] is not None and old not in _backfilling:
                _navigation[old] = {**entry, 'page': {**entry['page'], 'items': row_items(entry['page']['items'])},
                                    'rows': None, 'checkpoints': {}}
        while len(_task_histories) > 400:
            _task_histories.popitem(last=False)
        entry = _navigation[key]
    _keep_row(key, marker, entry)
    _navigation_succeeded(key, backfill=backfill or coverage['complete'])
    return preview


def _keep_row(key, marker, entry):
    """Keep the row of a chat that has gone quiet, so the next start shows it without reading its transcript. One
    that waits for an answer is always read: its question can be answered elsewhere."""
    from .neyvia_sidebar_projection import row_items
    if marker is None or entry.get('kept') or time.time() - max((marker[0], *marker[2:3])) / 1e9 < SETTLED_S:
        return
    entry['kept'] = True
    page = {name: value for name, value in entry['page'].items() if name != 'run'}
    if not page['taskHistory'].get('pending'):
        saved = ':'.join(map(str, ('kept', *marker)))  # revision numbers start again with the service
        row_store.save(key[1], key[2], marker, {**page, 'items': row_items(page['items']), 'storyRevision': saved})


def _saved_question(broker, session_id):
    """An open question this chat asked through Neyvia, from the saved question record (no transcript read)."""
    path = Path(getattr(broker, 'root', '') or '.') / '.agent_control' / 'agent_questions.json'
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    global _questions_cache
    if _questions_cache[0] != stamp:
        try:
            rows = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        _questions_cache = (stamp, [row for row in rows if isinstance(row, dict) and row.get('status') == 'pending'])
    for row in _questions_cache[1]:
        names = {str(row.get('sessionId') or ''), str(row.get('conversationId') or '')} - {''}
        if session_id in names or any(session_id.endswith(':' + name) for name in names):
            return {'id': row.get('questionId'), 'at': row.get('createdAt'), 'kind': 'question', 'title': 'Needs you',
                    'text': str(row.get('question') or '')[:400], 'offset': None}
    return None


_questions_cache = (None, [])


def backfill_navigation(broker, root, session_id, notify, cancelled=lambda: False, fill=True):
    """Register the row's refresh; with ``fill`` read its earlier history in the background.

    The sidebar registers every listed chat without filling it; the task list fills the chat it opens."""
    key = _key(broker, root, session_id)
    with _lock:
        entry = _navigation.get(key)
        failure = _read_failures.get(key)
        if cancelled():
            _read_failures.pop(key, None)
            _retry_timers.pop(key, None)
            _arm_retries_locked()
            return
        if failure:
            failure['notify'] = lambda: None if cancelled() else notify()
        _refreshers[key] = lambda: None if cancelled() else notify()
        _refreshers.move_to_end(key)
        while len(_refreshers) > 400:
            _refreshers.popitem(last=False)
        if key in _backfilling or key in _retry_timers:
            return
        if failure and time.monotonic() < failure['retryAt']:
            _retry_timers[key] = {'at': failure['retryAt'], 'run': lambda: backfill_navigation(broker, root, session_id, notify, cancelled)}
            _arm_retries_locked()
            return
        facts = entry['page']['taskHistory'] if entry else {}
        if not failure and (not fill or not (facts.get('incomplete') or facts.get('recent'))):
            return
        _backfilling.add(key)
    def fill():
        # One step a turn: the next step of this chat queues behind the other listed chats' steps, so one long history
        # never holds the worker while the rest wait to stop "Checking earlier steps".
        earlier, more = True, False
        try:
            if not cancelled():
                with _lock:
                    failure = _read_failures.get(key)
                earlier = not failure or failure['backfill']
                page = navigation_page(broker, root, session_id, backfill=earlier)
                _navigation_succeeded(key, backfill=earlier)
                more = bool(page['taskHistory'].get('incomplete')) and not cancelled()
        except Exception as error:
            navigation_failed(broker, root, session_id, error, backfill=earlier)
        if more:
            _backfill_pool.submit(fill)
            return
        with _lock:
            _backfilling.discard(key)
            # Timers do not occupy the history worker while waiting.
            failed = key in _read_failures
        if failed:
            backfill_navigation(broker, root, session_id, notify, cancelled)
        if not cancelled():
            _notify_navigation(notify, key)
    _backfill_pool.submit(fill)


def task_history(broker, root, session_id, *, refresh=False, cached_only=False):
    """One fact source, including questions asked while the chat is closed."""
    broker._host_check(session_id)
    with _lock:
        cold = _key(broker, root, session_id) not in _task_histories
    if cold and cached_only:
        raise KeyError(session_id)
    if refresh or cold:
        return deepcopy(navigation_page(broker, root, session_id)['taskHistory'])
    with _lock:
        return deepcopy(_task_histories[_key(broker, root, session_id)])


def _offset(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def read(broker, root, session_id, body):
    from .connected_sessions.broker import ConnectedError
    # Reuse the same authenticated, host-scoped read as the run view. Cache rebuilds
    # and polls publish immutable entries, so one page cannot mix two revisions.
    for field in ("anchorId", "momentId"):
        if field in body and body[field] is not None and (not isinstance(body[field], str) or not body[field] or len(body[field]) > 2048):
            raise ConnectedError("invalid_request", f"{field} must be a nonempty string.", 400)
    broker._host_check(session_id)
    with _lock:
        entry = _stories.get(_key(broker, root, session_id))
    if entry is None:
        # Only cold reads build history. Existing pages use the snapshot published by polling.
        from .connected_run_view import build
        build(broker, Path(root), session_id)
        with _lock:
            entry = _stories[_key(broker, root, session_id)]
    rows = entry["rows"]
    total = len(rows)
    result = {"version": entry["version"], "count": total}
    if body.get("taskHistory") is True:
        result["taskHistory"] = task_history(broker, root, session_id, refresh=False)
        if result["taskHistory"].get("recent"):
            # Opening the task list is the one place the whole history is read; its row refreshes when filled.
            key = _key(broker, root, session_id)
            with _lock:
                refresh = _refreshers.get(key)
            backfill_navigation(broker, root, session_id, refresh or (lambda: None))
            result["taskHistory"] = {**result["taskHistory"], "incomplete": True}
            result["taskHistory"].pop("recent", None)
    ident = body.get("momentId")
    if ident:
        index = entry["indices"].get(ident)
        if index is None:
            raise ConnectedError("moment_not_found", "That moment is no longer available.", 404)
        row = rows[index]
        offset = _offset(body.get("detailOffset"))
        media_offset = _offset(body.get("mediaOffset"))
        result.update(moment={**short(row), "text": row["text"], "answer": row.get("answer"),
                              "details": row["details"][offset:offset + DETAIL_SIZE],
                              "media": [_media(asset) for asset in row["media"][media_offset:media_offset + PAGE_SIZE]]},
                      detailOffset=offset, mediaOffset=media_offset)
        return result
    limit = min(PAGE_SIZE, max(1, _offset(body.get("limit", PAGE_SIZE))))
    offset = max(0, total - limit) if body.get("latest") is True else min(_offset(body.get("offset")), max(0, total - 1))
    # An anchor keeps the same first moment on screen when earlier history arrives.
    if body.get("anchorId") in entry["indices"]:
        offset = entry["indices"][body["anchorId"]]
    result.update(offset=offset, moments=[short(row) for row in rows[offset:offset + limit]])
    return result
