"""Conservative replay of the chat and usage records Neyvia already keeps.

This module never calls usage_report.report/billing_context: those inspect sign-in
files. Only transcript/receipt readers and the public, nonsecret price table are used.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import statistics

from . import date_key
from ..connected_sessions.runs import RunStore
from ..learn_after_run import chat_from_runs
from ..memory_capture import _person_text
from ..project_brief import quote_found
from .. import learned_rules
from ..state_recovery import database_address
from ..task_feedback import FeedbackStore

# Whole-message accepts avoid counting “yes, but...” or permission to start as success.
ACCEPT = re.compile(r"(?i)^(?:yes[, !]+)?(?:perfect|looks good|that works|that's it|that is it|accepted|good,? thanks|great,? thanks|c'est bon|parfait|ça marche)[.!\s]*$")
CORRECTION = re.compile(r"(?i)^(?:no\b|non\b|wrong\b|that's wrong\b|that is wrong\b|not what I (?:asked|wanted)\b|you (?:forgot|missed|misunderstood)\b|this (?:isn't|is not|doesn't|does not)\b|it (?:still|doesn't work|does not work)\b)")


@contextmanager
def readonly(path):
    db = sqlite3.connect(database_address(Path(path).resolve()), uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


class RecordedRuns(RunStore):
    """Reuse session_runs without RunStore's retention/schema/recovery writes."""
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        return readonly(self.path)


class RecordedFeedback(FeedbackStore):
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        return readonly(self.path)


def sessions(state_root):
    root = Path(state_root)
    path = root / '.agent_control/connected_chats.sqlite3'
    if path.exists():
        store = RecordedRuns(path)
        with readonly(path) as db:
            keys = [row[0] for row in db.execute('SELECT DISTINCT session_key FROM connected_session_runs ORDER BY session_key')]
        for key in keys:
            yield key, store.session_runs(key)


def receipt_cost(run, prices):
    """API-equivalent USD range, never claimed to be a subscription bill."""
    from ..usage_report import native_request_rows, price_request
    usage = run.get('usage')
    rows = native_request_rows(run.get('startedAt'), run.get('app'), run.get('model'), usage)
    if not rows:
        return None
    low = high = 0.0
    reasons = set()
    for row in rows:
        # Per-request ledgers preserve model switches; summed receipts keep range pricing.
        requests = usage.get('requestUsage') if isinstance(usage, dict) else None
        single = bool(isinstance(requests, list) and len(rows) == len(requests)) or row[6] == 1
        model = str(row[2]).split('|')[-1]
        write = usage.get('cacheCreationInputTokens', 0)
        if write and len(rows) > 1:
            return None  # aggregated cache writes cannot be allocated across requests
        priced = price_request(model, row[3], row[4], row[5], write, 0, prices, stamp=row[7], single=single)
        if priced is None or priced.get('unpriced'):
            return None
        low += priced['total']
        high += priced['high']
        reasons.update(priced['reasons'])
    checks = run.get('checkerReceipts', (run.get('turnLoop') or {}).get('checks', []))
    for check in checks:
        checker_usage = check.get('usage')
        if not isinstance(checker_usage, dict):
            return None
        if check.get('provider') == 'claude':
            # Reuse the existing Claude normalization: checker receipts retain uncached input separately.
            from ..model_usage import claude_receipt
            checker_usage = claude_receipt({'input_tokens': checker_usage.get('inputTokens'),
                'output_tokens': checker_usage.get('outputTokens'),
                'cache_read_input_tokens': checker_usage.get('cacheReadTokens'),
                'cache_creation_input_tokens': checker_usage.get('cacheWriteTokens')})
            if checker_usage is None:
                return None
        child = receipt_cost({'startedAt': run.get('startedAt'), 'model': check.get('model'),
                              'app': check.get('provider'), 'usage': checker_usage}, prices)
        if child is None:
            return None
        low += child['low']
        high += child['high']
        reasons.update(child['reasons'])
    return {'low': low, 'high': high, 'basis': 'API-equivalent USD, not a reported bill', 'reasons': sorted(reasons)}


def run_minutes(run):
    # The broker's terminal _set_state stamps updatedAt at completion (active turns are excluded).
    duration = run.get('durationMs')
    if type(duration) in (int, float) and duration >= 0:
        return duration / 60000
    start, end = date_key(run.get('startedAt')), date_key(run.get('finishedAt') or run.get('endedAt') or (run.get('updatedAt') if run.get('state') in {'completed', 'failed', 'cancelled', 'interrupted'} else None))
    return (end - start) / 60 if start is not None and end is not None and end >= start else None


def measure(state_root=None):
    root = Path(state_root or os.environ.get('NEYVIA_UI_STATE_ROOT') or Path(__file__).resolve().parents[3])
    feedback_path = root / '.neyvia/task-feedback.sqlite3'
    feedback = RecordedFeedback(feedback_path) if feedback_path.exists() else None
    correction_sources = []
    for rule in learned_rules.load(root)['rules']:
        if rule.get('kind') == 'correction':
            correction_sources.extend(rule.get('sources', []))
            for revision in rule.get('revisions', []):
                correction_sources.extend(revision.get('sources', []))
    from ..usage_report import _prices
    prices = _prices()
    accepted, failures = [], []
    session_count = run_count = unknown_messages = 0
    for key, runs in sessions(root):
        session_count += 1
        run_count += len(runs)
        # Same cleaner/person provenance filter as existing capture; never mine an agent task as Paul's words.
        human_runs = [r for r in runs if _person_text(r)]
        chat = chat_from_runs(key, human_runs)
        pending, corrections, previous = [], set(), None
        for run, turn in zip(human_runs, chat['turns']):
            text = turn['text'].strip()
            explicit = ACCEPT.fullmatch(text) is not None
            corrected = CORRECTION.match(text) is not None or any(
                str(source.get('chat')) in {key, str(run.get('sessionId'))} and
                source.get('at') == turn['at'] and quote_found(source.get('quote', ''), text)
                for source in correction_sources if source.get('quote'))
            if previous and previous.get('state') == 'completed' and explicit and pending:
                accepted.append(_piece(key, pending, corrections, turn['at'], 'whole-message acceptance', prices))
                pending, corrections, previous = [], set(), None
                continue  # the acknowledgement's model response is not another piece of work
            if pending and not corrected:
                # Unknown follow-up may start another task. Never silently join unrelated work.
                unknown_messages += 1
                pending, corrections = [], set()
            if corrected and pending and previous and previous.get('state') == 'completed':
                if 'feedback:' + str(previous.get('runId')) not in corrections:
                    corrections.add(str(run.get('runId') or turn['at']))
            pending.append(run)
            saved = feedback.get(run['runId']) if feedback and run.get('runId') else None
            if saved and saved.get('verdict') == 'good' and run.get('state') == 'completed':
                accepted.append(_piece(key, pending, corrections, saved['at'], 'owner feedback good', prices))
                pending, corrections, previous = [], set(), None
            else:
                # One saved rejection on an existing result is a correction round too.
                if saved and saved.get('verdict') in {'wrong', 'not_quite'}:
                    corrections.add('feedback:' + run['runId'])
                previous = run
    n = len(accepted)
    rounds = [r['corrections'] for r in accepted]
    timed = [r['minutes'] for r in accepted if r['minutes'] is not None]
    priced = [r['money'] for r in accepted if r['money'] is not None]
    if n and len(timed) != n:
        failures.append(f'Timing is missing for {n - len(timed)} of {n} accepted pieces; no time total claimed.')
    if n and len(priced) != n:
        failures.append(f'Usage or prices are incomplete for {n - len(priced)} of {n} accepted pieces; no money total claimed.')
    if not n:
        failures.append('No explicit accepted result in the available connected chat run records.')
    return {'source': str(root.resolve() / '.agent_control/connected_chats.sqlite3'), 'sessions': session_count, 'runs': run_count, 'accepted': n, 'excludedAmbiguousBoundaries': unknown_messages,
        'rounds': {'median corrections': statistics.median(rounds), 'accepted without corrections': sum(x == 0 for x in rounds) / n} if n else None,
        'cost': {'minutes per accepted result': sum(timed) / n if len(timed) == n and n else None,
                 'API-equivalent USD per accepted result': {
                     'low': sum(r['low'] for r in priced) / n, 'high': sum(r['high'] for r in priced) / n,
                     'basis': 'list-price equivalent; subscription billing is unknown'} if len(priced) == n and n else None,
                 'timed results': len(timed), 'priced results': len(priced), 'bare comparison': None} if n else None,
        'pieces': accepted, 'failures': failures,
        'evidence_status': ('read-only connected session runs, owner feedback and quote-backed learned corrections; conservative whole-message accepts' if session_count else 'repository/runtime inventory: no connected chat session records present; no accepted results or usage/timing joins available') + '; no provider calls; no sign-in files'}


def _piece(session, runs, corrections, at, basis, prices):
    times = [run_minutes(r) for r in runs]
    costs = [receipt_cost(r, prices) for r in runs]
    return {'session': session, 'runIds': [r.get('runId') for r in runs], 'acceptedAt': at,
            'acceptanceBasis': basis, 'corrections': len(corrections),
            'minutes': sum(times) if all(t is not None for t in times) else None,
            'money': {'low': sum(c['low'] for c in costs), 'high': sum(c['high'] for c in costs)} if all(c is not None for c in costs) else None}


def ledger_rows(report, at=None):
    at = at or datetime.now(timezone.utc).isoformat()
    tag = datetime.fromisoformat(at.replace('Z', '+00:00')).strftime('%Y%m%d')
    import hashlib
    suffix = hashlib.sha256(json.dumps([at, report], sort_keys=True).encode()).hexdigest()[:10]
    rows = []
    for metric, value in [('intent-rounds-to-yes', report['rounds']), ('cost-per-yes', report['cost'])]:
        rows.append({'schema': 'neyvia.efficiency-result.v1', 'id': f'{metric}-{tag}-recorded-chats-{suffix}',
            'metricId': metric, 'date': at, 'study': 'T1 conservative replay of recorded accepted work',
            'evidence_status': report['evidence_status'], 'method': 'efficiency.scoreboard: explicit acceptance; one correction per person turn; ambiguous new requests split work; all accepted pieces must have cost coverage',
            'sample_size': report['accepted'], 'tasks': {'sessions': report['sessions'], 'runs': report['runs'], 'independent_unit': 'accepted piece of work'},
            'metrics': [{'name': metric, 'value': value, 'unit': 'corrections and first-time share' if metric == 'intent-rounds-to-yes' else 'minutes and API-equivalent USD'}],
            'cost': {'modelCalls': 0, 'money': 0}, 'failures': report['failures'],
            'limitations': ['Only explicit accepts and documented correction phrases or saved quotes are counted; this is a conservative subset, not a population rate.',
                            'Recorded run history has retention limits; missing costs stay unknown.',
                            'No bare-model accepted results recorded here.'],
            'coverage': {k: report[k] for k in ('sessions', 'runs', 'accepted', 'excludedAmbiguousBoundaries')}})
    return rows
