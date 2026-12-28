"""Generate the generic manual projection; private evidence IDs remain solely in the profile."""
from __future__ import annotations

import json
from pathlib import Path

from .store import Store


def write(root):
    from ..cl.manuals import manual_to_cl
    from .contracts import self_check
    root = Path(root)
    result = self_check()
    tool = 'neyvia.second-look.contracts'
    shape = {'type': 'object', 'properties': {'passed': {'type': 'boolean'}, 'count': {'type': 'integer'}, 'contracts': {'type': 'object'}}, 'required': ['passed', 'count', 'contracts']}
    chapter = {'title': 'Before the reply: evidence, one repair, and learning from real corrections',
               'state': {'mechanism': {'tool': tool, 'args': {}, 'inputs': {'type': 'object', 'properties': {}}, 'shape': shape}},
               'actions': {'inspect': {'tool': tool, 'schema': tool, 'returns': shape,
                                       'pre': 'Local disposable state; no model or transcript reads', 'effect': 'Execute the mechanism invariants', 'reversible': True}},
               'checks': {key: {'tool': tool, 'args': {}, 'expect': {'path': 'contracts.'+key, 'op': 'eq', 'value': True}} for key in result['contracts']},
               'procedures': {'self-check': {'goal': 'Require every Second look invariant', 'inputs': {'type': 'object', 'properties': {}},
                                            'steps': [{'action': 'inspect', 'args': {}, 'save': 'verified', 'check': 'broker_one_round_guard'}]}},
               'judge': {}, 'pitfalls': [
                   {'failure': 'A model predicts an objection without a concrete conversation quote', 'recovery': 'Discard it; no evidence means no objection.'},
                   {'failure': 'A successful command is used to claim unrelated work is live', 'recovery': 'Require a relevant tool ID, actual successful output and its digest; otherwise flag the claim.'},
                   {'failure': 'A model prediction is stored as a confirmed lesson', 'recovery': 'Only an actual human correction or explicit feedback memory can contribute evidence.'}],
               'frontier': ['The checker is fallible; the one repair round is not a guarantee of completion.',
                            'No correction is only an acceptance proxy. Intervened outcomes cannot identify false alarms.',
                            'Historical text-only revisions cannot establish that missing work was executed.'],
               'guidance': ['Gate only final claims, questions, plans/recommendations and multi-part answers; trivial replies pass without a model call.',
                            'Run the unfinished-work coach before Second look. Continue the same session at most once for Second look.',
                            'Use actual turn tool calls and outputs for receipts. An edit proves an edit; it cannot prove working or live behavior.',
                            'Predict the likely next human message from confirmed local corrections; require exact conversation evidence and a known pattern.',
                            'Never optimize for flattery, extra length or agreement. Preserve named tools, models, scope and authority.',
                            'Grade predictions against the next real human message. Log hits, misses, false alarms and uncertain/intervened outcomes separately.',
                            'Adjust the confidence threshold only after at least twenty eligible grades and five observable alarms.',
                            'Private quotes, transcript IDs, timestamps, drafts and ledger stay in ignored .neyvia/second-look. The manual carries generic rules and counts only.']}
    patterns = Store(root).patterns()
    from .engine import KINDS
    chapter['guidance'] += [(p.get('genericRule') or KINDS[p['id']]) + ' Confirmed examples: ' + str(p['count']) + '.' for p in patterns]
    manual = {'schema': 'neyvia.manual.v1', 'id': 'second-look', 'kind': 'workflow', 'schemas': {tool: {'type': 'object', 'properties': {}, 'additionalProperties': False}},
              'chapters': {'review': chapter}, 'proofs': {'area': 'second-look', 'contracts': [
                  {'id': 'second-look.'+key.replace('_', '-'), 'phase': 'invariant', 'claim': key.replace('_', ' '),
                   'checkedAt': ['grant_agent.second_look.contracts.self_check'], 'impact': ['reply fidelity', 'bounded review']} for key in result['contracts']]}}
    source = manual_to_cl(manual, {tool: {'mutability_class': 'read'}})
    (root/'manuals/cl/second-look.cl').write_text(source, encoding='utf-8', newline='\n')
    # Add only this entry, preserving simultaneous index edits and original formatting/line endings.
    path = root/'config/neyvia_manuals.json'
    raw = path.read_bytes()
    data = json.loads(raw)
    if not any(row['id'] == 'second-look' for row in data['manuals']):
        text = raw.decode('utf-8')
        nl = '\r\n' if b'\r\n' in raw else '\n'
        marker = '"manuals": ['
        assert text.count(marker) == 1
        entry = json.dumps({'id': 'second-look', 'path': 'manuals/second-look.manual.json', 'clSource': 'manuals/cl/second-look.cl',
                            'description': 'Grounded objection prediction, turn receipts, one repair round and private outcome calibration'})
        path.write_bytes(text.replace(marker, marker+nl+'    '+entry+',').encode('utf-8'))
    return {'patterns': len(patterns), 'contracts': result['count'], 'source': 'manuals/cl/second-look.cl'}
