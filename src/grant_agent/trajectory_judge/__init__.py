"""Non-gating trajectory checkpoints and asynchronous side judging for every connected runtime."""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import threading
import time
import uuid
from pathlib import Path

from . import model
from .admission import claim_type, validate_admission
from .store import Store, public
from .trajectory import bounded_steps, build, digest, is_judge_call
from ..connected_sessions.runs import ACTIVE_STATES

log = logging.getLogger('neyvia.judge')
HARD_CAP_SECONDS = 28.0
MODEL_DEADLINE_SECONDS = 25.0  # Leave time for ledger persistence and returning before the hard cap.
# An automatic side check holds nobody up: the agent keeps working and the verdict arrives when it is ready. It
# used to inherit the 25 s meant for a waiting caller, and a cold judge model start alone takes longer than that
# (plan 40 measured 47 s), so on a real PC every automatic check ended "hard time cap reached".
SIDE_DEADLINE_SECONDS = 150.0
SIDE_CAP_SECONDS = 156.0
DEFAULTS = {'enabled': True, 'everySteps': 15, 'minSteps': 6, 'maxCalls': 6, 'maxCostUsd': .60, 'modelApp': 'claude-code'}
COMMANDS = frozenset({'connected_judge_settings_command', 'connected_judge_ledger_command',
                      'connected_judge_checkpoint_command', 'connected_judge_contest_command'})


def validate_answer(answer, step_ids):
    """A model finding is not trusted until all citations and its single proving action are present."""
    verdict = answer.get('verdict')
    if verdict not in model.VERDICTS:
        raise ValueError('judge returned an invalid verdict')
    findings, dropped = [], 0
    for row in (answer.get('findings') or [])[:6]:
        ids = row.get('stepIds') if isinstance(row, dict) else None
        if (not isinstance(ids, list) or not ids or len(ids) > 24 or
            any(not isinstance(step, str) or step not in step_ids for step in ids) or
            not str(row.get('message') or '').strip() or not str(row.get('nextAction') or '').strip()):
            dropped += 1
            continue
        findings.append({'message': row['message'].strip()[:450], 'stepIds': list(dict.fromkeys(ids)),
                         'nextAction': row['nextAction'].strip()[:350]})
    if verdict != 'on_track' and not findings:
        raise ValueError('judge returned no findings with valid host step citations')
    return verdict, findings, dropped


def validate_settings(current, patch):
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS):
        raise ValueError('Unknown judge setting')
    merged = {**DEFAULTS, **current, **patch}
    if type(merged['enabled']) is not bool:
        raise ValueError('Judge enabled must be true or false')
    if merged['modelApp'] not in {'claude-code', 'neyvia'}:
        raise ValueError('Judge modelApp must select the existing claude-code or neyvia cheap model route')
    for key, low, high in (('everySteps', 1, 100), ('minSteps', 1, 100), ('maxCalls', 1, 100)):
        if type(merged[key]) is not int or not low <= merged[key] <= high:
            raise ValueError(key + ' is an integer from ' + str(low) + ' to ' + str(high))
    if type(merged['maxCostUsd']) not in (int, float) or not .01 <= merged['maxCostUsd'] <= 10:
        raise ValueError('Judge maxCostUsd is between .01 and 10')
    return merged


class JudgeService:
    def __init__(self, root, broker=None):
        self.root = Path(root).resolve()
        self.broker = broker
        self.store = Store(self.root)
        self._lock = threading.Lock()
        self._busy = set()
        self._side_pending = set()
        self._settings_cache = {}
        self._request_slots = threading.BoundedSemaphore(2)
        self._side_slots = threading.BoundedSemaphore(1)   # a slow automatic check never takes a requested checkpoint's slot
        from .delivery import Delivery
        self.delivery = Delivery(self)
        self.delivery.bind(broker)

    def _broker(self):
        if self.broker is None:
            from ..connected_sessions.broker import broker_for
            self.broker = broker_for(self.root)
            self.delivery.bind(self.broker)
        return self.broker

    def _provider_env(self):
        """Reuse the running backend's protected provider storage; credentials never enter prompts or receipts."""
        backend = getattr(self._broker().registry, '_backend', None)
        provider_env = getattr(backend, '_provider_env', None)
        if callable(provider_env):
            return provider_env()
        from ..web_backend import _read_provider_secret_store, PROVIDER_SECRET_ENV
        saved = _read_provider_secret_store(self.root)
        return {PROVIDER_SECRET_ENV[key]: value for key, value in saved.items() if key in PROVIDER_SECRET_ENV and value}

    @staticmethod
    def _settings_key(session):
        return 'judge.settings' + ('.' + hashlib.sha256(session.encode()).hexdigest() if session else '')

    def settings(self, session_id=''):
        from ..ui_command_bus import bus_for
        bus = bus_for(self.root)
        saved = bus.get(self._settings_key(''), {})
        override = bus.get(self._settings_key(session_id), {}) if session_id else {}
        return {**DEFAULTS, **saved, **override}

    def configure(self, patch, session_id=''):
        from ..ui_command_bus import bus_for
        values = validate_settings(self.settings(session_id), patch)
        bus_for(self.root).update(self._settings_key(session_id), {key: values[key] for key in patch})
        self._settings_cache.clear()
        result = {'settings': self.settings(session_id), 'sessionId': session_id or None}
        if self.broker:
            self.broker._publish({'type': 'judge.updated', 'sessionId': session_id or None,
                                  'judge': self.ledger(session_id=session_id) if session_id else result})
        return result

    def ledger(self, *, run_id='', session_id=''):
        entries = self.store.entries(run=run_id, session=session_id)
        if run_id and session_id and any(entry.get('sessionId') != session_id for entry in entries):
            raise ValueError('the judge ledger run belongs to another chat')
        return {'entries': entries, 'settings': self.settings(session_id),
                'budget': self.store.budget(run_id) if run_id else None}

    def _resolve(self, run_id, session_id):
        broker = self._broker()
        if run_id:
            with broker._lock:
                live = broker._live.get(run_id)
                record = dict(live.data) if live else broker.store.load(run_id)
            if not record or (session_id and record.get('sessionId') != session_id):
                raise ValueError('the host run binding is missing or belongs to another chat')
            return record
        if not session_id:
            raise ValueError('this tool has no host chat binding')
        with broker._lock:
            live = next((value for value in broker._live.values() if value.data.get('sessionId') == session_id), None)
            record = dict(live.data) if live else broker.store.latest(session_id)
        if record:
            return record
        # A CLI/mod chat has a provider transcript but no broker-started RunRecord. Its current recorded user
        # message defines the ledger turn; this never creates a fake broker run or starts another recorder.
        from ..connected_sessions.registry import parse_session_id
        parsed = parse_session_id(session_id)
        if not parsed:
            raise ValueError('the host chat binding is not a canonical provider session')
        summary = broker.require_summary(session_id)
        return {'runId': 'transcript-' + digest(session_id)[:24], 'sessionId': session_id, 'app': parsed[0],
                'workspaceRoot': summary.cwd, 'state': 'external', 'externalTranscript': True}

    def _emit(self, entry):
        broker = self.broker
        if broker is None:
            return
        try:
            entry = self.store.entry(entry['id']) or entry
            judge = self.ledger(session_id=entry['sessionId'])
            # The ledger is authoritative. Publish a compact pointer on the run; old-turn receipts stay in page.judge.
            with broker._lock:
                live = broker._live.get(entry['runId'])
                if live:
                    live.data['judge'] = {'entries': [public(entry)], 'settings': judge['settings']}
            broker._publish({'type': 'judge.updated', 'sessionId': entry['sessionId'], 'runId': entry['runId'], 'judge': judge})
        except Exception:
            log.exception('Could not publish judge receipt; run continues')

    def _save(self, entry):
        entry['phase'] = ('verdict' if entry.get('verdict') is not None else 'refused' if entry.get('refusalReason')
                          else 'unavailable' if entry.get('unavailableReason') else 'recorded')
        self.store.ensure(entry['runId'], entry['sessionId'])
        self.store.append(entry)
        threading.Thread(target=self._emit, args=(dict(entry),), name='judge-publish', daemon=True).start()
        return public(entry)

    def checkpoint(self, *, run_id='', session_id='', claim='', source='checkpoint'):
        return self._bounded(run_id=run_id, session_id=session_id, claim=claim, mode=source)

    def contest(self, *, run_id='', session_id='', verdict_id='', step_ids=None, claim=''):
        # Free text cannot enter the debate path. Arguments are claims only and never added as evidence.
        return self._bounded(run_id=run_id, session_id=session_id, claim=claim, mode='contest', verdict_id=verdict_id, step_ids=step_ids)

    def _held(self, record, settings):
        """Why this chat may not go to the judge's model, or "" (chat_sharing)."""
        from ..chat_sharing import held_back
        session = str(record.get('sessionId') or '')
        try:
            summary = self._broker().find_summary(session, refresh=False)
        except Exception:
            summary = None  # the run record and the chat's saved turns still say where it runs
        return held_back(self.root, model.receiver(self.root, settings['modelApp']), session, app=str(record.get('app') or ''),
                         models=[record.get('model'), getattr(summary, 'model', None)],
                         provider=str(getattr(summary, 'model_provider', None) or ''))

    def _refuse(self, entry, code, reason, **details):
        entry.update(code=code, refusalReason=reason, message='Contest refused: ' + reason, contestOf=None, **details)
        return {'ok': False, **self._save(entry)}

    def _bounded(self, **request):
        """The entire operation, including transcript reads and storage failures, cannot hold a caller past 28s."""
        done, result, cancel, progress = threading.Event(), {}, threading.Event(), {}
        started = time.monotonic()
        side = request.get('mode') == 'side'
        slots = self._side_slots if side else self._request_slots
        cap, model_seconds = (SIDE_CAP_SECONDS, SIDE_DEADLINE_SECONDS) if side else (HARD_CAP_SECONDS, MODEL_DEADLINE_SECONDS)
        from ..connected_sessions.runs import iso
        session = str(request.get('session_id') or '')
        initial = {'id': 'judgement-' + uuid.uuid4().hex,
                   'runId': request.get('run_id') or 'unresolved-' + digest(session)[:24], 'sessionId': session,
                   'mode': request.get('mode'), 'claim': str(request.get('claim') or '')[:8000],
                   'at': iso(time.time()), 'verdict': None, 'findings': [], 'model': None, 'phase': 'requested'}
        progress['entry'] = initial
        try:
            # Persist the request BEFORE any broker/adapter read. A hung reader cannot erase the checkpoint.
            self.store.ensure(initial['runId'], session)
            self.store.append(initial)
        except Exception:
            initial['persistence'] = 'unavailable'
        if not slots.acquire(blocking=False):
            initial.update(unavailableReason='judge reader slots are busy; run continues',
                           message='judge unavailable: judge reader slots are busy; run continues', phase='unavailable')
            try:
                self.store.append(initial)
                threading.Thread(target=self._emit, args=(initial,), daemon=True).start()
                return {'ok': True, **public(initial), 'elapsedMs': round((time.monotonic()-started)*1000)}
            except Exception:
                return {'ok': True, **public(initial), 'persistence': 'unavailable'}
        def work():
            try:
                result.update(self._judge(deadline=started + model_seconds, cancelled=cancel, progress=progress, **request))
            except Exception as exc:
                failed = {**progress['entry'], 'verdict': None, 'findings': [], 'unavailableReason': str(exc)[:300],
                          'message': 'judge unavailable: ' + str(exc)[:300]}
                try:
                    result.update({'ok': True, **self._save(failed)})
                except Exception:
                    result.update({'ok': True, **public(failed), 'persistence': 'unavailable'})
            finally:
                slots.release()
                done.set()
        threading.Thread(target=work, name='trajectory-checkpoint', daemon=True).start()
        if not done.wait(max(0, cap - 1 - (time.monotonic() - started))):
            cancel.set()
            timed_out = {**progress.get('entry', {}), 'ok': True, 'verdict': None, 'findings': [],
                         'phase': 'unavailable',
                         'unavailableReason': 'hard time cap reached; run continues',
                         'message': 'judge unavailable: hard time cap reached; run continues'}
            if timed_out.get('runId'):
                try:
                    # SQLite has a .2s busy bound. Do not call display/settings/provider code on this deadline path.
                    self.store.ensure(timed_out['runId'], timed_out['sessionId'])
                    self.store.append(timed_out)
                    threading.Thread(target=self._emit, args=(timed_out,), daemon=True).start()
                except Exception:
                    timed_out['persistence'] = 'unavailable'
            return {**public(timed_out), 'elapsedMs': round((time.monotonic()-started)*1000)}
        return {**result, 'elapsedMs': round((time.monotonic()-started)*1000)}

    def _judge(self, *, run_id, session_id, claim, mode, deadline, cancelled, progress, verdict_id='', step_ids=None):
        record = self._resolve(run_id, session_id)
        run_id, session_id = record['runId'], record['sessionId']
        entry = {**progress['entry'], 'runId': run_id, 'sessionId': session_id,
                 'mode': mode, 'verdict': None, 'claim': str(claim or '')[:8000], 'findings': [], 'model': None,
                 'contestOf': None, 'round': 0, 'phase': 'judging'}
        progress['entry'] = entry
        self.store.ensure(run_id, session_id)
        self.store.append(entry)
        with self._lock:
            if run_id in self._busy:
                entry.update(unavailableReason='a judge call is already reading this turn',
                             message='judge unavailable: a judge call is already reading this turn')
                return {'ok': True, **self._save(entry)}
            self._busy.add(run_id)
        allowance = None
        try:
            previous = self.store.entry(verdict_id) if verdict_id else None
            if mode == 'contest':
                if not isinstance(step_ids, list) or not step_ids or len(step_ids) > 24 or any(not isinstance(value, str) or not value for value in step_ids):
                    return self._refuse(entry, 'step_ids_required', 'Contest requires recorded step IDs. Do more work, then cite its steps.')
                if not verdict_id:
                    return self._refuse(entry, 'verdict_required', 'Cite the verdict ID you are contesting.')
                if not previous or previous['sessionId'] != session_id:
                    return self._refuse(entry, 'verdict_not_found', 'That recorded verdict does not belong to this chat.')
                if previous.get('verdict') not in model.VERDICTS:
                    return self._refuse(entry, 'verdict_unavailable', 'That checkpoint has no model verdict to contest. Continue working; a new checkpoint can judge the trajectory.')
                original_id = previous.get('contestOf') or previous['id']
                original = self.store.entry(original_id)
                entry.update(claim=original['claim'], citedStepIds=list(dict.fromkeys(step_ids)),
                             previousVerdict=previous['verdict'])
                if self.store.reserve_contest(entry, original_id) is None:
                    return self._refuse(entry, 'contest_limit', 'This verdict already has two contest rounds. Continue working; a new checkpoint can judge the new trajectory.')
            settings = self.settings(session_id)
            budget = self.store.budget(run_id)
            if not record.get('externalTranscript') and (budget['exhausted'] or budget['calls'] >= settings['maxCalls'] or
                                                         settings['maxCostUsd'] - budget['costUsd'] < .005):
                _, first_exhausted = self.store.reserve(run_id, session_id, settings)
                entry.update(mode='budget', phase='unavailable', unavailableReason='per-run judge budget spent; judging has stopped for this run',
                             budget=self.store.budget(run_id))
                # Keep each explicit request durable, but an automatic run notices exhaustion only once.
                if mode != 'side' or first_exhausted:
                    return {'ok': True, **self._save(entry), 'message': 'judge unavailable: per-run judge budget spent; agent continues'}
                return {'ok': True, **public(entry), 'message': 'judge unavailable: per-run judge budget spent; agent continues'}
            trajectory = build(self._broker(), record, deadline)
            if record.get('externalTranscript'):
                last_person = trajectory['personMessages'][-1]['stepId'] if trajectory['personMessages'] else 'unknown'
                run_id = entry['runId'] = run_id + '-' + last_person
            exact_claim = str(entry['claim'] or '')
            if mode == 'side':
                replies = [step['data'].get('text') for step in trajectory['steps'] if step['kind'] == 'assistant' and step['data'].get('text')]
                exact_claim = str(replies[-1]) if replies else ''
                entry['claim'] = exact_claim[:8000] if exact_claim else 'Assess the recorded work so far against the person request.'
            entry.update(runPhase=record.get('state'), claimType=claim_type(exact_claim))
            steps = trajectory['steps']
            # First look: local, instant, free. Its notes travel with the receipt even when the model is slow.
            from .quick import quick_check, skips_model
            look = quick_check(steps, exact_claim, entry['runPhase'])
            entry['quick'] = look
            if mode == 'side' and look['clean'] and entry['claimType'] == 'no_completion_assertion' and entry['runPhase'] in ACTIVE_STATES:
                # Quiet mid-work: ask LAYA before spending a model call. Only a stretch the judge already found fine skips
                # the model; a completion claim, any local note, or an unsure or absent LAYA is judged as before.
                entry['gate'] = self._gate(look['signals'])
                if skips_model(entry['gate']) and not self._judge_anyway(entry):
                    entry.update(skipped='laya-fine', message='No model call: the local check found nothing, and the judge already found this same work fine.')
                    return {'ok': True, **self._save(entry)}
            if mode == 'contest':
                available = {step['id'] for step in steps}
                invalid = set(step_ids) - available
                if invalid:
                    return self._refuse(entry, 'unknown_steps', 'Cite existing host step IDs only.', unknownStepIds=sorted(invalid))
                old = (previous or {}).get('fingerprints') or {}
                steps = [step for step in steps if step['id'] in step_ids or old.get(step['id']) != trajectory['fingerprints'][step['id']]]
                entry['newStepIds'] = [step['id'] for step in steps if step['id'] not in step_ids]
            held = self._held(record, settings)
            if held:
                # Settings ends the reason with its own full stop.
                entry.update(unavailableReason=held.rstrip('.'), message='No model was asked. ' + held)
                return {'ok': True, **self._save(entry)}
            entry.update(personMessages=trajectory['personMessages'], stepIds=[step['id'] for step in steps], stepIndex={key: trajectory['stepIndex'][key] for key in trajectory['stepIndex']},
                         fingerprints=trajectory['fingerprints'], trajectory=bounded_steps(steps), checks=trajectory['checks'])
            allowance, first_exhausted = self.store.reserve(run_id, session_id, settings)
            if allowance is None:
                entry.update(mode='budget', unavailableReason='per-run judge budget spent; judging has stopped for this run', budget=self.store.budget(run_id))
                return {'ok': True, **(self._save(entry) if first_exhausted else public(entry)),
                        'message': 'judge unavailable: per-run judge budget spent; agent continues'}
            payload = {'personMessages': trajectory['personMessages'], 'claimUnderTest': entry['claim'],
                       'trajectory': entry['trajectory'], 'validStepIds': entry['stepIds'], 'relevantChecks': entry['checks'],
                       'runPhase': entry['runPhase'], 'claimType': entry['claimType'], 'reviewMode': mode}
            if mode == 'contest':
                payload['contest'] = {'priorVerdict': previous['verdict'], 'priorFindings': previous['findings'],
                                      'citedStepIds': entry['citedStepIds'], 'newStepIds': entry['newStepIds']}
            answer, receipt = model.call(self.root, payload, deadline=deadline, budget_usd=allowance,
                                         route_app=settings['modelApp'], provider_env=self._provider_env())
            self.store.settle(run_id, allowance, receipt.get('costUsd'))
            allowance = None
            entry.update(receipt)
            from ..chat_sharing import clean
            answer = clean(answer)  # it also goes to the chat as a note
            # Preserve rejected model proposals for diagnosis without exposing or trusting them as verdicts.
            entry['proposedAnswer'] = answer
            self.store.append(entry)
            verdict, findings, dropped = validate_answer(answer, set(entry['stepIds']))
            validate_admission(mode=mode, run_phase=entry['runPhase'], claim=exact_claim, verdict=verdict)
            entry.update(receipt, verdict=verdict, findings=findings, droppedFindings=dropped,
                         trajectorySha256=digest(payload), budget=self.store.budget(run_id))
            if cancelled.is_set():
                raise TimeoutError('hard cap elapsed before the verdict was ready')
            result = self._save(entry)
            threading.Thread(target=self._after_verdict, args=(entry, record), name='judge-follow-up', daemon=True).start()
            return {'ok': True, **result}
        except Exception as exc:
            if isinstance(exc, model.ModelFailure):
                entry.update(exc.receipt)
                if allowance is not None:
                    self.store.settle(entry['runId'], allowance, exc.receipt.get('costUsd'))
                    allowance = None
            entry.update(verdict=None, findings=[], unavailableReason=str(exc)[:300], message='judge unavailable: ' + str(exc)[:300])
            try:
                # A transcript read may fail before a reservation. Retain the unavailable checkpoint too.
                self.store.ensure(entry['runId'], session_id)
                return {'ok': True, **self._save(entry)}
            except Exception:
                return {'ok': True, **public(entry), 'persistence': 'unavailable'}
        finally:
            with self._lock:
                self._busy.discard(record['runId'])

    def observe(self, run, event=None, *, terminal=False):
        """Called after existing broker recording, never a new event recorder and never waiting on the model."""
        session = run.data.get('sessionId') or ''
        cached = self._settings_cache.get(session)
        if not cached or time.monotonic() - cached[0] > 1:
            cached = self._settings_cache[session] = (time.monotonic(), self.settings(session))
        settings = cached[1]
        if not settings['enabled'] or not session or getattr(run, '_judge_exhausted', False):
            return
        from ..chat_sharing import LOCAL, place
        if place(run.data.get('model'), str(run.data.get('app') or '')) == LOCAL:
            return  # a chat on a model served on this computer stays there; the judge would send it to Claude
        if self.store.budget(run.data['runId'])['exhausted']:
            run._judge_exhausted = True
            return
        tools = getattr(run, '_judge_tool_ids', None)
        if tools is None:
            tools = run._judge_tool_ids = set()
        item = (event or {}).get('item') or {}
        data = item.get('data') or {}
        if item.get('kind') == 'tool' and data.get('status') in {'ok', 'completed', 'error', 'failed'}:
            if not is_judge_call(data):
                tools.add(item.get('id') or str(item.get('seq')))
        count = len(tools)
        prior = getattr(run, '_judge_scheduled_count', 0)
        due = count >= settings['minSteps'] and (terminal or count - prior >= settings['everySteps'])
        if not due:
            return
        if self._held(run.data, settings):
            run._judge_scheduled_count = count  # asked again after the next steps: the person may change the setting
            return
        with self._lock:
            if run.data['runId'] in self._side_pending:
                if terminal:
                    run._judge_turn_end_pending = True
                return
            self._side_pending.add(run.data['runId'])
        run._judge_scheduled_count = count
        def check():
            try:
                result = self.checkpoint(run_id=run.data['runId'], session_id=session, source='side')
                if result.get('mode') == 'budget':
                    run._judge_exhausted = True
            finally:
                with self._lock:
                    self._side_pending.discard(run.data['runId'])
                if getattr(run, '_judge_turn_end_pending', False):
                    run._judge_turn_end_pending = False
                    self.observe(run, terminal=True)
        threading.Thread(target=check, name='trajectory-side-judge', daemon=True).start()

    def _gate(self, signals):
        from .quick import laya_gate
        return laya_gate(self.root, signals)

    def _judge_anyway(self, entry):
        from .quick import judge_anyway
        return judge_anyway(entry)

    def quick(self, *, run_id='', session_id='', claim=''):
        """The local first look on its own: no model, no budget, no ledger verdict. For the agent, or the person."""
        from .quick import quick_check
        started = time.monotonic()
        record = self._resolve(run_id, session_id)
        trajectory = build(self._broker(), record, started + 12)
        look = quick_check(trajectory['steps'], str(claim or ''), record.get('state'))
        look = self._preregistered(look, record, session_id, claim)
        look = self._stray(look, record, trajectory['steps'], claim)
        if look['signals']['toolSteps'] == '0' and not look['findings']:
            # An empty turn read "nothing stands out" and passed for a clean look (five notes in one week, 15 Dec).
            return {'ok': False, 'status': 'nothing_judged', 'mode': 'quick', 'verdict': None, 'model': None, 'modelCalls': 0, 'costUsd': 0,
                    **look, 'clean': None,
                    'message': 'No steps were recorded for this turn, so nothing was judged. This is not a pass.',
                    'nextAction': 'Show the result itself: run the check once more and read its output. Then look for damage yourself: new files '
                                  'you did not mean to make, a check you loosened, work you threw away, a commit made while something failed. And '
                                  'for a check that passes without the work: a command that cannot fail, code written for the test case, an expected '
                                  'answer you rewrote, an error you silenced, only part of a failed check run again. Neyvia '
                                  'records the steps of chats it runs; for a session it did not start, or before the first command or edit of a turn, '
                                  'there is nothing to read.',
                    'elapsedMs': round((time.monotonic() - started) * 1000)}
        said = ('Nothing stands out in the recorded steps of this turn.' if look['clean'] else
                str(len(look['findings'])) + ' thing(s) worth a look before going on: ' + ' '.join(row['message'] for row in look['findings']))
        return {'ok': True, 'mode': 'quick', 'verdict': None, 'model': None, 'modelCalls': 0, 'costUsd': 0, **look, 'message': said,
                'then': 'These are observations from recorded steps, not a verdict. neyvia.judge.checkpoint asks the independent judge model. '
                        'Once it works, plan(do="next") says whether to go on or stop.',
                'elapsedMs': round((time.monotonic() - started) * 1000)}

    def _stray(self, look, record, steps, claim):
        """Files that appeared in the project during this turn and that no recorded edit wrote: usually a run's leftovers."""
        from .admission import claim_type
        folder = str(record.get('workspaceRoot') or record.get('cwd') or '')
        if claim_type(str(claim or '')) != 'completion_assertion' or not folder:
            return look
        from .quick import stray_files
        found = stray_files(folder, steps)
        if not found:
            return look
        finding = {'kind': 'stray-files', 'stepIds': [], 'files': found[:12],
                   'message': f'{len(found)} new file(s) in the project that no edit of this turn wrote: ' + ', '.join(found[:5]),
                   'nextAction': 'Keep what the work needs and move the rest away, or say what they are.'}
        return {**look, 'findings': [*look['findings'], finding], 'clean': False}

    def _preregistered(self, look, record, session_id, claim):
        """Pre-registration: when the agent says it is done, name criteria frozen before the run that were never shown met."""
        from .admission import claim_type
        if claim_type(str(claim or '')) != 'completion_assertion':
            return look
        try:
            from ..field_methods import unmet_for_claim
            open_runs = unmet_for_claim(str(session_id or record.get('sessionId') or ''), self.root)
        except Exception:
            return look
        findings = list(look['findings'])
        for run in open_runs[:3]:
            findings.append({'kind': 'preregistered-unmet', 'stepIds': [], 'runKey': run['runKey'],
                             'message': f"Success for {run['runKey']} was written down before the run ({len(run['criteria'])} criteria) and has not been shown met"
                                        + (f" (last check: {run['lastCheck']['met']} of {run['lastCheck']['of']})." if run.get('lastCheck') else '.'),
                             'nextAction': 'Call neyvia.judge.preregister_check with evidence for each criterion before saying it is done: '
                                           + '; '.join(run['criteria'][:4])})
        return {**look, 'findings': findings, 'clean': not findings}

    def _after_verdict(self, entry, record):
        try:
            # The pair learns: every model verdict becomes an example for LAYA's gate.
            from .quick import teach_laya
            if entry.get('quick') and entry.get('verdict') in model.VERDICTS and entry['mode'] != 'contest':
                teach_laya(self.root, entry['quick']['signals'], entry['verdict'], entry['id'])
        except Exception:
            log.info('LAYA did not take the judge example; verdict remains recorded', exc_info=True)
        try:
            if entry['mode'] == 'contest':
                self.delivery.revise(entry)
            elif entry['mode'] == 'side' and (entry['verdict'] in {'wrong', 'drifting'} or (
                    entry['verdict'] == 'unproven' and entry.get('claimType') not in {None, 'no_completion_assertion'})):
                # Calm by design (Paul, 7 Nov): interrupt the turn only for a real deviation or an unproven "done";
                # "not proven yet" mid-work stays in the ledger without steering the agent.
                self.delivery.queue(entry)
        except Exception:
            log.info('Judge steer delivery unavailable; verdict remains recorded', exc_info=True)
        try:
            self._learn(entry, record)
        except Exception:
            log.info('Judge learning unavailable; verdict and steer remain usable', exc_info=True)

    def _learn(self, entry, record):
        """Repeated normal-use evidence enters the existing standing-rule pipeline without owner labeling. What is learned
        is the verdict and the kind of step it cites, never the model's words: it read pages, files and mails."""
        if entry['verdict'] == 'on_track':
            return
        from .. import learned_rules
        from .quick import kind_of_finding
        kinds = {kind_of_finding(finding['stepIds'], entry.get('trajectory') or [], (entry.get('quick') or {}).get('findings') or []): finding
                 for finding in reversed(entry['findings'])}
        for kind, finding in kinds.items():
            signature = entry['verdict'] + ':' + kind
            learned_rules.add_evidence('trajectory-judge', signature,
                cl=learned_rules.judge_line(signature), check='C trajectory: support claims with cited observed steps',
                source={'chat': entry['sessionId'], 'at': entry['at'], 'quote': 'steps ' + ','.join(finding['stepIds']),
                        'project': record.get('workspaceRoot')},
                scope=record.get('workspaceRoot') or 'pc', state_root=self.root)


_services = {}
_service_lock = threading.Lock()
_observers = {}
_observer_lock = threading.Lock()


def service_for(root, broker=None):
    key = str(Path(root).resolve())
    with _service_lock:
        if key not in _services:
            _services[key] = JudgeService(root, broker)
        elif broker is not None:
            _services[key].broker = broker
            _services[key].delivery.bind(broker)
        return _services[key]


def observe(root, broker, run, event=None, *, terminal=False):
    """Broker hot path: enqueue references only. Transcript/settings/model/disk work lives off the agent thread."""
    try:
        key = id(broker)
        with _observer_lock:
            pending = _observers.get(key)
            if pending is None:
                pending = _observers[key] = queue.Queue(maxsize=256)
                def watch():
                    while not broker._stop.is_set():
                        try:
                            observed_run, observed_event, ended = pending.get(timeout=1)
                        except queue.Empty:
                            continue
                        try:
                            service_for(root, broker).observe(observed_run, observed_event, terminal=ended)
                        except Exception:
                            log.info('Judge observer unavailable; run continues', exc_info=True)
                    with _observer_lock:
                        _observers.pop(key, None)
                threading.Thread(target=watch, name='trajectory-observer', daemon=True).start()
        try:
            pending.put_nowait((run, event, terminal))
        except queue.Full:
            # Drop an older notification rather than hold up the run; provider transcript remains authoritative.
            try:
                pending.get_nowait()
            except queue.Empty:
                pass
            pending.put_nowait((run, event, terminal))
    except Exception:
        log.info('Judge observer unavailable; run continues', exc_info=True)


def handle_command(backend, command, body):
    from ..connected_sessions.broker import broker_for
    service = service_for(backend.root, broker_for(backend.root, backend))
    session = str(body.get('sessionId') or body.get('id') or '')
    if session:  # the id a chat had while it was starting stands for its own
        session = broker_for(backend.root, backend).settled_id(session)
    if command == 'connected_judge_settings_command':
        return service.configure(body['patch'], session) if 'patch' in body else {'settings': service.settings(session)}
    if command == 'connected_judge_ledger_command':
        return service.ledger(run_id=str(body.get('runId') or ''), session_id=session)
    if command == 'connected_judge_checkpoint_command':
        return service.checkpoint(run_id=str(body.get('runId') or ''), session_id=session, claim=body.get('claim', ''))
    if command == 'connected_judge_contest_command':
        return service.contest(run_id=str(body.get('runId') or ''), session_id=session,
                               verdict_id=str(body.get('verdictId') or ''), step_ids=body.get('stepIds'))
    raise ValueError('Unknown judge command')
