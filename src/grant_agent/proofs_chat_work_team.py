"""CL contracts for the plan as a team: worker harnesses, the shared board, the merge desk, lessons, rescope, small requests.

Disposable folders and a contract broker; no model runs. The live journey on a scratch service, with screenshots,
is the separate acceptance evidence (HANDOFF.md of the orchestra2 lane).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ('chat-work.worker-harnesses', 'chat-work.plan-board', 'chat-work.merge-desk', 'chat-work.plan-lessons',
             'chat-work.rescope', 'chat-work.small-stays-small')


def require(condition, contract, message):
    if not condition:
        raise ValueError(contract + ': ' + message)


def _git(cwd, *args):
    done = subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=contract', '-c', 'user.email=contract@neyvia.local', *args],
                          capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise ValueError('git ' + ' '.join(args) + ': ' + done.stderr.strip())
    return done.stdout


class _Desk:
    """The three methods the desk uses from ChatWork, over plain dicts."""
    def __init__(self, row):
        self.rows, self.lock, self.notices = {row['id']: json.loads(json.dumps(row))}, threading.RLock(), []

    def load(self, identity):
        return json.loads(json.dumps(self.rows[identity]))

    def save(self, row):
        self.rows[row['id']] = json.loads(json.dumps(row))

    def notice(self, row, text, **kwargs):
        self.notices.append(text)

    def view(self, row):
        return {'desk': row.get('desk')}

    def wait(self, identity, states, seconds=90):
        end = time.time() + seconds
        while time.time() < end:
            desk = self.rows[identity].get('desk') or {}
            if desk.get('status') in states:
                return desk
            time.sleep(0.2)
        raise ValueError('chat-work.merge-desk: desk stayed at ' + str(self.rows[identity].get('desk', {}).get('status')))


def _repo(root, name):
    from . import chat_work_team as team
    import uuid
    repo = Path(root) / name
    repo.mkdir(parents=True)
    _git(repo, 'init', '-q', '-b', 'main')
    (repo / 'settings.js').write_text("export const theme = 'light';\nexport const size = 12;\n", newline='\n')
    (repo / 'CHANGES.md').write_text('# Changes\n\n', newline='\n')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-q', '-m', 'start')
    row = {'id': uuid.uuid4().hex, 'cwd': str(repo), 'goal': 'Fix the settings screen and the sidebar', 'decisionId': None,
           'stateRoot': str(Path(root) / 'state'),
           'workers': [{'id': '1', 'role': 'build', 'app': 'codex', 'status': 'completed', 'task': 'Fix settings\nFiles: settings.js'},
                       {'id': '2', 'role': 'build', 'app': 'codex', 'status': 'completed', 'task': 'Fix sidebar\nFiles: sidebar.js'}]}
    row['team'] = team.begin(row)
    for worker in row['workers']:
        team.folder(row, worker, False)
    return repo, row


def _scoped_board(root):
    """The real MCP route with separate service/project stores and saved connected runs; no model."""
    from unittest.mock import patch
    from . import chat_work_team as team, chat_work_guard as guard
    from .connected_sessions.runs import RunStore
    from .neyvia_mcp_stdio import CompactNeyviaMCPServer
    from .neyvia_missions import chat_gateway_config
    from .proof_credential_guard import prepare_broker_fixture
    from .ui_command_bus import UICommandBus
    from .worker_wall import mark_walled
    c = CONTRACTS[1]
    state, project, other = (Path(root) / name for name in ('bound-service', 'bound-project', 'other-project'))
    for folder in (state, project, other):
        mark_walled(folder)
        prepare_broker_fixture(folder)
    identity, session = 'a' * 32, 'external:codex:owned:board-worker'
    row = {'id': identity, 'stateRoot': str(state), 'cwd': str(project),
           'mainChatId': 'external:neyvia:owned:parent',
           'workers': [{'id': '1', 'sessionId': session, 'folder': str(project)},
                       {'id': '2', 'sessionId': 'external:codex:owned:sibling', 'folder': str(other)}]}
    bus = UICommandBus(state)
    bus.put('chat-work:' + identity, row)
    stranger = {**row, 'id': 'b' * 32, 'workers': []}
    bus.put('chat-work:' + stranger['id'], stranger)
    board = team.board_path(row)
    guard.write(board, {'schema': guard.SCHEMA, 'workers': {'1': {'files': [], 'readOnly': True},
                 '2': {'files': [], 'readOnly': False}}, 'claims': [], 'posts': [], 'refusals': []})
    post = guard.post(board, '2', 'finding', 'A sibling found the settings defect.', [])
    store = RunStore(state / '.agent_control/connected_chats.sqlite3', 'owned-board-proof', lambda _: True)
    def save(run_id, sid, folder):
        store.claim({'runId': run_id, 'sessionId': sid, 'app': 'codex', 'state': 'running',
                     'workspaceRoot': str(folder)}, run_id, 0, is_free=lambda _: True,
                    register=lambda: None, unregister=lambda: None)
    save('board-run', session, project)
    save('parent-run', row['mainChatId'], project)
    save('wrong-folder-run', 'external:codex:owned:wrong-folder', other)
    def call(server, arguments, invoke=True):
        reply = server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': 'neyvia.tools.invoke' if invoke else 'neyvia.native.call', 'arguments': {
                'tool' if invoke else 'toolId': 'neyvia.agents.work_board',
                'arguments': {'workId': identity, **arguments}}}})
        require(team.BOARD_CALLER.get() is None, c, 'MCP board identity leaked after a call')
        return reply
    def value(reply, allow_refusal=False):
        require('error' not in reply, c, 'bound MCP board call failed: ' + json.dumps(reply)[:500])
        body = reply['result'].get('structuredContent')
        if body is None:
            body = json.loads(reply['result']['content'][0]['text'])
        # The native gateway returns its normal receipt around the tool result.
        require(allow_refusal or body.get('ok', True), c, 'MCP board receipt failed: ' + json.dumps(body)[:900])
        body = body.get('toolResult', body.get('result', body))
        require('posts' in body or 'post' in body or 'refused' in body, c,
                'MCP did not return the actual board result: ' + json.dumps(body)[:900])
        return body
    def denied(reply):
        body = reply.get('result', {}).get('structuredContent', {})
        return 'error' in reply or body.get('ok') is False
    old_ui = os.environ.pop('NEYVIA_UI_STATE_ROOT', None)
    try:
        with patch.dict(os.environ, {'NEYVIA_BOARD_STATE_ROOT': str(state)}):
            gateway = CompactNeyviaMCPServer(project, read_only=True, session_id='codex-run:board-run')
            read = value(call(gateway, {'action': 'read'}))
            require(read['ok'] and read['posts'][0]['id'] == post['id'] and
                    guard.read(board)['posts'][0]['readBy'] == ['1'], c, 'saved run did not identify the reading worker')
            posted = value(call(gateway, {'action': 'post', 'text': 'I will check that finding.'}, False))
            require(posted['ok'] and posted['post']['worker'] == '1', c, 'board post impersonated the owner')
            require(gateway.root.resolve() == project.resolve() and gateway._native.root.resolve() == project.resolve()
                    and gateway.permission_mode == 'read-only' and not gateway.native_mutation_tools, c,
                    'service board binding widened project permissions')
            require(not value(call(gateway, {'action': 'claim', 'files': ['settings.js']}), allow_refusal=True)['ok'], c,
                    'board binding gave a read-only worker file ownership')
            for server, args in ((gateway, {'workerId': '2', 'action': 'post', 'text': 'forged'}),
                                 (gateway, {'workId': stranger['id'], 'action': 'read'}),
                                 (gateway, {'workId': 'c' * 32, 'action': 'read'}),
                                 (CompactNeyviaMCPServer(other, read_only=True, session_id='codex-run:board-run'), {}),
                                 (CompactNeyviaMCPServer(project, read_only=True, session_id='codex-run:missing'), {}),
                                 (CompactNeyviaMCPServer(project, read_only=True, session_id='mcp-unknown'), {})):
                before = board.read_bytes()
                refused = call(server, args)
                require(denied(refused) and board.read_bytes() == before, c,
                        'foreign worker/plan/session/folder was accepted or mutated the board: ' + json.dumps(refused)[:300])
            # Full session identities use the same durable membership path; the parent remains "you".
            direct = CompactNeyviaMCPServer(project, read_only=True, session_id=session)
            require(value(call(direct, {'action': 'post', 'text': 'Full session.'}))['post']['worker'] == '1', c,
                    'full session identity lost its worker')
            parent = CompactNeyviaMCPServer(project, read_only=True, session_id=row['mainChatId'])
            require(value(call(parent, {'action': 'post', 'text': 'Owner note.'}))['post']['worker'] == 'you', c,
                    'parent was identified as a worker')
            forged = {**row, 'workers': [{**row['workers'][0], 'sessionId': 'external:codex:owned:wrong-folder'}]}
            bus.put('chat-work:' + identity, forged)
            require(denied(call(CompactNeyviaMCPServer(project, read_only=True, session_id='codex-run:wrong-folder-run'), {})),
                    c, 'a saved run in a different folder passed plan membership')
            bus.put('chat-work:' + identity, row)
        with patch.dict(os.environ, {'NEYVIA_BOARD_STATE_ROOT': str(state / 'missing-service')}):
            before = board.read_bytes()
            require(denied(call(gateway, {})) and board.read_bytes() == before and
                    not (state / 'missing-service').exists(), c,
                    'missing trusted service state created a store or fell back to another root')
        config = chat_gateway_config(project, 'ask', 'codex-run:board-run', state)['mcp_servers.neyvia']
        require(config['env']['NEYVIA_BOARD_STATE_ROOT'] == str(state.resolve()) and
                config['args'][config['args'].index('--root') + 1] == str(project.resolve()) and
                config['args'][config['args'].index('--permission-mode') + 1] == 'read-only', c,
                'Codex launch lost its separate service/project roots or permission mode')
    finally:
        if old_ui is not None:
            os.environ['NEYVIA_UI_STATE_ROOT'] = old_ui
        store.close()


def check(root, work, broker, limits):
    """Runs inside proofs_chat_work.self_check's disposable root, after its own contracts."""
    from . import chat_work, chat_work_desk as desk, chat_work_guard as guard, chat_work_policy as policy, chat_work_team as team
    from . import learning_results as results
    from .connected_sessions.claude_items import session_identity
    root = Path(root)
    passed = []

    # 1. Worker harnesses: a Claude Code parent's plan becomes Claude Code workers (Haiku, steerable terminal), "this"
    # names only the calling chat, unknown kinds are refused, three Claude Code chats at once.
    c = CONTRACTS[0]
    caller = chat_work.CALLER_CHAT.set('contract-parent')
    owner = chat_work.CALLER.set({'permissionMode': 'workspace', 'scope': 'http-owner:contract', 'ownerChannel': True})
    try:
        parent = session_identity('contract-parent')
        require(chat_work.resolve_chat('this') == parent and chat_work.resolve_chat('contract-parent') == parent
                and chat_work.resolve_chat('other-chat') == 'other-chat', c, '"this" did not name the calling Claude Code chat')
        # The plugin's tool server calls as "mcp-<pid>" with the run Neyvia started the chat with; the run names the chat (2 Nov).
        runs = type('Runs', (), {'get_run': lambda self, run_id: {'sessionId': parent} if run_id == 'r-parent' else {}})()
        require(chat_work.caller_session('mcp-44196', 'r-parent', lambda: runs) == 'contract-parent'
                and chat_work.caller_session('contract-parent', '', lambda: runs) == 'contract-parent'
                and chat_work.caller_session('mcp-44196', 'r-other', lambda: runs) == ''
                and chat_work.caller_session('mcp-44196', '', lambda: runs) == '', c,
                'a plan call from the plugin\'s tool server did not find its chat through its run')
        args = {'mainChatId': 'this', 'goal': 'Audit the settings screen and the sidebar', 'idea': 'Two audits and their fixes',
                'requestId': 'harness', 'workers': [{'role': 'build', 'task': 'Fix settings\nFiles: settings.js'},
                                                    {'role': 'review', 'task': 'Audit sidebar\nRead only: sidebar.js'}]}
        previous = os.environ.get('NEYVIA_CHAT_WORK_OPTIONS')
        os.environ['NEYVIA_CHAT_WORK_OPTIONS'] = '0'
        try:
            plan = work.plan(args)
        finally:
            os.environ.pop('NEYVIA_CHAT_WORK_OPTIONS') if previous is None else os.environ.__setitem__('NEYVIA_CHAT_WORK_OPTIONS', previous)
        require(plan['mainChatId'] == parent and {w['app'] for w in plan['workers']} == {'claude-code'}
                and {w['model'] for w in plan['workers']} == {'haiku'} and plan['maxActive'] == 3, c, 'Claude Code parent did not get Claude Code workers')
        require(plan['options']['source'] == 'off' and plan['options']['status'] == 'ready', c, 'options off switch did not keep the plan ready')
        refused = False
        try:
            team.route('build', 'other-harness')
        except ValueError:
            refused = True
        require(refused and team.route('build', 'codex') == ('codex', 'gpt-6.1-sol'), c, 'unknown worker kind was substituted')
        for run in broker.runs.values():  # earlier contracts' runs would hold the worker slots
            if run['state'] in {'running', 'queued'}:
                run['state'] = 'completed'
        before = len(broker.calls)
        # Every Claude Code worker's folder is ready (and trusted) before the first one starts (2 Nov: a starting
        # Claude Code wrote back its config and erased worker 2's trust mark).
        prepared, first, real_folder, real_new = [], {}, team.folder, broker.new
        team.folder = lambda r, w, ro: prepared.append(w['id']) or real_folder(r, w, ro)
        def launch(*a, **k):
            first.setdefault('prepared', list(prepared))
            return real_new(*a, **k)
        broker.new = launch
        try:
            started = work.control({'workId': plan['id']})
        finally:
            team.folder, broker.new = real_folder, real_new
        require({'1', '2'} <= set(first.get('prepared') or []), c, 'a worker started before its sibling\'s folder was ready: ' + str(first))
        launches = broker.calls[before:]
        from .neyvia_parallel import claude_transport
        require(len(launches) == 2 and all(o.get('transport') == claude_transport() and o.get('parentSessionId') == parent for _, _, o in launches)
                and launches[0][2]['permissionMode'] == 'auto' and launches[1][2]['permissionMode'] == 'auto'
                and not launches[1][2].get('toolScope'), c, 'Claude Code workers did not start steerable under the parent: '
                + str([(kind, o) for kind, _, o in launches])[:600] + ' ' + str(started.get('message'))[:300])
        require(all(w['status'] == 'dispatched' and w.get('startedAt') for w in started['workers']), c, 'worker start not recorded')
        # A launch refused at Claude Code's trust prompt (another Claude Code erased the mark, 2 Nov) is launched once
        # more under a new request id; the second refusal stays failed.
        import copy
        kept_row = copy.deepcopy(work.load(plan['id']))
        live = work.load(plan['id'])
        first_run = live['workers'][0]['runId']
        broker.runs[first_run].update(state='failed', error="Accept Claude Code's trust prompt for this folder on the host before continuing it in Neyvia.")
        work.observe(live, live['workers'][0], broker, allow_start=False)
        again = live['workers'][0]
        require(again['status'] == 'pending' and again.get('trustRelaunched') and not again.get('runId'), c, 'a trust-prompt launch failure was not relaunched')
        again.update(runId=first_run, status='dispatched')
        work.observe(live, again, broker, allow_start=False)
        require(again['status'] == 'failed', c, 'a second trust-prompt failure was relaunched again')
        broker.runs[first_run].update(state='running', error=None)
        work.save(kept_row)
    finally:
        chat_work.CALLER.reset(owner)
        chat_work.CALLER_CHAT.reset(caller)
    refused = False
    try:
        chat_work.resolve_chat('this')
    except ValueError:
        refused = True
    require(refused, c, '"this" resolved without a calling chat')
    # Right after a restart the calling chat's own list entry may be "still loading" or not listed yet: its stored
    # running run names its folder; an unknown chat with no running run is still refused.
    from .connected_sessions.registry import ConnectedError
    for code in ('adapter_busy', 'session_not_found'):
        def missing(identity, code=code):
            raise ConnectedError(code, 'contract: ' + code, 503)
        runs = {'live-parent': {'state': 'running', 'workspaceRoot': str(root)}}
        fake = SimpleNamespace(require_summary=missing, store=SimpleNamespace(latest=runs.get))
        found = chat_work.main_summary(fake, 'live-parent', wait=0)
        require(found.id == 'live-parent' and found.cwd == str(root), c, code + ' parent was not found from its running run')
        try:
            chat_work.main_summary(fake, 'no-such-chat', wait=0)
            require(False, c, code + ': a chat without a running run was accepted')
        except ConnectedError:
            pass
    # A Claude usage reading with one window only (availability unavailable) admits Claude Code workers while it is
    # recent by its own time, and says which window was read; an old one still holds them; other apps are unchanged.
    from datetime import datetime, timezone, timedelta
    def partial_row(age, app='claude-code'):
        at = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat().replace('+00:00', 'Z')
        reset = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat().replace('+00:00', 'Z')
        return {'limits': [{'app': app, 'window': 'seven_day', 'label': 'Weekly', 'usedPercent': 16.0, 'resetsAt': reset,
                            'at': at, 'availability': 'unavailable', 'error': 'contract: one window'}]}
    recent = policy.admission(partial_row(30), 'claude-code', 0, memory_gb=8, cap=3)
    old = policy.admission(partial_row(3600), 'claude-code', 0, memory_gb=8, cap=3)
    codex = policy.admission(partial_row(30, 'codex'), 'codex', 0, memory_gb=8)
    from .neyvia_parallel import claude_transport  # where no reading is possible, an old one paces instead of holding
    require(recent['allowed'] and 'Weekly' in recent['message'] and old['allowed'] is (claude_transport() == 'print') and not codex['allowed'], c,
            'one-window Claude usage reading: ' + str([recent['message'], old['message'], codex['message']])[:300])
    brief = policy.worker_brief({'goal': 'g', 'approach': {'title': 't'}}, {'task': 'x', 'app': 'codex'})
    require('Never stop a process by name' in brief and 'pkill' in brief, c, 'a worker brief lacks the kill-by-name rule')
    passed.append(c)

    # 2. Plan board: posts reach the other worker (read receipts), the guard claims files for their owner, refuses
    # another worker's file, a read-only worker's edit and every process kill by name; a kill by id passes.
    c = CONTRACTS[1]
    board = Path(root) / 'board.json'
    guard.write(board, {'schema': guard.SCHEMA, 'workers': {
        '1': {'title': 'Fix settings', 'files': ['settings.js'], 'readOnly': False, 'state': 'running'},
        '2': {'title': 'Fix sidebar', 'files': ['sidebar.js'], 'readOnly': False, 'state': 'running'},
        '3': {'title': 'Audit', 'files': [], 'readOnly': True, 'state': 'running'}}, 'claims': [], 'posts': [], 'refusals': []})

    def hook(worker, name, data):
        done = subprocess.run([sys.executable, '-I', guard.__file__, str(board), worker, str(root)],
                              input=json.dumps({'tool_name': name, 'tool_input': data}), capture_output=True, text=True, timeout=60)
        return done.returncode
    for command in ('taskkill //F //IM python.exe', 'taskkill /F /IM node.exe /T', 'Get-Process python | Stop-Process -Force',
                    'Stop-Process -Name node', 'pkill -f vite', 'killall python3'):
        require(guard.kill_reason(command), c, 'kill by name allowed: ' + command)
    require(not guard.kill_reason('Stop-Process -Id 4242') and not guard.kill_reason('taskkill /PID 4242 /T'), c, 'kill by id refused')
    require(hook('1', 'Bash', {'command': 'taskkill //F //IM python.exe'}) == 2, c, 'hook let a kill by name through')
    require(hook('1', 'Edit', {'file_path': str(root / 'settings.js')}) == 0, c, 'owner edit refused')
    require(hook('1', 'Write', {'file_path': str(root / 'README.md')}) == 0, c, 'first edit of an unowned file was not claimed')
    require(hook('2', 'Write', {'file_path': str(root / 'README.md')}) == 2, c, 'second worker could edit a claimed file')
    require(hook('2', 'Edit', {'file_path': str(root / 'settings.js')}) == 2, c, 'second worker could edit an owned file')
    require(hook('3', 'Edit', {'file_path': str(root / 'x.js')}) == 2, c, 'read-only worker could edit')
    post = guard.post(board, '1', 'finding', 'The settings theme default was light; worker 1 makes it dark.', ['settings.js'])
    seen = guard.read_posts(board, '2', None)
    saved = guard.read(board)
    require([p['id'] for p in seen['posts']] == [post['id']] and saved['posts'][0]['readBy'] == ['2'], c, 'post not read by the other worker')
    own = guard.read_posts(board, '1', None)
    require(not own['posts'], c, 'a worker was shown its own post as news')
    require([p['id'] for p in own['yours']] == [post['id']], c, 'a worker could not see its own post on the board')
    _scoped_board(root)
    require(len(saved['refusals']) == 3 and any(r['path'] == 'README.md' for r in saved['refusals']), c, 'refused edits not recorded')
    passed.append(c)

    # 3. Merge desk: an easy clash resolves by itself; a real one stops, leaves the project untouched and asks plainly;
    # the choice applies; Accept is one commit in the project and a kept outcome; Reject changes nothing.
    c = CONTRACTS[2]
    repo, row = _repo(root, 'desk-easy')
    a, b = (Path(w['folder']) for w in row['workers'])
    (a / 'settings.js').write_text("export const theme = 'dark';\nexport const size = 12;\n", newline='\n')
    (a / 'CHANGES.md').write_text('# Changes\n\n- settings: dark theme\n', newline='\n')
    (b / 'sidebar.js').write_text("export const items = ['Home'];\n", newline='\n')
    (b / 'CHANGES.md').write_text('# Changes\n\n- sidebar: items list\n', newline='\n')
    # The guard's own files sit ignored in a worker's folder; naming them in a git add pathspec once stopped the desk (2 Nov).
    for name in ('.claude/settings.local.json', '.agent_control/options/x.json'):
        (a / name).parent.mkdir(parents=True, exist_ok=True)
        (a / name).write_text('{}', newline='\n')
    row['decisionId'] = results.decide(row['cwd'], loop='main-chat', question=row['goal'], options=[{'id': 'original'}], chosen={'id': 'original'},
                                       source={'workId': row['id']}, decision_id=row['id'])
    store = _Desk(row)
    desk.start(store, store.rows[row['id']])
    ready = store.wait(row['id'], {'ready', 'conflict', 'failed'})
    require(ready['status'] == 'ready' and ready['easy'] and ready['easy'][0]['file'] == 'CHANGES.md' and ready['passed'], c, 'easy clash not resolved: ' + str(ready.get('message')))
    head = _git(repo, 'rev-parse', 'HEAD').strip()
    desk.accept(store, store.load(row['id']))
    require(_git(repo, 'rev-list', '--count', head + '..HEAD').strip() == '1' and 'sidebar: items list' in (repo / 'CHANGES.md').read_text()
            and 'settings: dark theme' in (repo / 'CHANGES.md').read_text(), c, 'accept did not apply one commit with both changes')
    require(not set(_git(repo, 'ls-files').split()) & {'.claude/settings.local.json', '.agent_control/options/x.json'}, c, 'a guard file reached the project')
    kept = results.read(row['cwd'], decision_id=row['id'])[0]['outcomes']
    require(any(o['kind'] == 'user-kept' for o in kept) and not _git(repo, 'branch', '--list', 'chat-work/*').strip(), c, 'kept outcome or cleanup missing')
    repo, row = _repo(root, 'desk-real')
    a, b = (Path(w['folder']) for w in row['workers'])
    (a / 'settings.js').write_text("export const theme = 'dark';\nexport const size = 12;\n", newline='\n')
    (b / 'settings.js').write_text("export const theme = 'system';\nexport const size = 12;\n", newline='\n')
    # Both also add a line to CHANGES.md: the person's choice must not drop the second line (a global "-X ours" did, 2 Nov).
    (a / 'CHANGES.md').write_text('# Changes\n\n- settings: dark theme\n', newline='\n')
    (b / 'CHANGES.md').write_text('# Changes\n\n- settings: system theme\n', newline='\n')
    store = _Desk(row)
    desk.start(store, store.rows[row['id']])
    stopped = store.wait(row['id'], {'ready', 'conflict', 'failed'})
    require(stopped['status'] == 'conflict' and 'settings.js' in stopped['conflict']['question'] and 'keep worker 2' in stopped['conflict']['question'].lower()
            and "theme = 'light'" in (repo / 'settings.js').read_text() and not _git(repo, 'status', '--porcelain').strip(), c, 'real conflict was not stopped plainly')
    require([e['file'] for e in stopped['conflict'].get('easy') or []] == ['CHANGES.md'] and 'CHANGES.md' in stopped['message'], c,
            'the easy clash beside the real one was not reported as settled: ' + str(stopped.get('message')))
    desk.resolve(store, store.load(row['id']), 'second')
    chosen = store.wait(row['id'], {'ready', 'failed'})
    result = Path(row['team']['container']) / 'desk'
    require(chosen['status'] == 'ready' and any(e['file'] == 'CHANGES.md' and not e.get('chosen') for e in chosen['easy'])
            and "theme = 'system'" in (result / 'settings.js').read_text()
            and '- settings: dark theme' in (result / 'CHANGES.md').read_text() and '- settings: system theme' in (result / 'CHANGES.md').read_text(),
            c, 'the choice did not merge, or it dropped the other worker\'s added line: ' + str(chosen.get('message')))
    desk.reject(store, store.load(row['id']))
    require("theme = 'light'" in (repo / 'settings.js').read_text() and store.rows[row['id']]['desk']['status'] == 'rejected', c, 'reject changed the project')
    passed.append(c)

    # 4. Lessons: a finished-and-kept plan ranks above a rejected one; a file one worker needed mid-run is owned from
    # the start by the matching worker of the next similar plan; the off switch removes lessons.
    c = CONTRACTS[3]
    project = root / 'lessons'
    project.mkdir()
    rejected = results.decide(project, loop='main-chat', question='Audit the settings screen and sidebar, fix them', options=[{'id': 'original'}],
                              chosen={'id': 'original'}, source={}, decision_id='a' * 32)
    results.observe(project, rejected, 'rejected', {'shape': [{'title': 'One big worker'}]})
    kept_id = results.decide(project, loop='main-chat', question='Audit the settings screen and the sidebar, then fix them', options=[{'id': 'original'}],
                             chosen={'id': 'original'}, source={}, decision_id='b' * 32)
    results.observe(project, kept_id, 'superseded', {'type': 'scope-change', 'workerId': '1', 'title': 'Fix settings screen', 'role': 'build',
                                                     'added': ['theme.css'], 'removed': []})
    results.observe(project, kept_id, 'completed', {})
    results.observe(project, kept_id, 'user-kept', {'shape': [{'title': 'Fix settings screen', 'role': 'build', 'files': ['settings.js']},
                                                              {'title': 'Fix sidebar', 'role': 'build', 'files': ['sidebar.js', 'index.html', 'index.html']}]})
    lessons = team.precedents(project, 'audit the settings screen and the sidebar and fix them')
    require(lessons and lessons[0]['verdict'] == 'kept' and lessons[-1]['verdict'] == 'rejected', c, 'kept plan not favoured')
    # The sidebar builder also lists what it reads: a Files line wins, so it still writes (it ran read only before 2 Nov).
    workers = [{'role': 'build', 'task': 'Fix settings screen\nFiles: settings.js'}, {'role': 'build', 'task': 'Fix sidebar\nFiles: sidebar.js\nRead only: check.mjs'}]
    from .orchestration_planner import contract
    both = contract(workers[1], project)
    require(not both['readOnly'] and both['files'] == ['sidebar.js'], c, 'a builder with a Read only line was made read only')
    shaped = team.apply('audit the settings screen and the sidebar and fix them', workers, project)
    require(shaped['applied'] and 'theme.css' in workers[0]['task'] and 'theme.css' not in workers[1]['task'] and shaped['line'], c, 'lesson not applied')
    # The kept plan's final split carries forward too (the sidebar worker owned index.html when it was kept).
    require('index.html' in workers[1]['task'] and 'index.html' not in workers[0]['task'] and 'as in your kept plan' in shaped['line']
            and shaped['line'].count('index.html') == 1, c,
            "the kept plan's file split was not carried forward: " + shaped['line'])
    os.environ['NEYVIA_CHAT_WORK_LEARN'] = '0'
    try:
        require(team.precedents(project, 'audit the settings screen and the sidebar and fix them') == [], c, 'off switch ignored')
    finally:
        os.environ.pop('NEYVIA_CHAT_WORK_LEARN')
    passed.append(c)

    # 5. Rescope: a running worker's files change mid-run, it is told at once, the change is recorded as a lesson; an
    # overlap with another worker and a write/read-only switch are refused.
    c = CONTRACTS[4]
    owner = chat_work.CALLER.set({'permissionMode': 'workspace', 'scope': 'http-owner:contract', 'ownerChannel': True})
    live = work.load(plan['id'])
    for worker in live['workers']:
        broker.runs[worker['runId']].update(canSteer=True)
    steered = []
    broker.steer = lambda run, text, sender=None: steered.append(text) or {'runId': run}
    changed = work.control({'workId': plan['id'], 'action': 'rescope', 'workerId': '1',
                            'text': 'Fix settings\nFiles: settings.js, theme.css, theme.css\nAlso give the theme a dark default.'})
    require(changed['delivery'] == 'steered' and steered and 'theme.css' in steered[-1] and changed['workers'][0]['scopeChanges'][0]['added'] == ['theme.css'],
            c, 'running worker was not told its new scope')
    # A repeated file is owned once, and an edited instruction reaches the worker, not only Files and Done when (2 Nov).
    require(steered[-1].count('theme.css') == 2 and 'New instructions: Also give the theme a dark default.' in steered[-1], c,
            'scope change repeated a file or dropped the new instruction: ' + steered[-1][:300])
    require(any(o['kind'] == 'superseded' and o['evidence'].get('type') == 'scope-change' for o in results.read(root, decision_id=plan['decisionId'])[0]['outcomes']),
            c, 'scope change not recorded for the planner')
    refused = False
    try:
        work.control({'workId': plan['id'], 'action': 'rescope', 'workerId': '2', 'text': 'Audit sidebar\nFiles: sidebar.js'})
    except ValueError:
        refused = True
    require(refused and work.load(plan['id'])['workers'][1]['task'] == 'Audit sidebar\nRead only: sidebar.js', c, 'started read-only worker switched to writing')
    chat_work.CALLER.reset(owner)
    passed.append(c)

    # 6. Small requests stay small: no planning note for a short or single-step message or for a worker; one for a
    # substantial top-level request; the off switch removes it.
    c = CONTRACTS[5]
    for small in ('fix the typo in the README', 'What does this function do?', 'rename foo to bar in utils.py please'):
        require(team.planner_note(small, None) == '', c, 'small request got a plan note: ' + small)
    big = 'Audit the settings screen and the sidebar, fix what you find, and give me one change to accept'
    require('main-chat-work.plan' in team.planner_note(big, None), c, 'substantial request got no plan note')
    require(team.planner_note(big, None, parent='external:claude-code:x:parent') == '', c, 'worker got a plan note')
    require(team.planner_note(team.WORKER_MARK + ' ' + big, None) == '', c, 'worker brief got a plan note')
    os.environ['NEYVIA_CHAT_WORK_AUTO'] = '0'
    try:
        require(team.planner_note(big, None) == '', c, 'off switch ignored')
    finally:
        os.environ.pop('NEYVIA_CHAT_WORK_AUTO')
    # One switch turns every team behaviour off at once.
    os.environ['NEYVIA_CHAT_WORK_TEAM'] = '0'
    try:
        require(team.planner_note(big, None) == '' and not any(team.on(name) for name in team.TEAM_SWITCHES), c, 'team off switch ignored')
    finally:
        os.environ.pop('NEYVIA_CHAT_WORK_TEAM')
    require(all(team.on(name) for name in team.TEAM_SWITCHES if name not in os.environ), c, 'team switch stuck off')
    off = policy.options_off('idea', 'goal')
    require(off['status'] == 'ready' and off['packet']['recommendation'] == 'original' and not off['packet']['alternatives'], c, 'options off switch')
    passed.append(c)
    return passed
