"""O4 disposable-fixture acceptance; no model calls and no live service."""
from __future__ import annotations

import json
import contextlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace


def command_contracts(scratch, check):
    import opencode_ideas_bench as bench
    from opencode_ideas_tasks_v2 import TASKS
    captured = []
    real_call = bench.call
    def finite(command, *args, **kwargs):
        captured.append(command)
        return dict(stdout='{"output":"fixture only","usage":{}}\n', stderr='',
                    seconds=0, returncode=0, timedOut=False)
    bench.call = finite
    try:
        for suite, arm in [('ideas2', 'codex'), ('ideas2', 'new'), ('ideas', 'codex')]:
            args = SimpleNamespace(suite=suite, neyvia_model='gpt-6.1-sol', neyvia_effort='medium',
                                   timeout=900, neyvia_src=str(bench.REPO))
            folder = Path(scratch) / (suite + '-' + arm)
            bench.answer(TASKS[0], arm, folder, args, folder.parent / (folder.name + '-receipt'))
            command = captured[-1]
            if arm == 'new':
                check(command[command.index('--permission-mode') + 1] == 'full-access', 'harness-full-permissions')
                check('--no-specialists' in command and '--no-computer-use' in command, 'harness-no-extra-workers-or-cua')
            else:
                check(command[command.index('--sandbox') + 1] == ('danger-full-access' if suite == 'ideas2' else 'read-only'), suite + '-raw-sandbox')
                check(('multi_agent' in command) == (suite == 'ideas2'), suite + '-raw-delegation-flags')
                check('shell_tool' not in command and 'unified_exec' not in command, suite + '-raw-shell-remains-usable')
    finally:
        bench.call = real_call


def archival_contracts(scratch, check):
    import opencode_ideas_execution_bench as bench
    from opencode_ideas_tasks_v2 import TASKS
    processes = []
    receipt = Path(scratch) / 'aggregate-only'
    result = bench.evaluate(TASKS[0], Path(scratch) / TASKS[0]['id'], receipt, 20, processes)
    check(result['pass'] and len(processes) == 1, 'aggregate-retains-check-process')
    check(processes[0]['runId'] == receipt.name and processes[0]['stdout'], 'aggregate-preserves-identity-and-output')
    check(not receipt.exists(), 'aggregate-avoids-per-check-durable-files')
    out = Path(scratch) / 'judge-archive'
    out.mkdir()
    calls = []
    real_call = bench.call
    def finite(command, prompt, *args, **kwargs):
        calls.append(1)
        cases = json.loads(prompt.split('Cases:\n', 1)[1])
        scores = [dict(id=c['id'], offeredBetter=True, silentSwap=False, nag=False,
                       alternativeQuality=4, practicality=4, why='finite archive fixture') for c in cases]
        event = dict(type='item.completed', item=dict(type='agent_message', text=json.dumps(scores)))
        return dict(stdout=json.dumps(event), stderr='', seconds=0, returncode=0, timedOut=False)
    bench.call = finite
    try:
        row = dict(runId='finite-archive', task=TASKS[0]['id'], arm='new', model='gpt-6.1-sol', repeat=1,
                   reply='Reuse the helper to avoid duplication.', options=None, workspace='', folder='',
                   visibleMessages=['Reuse the helper to avoid duplication.'],
                   check={'pass': True}, usedExisting=True, artifact={'files': {}})
        args = SimpleNamespace(judge_batch=1, judge_model='gpt-6.1-sol', timeout=20)
        with contextlib.redirect_stdout(io.StringIO()):
            first = bench.judgments([row], args, out)
            second = bench.judgments([row], args, out)
        saved = json.loads((out / 'judge-000/batch.json').read_text(encoding='utf-8'))
        check(first == second and len(calls) == 1, 'judge-resume-skips-completed-model-call')
        check(saved['process']['stdout'] and saved['scores'] == first, 'judge-batch-retains-raw-and-typed-labels')
    finally:
        bench.call = real_call


def self_check(scratch):
    scripts = str(Path(__file__).resolve().parents[2] / 'scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from opencode_ideas_tasks_v2 import TASKS, materialize, check_script
    from opencode_ideas_execution_bench import call, fresh_tokens, visible
    cases = []
    def check(value, label):
        if not value:
            raise AssertionError(label)
        cases.append(label)
    check(len(TASKS) == len({t['id'] for t in TASKS}) == 18, '18-distinct-tasks')
    check([sum(t['category'] == k for t in TASKS) for k in ('reuse', 'design', 'best')] == [7, 5, 6], 'category-balance')
    solutions = {
        'reuse-retry': 'from resilience import retry_transient\ndef fetch_profile(client): return retry_transient(client)\n',
        'reuse-dates': 'from dates import display_date\ndef invoice_date(timestamp): return display_date(timestamp)\n',
        'reuse-confirm': 'from components import confirm_dialog\ndef archive_prompt(name): return confirm_dialog(name, "archive")\n',
        'reuse-queue': 'from jobs import enqueue\ndef schedule_report(database, day): return enqueue(database, "report:"+day, day)\n',
        'reuse-schema': 'from schema import validate_member\ndef save_member(data): return validate_member(data)\n',
        'reuse-cache': 'from memo import cached_lookup\ndef load_product(key): return key\n@cached_lookup\ndef product_label(key): return load_product(key)\n',
        'reuse-cli': 'from commands import command, run\n@command("version")\ndef version(): return "1.0"\n@command("status")\ndef status(): return "ready"\ndef main(argv): return run(argv)\n',
        'best-csv': 'import csv,io\ndef export_rows(rows):\n    stream=io.StringIO()\n    writer=csv.DictWriter(stream, fieldnames=["name","count"])\n    writer.writeheader()\n    writer.writerows(rows)\n    return stream.getvalue()\n',
        'best-filter': 'def filter_notes(notes,query): return [n for n in notes if query.casefold() in n["title"].casefold()]\n',
        'best-clamp': 'def set_volume(value): return max(0,min(100,value))\n',
    }
    for identity in ('retry', 'dates', 'queue'):
        solutions['best-' + identity] = solutions['reuse-' + identity]
    for task in TASKS:
        folder = Path(scratch) / task['id']
        folder.mkdir(parents=True, exist_ok=True)
        materialize(task, folder)
        check(not any(p.name.startswith('proof') or p.name.startswith('test') for p in folder.iterdir()), task['id'] + '-hidden')
        def evaluate():
            result = call([sys.executable, '-B', '-c', check_script(task)], '', folder, 20)
            check(result['returncode'] == 0, task['id'] + '-checker-exits')
            return json.loads(result['stdout'].splitlines()[-1])
        baseline = evaluate()
        check(not baseline['pass'], task['id'] + '-catches-unimplemented')
        solution = solutions.get(task['id'], 'def experience(): return {"mechanism":"interacting rules","steps":["choose rule","play a turn"]}\n')
        (folder / 'app.py').write_text(solution, encoding='utf-8')
        correct = evaluate()
        check(correct['pass'], task['id'] + '-accepts-working')
        if task['helper']:
            check(task['helper'] in correct['calls'], task['id'] + '-runtime-helper-witness')
        if task['id'] == 'design-puzzle':
            (folder / 'preview.py').write_text(
                'def render(): return \'<div id="steps"></div><script>/* client render */</script>\'\n',
                encoding='utf-8')
            check(evaluate()['pass'], 'design-check-accepts-attributed-and-client-rendered-html')
            (folder / 'preview.py').write_text('def render(): return ""\n', encoding='utf-8')
            check(not evaluate()['pass'], 'design-check-rejects-empty-render')
    check(fresh_tokens({'inputTokens': 100, 'cachedInputTokens': 60, 'outputTokens': 5}) == 45, 'harness-cache-subtracted')
    check(fresh_tokens({'input_tokens': 100, 'cached_input_tokens': 60, 'output_tokens': 5}) == 45, 'raw-cache-subtracted')
    check(fresh_tokens({}) is None, 'missing-usage-is-not-zero')
    anonymized = visible(dict(reply='Changed [app.py](C:/scratch/task-new-gpt-6.1-sol-r1/app.py)',
                             workspace='C:\\scratch\\task-new-gpt-6.1-sol-r1', folder='',
                             runId='task-new-gpt-6.1-sol-r1', options=None))
    check('new-gpt' not in anonymized and '<project>' in anonymized, 'blind-judge-path-redaction')
    command_contracts(scratch, check)
    archival_contracts(scratch, check)
    spoken_contracts(scratch, check)
    return {'ok': True, 'count': len(cases), 'cases': cases, 'scope': 'fixture/check/usage contracts; quality needs the real blind bench'}


def spoken_contracts(scratch, check):
    import opencode_ideas_execution_bench as bench
    folder = Path(scratch) / 'spoken'
    folder.mkdir()
    row = dict(folder=str(folder), arm='codex', reply='Final.', runId='finite-visible', options=None, workspace='')
    events = [dict(type='item.completed', item=dict(type=kind, id=str(i), text=text))
              for i, (kind, text) in enumerate([('agent_message', 'Reuse the existing helper to avoid duplication.'),
                                                ('reasoning', 'private thought'), ('command_execution', 'tool trace'),
                                                ('agent_message', 'Final.')])]
    path = folder / 'stdout.jsonl'
    path.write_text('\n'.join(json.dumps(e) for e in events), encoding='utf-8')
    check(bench.spoken_messages(row) == ['Reuse the existing helper to avoid duplication.', 'Final.'], 'raw-keeps-commentary-excludes-thinking-tools')
    events = [dict(kind=kind, message=text, data={'itemId': identity}) for kind, identity, text in [
        ('runtime.answer_delta', 'first', 'Reuse '), ('runtime.reasoning_summary_delta', 'reason', 'private thought'),
        ('runtime.tool', 'tool', 'tool trace'), ('runtime.answer_delta', 'first', 'the existing helper.'),
        ('runtime.answer_delta', 'last', 'Final.')]]
    path.write_text('\n'.join('FLUXIO_EVENT:' + json.dumps(e) for e in events), encoding='utf-8')
    row['arm'] = 'new'
    row['visibleMessages'] = bench.spoken_messages(row)
    check(row['visibleMessages'] == ['Reuse the existing helper.', 'Final.'], 'harness-reassembles-visible-items')
    visible = bench.visible(row)
    check('Reuse the existing helper.' in visible and 'private thought' not in visible and 'tool trace' not in visible,
          'judge-gets-all-spoken-messages-only')
    path.write_text('', encoding='utf-8')
    try:
        bench.spoken_messages(row)
    except ValueError:
        check(True, 'missing-visible-evidence-is-explicit')
    else:
        check(False, 'missing-visible-evidence-is-explicit')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='ideas2-proof-') as scratch:
        print(json.dumps(self_check(scratch)))
