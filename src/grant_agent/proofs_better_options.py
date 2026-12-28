"""Disposable acceptance journeys for proposals, choices and transport delivery."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

from . import better_options as options
from . import task_memory


def sample(identity):
    def alternative(title, gain, cost, **extra):
        return {'title': title, 'gain': gain, 'cost': cost,
                'scores': {'quality': 3, 'effort': 1, 'risk': 1, 'novelty': 2}, **extra}
    return {'id': identity, 'idea': 'Use a JSON file for concurrent shop orders', 'goal': 'Dependable local orders',
            'original': alternative('JSON file', 'Simple to inspect', 'Lost updates with concurrent writers'),
            'alternatives': [alternative('SQLite transactions', 'Atomic updates using an existing library', 'One schema migration', id='practical'),
                             alternative('Append-only order log', 'Audit trail and replay', 'More implementation work', id='inventive')],
            'recommendation': 'practical', 'confidence': .95, 'reason': 'SQLite meets the durability goal with less operational risk.'}


def fenced(value):
    return 'SQLite transactions avoid lost updates; the cost is a small schema. Which approach do you prefer?\n```neyvia-options\n' + json.dumps(value) + '\n```'


def check_domain_routes():
    from .options_engine.core import _domain_route
    cases = [
        ("Reuse ONLY the existing connected chat; no new workers or provider changes", "Native package and original content proof", "architecture"),
        ("Complete native graph routing", "Preserve the same-native-run cold escrow continuation", "architecture"),
        ("Repair cold-load recovery", "Keep exact saved owner identity", "architecture"),
        ("Refactor the parser", "Preserve code behavior", "code"),
        ("Find an antiderivative", "Integrate sin x", "math"),
        ("Draw distinct character silhouettes", "A cohesive visual design", "design"),
    ]
    for idea, goal, expected in cases:
        route = _domain_route(idea, goal)
        if route['domain'] != expected:
            raise AssertionError((idea, expected, route))
    return ['domain-route-' + str(i + 1) for i in range(len(cases))]


def self_check(scratch):
    root = Path(scratch) / 'options'
    root.mkdir(parents=True, exist_ok=True)
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    subprocess.run(['git', 'init', str(root)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    cases = check_domain_routes()
    from .ui_command_bus import UICommandBus
    UICommandBus(root).put('settings', {'otherCompanyModels': True})  # the planner may read these unnamed chats
    from .connected_sessions.api import CONNECTED_COMMANDS, OWNER_COMMANDS
    from .desktop_bridge import ALLOWED_DESKTOP_COMMANDS
    command = 'connected_session_options_command'
    assert command in CONNECTED_COMMANDS & OWNER_COMMANDS & ALLOWED_DESKTOP_COMMANDS
    def check(value, name):
        if not value:
            raise AssertionError(name)
        cases.append(name)
    from .connected_sessions.api import respond_connected_command
    captured, responses = [], []
    backend = SimpleNamespace(root=root, username='proof-owner',
        authenticated_session=lambda handler: {'username': 'proof-owner'},
        dispatch=lambda command, payload: captured.append(payload) or {'saved': True})
    with patch('grant_agent.cue_memory.private_sessions', return_value=set()), patch('grant_agent.web_backend._json_response', side_effect=lambda handler, status, body: responses.append((status, body))):
        respond_connected_command(SimpleNamespace(headers={}), backend, command, {'choice': 'practical', '_operatorIdentity': 'spoofed'})
        check(captured[-1]['_operatorIdentity'] == 'proof-owner' and responses[-1][0] == 200, 'http-choice-uses-authenticated-owner')
        backend.authenticated_session = lambda handler: {'username': 'other'}
        respond_connected_command(SimpleNamespace(headers={}), backend, command, {'choice': 'practical', '_operatorIdentity': 'proof-owner'})
        check(responses[-1][0] == 403 and len(captured) == 1, 'http-choice-refuses-nonowner')
        backend.username = ''
        backend.authenticated_session = lambda handler: {}
        respond_connected_command(SimpleNamespace(headers={}), backend, command, {'choice': 'practical'})
        check(responses[-1][0] == 403 and len(captured) == 1, 'http-choice-refuses-missing-identity')
    home = root / 'home' 
    home.mkdir(exist_ok=True)
    with patch.object(Path, 'home', return_value=home), patch.dict(os.environ, {'NEYVIA_OPTIONS_PROPOSER': '0'}):
        ordinary, note = options.prepare('What is the export status?', root=root, session_id='proof')
        check(not ordinary['proposal'] and not note, 'ordinary-turn-no-contract-no-model')
        packet, note = options.prepare("Let's use a JSON file for concurrent shop orders", root=root, session_id='proof')
        check(packet['proposal'] and 'TWO real alternatives' in note and 'never permission' in note, 'proposal-contract')
        value = sample(packet['id'])
        events = []
        result = options.finish(fenced(value), packet, root=root, emit=events.append)
        check(result['options'] == value and events[0]['data']['options'] == value, 'typed-receipt-and-stream')
        check(options.extract(fenced({**value, 'confidence': float('nan')})) is None, 'reject-nan')
        check(options.extract(fenced(value) + fenced(value)) is None, 'reject-ambiguous-blocks')
        check(options.extract(fenced(value), '0' * 32) is None, 'reject-foreign-identity')
        missing = options.finish('```neyvia-options\n{}\n```', {**packet, 'id': '1' * 32}, root=root)
        check(missing['optionsGate']['status'] == 'missing_or_invalid' and missing['options'] is None, 'missing-is-honest')
        for label, text in [('reuse', 'Reused the shared queue instead of a list for durable jobs.'),
                            ('best', 'Implemented the requested shared queue.')]:
            fresh, contract = options.prepare("Let's use the shared queue for our jobs", root=root, session_id=label)
            emitted = []
            text += '\n```neyvia-options\n' + json.dumps({'id': fresh['id'], 'disposition': 'reuse' if label == 'reuse' else 'original'}) + '\n```'
            completed = options.finish(text, fresh, root=root, emit=emitted.append)
            check(completed['options'] is None and completed['optionsGate']['status'] == ('reuse_selected' if label == 'reuse' else 'original_retained')
                  and not emitted and options.displayed(text, root) is None, label + '-no-card-no-missing-error')
            check('do not call ask_user' in contract and contract.count('```neyvia-options') == 1 and fresh['contractTokens'] < 350 and fresh['cardSchema']['id'] == fresh['id'],
                  label + '-bounded-inline-contract')
            check(not options._path(root, fresh['id']).with_suffix('.adviser.json').exists(), label + '-proposer-opt-in')
        foreign = '```neyvia-options\n' + json.dumps({'id': '0' * 32, 'disposition': 'reuse'}) + '\n```'
        invalid = options.finish(foreign, fresh, root=root)
        check(invalid['optionsGate']['status'] == 'missing_or_invalid', 'foreign-disposition-refused')
        check(options.extract_disposition(text + text) is None, 'ambiguous-dispositions-refused')
        absent = options.finish('No block', {**fresh, 'id': '3' * 32}, root=root)
        check(absent['optionsGate']['status'] == 'missing_or_invalid', 'required-disposition-missing-is-honest')
        v2 = options.finish('No block', {**fresh, 'id': '4' * 32, 'contractVersion': 2}, root=root)
        check(v2['optionsGate']['status'] == 'not_offered', 'optional-v2-block-backwards-compatible')
        retained, _ = options.prepare("Let's use the existing queue", root=root, session_id='retained')
        retained_value = {**sample(retained['id']), 'recommendation': 'original'}
        emitted = []
        completed = options.finish(fenced(retained_value), retained, root=root, emit=emitted.append)
        check(completed['options'] is None and completed['optionsGate']['status'] == 'original_retained'
              and not emitted and options.displayed(fenced(retained_value), root) is None,
              'original-card-suppressed-in-receipt-stream-and-reload')
        legacy = options.finish('No structured block', {'id': '2' * 32, 'proposal': True, 'sessionId': 'legacy'}, root=root)
        check(legacy['optionsGate']['status'] == 'missing_or_invalid', 'legacy-missing-remains-honest')
        try:
            options.choose(root, packet['id'], 'practical', operator='')
            check(False, 'unauthenticated-choice')
        except PermissionError:
            cases.append('unauthenticated-choice-refused')
        learned_after_acceptance = threading.Event()
        learning_observations = []
        def inspect_pick(*args, **kwargs):
            saved = json.loads(options._path(root, packet['id']).read_text())
            events = [json.loads(line) for line in (root / '.agent_control/options/events.jsonl').read_text().splitlines()]
            learning_observations.append(saved.get('choice') == 'practical' and any(e.get('event') == 'accepted' and e.get('id') == packet['id'] for e in events))
            learned_after_acceptance.set()
            return {'ok': True, 'observedAcceptance': learning_observations[-1]}
        with patch('grant_agent.options_engine.outcomes.record_pick', side_effect=inspect_pick):
            choice = options.choose(root, packet['id'], 'practical', operator='proof-owner')
            check(learned_after_acceptance.wait(10) and learning_observations == [True], 'archive-learning-follows-durable-choice-once')
        check(choice['saved'] and options.choose(root, packet['id'], 'practical', operator='proof-owner') == choice, 'durable-idempotent-choice')
        options.finish(fenced(value), packet, root=root)
        check(json.loads(options._path(root, packet['id']).read_text())['choice'] == 'practical', 'duplicate-completion-preserves-choice')
        rows = task_memory.search('concurrent shop orders', root=root)
        check(any(d.get('choice') == 'practical' for r in rows for d in r['decisions']), 'actual-task-memory-decision')
        repeated, note = options.prepare("Let's use a JSON file for concurrent shop orders", root=root, session_id='next-chat')
        check(not repeated['proposal'] and repeated['reason'] == 'settled_choice', 'settled-choice-not-reopened')
        from . import intent_brief
        saved = json.loads(options._path(root, packet['id']).read_text())
        picked = next(row['title'] for row in saved['options']['alternatives'] if row['id'] == 'practical')
        record = intent_brief.read_record(saved.get('briefId') or saved['sessionId'] or saved['id'], saved.get('briefRoot') or root)
        check((record.get('direction') or {}).get('title') == picked, 'existing-brief-selection-reused')
        check(options.metrics(root)['choices'] == 1, 'real-use-counts')
        planned, contract = options.prepare('Order durability plan', root=root, session_id='planner', plan=True)
        check(planned['proposal'] and contract, 'agent-plan-gate')
        from .innovation_tools import InnovationToolRuntime
        tool = InnovationToolRuntime(root).call('intelligence.brief', {'workId': 'plan-tool', 'arguments': {'understanding': 'Build an export workflow'}})
        check(tool['result']['optionsContract'] and tool['result']['optionsGate']['proposal'], 'intelligence-brief-plan-gate')
        with patch('grant_agent.better_options.propose', return_value={'status': 'timeout', 'routeSubstituted': False}) as adviser:
            response = InnovationToolRuntime(root).call('options.propose', {'workId': 'on-demand', 'arguments': {'idea': 'Order log', 'goal': 'Durability'}})
            check(adviser.call_count == 1 and response['result']['status'] == 'timeout', 'on-demand-timeout-no-fallback')
        from .connected_sessions.codex_items import map_thread_item
        item = map_thread_item({'id': 'answer', 'type': 'agentMessage', 'text': fenced(value)}, seq=1, at=None, cwd=str(root))[0]
        check(item.data['options'] == value, 'direct-codex-transcript-and-stream')
        from .connected_sessions.codex import CodexAdapter
        adapter = CodexAdapter(state_root=root)
        emitted = []
        run = SimpleNamespace(stream=SimpleNamespace(items={'answer': item}, end_turn=lambda turn: None),
                              options_packet=packet, options_root=root, turn_id='turn', stop_reason=None,
                              emit=emitted.append, session_id='proof')
        adapter._on_run_note(run, 'turn/completed', {'turn': {'id': 'turn', 'status': 'completed'}})
        check(run.options_result['options'] == value, 'direct-codex-turn-receipt')
        from .connected_sessions.broker import ConnectedBroker
        from .connected_sessions.runs import public_run
        run_record = SimpleNamespace(data={'runId': 'proof-run', 'state': 'running'}, task_capture=None, stop_requested=False, terminal=False)
        broker = SimpleNamespace(root=root, _learn_session=lambda *_args: None, _set_state=lambda *_args, **_kwargs: None)
        ConnectedBroker._on_event(broker, run_record, {'type': 'run.state', 'state': 'completed', **run.options_result})
        check(public_run(run_record.data)['options'] == value, 'direct-broker-durable-receipt-projection')
        from .web_backend_chat import WebBackendChatMixin
        import copy
        with patch('grant_agent.web_backend_chat._backend_facade', return_value=SimpleNamespace(copy=copy)):
            stored = WebBackendChatMixin._compact_agent_chat_result({'reply': fenced(value), 'options': value,
                'optionsGate': packet, 'turnReceipt': {'options': value}})
        from .connected_sessions.neyvia_items import turn_items
        restored, _ = turn_items({'turnId': 'stored-options', 'role': 'assistant', 'content': fenced(value),
                                  'metadata': {'runtimeResult': stored}}, 0)
        check(next(i for i in restored if i.kind == 'assistant').data['options'] == value
              and stored['turnReceipt']['options'] == value, 'web-persistence-and-native-reload-card')
        # Exercise Native's real owned turn; only the provider boundary is a finite fixture.
        from . import neyvia_agent
        import asyncio
        from agents.usage import Usage
        async def provider_round(agent, prompt, **kwargs):
            saved = [json.loads(p.read_text()) for p in (root / '.agent_control/options').glob('*.json')]
            active = next(p for p in saved if p.get('sessionId') == 'native-path')
            check('Better-option contract' in agent.instructions and active['id'] not in agent.instructions
                  and active['id'] in prompt, 'native-contract-policy-id-in-turn')
            return SimpleNamespace(final_output=fenced(sample(active['id'])), new_items=[], raw_responses=[],
                                   context_wrapper=SimpleNamespace(usage=Usage(requests=1, input_tokens=100, output_tokens=20, total_tokens=120)))
        config = neyvia_agent.NeyviaAgentConfig(root=root, model='gpt-6-astra', transport='responses',
                                               session_id='native-path')
        from . import neyvia_intent_plan
        plan_flags, real_plan_tool = [], neyvia_intent_plan.native_plan_tool
        def recording_plan_tool(*args, **kwargs):
            plan_flags.append(kwargs.get('options_active'))
            return real_plan_tool(*args, **kwargs)
        with patch.dict(os.environ, {'NEYVIA_STREAM_EVENTS': '0'}), \
             patch('grant_agent.neyvia_intent_plan.native_plan_tool', side_effect=recording_plan_tool), \
             patch('agents.Runner.run', side_effect=provider_round), \
             patch('grant_agent.task_memory_maintenance.schedule'):
            native = asyncio.run(neyvia_agent.run_neyvia_agent(config, "Let's add a searchable export catalogue", provider=SimpleNamespace(get_model=lambda name: None)))
        check(native['options'] and native['optionsGate']['status'] == 'offered', 'native-owned-turn-receipt')
        check(plan_flags and all(plan_flags), 'native-plan-sees-turn-contract')
        seen_instructions = []
        def supervised(config, prompt, gateway, instructions, **kwargs):
            seen_instructions.append(instructions)
            saved = [json.loads(p.read_text()) for p in (root / '.agent_control/options').glob('*.json')]
            active = next(p for p in saved if p.get('sessionId') == 'C-path' and p['id'] in prompt)
            check('Better-option contract' in instructions and active['id'] not in instructions,
                  'C-contract-policy-id-in-turn')
            return {'output': fenced(sample(active['id'])), 'toolEvents': [], 'externalSessionId': 'fixture', 'toolGateway': {}, 'usage': {}}
        config = neyvia_agent.NeyviaAgentConfig(root=root, model='gpt-6-astra', transport='codex-cli', session_id='C-path')
        with patch('grant_agent.neyvia_agent._run_codex_supervised', side_effect=supervised), patch('grant_agent.task_memory_maintenance.schedule'):
            own = asyncio.run(neyvia_agent.run_neyvia_agent(config, "Let's add a searchable export catalogue"))
        check(own['options'] and own['optionsGate']['status'] == 'offered', 'C-owned-turn-receipt')
        # A second turn with another card id must send byte-identical instructions (provider prefix cache).
        with patch('grant_agent.neyvia_agent._run_codex_supervised', side_effect=supervised), patch('grant_agent.task_memory_maintenance.schedule'):
            asyncio.run(neyvia_agent.run_neyvia_agent(config, "Let's add a searchable order history"))
        check(len(seen_instructions) == 2 and seen_instructions[0] == seen_instructions[1], 'instructions-stable-across-turns')
        # Plan tool emits once for a new plan, not each status tick.
        from .neyvia_intent_plan import native_plan_tool
        tool = native_plan_tool(root, 'native-plan', lambda **kwargs: lambda fn: fn)
        initial = json.loads(tool(json.dumps([{'step': 'Build an order store', 'status': 'pending'}])))
        tick = json.loads(tool(json.dumps([{'step': 'Build an order store', 'status': 'completed'}])))
        check(initial.get('optionsContract') and not tick.get('optionsContract'), 'native-plan-gate-once')
        from .claude_code_host import call_tool
        from .neyvia_workspace_tools import workspace_for
        workspace = workspace_for(root, SimpleNamespace(root=root))
        auth = {'username': 'proof-owner', 'sessionId': 'options-mod'}
        try:
            wrong = call_tool(workspace, root, {'session': 'options-mod', 'tool': 'options.propose',
                'args': {'workId': 'wrong-scope', 'arguments': {'idea': 'Order log', 'goal': 'Durability'}}}, auth=auth, owner='proof-owner')
            bound = wrong.get('result', {}).get('workId')
            check(wrong.get('ok') is False and bound, 'mod-operator-scope-refused')
            with patch('grant_agent.better_options.propose', return_value={'status': 'abstained', 'routeSubstituted': False}):
                mod = call_tool(workspace, root, {'session': 'options-mod', 'tool': 'options.propose',
                    'args': {'workId': bound, 'arguments': {'idea': 'Order log', 'goal': 'Durability'}}}, auth=auth, owner='proof-owner')
            check(mod.get('ok') and 'abstained' in json.dumps(mod), 'real-mod-handler-options-parity')
        finally:
            workspace.closed.set()
        from .neyvia_gateway import NeyviaToolGateway
        from .workspace_intelligence import _safe
        scope = 'codex:fixture-host:fixture-thread'
        direct = NeyviaToolGateway(root, action_scope=scope, action_root=root, managed_capabilities=False)
        from .workspace_intelligence import WorkspaceIntelligence
        WorkspaceIntelligence(root, scope).propose_brief('Preserve the existing direct-chat brief')
        mismatch = direct.call_native('options.propose', {'workId': 'foreign-work', 'arguments': {'idea': 'Order log', 'goal': 'Durability'}})
        check(mismatch['status'] == 'work_scope_mismatch' and mismatch['workId'] == _safe(scope), 'direct-codex-safe-scope-fence')
        collaboration = direct.call_native('intelligence.collaboration', {'workId': _safe(scope), 'arguments': {}})
        check('Preserve the existing direct-chat brief' in json.dumps(collaboration), 'direct-codex-reuses-existing-brief')
        with patch('grant_agent.better_options.propose', return_value={'status': 'abstained', 'routeSubstituted': False}):
            proposed = direct.call_native('options.propose', {'workId': _safe(scope), 'arguments': {'idea': 'Order log', 'goal': 'Durability'}})
        check('abstained' in json.dumps(proposed) and direct.work_scope == scope, 'direct-options-tool-identity-without-authority-change')
    return {'ok': True, 'cases': cases, 'count': len(cases), 'modelEvidence': 'separate ideas bench receipts; fixture checks are not quality scores'}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='better-options-') as scratch:
        print(json.dumps(self_check(scratch), indent=2))
