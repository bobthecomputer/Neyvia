"""Private snapshot rebinding; this module does not authorize continuation."""

import hashlib
import json
import re

from .protocol import Protocol


_IDENTITY_FIELDS = frozenset({
    'runId', 'conversation', 'executionRoot', 'taskRoot', 'stateRoot',
    'taskSha256', 'taskGoalsSha256', 'nativeCatalogSha256', 'mutationTools',
    'allowMutations', 'permissionMode', 'tastePolicySha256',
    'tasteManualOverlaySha256', 'hostSourceSha256', 'protocolSourceSha256',
    'effectSources',
})
_DIGEST_FIELDS = frozenset({
    'taskSha256', 'taskGoalsSha256', 'nativeCatalogSha256', 'tastePolicySha256',
    'tasteManualOverlaySha256', 'hostSourceSha256', 'protocolSourceSha256',
})
_SNAPSHOT_FIELDS = frozenset({
    'schema', 'status', 'identity', 'manuals', 'manualCatalogStamp', 'state', 'sha256',
})
_LIMIT = 16 * 1024 * 1024


def _json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')


def _identity(value):
    if type(value) is not dict or set(value) != _IDENTITY_FIELDS:
        raise ValueError('Protected CL identity fields are incomplete or unknown')
    for key in ('runId', 'conversation', 'executionRoot', 'taskRoot', 'stateRoot', 'permissionMode'):
        if type(value[key]) is not str or not value[key]:
            raise ValueError('Invalid protected CL identity: ' + key)
    for key in _DIGEST_FIELDS:
        if type(value[key]) is not str or not re.fullmatch(r'[0-9a-f]{64}', value[key]):
            raise ValueError('Invalid protected CL digest: ' + key)
    tools = value['mutationTools']
    if (type(tools) is not list or any(type(x) is not str or not x for x in tools)
            or tools != sorted(set(tools)) or type(value['allowMutations']) is not bool):
        raise ValueError('Protected CL continuation requires finite exact mutation grants')
    effects = value['effectSources']
    if (type(effects) is not dict or not effects or
            any(type(k) is not str or not k or type(v) is not str or
                not re.fullmatch(r'[0-9a-f]{64}', v) for k, v in effects.items())):
        raise ValueError('Invalid protected CL effect source identities')


def _prepare_successor_snapshot(snapshot, *, expected_predecessor, expected_successor):
    """Rebind one captured snapshot after host claim and quiescence validation.

    Both expected identities are complete trusted host-derived identity dictionaries;
    they must differ only in runId. The returned independent snapshot retains all
    encoded state exactly. This neither verifies a claim nor installs authority.
    The ordinary fresh-successor Protocol.restore_protected_state must follow.
    Raises ValueError on invalid input. Never mutates its arguments.
    """
    try:
        if (type(snapshot) is not dict or set(snapshot) != _SNAPSHOT_FIELDS or
                snapshot['schema'] != 'neyvia.cl-protected-state.v1' or
                snapshot['status'] != 'captured'):
            raise ValueError('A complete captured protected CL snapshot is required')
        payload = {k: v for k, v in snapshot.items() if k != 'sha256'}
        raw = _json_bytes(payload)
        digest = snapshot['sha256']
        if (len(raw) > _LIMIT or type(digest) is not str or
                hashlib.sha256(raw).hexdigest() != digest):
            raise ValueError('Protected CL snapshot hash/size mismatch')
        _identity(snapshot['identity'])
        _identity(expected_predecessor)
        _identity(expected_successor)
        if _json_bytes(snapshot['identity']) != _json_bytes(expected_predecessor):
            raise ValueError('Protected CL predecessor identity mismatch')
        if (expected_predecessor['runId'] == expected_successor['runId'] or
                _json_bytes({k: v for k, v in expected_predecessor.items() if k != 'runId'}) !=
                _json_bytes({k: v for k, v in expected_successor.items() if k != 'runId'})):
            raise ValueError('Successor must change only the run identity')
        manuals = snapshot['manuals']
        if (type(manuals) is not list or any(type(x) is not str or not x for x in manuals)
                or len(set(manuals)) != len(manuals)):
            raise ValueError('Invalid protected CL manuals')
        stamp = Protocol._state_decode(snapshot['manualCatalogStamp'])
        state = Protocol._state_decode(snapshot['state'])
        required = set(Protocol._PROTECTED_FIELDS) | {
            'routed_by_laya', 'codecIdentities', 'taste', 'tasteSince', 'tasteElapsed',
            'tasteAnchorProjections', 'memoryRevocation',
        }
        if (not stamp or type(state) is not dict or set(state) != required or
                type(state['task_active']) is not bool or
                type(state['completion_generation']) is not int or state['completion_generation'] < 0):
            raise ValueError('Invalid or incomplete protected CL state')
        # JSON round-trip gives an independent tree without interpreting state tags.
        result = json.loads(raw)
        result['identity'] = json.loads(_json_bytes(expected_successor))
        rebound = _json_bytes(result)
        if len(rebound) > _LIMIT:
            raise ValueError('Successor protected CL snapshot exceeds size limit')
        result['sha256'] = hashlib.sha256(rebound).hexdigest()
        return result
    except (TypeError, UnicodeError, OverflowError, RecursionError, KeyError) as exc:
        raise ValueError('Invalid protected CL snapshot or identity encoding') from exc


def check_restore_contract():
    """Disposable manual contract using real gateways, interpreter and journals.

    This verifies local state/replay invariants, not a live provider journey.
    """
    import tempfile
    from pathlib import Path
    from ..neyvia_gateway import NeyviaToolGateway
    from ..action_receipts import NativeActionStore
    with tempfile.TemporaryDirectory(prefix='neyvia-continuation-contract-') as folder:
        root = Path(folder)
        def fresh(run):
            gateway = NeyviaToolGateway(root, allow_mutations=True, permission_mode='workspace',
                allowed_mutation_tools={'workspace.write'}, action_scope='continuation-contract')
            gateway.cl_task_id, gateway.cl_task_text = run, 'Continue this original task'
            gateway.task_goal_root = root
            protocol = Protocol(gateway, lazy_manuals=True)
            protocol._ensure_manuals()
            return protocol
        before, after = fresh('predecessor'), fresh('successor')
        before.host.task_active = True
        before.host.pending_actions['denied-intent'] = {'name': 'workspace.write', 'permissionRefusal': 'denied'}
        snapshot = before.export_protected_state()
        original = _json_bytes(snapshot)
        rebound = _prepare_successor_snapshot(snapshot, expected_predecessor=before._protected_identity(),
                                              expected_successor=after._protected_identity())
        after.restore_protected_state(rebound)
        assert _json_bytes(snapshot) == original
        assert after.host.task_active and after.host.pending_actions == before.host.pending_actions
        assert after.host.completion_generation == before.host.completion_generation + 1
        assert after.host.done_status is None and after.host.done_generation is None
        corrupt = json.loads(original)
        corrupt['sha256'] = '0' * 64
        try:
            _prepare_successor_snapshot(corrupt, expected_predecessor=before._protected_identity(),
                                        expected_successor=after._protected_identity())
        except ValueError:
            pass
        else:
            raise AssertionError('Corrupted snapshot accepted')
        calls = []
        store = NativeActionStore(root, 'continuation-contract')
        def effect():
            calls.append('effect')
            return {'ok': True, 'status': 'completed'}
        first = store.execute('same-intent', 'workspace.write', {'path': 'a'}, effect)
        second = store.execute('same-intent', 'workspace.write', {'path': 'a'}, effect)
        assert first['ok'] and second['duplicateSuppressed'] and calls == ['effect']
        return {'ok': True, 'checks': ['full-state-restore', 'pending-denial-preserved',
            'old-done-credit-invalidated', 'corrupt-snapshot-refused', 'effect-replayed-without-dispatch']}
