"""Does the installed small LAYA model still answer as released, and does the check notice when it does not?"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import uuid

CONTRACT = 'laya.frozen-cpu-floor'


def self_check(scratch):
    from .contract_gate import wants
    if not wants(CONTRACT):
        return {'ok': False, 'contracts': [], 'cases': []}
    folder = Path(scratch) / uuid.uuid4().hex
    folder.mkdir(parents=True)
    try:
        from .laya_models import small_model
        model = small_model(folder)
        if not model:
            raise ValueError('The small model is not installed')
        file = Path(__file__).resolve().parents[2] / 'tools/laya/bench/floor.py'
        spec = importlib.util.spec_from_file_location('laya_floor', file)
        floor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(floor)
        report = floor.run(model)
        assert report['ok'], json.dumps(report)
        # The check must fail when one released answer differs from what the model says now.
        cases = json.loads(file.with_name('floor.json').read_text(encoding='utf-8'))
        cases['cases'] = cases['cases'][:1]
        released = next(iter(cases['cases'][0]['released'].values()))
        for name in released:
            released[name] = 1 - released[name]
        changed = folder / 'changed.json'
        changed.write_text(json.dumps(cases), encoding='utf-8')
        assert not floor.run(model, changed)['ok']
        observed = {**report, 'noticesAChangedAnswer': True, 'boundary': 'The small model only; no training'}
        case = {'id': CONTRACT, 'contracts': [CONTRACT], 'ok': True, 'observed': observed}
    except Exception as error:
        case = {'id': CONTRACT, 'contracts': [CONTRACT], 'ok': False, 'error': f'{type(error).__name__}: {error}', 'logs': str(folder)}
    return {'ok': case['ok'], 'cases': [case], 'contracts': [CONTRACT] if case['ok'] else []}
