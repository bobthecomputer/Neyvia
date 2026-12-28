"""Private, fail-closed plan recovery binding; the saved plan remains authoritative."""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import threading

from . import chat_work_guard, chat_work_policy, orchestration_planner
from .ui_command_bus import bus_for, state_root

_held = threading.local()
_SCOPE = frozenset(('workId', 'workerId', 'decisionId', 'dispatchRequestId', 'scopeDigest'))


def _identity(value):
    if not isinstance(value, str) or not value or len(value) > 240:
        raise ValueError('Invalid plan recovery identity')
    return value


def _key(root, work_id):
    return (os.path.normcase(str(Path(state_root(Path(root))).resolve())), _identity(work_id))


@contextmanager
def plan_control_fence(root, workId):
    key = _key(root, workId)
    held = getattr(_held, 'keys', set())
    if key in held:
        raise RuntimeError('Plan lifecycle fence is nonreentrant')
    name = hashlib.sha256(key[1].encode('utf-8')).hexdigest()
    with chat_work_guard.locked(Path(key[0]) / 'chat-work-lifecycle' / name):
        _held.keys = held | {key}
        try:
            yield
        finally:
            _held.keys = held


def assert_plan_fence(root, workId):
    if _key(root, workId) not in getattr(_held, 'keys', set()):
        raise RuntimeError('Plan lifecycle fence must be held')


def approval_payload(row):
    if row.get('recoveryPolicy') != {'maxAttempts': 1} or type(row['recoveryPolicy']['maxAttempts']) is not int:
        raise ValueError('Invalid plan recovery policy')
    decision = _identity(row.get('decisionId'))
    cwd = _identity(row.get('cwd'))
    permission = _identity(row.get('permissionMode'))
    if permission == 'read-only':
        raise ValueError('Plan recovery requires writable permission')
    workers = row.get('workers')
    if not isinstance(workers, list) or not workers:
        raise ValueError('Plan recovery has no workers')
    result = []
    for worker in workers:
        contract = orchestration_planner.contract(worker, cwd)
        if worker.get('app') != 'neyvia' or contract['readOnly'] or worker.get('adopted'):
            raise ValueError('Plan recovery requires writable Native workers')
        result.append({'id': _identity(worker.get('id')), 'role': _identity(worker.get('role')),
                       'task': _identity_task(worker.get('task')), 'app': 'neyvia',
                       'model': _identity(worker.get('model')), 'effort': 'medium',
                       'permissionMode': permission, 'contract': contract})
    result.sort(key=lambda item: item['id'])
    if len({w['id'] for w in result}) != len(result):
        raise ValueError('Duplicate plan worker')
    approval = {'decisionId': decision, 'policy': {'maxAttempts': 1}, 'workers': result}
    if 'continuationPolicy' in row:
        continuation = chat_work_policy.plan_continuation_policy(row['continuationPolicy'])
        if continuation is None:
            raise ValueError('Invalid plan continuation policy')
        approval['continuationPolicy'] = continuation
    return approval


def _identity_task(value):
    if not isinstance(value, str) or not value or len(value) > 100000:
        raise ValueError('Invalid recovery task')
    return value


def validate_approval(row):
    expected = approval_payload(row)
    if row.get('recoveryApproval') != expected:
        raise ValueError('Saved plan recovery approval is missing or changed')
    return expected


def _digest(approval, dispatch):
    encoded = json.dumps({'approval': approval, 'dispatch': dispatch}, sort_keys=True,
                         separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def dispatch_record(row, worker, requestId, cwd, taskText, options):
    approval = validate_approval(row)
    matches = [w for w in approval['workers'] if w['id'] == worker.get('id')]
    if len(matches) != 1 or worker not in row['workers']:
        raise ValueError('Worker is not in the approved plan')
    if not isinstance(options, dict):
        raise ValueError('Invalid recovery dispatch options')
    approved = matches[0]
    required = {'model': approved['model'], 'effort': 'medium', 'permissionMode': approved['permissionMode'],
                'recoveryPolicy': {'maxAttempts': 1}, 'attempts': 1, 'routing': 'off',
                'parentSessionId': row['mainChatId']}
    if any(options.get(k) != v or (k == 'attempts' and type(options.get(k)) is not int) for k, v in required.items()):
        raise ValueError('Recovery dispatch differs from approved options')
    if type(options['recoveryPolicy'].get('maxAttempts')) is not int:
        raise ValueError('Invalid recovery dispatch policy')
    expected_cwd = Path(worker['folder']) / row['team'].get('prefix', '') if row.get('team') and worker.get('folder') else Path(row['cwd'])
    if os.path.normcase(os.path.abspath(_identity(cwd))) != os.path.normcase(os.path.abspath(expected_cwd)):
        raise ValueError('Recovery dispatch workspace changed')
    dispatch = {'requestId': _identity(requestId), 'cwd': cwd, 'taskText': _identity_task(taskText),
                'options': copy.deepcopy(options)}
    dispatch['scopeDigest'] = _digest(approval, dispatch)
    return dispatch


def scope_for_dispatch(root, row, worker, requestId, options):
    assert_plan_fence(root, row['id'])
    saved = bus_for(Path(root)).get('chat-work:' + row['id'])
    if saved != row:
        raise ValueError('Plan is not the canonical saved row')
    dispatch = worker.get('recoveryDispatch')
    if not isinstance(dispatch, dict) or set(dispatch) != {'requestId', 'cwd', 'taskText', 'options', 'scopeDigest'}:
        raise ValueError('Saved recovery dispatch is missing')
    if dispatch != dispatch_record(row, worker, requestId, dispatch['cwd'], dispatch['taskText'], options):
        raise ValueError('Saved recovery dispatch changed')
    return {'workId': row['id'], 'workerId': worker['id'], 'decisionId': row['decisionId'],
            'dispatchRequestId': requestId, 'scopeDigest': dispatch['scopeDigest']}


def validate_scope_locked(root, scope, *, require_running=True):
    if isinstance(scope, dict) and set(scope) == _SCOPE | {'continuationId'}:
        return continuation_scope(root, scope, require_running=require_running)
    if not isinstance(scope, dict) or set(scope) != _SCOPE:
        raise ValueError('Invalid private plan recovery scope')
    for value in scope.values():
        _identity(value)
    assert_plan_fence(root, scope['workId'])
    row = bus_for(Path(root)).get('chat-work:' + scope['workId'])
    if not isinstance(row, dict) or row.get('id') != scope['workId']:
        raise ValueError('Saved plan is missing')
    if require_running and owner_pause_blocks_admission(root, scope['workId']):
        raise ValueError('An authenticated owner Pause closed this original plan admission')
    if require_running and row.get('status') != 'running':
        raise ValueError('Plan is not running')
    workers = [w for w in row.get('workers', []) if w.get('id') == scope['workerId']]
    if len(workers) != 1:
        raise ValueError('Saved plan worker is missing')
    worker = workers[0]
    if require_running and worker.get('stopRequested'):
        raise ValueError('Plan worker is stopped')
    dispatch = worker.get('recoveryDispatch')
    if not isinstance(dispatch, dict):
        raise ValueError('Saved recovery dispatch is missing')
    actual = scope_for_dispatch(root, row, worker, scope['dispatchRequestId'], dispatch.get('options'))
    if actual != scope:
        raise ValueError('Private recovery scope changed')
    return row, worker, dispatch


# Host-owned provenance, never an option accepted from an agent/tool body.
from contextvars import ContextVar
import time
from .durability import atomic_write_json

_OWNER_CONTROL = ContextVar('chat_work_owner_control', default=None)
_UPDATE_CONTROL = ContextVar('chat_work_update_control', default=None)
_PAUSE_SCHEMA = 'neyvia.owner-plan-pause.v1'


@contextmanager
def owner_control_scope(gateway, action_id):
    """Called only inside the existing authenticated person-control branch."""
    from .neyvia_sidebar_cleanup import PERSON_ACTION
    from .connected_sessions.authors import current_sender
    sender = current_sender()
    if (not PERSON_ACTION.get() or sender.author != 'person' or sender.channel != 'session'
            or not isinstance(action_id, str) or not action_id.startswith('person-')
            or len(action_id) != 39):
        raise PermissionError('An authenticated owner UI action is required')
    state = Path(state_root(gateway.work_root)).resolve()
    receipt = gateway.actions._path(action_id).resolve()
    if not receipt.is_relative_to(state / '.agent_control/native_actions'):
        raise PermissionError('Owner action receipt belongs to another state root')
    token = _OWNER_CONTROL.set({'actionId': action_id, 'receiptPath': str(receipt),
        'stateRoot': str(state), 'workspace': str(gateway.root),
        'owner': sender.identity, 'channel': sender.channel})
    try:
        yield
    finally:
        _OWNER_CONTROL.reset(token)


def _pause_path(root, work_id):
    return Path(state_root(Path(root))) / '.agent_control/chat_work_pauses' / (
        hashlib.sha256(_identity(work_id).encode()).hexdigest() + '.json')


def _read_pause(root, work_id):
    path = _pause_path(root, work_id)
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise ValueError('Owner Pause record is invalid')
    record = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(record, dict) or record.get('schema') != _PAUSE_SCHEMA
            or record.get('workId') != work_id or type(record.get('generation')) is not int
            or record['generation'] < 1 or not isinstance(record.get('workers'), list)
            or not isinstance(record.get('closedRunIds'), list) or not record['closedRunIds']
            or any(not isinstance(run, str) or not run for run in record['closedRunIds'])
            or len(set(record['closedRunIds'])) != len(record['closedRunIds'])
            or record.get('phase') not in {'pause_requested', 'resumed', 'stopped', 'worker_stopped'}):
        raise ValueError('Owner Pause record is incomplete')
    return record


def owner_pause_blocks_admission(root, work_id):
    """An intent persisted before a crash still closes original-plan admission.

    This record never grants a successor. Do not delete it to implement Resume;
    a future pinned successor needs its own canonical generation/claim check.
    """
    try:
        return _read_pause(root, work_id) is not None
    except (OSError, ValueError, TypeError, KeyError):
        return True


def owner_pause_blocks_run(root, scope):
    if scope is None:
        return False
    if not isinstance(scope, dict) or not scope.get('workId'):
        return True
    if 'continuationId' not in scope:
        return owner_pause_blocks_admission(root, scope['workId'])
    try:
        row = bus_for(Path(root)).get('chat-work:' + scope['workId'])
        claim = _claim(row, scope['continuationId'])
        pause = _read_pause(root, scope['workId'])
        return (claim['scope'] != scope or row['status'] != 'running'
                or any(w.get('stopRequested') for w in row['workers'] if w['id'] == claim['workerId'])
                or bool(pause and (pause['phase'] != 'resumed' or claim['runId'] in pause['closedRunIds'])))
    except (OSError, ValueError, TypeError, KeyError):
        return True


def _owner_action(root, args, *, expected_action='pause'):
    """Verify the exact pending NativeActionStore owner-control invocation."""
    if expected_action not in {'pause', 'resume'}:
        raise ValueError('Unsupported owner control action')
    event = _OWNER_CONTROL.get()
    if event is None:
        update = _UPDATE_CONTROL.get()
        if update and expected_action == 'pause' and args.get('action') == 'pause':
            return copy.deepcopy(update)
        return None  # ordinary agent/legacy Pause remains non-resumable
    state = Path(state_root(Path(root))).resolve()
    if event['stateRoot'] != str(state):
        raise PermissionError('Owner control state root changed')
    path = Path(event['receiptPath'])
    if path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise ValueError('Owner action receipt is invalid')
    action = json.loads(path.read_text(encoding='utf-8'))
    from .action_receipts import _digest as action_digest
    expected = action_digest({'tool': 'neyvia.agents.work_start', 'arguments':
        {'workspace': event['workspace'], 'arguments': args}})
    if (action.get('schema') != 'neyvia.native_action.v1'
            or action.get('actionId') != event['actionId']
            or action.get('toolId') != 'neyvia.agents.work_start'
            or action.get('requestHash') != expected or action.get('status') != 'pending'
            or args.get('action') != expected_action):
        raise PermissionError('Owner action is not this exact pending ' + expected_action)
    return {**event, 'requestHash': expected, 'startedAt': action['startedAt']}


def record_owner_pause_locked(root, row, args, targets):
    """Persist a verified owner intent before cancellation, never resume proof.

    targets come from broker._plan_runs_locked under this same lifecycle fence.
    No task text, credentials, prompts or raw grant bodies enter this record.
    """
    assert_plan_fence(root, row['id'])
    event = _owner_action(root, args)
    if event is None or not targets:
        return None
    approval = validate_approval(row)
    digest = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    workers, closed = [], []
    for worker, records in targets:
        if not records:
            continue
        runs = []
        for record in records:
            process = record.get('agentProcess') or {}
            runs.append({'runId': record['runId'], 'sessionId': record['sessionId'],
                'stateAtPause': record['state'], 'hadPendingRequest': bool(record.get('pendingRequest')),
                'declaredProcess': {key: process.get(key) for key in ('pid', 'startedAt')},
                'authoritySha256': digest(record.get('nativeAuthority')),
                'taskSha256': digest(record.get('taskText'))})
            closed.append(record['runId'])
        workers.append({'workerId': worker['id'], 'dispatchRequestId': worker['recoveryDispatch']['requestId'],
            'scopeDigest': worker['recoveryDispatch']['scopeDigest'], 'runs': runs})
    if not closed:
        return None
    previous = _read_pause(root, row['id'])
    if previous is not None and previous['phase'] != 'resumed':
        # A crash/repeated click must not mint another generation or replace
        # evidence. Original authority stays closed even if row-save failed.
        if (previous['approvalSha256'] != digest(approval)
                or set(previous['closedRunIds']) != set(closed)):
            raise ValueError('Owner Pause lineage changed; reconcile its saved intent')
        return previous
    row.pop('resumeIntent', None)
    record = {'schema': _PAUSE_SCHEMA, 'workId': row['id'], 'generation': previous['generation'] + 1 if previous else 1,
        'decisionId': row['decisionId'], 'approvalSha256': digest(approval),
        'ownerEvent': event, 'workers': workers, 'closedRunIds': list(dict.fromkeys(closed)),
        'phase': 'pause_requested', 'requestedAt': time.time(),
        'resumePolicy': None, 'resumeEligible': False,
        'scope': 'Owner intent and closed original authority only; cancellation, effect quiescence and successor admission NOT verified'}
    atomic_write_json(_pause_path(root, row['id']), record)
    return record


def invalidate_owner_pause_locked(root, row, action, worker_id=None):
    assert_plan_fence(root, row['id'])
    record = _read_pause(root, row['id'])
    if record is None:
        return
    from .connected_sessions.authors import current_sender
    sender = current_sender()
    record.update(phase='stopped' if action == 'stop' else 'worker_stopped', resumeEligible=False)
    record.setdefault('stopEvents', []).append({'action': action, 'workerId': worker_id,
        'author': sender.author, 'at': time.time()})
    record['stopEvents'] = record['stopEvents'][-32:]
    atomic_write_json(_pause_path(root, row['id']), record)


def pending_owner_pause_locked(root, row):
    """Reconcile only a real closed intent, never infer an owner approval.

    A pending/uncertain UI receipt is sufficient to honour its STOP intent;
    neither can ever prove successful quiescence or authorize a successor.
    """
    assert_plan_fence(root, row['id'])
    record = _read_pause(root, row['id'])
    if record is None:
        return None
    from .action_receipts import _digest as action_digest
    if record['approvalSha256'] != action_digest(validate_approval(row)):
        raise ValueError('Owner Pause approval changed; original admission remains closed')
    event = record['ownerEvent']
    state = Path(state_root(Path(root))).resolve()
    path = Path(event['receiptPath']).resolve()
    if (event['stateRoot'] != str(state) or path.is_symlink()
            or not path.is_relative_to(state / ('.agent_control/update_checkpoints' if event.get('kind') == 'app-update' else '.agent_control/native_actions'))
            or path.stat().st_size > 1024 * 1024):
        raise ValueError('Owner Pause action receipt is unavailable')
    action = json.loads(path.read_text(encoding='utf-8'))
    if event.get('kind') == 'app-update':
        if (action.get('schema') != 'neyvia.update-checkpoint.v1' or action.get('id') != event['checkpointId']
                or action.get('workId') != row['id'] or action.get('status') not in {'pending', 'completed'}):
            raise ValueError('Update checkpoint identity changed')
    elif (action.get('schema') != 'neyvia.native_action.v1'
            or action.get('actionId') != event['actionId']
            or action.get('toolId') != 'neyvia.agents.work_start'
            or action.get('requestHash') != event['requestHash']
            or action.get('status') not in {'pending', 'completed', 'uncertain'}):
        raise ValueError('Owner Pause action identity changed')
    by_id = {worker['id']: worker for worker in row['workers']}
    for saved in record['workers']:
        worker = by_id.get(saved['workerId'])
        dispatch = worker.get('recoveryDispatch') if worker else None
        if (not dispatch or dispatch['requestId'] != saved['dispatchRequestId']
                or dispatch['scopeDigest'] != saved['scopeDigest']):
            raise ValueError('Owner Pause worker dispatch changed')
    return record


def require_owner_resume_locked(root, row, args):
    """Authenticate the owner request and existing pause, not quiescence or admission."""
    assert_plan_fence(root, row['id'])
    event = _owner_action(root, args, expected_action='resume')
    if event is None:
        raise PermissionError('An authenticated owner Resume is required')
    pause = pending_owner_pause_locked(root, row)
    if (row.get('status') != 'paused' or pause is None
            or pause.get('phase') != 'pause_requested'
            or pause.get('decisionId') != row.get('decisionId')):
        raise ValueError('The original owner Pause is unavailable or stopped')
    approval = validate_approval(row)
    if not approval.get('continuationPolicy'):
        raise ValueError('This plan has no approved continuation policy')
    return event, pause


def record_pause_cancellation_locked(root, row, dispatch_id, result):
    """Retain controller-observed cancellation results, never quiescence authority."""
    assert_plan_fence(root, row['id'])
    record = pending_owner_pause_locked(root, row)
    if record is None or record['phase'] != 'pause_requested' or row.get('status') != 'paused':
        return
    matches = [w for w in record['workers'] if w['dispatchRequestId'] == dispatch_id]
    if len(matches) != 1 or not isinstance(result, dict):
        raise ValueError('Pause cancellation does not match its saved dispatch')
    expected = {r['runId'] for r in matches[0]['runs']}
    targets = result.get('targets')
    if (not isinstance(targets, list) or len(targets) != len(expected)
            or any(not isinstance(t, dict) or not isinstance(t.get('runId'), str) for t in targets)
            or {t['runId'] for t in targets} != expected):
        raise ValueError('Pause cancellation target lineage changed')
    # Store only bounded controller observations, not provider payloads or prompts.
    observations = [
        {'runId': t['runId'], 'confirmed': t.get('confirmed') is True,
         'state': t.get('state') if isinstance(t.get('state'), str) else None,
         'handlersDrained': isinstance(t.get('hostRequests'), dict)
                            and t['hostRequests'].get('handlersDrained') is True}
        for t in targets
    ]
    matches[0].setdefault('cancellationObservations', []).append(
        {'at': time.time(), 'targets': observations})
    matches[0]['cancellationObservations'] = matches[0]['cancellationObservations'][-32:]
    atomic_write_json(_pause_path(root, row['id']), record)


def _claim(row, identity):
    if not isinstance(row, dict):
        raise ValueError('Saved continuation plan is missing')
    matches = [c for c in row.get('continuations', []) if c.get('id') == identity]
    if len(matches) != 1:
        raise ValueError('Canonical continuation claim is missing or ambiguous')
    return matches[0]


def continuation_scope(root, scope, *, require_running=True):
    """Validate a private successor descriptor against its durable plan claim."""
    base = {k: v for k, v in scope.items() if k != 'continuationId'}
    row, worker, dispatch = validate_scope_locked(root, base, require_running=False)
    claim = _claim(row, scope['continuationId'])
    if (claim['workerId'] != worker['id'] or claim['scope'] != scope
            or claim['approvalSha256'] != _digest(validate_approval(row), {})
            or claim['state'] not in {'reserved', 'admitted', 'restored'}):
        raise ValueError('Continuation claim changed')
    if require_running and (row['status'] != 'running' or worker.get('stopRequested')
                            or owner_pause_blocks_run(root, scope)):
        raise ValueError('Continuation was paused or stopped')
    return row, worker, dispatch


def extend_lineage_locked(root, broker, row, worker, records):
    """Append only privately reserved successors, in exact predecessor order."""
    assert_plan_fence(root, row['id'])
    for claim in row.get('continuations', []):
        if claim['workerId'] != worker['id']:
            continue
        if not records or claim['predecessorRunId'] != records[-1]['runId']:
            raise ValueError('Continuation lineage is not contiguous')
        child = broker.store.run_binding(claim['runId'])
        if child is None:
            if claim['state'] != 'reserved':
                raise ValueError('Admitted continuation disappeared')
            break
        continuation_scope(root, claim['scope'], require_running=False)
        broker._check_plan_record(child, claim['scope'], row, worker['recoveryDispatch'])
        if (child.get('sessionId') != records[-1].get('sessionId')
                or child.get('nativeAuthority') != records[-1].get('nativeAuthority')):
            raise ValueError('Continuation session or finite authority changed')
        records.append(child)
    return records


def reserve_continuation_locked(root, row, worker, predecessor, evidence, *, pause_generation=None):
    """Persist before admission; retries reconcile this SAME request and claim."""
    assert_plan_fence(root, row['id'])
    if not evidence.get('eligible') or evidence['runId'] != predecessor['runId']:
        raise ValueError('Continuation requires verified closed execution')
    approval = validate_approval(row)
    identity = hashlib.sha256(json.dumps([row['id'], worker['id'], predecessor['runId'], pause_generation],
        separators=(',', ':')).encode()).hexdigest()
    existing = [c for c in row.get('continuations', []) if c['id'] == identity]
    if existing:
        return existing[0]
    if pause_generation is None and any(c['workerId'] == worker['id'] and c['pauseGeneration'] is None
                                        for c in row.get('continuations', [])):
        raise ValueError('The approved automatic recovery attempt was already used')
    if pause_generation is not None and any(c['workerId'] == worker['id'] and c['pauseGeneration'] == pause_generation
                                           for c in row.get('continuations', [])):
        raise ValueError('Pause generation already has its successor')
    dispatch = worker['recoveryDispatch']
    scope = {'workId': row['id'], 'workerId': worker['id'], 'decisionId': row['decisionId'],
             'dispatchRequestId': dispatch['requestId'], 'scopeDigest': dispatch['scopeDigest']}
    claim = {'id': identity, 'runId': 'continuation-' + identity, 'workerId': worker['id'],
        'predecessorRunId': predecessor['runId'], 'sessionId': predecessor['sessionId'],
        'pauseGeneration': pause_generation, 'approvalSha256': _digest(approval, {}),
        'snapshotSha256': evidence['snapshotSha256'], 'evidence': copy.deepcopy(evidence),
        'scope': {**scope, 'continuationId': identity}, 'state': 'reserved', 'createdAt': time.time()}
    row.setdefault('continuations', []).append(claim)
    return claim


def resume_paused_locked(root, broker, row, args=None):
    """Authenticate once, then reconcile one canonical successor per generation."""
    assert_plan_fence(root, row['id'])
    pause = pending_owner_pause_locked(root, row)
    if not pause:
        raise ValueError('No authenticated owner Pause')
    if args is not None:
        event, pause = require_owner_resume_locked(root, row, args)
    else:
        event = pause.get('resumeOwnerEvent') or row.get('resumeIntent')
        if (not event and pause['ownerEvent'].get('kind') == 'app-update'
                and pause['ownerEvent'].get('producerPid') != os.getpid()):
            event = pause['ownerEvent']
        if not event:
            raise ValueError('No durable owner Resume intent')
    if pause.get('stopEvents') or pause['phase'] not in {'pause_requested', 'resumed'}:
        raise ValueError('Stop takes precedence over Resume')
    from .chat_work_quiescence import inspect_locked
    candidates = []
    for worker in row['workers']:
        if not worker.get('recoveryDispatch') or not worker.get('stopRequested'):
            continue
        existing = [c for c in row.get('continuations', []) if c['workerId'] == worker['id']
                    and c['pauseGeneration'] == pause['generation']]
        if existing:
            candidates.append((worker, existing[0]))
            continue
        evidence = inspect_locked(root, broker, row['id'], worker['id'], pause['generation'])
        if evidence['eligible'] is not True:
            raise ValueError('Continuation awaits reconciliation: ' + ', '.join(evidence['reasons']))
        scope = scope_for_dispatch(root, row, worker, worker['recoveryDispatch']['requestId'], worker['recoveryDispatch']['options'])
        _, records = broker._plan_runs_locked(worker['recoveryDispatch']['requestId'], scope)
        candidates.append((worker, (records[-1], evidence['runs'][-1])))
    # Reserve every worker together only after all checks succeed. No partial Resume.
    for worker, candidate in candidates:
        if isinstance(candidate, tuple):
            reserve_continuation_locked(root, row, worker, *candidate, pause_generation=pause['generation'])
    pause.update(resumeOwnerEvent=event, phase='resumed', resumePolicy=approval_payload(row).get('continuationPolicy', row['recoveryPolicy']))
    # Save claims first while the row is paused, so a crash cannot start work.
    # A retained owner Resume intent makes the second write restart-reconcilable.
    row['resumeIntent'] = event
    bus_for(Path(root)).put('chat-work:' + row['id'], row)
    atomic_write_json(_pause_path(root, row['id']), pause)
    for worker, _ in candidates:
        worker.pop('stopRequested', None)
        worker['status'] = 'dispatch_pending'
    from .chat_work import ChatWork
    for worker in row['workers']:
        if (worker.get('pauseOnlyHold') == ChatWork._pause_hold_scope(row, worker)
                and ChatWork._never_dispatched(worker) and worker.get('stopRequested') is True):
            worker.pop('pauseOnlyHold')
            worker.pop('stopRequested')
            worker['status'] = 'pending'
    row['status'] = 'running'


def dispatch_successor(broker, work_id, claim_id):
    """Broker-private admission, fenced through the existing request CAS."""
    from .connected_sessions.broker import _PLAN_SCOPE
    from .connected_sessions.authors import automation
    with plan_control_fence(broker.root, work_id):
        row = bus_for(Path(broker.root)).get('chat-work:' + work_id)
        claim = _claim(row, claim_id)
        row, worker, dispatch = continuation_scope(broker.root, claim['scope'])
        previous = broker.store.run_binding(claim['runId'])
        if previous is not None:
            broker._check_plan_record(previous, claim['scope'], row, dispatch)
            return broker.get_run(claim['runId'])
        predecessor = broker.store.run_binding(claim['predecessorRunId'])
        from .chat_work_quiescence import inspect_run
        evidence = inspect_run(broker.root, broker, predecessor)
        if not evidence['eligible'] or evidence['snapshotSha256'] != claim['snapshotSha256']:
            raise ValueError('Predecessor changed after continuation claim')
        marker = _PLAN_SCOPE.set(claim['scope'])
        try:
            return broker.send(claim['sessionId'], dispatch['taskText'], claim['runId'], dispatch['options'],
                               sender=automation('chat-work', work_id + ':' + worker['id']))
        finally:
            _PLAN_SCOPE.reset(marker)


def pin_successor_authority(broker, scope, record):
    """Called before the new broker admission is saved, never from tool JSON."""
    if 'continuationId' not in scope:
        return
    row, _, _ = continuation_scope(broker.root, scope)
    claim = _claim(row, scope['continuationId'])
    predecessor = broker.store.run_binding(claim['predecessorRunId'])
    if record['runId'] != claim['runId'] or record['sessionId'] != claim['sessionId']:
        raise ValueError('Successor admission identity differs from its claim')
    record['nativeAuthority'] = copy.deepcopy(predecessor['nativeAuthority'])
    record['continuationParentRunId'] = predecessor['runId']


def restore_successor(root, broker, grants, protocol):
    """Private gateway initializer; restore before publishing any callable host."""
    record = broker.store.run_binding(grants['runId'])
    scope = (record or {}).get('planRecoveryScope') or {}
    if 'continuationId' not in scope:
        return
    from .cl.continuation_state import _prepare_successor_snapshot
    from .chat_work_quiescence import protected_snapshot
    with plan_control_fence(root, scope['workId']):
        row, worker, _ = continuation_scope(root, scope)
        claim = _claim(row, scope['continuationId'])
        if claim['runId'] != grants['runId'] or record['nativeAuthority'] != grants['nativeAuthority']:
            raise ValueError('Successor gateway is not bound to its canonical admission')
        snapshot = protected_snapshot(root, claim['sessionId'], claim['predecessorRunId'])
        if snapshot['sha256'] != claim['snapshotSha256']:
            raise ValueError('Claimed protected state changed')
        # Load original contracts before computing the actual fresh identity.
        # Dynamic state stays pristine until the normal decoder validates it all.
        protocol._ensure_manuals()
        protocol._load_contracts(set(snapshot['manuals']) - protocol.manual_documents.keys())
        rebound = _prepare_successor_snapshot(snapshot, expected_predecessor=snapshot['identity'],
                                              expected_successor=protocol._protected_identity())
        protocol.restore_protected_state(rebound)
        protocol._save_completion()
        claim.update(state='restored', restoredAt=time.time())
        bus_for(Path(root)).put('chat-work:' + row['id'], row)


def pending_successor_locked(root, broker, row):
    """Use the existing live usage, memory and concurrent-worker admission gates."""
    assert_plan_fence(root, row['id'])
    from .chat_work_team import active_jobs, max_active
    from .connected_sessions.live_limits import service_for
    for claim in row.get('continuations', []):
        if broker.store.run_binding(claim['runId']) is not None:
            continue
        worker = next(w for w in row['workers'] if w['id'] == claim['workerId'])
        if worker.get('stopRequested'):
            continue
        capacity = chat_work_policy.admission(service_for(root).snapshot(), chat_work_policy.limits_app(worker, root, broker),
            active_jobs(broker, row), cap=max_active(worker['app']))
        if capacity['allowed']:
            return claim['id']
    return None


def check_claim_contract():
    """Disposable controller-state contract, not provider/quiescence evidence."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix='neyvia-claim-contract-') as folder:
        root = Path(folder)
        worker = {'id': 'worker', 'role': 'build', 'app': 'neyvia',
                  'model': 'neyvia-agent|openai-codex|gpt-6.1-sol',
                  'task': 'Files: result.txt\nDone when: result.txt has the requested content'}
        row = {'id': 'claim-contract', 'cwd': str(root), 'permissionMode': 'full-access',
               'mainChatId': 'external:neyvia:contract:main', 'decisionId': 'approved-fixture',
               'status': 'running', 'recoveryPolicy': {'maxAttempts': 1}, 'workers': [worker]}
        row['recoveryApproval'] = approval_payload(row)
        options = {'model': worker['model'], 'effort': 'medium', 'permissionMode': 'full-access',
                   'recoveryPolicy': {'maxAttempts': 1}, 'attempts': 1, 'routing': 'off',
                   'parentSessionId': row['mainChatId']}
        worker['recoveryDispatch'] = dispatch_record(row, worker, 'original', str(root), worker['task'], options)
        bus = bus_for(root)
        bus.put('chat-work:' + row['id'], row)
        predecessor = {'runId': 'original', 'sessionId': 'external:neyvia:contract:worker'}
        # This fixture supplies the inspector's interface to exercise claim CAS;
        # it is deliberately not asserted to be real quiescence or owner consent.
        evidence = {'runId': 'original', 'eligible': True, 'snapshotSha256': 'a' * 64}
        with plan_control_fence(root, row['id']):
            claim = reserve_continuation_locked(root, row, worker, predecessor, evidence)
            again = reserve_continuation_locked(root, row, worker, predecessor, evidence)
            assert claim == again and len(row['continuations']) == 1
            bus.put('chat-work:' + row['id'], row)
            continuation_scope(root, claim['scope'])
            worker['stopRequested'] = True
            bus.put('chat-work:' + row['id'], row)
            try:
                continuation_scope(root, claim['scope'])
            except ValueError:
                pass
            else:
                raise AssertionError('Stop did not fence the reserved continuation')
        # Reopening storage retains the exact request, not another generation.
        retained = bus_for(root).get('chat-work:' + row['id'])
        assert retained['continuations'][0]['runId'] == claim['runId']
        return {'ok': True, 'checks': ['same-claim-on-duplicate', 'durable-request-identity', 'stop-wins']}


def stop_owned_lineage(broker, record):
    """An explicit Stop of any generation also closes its admitted descendants."""
    scope = record.get('planRecoveryScope')
    if not scope:
        return
    with plan_control_fence(broker.root, scope['workId']):
        row, worker, dispatch = validate_scope_locked(broker.root, scope, require_running=False)
        if worker.get('stopRequested'):
            return  # Controller cancellation already owns this same lineage.
        worker.update(stopRequested=True, status='stopping')
        worker.pop('pauseOnlyHold', None)
        row.pop('resumeIntent', None)
        invalidate_owner_pause_locked(broker.root, row, 'stop_worker', worker['id'])
        bus_for(Path(broker.root)).put('chat-work:' + row['id'], row)
        base = {k: v for k, v in scope.items() if k != 'continuationId'}
        broker.cancel_plan_recovery_locked(dispatch['requestId'], base)
    # Calls back to stop() only after the flag above is durable; recursion ends
    # at that flag. Provider interrupts never run while holding the plan fence.
    broker.stop_plan_recovery(dispatch['requestId'], base)


def restore_bound_successor(gateway, protocol):
    """Only the authenticated ingress sets agent_binding_key on this gateway."""
    from .connected_sessions.broker import broker_for
    from .agent_call_binding import _snapshot
    root = Path(gateway.task_goal_root)
    broker = broker_for(root)
    run_id, grant_digest = gateway.agent_binding_key
    record = broker.store.run_binding(run_id)
    scope = (record or {}).get('planRecoveryScope') or {}
    if 'continuationId' not in scope:
        return
    actual = _snapshot((record['state'], json.dumps(record)), record['sessionId'], record['workspaceRoot'])
    if actual != grant_digest:
        raise ValueError('Protected successor gateway grant changed before initialization')
    restore_successor(root, broker, {'runId': run_id, 'nativeAuthority': record['nativeAuthority']}, protocol)


def initialize_successor_gateway(broker, secret):
    """Before yielding the launch credential, restore the actual bound gateway."""
    from .neyvia_agent_ingress import protocol_for
    backend = broker.registry._backend
    if backend is None:
        raise ValueError('Continuation needs its authenticated host backend')
    protocol_for(backend, secret)
