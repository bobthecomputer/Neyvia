"""Disposable CL journeys for terminal release, owner admission and visible starts.

Real broker, ledger, child suspension and Native SDK tools; provider replies in
this self-check are deterministic loopback fixtures, never external model claims.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from unittest.mock import patch

CONTRACTS = ('chat-start.release', 'chat-start.owner-first', 'chat-start.dictation-first',
             'chat-start.visible-failure', 'chat-start.start-watchdog', 'chat-start.autonomous', 'chat-start.mod-parity')


def require(value, message):
    if not value:
        raise AssertionError(message)


def until(predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := predicate():
            return value
        time.sleep(.02)
    raise AssertionError('Timed out waiting for a scratch observation')


class Adapter:
    """A finite provider boundary; interrupt can deliberately leave its thread stuck."""
    def __init__(self, root):
        self.root, self.runs = root, {}
        self.fail = self.silent = False
        self.fail_after_session = self.list_busy = False  # a late start failure; an app chat list still loading
        self.ask_trust, self.answers, self.answered = False, [], threading.Event()  # Claude Code's folder-trust menu

    def available(self): return True, None
    def options(self, session_id=None): return {'models': [{'id': 'finite-model', 'efforts': ['low']}]}
    def list_sessions(self, **kwargs):
        if self.list_busy: raise RuntimeError('The app is still loading its chats.')
        return [row['summary'] for row in self.runs.values() if row.get('summary')]
    def has_history(self, sid): return any(row['sessionId'] == sid for row in self.runs.values())
    def live_status(self): return {}
    def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
        from .connected_sessions.model import SessionSummary, Capabilities
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        if self.fail: raise RuntimeError('The chosen app could not start: forced scratch failure.')
        sid = session_id or make_session_id('codex', _host()['deviceId'], 'finite-' + run_id)
        if self.ask_trust:
            # Claude Code asks whether to trust the folder before it writes any transcript (17 Nov).
            emit({'type': 'session.created', 'sessionId': sid})
            emit({'type': 'run.state', 'state': 'waiting_approval', 'pendingRequest': {
                'requestId': 'trust-' + run_id, 'kind': 'approval', 'category': 'folder_trust',
                'title': 'Trust this folder in Claude Code?', 'cwd': cwd, 'choices': ['approve', 'deny']}})
            self.answered.wait(20)
            emit({'type': 'run.state', 'state': 'running'})
            raise RuntimeError('You chose not to trust this folder, so Claude Code did not start.')
        if self.fail_after_session:
            # Claude Code in plan-limits mode names its session at launch; 16 Nov it then left the message unsent.
            emit({'type': 'session.created', 'sessionId': sid})
            raise RuntimeError('The chosen app stopped before it took the message.')
        row = {'done': threading.Event(), 'started': threading.Event(), 'sessionId': sid,
               'summary': SessionSummary(id=sid, app='codex', title=message[:80], cwd=cwd,
                                         capabilities=Capabilities(continue_session=True, stop=True))}
        self.runs[run_id] = row
        if not self.silent:
            emit({'type': 'session.created', 'sessionId': sid})
            emit({'type': 'item.added', 'sessionId': sid, 'item': {'id': 'u-' + run_id, 'seq': 1, 'kind': 'user', 'data': {'text': message}}})
        row['started'].set()
        row['done'].wait(20)
        return sid
    def interrupt(self, run_id): pass  # exact incident: the adapter call never returns on Stop
    def answer(self, run_id, request_id, response):
        self.answers.append((run_id, request_id, response)); self.answered.set()
        return {'ok': True}
    def read(self, sid, **kwargs):
        from .connected_sessions.model import ItemsPage, Item, ContextUsage
        row = next((r for r in self.runs.values() if r['sessionId'] == sid), None)
        if row is None: raise FileNotFoundError(sid)  # a session whose first message never went in has no history
        return ItemsPage(row['summary'], [Item('saved-user', 1, 'user', data={'text': row['summary'].title})], ContextUsage())
    def finish(self):
        for row in list(self.runs.values()): row['done'].set()


def self_check(scratch):
    from . import resource_admission as ra, native_resource_profiles as profiles, nightshift_resources as memory
    from .connected_sessions.broker import ConnectedBroker
    root = Path(scratch).resolve() / ('chat-start-' + uuid.uuid4().hex[:8])
    root.mkdir(parents=True)
    cases, leases, children, brokers = [], [], [], []
    limits = dict(profiles.scheduling_limits(), cpuSlots=4, memoryMb=32768, gpuSlots=1, backgroundGpuSlots=0, heavySlots=3,
                  minFreeRamMb=2048, minFreeCommitMb=4096)
    enough = {'freeRamGb': 64, 'commitFreeGb': 64}
    options = {'model': 'finite-model', 'effort': 'low', 'routing': 'off', 'attempts': 1}
    def record(identity, **observed): cases.append({'id': identity, 'ok': True, 'observed': observed})
    def new_broker(name):
        folder = root / name
        folder.mkdir()
        adapter = Adapter(folder)
        broker = ConnectedBroker(folder, adapters={'codex': adapter}, autostart=False)
        brokers.append((broker, adapter))
        return broker, adapter
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'NEYVIA_RESOURCE_DIR': str(root / 'host-resources')}))
            stack.enter_context(patch.object(profiles, 'scheduling_limits', lambda: limits))
            stack.enter_context(patch.object(memory, 'memory_reading', lambda: enough))
            broker, adapter = new_broker('release')
            runs = [broker.new('codex', str(broker.root), 'Background helper', 'background-' + str(i), options, quiet=True) for i in range(4)]
            until(lambda: len(adapter.runs) == 4)
            until(lambda: len(ra.ResourceAdmission().snapshot()) == 4)
            before = ra.ResourceAdmission().snapshot()
            stopped = [broker.stop(run['runId']) for run in runs]
            require(all(r['state'] == 'cancelled' and 'unconfirmed' in r['error'] for r in stopped), 'Stop must finish even with unconfirmed adapter termination')
            require(not ra.ResourceAdmission().snapshot(), 'Stopped adapter threads retained leases')
            require(all(not row['done'].is_set() for row in adapter.runs.values()), 'The release case accidentally let its workers return')
            t = time.monotonic()
            owner = broker.new('codex', str(broker.root), 'Owner starts after stop', 'owner-after-stop', options)
            until(lambda: 'owner-after-stop' in adapter.runs)
            delay = time.monotonic() - t
            require(delay < 3, 'Owner did not start promptly after Stop')
            live_owner = broker._live[owner['runId']]
            live_owner.io_lock.acquire()
            stopper = threading.Thread(target=broker.stop, args=(owner['runId'],), daemon=True)
            try:
                stopper.start()
                until(lambda: not ra.ResourceAdmission().snapshot())
                require(stopper.is_alive(), 'The IO-lock case did not hold terminal persistence')
            finally:
                live_owner.io_lock.release()
            stopper.join(timeout=5)
            require(not stopper.is_alive(), 'Stop did not settle after persistence became available')
            # Persisted terminal run is authoritative even if the process and guard live.
            for state in ('failed', 'cancelled', 'interrupted', 'completed', 'stop_unconfirmed'):
                permit = ra.ResourceAdmission().lease(memory_mb=1, label='terminal-sweep')
                permit.acquire(timeout=0)
                leases.append(permit)
                with broker.store.connect() as db:
                    db.execute('UPDATE connected_session_runs SET state=? WHERE run_id=?', (state, owner['runId']))
                with permit.pool.transaction() as rows:
                    next(r for r in rows if r['id'] == permit.row['id']).update(runStore=str(broker.db_path), runId=owner['runId'])
                # A nonterminal ledger read is cached for up to two seconds.
                # This fixture reuses one ID for five distinct terminal states.
                # Require a fresh store observation on every transition.
                until(lambda: not permit.pool.snapshot(), seconds=3.5)
                saved = ra._TERMINAL_SEEN.pop((str(broker.db_path), owner['runId']), None)
                require(saved and saved[0], 'The ledger did not observe the ' + state + ' run in the store')
                permit.release()
            # Backward compatible sweep for pre-fix agent:<runId> records.
            old = ra.ResourceAdmission().lease(memory_mb=1, label='agent:' + owner['runId'])
            old.acquire(timeout=0); leases.append(old)
            ra.sweep_runs(broker.root)
            require(not old.pool.snapshot(), 'A legacy terminal lease survived the sweep')
            old.release()
            record(CONTRACTS[0], slotsBefore=len(before), leasesAfterStop=0, stuckWorkers=4, ownerStartMs=round(delay*1000), terminalStatesSwept=5, legacySwept=True, blockedPersistenceCannotRetainLease=True)
            adapter.finish()

            # Four actual child trees: no provider or unrelated OS process is suspended.
            for i in range(4):
                child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                children.append(child)
                permit = ra.ResourceAdmission().lease(memory_mb=1, label='owned-helper-' + str(i))
                permit.acquire(timeout=0); permit.attach(child); leases.append(permit)
            with patch.object(memory, 'memory_reading', lambda: {'freeRamGb': 0, 'commitFreeGb': 0}):
                broker2, adapter2 = new_broker('priority')
                t = time.monotonic()
                foreground = broker2.new('codex', str(broker2.root), 'Owner on a busy PC', 'owner-busy-pc', options)
                until(lambda: 'owner-busy-pc' in adapter2.runs)
                busy_delay = time.monotonic()-t
                rows = ra.ResourceAdmission().snapshot()
                paused = [r for r in rows if r['priority'] == 'background']
                require(len(paused) == 4 and all(r['state'] == 'preempted' and r['pausedProcesses'] for r in paused), 'Owner did not pause all four child trees')
                require(all(__import__('psutil').Process(p.pid).status() == __import__('psutil').STATUS_STOPPED for p in children), 'A helper process is still running')
                live = broker2.get_run(foreground['runId'])
                require(live['resourceNote'] and live['resourcePriority'] == 'interactive', 'The owner has no visible priority explanation')
                require(busy_delay < 3, 'Physical RAM refused the owner')
                record(CONTRACTS[1], helpersPaused=4, freeRamGb=0, freeCommitGb=0, ownerStartMs=round(busy_delay*1000), note=live['resourceNote'])
            # Dictation on a PC with no free RAM is admitted at once, and an owner chat sent meanwhile starts at once
            # too, with no "Waiting for dictation" (9 Nov: each dictation piece waited 120 s for RAM headroom and chats
            # queued behind it). Background helpers stay paused while dictation holds priority.
            with patch.object(memory, 'memory_reading', lambda: {'freeRamGb': 0, 'commitFreeGb': 0}):
                t = time.monotonic()
                audio = ra.ResourceAdmission().lease(memory_mb=512, gpu=1, priority='dictation', label='scratch dictation')
                audio.acquire(timeout=1); leases.append(audio)
                dictation_ms = round((time.monotonic() - t) * 1000)
                t = time.monotonic()
                sent = broker2.new('codex', str(broker2.root), 'Owner sends right after dictating', 'owner-dictation', options)
                until(lambda: 'owner-dictation' in adapter2.runs)
                send_delay = time.monotonic() - t
            require(dictation_ms < 1000, 'Dictation waited for RAM headroom')
            require(send_delay < 3, 'Owner chat waited behind dictation')
            require(not broker2.get_run(sent['runId']).get('waiting'), 'Owner chat shows a wait while dictation holds priority')
            require(all(__import__('psutil').Process(p.pid).status() == __import__('psutil').STATUS_STOPPED for p in children), 'A helper ran while dictation held priority')
            audio.release()
            broker2.stop(foreground['runId']); broker2.stop(sent['runId'])
            until(lambda: all(r['state'] == 'running' for r in ra.ResourceAdmission().snapshot()))
            require(all(__import__('psutil').Process(p.pid).status() != __import__('psutil').STATUS_STOPPED for p in children), 'Helpers did not resume after owner and dictation ended')
            record(CONTRACTS[2], dictationAdmitMs=dictation_ms, ownerStartMs=round(send_delay * 1000), ownerWaitedForDictation=False, helpersResumed=4)
            adapter2.finish()
            for permit in leases: permit.release()
            for child in children:
                child.terminate(); child.wait(timeout=5)

            broker3, adapter3 = new_broker('failures')
            adapter3.fail = True
            bad = broker3.new('codex', str(broker3.root), 'Keep this message', 'forced-start-failure', options)
            require(bad['sessionId'], 'New chat returned without a readable shell')
            until(lambda: broker3.get_run(bad['runId'])['state'] == 'failed')
            page = broker3.read(bad['sessionId'])
            require(page['run']['state'] == 'failed' and 'forced scratch failure' in page['run']['error'], 'Failure did not appear in chat')
            require(page['items'][0]['data']['text'] == 'Keep this message', 'Failure lost the submitted message')
            require(any(row['id'] == bad['sessionId'] for row in broker3.list_sessions(include_harness=True)['sessions']), 'Failed shell is absent from the sidebar')
            # A start-time OSError previously escaped run_agent and left queued forever.
            with patch.object(ra.ResourceLease, 'acquire', side_effect=OSError('Scratch guard cannot open')):
                guard = broker3.new('codex', str(broker3.root), 'Guard failure', 'forced-guard-error', options)
                until(lambda: broker3.get_run(guard['runId'])['state'] == 'failed')
                require('Scratch guard cannot open' in broker3.get_run(guard['runId'])['error'], 'Unexpected admission exception vanished')
            # Provider preflight is also behind the durable shell, including cold-start refusals.
            with patch.object(adapter3, 'can_start_new', lambda: (False, 'The selected app needs to be connected.'), create=True):
                refused = broker3.new('codex', str(broker3.root), 'Preflight refusal', 'preflight-start-error', options)
                require(refused['sessionId'], 'Preflight refused before creating a shell')
                until(lambda: broker3.get_run(refused['runId'])['state'] == 'failed')
                require('needs to be connected' in broker3.read(refused['sessionId'])['run']['error'], 'Preflight reason is silent')
            # Retry creates exactly one new run with the same brief/options.
            adapter3.fail = False
            retry = broker3.send(bad['sessionId'], 'Keep this message', 'retry-start-failure')
            again = broker3.send(bad['sessionId'], 'Keep this message', 'retry-start-failure')
            require(retry['runId'] == again['runId'] and retry['runId'] != bad['runId'], 'Retry duplicated or replayed the failed attempt')
            until(lambda: 'retry-start-failure' in adapter3.runs)
            broker3.stop(retry['runId'])
            # 16-17 Nov: a Claude Code first turn failed after its session id existed but before the message went in,
            # so that id has no history. Try again sent into it and was refused while the app's chat list was still
            # loading, and no run started. The page keeps the message and the reason, the composer can send, and
            # Try again starts a new run from the failed chat even while that list is loading.
            adapter3.fail_after_session = True
            late = broker3.new('codex', str(broker3.root), 'Message that never went in', 'late-start-failure', options)
            until(lambda: broker3.get_run(late['runId'])['state'] == 'failed')
            adapter3.fail_after_session = False
            late_run = broker3.get_run(late['runId'])
            require(late_run.get('sessionId') and late_run['sessionId'] != late['sessionId'], 'The late failure kept no provider session id')
            late_page = broker3.read(late['sessionId'])
            require(late_page['items'][0]['data']['text'] == 'Message that never went in'
                    and 'before it took the message' in late_page['run']['error'], 'The late failure lost its message or reason')
            require(late_page['session']['capabilities']['continue_session'], 'The composer of a chat that failed to start cannot send')
            require(any(row['id'] == late['sessionId'] for row in broker3.list_sessions(include_harness=True)['sessions']),
                    'A chat whose first turn failed after its session was named is absent from the sidebar')
            adapter3.list_busy = True
            try:
                late_retry = broker3.send(late['sessionId'], 'Message that never went in', 'retry-late-failure')
                composer = broker3.send(late['sessionId'], 'A new message from the failed chat', 'composer-late-failure')
            finally:
                adapter3.list_busy = False
            require(late_retry['runId'] != late['runId'] and late_retry.get('retryOfSessionId') == late['sessionId'],
                    'Try again on a late start failure did not start a new run')
            require(composer['runId'] not in (late['runId'], late_retry['runId']), 'The failed chat composer did not start a run')
            until(lambda: 'retry-late-failure' in adapter3.runs and 'composer-late-failure' in adapter3.runs)
            broker3.stop(late_retry['runId']); broker3.stop(composer['runId'])
            helpers = _helper_pending_journey(broker3, adapter3, options)
            # 17 Nov: a new chat in a folder Claude Code has not trusted asks in the chat. Its session has no history
            # yet, so the page shows the sent message and the question; a full-access chat does not answer it for
            # Paul; Deny fails the chat with the reason.
            adapter3.ask_trust = True
            asked = broker3.new('codex', str(broker3.root), 'Message waiting on trust', 'trust-start', {**options, 'permissionMode': 'full'})
            until(lambda: broker3.get_run(asked['runId'])['state'] == 'waiting_approval')
            adapter3.ask_trust = False
            trust_page = broker3.read(asked['sessionId'])
            question = trust_page['run'].get('pendingRequest') or {}
            require(trust_page['items'][0]['data']['text'] == 'Message waiting on trust' and question.get('category') == 'folder_trust',
                    'A new chat waiting on the trust question has no page with its message and the question')
            time.sleep(.3)
            require(not adapter3.answers, 'A full-access chat answered the folder-trust question without Paul')
            broker3.answer(asked['runId'], question['requestId'], {'decision': 'deny'})
            until(lambda: broker3.get_run(asked['runId'])['state'] == 'failed')
            require(adapter3.answers[0][2].get('decision') == 'deny' and 'not to trust this folder' in broker3.read(asked['sessionId'])['run']['error'],
                    'Deny did not reach Claude Code or the chat lost the reason')
            from .connected_device_bridge import ContinuityStore
            controls = ContinuityStore(broker3.root)
            device = controls.register({'id': 'device:chat-start-owner', 'label': 'Scratch owner PC', 'version': '0.2.2', 'protocol': 1})
            with controls.connect() as db:
                source = controls.record(db, 'new:scratch-owner')
                source.update(owner=device, epoch=1)
                controls.save(db, source)
            controls.bind_run('new:scratch-owner', {'runId': 'future-provider-run', 'sessionId': 'pending-shell'})
            controls.inherit('actual-provider-session', 'future-provider-run')
            require(controls.status('actual-provider-session')['owner']['id'] == device['id'], 'Provider adoption lost the owner device')
            record(CONTRACTS[3], immediateShell=bad['sessionId'], error=page['run']['error'], admissionErrorVisible=True,
                   preflightErrorVisible=True, retryIdempotent=True, providerInheritsOwner=True,
                   lateFailureRetried=late_retry['runId'], lateFailureComposerSent=composer['runId'],
                   trustAskedInChat=question['requestId'], helperPendingIds=helpers)
            adapter3.finish()

            broker4, adapter4 = new_broker('watchdog')
            adapter4.silent = True
            hung = broker4.new('codex', str(broker4.root), 'No first event', 'no-first-event', options)
            until(lambda: 'no-first-event' in adapter4.runs)
            live = broker4._live[hung['runId']]
            # Advance maintenance's clock, not wall time. The adapter remains blocked.
            broker4._sweep_starts(live.last_output + 46)
            done = broker4.get_run(hung['runId'])
            require(done['state'] == 'failed' and '45 seconds' in done['error'], 'An adapter with no first event remained silent')
            require(not ra.ResourceAdmission().snapshot(), 'The startup watchdog leaked its lease')
            adapter4.finish()
            record(CONTRACTS[4], timeoutSeconds=45, noFirstEventFailed=True, leasesAfterTimeout=0)
            record(CONTRACTS[5], **_native_journey(root / 'native-script'))
            record(CONTRACTS[6], **_mod_journey(root))
    finally:
        for permit in leases: permit.release()
        for child in children:
            if child.poll() is None:
                child.terminate(); child.wait(timeout=5)
        for broker, adapter in brokers:
            adapter.finish(); broker.close()
    return {'ok': True, 'contracts': list(CONTRACTS), 'cases': cases, 'root': str(root),
            'truthBoundary': 'Real broker, SQLite, host ledger, child suspension and Native SDK tool execution; loopback provider replies are scripted. No external model inference or Windows desktop proof is claimed.'}


def _helper_pending_journey(broker, adapter, options):
    """7 Dec: a lead continued two helpers a service restart cut off, by their pending ids. W1 had a real Codex thread:
    the send ran in it but answered internal_error ("returned run belongs to a different session"). D1 was still
    queued (no thread): the send started a parentless chat holding only the follow-up, without its brief."""
    from .connected_sessions.authors import automation
    from .connected_sessions.broker import ConnectedBroker
    from .connected_sessions.registry import ConnectedError
    from .connected_sessions.runs import INTERRUPTED_BY_RESTART
    lead = automation('api')  # an HTTP caller without browser headers, as the game chat was

    def finished(run_id):
        until(lambda: run_id in adapter.runs)
        adapter.runs[run_id]['done'].set()
        until(lambda: broker.get_run(run_id)['state'] == 'completed')
        return broker.get_run(run_id)['sessionId']

    broker.new('codex', str(broker.root), 'Lead chat', 'helper-lead-chat', options)
    parent = finished('helper-lead-chat')
    helper_options = {**options, 'parentSessionId': parent}
    threaded = broker.new('codex', str(broker.root), 'Helper brief W1', 'helper-threaded', helper_options, sender=lead, quiet=True)
    thread = finished('helper-threaded')
    require('pending%3A' in threaded['sessionId'] and thread != threaded['sessionId'], 'The helper kept no pending id beside its thread')
    follow = broker.send(threaded['sessionId'], 'Lead: continue the brief', 'helper-threaded-follow', sender=lead)
    require(follow['sessionId'] == thread and follow.get('resolvedFromSessionId') == threaded['sessionId'],
            'A send to a pending id with a thread did not answer with that thread')
    require(broker.send(threaded['sessionId'], 'Lead: continue the brief', 'helper-threaded-follow', sender=lead)['runId'] == follow['runId'],
            'The resolved send was not idempotent')
    until(lambda: 'helper-threaded-follow' in adapter.runs)
    require(adapter.runs['helper-threaded-follow']['sessionId'] == thread, 'The pending id continued in another thread')
    require(broker.store.load('helper-threaded')['parentSessionId'] == parent, 'The helper lost its parent chat')
    finished('helper-threaded-follow')

    adapter.fail = True
    unstarted = broker.new('codex', str(broker.root), 'Helper brief D1', 'helper-unstarted', helper_options, sender=lead, quiet=True)
    until(lambda: broker.get_run(unstarted['runId'])['state'] == 'failed')
    adapter.fail = False
    # The incident's record: cut off by the restart while still queued, waiting for room.
    with broker._lock:
        broker._live.pop(unstarted['runId'], None)
    data = broker.store.load(unstarted['runId'])
    data.update(state='interrupted', error=INTERRUPTED_BY_RESTART, sessionId=None, adapterStarted=False,
                interruption={'reason': 'broker_owner_unavailable', 'previousState': 'queued', 'pendingRequest': None,
                              'waiting': {'reason': 'resources'}})
    with broker.store.connect() as db:
        db.execute('UPDATE connected_session_runs SET state=?, data=? WHERE run_id=?', ('interrupted', json.dumps(data), unstarted['runId']))
    refused = None
    try:
        broker.send(unstarted['sessionId'], 'Lead: continue the brief', 'helper-unstarted-follow', sender=lead)
    except ConnectedError as exc:
        refused = exc
    require(refused is not None and refused.code == 'chat_not_started' and refused.extra.get('runId') == unstarted['runId']
            and 'waiting for room' in refused.message and refused.extra.get('restart', {}).get('options') == {'restart': True},
            'A follow-up to a chat that never started did not say so and point to Restart')
    require(broker.store.load('helper-unstarted-follow') is None, 'The refused follow-up still started a chat')
    restarted = broker.send(unstarted['sessionId'], 'Lead: continue the brief', 'helper-unstarted-restart', {'restart': True}, sender=lead)
    again = broker.store.load('helper-unstarted-restart')
    require(restarted.get('retryOfSessionId') == unstarted['sessionId'] and again['parentSessionId'] == parent
            and again['taskText'] == 'Helper brief D1\n\nLead: continue the brief',
            'Restart lost the parent chat or the brief')
    finished('helper-unstarted-restart')
    mismatch = None
    try:
        ConnectedBroker._own_answer({'runId': 'helper-elsewhere', 'sessionId': thread}, parent, 'helper-elsewhere')
    except ConnectedError as exc:
        mismatch = exc
    require(mismatch is not None and mismatch.code == 'session_mismatch' and thread in mismatch.message and parent in mismatch.message,
            'A session mismatch did not come back typed, naming both ids')
    return {'threaded': threaded['sessionId'], 'thread': thread, 'unstarted': unstarted['sessionId'],
            'restartedAs': restarted['runId'], 'refusal': refused.code}


def _native_journey(root):
    from .orchestration_planner import instruction_file, execution_guidance, AUTONOMOUS_GUIDANCE, PLANNER_GUIDANCE, TURN_POLICY
    from . import chat_work
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    root.mkdir(parents=True)
    brief = 'Audit the inputs, create report.md and checklist.md, verify both files and deliver the results. Work on its own from a script.'
    require(execution_guidance(brief, False) == AUTONOMOUS_GUIDANCE, 'Script work received approval instructions')
    require(execution_guidance('Create an orchestration plan', True) == PLANNER_GUIDANCE, 'Explicit planning choice disappeared')
    require(execution_guidance('Create a plan but just do it', True) == AUTONOMOUS_GUIDANCE, 'Execute instruction lost to a plan request')
    path, digest = instruction_file(root, root, {'message': brief, '_approvalAvailable': False}, 'Complete the authorized local task.')
    require(AUTONOMOUS_GUIDANCE in path.read_text() and 'Once work_plan returns, STOP' not in path.read_text(), 'Native system instructions retained the approval trap')
    token = TURN_POLICY.set({'approvalAvailable': False})
    try:
        try:
            chat_work.call(None, 'agents.work_plan', {})
            raise AssertionError('An autonomous turn saved a dormant plan')
        except ValueError as error:
            require('Do the work yourself' in str(error), 'No-approver refusal lost the continuation instruction')
    finally:
        TURN_POLICY.reset(token)
    # The service bridge cannot rely on a child process's context variable.
    from types import SimpleNamespace
    host = SimpleNamespace(broker=lambda: SimpleNamespace(store=SimpleNamespace(latest=lambda chat:
        {'state': 'running', 'taskText': brief, 'approvalAvailable': False})))
    try:
        chat_work.call(host, 'agents.work_plan', {'mainChatId': 'external:neyvia:scratch:parent'})
        raise AssertionError('The service bridge saved an unattended plan')
    except ValueError as error:
        require('Continue the task yourself' in str(error), 'Bridge refusal lost the continuation instruction')
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(body)
            instructions = '\n'.join(str(m.get('content') or '') for m in body.get('messages', []) if m.get('role') in {'system', 'developer'})
            require(AUTONOMOUS_GUIDANCE in instructions and 'Once work_plan returns, STOP' not in instructions,
                    'The real Native SDK did not receive autonomous system instructions')
            tool_results = [m for m in body.get('messages', []) if m.get('role') == 'tool']
            if not tool_results:
                calls = [{'id': 'write-' + str(i), 'type': 'function', 'function': {'name': 'neyvia_workspace_write',
                          'arguments': json.dumps({'path': name, 'content': text, 'action_id': 'n6-write-' + str(i)})}}
                         for i, (name, text) in enumerate([('report.md', 'Inspected the inputs. Work completed in this chat.\n'), ('checklist.md', '- [x] Report written\n- [x] Checklist written\n')])]
                message, reason = {'role': 'assistant', 'content': None, 'tool_calls': calls}, 'tool_calls'
            else:
                message, reason = {'role': 'assistant', 'content': 'Done: report.md and checklist.md were written. Proof: both workspace.write receipts succeeded. Not done: None. Risks: None.'}, 'stop'
            response = {'id': 'finite-native', 'object': 'chat.completion', 'created': int(time.time()), 'model': 'finite-model',
                        'choices': [{'index': 0, 'message': message, 'finish_reason': reason}], 'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150}}
            if body.get('stream'):
                delta = {k: v for k, v in message.items() if v is not None}
                if delta.get('tool_calls'):
                    delta['tool_calls'] = [{'index': i, **call} for i, call in enumerate(delta['tool_calls'])]
                chunk = {**response, 'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': delta, 'finish_reason': reason}]}
                raw = ('data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n').encode()
                kind = 'text/event-stream'
            else:
                raw = json.dumps(response).encode(); kind = 'application/json'
            self.send_response(200); self.send_header('Content-Type', kind); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
    from .proof_ports import proof_port
    server = ThreadingHTTPServer(('127.0.0.1', proof_port(48469)), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), NEYVIA_PLAN_APPROVAL_AVAILABLE='0',
               N6_FIXTURE_KEY='local-fixture', OPENAI_AGENTS_DISABLE_TRACING='1')
    command = [sys.executable, '-m', 'grant_agent.neyvia_agent_cli', brief, '--root', str(root), '--control-root', str(root),
               '--session-id', 'n6-script', '--model', 'finite-model', '--base-url', f'http://127.0.0.1:{server.server_port}/v1',
               '--api-key-env', 'N6_FIXTURE_KEY', '--transport', 'chat-completions', '--instructions-file', str(path),
               '--permission-mode', 'workspace', '--allow-mutations', '--no-specialists', '--max-turns', '4', '--json']
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=90)
        (root / 'stdout.json').write_text(result.stdout)
        (root / 'stderr.txt').write_text(result.stderr)
        require(result.returncode == 0, 'Native SDK script failed: ' + result.stderr[-1600:])
        require((root / 'report.md').is_file() and (root / 'checklist.md').is_file(), 'Native agent did not execute its two writes: ' + result.stdout[-1200:])
        require(len(requests) >= 2, 'The real Native tool loop did not continue after tools')
        require(not list(root.glob('.agent_control/chat-work/*.json')), 'Script origin parked a plan')
        return {'nativeSdkExecuted': True, 'provider': 'deterministic loopback fixture', 'tokenizer': 'official o200k, hash-verified local cache', 'modelCalls': len(requests),
                'outputs': ['report.md', 'checklist.md'], 'instructionsSha256': digest, 'dormantPlanRefused': True, 'bridgePlanRefused': True}
    finally:
        server.shutdown(); server.server_close(); worker.join(timeout=2)


def _mod_journey(root):
    from .claude_code_host import _tools, RULES
    tools = _tools(root)
    names = {t['neyviaName'] for t in tools}
    require({'neyvia.session.new', 'neyvia.agents.state', 'neyvia.agents.message'} <= names, 'Mod lost chat controls')
    require({'neyvia.folder.resolve', 'neyvia.folder.observe', 'neyvia.session.change_folder'} <= names,
            'Mod lost folder preview, actual-run observation or next-turn folder correction')
    for name in ('neyvia.session.new', 'neyvia.folder.resolve'):
        schema = next(t['inputSchema'] for t in tools if t['neyviaName'] == name)
        require(set(schema['properties']['folderMode']['enum']) == {'none', 'match', 'new'},
                'Mod lost one of the three folder choices: ' + name)
    require('Planning is optional' in RULES and 'resourceNote' in RULES, 'Mod lost start-state and execution guidance')
    from .neyvia_workspace_tools import workspace_for
    from .connected_sessions.broker import ConnectedBroker
    folder = root / 'mod-launch'
    folder.mkdir()
    adapter = Adapter(folder)
    broker = ConnectedBroker(folder, adapters={'codex': adapter}, autostart=False)
    service = workspace_for(folder)
    try:
        with patch.object(service, 'broker', lambda: broker):
            started = service.launch({'app': 'codex', 'folder': str(folder), 'prompt': 'Mod starts a helper', 'requestId': 'mod-helper-start',
                                      'model': 'finite-model', 'effort': 'low'})
        run = started['run']
        require(run['sessionId'] and run['resourcePriority'] == 'background', 'A mod-launched helper displaced the owner or lost its chat')
        until(lambda: 'mod-helper-start' in adapter.runs)
        broker.stop(run['runId'])
        from .connected_sessions.dashboard import _row
        projection = _row({'id': run['sessionId']}, None,
                          {**run, 'resourceNote': 'Helpers are yielding', 'waiting': {'reason': 'resources', 'message': 'Waiting for dictation.'}}, None)
        require(projection['waiting']['message'] == 'Waiting for dictation.' and projection['resourceNote'], 'Mod dashboard hid the wait or priority explanation')
    finally:
        adapter.finish(); broker.close(); service.close()
    return {'toolPackLoaded': True, 'tools': len(tools), 'chatStateControls': True, 'folderToolsAndModes': True,
            'modHelperPriority': 'background', 'waitAndPriorityProjected': True}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(self_check(args.root), indent=2))
