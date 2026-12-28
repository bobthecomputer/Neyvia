"""Private complete bound-host history, separate from the active safety ledger.

History loss disables recovery, never ordinary authorized execution. No raw
arguments, outputs or bearer credentials are recorded. Coverage is not effect
quiescence and cannot issue a successor or grant.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path

from .durability import atomic_write_json, append_jsonl_durable, file_transaction
from .state_recovery import database_address

SCHEMA = 'neyvia.agent-host-history.v1'
RECEIPT_SCHEMA = 'neyvia.host-request-receipt.v1'
MAX_SEGMENT_BYTES = 2 * 1024 * 1024
MAX_HISTORY_BYTES = 64 * 1024 * 1024
_HEX = re.compile(r'^[0-9a-f]{32}$')


def validate_receipt(value):
    """Validate redacted receipt shape; independent history must still agree."""
    keys = {'schema','available','originId','runId','grantFingerprint','requestId','tool','argumentDigest','preflight','outcome'}
    if (not isinstance(value, dict) or set(value) != keys or value.get('schema') != RECEIPT_SCHEMA
            or value.get('available') is not True or type(value.get('preflight')) is not bool
            or not isinstance(value.get('outcome'), str) or value['outcome'] not in {'returned','uncertain'}
            or not all(isinstance(value.get(k), str) and _HEX.fullmatch(value[k]) for k in ['originId','requestId'])
            or not isinstance(value.get('runId'), str) or not 0 < len(value['runId']) <= 240
            or not isinstance(value.get('tool'), str) or not value['tool'].startswith('neyvia.') or len(value['tool']) > 240
            or not isinstance(value.get('grantFingerprint'), str) or not re.fullmatch(r'[0-9a-f]{64}', value['grantFingerprint'])
            or not isinstance(value.get('argumentDigest'), str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', value['argumentDigest'])):
        raise ValueError('Host request receipt is missing or malformed')
    return dict(value)


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _digest(value):
    return 'sha256:' + hashlib.sha256(_canonical(value)).hexdigest()


def _folder(root, run_id):
    if not isinstance(run_id, str) or not 0 < len(run_id) <= 240:
        raise ValueError('An exact bound run is required')
    base = Path(root) / '.agent_control' / 'agent_host_history'
    folder = base / hashlib.sha256(run_id.encode()).hexdigest()
    if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in [base, folder]):
        raise ValueError('Host history cannot be redirected')
    return folder


def _read(path, maximum=64 * 1024):
    if path.is_symlink() or path.stat().st_size > maximum:
        raise ValueError('Host history metadata is invalid')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Host history metadata is incomplete')
    return value


def _origin(root, run_id, *, db=None):
    close = db is None
    if db is None:
        path = Path(root).resolve()/'.agent_control/connected_chats.sqlite3'
        db = sqlite3.connect(database_address(path), uri=True, timeout=10)
    try:
        found = db.execute('SELECT data FROM agent_host_history_origins WHERE run_id=?', (run_id,)).fetchone()
        origin = json.loads(found[0]) if found else None
        if (not isinstance(origin, dict) or origin.get('schema') != SCHEMA or origin.get('runId') != run_id
                or origin.get('available') is not True or not isinstance(origin.get('originId'), str)
                or not _HEX.fullmatch(origin['originId'])):
            raise ValueError('No complete host history origin')
        folder = _folder(root, run_id)
        if (folder/'unavailable.json').exists() or _read(folder/'origin.json') != origin:
            raise ValueError('Host history origin is unavailable or changed')
        return origin, folder
    finally:
        if close:db.close()


def prepare_origin(root, *, db, run_id, grant_digest, native_binding, prior_bindings):
    """Called inside the trusted credential-issuance transaction, before use.

    Existing credentials without an origin are legacy, not adopted. Failure to
    retain diagnostic history is explicit; credential/safety policy is unchanged.
    """
    db.execute('CREATE TABLE IF NOT EXISTS agent_host_history_origins (run_id TEXT PRIMARY KEY, data TEXT NOT NULL)')
    found = db.execute('SELECT data FROM agent_host_history_origins WHERE run_id=?', (run_id,)).fetchone()
    fingerprint = hashlib.sha256(grant_digest.encode()).hexdigest()
    if found:
        try:
            origin, _ = _origin(root, run_id, db=db)
            if origin['grantFingerprint'] != fingerprint or origin['nativeBinding'] != native_binding:
                raise ValueError('Host history authority changed')
            return origin
        except (OSError, ValueError, TypeError, KeyError):
            return None  # Keep the original unavailable evidence; never reset it.
    origin = {'schema': SCHEMA, 'runId': run_id, 'originId': uuid.uuid4().hex,
              'grantFingerprint': fingerprint, 'nativeBinding': native_binding,
              'createdAt': time.time(), 'producerSha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'available': False}
    try:
        from .agent_call_binding import read_native_binding
        if native_binding is None or read_native_binding(root, run_id) != native_binding:
            raise ValueError('No canonical Native association at issuance')
        if prior_bindings:
            raise ValueError('Credentials predate complete history')
        from .agent_host_requests import _path
        folder = _folder(root, run_id)
        if folder.exists() or _path(root, run_id).exists():
            raise ValueError('Existing host history cannot acquire a fresh origin')
        origin['available'] = True
        atomic_write_json(folder/'origin.json', origin)
        from .agent_host_requests import prepare_empty
        prepare_empty(root, run_id, grant_digest)
    except (OSError, ValueError, TypeError) as exc:
        origin.update(available=False, reason=type(exc).__name__)
    db.execute('INSERT INTO agent_host_history_origins VALUES (?, ?)', (run_id, json.dumps(origin, ensure_ascii=True)))
    return origin if origin['available'] else None


def _segments(folder):
    paths = sorted(folder.glob('segment-*.jsonl'))
    if any(path.name != f'segment-{n:08d}.jsonl' or path.is_symlink() or path.stat().st_size > MAX_SEGMENT_BYTES
           for n, path in enumerate(paths)):
        raise ValueError('Host history segments are missing or invalid')
    return paths


def _append(root, run_id, event):
    origin, folder = _origin(root, run_id)
    with file_transaction(folder/'origin.json'):
        origin, folder = _origin(root, run_id)
        paths = _segments(folder)
        total = sum(path.stat().st_size for path in paths)
        if total >= MAX_HISTORY_BYTES:
            raise ValueError('Host recovery history capacity reached')
        previous, sequence = _digest(origin), 0
        if paths:
            last = paths[-1]
            with last.open('rb') as stream:
                size = last.stat().st_size
                stream.seek(max(0, size - 16384))
                tail = stream.read(16384)
            if not tail.endswith(b'\n') or not tail.strip():
                raise ValueError('Host history has a torn tail')
            item = json.loads(tail.splitlines()[-1])
            if (not isinstance(item, dict) or item.get('originId') != origin['originId']
                    or type(item.get('sequence')) is not int or item['sequence'] < 1):
                raise ValueError('Host history tail is invalid')
            body = {k:v for k,v in item.items() if k != 'digest'}
            if item.get('digest') != _digest(body):raise ValueError('Host history tail digest differs')
            previous, sequence = item['digest'], item['sequence']
        value = {**event, 'originId': origin['originId'], 'sequence': sequence + 1, 'previousDigest': previous}
        value['digest'] = _digest(value)
        line_bytes = len(_canonical(value)) + 1
        if line_bytes > 4096 or total + line_bytes > MAX_HISTORY_BYTES:
            raise ValueError('Host recovery history capacity reached')
        if not paths or paths[-1].stat().st_size + line_bytes > MAX_SEGMENT_BYTES:
            target = folder/f'segment-{len(paths):08d}.jsonl'
            if target.exists():raise ValueError('New host history segment already exists')
        else:target = paths[-1]
        append_jsonl_durable(target, value)
    return origin


def _unavailable(root, run_id, reason):
    try:
        folder = _folder(root, run_id)
        if folder.exists():atomic_write_json(folder/'unavailable.json', {'at': time.time(), 'reason': reason})
    except (OSError, ValueError):
        pass  # Missing events still disagree with the independent safety counts.


def begin(root, *, run_id, grant_digest, request_id, tool, arguments, preflight):
    """Observe an already-persisted real safety admission, without blocking it."""
    try:
        if not isinstance(request_id, str) or not _HEX.fullmatch(request_id) or type(preflight) is not bool:
            raise ValueError('Host request identity or mode is invalid')
        from .codex_operation_inventory import argument_digest
        digest = argument_digest(arguments)
        from .agent_host_requests import request_digest, correlate
        envelope_digest = request_digest(tool, arguments)
        correlate(root, run_id, grant_digest, request_id, tool, arguments, preflight=preflight)
        if not isinstance(tool, str) or not tool or len(tool) > 240 or digest is None:
            raise ValueError('An exact tool and argument object are required')
        origin, _ = _origin(root, run_id)
        if origin['grantFingerprint'] != hashlib.sha256(grant_digest.encode()).hexdigest():
            raise ValueError('Host request grant differs from its origin')
        _append(root, run_id, {'event': 'begin', 'requestId': request_id, 'tool': tool,
            'argumentDigest': digest, 'envelopeDigest': envelope_digest, 'preflight': preflight, 'at': time.time()})
        return {'schema': RECEIPT_SCHEMA, 'available': True, 'originId': origin['originId'], 'runId': run_id,
                'grantFingerprint': origin['grantFingerprint'], 'requestId': request_id, 'tool': tool,
                'argumentDigest': digest, 'preflight': preflight}
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        _unavailable(root, run_id, 'begin_unavailable')
        return None


def finish(root, ticket, *, uncertain=False):
    """Called only AFTER the matching safety completion durably returns."""
    if ticket is None:return None
    try:
        _append(root, ticket['runId'], {'event': 'end', 'requestId': ticket['requestId'],
            'outcome': 'uncertain' if uncertain else 'returned', 'at': time.time()})
        return {**ticket, 'outcome': 'uncertain' if uncertain else 'returned'}
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        _unavailable(root, ticket['runId'], 'finish_unavailable')
        return None


def inventory(root, run_id):
    """Read all retained events and reconcile independent safety counts/IDs.

    Available history is enumeration only; active/uncertain/async effects still
    forbid automatic recovery. Missing or legacy origins never mean zero calls.
    """
    try:
        from .agent_call_binding import read_native_binding
        origin, folder = _origin(root, run_id)
        if read_native_binding(root, run_id) != origin['nativeBinding']:
            raise ValueError('Host history Native association differs')
        with file_transaction(folder/'origin.json'):
            origin, folder = _origin(root, run_id)
            paths = _segments(folder)
            if sum(path.stat().st_size for path in paths) > MAX_HISTORY_BYTES:
                raise ValueError('Host history exceeds its reader budget')
            sequence, previous, requests = 0, _digest(origin), {}
            for path in paths:
                raw = path.read_bytes()
                if not raw or not raw.endswith(b'\n'):raise ValueError('Host history is torn')
                for line in raw.splitlines():
                    item = json.loads(line)
                    if not isinstance(item, dict):raise ValueError('Host history event is invalid')
                    body = {k:v for k,v in item.items() if k != 'digest'}
                    sequence += 1
                    if (item.get('sequence') != sequence or item.get('previousDigest') != previous
                            or item.get('originId') != origin['originId'] or item.get('digest') != _digest(body)):
                        raise ValueError('Host history coverage or digest differs')
                    previous = item['digest'];identity = item.get('requestId')
                    if not isinstance(identity, str) or not _HEX.fullmatch(identity):raise ValueError('Bad host request identity')
                    if item.get('event') == 'begin':
                        if identity in requests:raise ValueError('Duplicate host admission')
                        requests[identity] = {k:item[k] for k in ['requestId','tool','argumentDigest','preflight']}
                        requests[identity].update(outcome='active', sequence=item['sequence'],
                                                  envelopeDigest=item.get('envelopeDigest'))
                    elif item.get('event') == 'end':
                        if identity not in requests or requests[identity]['outcome'] != 'active' or item.get('outcome') not in {'returned','uncertain'}:
                            raise ValueError('Host completion does not match an admission')
                        requests[identity]['outcome'] = item['outcome']
                    else:raise ValueError('Unknown host history event')
            from .agent_host_requests import _path, _read as read_safety
            safety_path = _path(root, run_id)
            if not safety_path.exists():
                raise ValueError('Safety ledger is missing; closed coverage is unavailable')
            else:
                with file_transaction(safety_path):safety = read_safety(safety_path, run_id)
                if safety['schema'] == 'neyvia.agent-host-requests.v2':
                    safety_active = {e['requestId'] for e in safety['requests'] if e['outcome'] == 'active'}
                    safety_uncertain = {e['requestId'] for e in safety['requests'] if e['outcome'] == 'uncertain'}
                    safety_returned = sum(e['outcome'] == 'returned' for e in safety['requests'])
                    if len(safety['requests']) != len(requests):
                        raise ValueError('Safety admission multiplicity differs')
                    for entry in safety['requests']:
                        observed = requests.get(entry['requestId'])
                        if (not observed or entry['tool'] != observed['tool']
                                or entry['preflight'] != observed['preflight']
                                or entry['argumentDigest'] != observed.get('envelopeDigest')):
                            raise ValueError('Safety and complete history request envelopes differ')
                    # The safety ledger hashes the envelope; history hashes only
                    # arguments. Both are recorded at the same authenticated seam.
                else:
                    safety_active, safety_uncertain = set(safety['active']), set(safety['uncertain'])
                    safety_returned = safety['returned']
                active = {k for k,v in requests.items() if v['outcome']=='active'}
                uncertain = {k for k,v in requests.items() if v['outcome']=='uncertain'}
                returned = sum(v['outcome']=='returned' for v in requests.values())
                if (safety['grantFingerprint'] != origin['grantFingerprint'] or active != safety_active
                        or uncertain != safety_uncertain or returned != safety_returned):
                    raise ValueError('History disagrees with independent safety coverage')
        return {'available': True, 'schema': SCHEMA, 'runId': run_id, 'originId': origin['originId'],
                'grantFingerprint': origin['grantFingerprint'], 'nativeBinding': origin['nativeBinding'],
                'eventCount': sequence, 'digest': previous, 'requests': list(requests.values())}
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return {'available': False, 'reason': 'host_history_unavailable'}
