"""Join actual Native/provider/internal/host records; never issue resume authority.

This closes enumeration of supported CL HTTP calls only. A plan controller must
still close admission, verify effects/obligations and authenticate its Pause and
successor claim. Unsupported provider operations remain explicit unknowns.
"""
from __future__ import annotations

import sqlite3


def reconcile_native_host(root, run_id):
    """Use stored run identities, not a caller-provided expected map/ready flag."""
    try:
        from .agent_call_binding import read_native_binding
        from .agent_host_history import inventory, validate_receipt
        from .codex_stream_inventory import read_inventory
        from .codex_invocation_store import read_internal_receipts
        association = read_native_binding(root, run_id)
        turn_id = association['nativeTurnId']
        session_id = association['sessionId'].rsplit(':', 1)[-1]
        provider = read_inventory(root, turn_id, session_id)
        if provider.get('available') is not True:
            raise ValueError('Authoritative provider enumeration is unavailable')
        host = inventory(root, run_id)
        if host.get('available') is not True or host['nativeBinding'] != association:
            raise ValueError('Complete host history is unavailable or belongs to another Native')
        receipts, operations = [], []
        for invocation in provider['inventories']:
            for operation in invocation['operations']:
                if (operation.get('classification') != 'cl_mcp' or operation.get('server') != 'neyvia'
                        or operation.get('tool') not in {'neyvia.cl', 'neyvia.cl.describe'}):
                    raise ValueError('Provider operation coverage requires further reconciliation')
                receipt = validate_receipt(operation.get('hostReceipt'))
                if receipt['tool'] != operation['tool'] or receipt['argumentDigest'] != operation.get('argumentDigest'):
                    raise ValueError('Provider and host argument/tool identities differ')
                receipts.append(receipt)
                operations.append({'invocationId': invocation['invocationId'], 'roundId': invocation['roundId'],
                    'itemId': operation['itemId'], 'requestId': receipt['requestId']})
        internal = read_internal_receipts(root, turn_id, session_id)
        receipts.extend(internal)
        expected = {}
        for receipt in receipts:
            if (receipt['runId'] != run_id or receipt['originId'] != host['originId']
                    or receipt['grantFingerprint'] != host['grantFingerprint'] or receipt['outcome'] != 'returned'
                    or receipt['requestId'] in expected):
                raise ValueError('Host receipt origin, multiplicity or outcome differs')
            expected[receipt['requestId']] = receipt
        actual = {entry['requestId']: entry for entry in host['requests']}
        if len(actual) != len(host['requests']) or set(actual) != set(expected):
            raise ValueError('Extra, missing or duplicate host admissions remain')
        for identity, entry in actual.items():
            receipt = expected[identity]
            if any(entry.get(key) != receipt[key] for key in ['tool','argumentDigest','preflight','outcome']):
                raise ValueError('Host admission/return differs from its actual caller receipt')
        # Independent records must stay unchanged throughout the join. These
        # snapshot checks are not a substitute for the caller's lifecycle fence.
        if (read_native_binding(root, run_id) != association or inventory(root, run_id) != host
                or read_inventory(root, turn_id, session_id) != provider
                or read_internal_receipts(root, turn_id, session_id) != internal):
            raise ValueError('Execution records changed during reconciliation')
        return {'available': True, 'schema': 'neyvia.native-host-reconciliation.v1', 'runId': run_id,
            'nativeTurnId': turn_id, 'nativeBinding': association, 'hostOriginId': host['originId'],
            'hostHistoryDigest': host['digest'], 'hostRequests': len(actual), 'providerOperations': operations,
            'internalRequests': [receipt['requestId'] for receipt in internal],
            'coverage': 'Authoritative provider CL and independently recorded SDK HTTP calls; effect/async quiescence and plan authority are separate'}
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return {'available': False, 'reason': 'native_host_reconciliation_unavailable'}
