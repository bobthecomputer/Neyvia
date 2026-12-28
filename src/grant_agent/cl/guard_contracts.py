"""CL contracts for 9 Nov: no CL rule stops a turn, and the forms agents write run or come back with the fix.

Run through neyvia.turn-loop.contracts (manuals/cl/turn-loop.cl). Everything runs on a stand-in host with a fake
dispatch: no model, no tool and no live state is touched.
"""
from __future__ import annotations

import types


def _host():
    from .host import HostContext
    read = {'type': 'object', 'properties': {'path': {'type': 'string'}, 'maxChars': {'type': 'integer', 'minimum': 1,
            'maximum': 1000}, 'tabId': {'type': 'string'}}, 'required': ['path']}
    tools = [{'name': 'workspace.read', 'inputSchema': read, 'annotations': {'readOnlyHint': True}},
             {'name': 'history.recall', 'inputSchema': {'type': 'object', 'properties': {
                 'sessionId': {'type': 'string'}, 'pattern': {'type': 'string'}}, 'required': ['sessionId', 'pattern']},
              'annotations': {'readOnlyHint': True}}]
    calls = []
    host = HostContext(tools, lambda name, args, action_id='': calls.append((name, args)) or {'ok': True, 'content': 'x'},
                       procedures={'main-chat-work.plan': {'inputs': {'type': 'object', 'properties': {'goal': {'type': 'string'}}},
                                                           'steps': [], 'goal': 'True'}})
    return host, calls


def _guard_never_blocks():
    from ..neyvia_agent import _guard_cl_progress
    host = types.SimpleNamespace(goals=[], task_goals=[], pending_actions={'a:0': {'name': 'files.mkdir'}}, effect_bindings={},
                                 done_status='refused', last_done_evidence={'checks': [{'name': 'g', 'passed': False}]},
                                 evaluate=lambda goal: {'passed': False, 'observed': True}, evaluate_effects=lambda: [])
    protocol = types.SimpleNamespace(host=host, lock=_Lock(), _save_completion=lambda: None)
    gateway = types.SimpleNamespace()
    texts = [_guard_cl_progress(gateway, protocol, 'x()', 'R batch refused\nX batch -> "Unknown action: x"\n') for _ in range(10)]
    texts += [_guard_cl_progress(gateway, protocol, 'done("s")', 'R done refused -G\n') for _ in range(10)]
    for _ in range(3):  # unchanged finish attempts settle (stop nudging); they never block
        _guard_cl_progress(gateway, protocol, '', '', finalizing=True)
    blocked = any('nativeBlocked' in text for text in texts) or getattr(gateway, 'native_blocker', None)
    corrected = any(text.rstrip().splitlines()[-1].startswith('W ') for text in texts)
    return not blocked and corrected and bool(getattr(gateway, 'cl_settled', None))


class _Lock:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _agent_forms_rewritten():
    from .repair import rewrite
    cases = {
        'print(workspace.read(path="a"))': 'workspace.read(path="a")',
        'G workspace.read(path="a")["content"] != ""': 'G: workspace.read(path="a")["content"] != ""',
        'goal("workspace.read(path=\'a\')[\'ok\'] == True")': "G: workspace.read(path='a')['ok'] == True",
        'r = workspace.read(path="a")\nG: r["content"] != ""': 'workspace.read(path="a")\nG: (workspace.read(path="a"))["content"] != ""',
        'req = "q1"\nagents.work_state(requestId=req)': 'agents.work_state(requestId="q1")',
        'main-chat-work.plan(goal="x", workers=[{"role": "build"}]': 'main-chat-work.plan(goal="x", workers=[{"role": "build"}])',
        'tool("terminal.exec", {"command": "rg x"})': 'terminal.exec({"command": "rg x"})',
        'agents.work_state(requestId="q")["status"]': 'agents.work_state(requestId="q")',
    }
    return all(rewrite(text)[0] == expected and rewrite(text)[1] for text, expected in cases.items())


def _mixed_arguments_parse():
    from .parser import CLParseError, parse_action
    action = parse_action('plan(goal="x", "chat-1")')
    try:
        parse_action('plan(goal="x"')
        missing = False
    except CLParseError as exc:
        missing = 'closing )' in str(exc)
    return action.arguments == {'goal': 'x'} and action.positional == ['chat-1'] and missing


def _host_repairs_calls():
    from .repair import NOTES
    host, calls = _host()
    token = NOTES.set([])
    try:
        resolved = [host.resolve_call('neyvia.workspace.read', False), host.resolve_call('workspace_read', False),
                    host.resolve_call('workspace.read', True), host.resolve_call('main-chat-work.plan', False)]
        result = host.execute('workspace.read(path="a", max_chars=5000, tab="t")')
        notes = list(NOTES.get())
    finally:
        NOTES.reset(token)
    args = calls[-1][1] if calls else {}
    return (resolved == [('workspace.read', False), ('workspace.read', False), ('workspace.read', False),
                         ('main-chat-work.plan', True)]
            and result['ok'] and args.get('maxChars') == 1000 and args.get('tabId') == 't' and len(notes) >= 2)


def _help_never_refuses():
    host, _ = _host()
    texts = [host.execute(text)['text'] for text in ('help()', 'describe(level=2, name="neyvia.workspace.read")',
                                                      'cl.describe(name="workspace.read")', 'help("workspace", "read")',
                                                      'search_help("read a file")')]
    return all('R batch refused' not in text for text in texts)


def _done_without_change_passes():
    host, _ = _host()
    read = host.execute('workspace.read(path="a")')
    reads_open_no_task = host.task_active is False
    done = host.execute('done("Read it - nothing to change.")')
    return read['ok'] and reads_open_no_task and done['ok'] and 'joining dash' in done['text']


def _readonly_shell_needs_no_g():
    from .terminal_effects import readonly
    reads = ['rg -n foo src', "Get-ChildItem 'C:/x' -Filter *.exe | Select-Object -ExpandProperty FullName", 'git status --short']
    writes = ['python x.py', 'rg foo > out.txt', 'Get-Content a | Set-Content b', 'git commit -m x',
              'curl.exe -s -o NUL http://x', "Get-ChildItem | Remove-Item"]
    return all(readonly('terminal.exec', {'command': c}) is True for c in reads) and \
        all(readonly('terminal.exec', {'command': c}) is None for c in writes)


def _stuck_change_withdrawable():
    host, _ = _host()
    host.pending_actions['q911:0:step:0'] = {'name': 'agents.work_plan'}
    refused = host.execute('done("plan")')
    withdrawn = host.execute('G- q911:0:step:0')
    done = host.execute('done("The plan launch did not run.")')
    return (not refused['ok'] and 'G- q911:0:step:0' in refused['text'] and withdrawn['ok']
            and done['ok'] and 'withdrawn as not done' in done['text'])


def checks() -> dict:
    rows = {}
    for key, check in (('cl_guard_never_blocks_a_turn', _guard_never_blocks),
                       ('cl_agent_forms_rewritten', _agent_forms_rewritten),
                       ('cl_mixed_arguments_parse', _mixed_arguments_parse),
                       ('cl_host_repairs_calls', _host_repairs_calls),
                       ('cl_help_never_refuses', _help_never_refuses),
                       ('cl_done_without_change_passes', _done_without_change_passes),
                       ('cl_readonly_shell_needs_no_g', _readonly_shell_needs_no_g),
                       ('cl_stuck_change_withdrawable', _stuck_change_withdrawable)):
        try:
            rows[key] = bool(check())
        except Exception:  # noqa: BLE001 - a crashing contract is a failing contract
            rows[key] = False
    return rows
