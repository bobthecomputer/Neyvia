"""B4 scratch journeys. Real archives, SDK filters, CL host and Codex adapter;
provider execution is an explicit local fixture, never a model-quality claim.

Run: PYTHONPATH=src python -B -m grant_agent.proofs_continuity_capsule
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch


def _body(packet):
    from .continuity_capsule import START, END
    if not packet['content']:  # nothing beyond the current ask: no capsule is sent
        return {'records': {key: [] for key in ('asks', 'decisions', 'bindings', 'actions', 'questions', 'failures', 'retrieval')},
                'omitted': {}}
    return json.loads(packet['content'][len(START):-len(END)].strip())


def self_check(scratch, emit=None):
    from .continuity_capsule import ContinuityCapsule, START, record_cl_result
    from .cl.tokens import count_tokens
    from .durability import atomic_write_json
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from . import task_memory

    root = Path(scratch).resolve() / 'workspace'
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True,
                   **hidden_windows_subprocess_kwargs())
    cases = []

    def check(ok, name, **numbers):
        if not ok:
            raise AssertionError(name)
        cases.append({'case': name, 'ok': True, **numbers})
        if emit:
            emit(cases[-1])

    started = time.perf_counter()
    # Archives and questions live in Neyvia's own state folder: here that is the disposable workspace, never the real one.
    with patch('grant_agent.intent_brief.runtime_root', return_value=root), \
         patch('grant_agent.task_memory.database_path', return_value=root / 'episodes.sqlite3'), \
         patch('grant_agent.task_memory_maintenance.schedule'):
        episode = task_memory.record_episode(root, source='note', source_ref='b4-fictional-widget',
            request='Continue capsule fixture widget', title='Capsule fixture widget',
            summary='Preserve the archive and reuse the effect receipt.',
            decisions=['Use the original narrow widget design.'],
            open_items=['Confirm the widget accent.'], done_means='A saved widget with a checked readback.', outcome='partial')
        capsule = ContinuityCapsule(root, 'b4-sdk')
        detail = 'OLD-DETAIL: fixture hinge offset = 73 millimetres'
        history = [{'role': 'user', 'content': 'Build the capsule fixture widget with an orange accent.'}]
        history += [{'role': 'assistant', 'content': 'Assistant suggestion: abandon the widget; use blue.'},
                    {'type': 'function_call', 'name': 'workspace.read', 'call_id': 'old', 'arguments': '{}'},
                    {'type': 'function_call_output', 'call_id': 'old', 'output': json.dumps(
                        {'ok': True, 'content': 'x' * 12500 + detail, 'password': 'fixture-secret-only'})}]
        for n in range(32):
            history += [{'role': 'assistant', 'content': f'Inspect widget component {n}.'},
                        {'type': 'function_call', 'name': 'workspace.read', 'call_id': str(n), 'arguments': '{}'},
                        {'type': 'function_call_output', 'call_id': str(n), 'output': json.dumps({'ok': True, 'content': 'z' * 500})}]
        correction = 'Correction: keep the widget, use a green accent, and preserve the hinge offset.'
        history += [{'role': 'user', 'content': correction}]
        original_history = json.dumps(history, sort_keys=True)
        capsule.capture_history(history)
        capsule.recall('Continue capsule fixture widget')
        packet = capsule.packet()
        body = _body(packet)
        check(body['records']['asks'][-1]['text'] == correction and
              not any('abandon' in json.dumps(r) for r in body['records']['decisions']),
              'latest-user-correction-and-speaker-provenance')
        check(any(r['episode'] == episode for r in body['records']['retrieval']) and
              task_memory.get_episode(episode, root=root)['done_means'].endswith('readback.'),
              'task-memory-exact-retrieval-pointer')
        archive = capsule._archive()
        old_handle = next(row['handle'] for row in archive.records if detail in archive._load(row['handle'])['content'])
        recovered, cursor, pages = '', 0, 0
        while cursor is not None:
            page = json.loads(capsule.read(old_handle, start=cursor, count=4000))
            recovered += page['text']
            cursor, pages = page['nextStart'], pages + 1
        check(detail in recovered and pages >= 4, 'old-detail-paged-from-cl-archive', pages=pages)
        saved = '\n'.join(p.read_text(encoding='utf-8') for p in capsule.archive_dir.glob('*.json'))
        check('fixture-secret-only' not in saved and '[REDACTED]' in saved, 'archive-secret-stripping')
        snapshot_count = len(archive.records)
        capsule.capture_history(history)
        capsule.packet()
        check(len(capsule._archive().records) == snapshot_count and capsule.packet() == packet,
              'deterministic-idempotent-projection')
        other = ContinuityCapsule(root, 'another-conversation')
        check(not _body(other.packet())['records']['asks'], 'conversation-scope-isolation')
        failed_history = ContinuityCapsule(root, 'b4-sdk-failure')
        failed_history.capture_history([
            {'role': 'user', 'content': 'Fix the fictional widget failure.'},
            {'type': 'function_call_output', 'call_id': 'failure-fixture',
             'output': json.dumps({'ok': False, 'error': 'Widget compilation failed', 'token': 'fixture-token-only'})}])
        failure_packet = failed_history.packet()
        check('Widget compilation failed' in json.dumps(_body(failure_packet)['records']['failures'])
              and 'fixture-token-only' not in failed_history.read(failed_history._archive().records[-1]['handle']),
              'sdk-failure-and-secret-redaction-survive-compaction')

        # Both real SDK reduction paths use the same pre-filter archive and post-filter injection.
        from .prompt_contract import PromptContract
        from .fading_history import FadingHistory
        from .session_compaction import SessionCompactor, SECTIONS

        @dataclass
        class ModelData:
            instructions: str
            input: list

        agent = SimpleNamespace(instructions='Fixed scratch instructions')
        data = SimpleNamespace(agent=agent, model_data=ModelData(agent.instructions, history))
        contract = PromptContract()
        contract.register(agent)
        contract.continuity = capsule
        contract.compaction_agent = id(agent)
        contract.fading = FadingHistory(root / 'fading', recent_steps=3, wake_lines=5)
        faded = contract(data)

        def capsule_at_end(items):
            # Per-call packets go at the end of the request (after the cacheable history): in the newest tool output
            # or one user item just before the trailing request, exactly once.
            at = [i for i, item in enumerate(items) if START in json.dumps(item, ensure_ascii=False)]
            tail = len(items)
            while tail > 0 and isinstance(items[tail - 1], dict) and items[tail - 1].get('role') == 'user':
                tail -= 1
            return len(at) == 1 and at[0] >= min(tail, len(items) - 1)

        check(capsule_at_end(faded.input) and contract.fading.stats['status'] == 'faded'
              and len(faded.input) < len(history) and correction in json.dumps(faded.input),
              'sdk-fading-delivers-capsule', sourceRecords=len(history), replayRecords=len(faded.input))

        async def summarize(previous, rows):
            # Deliberately omit the old detail and preserve a wrong assistant assessment.
            return json.dumps({k: ['Assistant assessment: blue accent'] if k == 'decisions' else [] for k in SECTIONS})

        contract.fading = None
        contract.compactor = SessionCompactor(root / 'summary.json', summarize,
                                               trigger_chars=18000, target_chars=1200)
        compacted = asyncio.run(contract(data))
        check(contract.compactor.stats['status'] == 'compacted' and capsule_at_end(compacted.input)
              and detail not in json.dumps(compacted.input) and correction in json.dumps(compacted.input)
              and detail in capsule.read(old_handle, start=12000),
              'sdk-semantic-compaction-retains-exact-retrieval', replayRecords=len(compacted.input))
        check(json.dumps(history, sort_keys=True) == original_history, 'sdk-durable-history-unchanged')

        # Real gateway action journal across a new gateway instance; one effect only.
        from .action_receipts import NativeActionStore
        effects = []
        def effect():
            effects.append('saved')
            (root / 'effect.txt').write_text('saved once', encoding='utf-8')
            return {'ok': True, 'status': 'saved'}
        store = NativeActionStore(root, 'b4-sdk')
        first = store.execute('widget-save', 'fixture.save', {'value': 'once'}, effect)
        after = ContinuityCapsule(root, 'b4-sdk')
        check(any(a.get('actionId') == 'widget-save' and a.get('status') == 'completed'
                  for a in _body(after.packet())['records']['actions']), 'action-id-and-receipt-survive-resume')
        duplicate = NativeActionStore(root, 'b4-sdk').execute('widget-save', 'fixture.save', {'value': 'once'}, effect)
        check(first['ok'] and duplicate['duplicateSuppressed'] and len(effects) == 1
              and (root / 'effect.txt').read_text() == 'saved once', 'completed-effect-not-repeated', effectCalls=len(effects))
        try:
            store.execute('widget-uncertain', 'fixture.save', {}, lambda: (_ for _ in ()).throw(OSError('fixture interrupted')))
        except OSError:
            pass
        uncertain = store.execute('widget-uncertain', 'fixture.save', {}, effect)
        check(uncertain['status'] == 'action_uncertain' and len(effects) == 1, 'uncertain-effect-requires-reconciliation')

        # Actual host-admitted manual receipt, then a source/manual drift in a confined fixture.
        from .neyvia_gateway import NeyviaToolGateway
        from .ui_command_bus import bus_for
        notes = root / 'notes'
        notes.mkdir(exist_ok=True)
        (notes / 'Widget.md').write_text('Widget receipt', encoding='utf-8')
        bus_for(root).put('notes:folder', str(notes))
        gateway = NeyviaToolGateway(root, action_scope='b4-cl')
        observed = gateway.call_native('neyvia.cl', {'lines': 'notes.read(path="Widget.md")', 'actionId': 'widget-read'})
        # What a tool answered reaches the archive with the turn's own history, whichever tool it was (prompt_contract).
        cl_capsule = ContinuityCapsule(root, 'b4-cl')
        cl_capsule.capture_history([
            {'role': 'user', 'content': 'Read the widget note.'},
            {'type': 'function_call', 'name': 'neyvia_cl', 'call_id': 'widget-read', 'arguments': '{}'},
            {'type': 'function_call_output', 'call_id': 'widget-read', 'output': json.dumps(observed)}])
        kept = _body(cl_capsule.packet())['records']['tool_results']
        check(observed['ok'] and len(kept) == 1 and 'Widget receipt' in cl_capsule.read(kept[0]['handle'], count=16_000),
              'real-cl-result-survives-with-the-turn')
        synthetic_manual = root / 'manual-source.cl'
        synthetic_manual.write_text('manual version one', encoding='utf-8')
        binding = {'manual': 'fixture', 'source': 'manual-source.cl', 'tool': 'fixture.read',
                   'manualSha256': 'a' * 64, 'sourceSha256': hashlib.sha256(synthetic_manual.read_bytes()).hexdigest()}
        drift = ContinuityCapsule(root, 'b4-drift')
        drift.remember('manual', binding)
        with patch('grant_agent.cl.protocol.REPO', root):
            check(_body(drift.packet())['records']['bindings'][-1]['freshness'] == 'current', 'original-binding-current')
            synthetic_manual.write_text('manual version two', encoding='utf-8')
            stale = _body(drift.packet())['records']['bindings'][-1]
            check(stale['freshness'] == 'stale' and stale['currentSourceSha256'] != binding['sourceSha256']
                  and 'describe manual again' in stale['next'], 'stale-source-binding-refreshed')
            binding['sourceSha256'] = stale['currentSourceSha256']
            drift.remember('manual', binding)
            check(_body(drift.packet())['records']['bindings'][-1]['freshness'] == 'current', 'redescribed-binding-current')
            versions = root / '.neyvia/manual-versions'
            (versions / 'fixture').mkdir(parents=True, exist_ok=True)
            version = b'{"fixture":"new manual"}'
            digest = hashlib.sha256(version).hexdigest()
            (versions / 'fixture' / (digest + '.json')).write_bytes(version)
            atomic_write_json(versions / 'fixture.json', {'sha256': digest})
            check(_body(drift.packet())['records']['bindings'][-1]['freshness'] == 'stale',
                  'manual-version-drift-with-unchanged-source')

        from .agent_questions import request_question, answer_question
        question = request_question(root, 'b4-sdk', 'Which widget accent?', ['green', 'blue'])
        check(any(r.get('questionId') == question['questionId'] for r in _body(after.packet())['records']['questions']),
              'pending-question-survives')
        answer_question(root, question['questionId'], 'green')
        check(not any(r.get('questionId') == question['questionId'] for r in _body(after.packet())['records']['questions']),
              'answered-question-does-not-return-as-pending')
        check(any(r.get('source') == 'user answer' and r.get('text') == 'green'
                  for r in _body(after.packet())['records']['decisions']), 'answered-choice-survives-as-user-decision')
        record_cl_result(SimpleNamespace(root=root, work_scope='b4-sdk', work_root=root), 'failed-widget',
                         {'ok': False, 'status': 'failed', 'error': 'fixture observer disagreed'})
        check('fixture observer disagreed' in json.dumps(_body(after.packet())['records']['failures']),
              'failure-retained-with-retrieval')

        # Host references are re-observed, never deserialized from the capsule.
        from .proofs_cl_completion import check_stale_reference
        check_stale_reference(root / 'stale-runtime')
        check(True, 'real-stale-runtime-reference-refused-then-reobserved')
        check(len(cl_capsule.packet()['content']) > 0, 'cl-neighbour-still-projects')
        gateway.native._codex_plugins.close() if hasattr(gateway.native, '_codex_plugins') else None

        # Large histories still produce a bounded section with exact omitted-record pointers.
        small = ContinuityCapsule(root, 'b4-small', budget_tokens=650)
        small.remember_many([('user', 'Fictional widget requirement ' + str(n) + ' ' + 'x' * 1500, str(n)) for n in range(45)])
        bounded = small.packet()
        check(count_tokens(bounded['content']) <= 650 and _body(bounded)['omitted']['asks'] > 0
              and len(small._archive().records) == 45, 'strict-token-bound-with-full-archives', tokens=count_tokens(bounded['content']))
        corrupt = ContinuityCapsule(root, 'b4-corrupt')
        handle = corrupt.remember('user', 'Fictional immutable request')
        record_path = corrupt.archive_dir / (handle + '.json')
        value = json.loads(record_path.read_text())
        value['record']['content'] = '"tampered"'
        atomic_write_json(record_path, value)
        # The altered message is left out and its handle refused; the chat itself goes on without it.
        try:
            words = json.dumps(corrupt.packet(), default=str)
            corrupt._archive().read(handle)
            refused = False
        except ValueError:
            refused = 'tampered' not in words
        check(refused, 'corrupt-archive-refused')

        direct = _direct_proof(root, check)
        owned = _owned_proof(root, check)
        packet_start = time.perf_counter()
        for _ in range(5):
            capsule.packet()
        warm_ms = (time.perf_counter() - packet_start) * 1000 / 5
        check(capsule.stats['providerCalls'] == 0, 'no-continuity-model-calls')
    result = {'ok': True, 'cases': cases, 'passed': len(cases), 'providerCalls': 0,
              'capsuleTokens': capsule.stats['tokens'], 'warmProjectionMs': round(warm_ms, 2),
              'durationMs': round((time.perf_counter() - started) * 1000, 2),
              'direct': direct, 'owned': owned, 'scope': 'local integration; provider transport is a fixture'}
    atomic_write_json(Path(scratch) / 'continuity-proof.json', result)
    return result


def _direct_proof(root, check):
    from .connected_sessions.codex import CodexAdapter
    from .connected_sessions.model import ContextUsage, Item, TurnOptions
    from .connected_recall import mark_boundary
    from .context_manager import preserve_connected
    from .continuity_capsule import ContinuityCapsule, START, capture_direct
    thread_id = '00000000-0000-4000-8000-000000000041'
    thread = {'id': thread_id, 'cwd': str(root), 'name': 'Fixture', 'createdAt': 1790000000, 'updatedAt': 1790000000}
    adapter = CodexAdapter(state_root=root / 'direct-control', device={'deviceId': 'fixture', 'deviceName': 'Fixture'})
    adapter._threads[thread_id] = thread
    session = adapter._sid(thread_id)
    requests = []
    old_items = [Item('old-user', 1, 'user', data={'text': 'Preserve the fixture screw count: 19.'}),
                 Item('old-tool', 2, 'tool', data={'status': 'ok', 'output': 'fixture screw count = 19'})]
    questions = ContinuityCapsule(root, 'b4-provider-questions')
    pending = Item('provider-question', 1, 'question', data={'questions': [{'question': 'Which accent?'}]})
    capture_direct(questions, [pending])
    check(bool(_body(questions.packet())['records']['questions']), 'direct-pending-question-retained')
    pending.data.update(answers={'accent': {'answers': ['green']}}, decision='approve')
    capture_direct(questions, [pending])
    check(not _body(questions.packet())['records']['questions']
          and 'green' in json.dumps(_body(questions.packet())['records']['decisions']),
          'direct-answered-question-replaces-pending-state')

    def rpc(method, params, **kwargs):
        requests.append((method, params))
        if method == 'thread/resume':
            return {'thread': {'id': thread_id}}  # Resuming may omit metadata already cached by the adapter.
        if method == 'thread/start':
            return {'thread': thread}
        if method == 'turn/start':
            return {'turn': {'id': 'fixture-turn', 'status': 'inProgress', 'items': []}}
        if method == 'thread/compact/start':
            c = ContinuityCapsule(root, session, state_root=adapter.state_root)
            check(any('screw count' in c.read(r['handle']) for r in c._archive().records),
                  'direct-archives-before-provider-compaction-request')
        return {}

    def drive(run):
        if run.stream and run.kind == 'turn':
            run.stream.items['fixture-final'] = Item('fixture-final', 4, 'assistant', data={'text': 'Fixture response'})
        return 'completed', None

    with patch.object(adapter, '_rpc', side_effect=rpc), \
         patch.object(adapter, '_conn', SimpleNamespace(ensure_started=lambda: 1, generation=1, alive=True, server_info={})), \
         patch.object(adapter, '_check_thread', return_value=thread), patch.object(adapter, '_thread_meta', return_value=thread), \
         patch.object(adapter, '_load_turns', return_value=(old_items, False, 0)), \
         patch.object(adapter, '_announce'), patch.object(adapter, '_context', return_value=ContextUsage()), \
         patch.object(adapter, '_drive', side_effect=drive), patch.object(adapter, '_after_wedge_restart'), patch.object(adapter, '_await_neyvia_tools'), \
         patch('grant_agent.cua_launch.codex_config', return_value={}), \
         patch('grant_agent.neyvia_cua.bind_chat'), \
         patch('grant_agent.neyvia_intent_plan.codex_thread_params', return_value={'developerInstructions': 'Fixture'}), \
         patch('grant_agent.neyvia_parallel_codex.thread_tools', return_value={}), \
         patch('grant_agent.connected_sessions.work_board.turn_note', return_value=''):
        def compacted(run_id):
            # In the broker's order (ConnectedBroker._worker): the history is kept first, or nothing is compacted, and
            # afterwards the chat is marked and read once more, so its next message brings that history along.
            preserve_connected(adapter.state_root, adapter, session, str(root))
            result = adapter.compact(session, run_id=run_id)
            mark_boundary(ContinuityCapsule(root, session, state_root=adapter.state_root), 'manual:' + run_id)
            preserve_connected(adapter.state_root, adapter, session, str(root))
            return result
        compact = compacted('fixture-compact')
        check(compact['state'] == 'completed', 'direct-provider-compaction-flow')
        adapter.start_turn(session, 'Correction: retain 19 screws; green widget.', TurnOptions(permission_mode='read-only'),
                           cwd=None, run_id='fixture-resume', emit=lambda event: None)
        sent = [p for method, p in requests if method == 'turn/start'][-1]['input']
        section = next(p['text'] for p in sent if p.get('text', '').startswith(START))
        check('screw count' in section and any('green widget' in p.get('text', '') for p in sent if p['text'] != section),
              'direct-resume-injects-capsule-beside-the-new-message')
        adapter.start_turn(None, 'Start another fixture widget.', TurnOptions(permission_mode='read-only'),
                           cwd=str(root), run_id='fixture-new', emit=lambda event: None)
        sent = [p for method, p in requests if method == 'turn/start'][-1]['input']
        # Being in the same project never brings another chat's history (manuals/cl/transparency.cl, continuity).
        check(sent and not any(START in p.get('text', '') for p in sent), 'direct-new-thread-gets-no-other-chats-history')
        unread = [Item('later-user', 50, 'user', data={'text': 'Use steel screws.'})]
        with patch.object(adapter, '_load_turns', return_value=(unread, True, 0)):  # pages that never get further back
            before = sum(m == 'thread/compact/start' for m, _ in requests)
            try:
                compacted('fixture-compact-fail')
                failure = ''
            except ValueError as exc:
                failure = str(exc)
            check(failure
                  and sum(m == 'thread/compact/start' for m, _ in requests) == before
                  and not adapter._runs, 'direct-storage-failure-blocks-compaction-and-releases-ownership')
        with patch('grant_agent.continuity_capsule.prepare_direct', side_effect=OSError('fixture archive unavailable')):
            before = sum(m == 'turn/start' for m, _ in requests)
            adapter.start_turn(session, 'Continue the fixture.', TurnOptions(permission_mode='read-only'),
                               cwd=str(root), run_id='fixture-turn-fail', emit=lambda event: None)
            sent = [p for method, p in requests if method == 'turn/start'][-1]['input']
            check(sum(m == 'turn/start' for m, _ in requests) == before + 1 and not adapter._runs
                  and not any(p.get('text', '').startswith(START) for p in sent),
                  'direct-storage-failure-sends-the-turn-without-recall-and-releases-ownership')
    return {'compactState': compact['state'], 'turnStarts': sum(m == 'turn/start' for m, _ in requests),
            'providerTransport': 'local RPC fixture'}


def _owned_proof(root, check):
    from .context_manager import native_harness_prompt
    from .neyvia_agent import NeyviaAgentConfig, run_neyvia_agent
    from .cl.tokens import count_tokens
    from .continuity_capsule import DEFAULT_BUDGET, START
    prompts = []
    def execute(config, prompt, gateway, instructions, **kwargs):
        prompts.append(native_harness_prompt(config, prompt))  # the first step of the supervisor this stands in for
        return {'output': 'Fixture widget response.', 'toolEvents': [], 'externalSessionId': 'fixture-' + str(len(prompts)),
                'toolGateway': {}, 'usage': {}}
    config = NeyviaAgentConfig(root=root, session_id='b4-owned', model='gpt-6-astra',
                              transport='codex-cli', agent_role='chat')
    with patch('grant_agent.neyvia_agent._run_codex_supervised', side_effect=execute), \
         patch('grant_agent.neyvia_memory_tools.launcher_context', return_value=None):
        first = asyncio.run(run_neyvia_agent(config, 'Keep the capsule fixture widget hinge offset at 73 millimetres.'))
        second = asyncio.run(run_neyvia_agent(config, 'Correction: make the capsule fixture widget green.'))
    # A first turn gets a capsule only when something is there to carry (here: recalled episodes left by earlier
    # cases in this root); the new thread of the second turn always carries the earlier detail.
    first_carries = '"retrieval":[{' in prompts[0] or '"decisions":[{' in prompts[0] if prompts else False
    check(len(prompts) == 2 and (not prompts[0].startswith(START) or first_carries) and prompts[1].startswith(START)
          and '73 millimetres' in prompts[1] and 'green' in prompts[1]
          and first['externalRuntimeSessionId'] != second['externalRuntimeSessionId'],
          'owned-new-provider-thread-keeps-prior-detail-and-correction')
    # The receipt only says that the history was archived; what was sent stays within its bound.
    carried = count_tokens(prompts[1][:prompts[1].rindex('Correction: make')])
    check(0 < carried <= DEFAULT_BUDGET and Path(second['receiptPath']).is_file(), 'owned-delivered-capsule-is-bounded', tokens=carried)
    return {'turns': 2, 'capsuleTokens': carried, 'providerTransport': 'local supervisor fixture'}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='b4-continuity-') as directory:
        print(json.dumps(self_check(directory), ensure_ascii=True, indent=2))
