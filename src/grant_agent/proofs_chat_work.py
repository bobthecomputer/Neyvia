"""Executable CL contracts for the ordinary chat's orchestration functions.

Disposable broker observations exercise state transitions, not a live-provider
claim. The separate live journey must carry provider and screenshot receipts.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace

from . import chat_work, chat_work_policy as policy, learning_results
from .ui_command_bus import bus_for

CONTRACTS = ('chat-work.options-before-dispatch', 'chat-work.resource-admission',
             'chat-work.stall-recovery', 'chat-work.compact-results', 'chat-work.caller-and-mod-parity', 'chat-work.cl-procedure', 'chat-work.worker-startup')


def require(condition, contract, message):
    if not condition:
        raise ValueError(contract + ': ' + message)


def _no_engine(*args, **kwargs):
    raise ImportError('No options engine here')


@contextmanager
def replace(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


def _packet():
    def option(identity, title):
        return {'id': identity, 'title': title, 'gain': 'A distinct method', 'cost': 'Needs inspection',
                'scores': {'quality': 3, 'effort': 1, 'risk': 1, 'novelty': 2}}
    return {'id': 'f' * 32, 'idea': 'Review one file serially', 'goal': 'Inspect two separate contracts',
            'original': option('original', 'Serial review'), 'alternatives': [option('practical', 'Split by ownership'), option('inventive', 'Compare observed boundaries')],
            'recommendation': 'practical', 'confidence': .7, 'reason': 'Independent ownership permits parallel inspection.'}


class ContractBroker:
    def __init__(self, root):
        self.root, self.runs, self.calls, self.messages = root, {}, [], []
        self.store = SimpleNamespace(active=lambda: [r for r in self.runs.values() if r['state'] in {'running', 'queued'}],
                                     run_binding=self.runs.get, connect=self._saved_runs, latest=self.latest_run)

    def _saved_runs(self):
        """The chats with a saved run: a tool call names its chat by the short id, and the broker finds the full one here."""
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE connected_session_runs (session_key TEXT)')
        db.executemany('INSERT INTO connected_session_runs VALUES (?)',
                       [('external:neyvia:contract:main',), *((run['sessionId'],) for run in self.runs.values())])
        return db

    def require_summary(self, identity):
        return SimpleNamespace(id=identity, cwd=str(self.root))

    def new(self, app, cwd, message, request, options, sender=None):
        self.calls.append(('new', request, options))
        self.messages.append(message)
        identity = 'run-' + str(len(self.calls))
        self.runs[identity] = {'runId': identity, 'sessionId': 'external:codex:contract:' + identity, 'state': 'running'}
        return self.runs[identity]

    def send(self, session, message, request, options, sender=None):
        row = self.new('codex', str(self.root), message, request, options)
        row['sessionId'] = session
        self.calls[-1] = ('send', request, options)
        return row

    def _adapter(self, app):
        # The native parent's live turn and saved turn ids; a contract chat has neither.
        return SimpleNamespace(_run_for=lambda chat: None, _turn_ids=lambda chat: [])

    def latest_run(self, session):
        return next((r for r in reversed(list(self.runs.values())) if r.get('sessionId') == session), None)

    def get_run(self, identity):
        return self.runs[identity]

    def read(self, session, limit=12):
        return {'items': [{'kind': 'assistant', 'data': {'text': 'Inspected ownership; evidence at manuals/memory.manual.json. ' * 300}}]}

    def _publish(self, event):
        self.calls.append(('projection', event, {}))

    def stop(self, identity):
        self.runs[identity]['state'] = 'cancelled'


def check_inline_plan(root):
    """Who writes what is settled before anyone starts, a hand-back stays a report, and only a main chat may plan."""
    from . import orchestration_planner as planner
    from .connected_sessions.model import Item
    from .neyvia_conversations import NeyviaConversationStore
    c = 'chat-work.inline-plan-contract'
    folder = Path(root) / 'inline-plan'
    (folder / 'src').mkdir(parents=True)

    def worker(identity, task, role='build', status='running'):
        return {'id': identity, 'role': role, 'task': task, 'status': status}

    def refused(workers, words):
        try:
            planner.validate(workers, folder)
        except ValueError as error:
            require(words in str(error), c, f'refused for another reason: {error}')
        else:
            raise ValueError(f'{c}: accepted a plan that should be refused: {words}')
    plan = [worker('1', 'Title: Parser\nFiles: src/a.py\nDone when: its test passes'),
            worker('2', 'Title: Reader\nFiles: src/b.py\nAfter: 1'), worker('3', 'Look around\nRead only: src', 'review')]
    scopes = planner.validate(plan, folder)
    require(scopes['1']['files'] == ['src/a.py'] and scopes['1']['title'] == 'Parser' and scopes['2']['needs'] == ['1']
            and scopes['3'] == {**scopes['3'], 'readOnly': True, 'files': []}, c, f'the plan was read differently: {scopes}')
    refused([worker('1', 'Files: src'), worker('2', 'Files: src/b.py')], 'both own')
    refused([worker('1', 'Files: src/a.py'), worker('2', 'Everything')], 'both own')
    refused([worker('1', 'Files: ../elsewhere.py')], 'outside the parent workspace')
    refused([worker('1', 'Files: src/*.py')], 'not globs')
    refused([worker('1', 'Files: src/a.py\nAfter: 2'), worker('2', 'Files: src/b.py\nAfter: 1')], 'cycle')
    refused([worker('1', 'Files: src/a.py\nAfter: 9')], 'unknown or self prerequisite')
    row = {'cwd': str(folder), 'workers': plan}
    require(planner.ready(row, plan[0]) and not planner.ready(row, plan[1]), c, 'a worker started before the one it needs')
    plan[0]['status'] = 'completed'
    require(planner.ready(row, plan[1]), c, 'a finished prerequisite still held its worker')
    report = planner.handoff('## Done\nParser written\n## Proof\nits test passed\n## Not done\nNone\n## Risks\nNone')
    require(report == {'done': 'Parser written', 'proof': 'its test passed', 'notDone': 'None', 'risks': 'None', 'complete': True,
                       'verified': False} and not planner.handoff('All fine')['complete'], c, f'a report became a result: {report}')
    store = NeyviaConversationStore(folder)
    store.create_conversation(conversation_id='parent', title='Parent')
    store.create_conversation(conversation_id='child', title='Child', metadata={'parentSessionId': 'parent'})
    words = {}
    for chat in ('parent', 'child'):
        path, digest = planner.instruction_file(folder, folder, {'conversationId': chat, '_approvalAvailable': True, 'message': 'Make a plan for this'}, 'Base.\r\n')
        words[chat] = path.read_text(encoding='utf-8')
        require(path.stem == digest and words[chat].startswith('Base.\n'), c, 'the instructions were not kept as they are')
    require(planner.PLANNER_GUIDANCE in words['parent'] and planner.PLANNER_GUIDANCE not in words['child'], c, 'a helper chat was told to plan')
    return [c]


def self_check():
    started_at = time.perf_counter()
    checks = []
    now = time.time()
    limits = {'limits': [{'app': 'codex', 'window': 'weekly', 'usedPercent': 20, 'at': now, 'resetsAt': now + 3600}]}
    c = CONTRACTS[1]
    require(policy.admission(limits, 'codex', 0, memory_gb=8, now=now)['allowed'], c, 'fresh reading refused')
    for readings, jobs, memory in ((limits, 2, 8), (limits, 0, 2), ({'limits': []}, 0, 8),
                                  ({'limits': [{**limits['limits'][0], 'at': now - 361}]}, 0, 8),
                                  ({'limits': [{**limits['limits'][0], 'usedPercent': 96}]}, 0, 8)):
        require(not policy.admission(readings, 'codex', jobs, memory_gb=memory, now=now)['allowed'], c, 'unsafe admission')
    require(policy.admission(limits, 'codex', 0, memory_gb=8, now=now)['limits'][0]['readAt'] == now, c, 'read time lost')
    checks.append(c)
    from .connected_sessions import live_limits
    with tempfile.TemporaryDirectory(prefix='neyvia-chat-work-cl-') as directory, \
            replace(live_limits, 'service_for', lambda root: SimpleNamespace(snapshot=lambda: limits)):
        root = Path(directory)
        # The real gateway contract below initializes capability services. Give it an explicitly disposable,
        # empty vault configuration so it never falls back to the repository's saved account broker.
        from .worker_wall import mark_walled
        from .proof_credential_guard import prepare_broker_fixture
        mark_walled(root)
        prepare_broker_fixture(root)
        broker = ContractBroker(root)
        service = SimpleNamespace(bus=bus_for(root), lock=threading.RLock(), broker=lambda: broker)
        work = chat_work.ChatWork(service)
        notices = []
        work.notice = lambda row, text, **kwargs: notices.append(text)
        work.start_monitor = lambda: None
        args = {'mainChatId': 'external:neyvia:contract:main', 'goal': 'Inspect two separate contracts',
                'idea': 'Review one file serially', 'requestId': 'cl-contract',
                'workers': [{'role': 'build', 'task': 'Inspect memory contracts'}, {'role': 'architecture', 'task': 'Inspect connected session contracts'}]}
        caller = chat_work.CALLER.set({'permissionMode': 'read-only', 'scope': 'main'})
        try:
            with replace(policy, '_compared', _no_engine):
                offered = work.plan(args)
                # The comparison is an extra: without it the plan is offered as written, says so and still waits for its yes.
                require(not broker.calls and offered['status'] == 'planned' and not offered.get('decisionId')
                        and offered['options']['status'] == 'ready' and 'No other ways were compared' in offered['message'], CONTRACTS[0], 'missing engine held the plan or dispatched it')
            with replace(policy, 'options', lambda *a, **kw: {'status': 'waiting', 'message': 'Still comparing'}):
                waiting = work.plan({**args, 'requestId': 'waiting'})
                held = work.control({'workId': waiting['id']})
                require(not broker.calls and not held.get('decisionId') and held['options']['status'] != 'ready', CONTRACTS[0], 'undecided plan bypassed')
            with replace(policy, 'options', lambda *a, **kw: {'status': 'ready', 'packet': _packet()}):
                plan = work.plan({**args, 'requestId': 'ready'})
            require(not broker.calls and notices and 'better way' in notices[0].lower(), CONTRACTS[0], 'planning launched workers or lost card: ' + str(notices)[:400] + ' ' + str(len(broker.calls)) + ' ' + str(plan.get('status')) + ' ' + str(plan.get('options'))[:300])
            checks.append(CONTRACTS[0])
            from .connected_sessions import live_limits
            with replace(live_limits, 'service_for', lambda root: SimpleNamespace(snapshot=lambda: limits)), replace(policy, 'free_memory_gb', lambda: 8):
                from .better_options import _path
                card_path = _path(root, _packet()['id'])
                saved_card = json.loads(card_path.read_text())
                saved_card['choice'] = 'original'
                card_path.write_text(json.dumps(saved_card))
                refused = False
                try:
                    work.control({'workId': plan['id'], 'choice': 'practical'})
                except ValueError:
                    refused = True
                require(refused and not broker.calls, CONTRACTS[0], 'operator card choice was overridden')
                started = work.control({'workId': plan['id']})
                require(started['approach']['title'] == 'Serial review', CONTRACTS[0], 'operator card choice was ignored')
                require(len(broker.calls) == 2 and {r[2]['model'].split('|')[-1] for r in broker.calls} == {'gpt-6.1-sol', 'gpt-6-astra'}, CONTRACTS[2], 'role routing failed: ' + str([(r[0], r[2].get('model')) for r in broker.calls]) + ' ' + str(started.get('message'))[:300])
                require(all(r[2]['permissionMode'] == 'read-only' for r in broker.calls), CONTRACTS[4], 'worker permissions escalated')
                first = started['workers'][0]['runId']
                broker.runs[first].update(state='interrupted', error='No output for 30 minutes, so Neyvia stopped this turn.')
                recovered = work.follow(plan['id'])
                require(len(broker.calls) == 3 and broker.calls[-1][0] == 'send' and 'Inspect existing work' in broker.messages[-1], CONTRACTS[2], 'watchdog was not resumed in context')
                resumed = recovered['workers'][0]['runId']
                broker.runs[resumed].update(state='interrupted', error='No output for 30 minutes, so Neyvia stopped this turn.')
                work.follow(plan['id'])
                require(len(broker.calls) == 3, CONTRACTS[2], 'recovery loop launched another worker')
                broker.runs[resumed].update(state='completed')
                second = started['workers'][1]['runId']
                broker.runs[second].update(state='cancelled')
                work.follow(plan['id'])
                require(len(broker.calls) == 3, CONTRACTS[2], 'cancellation resumed')
                done = work.follow(plan['id'])  # a cancelled worker stays cancelled; its plan settles without it
                require(done['status'] in {'completed', 'needs_attention'} and done['workers'][0]['status'] == 'completed' and done['workers'][1]['status'] == 'cancelled' and all(len(w['summary']) <= 700 for w in done['workers']), CONTRACTS[3], 'handback unbounded or missing: ' + str(done['status']) + ' ' + str([(w['status'], len(w['summary'])) for w in done['workers']]))
                require('items' not in json.dumps(done) and not done['outcomeVerified'], CONTRACTS[3], 'transcripts or false proof in main context')
                stored = learning_results.read(root, decision_id=done['decisionId'])
                require(stored and any(o['kind'] == 'acted' for o in stored[0]['outcomes']), CONTRACTS[3], 'shared outcome receipt absent')
                restarted = chat_work.ChatWork(service)
                require(restarted.view(restarted.load(plan['id']))['status'] == done['status'], CONTRACTS[3], 'state lost on reload')
            checks += [CONTRACTS[2], CONTRACTS[3]]
            wrong = chat_work.CALLER.set({'scope': 'other-chat'})
            try:
                refused = False
                try:
                    work.load(plan['id'])
                except PermissionError:
                    refused = True
                require(refused, CONTRACTS[4], 'other chat could control work')
            finally:
                chat_work.CALLER.reset(wrong)
            # Actual production registry and gateway tool invocation; no provider launch.
            from .neyvia_gateway import NeyviaToolGateway
            gateway = NeyviaToolGateway(root, action_scope='main', managed_capabilities=False)
            from .neyvia_workspace_tools import workspace_for

            @contextmanager
            def in_this_folder():
                app = os.environ.pop('NEYVIA_UI_BACKEND_URL', None)  # with an app address the call belongs to that app, not to this folder
                try:
                    with replace(workspace_for(gateway.root), 'broker', lambda: broker):  # the same stand-in the calls above used
                        yield
                finally:
                    if app is not None:
                        os.environ['NEYVIA_UI_BACKEND_URL'] = app
            with in_this_folder():
                receipt = gateway.call_native('neyvia.agents.work_state', {'workId': plan['id']})
            require(receipt.get('ok') and receipt.get('result', {}).get('id') == plan['id'], CONTRACTS[4], 'native tool call failed')
            from .claude_code_host import _tools
            names = {r['neyviaName'] for r in _tools(root)}
            require(all('neyvia.' + n in names for n in chat_work.NAMES), CONTRACTS[4], 'Claude mod route missing')
            import runpy
            plugin = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'plugins/neyvia/mcp/neyvia_mcp.py'))
            class LocalModTransport:
                def request(self, path, body=None, timeout=30):
                    if path.endswith('/catalog'):
                        return {'ok': True, 'data': {'tools': _tools(root)}}
                    if path.endswith('/tool'):
                        with in_this_folder():
                            return {'ok': True, 'data': gateway.call_native(body['tool'], body.get('args', body.get('arguments', {})))}
                    raise ValueError('Unexpected mod transport route')
            mod = plugin['Server'](LocalModTransport())
            mod.tools()
            answer = mod.call('agents_work_state', {'workId': plan['id']})
            require(not answer.get('isError') and plan['id'] in str(answer), CONTRACTS[4], 'real mod tool invocation failed')
            # Persist and project a real ordinary-chat summary and Better way card.
            from .neyvia_conversations import NeyviaConversationStore
            from .connected_sessions.neyvia_items import turn_items
            conversations = NeyviaConversationStore(service.bus.root)  # the store the service writes notices to
            conversations.create_conversation(conversation_id='main', title='CL main chat')
            chat_work.ChatWork(service).notice(work.load(plan['id']), 'Worker reports: reviewed the contract.', options=_packet())
            turns = conversations.get_conversation_page('main', turn_limit=10)['turns']
            items, _ = turn_items(turns[-1], 0, None, [])
            require(any(i.kind == 'assistant' and i.data.get('options') for i in items), CONTRACTS[3], 'main chat did not project the existing options card')
            checks.append(CONTRACTS[4])
            from .cl.protocol import Protocol
            workspace_for(root)._chat_work = work
            workspace_for(service.bus.root)._chat_work = work  # same work whichever state root the gateway resolves
            mutable = NeyviaToolGateway(root, allow_mutations=True, permission_mode='full-access', action_scope='main', managed_capabilities=False)
            protocol = Protocol(mutable, lazy_manuals=True)
            cl_args = {**args, 'requestId': 'cl-procedure'}
            lines = 'G: agents.work_state(mainChatId=' + repr(args['mainChatId']) + ', requestId="cl-procedure")["status"] == "planned"\n'
            lines += 'run main-chat-work.plan(' + ', '.join(k + '=' + repr(v) for k,v in cl_args.items()) + ')\ndone()'
            with replace(policy, 'options', lambda *a, **kw: {'status': 'ready', 'packet': _packet()}), in_this_folder():
                cl_result = protocol.run(lines, action_id='chat-work-cl-procedure')
            require(protocol.completion().get('doneStatus') == 'ok', CONTRACTS[5], 'CL procedure failed: ' + ' | '.join(__import__('re').findall(r"'(?:error|message|detail)': '([^']{1,300})", str(cl_result)))[:1500] + ' ... ' + str(cl_result)[-400:])
            from .connected_sessions.neyvia import NeyviaAdapter
            adapter = NeyviaAdapter(SimpleNamespace(root=root, neyvia_mcp=SimpleNamespace(conversations=conversations)))
            payload = adapter._payload('main', 'Continue this normal chat', 'read-only', [],
                ('codex', 'openai-codex', 'gpt-6.1-sol', 'medium'), str(root),
                conversations.get_conversation('main'), ('user-proof', 'answer-proof'), '2026-10-23T01:00:00Z')
            require(chat_work.MAIN_CHAT_GUIDANCE in payload['systemContext'] and payload['route']['role'] == 'executor',
                    CONTRACTS[5], 'normal chat payload lost guidance or changed its existing route')
            checks.append(CONTRACTS[5])
            from .continuity_capsule import prepare_direct, preserve_direct
            def no_history(*args):
                raise AssertionError('Unmaterialized thread has no history to read')
            fresh_owner = SimpleNamespace(state_root=root, _load_turns=no_history)
            fresh_run = SimpleNamespace(session_id='new-empty-thread', thread_id='new-empty-thread')
            prepared = prepare_direct(fresh_owner, fresh_run, root, 'Read a real manual', [{'type': 'text', 'text': 'Read a real manual'}], fresh=True)
            require(fresh_run.continuity is not None and prepared, CONTRACTS[6], 'new worker did not retain initial continuity')
            # A resumed chat is sent without walking its history first. Compaction needs the history, so it stops there
            # when that cannot be read, instead of hiding it.
            resumed_run = SimpleNamespace(session_id='existing-history', thread_id='existing-history')
            prepared = prepare_direct(fresh_owner, resumed_run, root, 'Continue', [{'type': 'text', 'text': 'Continue'}])
            require(resumed_run.continuity is not None and prepared, CONTRACTS[6], 'resumed worker did not retain its continuity')
            refused = False
            try:
                preserve_direct(SimpleNamespace(state_root=root, _load_turns=no_history, _sid=str), 'existing-history', root)
            except AssertionError:
                refused = True
            require(refused, CONTRACTS[6], 'history failure before a compaction was silently hidden')
            privileged = chat_work.CALLER.set({'permissionMode': 'full-access', 'scope': 'main'})
            try:
                retry_plan = work.control({'workId': chat_work.results.key([args['mainChatId'], 'cl-procedure'])})
                for worker in retry_plan['workers']:
                    broker.runs[worker['runId']].update(state='failed', error='Observed startup failure')
                work.follow(retry_plan['id'])
                before = len([c for c in broker.calls if c[0] == 'new'])
                retried = work.control({'workId': retry_plan['id'], 'action': 'retry'})
                require(all(w['retries'] == 1 for w in retried['workers']) and len([c for c in broker.calls if c[0] == 'new']) == before + 2,
                        CONTRACTS[6], 'explicit retry did not retain the two frozen worker roles')
            finally:
                chat_work.CALLER.reset(privileged)
            checks.append(CONTRACTS[6])
            checks += check_inline_plan(root)
            page = {'items': [{'kind': 'assistant', 'data': {'text': 'I will inspect it'}},
                              {'kind': 'assistant', 'data': {'text': 'Observed 10 contracts.\n```neyvia-options\n{\"disposition\":\"original\"}\n```'}}]}
            handback = chat_work._handback(page)  # the four-section handoff, at most 683 characters
            require(handback.startswith('Done: Observed 10 contracts.') and 'neyvia-options' not in handback and 'I will' not in handback and len(handback) <= 683, CONTRACTS[3], 'worker protocol or promises leaked into the handback')
            extra = {'status': 'ready', 'packet': _packet(), 'engine': {'rawTranscript': 'large-engine-internals'}}
            extra['packet']['alternatives'][0]['judgeScores'] = {'allReceipts': 'large-engine-internals'}
            require('large-engine-internals' not in json.dumps(chat_work._options_for_chat(extra)), CONTRACTS[3], 'engine internals filled main context')
            from .cue_memory import MemoryContext
            from . import memory_recall
            context = MemoryContext(root=root, owner='admin', project_path=root/'default-control-project')
            def scoped_recall(bound, situation, **kwargs):
                require(bound.owner == 'admin' and bound.project_path == root, CONTRACTS[0], 'host memory scope did not follow the stored main workspace')
                return {'selected': [{'id': 'scoped-memory-id'}], 'reason': 'LAYA unavailable; using visible local fallback.', 'section': 'A bounded advisory memory.', 'given': []}
            owner = chat_work.CALLER.set({'permissionMode': 'read-only', 'scope': 'http-owner:fixture', 'ownerChannel': True, 'memory': context})
            try:
                with replace(memory_recall, 'recall', scoped_recall), replace(policy, 'options', lambda *a, **kw: {'status': 'ready', 'packet': _packet()}):
                    memory_plan = work.plan({**args, 'requestId': 'owner-memory'})
                require('scoped-memory-id' in memory_plan['memoryIds'] and 'LAYA unavailable' in memory_plan['memoryNote'], CONTRACTS[0], 'shared memory fallback disappeared')
            finally:
                chat_work.CALLER.reset(owner)
            # The plan as a team: harnesses, board, merge desk, lessons, rescope, small requests (proofs_chat_work_team).
            from . import proofs_chat_work_team
            team_limits = {'limits': [*limits['limits'], {'app': 'claude-code', 'window': 'weekly', 'usedPercent': 12, 'at': now, 'resetsAt': now + 3600}]}
            with replace(live_limits, 'service_for', lambda root: SimpleNamespace(snapshot=lambda: team_limits)), replace(policy, 'free_memory_gb', lambda: 8):
                checks += proofs_chat_work_team.check(root, work, broker, team_limits)
        finally:
            chat_work.CALLER.reset(caller)
    return {'ok': True, 'contracts': checks, 'measurements': {'durationMs': round((time.perf_counter()-started_at)*1000, 2), 'maxWorkerSummaryChars': max(len(w['summary']) for w in done['workers']), 'visibleTaskChars': max(len(w['task']) for w in done['workers']), 'compactViewBytes': len(json.dumps(done).encode()), 'workerLaunches': 2, 'stallResumes': 1, 'pollSeconds': 15, 'productionStallSeconds': 1800}, 'boundary': 'Disposable CL observations and real native gateway call; live two-worker journey separately required.'}


if __name__ == '__main__':
    print(json.dumps(self_check(), indent=2))
