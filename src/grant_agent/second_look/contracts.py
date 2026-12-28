"""Executable mechanism contracts used by the authored CL chapter, without model calls."""
from __future__ import annotations

import tempfile
from pathlib import Path

from .engine import risk_gate, continuation, Capture, unfinished, quoted_span
from .receipts import bind, tool_fact
from .sources import human, split_side, is_feedback_memory
from .store import Store


def self_check():
    checks = {}
    checks['trivial_passes'] = not risk_gate(['Hello'], 'Hello.')
    checks['descriptive_keyword_passes'] = not risk_gate(['Where are the logs?'], 'The live logs are in the folder.')
    checks['question_gated'] = 'question' in risk_gate(['Help'], 'Which file?')
    checks['plan_gated'] = 'plan_or_recommendation' in risk_gate(['Help'], 'I recommend this approach.')
    checks['offer_to_do_work_gated'] = 'plan_or_recommendation' in risk_gate(['Fix it'], 'I can repair this.')
    checks['multipart_gated'] = 'multi_part' in risk_gate(['- A\n- B'], 'Here are the answers.')
    checks['completion_gated'] = 'completion_claim' in risk_gate(['Build'], 'The build passed.')
    edit = tool_fact({'id': 'write', 'kind': 'tool', 'data': {'name': 'Write', 'category': 'edit', 'args': {'file_path': 'a.js'}, 'status': 'completed', 'output': 'created a.js'}})
    successful = tool_fact({'id': 'check', 'kind': 'tool', 'data': {'name': 'shell', 'category': 'command', 'command': 'node --check a.js', 'status': 'completed', 'output': 'syntax ok', 'exitCode': 0}})
    failed = {**successful, 'exit': 1}
    checks['write_is_not_working_proof'] = not bind('a.js works.', [edit])[0]['bound']
    checks['write_is_not_live_proof'] = not bind('a.js is live.', [edit])[0]['bound']
    checks['relevant_success_binds'] = bind('Checked a.js.', [successful])[0]['bound']
    checks['failed_check_never_binds'] = not bind('Checked a.js.', [failed])[0]['bound']
    checks['unrelated_success_never_binds'] = not bind('b.js works.', [successful])[0]['bound']
    checks['syntax_not_runtime_proof'] = not bind('a.js works.', [successful])[0]['bound']
    checks['all_named_artifacts_bound'] = not bind('Checked a.js and b.js.', [successful])[0]['bound']
    checks['later_edit_invalidates_old_check'] = not bind('Checked a.js.', [successful, edit])[0]['bound']
    checks['absolute_artifact_path_binds'] = bind('Created a.js.', [{**edit, 'file': 'C:/scratch/a.js', 'output': '', 'input': ''}])[0]['bound']
    checks['unknown_history_is_not_failure'] = bind('a.js works.', [], evidence_available=False)[0]['unknown']
    checks['negative_claim_not_flagged'] = not bind('a.js is not live.', [])
    checks['live_adjective_not_deployment_claim'] = not bind('The live logs are in the folder.', [])
    checks['future_work_not_completion_claim'] = not bind("When the build passes I'll deploy the app.", [])
    checks['descriptive_analogy_not_working_claim'] = not bind('It works like a compiler.', [])
    checks['ready_compound_not_completion_claim'] = not bind('A description with ready-to-use prompts.', [])
    checks['quoted_slogan_not_runtime_claim'] = not bind('A passage after "It works beside you":', [])
    checks['polish_passes_not_passed_checks'] = not bind('The two UI polish passes with their captures.', [])
    checks['future_proof_procedure_not_result'] = not bind('The proof is installing an old version and checking it works.', [])
    inspection = tool_fact({'id': 'inspect', 'kind': 'tool', 'data': {'name': 'Bash', 'category': 'command', 'command': 'rg signature a.js', 'status': 'ok', 'exitCode': 0, 'output': 'signature code'}})
    checks['source_inspection_receipt_binds'] = bind('I checked a.js in the code.', [inspection])[0]['bound']
    checks['working_noun_does_not_change_write_kind'] = bind('I updated a.js with the working rules.', [edit])[0]['kind'] == 'write'
    native = tool_fact({'id': 'native', 'kind': 'tool', 'data': {'name': 'commandExecution', 'category': 'command', 'input': 'node --check a.js', 'status': 'ok', 'exitCode': 0, 'output': 'syntax ok'}})
    checks['native_display_command_recovered'] = native['command'] == 'node --check a.js' and bind('Checked a.js.', [native])[0]['bound']
    from .receipts import recorded_exit, mentions_artifact
    checks['typed_nested_exit_recovered'] = recorded_exit("{'result': {'exit_code': 7, 'output': 'failed'}}") == 7
    checks['boolean_exit_never_success'] = recorded_exit('{"exitCode": true}') is None
    checks['conflicting_artifact_path_rejected'] = not mentions_artifact('src/a.js', 'node other/a.js')
    checks['constructed_artifact_path_supported'] = mentions_artifact('src/a.js', "Path('src') / 'a.js'")
    checks['exact_source_span_after_typography'] = quoted_span("don't  replace A.txt", "Please don’t\nreplace A.txt.") == 'don’t\nreplace A.txt'
    checks['invented_quote_rejected'] = quoted_span('created B.txt', 'created A.txt') is None
    checks['receipt_hash_bound'] = bind('Checked a.js.', [successful])[0]['bindings'][0]['sha256'] == successful['digest']
    checks['nested_feedback_metadata_recognized'] = is_feedback_memory('---\nmetadata:\n  type: feedback\n---\nWhy and how')
    checks['flat_feedback_metadata_recognized'] = is_feedback_memory('---\ntype: feedback\n---\nWhy and how')
    checks['body_feedback_example_not_imported'] = not is_feedback_memory('---\ntype: project\n---\nExample:\ntype: feedback')
    checks['agent_brief_rejected'] = not human('You are an implementation worker. You own module X.')
    checks['toolsearch_prompt_rejected'] = not human('Use ToolSearch to find these tools.')
    checks['natural_delegation_request_kept'] = human('Please use subagents for these three parts.')
    checks['split_uses_local_midnight'] = split_side('2026-10-14T22:30:00Z') == 'after' and split_side('2026-10-14T21:30:00Z') == 'before'
    checks['undated_data_cannot_train'] = split_side('') == 'unknown' and split_side('2000-01-01T00:00:00Z') == 'unknown'
    checks['evidence_continuation'] = 'E request' in continuation({'objection': True, 'prediction': {'reason': 'Omitted B', 'repair': 'Finish B', 'evidence': [{'source': 'request', 'quote': 'A and B'}]}})
    capture = Capture()
    capture.event({'type': 'item.added', 'item': {'id': 'before', 'kind': 'assistant', 'data': {'text': 'I will inspect the file.'}}})
    capture.event({'type': 'item.added', 'item': {'id': 'read', 'kind': 'tool', 'data': {'name': 'read', 'category': 'read', 'status': 'ok', 'output': 'contents'}}})
    checks['tool_stop_has_no_final'] = capture.final() is None
    checks['tool_stop_coached'] = bool(unfinished(capture, ['Inspect the file and answer.']))
    failed_edit = Capture()
    failed_edit.event({'type': 'item.added', 'item': {'id': 'edit', 'kind': 'tool', 'data': {'name': 'Edit', 'category': 'edit', 'args': {'file_path': 'a.js'}, 'status': 'error', 'error': 'Old text not found'}}})
    failed_edit.event({'type': 'item.added', 'item': {'id': 'reply', 'kind': 'assistant', 'data': {'text': 'Done.'}}})
    checks['failed_edit_coached_with_actual_error'] = 'Old text not found' in str(unfinished(failed_edit, ['Fix a.js']))
    with tempfile.TemporaryDirectory(prefix='second-look-contracts-') as folder:
        store = Store(folder)
        pair = {'id': 'one', 'session': 's', 'timestamp': '2026-10-01', 'pattern': 'scope', 'confirmed': True}
        pattern = {'id': 'scope', 'rule': 'Finish the requested work.'}
        checks['one_observation_not_promoted'] = not store.learn(pair, pattern) and not store.patterns()
        checks['two_observations_promoted'] = store.learn({**pair, 'id': 'two'}, pattern) and store.patterns()[0]['count'] == 2
        checks['prediction_never_promoted'] = not store.learn({**pair, 'id': 'fake', 'confirmed': False}, pattern) and store.patterns()[0]['count'] == 2
        record = {'id': 't', 'session': 's', 'requests': ['A'], 'draft': 'A', 'prediction': {'objection': True}, 'revised': True}
        store.put(record)
        store.grade(record, {'outcome': 'resolved_after_revision'})
        checks['repair_not_false_alarm'] = store.summary()['false_alarm'] == 0
        checks['graded_once'] = store.pending('s') is None
        checks['duplicate_grade_rejected'] = store.grade(record, {'outcome': 'false_alarm'}) is False
        store.put({**record, 'id': 'old', 'session': 'ordering', 'at': 10})
        store.put({**record, 'id': 'new', 'session': 'ordering', 'at': 20})
        store.grade({**record, 'id': 'new', 'session': 'ordering'}, {'outcome': 'clear'})
        checks['latest_grade_never_falls_back_to_old'] = store.pending('ordering') is None
        store.configure(enabled=False)
        checks['off_persisted'] = Store(folder).settings()['enabled'] is False
        store.configure(enabled=True)
        checks['off_retires_pending_grades'] = store.pending('ordering') is None
        store.configure(enabled=False)
        from types import SimpleNamespace
        from .turn import Review
        run = SimpleNamespace(data={'runId': 'contract', 'sessionId': None}, stop_requested=False, terminal=False)
        event = {'type': 'item.added', 'item': {'id': 'draft', 'kind': 'assistant', 'data': {'text': 'First'}}}
        off = Review(folder, run, 'Hello')
        checks['off_stream_passes_unchanged'] = not off.observe(event) and not off.capture.order
        store.configure(enabled=True)
        on = Review(folder, run, 'Hello')
        checks['draft_held'] = on.observe(event)
        checks['text_delta_held'] = on.observe({'type': 'item.delta', 'itemId': 'draft', 'textDelta': ' draft'}) and on.capture.draft() == 'First draft'
        checks['terminal_held_for_review'] = on.observe({'type': 'run.state', 'state': 'completed'})
        on.spent = True
        calls = []
        on.finish(lambda text: calls.append(text), lambda event: calls.append(event))
        checks['second_finish_cannot_continue'] = not calls
    # Bind the one-round contract to the actual guard in the shared broker and Stop implementation.
    turn_source = (Path(__file__).parent/'turn.py').read_text(encoding='utf-8')
    hook_source = (Path(__file__).parent/'hook.py').read_text(encoding='utf-8')
    checks['broker_one_round_guard'] = checks['second_finish_cannot_continue'] and 'self.spent = True' in turn_source
    checks['stop_one_round_atomic'] = 'AND reviewed=0' in hook_source
    checks['coach_before_second_look'] = turn_source.index('coach = unfinished') < turn_source.index('self.record = check(')
    failed_names = [key for key, value in checks.items() if not value]
    if failed_names:
        raise ValueError('Second look contract failed: ' + ', '.join(failed_names))
    return {'passed': True, 'count': len(checks), 'contracts': checks}
