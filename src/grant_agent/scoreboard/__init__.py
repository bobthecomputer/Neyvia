"""Read-only, source-addressed intent scoreboard. No model calls or state writes."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .metrics import METRICS, NOT_MEASURED


def date_key(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return stamp.replace(tzinfo=timezone.utc).timestamp() if stamp.tzinfo is None else stamp.timestamp()
    except (ValueError, TypeError):
        return None


def display(value):
    if value is None:
        return NOT_MEASURED
    if isinstance(value, dict):
        return '; '.join(f'{re.sub(r"(?<!^)(?=[A-Z])", " ", key).lower()}: {format(item * 100, ".1f") + "%" if key == "accepted without corrections" and type(item) in (int, float) else display(item)}' for key, item in value.items())
    if isinstance(value, list):
        return ', '.join(display(item) for item in value)
    return str(value)


def _finite(value):
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    return True


def _label(path, root):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def runtime_metric_paths(state_root):
    """Metric files the intent tasks write under runtime state; missing ones are simply absent."""
    paths = []
    try:
        from ..intent_brief import runtime_root
        paths.append(runtime_root(state_root) / 'intent' / 'metrics.jsonl')
    except Exception:
        pass
    try:
        from ..taste_memory import state_dir
        paths.append(state_dir(state_root) / 'intent' / 'T8.jsonl')
    except Exception:
        pass
    return paths


def aggregate(root, *, runtime=None, extra_paths=()):
    """Every SPEC id, newest observation including missing/failed observations, never backfilled.

    Accept metricId/metric_id, exact id or the SPEC row-id prefix, and metrics[].name.
    Old studies with different outcomes are deliberately not relabelled as new metrics.
    """
    root = Path(root).resolve()
    observations = {key: [] for key in METRICS}
    warnings, seen = [], {}
    paths = [root / 'docs/research/results.jsonl', *sorted((root / 'docs/research/intent').glob('*.jsonl'))]
    # Live rows other tasks publish under runtime state (T3 first-look timings, T8 taste/variety).
    paths += [Path(p) for p in extra_paths]
    for path in paths:
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding='utf-8-sig').splitlines()
        except OSError as exc:
            warnings.append(f'{_label(path, root)}: {type(exc).__name__}')
            continue
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            source = {'path': _label(path, root), 'line': number,
                      'sha256': hashlib.sha256(line.encode()).hexdigest()}
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not _finite(row):
                    raise ValueError('invalid record')
            except ValueError:
                warnings.append(f"{source['path']}:{number}: invalid JSON record")
                continue
            identity = row.get('id')
            digest = source['sha256']
            if identity and identity in seen:
                if seen[identity] != digest:
                    raise ValueError(f'Conflicting research row id: {identity}')
                continue
            if identity:
                seen[identity] = digest
            explicit = row.get('metricId') or row.get('metric_id')
            matches = [key for key in METRICS if explicit == key or identity == key
                       or str(identity or '').startswith(key + '-')]
            entries = row.get('metrics', [])
            if not isinstance(entries, list):
                entries = []
            matches += [m['name'] for m in entries if isinstance(m, dict) and m.get('name') in METRICS]
            for key in dict.fromkeys(matches):
                metric = next((m for m in entries if isinstance(m, dict) and m.get('name') == key), {})
                raw_date = row.get('date') or row.get('at') or row.get('measuredAt') or row.get('created_at')
                if not raw_date:
                    match = re.search(r'-(\d{8})(?:-|$)', str(identity))
                    if match:
                        raw_date = f'{match[1][:4]}-{match[1][4:6]}-{match[1][6:]}'
                stamp = date_key(raw_date)
                if stamp is None:
                    warnings.append(f"{source['path']}:{number}: {key} has no valid date; not used")
                    continue
                value = metric.get('value', row.get('value'))
                if not metric and 'value' not in row and entries:
                    measured = {m['name']: m['value'] for m in entries if isinstance(m, dict) and isinstance(m.get('name'), str) and 'value' in m}
                    value = measured or None
                evidence = row.get('evidence_status')
                if not evidence:
                    value = None
                n = metric.get('sample_size', row.get('sample_size', row.get('sampleSize')))
                observations[key].append({'value': value, 'date': raw_date, 'sampleSize': n,
                    'evidence_status': evidence or 'missing evidence_status', 'method': row.get('method'),
                    'failures': row.get('failures'), 'cost': row.get('cost'), 'source': {**source, 'id': identity},
                    'unit': metric.get('unit', row.get('unit')), '_stamp': stamp})
    if runtime is not None and runtime['sessions']:
        from .records import ledger_rows
        for row in ledger_rows(runtime):
            key = row['metricId']
            observations[key].append({'value': row['metrics'][0]['value'], 'date': row['date'],
                'sampleSize': row['sample_size'], 'evidence_status': row['evidence_status'],
                'method': row['method'], 'failures': row['failures'], 'cost': row['cost'],
                'source': {'path': runtime['source'], 'id': row['id'],
                           'acceptedRunIds': [piece['runIds'] for piece in runtime['pieces']]},
                'unit': row['metrics'][0]['unit'], '_stamp': date_key(row['date'])})
    result = []
    for key, (question, meaning, preferred) in METRICS.items():
        rows = sorted(observations[key], key=lambda r: (r['_stamp'], r['source']['path'], r['source'].get('line', 0)), reverse=True)
        latest, previous = (rows + [None, None])[:2]
        direction = 'no earlier measurement'
        if latest and latest['value'] is None:
            direction = 'not measured this time'
        elif latest and previous and previous['value'] is not None:
            a, b = latest['value'], previous['value']
            if type(a) in (int, float) and type(b) in (int, float) and latest['unit'] == previous['unit'] and latest['method'] == previous['method']:
                direction = 'unchanged' if a == b else ('better' if ((a > b) == (preferred == 'higher')) else 'worse')
            else:
                direction = 'unchanged' if a == b and latest['method'] == previous['method'] else 'changed; compare details'
        result.append({'metricId': key, 'question': question, 'meaning': meaning,
            'value': latest['value'] if latest else None, 'previousValue': previous['value'] if previous else None,
            'number': (f"{latest['value'] * 100:.1f}%" if type(latest['value']) in (int, float) and latest['unit'] in {'fraction', 'share'} else display(latest['value'])) if latest else NOT_MEASURED, 'direction': direction,
            'date': latest['date'] if latest else None, 'sampleSize': latest['sampleSize'] if latest else None,
            'latest': {k: v for k, v in latest.items() if k != '_stamp'} if latest else None,
            'previous': {k: v for k, v in previous.items() if k != '_stamp'} if previous else None})
    return {'metrics': result, 'warnings': warnings}


def show(root, *, state_root=None):
    runtime = None
    if state_root is not None:
        from .records import measure
        try:
            runtime = measure(state_root)
        except (OSError, ValueError, sqlite3.Error) as exc:
            # A locked/corrupt live store cannot authorize an old value as current.
            runtime = {'sessions': 1, 'accepted': 0, 'runs': 0, 'pieces': [], 'rounds': None, 'cost': None,
                'excludedAmbiguousBoundaries': 0, 'source': str(Path(state_root) / '.agent_control/connected_chats.sqlite3'),
                'evidence_status': 'live chat replay unavailable: ' + type(exc).__name__,
                'failures': ['Live records could not be read; no current value is claimed.']}
    report = aggregate(root, runtime=runtime, extra_paths=runtime_metric_paths(state_root) if state_root is not None else ())
    # SPEC has 13 ids but the requested card has 12 rows: keep both fault metrics in one visible row.
    rows = []
    for metric in report['metrics']:
        if metric['metricId'] == 'ears-planted-recall':
            continue
        row = dict(metric)
        if metric['metricId'] == 'eyes-planted-recall':
            ears = next(m for m in report['metrics'] if m['metricId'] == 'ears-planted-recall')
            row.update(question='How many planted faults do eyes and ears catch?',
                       number=f"Eyes: {metric['number']} / Ears: {ears['number']}",
                       direction=f"Eyes: {metric['direction']} / Ears: {ears['direction']}",
                       date=f"Eyes: {(metric['date'] or '—')[:10]} / Ears: {(ears['date'] or '—')[:10]}",
                       metricIds=[metric['metricId'], ears['metricId']], components=[metric, ears])
        rows.append(row)
    card = {'title': 'Is Neyvia getting better?', 'report': 'scoreboard',
            'id': 'scoreboard-' + hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16],
            'dismissible': True, 'ui': [{'type': 'table', 'columns': ['Question', 'Number', 'Since last time', 'Date'],
                'rows': [[r['question'], r['number'], r['direction'], (r['date'] if r.get('metricIds') else (r['date'] or '—')[:10])] for r in rows]}]}
    lines = ['CL 1', 'L efficiency.scoreboard v1']
    for row in rows:
        lines.append('F ' + json.dumps({k: row[k] for k in ('metricId', 'question', 'number', 'direction', 'date', 'sampleSize', 'meaning')}, ensure_ascii=False))
    checks = {
        'efficiency-scoreboard-' + m['metricId']: {'kind': 'broken', 'passed': (
            m['value'] is None and m['number'] == NOT_MEASURED or
            m['latest'] is not None and bool(m['latest']['source']) and bool(m['date']) and bool(m['latest']['evidence_status']))}
        for m in report['metrics']}
    checks['efficiency-scoreboard-count'] = {'kind': 'broken', 'passed': len(rows) == 12 and len(report['metrics']) == 13}
    return {**report, 'checks': checks, 'rows': rows, 'rowCount': len(rows), 'metricCount': len(METRICS), 'card': card,
            'cl': '\n'.join(lines), 'text': '\n'.join(lines) + '\n\n```neyvia-ui\n' + json.dumps(card, ensure_ascii=False) + '\n```'}


from .planted import run_planted  # fixed shared interface for T5 and T6
