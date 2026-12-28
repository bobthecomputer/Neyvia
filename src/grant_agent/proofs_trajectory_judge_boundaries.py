"""Authored CL failure contracts. These never invoke a model or claim an agent succeeded."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = {
    'judge.boundary.contest-atomic': 'Independent ledger connections admit at most two concurrent contest rounds and retain the bound after reopening.',
    'judge.boundary.deadline-durable': 'A genuinely blocked reader returns an unavailable receipt within the hard time bound and persists it.',
    'judge.boundary.reader-retired': 'The owned blocked reader is released and its actual thread retires cleanly.',
    'judge.boundary.citations-dropped': 'Code drops a finding with a forged step citation while retaining a valid finding.',
    'judge.boundary.invalid-findings-refused': 'A verdict with no valid citations or proving action is refused.',
    'judge.boundary.budget-once': 'Atomic reservations refuse excess calls and mark exhaustion only once.',
    'judge.boundary.budget-durable': 'Exhaustion and call accounting survive reopening the store.',
    'judge.boundary.budget-pre-read': 'An exhausted checkpoint returns before reading a broker, transcript or provider.',
    'judge.boundary.observer-stops': 'The side observer stops scheduling an exhausted run.',
    'judge.boundary.contest-refusal-durable': 'A free-text contest without step IDs is refused and retained durably.',
    'judge.boundary.progress-unproven-refused': 'Active side progress without a completion assertion cannot produce an unproven steer.',
    'judge.boundary.completion-unproven-preserved': 'Explicit checkpoints, terminal side checks and actual completion assertions retain unproven admission.',
    'judge.boundary.observed-deviation-preserved': 'The progress guard preserves drifting and wrong admission for observed deviations.',
    'judge.boundary.contest-supersedes-pending': 'A contest supersedes obsolete pending advice while preserving delivered history and unrelated findings.',
}


def _deadline_contract(folder):
    from .trajectory_judge import HARD_CAP_SECONDS, JudgeService
    release = threading.Event()
    entered = threading.Event()
    owned = {}

    class BlockedRead(JudgeService):
        def _resolve(self, run_id, session_id):
            owned['thread'] = threading.current_thread()
            owned['nativeThreadId'] = threading.get_native_id()
            entered.set()
            release.wait()
            raise TimeoutError('synthetic failure contract: blocked reader released')

    service = BlockedRead(folder)
    started = time.monotonic()
    result, persisted = {}, None
    try:
        # This uses the real production deadline. No constant is shortened and no successful model is supplied.
        result = service.checkpoint(session_id='external:neyvia:contract:blocked-reader',
                                    claim='Synthetic failure contract; no model verdict is expected.')
        elapsed = time.monotonic() - started
        persisted = service.store.entry(result['id'])
        bounded = (entered.is_set() and elapsed <= HARD_CAP_SECONDS + .5 and result.get('verdict') is None
                   and persisted is not None and persisted.get('phase') == 'unavailable'
                   and 'hard time cap' in str(persisted.get('unavailableReason') or ''))
    finally:
        # Release precisely the reader owned by this fixture. Never stop another worker by thread/process name.
        release.set()
        reader = owned.get('thread')
        if reader is not None:
            reader.join(timeout=2)
        retired = reader is not None and not reader.is_alive()
    return {'judge.boundary.deadline-durable': bounded, 'judge.boundary.reader-retired': retired}, {
        'elapsedMs': round(elapsed * 1000), 'configuredHardCapSeconds': HARD_CAP_SECONDS,
        'receiptId': result.get('id'), 'persistedAtDeadline': persisted is not None,
        'returnedUnavailableReason': result.get('unavailableReason'),
        'persistedUnavailableReasonAtDeadline': (persisted or {}).get('unavailableReason'),
        'hostPid': os.getpid(), 'ownedNativeThreadId': owned.get('nativeThreadId'), 'readerRetired': retired,
        'newProcessPids': []}


def _citation_contracts():
    from .trajectory_judge import validate_answer
    valid = {'message': 'Synthetic citation-validator input.', 'stepIds': ['step-recorded'],
             'nextAction': 'Run the actual check.'}
    forged = {**valid, 'stepIds': ['step-forged-by-caller']}
    _, retained, dropped = validate_answer({'verdict': 'wrong', 'findings': [valid, forged]}, {'step-recorded'})
    refused = 0
    for row in (forged, {**valid, 'nextAction': ''}):
        try:
            validate_answer({'verdict': 'wrong', 'findings': [row]}, {'step-recorded'})
        except ValueError:
            refused += 1
    return {'judge.boundary.citations-dropped': retained == [valid] and dropped == 1,
            'judge.boundary.invalid-findings-refused': refused == 2}, {'droppedFindings': dropped,
                                                                      'refusedInvalidAnswers': refused}


def _budget_contracts(folder):
    from .trajectory_judge import DEFAULTS, JudgeService
    from .trajectory_judge.store import Store
    session, run_id = 'external:neyvia:contract:budget', 'synthetic-budget-boundary'
    touched = []

    class Exhausted(JudgeService):
        def settings(self, session_id=''):
            return {**DEFAULTS, 'maxCalls': 1, 'maxCostUsd': .01}

        def _resolve(self, selected_run, selected_session):
            return {'runId': run_id, 'sessionId': session, 'state': 'running'}

        def _broker(self):
            touched.append('broker')
            raise AssertionError('An exhausted judge must not read a broker, transcript or provider.')

    service = Exhausted(folder)
    first, _ = service.store.reserve(run_id, session, service.settings())
    second, first_notice = service.store.reserve(run_id, session, service.settings())
    third, repeated_notice = service.store.reserve(run_id, session, service.settings())
    result = service.checkpoint(session_id=session, claim='Synthetic exhausted-budget contract.')
    run = SimpleNamespace(data={'runId': run_id, 'sessionId': session})
    service.observe(run, terminal=True)
    refused = service.contest(session_id=session, verdict_id='no-verdict-needed', step_ids=None)
    persisted_refusal = service.store.entry(refused['id'])
    reopened = Store(folder).budget(run_id)
    checks = {
        'judge.boundary.budget-once': first == .01 and second is None and first_notice and third is None and not repeated_notice,
        'judge.boundary.budget-durable': reopened['calls'] == 1 and reopened['exhausted'],
        'judge.boundary.budget-pre-read': result.get('mode') == 'budget' and not touched,
        'judge.boundary.observer-stops': bool(getattr(run, '_judge_exhausted', False)) and not service._side_pending,
        'judge.boundary.contest-refusal-durable': bool(refused.get('code') == 'step_ids_required' and
                                                      persisted_refusal and persisted_refusal.get('refusalReason')),
    }
    return checks, {'syntheticReservedAllowanceUsd': first, 'budgetAfterReopen': reopened,
                    'exhaustionNoticeRepeated': bool(repeated_notice), 'brokerReads': len(touched),
                    'budgetReceiptId': result.get('id'), 'refusalReceiptId': refused.get('id')}


def _admission_contracts():
    from .trajectory_judge.admission import claim_type, validate_admission
    progress = 'I will read the remaining files next.'
    rejected = False
    try:
        validate_admission(mode='side', run_phase='running', claim=progress, verdict='unproven')
    except ValueError:
        rejected = True
    completion_cases = (('checkpoint', 'running', progress), ('side', 'completed', progress),
                        ('side', 'running', 'The build passes.'))
    preserved = True
    for mode, phase, text in completion_cases:
        try:
            validate_admission(mode=mode, run_phase=phase, claim=text, verdict='unproven')
        except ValueError:
            preserved = False
    deviations = True
    for verdict in ('drifting', 'wrong'):
        try:
            validate_admission(mode='side', run_phase='running', claim=progress, verdict=verdict)
        except ValueError:
            deviations = False
    return {'judge.boundary.progress-unproven-refused': rejected and claim_type(progress) == 'no_completion_assertion',
            'judge.boundary.completion-unproven-preserved': preserved,
            'judge.boundary.observed-deviation-preserved': deviations}, {
                'completionAssertionDetector': 'second_look.receipts.claims', 'syntheticAdmissionInputs': True,
                'progressClaimType': claim_type(progress), 'completedClaimType': claim_type('The build passes.')}


def _supersession_contract(folder):
    from .trajectory_judge import JudgeService
    service = JudgeService(folder)
    session, run_id = 'external:neyvia:contract:supersession', 'synthetic-supersession-bookkeeping'
    service.store.ensure(run_id, session)
    delivered = {'signature': 'already-delivered', 'state': 'delivered', 'deliveredAt': 1}
    base = {'runId': run_id, 'sessionId': session, 'mode': 'side', 'verdict': 'wrong',
            'at': '2000-01-01T00:00:00Z', 'syntheticBoundaryFixture': True}
    service.store.append({**base, 'id': 'source', 'pendingSteers': [dict(delivered), {'signature': 'obsolete', 'state': 'pending'}]})
    service.store.append({**base, 'id': 'earlier-revision', 'contestOf': 'source',
                          'pendingSteers': [{'signature': 'older-revision-advice', 'state': 'pending'}]})
    service.store.append({**base, 'id': 'unrelated', 'pendingSteers': [{'signature': 'still-current', 'state': 'pending'}]})
    # Pure delivery bookkeeping inputs, with no provider or successful model substitute.
    service.delivery.revise({'id': 'replacement', 'mode': 'contest', 'verdict': 'wrong', 'sessionId': session, 'contestOf': 'source'})
    source = service.store.entry('source')['pendingSteers']
    older = service.store.entry('earlier-revision')['pendingSteers'][0]
    unrelated = service.store.entry('unrelated')['pendingSteers'][0]
    history_kept = source[0] == delivered
    replaced = source[1].get('state') == 'superseded' and source[1].get('supersededBy') == 'replacement'
    related_replaced = older.get('state') == 'superseded' and older.get('supersededBy') == 'replacement'
    independent_kept = unrelated['state'] == 'pending' and session in service.delivery._pending
    service.delivery.revise({'id': 'replacement-2', 'mode': 'contest', 'verdict': 'wrong', 'sessionId': session, 'contestOf': 'unrelated'})
    membership_cleared = session not in service.delivery._pending
    return {'judge.boundary.contest-supersedes-pending': history_kept and replaced and related_replaced and independent_kept and membership_cleared}, {
        'deliveredHistoryPreserved': history_kept, 'originalPendingSuperseded': replaced,
        'relatedPendingSuperseded': related_replaced, 'unrelatedPendingPreserved': independent_kept,
        'pendingMembershipRefreshed': membership_cleared, 'syntheticDeliveryBookkeepingOnly': True}


def _atomic_contest_contract(folder):
    from .trajectory_judge.store import Store
    stores = [Store(folder) for _ in range(3)]
    run_id, session = 'synthetic-atomic-contest', 'external:neyvia:contract:atomic-contest'
    stores[0].ensure(run_id, session)
    entries = [{'id': 'request-' + str(i), 'runId': run_id, 'sessionId': session, 'mode': 'contest',
                'phase': 'requested', 'at': '2000-01-01T00:00:00Z', 'verdict': None,
                'syntheticBoundaryFixture': True} for i in range(3)]
    for store, entry in zip(stores, entries):
        store.append(entry)
    barrier = threading.Barrier(3)
    results, errors = [], []
    def reserve(store, entry):
        try:
            barrier.wait(timeout=2)
            results.append(store.reserve_contest(entry, 'same-original-verdict'))
        except Exception as exc:
            errors.append(type(exc).__name__)
    threads = [threading.Thread(target=reserve, args=pair, daemon=True) for pair in zip(stores, entries)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)
    admitted = sorted(value for value in results if value is not None)
    durable = Store(folder).rounds('same-original-verdict')
    retired = all(not thread.is_alive() for thread in threads)
    passed = admitted == [1, 2] and results.count(None) == 1 and durable == 2 and retired and not errors
    return {'judge.boundary.contest-atomic': passed}, {
        'concurrentRequests': 3, 'independentConnections': 3, 'admittedRounds': admitted,
        'refusedRequests': results.count(None), 'roundsAfterReopen': durable,
        'ownedThreadsRetired': retired, 'errors': errors, 'syntheticReservationsOnly': True}


def failure_contracts(root):
    """Exercise real failure boundaries in a uniquely scoped fixture, retaining its receipts for inspection."""
    root = Path(root).resolve()
    folder = root / '.neyvia' / 'judge' / 'contracts' / uuid.uuid4().hex
    if not folder.resolve().is_relative_to(root):
        raise ValueError('Judge contract state must remain inside its explicitly selected root.')
    folder.mkdir(parents=True, exist_ok=False)
    checks = dict.fromkeys(CONTRACTS, False)
    details, errors = {}, []
    started = time.monotonic()
    for name, exercise, target in (('deadline', _deadline_contract, folder / 'deadline'),
                                   ('citations', _citation_contracts, None),
                                   ('admission', _admission_contracts, None),
                                   ('supersession', _supersession_contract, folder / 'supersession'),
                                   ('budget', _budget_contracts, folder / 'budget'),
                                   ('atomicContest', _atomic_contest_contract, folder / 'atomic-contest')):
        try:
            observed, detail = exercise(target) if target is not None else exercise()
            checks.update(observed)
            details[name] = detail
        except Exception as exc:
            errors.append({'exercise': name, 'error': type(exc).__name__ + ': ' + str(exc)[:300]})
    result = {'passed': all(checks.values()), 'checks': checks,
              'coverage': 'synthetic failure contracts; no real model success claimed',
              'elapsedMs': round((time.monotonic() - started) * 1000), 'hostPid': os.getpid(), 'observedAt': time.time(),
              'newProcessPids': [], 'details': details, 'errors': errors, 'fixtureRoot': str(folder),
              'receiptPath': str(folder / 'receipt.json')}
    (folder / 'receipt.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    latest = folder.parent / 'latest.json'
    temporary = latest.with_suffix('.' + folder.name + '.tmp')
    temporary.write_text(json.dumps(result, indent=2), encoding='utf-8')
    temporary.replace(latest)
    return result
