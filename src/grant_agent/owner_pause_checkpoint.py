"""Private bounded owner-Pause checkpoint transport, never successor authority.

An owner Pause closes broker/tool admission first. The registered runtime may
then interrupt its owned provider and retain full history before normal Stop
retires it. Missing, expired or interrupted coverage still refuses recovery.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
import uuid

from .durability import atomic_write_json, file_transaction

SCHEMA = 'neyvia.owner-pause-checkpoint.v1'
SECONDS = 10.0


def _path(root, turn_id):
    from .chat_run_control import _run_path
    native = _run_path(Path(root), turn_id)
    folder = native.parent.parent / 'chat_pause_checkpoints'
    if folder.is_symlink() or (hasattr(folder, 'is_junction') and folder.is_junction()):
        raise ValueError('Pause checkpoint store cannot be redirected')
    return folder / native.name


def _read(path):
    if path.is_symlink() or path.stat().st_size > 256 * 1024:
        raise ValueError('Pause checkpoint record is invalid')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):raise ValueError('Pause checkpoint must be an object')
    return value


def _verify(root, request):
    from .agent_call_binding import read_native_binding
    from .chat_work_recovery import _read_pause
    keys = {'schema','requestId','runId','workId','generation','nativeBinding','ownerActionId','ownerRequestHash','requestedAt','deadline'}
    if (set(request) != keys or not isinstance(request.get('requestId'),str) or len(request['requestId']) != 32
            or any(c not in '0123456789abcdef' for c in request['requestId'])
            or request.get('schema') != SCHEMA or request.get('nativeBinding') != read_native_binding(root, request['runId'])):
        raise ValueError('Pause checkpoint Native binding changed')
    binding = request['nativeBinding']
    pause = _read_pause(root, request['workId'])
    if (pause is None or pause['phase'] != 'pause_requested' or pause['generation'] != request['generation']
            or request['runId'] not in pause['closedRunIds'] or pause['ownerEvent']['actionId'] != request['ownerActionId']
            or pause['ownerEvent']['requestHash'] != request['ownerRequestHash']
            or type(request.get('requestedAt')) not in {int,float} or type(request.get('deadline')) not in {int,float}
            or not 0 < request['deadline'] - request['requestedAt'] <= SECONDS + .001):
        raise ValueError('Pause checkpoint does not match the current authenticated owner intent')
    from .chat_run_control import _run_path
    native = _read(_run_path(Path(root), binding['nativeTurnId']))
    return binding, native


def prepare_locked(root, row, run_id):
    """Trusted broker seam; caller owns the existing lifecycle fence."""
    from .chat_work_recovery import assert_plan_fence, pending_owner_pause_locked
    from .agent_call_binding import read_native_binding
    assert_plan_fence(root, row['id'])
    pause = pending_owner_pause_locked(root, row)
    if (not pause or pause['phase'] != 'pause_requested' or row['status'] != 'paused'
            or run_id not in pause['closedRunIds']):
        raise ValueError('Only the current authenticated owner Pause can request a checkpoint')
    binding = read_native_binding(root, run_id)
    path = _path(root, binding['nativeTurnId'])
    with file_transaction(path):
        if path.exists():
            request = _read(path);_verify(root, request)
            if request['runId'] != run_id or request['generation'] != pause['generation']:
                raise ValueError('Existing Pause checkpoint belongs to another generation')
            return request  # A repeated Pause cannot renew its budget.
        now = time.time()
        request = {'schema':SCHEMA, 'requestId':uuid.uuid4().hex, 'runId':run_id,
            'workId':row['id'], 'generation':pause['generation'], 'nativeBinding':binding,
            'ownerActionId':pause['ownerEvent']['actionId'], 'ownerRequestHash':pause['ownerEvent']['requestHash'],
            'requestedAt':now, 'deadline':now+SECONDS}
        _, native = _verify(root, request)
        expected = native.get('codexInventoryExpected') or {}
        if native.get('state') != 'running' or expected.get('schema') != 'neyvia.codex-invocations.v1':
            raise ValueError('No running tracked Codex Native; preserve normal Stop semantics')
        atomic_write_json(path, request)
        return request


def current_runtime_request(root, turn_id):
    """Only this actual registered runtime can consume its private request."""
    path = _path(root, turn_id)
    if not path.exists():return None
    request = _read(path)
    binding, native = _verify(root, request)
    from .chat_run_control import process_started_at
    from .codex_invocation_store import _matches_process
    owner = {'pid':os.getpid(), 'startedAt':process_started_at(os.getpid())}
    if (native.get('state') != 'running' or binding['nativeTurnId'] != turn_id or not _matches_process(native, owner)):
        raise ValueError('Pause checkpoint is not owned by this live registered runtime')
    return request


def record_provider_result(root, turn_id, request, *, thread_id, provider_turn_id, inventory):
    """Persist actual observed enumeration only; this cannot authorize Resume."""
    if current_runtime_request(root, turn_id) != request:
        raise ValueError('Pause changed while the provider was being checkpointed')
    path = _path(root, turn_id).with_suffix('.result.json')
    from .chat_run_control import process_started_at
    result = {'schema':SCHEMA, 'requestId':request['requestId'], 'runId':request['runId'],
        'nativeTurnId':turn_id, 'at':time.time(), 'producerPid':os.getpid(),
        'producerStartedAt':process_started_at(os.getpid()),
        'threadId':thread_id, 'providerTurnId':provider_turn_id,
        'inventoryComplete':inventory.get('complete') is True, 'inventoryDigest':inventory.get('digest'),
        'coverage':'Provider enumeration only; host/effects/authority must be reconciled independently'}
    with file_transaction(path):
        if path.exists():raise ValueError('Pause result already exists; never replace it')
        atomic_write_json(path, result)
    return result


def result_record(root, request):
    """Read a matching immutable runtime result without granting recovery."""
    _, native = _verify(root, request)
    path = _path(root, request['nativeBinding']['nativeTurnId']).with_suffix('.result.json')
    if not path.exists():return None
    result = _read(path)
    if (result.get('schema') != SCHEMA or result.get('requestId') != request['requestId']
            or result.get('runId') != request['runId']
            or result.get('nativeTurnId') != request['nativeBinding']['nativeTurnId']):
        raise ValueError('Pause result identity differs')
    from .codex_invocation_store import _matches_process
    if not _matches_process(native, {'pid':result.get('producerPid'), 'startedAt':result.get('producerStartedAt')}):
        raise ValueError('Pause result producer is not the registered Native runtime')
    return {**result, 'nativeState':native.get('state')}


def update_checkpoint_command(backend, body):
    """Authenticated update barrier; retain all state before stopping any turn.

    A managed recoverable plan uses the real Pause path. Other active effect
    channels refuse the restart barrier rather than being blindly re-sent.
    """
    from .connected_sessions.api import _owner_control
    from .connected_sessions.broker import broker_for
    from .ui_command_bus import bus_for
    from .chat_work_recovery import _UPDATE_CONTROL
    from .neyvia_workspace_tools import workspace_for
    from .chat_work import service_for
    if not _owner_control.get():
        raise PermissionError('Only authenticated app update control can checkpoint work')
    if body.get('action') not in {None, 'preflight', 'status', 'resume'}:
        raise ValueError('Unknown update checkpoint action')
    broker = broker_for(backend.root, backend)
    run_id = body.get('runId')
    record = broker.store.run_binding(run_id)
    if not record:
        raise ValueError('Update checkpoint run is missing')
    scope = record.get('planRecoveryScope')
    if not scope:
        # Detached Codex turns are followed as the SAME run by the existing
        # adoption path; no replay or synthetic approval is admitted here.
        if record.get('detachedHost') and record.get('state') == 'running':
            return {'ok': True, 'managed': False, 'survives': True}
        raise ValueError('This turn cannot yet be checkpointed safely; wait for it before restarting')
    if body.get('action') == 'status':
        row = bus_for(Path(backend.root)).get('chat-work:' + scope['workId'])
        matches = [c for c in (row or {}).get('continuations', []) if c['workerId'] == scope['workerId']]
        claim = matches[-1] if matches else None
        actual = broker.store.run_binding(claim['runId']) if claim else None
        restored = bool(claim and claim['state'] == 'restored' and actual)
        return {'ok': True, 'resumed': restored, 'continuityPending': not restored,
                'run': actual['runId'] if actual else None, 'state': actual.get('state') if actual else 'checkpointed'}
    if record.get('pendingRequest') or record.get('state') in {'waiting_input', 'waiting_approval'}:
        raise ValueError('Pending approval or input is retained; resolve it before this update restarts')
    if body.get('action') == 'preflight':
        return {'ok': True, 'managed': True, 'workId': scope['workId']}
    if body.get('action') == 'resume':
        from .chat_work_recovery import plan_control_fence, resume_paused_locked, _read_pause
        work = service_for(workspace_for(backend.root, backend))
        with plan_control_fence(backend.root, scope['workId']), work.lock:
            row = work.load(scope['workId'])
            pause = _read_pause(backend.root, row['id'])
            if not pause or pause['ownerEvent'].get('kind') != 'app-update':
                raise ValueError('Only an app update checkpoint can be resumed here')
            row['resumeIntent'] = pause['ownerEvent']
            resume_paused_locked(backend.root, broker, row)
            work.save(row)
        work.start_monitor()
        return {'ok': True, 'managed': True, 'workId': scope['workId']}
    root = Path(backend.root)
    folder = root / '.agent_control' / 'update_checkpoints'
    if folder.is_symlink() or getattr(folder, 'is_junction', lambda: False)():
        raise ValueError('Update checkpoint store cannot be redirected')
    from .chat_work_recovery import _identity
    _identity(scope['workId'])
    # Work ids are opaque, so never use them as path components.
    import hashlib
    path = folder / (hashlib.sha256(scope['workId'].encode()).hexdigest() + '.json')
    with file_transaction(path):
        if path.exists():
            saved = _read(path)
            if saved.get('workId') != scope['workId'] or saved.get('status') != 'completed':
                raise ValueError('Interrupted update checkpoint requires reconciliation')
            # An already-paused checkpoint shares the same immutable identity.
            row = bus_for(root).get('chat-work:' + scope['workId'])
            if row and row.get('status') == 'paused':
                return {'ok': True, 'managed': True, 'workId': scope['workId']}
        from .chat_run_control import process_started_at
        producer_started = process_started_at(os.getpid())
        checkpoint = {'schema': 'neyvia.update-checkpoint.v1', 'id': uuid.uuid4().hex,
            'workId': scope['workId'], 'runId': run_id, 'status': 'pending',
            'producerPid': os.getpid(), 'producerStartedAt': producer_started, 'requestedAt': time.time()}
        atomic_write_json(path, checkpoint)
    event = {'kind': 'app-update', 'checkpointId': checkpoint['id'], 'receiptPath': str(path.resolve()),
        'stateRoot': str(root.resolve()), 'producerPid': os.getpid(), 'producerStartedAt': producer_started,
        'actionId': checkpoint['id'],
        'requestHash': checkpoint['id'], 'startedAt': checkpoint['requestedAt']}
    token = _UPDATE_CONTROL.set(event)
    try:
        work = service_for(workspace_for(root, backend))
        work._recovery_control({'workId': scope['workId'], 'action': 'pause'})
        checkpoint['status'] = 'completed'
        atomic_write_json(path, checkpoint)
    finally:
        _UPDATE_CONTROL.reset(token)
    return {'ok': True, 'managed': True, 'workId': scope['workId']}


def checkpoint_update_chats(service, chats):
    """Updater seam: checkpoint every target before invoking any Stop."""
    def ask(chat, timeout, **action):
        try:
            return service.call('connected_session_checkpoint_command', {'runId': chat['runId'], **action}, timeout=timeout)
        except Exception as exc:  # the person reads which chat it was, not only why
            raise RuntimeError(f"The chat \u201c{str(chat.get('title') or chat['runId'])[:60]}\u201d could not be paused for the update: {re.sub(r'^.*?HTTP [0-9]+: *', '', str(exc))}") from exc

    for chat in chats:
        ask(chat, 30, action='preflight')
    saved = []
    try:
        for chat in chats:
            receipt = ask(chat, 45)
            saved.append({**chat, 'continuityCheckpoint': receipt})
        return saved
    except Exception:
        # The update did not reach shutdown; release only its own settled holds.
        for chat in saved:
            if (chat.get('continuityCheckpoint') or {}).get('managed'):
                service.call('connected_session_checkpoint_command', {'runId': chat['runId'], 'action': 'resume'}, timeout=45)
        raise


def update_resume_results(service, chats):
    """Report actual controller restore; never claim success for a saved intent."""
    results = []
    for chat in chats:
        if not (chat.get('continuityCheckpoint') or {}).get('managed'):
            continue
        try:
            status = service.call('connected_session_checkpoint_command',
                {'runId': chat['runId'], 'action': 'status'}, timeout=15)
        except Exception:
            status = {'resumed': False, 'continuityPending': True, 'state': 'checkpointed'}
        results.append({**chat, **status})
    return results
