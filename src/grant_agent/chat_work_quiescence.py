"""Private closed-world continuation checks for synchronous, journalled CL work.

Enumeration is joined to authenticated host receipts. Neither a process exit nor
an empty journal is coverage. Shell, other hosts and async effects stay blocked.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import chat_work_recovery as recovery
from .action_receipts import NativeActionStore, _digest
from .connected_sessions.registry import parse_session_id
from .ui_command_bus import bus_for

SCHEMA = 'neyvia.owner-pause-quiescence.v1'
# These handlers return only after their effect and durable receipt have settled.
# Do not add a launcher, terminal, network submission or delegated operation here.
SYNCHRONOUS = frozenset({'workspace.write', 'neyvia.notes.write', 'neyvia.notes.pin',
                         'neyvia.files.mkdir', 'neyvia.files.move', 'neyvia.files.trash'})


def protected_snapshot(root, session_id, run_id):
    conversation = parse_session_id(session_id)[2]
    value = bus_for(Path(root)).get_turn_record('protected', conversation, run_id)
    if not isinstance(value, dict) or not isinstance(value.get('identity'), dict):
        raise ValueError('No protected CL state was saved for this task')
    from .cl.continuation_state import _prepare_successor_snapshot
    identity = value['identity']
    if identity['runId'] != run_id or identity['conversation'] != conversation:
        raise ValueError('Protected task identity changed')
    # Exercise the full decoder and checksum without granting or restoring state.
    _prepare_successor_snapshot(value, expected_predecessor=identity,
                               expected_successor={**identity, 'runId': run_id + '-inspection'})
    return value


def _exited(process):
    """Access denied/unknown is never verified exit (including on Windows)."""
    import psutil
    if (not isinstance(process, dict) or type(process.get('pid')) is not int
            or type(process.get('startedAt')) not in {int, float} or process['startedAt'] <= 0):
        return False
    try:
        from .chat_run_control import process_replaced
        from .process_tree import is_zombie
        actual = psutil.Process(process['pid'])
        # Compared with the clock it was saved with: psutil's own moves with a clock correction on a Mac.
        return is_zombie(actual) or process_replaced(process['pid'], process['startedAt']) is True
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError):
        return False


def inspect_run(root, broker, record):
    """Caller has closed admission under the plan fence; return redacted evidence."""
    reasons = []
    result = {'runId': record['runId'], 'eligible': False, 'reasons': reasons}
    try:
        from .agent_call_binding import read_native_binding
        from .codex_invocation_store import _native, _path as invocation_path, _load as load_invocation
        from .host_request_reconciliation import reconcile_native_host
        from .cl.protocol import Protocol
        association = read_native_binding(root, record['runId'])
        native, _ = _native(root, association['nativeTurnId'])
        if (record.get('state') not in {'completed', 'cancelled', 'failed', 'interrupted'}
                or record.get('pendingRequest') or (record.get('interruption') or {}).get('pendingRequest')
                or native.get('state') not in {'finished', 'cancelled', 'failed', 'interrupted'}):
            reasons.append('run_active_or_pending_input')
        producer = load_invocation(invocation_path(root, association['nativeTurnId'])).get('owner', {})
        for process in native.get('runtimeProcesses', []):
            if (process.get('processId') == producer.get('pid')
                    and process.get('processStartedAt') == producer.get('startedAt')):
                # The Native interpreter may remain idle in the warm pool. Its
                # closed per-run recorder and revoked ingress, verified below,
                # fence this task; an idle import process is not an async effect.
                continue
            if not _exited({'pid': process.get('processId'), 'startedAt': process.get('processStartedAt')}):
                reasons.append('runtime_alive_or_unknown')
        if not native.get('runtimeProcesses'):
            reasons.append('runtime_identity_missing')
        joined = reconcile_native_host(root, record['runId'])
        if joined.get('available') is not True:
            reasons.append('provider_host_coverage_unavailable')
        snapshot = protected_snapshot(root, record['sessionId'], record['runId'])
        state = Protocol._state_decode(snapshot['state'])
        if state['pending_actions']:
            reasons.append('pending_or_denied_cl_effect')
        if any(binding.get('name') not in SYNCHRONOUS for binding in state['effect_bindings'].values()):
            reasons.append('unsupported_effect_channel')
        # Scope is the original conversation, preserved across successor runs.
        # Every native mutation must have a settled, checksum-verified result.
        store = NativeActionStore(Path(root), parse_session_id(record['sessionId'])[2])
        cursor, count = '', 0
        while True:
            page = store.list(after=cursor, limit=50)
            for item in page['actions']:
                count += 1
                if count > 10000:
                    raise ValueError('Action inspection budget exhausted')
                if item.get('status') != 'completed' or item.get('toolId') not in SYNCHRONOUS:
                    reasons.append('action_uncertain_or_unsupported')
                    continue
                actual = store.inspect(item['actionId'])
                output_path = store._path(item['actionId']).with_suffix('.result')
                if output_path.is_symlink() or output_path.stat().st_size > 16 * 1024 * 1024:
                    raise ValueError('Invalid action result')
                output = json.loads(output_path.read_text(encoding='utf-8'))
                if actual.get('resultHash') != _digest(output):
                    reasons.append('action_result_hash_mismatch')
            cursor = page.get('nextCursor')
            if not cursor:
                break
        result.update(snapshotSha256=snapshot['sha256'], hostHistoryDigest=joined.get('hostHistoryDigest'),
                      nativeTurnId=association['nativeTurnId'], sessionId=record['sessionId'])
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
        reasons.append('storage_or_binding_unverifiable')
    result['reasons'] = list(dict.fromkeys(reasons))
    result['eligible'] = not result['reasons']
    return result


def inspect_locked(root, broker, work_id, worker_id, generation):
    recovery.assert_plan_fence(root, work_id)
    result = {'schema': SCHEMA, 'workId': work_id, 'workerId': worker_id,
              'generation': generation, 'eligible': False, 'reasons': [], 'runs': []}
    try:
        row = bus_for(Path(root)).get('chat-work:' + work_id)
        pause = recovery.pending_owner_pause_locked(root, row)
        if (not pause or type(generation) is not int or pause['generation'] != generation
                or pause['phase'] != 'pause_requested' or pause.get('stopEvents') or row['status'] != 'paused'):
            raise ValueError('Pause changed or stopped')
        action = json.loads(Path(pause['ownerEvent']['receiptPath']).read_text(encoding='utf-8'))
        system_crash = (pause['ownerEvent'].get('kind') == 'app-update'
            and action.get('status') == 'pending' and _exited({'pid': action.get('producerPid'),
                'startedAt': action.get('producerStartedAt')}))
        if action.get('status') != 'completed' and not system_crash:
            raise ValueError('Owner Pause has not durably returned')
        worker = next(w for w in row['workers'] if w['id'] == worker_id)
        target = next(w for w in pause['workers'] if w['workerId'] == worker_id)
        dispatch = worker['recoveryDispatch']
        scope = recovery.scope_for_dispatch(root, row, worker, dispatch['requestId'], dispatch['options'])
        _, records = broker._plan_runs_locked(dispatch['requestId'], scope)
        if [r['runId'] for r in records] != [r['runId'] for r in target['runs']]:
            raise ValueError('Pause lineage changed')
        for record, saved in zip(records, target['runs']):
            if (record['sessionId'] != saved['sessionId'] or _digest(record.get('nativeAuthority')) != saved['authoritySha256']
                    or _digest(record.get('taskText')) != saved['taskSha256']):
                raise ValueError('Frozen task or authority changed')
            evidence = inspect_run(root, broker, record)
            result['runs'].append(evidence)
            result['reasons'].extend(evidence['reasons'])
        if not records:
            raise ValueError('No admitted predecessor')
        result['eligible'] = not result['reasons']
    except (OSError, ValueError, TypeError, KeyError, StopIteration):
        result['reasons'].append('pause_or_lineage_unverifiable')
    return result


def inspect(root, broker, work_id, worker_id, generation):
    with recovery.plan_control_fence(root, work_id):
        return inspect_locked(root, broker, work_id, worker_id, generation)
