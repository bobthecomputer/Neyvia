"""Shared eyes/ears harness. No inference or model dependencies.

Folder convention: clean/* and planted/<fault kind>/*, or <fault kind>/*.
Each file is one independent sample. checker(Path) returns findings (or {'findings': []}).
Only unsilenced findings of kind broken count; their check must name the planted kind.
Exceptions propagate: a crashed checker cannot earn a miss or a clean pass.
"""
from pathlib import Path


def run_planted(checker, samples_dir):
    root = Path(samples_dir)
    if not root.is_dir():
        raise ValueError('samples_dir must be a folder')
    result = {'kinds': {}, 'clean': 0, 'falseAlarms': 0}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        groups = sorted(folder.iterdir()) if folder.name == 'planted' else [folder]
        for group in groups:
            if not group.is_dir():
                raise ValueError('planted samples must be grouped by fault kind')
            for sample in sorted(group.rglob('*')):
                if not sample.is_file() or sample.name.startswith('.'):
                    continue
                answer = checker(sample)
                findings = answer.get('findings') if isinstance(answer, dict) else answer
                if not isinstance(findings, list) or any(not isinstance(f, dict) or f.get('kind') not in {'broken', 'unusual'} for f in findings):
                    raise ValueError('checker must return findings with kind broken or unusual')
                broken = [f for f in findings if f['kind'] == 'broken' and not f.get('silenced')]
                if folder.name == 'clean':
                    result['clean'] += 1
                    result['falseAlarms'] += bool(broken)
                else:
                    counts = result['kinds'].setdefault(group.name, {'planted': 0, 'caught': 0})
                    counts['planted'] += 1
                    counts['caught'] += any(f.get('check') == group.name for f in broken)
    if not result['clean'] and not result['kinds']:
        raise ValueError('no samples found')
    return result
