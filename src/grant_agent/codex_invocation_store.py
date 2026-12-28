"""Private Native execution provenance for Codex inventory frames.

The executor registers before each provider invocation. Saved stream frames are
checked against this independent record, never used to invent their own expected
coverage. This enumerates execution only; it cannot authorize recovery or prove
effect quiescence. No tool arguments, prompts, credentials or output are stored.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from .durability import atomic_write_json, file_transaction

SCHEMA = 'neyvia.codex-invocations.v1'
MAX_BYTES = 2 * 1024 * 1024
_ID = re.compile(r'^[A-Za-z0-9_.:-]{1,180}$')
_HEX = re.compile(r'^[0-9a-f]{32}$')


class InventoryCapacityReached(ValueError):
    """Recording capacity is exhausted; execution need not be turn-limited."""


def _path(root, turn_id):
    if not isinstance(turn_id, str) or not _ID.fullmatch(turn_id) or turn_id in {'.', '..'}:
        raise ValueError('An exact Native turn identity is required')
    folder = Path(root) / '.agent_control' / 'codex_invocations'
    if folder.is_symlink() or (hasattr(folder, 'is_junction') and folder.is_junction()):
        raise ValueError('Invocation store cannot be redirected')
    return folder / (turn_id + '.json')


def _load(path):
    if path.is_symlink() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Invocation record is invalid')
    value = json.loads(path.read_text(encoding='utf8'))
    if not isinstance(value, dict):
        raise ValueError('Invocation record must be an object')
    return value


def _native(root, turn_id):
    path = Path(root) / '.agent_control' / 'chat_runs' / (turn_id + '.json')
    value = _load(path)
    token = value.get('token')
    if value.get('turnId') != turn_id or not isinstance(token, str) or not _HEX.fullmatch(token):
        raise ValueError('Native registration is missing or changed')
    return value, hashlib.sha256(token.encode('ascii')).hexdigest()


def _matches_process(native, owner):
    if (not isinstance(owner, dict) or type(owner.get('pid')) is not int
            or not isinstance(owner.get('startedAt'), (int, float)) or owner['startedAt'] <= 0
            or native.get('processId') == owner['pid']):
        return False
    return any(isinstance(p, dict) and p.get('processId') == owner['pid']
               and p.get('processStartedAt') == owner['startedAt']
               for p in native.get('runtimeProcesses', []))


def _check_record(row, native, token_digest, turn_id):
    if (row.get('schema') != SCHEMA or row.get('nativeTurnId') != turn_id
            or row.get('nativeTokenDigest') != token_digest
            or row.get('nativeStartedAt') != native.get('startedAt')
            or not _matches_process(native, row.get('owner'))
            or native.get('codexInventoryExpected') != {'schema': SCHEMA, 'sessionId': row.get('sessionId')}
            or not isinstance(row.get('sessionId'), str) or not row['sessionId']
            or not isinstance(row.get('clTaskId'), str) or not row['clTaskId']
            or not isinstance(row.get('invocations'), list)):
        raise ValueError('Invocation record is not bound to this Native execution')


def _save(path, row):
    if len(json.dumps(row, ensure_ascii=True, allow_nan=False).encode('utf8')) > MAX_BYTES:
        raise InventoryCapacityReached('Invocation recording capacity reached')
    atomic_write_json(path, row)


class Recorder:
    """Owned by the actual registered Native runtime process, not model JSON."""
    def __init__(self, root, turn_id, session_id, cl_task_id):
        from .chat_run_control import process_started_at
        self.root, self.turn_id = Path(root), turn_id
        self.path = _path(root, turn_id)
        self.owner = {'pid': os.getpid(), 'startedAt': process_started_at(os.getpid())}
        native, token = _native(root, turn_id)
        if native.get('state') != 'running' or not _matches_process(native, self.owner):
            raise ValueError('Only the registered live Native runtime can record invocations')
        if not all(isinstance(x, str) and 0 < len(x) <= 240 for x in (session_id, cl_task_id)):
            raise ValueError('Native session and CL task are required')
        with file_transaction(self.path):
            if self.path.exists():
                raise ValueError('Native execution provenance already exists; reconcile without replacing it')
            row = {'schema': SCHEMA, 'nativeTurnId': turn_id, 'nativeTokenDigest': token,
                   'nativeStartedAt': native['startedAt'], 'owner': self.owner,
                   'sessionId': session_id, 'clTaskId': cl_task_id,
                   'state': 'open', 'invocations': [], 'internalCalls': [], 'createdAt': time.time()}
            _check_record(row, native, token, turn_id)
            _save(self.path, row)

    def _change(self, change):
        with file_transaction(self.path):
            native, token = _native(self.root, self.turn_id)
            row = _load(self.path)
            _check_record(row, native, token, self.turn_id)
            if native.get('state') != 'running' or row['owner'] != self.owner or row['state'] != 'open':
                raise ValueError('Native producer is no longer open')
            result = change(row)
            _save(self.path, row)
            return result

    def start_invocation(self):
        identity = uuid.uuid4().hex
        def change(row):
            row['invocations'].append({'id': identity, 'state': 'open', 'rounds': []})
        self._change(change)
        return Invocation(self, identity)

    def unavailable(self, reason):
        """Retain evidence and fail recovery closed without imposing a turn cap."""
        def change(row):
            row.update(state='unavailable', unavailableReason=reason)
        try:
            self._change(change)
        except InventoryCapacityReached:
            # The existing open record also refuses recovery. Never delete or
            # truncate it merely to fit the final availability annotation.
            pass

    def close(self):
        def change(row):
            if not row['invocations'] or any(x['state'] != 'closed' for x in row['invocations']):
                raise ValueError('Cannot seal missing or incomplete provider invocations')
            row.update(state='closed', closedAt=time.time())
        self._change(change)


class Invocation:
    def __init__(self, recorder, identity):
        self.recorder, self.invocation_id = recorder, identity

    def _change(self, change):
        def mutate(row):
            matches = [x for x in row['invocations'] if x['id'] == self.invocation_id]
            if len(matches) != 1 or matches[0]['state'] != 'open':
                raise ValueError('Provider invocation is not open')
            return change(matches[0], row)
        return self.recorder._change(mutate)

    def start_round(self, thread_id):
        if not isinstance(thread_id, str) or not _ID.fullmatch(thread_id):
            raise ValueError('Actual provider thread is required before admission')
        identity = uuid.uuid4().hex
        def change(invocation, row):
            if any(r['state'] != 'closed' for r in invocation['rounds']):
                raise ValueError('Previous provider round remains unresolved')
            invocation['rounds'].append({'roundId': identity, 'threadId': thread_id,
                                         'turnId': None, 'state': 'requested'})
        self._change(change)
        return identity

    def bind_turn(self, round_id, turn_id):
        if not isinstance(turn_id, str) or not _ID.fullmatch(turn_id):
            raise ValueError('Accepted provider turn is required')
        def change(invocation, _row):
            row = next(r for r in invocation['rounds'] if r['roundId'] == round_id)
            if row['state'] != 'requested' or row['turnId'] not in (None, turn_id):
                raise ValueError('Provider turn binding changed')
            row.update(turnId=turn_id, state='accepted')
        self._change(change)

    def finish_round(self, round_id, digest, complete):
        if not isinstance(digest, str) or not re.fullmatch(r'sha256:[a-f0-9]{64}', digest) or type(complete) is not bool:
            raise ValueError('Exact inventory digest and completeness are required')
        def change(invocation, _row):
            row = next(r for r in invocation['rounds'] if r['roundId'] == round_id)
            if row['state'] not in {'requested', 'accepted'}:
                raise ValueError('Provider round already closed')
            row.update(state='closed', digest=digest, complete=complete)
        self._change(change)

    def close(self):
        def change(invocation, _row):
            # A failed pre-model startup has no rounds. Persist it, but never
            # reinterpret that as a successfully enumerated provider execution.
            if any(r['state'] != 'closed' for r in invocation['rounds']):
                raise ValueError('Provider invocation has an unresolved round')
            invocation['state'] = 'closed'
        self._change(change)


def read_expected(root, turn_id, session_id):
    """Derive coverage from private execution provenance and actual terminal state."""
    path = _path(root, turn_id)
    with file_transaction(path):
        if path.with_suffix('.unavailable.json').exists():
            raise ValueError('Execution provenance recording became unavailable')
        native, token = _native(root, turn_id)
        row = _load(path)
        _check_record(row, native, token, turn_id)
        if native.get('state') not in {'finished', 'cancelled', 'failed', 'interrupted'}:
            raise ValueError('Native stream is not closed')
        if row['sessionId'] != session_id or row['state'] != 'closed' or not row['invocations']:
            raise ValueError('Private invocation coverage is incomplete')
        expected, seen = {}, set()
        for inv in row['invocations']:
            if not _HEX.fullmatch(inv['id']) or inv['id'] in expected or inv['state'] != 'closed' or not inv['rounds']:
                raise ValueError('Provider invocation coverage is incomplete')
            rounds = []
            for r in inv['rounds']:
                if (not _HEX.fullmatch(r['roundId']) or r['roundId'] in seen or r['state'] != 'closed'
                        or r.get('complete') is not True or not r.get('turnId')):
                    raise ValueError('Provider round is incomplete')
                seen.add(r['roundId'])
                rounds.append({k: r[k] for k in ('roundId', 'threadId', 'turnId')})
            expected[inv['id']] = rounds
        return expected, {inv['id']: {r['roundId']: r['digest'] for r in inv['rounds']} for inv in row['invocations']}


def _internal_change(root, turn_id, session_id, cl_task_id, change):
    from .chat_run_control import process_started_at
    path = _path(root, turn_id)
    with file_transaction(path):
        native, token = _native(root, turn_id)
        row = _load(path)
        _check_record(row, native, token, turn_id)
        if (native.get('state') != 'running' or row['owner'] != {'pid': os.getpid(), 'startedAt': process_started_at(os.getpid())}
                or row.get('state') not in {'open','closed'} or row['sessionId'] != session_id or row['clTaskId'] != cl_task_id
                or not isinstance(row.get('internalCalls'), list)):
            raise ValueError('Only this registered Native executor can record its internal calls')
        result = change(row, native)
        _save(path, row)
        return result


def _internal_unavailable(root, turn_id):
    # A separate small marker can still refuse recovery when the main bounded
    # record has no room left. It grants nothing and never truncates evidence.
    try:
        from .chat_run_control import process_started_at
        native, _ = _native(root, turn_id)
        owner = {'pid': os.getpid(), 'startedAt': process_started_at(os.getpid())}
        if native.get('state') == 'running' and _matches_process(native, owner):
            atomic_write_json(_path(root, turn_id).with_suffix('.unavailable.json'),
                              {'reason': 'internal_host_recording_unavailable', 'at': time.time()})
    except (OSError, ValueError, TypeError):
        pass


def begin_internal_host(root, turn_id, session_id, cl_task_id, tool, arguments):
    """Private SDK call intent, before HTTP; never a model/tool-origin claim."""
    try:
        from .codex_operation_inventory import argument_digest
        digest = argument_digest(arguments)
        if tool != 'neyvia.cl.completion' or digest is None:
            raise ValueError('Unsupported internal host call')
        identity = uuid.uuid4().hex
        def change(row, native):
            row['internalCalls'].append({'id': identity, 'tool': tool, 'argumentDigest': digest, 'state': 'requested'})
        _internal_change(root, turn_id, session_id, cl_task_id, change)
        return identity
    except (OSError, ValueError, TypeError, KeyError):
        _internal_unavailable(root, turn_id)
        return None


def finish_internal_host(root, turn_id, session_id, cl_task_id, identity, receipt=None):
    if identity is None:return
    try:
        from .agent_host_history import validate_receipt
        actual = validate_receipt(receipt)
        def change(row, native):
            matches = [item for item in row['internalCalls'] if item['id'] == identity]
            binding = native.get('brokerRunBinding')
            if (len(matches) != 1 or matches[0]['state'] != 'requested' or actual['outcome'] != 'returned'
                    or not isinstance(binding, dict) or binding.get('runId') != actual['runId']
                    or actual['tool'] != matches[0]['tool'] or actual['argumentDigest'] != matches[0]['argumentDigest']
                    or actual['preflight'] is not False):
                raise ValueError('Internal host return does not match its actual invocation')
            matches[0].update(state='returned', hostReceipt=actual)
        _internal_change(root, turn_id, session_id, cl_task_id, change)
    except (OSError, ValueError, TypeError, KeyError):
        _internal_unavailable(root, turn_id)


def read_internal_receipts(root, turn_id, session_id):
    """Require private intent+return pairing and a finished Native executor."""
    path = _path(root, turn_id)
    with file_transaction(path):
        if path.with_suffix('.unavailable.json').exists():raise ValueError('Internal tracing unavailable')
        native, token = _native(root, turn_id);row = _load(path)
        _check_record(row, native, token, turn_id)
        if (native.get('state') not in {'finished','cancelled','failed','interrupted'} or row.get('state') != 'closed'
                or row['sessionId'] != session_id or not isinstance(row.get('internalCalls'), list)):
            raise ValueError('Internal Native call history is not closed or is legacy')
        from .agent_host_history import validate_receipt
        result, seen = [], set()
        for item in row['internalCalls']:
            if (not isinstance(item, dict) or not isinstance(item.get('id'), str) or not _HEX.fullmatch(item['id'])
                    or item['id'] in seen or item.get('state') != 'returned'):
                raise ValueError('Internal host call remains unresolved')
            seen.add(item['id']);actual = validate_receipt(item.get('hostReceipt'))
            if (actual['tool'] != item.get('tool') or actual['argumentDigest'] != item.get('argumentDigest')
                    or actual['outcome'] != 'returned' or actual['preflight'] is not False):
                raise ValueError('Internal host return differs from its private intent')
            result.append(actual)
        return result
