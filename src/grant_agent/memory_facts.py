"""Verification and freshness for facts in the existing scoped cue repository.

A fact is identified by its exact project-local key. Similar prose is never
enough to supersede another subject. Provider assertions alone are not proof.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

UNNAMED_WRITER = 'scoped memory write'  # an agent write that names no source of its own
CHECK_AGAIN = {'maxAgeSeconds': 86400}  # what an agent, a tool or a file said, and values that change by themselves


def redact_learning(value):
    """Keep credential formats out of learning ledgers without erasing usage counts."""
    from .task_memory import strip_secrets
    if isinstance(value, str):
        return strip_secrets(value)
    if isinstance(value, dict):
        return {strip_secrets(str(k)): '[REDACTED]' if re.search(
                    r'(?i)password|passwd|credential|secret|authorization|cookie|api.?key|access.?token|refresh.?token|^token$', str(k))
                else redact_learning(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [redact_learning(v) for v in value]
    return value


def timestamp(value):
    from .cue_memory import MemoryRefusal
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.timestamp() > datetime.now(timezone.utc).timestamp():
            raise ValueError()
        return parsed.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise MemoryRefusal('invalid_fact_time', 'Use a non-future observation time with timezone.', 400) from None


def fields(body):
    from .cue_memory import MemoryRefusal
    result = {}
    if 'factSource' in body:
        source = body['factSource']
        if (not isinstance(source, dict) or set(source) - {'kind', 'ref', 'sha256'}
                or source.get('kind') not in {'user', 'file', 'tool', 'agent'}
                or not isinstance(source.get('ref'), str) or not source['ref'].strip() or len(source['ref']) > 500
                or 'sha256' in source and (not isinstance(source['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', source['sha256']))):
            raise MemoryRefusal('invalid_fact_source', 'Supply a source kind and bounded reference.', 400)
        # Apply the same credential policy to metadata and cues as to the body.
        result['factSource'] = source
    if 'observedAt' in body:
        result['observedAt'] = timestamp(body['observedAt'])
    if 'freshnessRule' in body:
        rule = body['freshnessRule']
        if (not isinstance(rule, dict) or set(rule) != {'maxAgeSeconds'}
                or type(rule['maxAgeSeconds']) is not int or not 1 <= rule['maxAgeSeconds'] <= 31536000):
            raise MemoryRefusal('invalid_freshness', 'Use maxAgeSeconds between 1 and 31536000.', 400)
        result['freshnessRule'] = rule
    if 'shared' in body:
        if type(body['shared']) is not bool:
            raise MemoryRefusal('invalid_memory', 'shared must be a boolean.', 400)
        result['shared'] = body['shared']
    from .task_memory import strip_secrets
    metadata = json.dumps({**result, 'cues': body.get('cues', {}),
                           'key': body.get('key', ''), 'content': body.get('content', '')}, sort_keys=True)
    if strip_secrets(metadata) != metadata or re.search(
            r'(?i)password|passwd|api.?key|access.?token|private.?key|bearer\s|-----BEGIN.*PRIVATE', metadata):
        raise MemoryRefusal('sensitive_memory', 'Keep credentials outside memory, including sources and cues.', 400)
    return result


def by_person(row):
    """Whether these are the person's own words: written in Memory or with /remember, or quoted from their message."""
    return ((row.get('provenance') or {}).get('kind') in ('user_action', 'user_turn', 'chat_capture')
            and (row.get('confidence') or {}).get('basis') in ('explicit-user', 'user-quoted')
            and (row.get('factSource') or {'kind': 'user'}).get('kind') == 'user')


def changes_by_itself(row):
    """A usage, a version or a status is out of date after its time, whoever said it. What the person decided, or warned
    of, holds also when such a word is in it."""
    from .memory_intelligence import VOLATILE
    return (row['kind'] not in ('preference', 'intent') and (row['kind'] == 'fact' or not by_person(row))
            and bool(VOLATILE.search(row['key'] + ' ' + row['content'])))


def rule_of(row):
    """How long a stored memory may be relied on; {} when it does not age: what the person said or saved themselves holds
    until they change it, also when it was saved with one day like an agent's observation. The Memory panel, the packet
    of a chat and the person's standing words all read this one rule."""
    rule = row.get('freshnessRule') or CHECK_AGAIN
    if rule not in (CHECK_AGAIN, {'maxAgeSeconds': 31536000}) or changes_by_itself(row):
        return rule
    return {} if row['kind'] != 'fact' or by_person(row) else rule


def bind(context, fields):
    """Only a person or a checked project file can establish verification here."""
    from .cue_memory import MemoryRefusal, now
    source = fields.get('factSource') or {'kind': 'user' if context.explicit_write else 'agent',
                                         'ref': context.source_id or UNNAMED_WRITER}
    observed = fields.get('observedAt', now())
    verified = context.explicit_write
    if source['kind'] == 'file':
        root = context.project_path.resolve()
        relative = Path(source['ref'])
        path = root / relative
        # No absolute paths, traversal, symlinks or reads outside this project.
        if relative.is_absolute() or '..' in relative.parts or ':' in source['ref']:
            raise MemoryRefusal('invalid_fact_source', 'File sources must be project-relative.', 400)
        if any(p.is_symlink() for p in [path, *path.parents] if p != root.parent):
            raise MemoryRefusal('invalid_fact_source', 'File sources cannot follow symlinks.', 400)
        try:
            path.resolve().relative_to(root)
            if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError()
            with path.open('rb') as source_file:
                contents = source_file.read(4 * 1024 * 1024 + 1)
            if len(contents) > 4 * 1024 * 1024:
                raise ValueError()
            digest = hashlib.sha256(contents).hexdigest()
        except (OSError, ValueError):
            raise MemoryRefusal('fact_source_unavailable', 'Read a bounded file in this project before publishing its fact.', 400) from None
        if source.get('sha256') != digest:
            raise MemoryRefusal('fact_source_changed', 'Source digest changed; read and verify the fact again.')
        # A matching file proves its bytes, not an arbitrary interpretation.
        # Agents must quote a substring of the checked source to call it verified.
        content = fields['content']
        try:
            verified = content in contents.decode('utf-8')
        except UnicodeError:
            verified = False
    return {'factSource': source, 'observedAt': observed,
            'freshnessRule': fields.get('freshnessRule', dict(CHECK_AGAIN)),
            'verification': 'verified' if verified else 'unverified',
            'shared': fields.get('shared', False)}


def freshness(row):
    try:
        if row.get('expiresAt') and datetime.fromisoformat(row['expiresAt'].replace('Z', '+00:00')) <= datetime.now(timezone.utc):
            return 'expired'
        observed = datetime.fromisoformat(row['observedAt'].replace('Z', '+00:00')).timestamp()
        age = datetime.now(timezone.utc).timestamp() - observed
        if age > row['freshnessRule'].get('maxAgeSeconds', age) or age < -60:  # no limit: it does not age
            return 'stale'
        source = row.get('factSource', {})
        if source.get('kind') == 'file':
            return 'verify-source'  # collect rechecks with the server-bound project
        return 'current' if row.get('verification') == 'verified' else 'unverified'
    except (KeyError, TypeError, ValueError, OverflowError):
        return 'historical'


def project(context, row):
    """Read-time freshness, including file invalidation, never a cached assertion."""
    legacy = 'freshnessRule' not in row or 'observedAt' not in row
    row = {**row,
           'factSource': row.get('factSource') or {'kind': 'agent', 'ref': row.get('provenance', {}).get('sourceId') or 'legacy scoped memory'},
           'observedAt': row.get('observedAt') or row.get('updatedAt') or row.get('createdAt') or 'unknown',
           'freshnessRule': rule_of(row),
           'verification': row.get('verification', 'unverified')}
    state = freshness(row)
    if legacy and state not in {'stale', 'expired'}:
        state = 'historical'
    if state == 'verify-source':
        try:
            checked = bind(context, row)
            state = 'current' if checked['verification'] == 'verified' else 'unverified'
        except ValueError:
            state = 'stale'
    if not row['freshnessRule']:  # it does not age: an agent sends back the fields it read, and an empty limit is none
        del row['freshnessRule']
    return {**row, 'freshness': state,
            'freshnessNote': 'source=' + json.dumps(row.get('factSource', {}), sort_keys=True)
                             + '; rule=' + json.dumps(row.get('freshnessRule', {}), sort_keys=True)}


def needs_checking(row):
    """Whether a stored fact is past its time, as the Memory panel says it."""
    return row.get('kind') == 'fact' and freshness({**row, 'freshnessRule': rule_of(row), 'expiresAt': None,
        'observedAt': row.get('observedAt') or row.get('updatedAt') or row.get('createdAt')}) == 'stale'


def _agent_source(row):
    """The one agent or service an unverified statement came from; '' when it is verified or names no particular one."""
    source = row.get('factSource') or row.get('source') or {}
    if row.get('verification') == 'verified' or source.get('kind') != 'agent' or source.get('ref') == UNNAMED_WRITER:
        return ''
    return str(source.get('ref') or '')


def reconcile(previous, candidate):
    """Resolve exact-key contradictions; a tie or an unverified assertion cannot win."""
    same = previous.get('content') == candidate['content']
    observed = datetime.fromisoformat(candidate['observedAt'].replace('Z', '+00:00'))
    prior = datetime.fromisoformat(previous.get('observedAt', previous['updatedAt']).replace('Z', '+00:00'))
    wins = candidate['verification'] == 'verified' and (previous.get('verification') != 'verified' or observed > prior)
    conflict = {'content': previous.get('content') if wins else candidate['content'],
                'source': previous.get('factSource') if wins else candidate['factSource'],
                'observedAt': previous.get('observedAt') if wins else candidate['observedAt'],
                'verification': previous.get('verification', 'unverified') if wins else candidate['verification'],
                'exportPolicy': previous.get('exportPolicy', 'local') if wins else candidate['exportPolicy'],
                'resolution': 'newer-verified-wins' if wins else 'unresolved'}
    ran = ((previous if wins else candidate).get('provenance') or {}).get('places')
    if ran is not None:
        conflict['places'] = ran  # whose models may read these words (chat_reading)
    conflicts = list(previous.get('conflicts', []))
    # An agent's record that the same source states anew (Night Shift's recap after one more task) is that source's
    # update, not a disagreement with itself. A verified fact, and one from any other source, still stands.
    source = _agent_source(candidate)
    if source and source == _agent_source(previous) and observed > prior:
        return {**candidate, 'conflicts': [row for row in conflicts if _agent_source(row) != source]}
    if not same:
        if wins:
            conflicts = [{**c, 'resolution': 'newer-verified-wins'} for c in conflicts]
        conflicts.append(conflict)
    current = candidate if wins or same and previous.get('verification') != 'verified' else previous
    return {**current, 'conflicts': conflicts[-8:]}
