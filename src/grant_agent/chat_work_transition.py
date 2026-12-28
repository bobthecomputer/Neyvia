"""Recoverable board/plan transition. Lock order: store-wide, then plan board.

This is a persistence primitive, not authorization to adopt or dispatch a session.
The caller supplies the complete worker-to-canonical-session mapping.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import chat_work_guard as guard, chat_work_team as team


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def store_lock(bus):
    return guard.locked(Path(bus.root) / '.neyvia' / 'chat-work' / 'transitions')


def _get(db, key):
    row = db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _put(db, key, value):
    db.execute('INSERT OR REPLACE INTO state(key,value) VALUES(?,?)', (key, _json(value)))


def _mapping(plan):
    mapping = {str(w['id']): w['sessionId'] for w in plan.get('workers', []) if w.get('sessionId')}
    if len(mapping) != sum(bool(w.get('sessionId')) for w in plan.get('workers', [])):
        raise ValueError('Duplicate worker identity')
    if any(not isinstance(v, str) or not v.strip() for v in mapping.values()) or len(set(mapping.values())) != len(mapping):
        raise ValueError('Session identities must be nonempty and unique')
    return mapping


def _keys(work_id, request_id):
    return ('chat-work:' + work_id, 'chat-work-transition-request:' + _digest([work_id, request_id]))


def _strict_board(path):
    # Unlike guard.read, malformed/missing files are not silently treated as empty.
    with Path(path).open(encoding='utf-8') as source:
        board = json.load(source)
    if not isinstance(board, dict):
        raise ValueError('Invalid board')
    return board


def commit(bus, expected_plan, candidate_plan, candidate_board, request_id, mapping):
    """Save a transition; on ambiguity leave the board marker for reconcile()."""
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError('Stable request id required')
    work_id = expected_plan['id']
    if candidate_plan.get('id') != work_id or _mapping(candidate_plan) != mapping:
        raise ValueError('Candidate plan and complete mapping disagree')
    if any(mapping.get(worker) != session for worker, session in _mapping(expected_plan).items()):
        raise ValueError('A transition cannot remove or reassign an existing session')
    path = team.board_path({**expected_plan, 'stateRoot': str(bus.root)})
    plan_key, request_key = _keys(work_id, request_id)
    request_digest = _digest(mapping)
    with store_lock(bus), guard.locked(path):
        board = _strict_board(path)
        guard.require_settled(board)
        with bus.connect() as db:
            existing = _get(db, request_key)
            if existing:
                if existing['digest'] != request_digest or existing['candidatePlan'] != candidate_plan or existing['candidateBoard'] != candidate_board:
                    raise ValueError('Request id already binds another transition')
                if existing['status'] == 'complete' and _get(db, plan_key) == candidate_plan and board == candidate_board:
                    return {'status': 'replayed', 'requestId': request_id}
                raise PermissionError('Existing transition requires inspection')
            if _get(db, plan_key) != expected_plan:
                raise ValueError('Plan changed; compare-and-swap refused')
            for row in db.execute("SELECT value FROM state WHERE key LIKE 'chat-work:%' AND key != ?", (plan_key,)):
                other = json.loads(row[0])
                if set(_mapping(other).values()) & set(mapping.values()):
                    raise ValueError('Session is already present in another plan')
            for worker, session in mapping.items():
                owner = _get(db, 'chat-work-session:' + _digest(session))
                if owner is not None and owner != {'sessionId': session, 'workId': work_id, 'workerId': worker}:
                    raise ValueError('Session is already owned by another plan')
        if candidate_board.get('transition') is not None:
            raise ValueError('Candidate board must be settled')
        for field in ('claims', 'posts', 'refusals'):
            if candidate_board.get(field) != board.get(field):
                raise ValueError('Transition must preserve board ' + field)
        record = {'requestId': request_id, 'digest': request_digest, 'workId': work_id,
                  'expectedPlan': expected_plan, 'candidatePlan': candidate_plan,
                  'expectedBoard': board, 'candidateBoard': candidate_board, 'mapping': mapping}
        guard.write(path, {**board, 'transition': record})
        with bus.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if _get(db, plan_key) != expected_plan or _get(db, request_key) is not None:
                raise ValueError('Plan or request changed during transition')
            for worker, session in mapping.items():
                key = 'chat-work-session:' + _digest(session)
                owner = _get(db, key)
                if owner is not None and owner != {'sessionId': session, 'workId': work_id, 'workerId': worker}:
                    raise ValueError('Session is already owned by another plan')
                _put(db, key, {'sessionId': session, 'workId': work_id, 'workerId': worker})
            _put(db, plan_key, candidate_plan)
            _put(db, request_key, {**record, 'status': 'committed'})
        return _finish(bus, path, record, request_key)


def _finish(bus, path, record, request_key):
    board = _strict_board(path)
    if board.get('transition') != record:
        return {'status': 'uncertain', 'reason': 'Board marker changed'}
    if board not in ({**record['expectedBoard'], 'transition': record},
                     {**record['candidateBoard'], 'transition': record}):
        return {'status': 'uncertain', 'reason': 'Board changed while transition was pending'}
    with bus.connect() as db:
        saved = _get(db, request_key)
        if not saved or saved not in ({**record, 'status': 'committed'}, {**record, 'status': 'complete'}) or _get(db, 'chat-work:' + record['workId']) != record['candidatePlan']:
            return {'status': 'uncertain', 'reason': 'Committed plan or request differs'}
        for worker, session in record['mapping'].items():
            if _get(db, 'chat-work-session:' + _digest(session)) != {'sessionId': session, 'workId': record['workId'], 'workerId': worker}:
                return {'status': 'uncertain', 'reason': 'Session index differs'}
    # Keep the marker in the first board write; only remove it after readback.
    guard.write(path, {**record['candidateBoard'], 'transition': record})
    if _strict_board(path) != {**record['candidateBoard'], 'transition': record}:
        return {'status': 'uncertain', 'reason': 'Candidate board readback differs'}
    with bus.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if _get(db, request_key) not in ({**record, 'status': 'committed'}, {**record, 'status': 'complete'}):
            raise RuntimeError('Transition record changed during completion')
        _put(db, request_key, {**record, 'status': 'complete'})
    guard.write(path, record['candidateBoard'])
    if _strict_board(path) != record['candidateBoard']:
        raise RuntimeError('Board clear readback differs')
    return {'status': 'completed', 'requestId': record['requestId']}


def validate_save(bus, plan):
    """Under store_lock, prevent a stale ordinary save losing indexed bindings."""
    mapping = _mapping(plan)
    with bus.connect() as db:
        for row in db.execute("SELECT value FROM state WHERE key LIKE 'chat-work-session:%'"):
            owner = json.loads(row[0])
            if owner.get('workId') == plan['id'] and mapping.get(owner.get('workerId')) != owner.get('sessionId'):
                raise PermissionError('Ordinary save would erase a transition session binding')
            if owner.get('workId') != plan['id'] and owner.get('sessionId') in mapping.values():
                raise PermissionError('Session belongs to another plan')


def reconcile(bus, work_id):
    """Only finish the exact committed record; never infer rollback or start sessions."""
    path = team.board_path({'id': work_id, 'stateRoot': str(bus.root)})
    with store_lock(bus), guard.locked(path):
        board = _strict_board(path)
        record = board.get('transition')
        if not isinstance(record, dict) or record.get('workId') != work_id or not record.get('requestId'):
            return {'status': 'refused', 'reason': 'No valid saved transition marker'}
        return _finish(bus, path, record, _keys(work_id, record['requestId'])[1])
