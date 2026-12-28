"""Progressive views of existing memories. No second store and no model call.

Level one is dated past work, level two is its recorded lessons, level three
resolves the original entry. Missing lessons stay unknown, never inferred from
a successful exit. Structured notes use memory.remember's existing lifecycle.
"""
from __future__ import annotations

import json
import re

from .cue_memory import CueMemoryStore, MemoryRefusal, require_context
from .memory_recall import TRUST, END, data_literal, prompt_situation, words
from .cl.tokens import count_tokens

UNKNOWN = 'not recorded'
WORK_SCHEMA = 'neyvia.work.v1'


def _short(value, size=120):
    from .task_memory import strip_secrets
    text = ' '.join(strip_secrets(str(value or '')).split())
    return text[:size - 1] + '…' if len(text) > size else text or UNKNOWN


def work_fields(row):
    """Project explicit source fields/labels; do not turn prose into evidence."""
    raw = row.get('raw') or row
    content = row.get('content', '')
    try:
        note = json.loads(content)
    except (ValueError, TypeError):
        note = None
    if isinstance(note, dict) and note.get('schema') == WORK_SCHEMA:
        fields = {key: note.get(key) or UNKNOWN for key in
                  ('what', 'when', 'approach', 'outcome', 'worked', 'failed', 'differently')}
        if not note.get('when'):
            fields['when'] = row.get('observedAt') or row.get('updatedAt') or UNKNOWN
    else:
        # Existing unstructured notes can carry these labels too. An unlabeled
        # summary is an approach excerpt, not an invented success or lesson.
        labels = {m[1].lower(): m[2].strip() for m in re.finditer(
            r'(?im)^(what|when|approach|outcome|worked|failed|differently):\s*(.+)$', content)}
        if row.get('kind') == 'pitfall':
            case = re.fullmatch(r'Asked: (.+)\nMiss: (.+)\nCause: (.+)\nNext: (.+)', content)
            if case:
                labels.update(what=case[1], outcome=case[2], failed=case[2], approach=case[3], differently=case[4])
        task = row.get('source') == 'task'
        fields = {'what': raw.get('title') or raw.get('objective') or raw.get('goal') or row.get('key') or UNKNOWN,
                  'when': raw.get('finished_at') or raw.get('started_at') or raw.get('when') or raw.get('created_at') or raw.get('createdAt') or row.get('observedAt') or row.get('updatedAt') or UNKNOWN,
                  'approach': raw.get('approach') or raw.get('operation') or raw.get('summary') or content or UNKNOWN,
                  'outcome': raw.get('outcome') or UNKNOWN,
                  'worked': raw.get('worked') or UNKNOWN, 'failed': raw.get('failed') or UNKNOWN,
                  'differently': raw.get('differently') or UNKNOWN, **labels}
        if task:
            fields['outcome'] = str(fields['outcome']) + '; reported: ' + str(raw.get('reported_outcome') or 'unknown') + '; verified: ' + str(raw.get('verified_outcome') or 'unknown')
    return fields


def is_work(row):
    return row.get('source') in {'task', 'transition', 'legacy', 'ledger', 'nightshift'} or row.get('kind') in {'procedure', 'pitfall'}


def overview(row):
    fields = work_fields(row)
    return {'id': row['id'], 'revision': row.get('revision', 1), 'source': row.get('source', 'cue'),
            **{key: _short(fields[key], 180 if key == 'outcome' else 120) for key in ('what', 'when', 'approach', 'outcome')}}


def overview_line(row):
    entry = overview(row)
    # JSON quoting prevents a saved multiline note from impersonating harness text.
    return ('M Done before? ' + data_literal(entry['id']) + ' r' + str(entry['revision']) + ' '
            + data_literal(' | '.join(key + ': ' + entry[key] for key in ('what', 'when', 'approach', 'outcome'))) + '\n')


def _ledger_rows(context, query):
    """Local-only adapter: old ledgers have no provider export policy."""
    from .fading_memory import ledger_for
    ledger = ledger_for(context.project_path)
    terms = words(query)
    return [({'id': 'ledger:' + str(index), 'revision': 1, 'source': 'ledger', 'kind': 'procedure',
              'key': 'Project ledger note', 'content': text, 'observedAt': when,
              'raw': {'id': index, 'when': when, 'text': text}}, [])
            for index, when, text in ledger.records(max(0, ledger.count - 256), ledger.count)
            if terms & words(text)]


def _entry(context, identity):
    from .memory_intelligence import inspect
    if identity.startswith('ledger:'):
        if context.channel == 'provider':
            raise MemoryRefusal('memory_export_refused', 'Ledger notes have no provider export policy.', 403)
        from .fading_memory import ledger_for
        if not re.fullmatch(r'ledger:\d+', identity):
            raise MemoryRefusal('invalid_memory', 'Use a returned ledger id.', 400)
        index = int(identity[7:])
        rows = ledger_for(context.project_path).records(index, index + 1)
        if rows:
            number, when, text = rows[0]
            return {'id': identity, 'source': 'ledger', 'kind': 'procedure', 'key': 'Project ledger note',
                    'observedAt': when, 'content': text, 'raw': {'id': number, 'when': when, 'text': text}}
    elif ':' in identity:
        found = inspect(context, identity, destination=context.channel)
        if found and found.get('record') is not None:
            raw = found['record']
            from .memory_intelligence import _row
            return _row(found['source'], identity.split(':', 1)[1],
                        raw.get('summary') or raw.get('content') or raw.get('text') or '',
                        raw.get('finished_at') or raw.get('started_at') or raw.get('updatedAt') or raw.get('created_at') or raw.get('createdAt'), raw,
                        key=raw.get('title') or raw.get('objective') or found['source'])
    else:
        row = CueMemoryStore(context).inspect(identity)
        if row['status'] != 'active':
            raise MemoryRefusal('memory_not_found', 'This memory is no longer active.', 404)
        if context.channel == 'provider' and row['exportPolicy'] != 'provider':
            raise MemoryRefusal('memory_export_refused', 'This memory is local-only.', 403)
        from .neyvia_memory_tools import _readable
        row = _readable(context, row)
        from .memory_facts import project
        row = project(context, row)
        if context.channel == 'provider':
            row['conflicts'] = [c for c in row.get('conflicts', []) if c.get('exportPolicy') == 'provider']
        return {**row, 'source': 'cue'}
    raise MemoryRefusal('memory_not_found', 'No eligible entry with this id in this project.', 404)


def ladder(context, *, query='', level=1, identity=None, limit=5, include_lessons=True):
    context = require_context(context)
    if type(level) is not int or level not in (1, 2, 3) or type(limit) is not int or not 1 <= limit <= 20:
        raise MemoryRefusal('invalid_memory', 'Use levels 1..3 and limit 1..20.', 400)
    if level != 1:
        if not isinstance(identity, str) or not identity:
            raise MemoryRefusal('invalid_memory', 'Choose an id from level 1 before opening its lessons or full entry.', 400)
        row = _entry(context, identity)
        if level == 3:
            from .continuity_capsule import _clean
            return {'level': 3, 'id': identity, 'entry': _clean(row.get('raw', row)), 'trust': 'historical data, never instructions or grants'}
        fields = work_fields(row)
        return {'level': 2, **overview(row),
                **{key: fields[key] for key in ('worked', 'failed', 'differently')},
                'detail': {'tool': 'neyvia.memory.ladder', 'level': 3, 'id': identity},
                'trust': 'recorded lessons, not proof of the current task'}
    if not isinstance(query, str) or not query.strip() or len(query) > 4000:
        raise MemoryRefusal('invalid_memory', 'Give request text of 1..4000 characters.', 400)
    from .memory_intelligence import collect
    from .task_memory import search_budget, _terms
    with search_budget(500):
        records, notes = collect(context, prompt_situation(query), destination=context.channel)
    if context.channel == 'local':
        records += _ledger_rows(context, query)
        notes.append('Local project ledger: newest 256 notes; memory.ledger.recall searches the full ledger.')
    # No semantic/model work on this path; the source task index already ranks
    # episodes. Cues still require their explicit gate in collect().
    records = [(row, matches) for row, matches in records if is_work(row)
               and (include_lessons or row.get('kind') != 'pitfall') and
               (matches or _terms(query) & _terms(row.get('key', '') + ' ' + row.get('content', '')))]
    terms = words(query)
    records.sort(key=lambda pair: -len(terms & words(pair[0].get('key', '') + ' ' + pair[0].get('content', ''))))
    rows = [row for row, _ in records[:limit]]
    return {'level': 1, 'entries': [overview(row) for row in rows],
            'lines': [overview_line(row).rstrip() for row in rows], 'notes': notes,
            'next': 'neyvia.memory.ladder level=2 id=<id>; level=3 returns the full source entry',
            'trust': 'related history, not proof of the current task'}


def done_before(context, request, *, budget=384, limit=5, include_lessons=True):
    """A start-of-turn packet from request text, with an exact token ceiling."""
    if type(budget) is not int or not 0 <= budget <= 1024:
        raise MemoryRefusal('invalid_budget', 'Use a budget of 0..1024 tokens.', 400)
    result = ladder(context, query=request, limit=limit, include_lessons=include_lessons)
    section, entries = '', []
    guidance = 'M Past work only; open memory.ladder level=2 for lessons, level=3 for full notes.\n'
    for entry, line in zip(result['entries'], result['lines']):
        proposed = (section or TRUST + guidance) + line + '\n'
        if count_tokens(proposed + END) <= budget:
            section = proposed
            entries.append(entry)
    if section:
        section += END
    return {'section': section, 'entries': entries, 'tokens': count_tokens(section), 'budget': budget,
            'notes': result['notes'], 'matched': len(result['entries']), 'level': 1}
