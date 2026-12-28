"""Durable accounting of authenticated bound-host request execution.

This tracks handlers, not asynchronous jobs, provider-native tools or verified
effects. A returned handler is not permission to replay its action. An active
entry surviving a crash remains unresolved; process exit never clears it.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from .durability import atomic_write_json, file_transaction

LEGACY_SCHEMA = 'neyvia.agent-host-requests.v1'
SCHEMA = 'neyvia.agent-host-requests.v2'
MAX_BYTES = 2 * 1024 * 1024
MAX_OPEN = 128
MAX_REQUESTS = 4096


def request_digest(tool, arguments):
    """SHA-256 of the UTF-8 canonical JSON envelope; never persist the envelope.

    Python json: sort_keys=True, separators=(',', ':'), ensure_ascii=True,
    allow_nan=False. No Unicode normalization, default insertion or coercion.
    This is a content correlation key, NOT a cross-transport invocation ID.
    """
    if not isinstance(tool, str) or not tool or len(tool) > 240 or not isinstance(arguments, dict):
        raise ValueError('An exact tool and argument object are required')
    encoded = json.dumps({'tool': tool, 'arguments': arguments}, sort_keys=True,
                         separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _write(path, row):
    # Reserve space for every outstanding completion before admitting a handler.
    # The writer's normal JSON representation may include indentation/escaping.
    size = len(json.dumps(row, ensure_ascii=True, indent=4).encode('utf-8'))
    active = len(row.get('active', {})) if row['schema'] == LEGACY_SCHEMA else sum(
        entry['outcome'] == 'active' for entry in row['requests'])
    if size + 512 * active + 4096 > MAX_BYTES:
        raise ValueError('Host request ledger capacity exhausted; admission refused')
    atomic_write_json(path, row)


def _path(root, run_id):
    if not isinstance(run_id, str) or not run_id or len(run_id) > 240:
        raise ValueError('A bound run identity is required')
    return Path(root) / '.agent_control' / 'agent_host_requests' / (hashlib.sha256(run_id.encode()).hexdigest() + '.json')


def _read(path, run_id):
    if path.is_symlink() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Host request ledger is invalid')
    row = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(row, dict) or row.get('runId') != run_id:
        raise ValueError('Host request ledger is incomplete')
    if row.get('schema') == SCHEMA:
        entries = row.get('requests')
        if (not isinstance(row.get('grantFingerprint'), str) or not isinstance(entries, list)
                or len(entries) > MAX_REQUESTS
                or (entries and (not isinstance(entries[0], dict) or row.get('firstAdmissionId') != entries[0].get('requestId')))
                or (not entries and row.get('firstAdmissionId') is not None)
                or any(not isinstance(e, dict) or e.get('sequence') != i + 1
                       or not isinstance(e.get('requestId'), str) or len(e['requestId']) != 32
                       or not isinstance(e.get('tool'), str)
                       or (e.get('argumentDigest') is not None and
                           (not isinstance(e['argumentDigest'], str) or len(e['argumentDigest']) != 64)) or type(e.get('preflight')) is not bool
                       or e.get('outcome') not in ('active', 'returned', 'uncertain')
                       for i, e in enumerate(entries))
                or len({e['requestId'] for e in entries}) != len(entries)):
            raise ValueError('Host request ledger is incomplete')
        return row
    if (row.get('schema') != LEGACY_SCHEMA
            or not isinstance(row.get('active'), dict) or not isinstance(row.get('uncertain'), dict)
            or type(row.get('returned')) is not int or row['returned'] < 0
            or not isinstance(row.get('recent'), list)
            or not isinstance(row.get('grantFingerprint'), str)):
        raise ValueError('Host request ledger is incomplete')
    return row


def begin(root, run_id, grant_digest, tool, arguments=None, *, preflight=False):
    """Caller holds broker._lock and revalidates its actual host binding first.

    Persist before entering the handler. Never accept an identity from the
    request body. No arguments, bearer credentials or output bodies are kept.
    """
    if not isinstance(grant_digest, str) or not grant_digest:
        raise ValueError('The stored bound grant snapshot is required')
    if not isinstance(tool, str) or not tool or len(tool) > 240:
        raise ValueError('An exact request tool is required')
    if type(preflight) is not bool:
        raise ValueError('Invalid host request mode')
    digest = request_digest(tool, arguments) if arguments is not None else None
    path = _path(root, run_id)
    fingerprint = hashlib.sha256(grant_digest.encode()).hexdigest()
    with file_transaction(path):
        row = _read(path, run_id) if path.exists() else None
        identity = uuid.uuid4().hex
        if row is None:
            row = {'schema': SCHEMA, 'runId': run_id, 'grantFingerprint': fingerprint,
                   'firstAdmissionId': identity, 'requests': []}
        if row['grantFingerprint'] != fingerprint:
            raise ValueError('Bound host request authority changed')
        if row['schema'] == LEGACY_SCHEMA:
            if (len(row['active']) + len(row['uncertain']) >= MAX_OPEN or
                    len(row['recent']) + len(row['active']) >= MAX_REQUESTS):
                raise ValueError('Host request ledger capacity exhausted; admission refused')
            row['active'][identity] = {'tool': tool, 'argumentDigest': digest,
                                       'preflight': preflight, 'startedAt': time.time()}
        else:
            if (len(row['requests']) >= MAX_REQUESTS or
                    sum(e['outcome'] in ('active', 'uncertain') for e in row['requests']) >= MAX_OPEN):
                raise ValueError('Host request ledger capacity exhausted; admission refused')
            if not row['requests']:
                row['firstAdmissionId'] = identity
            row['requests'].append({'sequence': len(row['requests']) + 1, 'requestId': identity,
                                    'tool': tool, 'argumentDigest': digest, 'preflight': preflight,
                                    'startedAt': time.time(), 'outcome': 'active'})
        _write(path, row)
        return identity


def finish(root, run_id, identity, *, uncertain=False):
    """Called only after the existing handler and CL state save return or raise."""
    path = _path(root, run_id)
    with file_transaction(path):
        row = _read(path, run_id)
        if row['schema'] == SCHEMA:
            request = next((e for e in row['requests'] if e['requestId'] == identity), None)
            if request is None or request['outcome'] != 'active':
                raise ValueError('Host request completion does not match an active request')
            request.update(finishedAt=time.time(), outcome='uncertain' if uncertain else 'returned')
            _write(path, row)
            return
        if identity not in row['active']:
            raise ValueError('Host request completion does not match an active request')
        request = row['active'].pop(identity)
        request.update(finishedAt=time.time(), outcome='uncertain' if uncertain else 'returned')
        if uncertain:
            row['uncertain'][identity] = request
        else:
            row['returned'] += 1
        row['recent'].append({'requestId': identity, **request})
        _write(path, row)


def inventory(root, run_id):
    """Ordered host admissions, not a quiescence or cross-transport attestation.

    A v2 ledger begins at its first observed admission. The caller must separately
    prove the run was first admitted with this producer already installed; a
    missing ledger or a pre-existing run cannot prove an empty earlier history.
    """
    path = _path(root, run_id)
    if not path.exists():
        return {'tracked': False, 'complete': False, 'reason': 'missing_ledger'}
    with file_transaction(path):
        row = _read(path, run_id)
        if row['schema'] == LEGACY_SCHEMA:
            return {'tracked': True, 'complete': False, 'reason': 'legacy_incomplete'}
        return {'tracked': True, 'orderedCoverage': True, 'originVerified': False,
                'reason': 'run_origin_requires_independent_proof',
                'schema': SCHEMA, 'runId': run_id, 'grantFingerprint': row['grantFingerprint'],
                'firstAdmissionId': row['firstAdmissionId'], 'requests': row['requests']}


def status(root, run_id):
    """Read current dispatch state; never certify whole-effect quiescence."""
    path = _path(root, run_id)
    if not path.exists():
        return {'tracked': False, 'activeRequests': 0, 'uncertainOutcomes': 0,
                'handlersDrained': None, 'coverage': 'No bound-host request ledger; legacy/unused channel coverage unknown'}
    with file_transaction(path):
        row = _read(path, run_id)
        if row['schema'] == SCHEMA:
            outcomes = [entry['outcome'] for entry in row['requests']]
            return {'tracked': True, 'activeRequests': outcomes.count('active'),
                    'uncertainOutcomes': outcomes.count('uncertain'),
                    'returnedRequests': outcomes.count('returned'),
                    'handlersDrained': 'active' not in outcomes,
                    'coverage': 'Ordered observed host handlers only; run origin and external effects require independent proof'}
        return {'tracked': True, 'activeRequests': len(row['active']),
                'uncertainOutcomes': len(row['uncertain']), 'returnedRequests': row['returned'],
                'handlersDrained': not row['active'],
                'coverage': 'Bound host HTTP handlers only; asynchronous children, direct provider tools and effect verification excluded'}


def lineage_status(root, run_ids):
    """Aggregate exact canonical run IDs supplied by the private controller.

    Missing historical coverage stays unknown, never a resume attestation.
    A drained effective child does not erase an original run's active handler.
    The caller holds the plan fence; this function never launches or stops work.
    """
    if (not isinstance(run_ids, (list, tuple)) or not run_ids
            or len(run_ids) > 128 or any(not isinstance(run, str) for run in run_ids)
            or len(set(run_ids)) != len(run_ids)):
        raise ValueError('An exact, unique admitted run lineage is required')
    targets = [{'runId': run, **status(root, run)} for run in run_ids]
    states = [target['handlersDrained'] for target in targets]
    drained = False if False in states else None if None in states else True
    return {'tracked': all(target['tracked'] for target in targets),
            'activeRequests': sum(target['activeRequests'] for target in targets),
            'uncertainOutcomes': sum(target['uncertainOutcomes'] for target in targets),
            'returnedRequests': sum(target.get('returnedRequests', 0) for target in targets),
            'handlersDrained': drained, 'targets': targets,
            'coverage': 'Exact admitted lineage bound-host handlers only; missing channels remain unknown. '
                        'Asynchronous children, direct provider tools and effect verification excluded'}


def prepare_empty(root, run_id, grant_digest):
    """Credential-issuance seam only: establish zero coverage BEFORE first use."""
    path = _path(root, run_id)
    with file_transaction(path):
        if path.exists():
            raise ValueError('Existing admissions cannot acquire a fresh origin')
        _write(path, {'schema': SCHEMA, 'runId': run_id,
            'grantFingerprint': hashlib.sha256(grant_digest.encode()).hexdigest(),
            'firstAdmissionId': None, 'requests': []})


def check_history_contract():
    """Disposable local manual contract; no provider or owner approval is simulated."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix='neyvia-host-history-contract-') as folder:
        root = Path(folder)
        prepare_empty(root, 'run', 'grants')
        assert status(root, 'run')['handlersDrained'] is True
        identities = []
        for n in range(40):
            identity = begin(root, 'run', 'grants', 'neyvia.cl', {'lines': str(n)})
            identities.append(identity)
            finish(root, 'run', identity)
        retained = inventory(root, 'run')
        assert [e['requestId'] for e in retained['requests']] == identities
        bound = begin(root, 'run', 'grants', 'neyvia.cl')
        correlate(root, 'run', 'grants', bound, 'neyvia.cl', {'lines': 'bound'}, preflight=True)
        finish(root, 'run', bound)
        correlated = inventory(root, 'run')['requests'][-1]
        assert correlated['argumentDigest'] == request_digest('neyvia.cl', {'lines': 'bound'})
        assert correlated['preflight'] is True
        current = begin(root, 'run', 'grants', 'neyvia.cl', {'lines': 'interrupted'})
        assert status(root, 'run')['handlersDrained'] is False
        finish(root, 'run', current, uncertain=True)
        assert status(root, 'run')['uncertainOutcomes'] == 1
        try:
            finish(root, 'run', current)
        except ValueError:
            pass
        else:
            raise AssertionError('An uncertain result was silently cleared')
        assert request_digest('neyvia.cl', {'a': 1, 'b': 2}) == request_digest('neyvia.cl', {'b': 2, 'a': 1})
        assert request_digest('neyvia.cl', {'a': 1}) != request_digest('neyvia.cl', {'a': True})
        return {'ok': True, 'checks': ['complete-ordered-history', 'active-survives-read',
            'uncertain-outcome-retained', 'duplicate-finish-refused', 'typed-canonical-digest', 'authenticated-history-correlation']}


def correlate(root, run_id, grant_digest, identity, tool, arguments, *, preflight):
    """Authenticated history admission seam, still before handler dispatch.

    The existing ingress holds its broker lock across safety begin and history
    begin. Never accept this request identity from the caller's JSON arguments.
    """
    digest = request_digest(tool, arguments)
    if type(preflight) is not bool:
        raise ValueError('Invalid host request mode')
    path = _path(root, run_id)
    with file_transaction(path):
        row = _read(path, run_id)
        if row['grantFingerprint'] != hashlib.sha256(grant_digest.encode()).hexdigest():
            raise ValueError('Correlation authority changed')
        request = (next((r for r in row['requests'] if r['requestId'] == identity and r['outcome'] == 'active'), None)
                   if row['schema'] == SCHEMA else row['active'].get(identity))
        if (request is None or request['tool'] != tool or request.get('argumentDigest') not in {None, digest}):
            raise ValueError('Host correlation differs from the active admission')
        request.update(argumentDigest=digest, preflight=preflight)
        _write(path, row)
