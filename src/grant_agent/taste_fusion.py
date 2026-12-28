"""Sol concept/draft/final crops, Luna reading/repairs, one measured arm budget."""
from pathlib import Path
import json
from .taste_model import invoke, object_schema
from .taste_gate import save, digest


def read_brief(task, brief, manual, folder, budget):
    from .taste_context import compact_manual
    schema = object_schema({'notes': {'type': 'string'}, 'research': {'type': 'array', 'items': object_schema({
        'name': {'type': 'string'}, 'used': {'type': 'boolean'}, 'source': {'type': 'string'},
        'sourceKind': {'type': 'string'}, 'why': {'type': 'string'}})}})
    prompt = ('Read the brief and executable rules. Return a concise implementation briefing, not HTML. '
              'For a landing page research is empty. For rare UI search primary HCI sources once: '
              'choose 6 uncommon mechanisms that can really work with pointer, keyboard and touch, plus 6 alternatives. '
              'Return exact paper titles, authors, venue, year, defining mechanism and verified URLs in why. '
              'Keep the subject distinct from fungi. This is the only search in the fusion arm.\n' +
              compact_manual(manual, rare=task == 'T2') + '\nTASK:\n' + brief)
    response, usage = invoke(prompt, folder / 'reading', schema, model='gpt-6-luna', search=task == 'T2',
                             effort='low', bounded=True, budget=budget)
    return response


def rollback_if_worse(host, current, row, folder):
    """Legacy name: retain the comparison and best pointer, never a taste rollback."""
    from .taste_judge_pair import judge
    rounds = host.taste.rounds[str(current.resolve())]
    previous = rounds[-2] if len(rounds) > 1 else None
    verdict = judge(previous.get('version', {}), row.get('version', {}),
                    {'kind': 'interface', 'judgementPoint': False}, root=host.taste.root) if previous else {
                        'better': 'unsure', 'why': 'No earlier version exists.'}
    save(folder / 'accepted.json', {'round': row['round'], 'comparison': verdict, 'sha256': row['sha256']})
    row['comparison'] = verdict
    return row


def final_pass(host, current, folder, brief):
    """Compatibility entry point; compare existing versions instead of grading."""
    from .taste_judge_pair import judge
    rounds = host.taste.rounds[str(current.resolve())]
    if len(rounds) < 2:
        return {'better': 'unsure', 'why': 'No earlier version exists.'}
    return judge(rounds[-2].get('version', {}), rounds[-1].get('version', {}),
                 {'kind': 'interface', 'outcome': brief}, root=host.taste.root)
