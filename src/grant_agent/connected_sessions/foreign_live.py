"""Exact cross-process Native stream binding and bounded, read-only projection."""
from __future__ import annotations

import hashlib
import json
import copy
import threading
import time
from pathlib import Path

from ..chat_run_control import _owner_alive, _runtime_alive
from ..chat_stream import read_chat_stream
from .neyvia_items import LiveTurn

_lock = threading.RLock()
_cache = {}  # (root, conversation, turn, ordinal) -> [last use, byte cursor, LiveTurn]
_MAX_CACHE = 32
_TTL = 600


def _path(root, cid):
    digest = hashlib.sha256(cid.encode('utf-8')).hexdigest()
    return Path(root) / '.agent_control' / 'connected_native_live' / (digest + '.json')


def bind(root, cid, user_id, turn_id):
    from ..durability import atomic_write_json
    atomic_write_json(_path(root, cid), {'conversationId': cid, 'userTurnId': user_id, 'turnId': turn_id})


def binding(root, cid):
    try:
        path = _path(root, cid)
        if path.stat().st_size > 4096:
            return None
        row = json.loads(path.read_text(encoding='utf-8'))
        if (isinstance(row, dict) and row.get('conversationId') == cid
                and all(isinstance(row.get(k), str) and row[k] for k in ('userTurnId', 'turnId'))):
            return row
    except (OSError, ValueError):
        pass
    return None


def running(root, turn_id):
    from ..chat_run_control import _read_json, _run_path
    try:
        state = _read_json(_run_path(Path(root), turn_id))
        if not state or state.get('turnId') != turn_id or state.get('state') != 'running' or not _owner_alive(state):
            return False
        processes = [p for p in state.get('runtimeProcesses') or [] if isinstance(p, dict) and p.get('processId')]
        return not processes or any(_runtime_alive(p) for p in processes)
    except (OSError, ValueError, TypeError):
        return False


def project(root, cid, turn_id, ordinal, sid):
    """Advance at most 512 KiB per poll; retain partial replay across polls."""
    key = (str(Path(root).resolve()), cid, turn_id, ordinal)
    with _lock:
        now = time.monotonic()
        for old in [k for k, v in _cache.items() if now - v[0] > _TTL]:
            _cache.pop(old, None)
        if key not in _cache:
            while len(_cache) >= _MAX_CACHE:
                _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
            _cache[key] = [now, 0, LiveTurn(sid, turn_id, ordinal)]
        entry = _cache[key]
        entry[0] = now
        for _ in range(4):
            snapshot = read_chat_stream(Path(root), turn_id, entry[1])
            cursor = int(snapshot.get('cursor') or 0)
            # A truncated/replaced stream needs a clean replay, not duplicated deltas.
            if cursor < entry[1]:
                entry[1], entry[2] = 0, LiveTurn(sid, turn_id, ordinal)
                break
            events = snapshot.get('events') or []
            entry[2].apply(events)
            if cursor == entry[1]:
                break
            entry[1] = cursor
        # Readers can have different cursors concurrently. Never expose the
        # mutable projection while another poll is applying a new batch.
        return copy.deepcopy(entry[2])
