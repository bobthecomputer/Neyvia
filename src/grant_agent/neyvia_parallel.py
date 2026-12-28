"""Parallel branches, one durable run with connected sessions and ordered Git merges.

HTTP GET /api/ui/parallel[?run=id], POST {operation,...args} uses the standard
UI envelope {ok:true,data:Result}. Result is {ok:true,runs:[Run]} for list,
{ok:true,run:Run} otherwise. Start adds worktrees:[{track,worktree,branch}] and
sessions:{main:session|null,workers:{track:session|null}}. Settle adds receipt.
Run={id,repo,goal,base,baseCommit,integrationBranch,integrationWorktree,createdAt,
updatedAt,state,main:Lane,tracks:[Lane],mergeOrder:[id],conflict,checks,settings,
finish,receipt,error,logPath}. Lane={id,title,brief,agent,model,effort,worktree,
branch,session,runId,liveState,lastActivity,pendingRequest,error,state,questions,
commitsAhead,summary,mergeResult}. Questions={id,question,answer,askedAt,
answeredAt,delivery}. Conflict={track,previousTracks,files,summaries,sides,
resolvedTracks,resolvedCommit,base?} (base: with new commits of the project itself, track is then main). Run may add
resolutions:[{track,commit,files,at}] (each conflict resolved, in order), leftOut:[id] (put together without these, which
had not finished when the run was stopped), owner:{pid,startedAt,check?} (who merges or checks now),
unsaved:{files:{id:[name]},at} (what only the copies hold, as it was named to the person).
Checks={passed,command,exitCode,output,commit,made?,changed?} (commit: what the check began with; made: {name: print} of files
the check itself wrote; changed:[name]: somebody changed these files or committed while it ran, so passing did not count).
Finish={into,commit,unchecked?,notIn?} (notIn:[name] what the check wrote and stays in the copy). The person's Finish may name the
commit they saw (commit: Checks.commit); without it the one their window was last shown counts. Run may add
kept:[{folder,files:{name:print},at}] (copies of what a check wrote, made before Neyvia took it out of the way). Receipt={removed,deletedBranches,
keptBranches,worktrees,tracks:[{track,worktree,status,method,branch,branchStatus,
error?}]}. Run may add startFailure:{settleable:true}; Lane may add
checkoutReady:bool (false only before initial checkout, before any session).
Exact types/actions:
plans/logs/PARALLEL-contract.md.
State and JSONL events live in backend-root/.agent_control/parallel.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from copy import deepcopy
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

from .chat_run_control import process_replaced, process_started_at, this_worker, worker_place
from .harness_jobs import _atomic_write_json
from . import neyvia_parallel_git as vcs
from .subprocess_utils import capture_bounded_process, cmd_folder
from .tool_discovery import command_env

TEXT = {'type': 'string', 'minLength': 1}
ROUTE = {'type': 'object', 'properties': {
    'agent': {'type': 'string', 'enum': ['neyvia', 'claude-code', 'codex', 'opencode']},
    'model': TEXT, 'effort': {'type': 'string', 'enum': ['low', 'medium', 'high']}}, 'additionalProperties': False}
TRACK = {'type': 'object', 'properties': {**ROUTE['properties'], 'id': TEXT, 'title': TEXT, 'brief': TEXT},
         'required': ['id', 'title', 'brief'], 'additionalProperties': False}
DEFINITIONS = [
    ('parallel.start', 'Start a main agent and 1–8 workers in separate branches and worktrees.',
     {'repo': TEXT, 'base': TEXT, 'goal': TEXT, 'tracks': {'type': 'array', 'items': TRACK, 'minItems': 1, 'maxItems': 8},
      'main': ROUTE, 'allowFinish': {'type': 'boolean'}, 'checkCommand': TEXT, 'helpers': {'type': 'string', 'enum': ['ask', 'free']},
      'checkTimeoutSeconds': {'type': 'integer', 'minimum': 1, 'maximum': 3600},
      'sparsePaths': {'type': 'array', 'items': TEXT, 'minItems': 1}}, ['repo', 'goal', 'tracks']),
    ('parallel.state', 'Observe saved runs, current session activity and Git state.', {'run': TEXT}, []),
    ('parallel.ask', 'Send a worker question to the main agent through the connected inbox.', {'run': TEXT, 'track': TEXT, 'question': TEXT}, ['run', 'track', 'question']),
    ('parallel.answer', 'Deliver the main agent answer to the worker, including mid-turn.', {'run': TEXT, 'track': TEXT, 'answer': TEXT, 'questionId': TEXT}, ['run', 'track', 'answer']),
    ('parallel.done', 'Verify a clean committed worker branch and merge when all tracks are done.', {'run': TEXT, 'track': TEXT, 'summary': TEXT}, ['run', 'track', 'summary']),
    *[('parallel.' + op, description, {'run': TEXT}, ['run']) for op, description in [
        ('merge', 'Merge ready worker branches in track order; pause and notify on conflict.'),
        ('resolved', 'Verify staged conflict resolution, commit the merge and continue.'),
        ('settle', 'Stop owned sessions and safely remove clean worktrees; retain unmerged branches.'),
        ('resume', 'Send each worker whose turn ended before its track was done (cut off by a restart, failed, or stopped early) back to its track. Worktrees and branches are untouched.'),
        ('stop', 'Stop only this run main and worker sessions, preserving branches and worktrees.')]],
    ('parallel.finish', 'With checks passed and allowFinish enabled, integrate into the clean base checkout.',
     {'run': TEXT, 'into': TEXT}, ['run']),
]
MUTATIONS = {row[0] for row in DEFINITIONS} - {'parallel.state'}
ACTIVE = {'queued', 'running', 'waiting_approval', 'waiting_input'}
_locks = {}
_lock = threading.Lock()
_tails = {}
_tail_reads = set()
_acts = {}  # how often each turn used a tool, other than to ask for a step of its run
_OWN_STEP = re.compile(r'parallel[._](?:merge|resolved|finish)\b')
_observations = {}
_observing = set()


def listen(service):
    if getattr(service, '_parallel_listener', False):
        return
    service._parallel_listener = True
    def receive(event):
        item = event.get('item') or {}
        data = item.get('data') or {}
        text = data.get('text') or data.get('output') or data.get('title')
        name = str(data.get('name') or '')
        if event.get('runId') and item.get('kind') in {'tool', 'diff'} and not _OWN_STEP.search(name) and not (
                'neyvia' in name and _OWN_STEP.search(str(data.get('input') or ''))):
            key = (str(service.bus.root), event['runId'])
            _acts[key] = _acts.get(key, 0) + 1
        if text:
            for identity in (event.get('runId'), event.get('sessionId')):
                if identity and (said := _said(item)):
                    _tails[(str(service.bus.root), identity)] = said
    service.broker().add_event_listener(receive)


def _said(item):
    """What an agent said or does, for its line on the card: never what a tool answered or what was written to the agent."""
    data = item.get('data') or {}
    if item.get('kind') == 'user':
        return ''
    words = (data.get('title') or data.get('name')) if item.get('kind') == 'tool' else (data.get('text') or data.get('title'))
    return str(words or '')[-500:]


def activity(service, row):
    key = (str(service.bus.root), row['session'])
    cached = _tails.get((str(service.bus.root), row['runId'])) or _tails.get(key)
    if cached:
        return cached
    # Adapter transcript reads can take 30 s. Never put them on the 2 s pane/mod poll.
    if row['session'] and key not in _tail_reads:
        _tail_reads.add(key)
        def read():
            try:
                items = service.broker().read(row['session'], limit=5).get('items', [])
                _tails[key] = next(filter(None, map(_said, reversed(items))), '')
            except Exception as exc:
                _tails[key] = 'Activity unavailable: ' + str(exc)[:150]
            finally:
                _tail_reads.discard(key)
        threading.Thread(target=read, name='parallel-tail', daemon=True).start()
    return row['lastActivity']


def now():
    return datetime.now(timezone.utc).isoformat()


def run_lock(root, identity):
    with _lock:
        return _locks.setdefault((str(Path(root).resolve()), identity), threading.RLock())


def store(root):
    path = Path(root) / '.agent_control' / 'parallel'
    path.mkdir(parents=True, exist_ok=True)
    return path


def load(root, identity):
    if not re.fullmatch(r'parallel-[a-f0-9]{12}', str(identity or '')):
        raise ValueError('Choose a saved parallel run')
    path = store(root) / (identity + '.json')
    if not path.exists():
        raise ValueError('Parallel run not found')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except ValueError as damaged:
        raise ValueError('The record of this parallel run is damaged. Its branches are still there: look for them in the project with Git.') from damaged


def save(root, run, event, details=None):
    run['updatedAt'] = now()
    _atomic_write_json(store(root) / (run['id'] + '.json'), run)
    with Path(run['logPath']).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'at': run['updatedAt'], 'event': event, 'details': details or {}}) + '\n')
    from .mission_timeline import changed
    session = (run.get('main') or {}).get('session')
    changed(root, 'parallel:' + run['id'], *(['chat:' + session] if session else []), *([run['missionId']] if run.get('missionId') else []))


def route(args, root=None):
    app = args.get('agent') or 'neyvia'
    if app not in {'neyvia', 'claude-code', 'codex', 'opencode'}:
        raise ValueError('Choose neyvia, claude-code, codex or opencode')
    model = args.get('model')
    if app == 'neyvia' and not model and root is not None:
        from .connected_sessions.neyvia_options import other_route
        model = other_route(root)  # where Neyvia's usual ChatGPT models cannot run: the one a new chat starts on
    model = model or {'neyvia': 'neyvia-agent|openai-codex|gpt-6.1-sol', 'claude-code': 'claude-haiku-5-5', 'codex': 'gpt-6.1-sol'}.get(app)
    if app == 'opencode' and not model:
        raise ValueError('Select an explicit OpenCode model')
    effort = args.get('effort', 'low')
    if effort not in {'low', 'medium', 'high'}:
        raise ValueError('Choose low, medium or high effort')
    return {'agent': app, 'model': model, 'effort': effort}


def claude_transport():
    """Claude Code helpers use the plan's own limits where that mode exists (a hidden terminal, Windows only so far).
    On any other host they used to fail before their first step; there they run in print mode instead, and the lane
    says so, because print mode is billed to the Agent SDK credit rather than the plan."""
    from .connected_sessions.claude_terminal import terminal_available
    return 'terminal' if terminal_available()[0] else 'print'


# A run the PC owner starts with helpers "free" gives each helper full access in its own worktree, so Neyvia answers its
# routine approval cards (owner_trust.decide). What still asks with full access on (owner_trust.STILL_ASKS: public or
# forced pushes, deleting outside the project, spending, messaging people, credentials) still reaches the owner. Only the
# owner can choose it.
FREE_MODE = {'claude-code': 'bypassPermissions', 'codex': 'full', 'neyvia': 'full-access', 'opencode': 'full-access'}  # each harness's own name for it


def options(lane):
    return {'model': lane['model'],
            **({'effort': lane['effort']} if lane['agent'] != 'opencode' else {}),  # OpenCode takes none, and refused every start with one
            **({'transport': claude_transport()} if lane['agent'] == 'claude-code' else {}),
            **({'permissionMode': lane['permissionMode'], 'accessFrom': 'person'} if lane.get('permissionMode') else {})}


def lane(identity, title, brief, selected, folder, branch):
    billing = ({'transport': claude_transport(), **({'billingNote': 'Runs on Agent SDK credit: plan-limits mode is not built for this host.'} if claude_transport() == 'print' else {})}
               if selected.get('agent') == 'claude-code' else {})
    return {'id': identity, 'title': title, 'brief': brief, **selected, **billing, 'worktree': str(folder), 'branch': branch,
            'session': None, 'runId': None, 'liveState': None, 'lastActivity': '', 'pendingRequest': None,
            'error': None, 'state': 'starting', 'questions': [], 'commitsAhead': 0, 'summary': None, 'mergeResult': None}


def observe(service, run):
    broker = service.broker()
    listen(service)
    rows = [run['main'], *run['tracks']]
    for row in rows:
        follow(broker, row)
    # Live events and the owning run store are fresh observations. Provider
    # discovery/recovery belongs to connection listing, not every CL predicate.
    current = broker._latest_runs([r['session'] for r in rows if r['session']], recover=False)
    only_looked = set()
    for row in rows:
        if row['runId']:
            live = current.get(row['session']) or broker.get_run(row['runId'])
            row['runId'] = live['runId']
            row.update(session=live.get('sessionId') or row['session'], liveState=live['state'],
                       pendingRequest=live.get('pendingRequest'), error=live.get('error'))
            if row['agent'] not in COMMITS and live['state'] not in ACTIVE and (live.get('permissionMode') or 'read-only') == 'read-only':
                only_looked.add(row['id'])
        row['lastActivity'] = activity(service, row)
        if Path(row['worktree']).exists():
            try:
                row['commitsAhead'] = vcs.ahead(row['worktree'], run['baseCommit'])
            except (FileNotFoundError, ValueError):
                if vcs.worktree_status(run['repo'], run['id'], row['worktree']) != 'orphan':
                    raise
                row['error'] = 'Worktree metadata missing; settle can remove this orphan'
                if vcs.git(run['repo'], 'show-ref', '--verify', 'refs/heads/' + row['branch'], check=False).returncode == 0:
                    row['commitsAhead'] = vcs.ahead(run['repo'], run['baseCommit'], row['branch'])
    end_if_stuck(service, run, only_looked)
    return run


def end_if_stuck(service, run, only_looked):
    """A run from before start() refused such agents: a worker that could only look has stopped, and its part can never come."""
    def stuck(state):
        return [r['title'] for r in state['tracks'] if r['id'] in only_looked and r['state'] in {'working', 'asking'}]
    if run['state'] != 'working' or not stuck(run):
        return
    with run_lock(service.bus.root, run['id']):
        saved = load(service.bus.root, run['id'])
        if saved['state'] == 'working' and (parts := stuck(saved)):
            saved.update(state='failed', error=(
                'This run cannot finish. Its agent for ' + ', '.join(parts) + ' could only look, not change files or hand in its part, and '
                'has stopped. Clear the run away and start it again with Claude Code or Codex agents.'))
            save(service.bus.root, saved, 'run.cannot_finish', {'parts': parts})
        run.update(state=saved['state'], error=saved['error'], updatedAt=saved['updatedAt'])


def pane_state(service, run):
    """Return atomic state immediately; session/Git enrichment runs off the poll."""
    key = (str(service.bus.root), run['id'])
    with _lock:
        cached = _observations.get(key)
        result = deepcopy(cached) if cached and cached['updatedAt'] == run['updatedAt'] else run
        if key not in _observing and run['state'] != 'settled':
            _observing.add(key)
            def refresh():
                try:
                    value = observe(service, deepcopy(run))
                    with _lock:
                        _observations[key] = value
                finally:
                    with _lock:
                        _observing.discard(key)
            threading.Thread(target=refresh, name='parallel-state', daemon=True).start()
    return result


def follow(broker, row):
    """An agent that never started may have been started again from its own chat: the run goes on with that one."""
    from .connected_sessions.runs import is_pending
    again = broker.started_again(row['session']) if row['runId'] and is_pending(row['session']) else None
    if again:
        row.update(runId=again['runId'], session=again.get('sessionId') or row['session'], liveState=again['state'])


def deliver(service, run, row, text):
    """Give an agent of this run a message. One that never started gets its first message before it; ``text`` '' is that alone."""
    from .connected_sessions.authors import automation
    sender = automation("parallel", run['id'])
    broker = service.broker()
    follow(broker, row)
    if row['runId']:
        live = broker._latest_runs([row['session']], recover=False).get(row['session']) if row['session'] else None
        live = live or broker.get_run(row['runId'])
        row['runId'] = live['runId']
        row['session'] = live.get('sessionId') or row['session']
        if live['state'] in ACTIVE:
            if live.get('canSteer'):
                from .agents_message import NOT_TAKEN, send_next
                try:
                    broker.steer(row['runId'], text, sender=sender)
                except Exception as exc:  # noqa: BLE001 - its turn is just ending: the message is its next one
                    if getattr(exc, 'code', '') not in NOT_TAKEN or not row['session']:
                        raise
                    send_next(broker, row['session'], row['runId'], text, options=options(row), sender=sender)
                    return {'delivery': 'next turn', 'runId': row['runId']}
                # A steer that lands in the last seconds of a turn is shown but never answered (15 Oct, greet
                # worker): confirm it reached a live turn, else send it again as the next turn.
                threading.Thread(target=_confirm_steer, args=(service, run, row, text, row['runId']), daemon=True,
                                 name='parallel-confirm-' + row['id']).start()
                return {'delivery': 'steered', 'runId': row['runId']}
            if row['agent'] == 'claude-code' and row['session']:
                from .claude_code_activity import message
                return message(service, {'to': row['session'], 'text': text}, sender=sender)
            raise ValueError('This active session cannot receive a message; retry when idle')
    if not row['session']:
        raise ValueError('Session has not started yet')
    # Its agent never came to have a conversation (a restart while it waited for room): it begins from its first message.
    from .connected_sessions.runs import is_pending
    unstarted = is_pending(row['session']) and broker.never_began(row['session']) is not None
    live = broker.send(row['session'], text, 'parallel-msg-' + uuid.uuid4().hex,
                       {**options(row), 'restart': True} if unstarted else options(row), sender=sender)
    row['runId'], row['session'] = live['runId'], live.get('sessionId') or row['session']
    row['liveState'] = live['state']
    return {'delivery': 'new turn', 'runId': live['runId']}


RESEND_CLOSED = {'stopped', 'settled', 'finished', 'failed'}
RESUME_TEXT = ('Your turn was cut off: the service that was running it restarted. Your worktree is intact, including files you '
               'had written but not committed. Look at what is already there, then continue your track from that point '
               'until its done condition is met. Commit inside your own folder as pieces are finished.')


def resume(service, run):
    """Send each agent whose turn ended before its track was done back to it. One that cannot go on does not hold up the
    others: it says why, and the next Resume tries it again."""
    from .connected_sessions.runs import is_pending
    broker, resumed, seen, refused = service.broker(), [], {}, []
    for row in [run['main'], *run['tracks']]:
        if not row.get('runId') or row.get('state') in {'done', 'merged'}:
            continue
        try:
            follow(broker, row)
            turn = broker.get_run(row['runId'])
            state, never = turn['state'], bool(turn.get('neverSent')) and is_pending(row['session'])
            if row is run['main'] and not never:
                continue  # it waits for its workers; only one that never started is behind
            seen[row['title']] = state
            if state in ACTIVE:
                continue
            deliver(service, run, row, '' if never else RESUME_TEXT)  # nothing was cut off when nothing had begun
            row['error'] = None
            resumed.append(row['id'])
        except Exception as exc:  # noqa: BLE001 - said on this agent; the others go on
            row['error'] = str(exc)
            refused.append(row['title'] + ': ' + str(exc))
    said = 'Could not go on: ' + '; '.join(refused) if refused else None
    if not resumed:
        raise ValueError(said or 'Every unfinished worker is still working; nothing to resume ('
                         + ', '.join(f'{k} is {v}' for k, v in seen.items()) + ')')
    run['state'], run['error'] = 'working', said
    run.pop('leftOut', None)


def _confirm_steer(service, run, row, text, run_id, *, wait_seconds=600.0, poll_seconds=3.0):
    """Resend a steered message as a new turn when the run ended without an answer after it.

    Waits until the steered run is no longer active (up to ``wait_seconds``). The decision and the save
    happen under the run lock on a freshly loaded run, so a stop, settle, answer or done recorded in the
    meantime wins and is never overwritten by this thread's older snapshot."""
    import time
    deadline = time.monotonic() + wait_seconds
    broker = service.broker()
    root = service.bus.root
    while time.monotonic() < deadline:
        time.sleep(poll_seconds)
        try:
            live = broker.get_run(run_id)
        except Exception:  # noqa: BLE001 - the run record may be gone
            return
        if live['state'] in ACTIVE:
            continue
        session = live.get('sessionId') or row.get('session')
        if not session:
            return
        if live.get('notTaken') or (broker.latest_run(session) or live)['runId'] != run_id:
            return  # the chat already goes on with it as its next turn, or with a later one
        try:
            page = broker.read(session, limit=6)
        except Exception:  # noqa: BLE001
            return
        items = page.get('items') or []
        ours = [n for n, item in enumerate(items) if item.get('kind') == 'user' and text in str((item.get('data') or {}).get('text') or '')]
        if not ours or any(item.get('kind') == 'assistant' for item in items[ours[-1] + 1:]):
            return
        with run_lock(root, run['id']):
            try:
                fresh = load(root, run['id'])
            except ValueError:
                return
            lane = next((r for r in [fresh['main'], *fresh['tracks']] if r['id'] == row['id']), None)
            if (fresh['state'] in RESEND_CLOSED or lane is None or lane['runId'] != run_id
                    or lane['state'] in {'done', 'merged', 'settled', 'stopped'}):
                return  # something newer moved this lane: a stop, a settle, a done, or another turn
            try:
                from .connected_sessions.authors import automation
                resent = broker.send(session, text, 'parallel-resend-' + uuid.uuid4().hex, options(lane), sender=automation("parallel", run['id']))
            except Exception as exc:  # noqa: BLE001 - reported in the run log, never raised into the caller
                save(root, fresh, 'delivery.resend_failed', {'track': lane['id'], 'error': str(exc)})
                return
            lane['runId'] = row['runId'] = resent['runId']
            lane['liveState'] = row['liveState'] = resent['state']
            save(root, fresh, 'delivery.resent', {'track': lane['id'], 'runId': resent['runId'], 'after': run_id})
        return


# The agents that can write and commit in a copy without full access: the others start read-only there, or cannot commit.
COMMITS = {'claude-code', 'codex'}
ASKED = 'parallel-start:'  # what the person is asked under when a chat wants to start a run


def starts_free(root, agent):
    """Neyvia's own agent starts with full access where the person switched Danger mode on, and can then do its part."""
    from .neyvia_workspace_tools import danger_mode
    return agent == 'neyvia' and danger_mode(root)


def asks_to_start(name, arguments):
    """A chat's call to start a run. It starts nothing: it puts the plan before the person, whose yes starts it (propose). So a
    chat that may change files may make it although starting runs is in no grant; one with nothing to show stays refused."""
    return (name == 'neyvia.parallel.start' and isinstance(arguments, dict)
            and all(arguments.get(key) for key in ('repo', 'goal', 'tracks')))


def _short(text, most):
    return text if len(text) <= most else f'{text[:most]} ... and {len(text) - most} more characters, see the details'


def _asked_with_the_plan(command):
    """Whether the question about the plan shows this check command whole, exactly as it runs. Then one yes answers both."""
    from .shown_text import shown
    return bool(command) and len(command) <= 500 and shown(command) == command


def _question(run):
    lanes, base = run['tracks'], run['base']
    check = run['settings']['checkCommand'] or run['settings']['projectCheck']
    agents = '; '.join(f"{row['title']} ({row['agent']}, {row['model']})" for row in lanes)
    then = ('When this check passes, the result goes into ' + base + ' without another question.' if run['settings']['allowFinish'] and check else
            'Nothing goes into ' + base + ' until you press Finish.')
    return (f"A chat wants to start {len(lanes) + 1} agents on {run['repo']}: one that leads ({run['main']['agent']}, {run['main']['model']}) "
            f"and {len(lanes)} on parts of the work, each in a copy and on a branch of its own. "
            f"They use your plans or keys, and ask you what any new chat would ask you. Goal: {_short(run['goal'], 300)}. Parts: {_short(agents, 600)}. "
            + (f"The merged work is checked with this command, which runs on this computer outside the chat's limits: {_short(check, 500)} . "
               + ('Your yes allows it for this run. ' if _asked_with_the_plan(run['settings']['checkCommand']) else '') if check else
               'No check is set for the merged work. ') + then)


def _started(service, key, *, over=False):
    """The run the person's yes to this very plan started, while it is not over yet. ``over``: also one that is."""
    try:
        run = load(service.bus.root, service.bus.get('run:' + key))
    except ValueError:
        return None
    return None if not over and run['state'] in {'finished', 'settled', 'stopped', 'failed'} else run


def propose(service, args):
    """A chat asks the person for a run. Nothing is started, and no copy is made, before their yes."""
    from .chat_sharing import app_of, asking_chat
    chat = asking_chat(service.bus.root).get('session_id') or ''
    if app_of(chat) in COMMITS:  # without another word they are what this chat is with
        args = {**args, 'main': {'agent': app_of(chat), **(args.get('main') or {})},
                'tracks': [{'agent': app_of(chat), **row} for row in args['tracks']]}
    # The real folder, so a link that points elsewhere after the question does not take the yes along.
    args = {**args, 'repo': str(service.safe_path(args['repo']))}
    key = ASKED + hashlib.sha256(json.dumps([str(service.bus.root), args], sort_keys=True).encode('utf-8')).hexdigest()
    # The chat was told to call again after the yes: it hears of that run once, also when it is over by then.
    if run := _started(service, key, over=service.bus.get('run-untold:' + key, False)):
        service.bus.put('run-untold:' + key, False)
        return {'ok': True, 'status': 'started', 'run': observe(service, run)}
    if any((row or {}).get('agent') not in COMMITS for row in (args.get('main'), *args['tracks'])):
        raise ValueError('Agents on copies save their work with Git, which only Claude Code and Codex agents can do here. '
                         'Give the main agent and every track agent "claude-code" or "codex". Nothing was started.')
    plan = start(service, args, only_plan=True)  # what cannot start is said now, not after the yes
    details = {'folder': plan['repo'], 'arguments': args, 'missionId': plan.get('missionId') or (chat and 'chat:' + chat)}
    refused = service.require_approval(key, _question(plan), details, always_ask=True,
                                       title='Start agents on copies of ' + (Path(plan['repo']).name or plan['repo']) + '?')
    if refused is None:  # a yes whose window could not start it itself
        with run_lock(service.bus.root, key):
            run = _started(service, key) or start(service, args, asked_key=key)['run']
        return {'ok': True, 'status': 'started', 'run': run}
    return {**refused, 'message': (
        'The person said no to this plan. Nothing was started.' if refused['status'] == 'denied' else
        'The person now sees the plan and decides in their own window. Nothing was started yet, and their yes starts it. '
        'Make the same call again to see the run after they allow it.')}


def approve_and_start(service, identity, asked):
    """The person's yes to a plan, in their window, the bell or on the phone. It counts for this one run."""
    key, details = asked['key'], asked['details']
    with run_lock(service.bus.root, key):
        asked = service.owner_bus().get('approval:' + identity) or {}
        if asked.get('decision') == 'decline':
            raise ValueError('This request was already declined')
        if not asked.get('resolvedAt'):
            if not _started(service, key):  # one that cannot start leaves the question open
                start(service, details['arguments'], asked_key=key, mission=details.get('missionId'))
                service.bus.put('run-untold:' + key, True)
            with service.lock:
                service._approve(identity)
                service.owner_bus().put('grant:' + key, False)
    return {'approved': True, 'id': identity, 'run': service.bus.get('run:' + key)}


def start(service, args, *, only_plan=False, asked_key='', mission=''):
    repo = service.safe_path(args['repo'])
    reserved = repo / '.neyvia-worktrees'
    if reserved.is_symlink() or reserved.is_junction():
        raise ValueError('The reserved worktree container must not be a reparse point')
    if Path(vcs.git(repo, 'rev-parse', '--show-toplevel').stdout.strip()).resolve() != repo:
        raise ValueError('Choose the repository checkout root')
    from .project_privacy import close_project
    close_project(repo)  # Neyvia's own folders there are not the person's unsaved work
    if not vcs.clean(repo):
        raise ValueError('Commit or preserve dirty checkout work before starting')
    if vcs.git(repo, 'ls-files', '.neyvia-worktrees').stdout.strip():
        raise ValueError('The reserved worktree container is tracked')
    tracks = args.get('tracks')
    if not isinstance(tracks, list) or not 1 <= len(tracks) <= 8:
        raise ValueError('Supply 1–8 tracks')
    ids = [t.get('id') for t in tracks]
    if len(set(ids)) != len(ids) or any(not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,59}', str(i)) or i == 'main' for i in ids):
        raise ValueError('Unique track IDs required; main is reserved')
    goal = str(args.get('goal') or '').strip()
    if not goal or any(not str(t.get(k) or '').strip() for t in tracks for k in ('title', 'brief')):
        raise ValueError('Supply the goal and each track title and brief')
    current = vcs.git(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD', check=False).stdout.strip()
    base = str(args.get('base') or current or 'HEAD')
    if base.startswith('-') or not base.strip():
        raise ValueError('Choose a Git base reference')
    commit = vcs.git(repo, 'rev-parse', '--verify', base + '^{commit}').stdout.strip()
    if not vcs.commit_of(repo, 'refs/heads/' + base):  # the finished work goes into a branch of the project, and there is none here
        raise ValueError((base + ' is not a branch of this project' if current else 'This project is on no branch right now') +
                         ', so the finished work would have no place to go. ' + ('Choose a branch' if current else 'Switch it to a branch') + ' and start again.')
    timeout = args.get('checkTimeoutSeconds', 300)
    if type(timeout) is not int or not 1 <= timeout <= 3600 or type(args.get('allowFinish', False)) is not bool:
        raise ValueError('Invalid check timeout or allowFinish')
    identity = 'parallel-' + uuid.uuid4().hex[:12]
    container = repo / '.neyvia-worktrees' / identity
    if (repo / '.neyvia-worktrees').is_symlink() or (repo / '.neyvia-worktrees').is_junction():
        raise ValueError('Worktree container cannot be a reparse point')
    integration = 'parallel/' + identity + '/main'
    lead, free = args.get('main') or {}, args.get('helpers') == 'free'
    # Whoever got no agent works with the one named for the others: Neyvia's own could only look in such a run (below).
    named = next((t['agent'] for t in (lead, *tracks) if t.get('agent') in COMMITS), None)
    usual = {'agent': named} if named and not free and not starts_free(service.bus.root, 'neyvia') else {}
    main = lane('main', 'Main agent', goal, route({**({} if lead.get('model') else usual), **lead}, service.bus.root), container / 'main', integration)
    workers = [lane(t['id'], t['title'], t['brief'], route({**({} if t.get('model') else usual), **t}, service.bus.root), container / t['id'],
                    'parallel/' + identity + '/' + t['id']) for t in tracks]
    from .chat_sharing import asking_chat, held_back_from
    if chat := asking_chat(service.bus.root):
        for row in (main, *workers):
            if held := held_back_from(service.bus.root, chat, row['agent'], row['model']):
                raise ValueError(held + ' Nothing was started. Give the main agent and every track an agent and model that this chat may go to.')
    if free and not args.get('_owner'):
        raise ValueError('Only the PC owner can start helpers that work without asking, from the Parallel screen')
    if free:
        for row in (main, *workers):
            row['permissionMode'] = FREE_MODE[row['agent']]
    elif any(row['agent'] not in COMMITS and not starts_free(service.bus.root, row['agent']) for row in (main, *workers)):
        raise ValueError('Neyvia and OpenCode agents may only look when they start in a run like this, so their part would never come in. '
                         'Choose Claude Code or Codex for the main agent and for every track. Nothing was started.')
    check_asks = bool(args.get('checkCommand')) and not args.get('_owner')
    if check_asks:
        from .project_commands import DECLINED, declined, refusal
        if (only_plan or asked_key) and _asked_with_the_plan(args['checkCommand']):
            check_asks, no = False, declined(service, repo, args['checkCommand'])
        else:  # asked now, so the answer can be there when the work is merged
            no = refusal(service, repo, args['checkCommand'], CHECK_QUESTION) == DECLINED
        if no:
            raise ValueError('The person declined this check command. Nothing was started. Leave checkCommand out, or give another one.')
    # Policies and availability are checked before creating any worktrees.
    from .neyvia_runtime import enforce
    from .connected_sessions.broker import ConnectedBroker
    run = {'id': identity, 'repo': str(repo), 'goal': goal, 'base': base, 'baseCommit': commit,
           'integrationBranch': integration, 'integrationWorktree': main['worktree'], 'createdAt': now(),
           'updatedAt': now(), 'state': 'starting', 'main': main, 'tracks': workers, 'mergeOrder': ids,
           'conflict': None, 'checks': None, 'settings': {'helpers': 'free' if args.get('helpers') == 'free' else 'ask', 'allowFinish': args.get('allowFinish', False),
           'checkCommand': args.get('checkCommand'), 'checkTimeoutSeconds': timeout,
           'checkAsks': check_asks,
           # Read once, before any worker starts: what a worker commits later is work to check, never the check itself.
           'projectCheck': None if args.get('checkCommand') else project_check(repo, commit)},
           'finish': None, 'receipt': None, 'error': None, 'logPath': str(store(service.bus.root) / (identity + '.jsonl'))}
    from .neyvia_cua import NATIVE_CLIENT
    client = NATIVE_CLIENT.get() or {}
    if client.get('chatId') not in {None, 'native', 'obscura'}:
        run['missionId'] = 'chat:' + str(client['chatId'])  # the chat whose goal this run serves
    if mission:
        run['missionId'] = mission  # the chat that asked; the yes came from the person's window
    if only_plan:
        try:
            for row in (main, *workers):
                enforce(service.bus.root, row['agent'], ConnectedBroker._turn_options(options(row)))
            for app in dict.fromkeys(row['agent'] for row in (main, *workers)):
                service.broker()._adapter(app, for_start=True)
        except Exception as exc:  # noqa: BLE001 - whatever the reason, the chat reads it instead of the person getting a question
            raise ValueError('This cannot start now: ' + str(exc)) from exc
        return run
    with run_lock(service.bus.root, identity):
        run['owner'] = this_worker()
        save(service.bus.root, run, 'start.accepted')
        if asked_key:
            service.bus.put('run:' + asked_key, identity)
        try:
            for row in [main, *workers]:
                enforce(service.bus.root, row['agent'], ConnectedBroker._turn_options(options(row)))
            for app in dict.fromkeys(row['agent'] for row in [main, *workers]):
                service.broker()._adapter(app, for_start=True)
            container.mkdir(parents=True)
            keep_notes_out(repo)
            listen(service)
            sparse = args.get('sparsePaths')
            # Explicit sparse scope takes precedence; large tracked trees reuse existing cone scope.
            if not sparse and len(vcs.git(repo, 'ls-files').stdout.splitlines()) > 20000:
                sparse = (vcs.git(repo, 'sparse-checkout', 'list', check=False).stdout.splitlines()
                          or vcs.git(repo, 'ls-tree', '-d', '--name-only', commit).stdout.splitlines() or ['.'])
            for row in [main, *workers]:
                row['checkoutReady'] = False
                save(service.bus.root, run, 'worktree.creating', {'track': row['id']})
                vcs.add_worktree(repo, row['worktree'], commit, *(['--no-checkout'] if sparse else []), '-b', row['branch'])
                if sparse:
                    vcs.git(row['worktree'], 'sparse-checkout', 'set', '--cone', *sparse)
                    vcs.checkout(row['worktree'], row['branch'])
                keep_notes_out(repo, row['worktree'])
                row['checkoutReady'] = True
                save(service.bus.root, run, 'worktree.created', {'track': row['id']})
                if row['agent'] == 'claude-code':
                    # The owner chose this repo; Claude Code's startup trust menu (default "No, exit")
                    # must not stop a lane in the worktree Neyvia just made for it.
                    from .connected_sessions.claude_trust import trust_folder
                    trusted = trust_folder(row['worktree'])
                    save(service.bus.root, run, 'worktree.trusted' if trusted else 'worktree.trust_failed', {'track': row['id']})
            common = ('Parallel run ' + identity + '. Work only in your assigned worktree. No push, publish, '
                      'install or delegation. Use ToolSearch to discover neyvia parallel tools. Keep turns short. ')
            duties = ('You are the main agent. Workers: ' + json.dumps([{k: w[k] for k in ('id', 'title', 'brief', 'worktree', 'branch')} for w in workers]) +
                      '. Answer worker questions with neyvia.parallel.answer {run,track,answer}. Backend owns ordered merges. '
                      'When notified of conflict, resolve and git add in this integration worktree, then call neyvia.parallel.resolved {run}. '
                      'Do not edit worker worktrees or merge manually. Start by briefly acknowledging; later messages resume this session.')
            for row in [main, *workers]:
                prompt = common + (duties + '\nGoal: ' + goal if row is main else
                         'You are worker ' + row['id'] + '. Main session: ' + str(main['session']) + '. Brief: ' + row['brief'] +
                         '\nWhen blocked call neyvia.parallel.ask {run:"' + identity + '",track:"' + row['id'] + '",question}. '
                         'When done commit on your branch, then call neyvia.parallel.done {run:"' + identity + '",track:"' + row['id'] + '",summary}.')
                selected = options(row)
                from .native_spawn_contracts import spawn_parent
                selected['parentSessionId'] = spawn_parent() if row is main else main['session']
                live = service.broker().new(row['agent'], row['worktree'], prompt, identity + '-' + row['id'], selected)
                row.update(session=live.get('sessionId'), runId=live['runId'], liveState=live['state'], state='working')
                save(service.bus.root, run, 'session.started', {'track': row['id'], 'runId': row['runId']})
            run['state'] = 'working'
            run.pop('owner', None)
            save(service.bus.root, run, 'start.completed')
        except Exception as exc:
            # The saved scope includes every planned tree, including a Git add
            # that failed halfway. Settle can recover orphans and absent lanes.
            run.update(state='failed', error=str(exc), startFailure={'settleable': True})
            run.pop('owner', None)
            save(service.bus.root, run, 'start.failed', {'error': str(exc)})
            raise ValueError('Parallel start failed; inspect retained run ' + identity + ': ' + str(exc)) from exc
    return {'ok': True, 'run': run, 'worktrees': [{'track': r['id'], 'worktree': r['worktree'], 'branch': r['branch']} for r in [main, *workers]],
            'sessions': {'main': main['session'], 'workers': {r['id']: r['session'] for r in workers}}}


CHECK_QUESTION = 'Run this check, which a chat chose for its parallel work, in '
CHECK_WAITING = ('Not run yet: a chat chose this command, so Neyvia runs it only after you approve it. '
                 'Your answer counts for this exact command in this project.')


# Neyvia's brief of the request, which it keeps in the folder a chat works in (caller_paths.own_note). A project can have an
# "intent" folder of its own, so only the names Neyvia writes there.
_BRIEFS = ['/intent/metrics.jsonl', '/intent/.harness-job-mutation-*.guard', '/intent/drafts/' + '[0-9a-f]' * 32 + '/',
           *('/intent/' + place + '[0-9a-f]' * 64 + '.json' for place in ('', 'turns/'))]


def keep_notes_out(repo, copy=None):
    """What Neyvia writes in a copy for itself is not the agent's work: Git leaves it out, so that it stops no worker that is
    done and never ends up in the project."""
    from .project_privacy import leave_out, private_folder
    if copy and Path(copy).is_dir():  # one that is gone is not made again
        for name in ('.agent_control', '.neyvia'):
            private_folder(Path(copy) / name)
    exclude = Path(vcs.git(repo, 'rev-parse', '--git-path', 'info/exclude').stdout.strip())
    if not exclude.is_absolute():
        exclude = Path(repo) / exclude
    # Claude's terminal owner spools here. Preserve every existing local exclusion.
    leave_out(Path(repo), exclude, ['/.neyvia-worktrees/', '/.agent_control/private-conpty/', *_BRIEFS])


def project_check(repo, commit):
    """The check command the project saved in .neyvia/parallel.json, as it stood at this commit."""
    from .project_commands import saved
    found = vcs.git(repo, 'show', commit + ':.neyvia/parallel.json', check=False)
    command = saved(found.stdout).get('checkCommand') if found.returncode == 0 else None
    return command.strip() if isinstance(command, str) and command.strip() else None


BUSY = {'starting', 'merging', 'checking'}  # Neyvia itself is at it, and nobody else goes on with it when it stops
GONE = 'The copy where the parts are put together is gone. Clear this run away and start it again; the finished parts stay on their branches.'
UNCHECKED = 'Nothing checked the merged work'


def only_unchecked(run):
    """Whether everything is merged and all that is missing is a check: none was set, so none failed. The person may bring such
    a run in after seeing that; an agent never may. Runs from before were "ready" when the main agent's own list was done."""
    return (run['state'] in {'ready', 'checks_failed'} and bool(run['checks']) and not run['checks'].get('command')
            and together(run))


def together(run):
    """Whether the work of every helper is in the result, except of those it was put together without."""
    return all(row['state'] == 'merged' or row['id'] in (run.get('leftOut') or ()) for row in run['tracks'])


def by_check(run, names):
    """Those of these files in the copy where the work is put together that the check itself wrote, and nobody changed since."""
    made, folder = (run.get('checks') or {}).get('made') or {}, Path(run['integrationWorktree'])
    return [name for name in names if name in made and vcs.print_of(folder / name) == made[name]]


def edited(run):
    """Files in the copy where the work is put together that are in no commit. What the check itself wrote there is no work."""
    names = vcs.dirty(run['integrationWorktree'])
    made = by_check(run, names)
    return [name for name in names if name not in made]


def set_apart(service, run, names):
    """Before what a check wrote goes from the copy: keep it beside the record of the run. That nobody else wrote it is only the
    best guess there is: a person or another program may have, while the check ran."""
    folder, at = Path(run['integrationWorktree']), datetime.now(timezone.utc)
    held = {name: vcs.print_of(folder / name) for name in names if os.path.lexists(folder / name)}
    if not held or any(row['files'] == held and Path(row['folder']).is_dir() for row in run.get('kept') or ()):
        return
    kept = store(service.bus.root) / (run['id'] + '-kept') / at.strftime('%Y%m%d-%H%M%S-%f')
    try:
        for name in held:
            source, target = folder / name, kept / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir() and not source.is_symlink():
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target, follow_symlinks=False)
    except OSError as error:
        shutil.rmtree(kept, ignore_errors=True)
        raise ValueError('What the check wrote is in the way, and no copy of it could be kept: ' + vcs.named(held) + '. Ask the main agent to remove it, '
                         'then try again.') from error
    run.setdefault('kept', []).append({'folder': str(kept), 'files': held, 'at': at.isoformat()})
    save(service.bus.root, run, 'check.files_kept', run['kept'][-1])


def lead_turn(service, run):
    """The newest turn of the main agent and whether it is still at it: it can write in the copy where the check runs."""
    row = dict(run['main'])
    if not row['runId']:
        return None, False
    try:
        broker = service.broker()
        listen(service)
        follow(broker, row)
        live = (broker.latest_run(row['session']) if row['session'] else None) or broker.get_run(row['runId'])
        return live['runId'], live['state'] in ACTIVE
    except Exception:  # noqa: BLE001 - nobody can say that it rests, so what appears in the copy may be its work
        return None, True


def lead_asks(run):
    """Whether the main agent itself asked for this step: its turn is still open then, but waits for the answer."""
    from .caller_paths import CALLER_FOLDER
    folder = CALLER_FOLDER.get()
    return bool(folder) and Path(folder).resolve() == Path(run['integrationWorktree']).resolve()


def checks(service, run):
    """Check the commit that is in the copy now. A pass counts only for that commit, and only when nobody else changed the copy
    while the check ran: it cannot run in a copy of its own, where the installed parts and build folders of the project are missing."""
    for last in (False, True):
        moved = check_once(service, run)
        if not moved or last or run['checks']['exitCode'] is None or run['checks'].get('changed'):
            break  # else the main agent committed once more meanwhile: check what is there now
    if moved and run['checks']['passed']:
        run['checks'].update(passed=False, changed=run['checks'].get('changed') or [], output=(
            'New commits were made in the copy of the main agent while this check ran, so it does not count for them. '
            'Check again when the main agent is done.\n\n' + run['checks']['output']))
    run.update(state='ready' if run['checks']['passed'] else 'checks_failed', error=None)
    run.pop('owner', None)
    run.pop('takenUp', None)
    save(service.bus.root, run, 'checks.completed', run['checks'])
    if 'changed' in run['checks'] and not lead_asks(run):  # nobody else can put it right, and it did not ask for this check
        tell_main(service, run, 'The check of run ' + run['id'] + ' does not count, because your copy ' + run['integrationWorktree'] + ' changed while it ran' +
                  (': ' + ', '.join(run['checks']['changed'][:20]) if run['checks']['changed'] else '') + '. When you are done there, commit your work, '
                  'remove or ignore what is not part of it, then call neyvia.parallel.merge {run} to check again.')


def check_once(service, run):
    """One run of the check. Answers whether there are other commits in the copy now than when it began."""
    from .project_commands import WAITING, refusal
    folder = run['integrationWorktree']
    turn = lead_turn(service, run)
    acts = (str(service.bus.root), turn[0])
    did, commit = _acts.get(acts, 0), vcs.commit_of(folder, 'HEAD')
    before, marks = vcs.loose(folder), vcs.marks(folder)
    made = {name: before[name] for name in by_check(run, before)}
    run['state'], run['owner'] = 'checking', this_worker()
    save(service.bus.root, run, 'checks.started')

    def began(process):
        run['owner']['check'] = {'pid': process.pid, 'startedAt': process_started_at(process.pid)}
        save(service.bus.root, run, 'checks.running')
    command, refused = run['settings']['checkCommand'], None
    if not command and (command := run['settings'].get('projectCheck')):
        refused = refusal(service, run['repo'], command)
    elif command and run['settings'].get('checkAsks'):  # a chat or a script chose it when it started the run
        refused = refusal(service, run['repo'], command, CHECK_QUESTION, CHECK_WAITING)
    if refused:
        receipt = {'passed': False, 'command': command, 'exitCode': None,
                   'output': refused + (' Then merge again to run it.' if refused in {WAITING, CHECK_WAITING} else '')}
    elif command:
        try:
            result = capture_bounded_process(command, shell=True, cwd=cmd_folder(run['integrationWorktree']), env=command_env(), input_text=None,
                                             timeout=run['settings']['checkTimeoutSeconds'], started=began)
            receipt = ({'passed': False, 'command': command, 'exitCode': None, 'output': 'Check command exceeded configured timeout'}
                       if result['timedOut'] else
                       {'passed': result['returncode'] == 0, 'command': command, 'exitCode': result['returncode'],
                        'output': (result['stdout'] + result['stderr'])[-30000:]})
        except NotADirectoryError as exc:
            receipt = {'passed': False, 'command': command, 'exitCode': None, 'output': str(exc)}
    else:
        from .claude_code_host import stop, session_for_run
        raw = session_for_run(run['main']['runId'])
        # The Stop gate looks at the main agent's own list, never at the merged files: it says what is open there, and is no check.
        gate = stop(service.bus.root, {'session': raw}) if raw else {}
        still = ' '.join(str(row.get('hint') or '') for row in gate.get('failing') or [])
        receipt = {'passed': False, 'command': None, 'exitCode': None,
                   'output': UNCHECKED + ': give checkCommand when you start a run, or save one in .neyvia/parallel.json before it starts'
                             + ('. About the main agent: ' + still if still else '')}
    receipt['commit'] = commit
    after, touched = vcs.loose(folder), []
    # It rested all the time, or it waited for this very check and used no other tool (it goes on when its call runs out of time).
    alone = lead_turn(service, run) == turn and (not turn[1] or turn[0] and lead_asks(run) and _acts.get(acts, 0) == did)
    if alone and command and not refused:
        made = {name: held for name, held in after.items() if name in made or name not in before}
    elif not alone:  # whatever is new or different may be the work of the main agent
        now_there = vcs.marks(folder)
        touched = [name for name, mark in marks.items() if now_there.get(name) != mark]
    if made := {name: held for name, held in made.items() if after.get(name) == held}:
        receipt['made'] = made
    run['checks'] = receipt
    moved = vcs.commit_of(folder, 'HEAD') != commit
    changed = [] if moved else list(dict.fromkeys([*edited(run), *touched]))
    if receipt['passed'] and changed:
        receipt.update(passed=False, changed=changed[:200], output=(
            'Files in the copy of the main agent were changed while this check ran, so it does not count: ' + vcs.named(changed) +
            '. Let the main agent commit, ignore or remove what is not committed there, then check again when it is done.\n\n' + receipt['output']))
    return moved


def merge(service, run):
    """Put the finished parts together in their own copy, in order, then check the result. Whatever stops it leaves the run as it
    was, so that it can be tried again; a cut-off one is taken up by ``take_up``."""
    if run['finish']:
        return
    if run['conflict']:
        if run['state'] == 'stopped':
            run['state'] = 'conflict'
            tell_conflict(service, run)
        return
    folder, was = run['integrationWorktree'], run['state']
    if not Path(folder).exists():
        raise ValueError(GONE)
    keep_notes_out(run['repo'], folder)
    if left := edited(run):
        raise ValueError('Integration worktree must be clean before merge: commit or remove ' + vcs.named(left) + ' in the copy of the main agent.')
    if was == 'stopped':  # the others were stopped before they handed in: what is finished goes on without them
        if not any(row['state'] in {'done', 'merged'} for row in run['tracks']):
            raise ValueError('No helper has handed in its part, so there is nothing to put together yet.')
        run['leftOut'] = [row['id'] for row in run['tracks'] if row['state'] not in {'done', 'merged'}]
    run['state'], run['owner'], run['error'] = 'merging', this_worker(), None
    try:
        if merge_parts(service, run):
            checks(service, run)
    except Exception:
        give_up_merge(run)
        run['state'] = 'working' if was in BUSY else was
        raise


def merge_parts(service, run):
    """Whether everything that is to come is in. False when it waits for a helper or for a conflict."""
    folder = run['integrationWorktree']
    vcs.follow_head(folder, run['integrationBranch'])
    for row in run['tracks']:
        if row['state'] == 'merged' and not vcs.merged(folder, (row['mergeResult'] or {}).get('commit') or row['branch'], 'HEAD'):
            row['state'] = 'done'  # what was put together was reset since
        if row['state'] in {'merged', 'settled'} or row['state'] != 'done' and row['id'] in (run.get('leftOut') or ()):
            continue
        if row['state'] != 'done':
            run['state'] = 'working'
            run.pop('owner', None)
            save(service.bus.root, run, 'merge.waiting', {'track': row['id']})
            return False
        try:
            tip = finished_part(run, row)
        except ValueError as changed:
            raise ValueError('The work of ' + vcs.shown(row['title'], row['id']) + ' changed after it was handed in. ' + str(changed)) from changed
        row['state'] = 'merging'
        save(service.bus.root, run, 'merge.started', {'track': row['id']})
        if not join(service, run, row, tip):
            return False
        if not vcs.merged(folder, tip, 'HEAD'):
            raise ValueError('The work of ' + vcs.shown(row['title'], row['id']) + ' did not come in completely. Nothing is lost: put the parts together again.')
        row.update(state='merged', mergeResult={'status': 'merged', 'commit': vcs.commit_of(folder, 'HEAD')})
        save(service.bus.root, run, 'merge.completed', {'track': row['id'], **row['mergeResult']})
    return True


def finished_part(run, row):
    """The commit a helper hands in, on the helper's own branch wherever in its copy it was committed."""
    if not Path(row['worktree']).is_dir():
        tip = vcs.commit_of(run['repo'], 'refs/heads/' + row['branch'])
        if not tip:
            raise ValueError('Its copy and its branch are gone.')
    else:
        if uncommitted := vcs.dirty(row['worktree']):
            raise ValueError('Done requires a clean worktree: commit or remove ' + ', '.join(uncommitted[:6])
                             + (' and %d more' % (len(uncommitted) - 6) if len(uncommitted) > 6 else ''))
        tip = vcs.follow_head(row['worktree'], row['branch'], run['baseCommit'])
    if vcs.ahead(run['repo'], run['baseCommit'], tip) < 1:
        raise ValueError('Done requires at least one commit beyond base on ' + row['branch'] + '. Its folder is ' + row['worktree'] +
                         '. Work that was committed in another folder is brought there with git cherry-pick.')
    return tip


def join(service, run, row, commit):
    """Merge a commit into the copy where the parts are put together. False when it conflicts: the main agent is told."""
    folder, base = run['integrationWorktree'], row is run['main']
    if wrote := by_check(run, vcs.dirty(folder)):
        set_apart(service, run, wrote)
        vcs.put_back(folder, wrote)
    onto = vcs.commit_of(folder, 'HEAD')
    result = vcs.git(folder, 'merge', *([] if base else ['--no-ff']), '-m', "Merge branch '" + (run['base'] if base else row['branch']) + "' into "
                     + run['integrationBranch'], commit, check=False)
    if not result.returncode:
        return True
    files = vcs.conflicted(folder)
    if not files:
        raise vcs.GitError(result.stderr.strip() or result.stdout.strip() or 'Git command failed')
    previous = [r['id'] for r in run['tracks'] if r['state'] == 'merged']
    resolutions = run.get('resolutions') or []
    # resolvedTracks/resolvedCommit: the conflicts already resolved in this run, so a pause right after a
    # resolution says which conflict was resolved and on which commit this later one stopped.
    conflict = {'track': row['id'], 'previousTracks': previous, 'files': files,
                'summaries': {r['id']: r['summary'] for r in run['tracks'] if r['id'] in [*previous, row['id']]},
                'sides': vcs.conflict_sides(folder, files),
                'resolvedTracks': [r['track'] for r in resolutions],
                'resolvedCommit': resolutions[-1]['commit'] if resolutions else None,
                'commit': commit, 'onto': onto, 'left': vcs.stamp(folder), **({'base': True} if base else {})}
    if not base:
        row.update(state='conflict', mergeResult={'status': 'conflict', 'files': files})
    run.update(state='conflict', conflict=conflict)
    run.pop('owner', None)
    save(service.bus.root, run, 'merge.conflict', conflict)
    tell_conflict(service, run)
    return False


def tell_conflict(service, run):
    """The main agent resolves it. The helpers whose lines clash learn of it, so that they leave it alone."""
    conflict = run['conflict']
    told = {k: v for k, v in conflict.items() if k not in {'commit', 'onto', 'left', 'told'}}
    text = (('Parallel conflict in run ' if not conflict.get('base') else "The project's own new commits conflict with the result of run ") + run['id'] +
            '. Resolve in ' + run['integrationWorktree'] + ', stage, then call CL: run parallel.resolved(run=' + repr(run['id']) +
            ') followed by done(). Full files, sides and summaries are in parallel.state. ' + json.dumps(told)[:2500])
    for target in [run['main'], *[r for r in run['tracks'] if not conflict.get('base') and r['id'] in [*conflict['previousTracks'], conflict['track']]]]:
        try:
            notification = text if target is run['main'] else ('Main agent owns this conflict. Do not edit the integration worktree or resolve it yourself. ' + text)
            delivery = deliver(service, run, target, notification)
            if target is run['main']:
                conflict['told'] = True
            save(service.bus.root, run, 'conflict.delivered', {'track': target['id'], **delivery})
        except Exception as exc:
            save(service.bus.root, run, 'conflict.delivery_failed', {'track': target['id'], 'error': str(exc)})


def tell_main(service, run, text):
    try:
        save(service.bus.root, run, 'main.told', {'text': text[:500], **deliver(service, run, run['main'], text)})
    except Exception as exc:  # noqa: BLE001 - the run itself says it too
        save(service.bus.root, run, 'main.not_told', {'error': str(exc)})


def give_up_merge(run):
    """After a merge that did not come to an end: no part is left half in, and each can be merged again."""
    folder = run['integrationWorktree']
    if not run['conflict'] and Path(folder).exists() and vcs.merging(folder):
        vcs.git(folder, 'merge', '--abort')
    for row in run['tracks']:
        if row['state'] == 'merging':
            row['state'] = 'done'
    run.pop('owner', None)


def resolved(service, run):
    conflict = run['conflict']
    if not conflict:
        raise ValueError('No merge conflict is pending')
    folder = run['integrationWorktree']
    row = run['main'] if conflict.get('base') else track(run, conflict['track'])
    if vcs.merging(folder):
        vcs.verify_resolution(folder, conflict['files'])
        if left := [name for name in edited(run) if name not in vcs.staged(folder)]:
            raise ValueError('Integration worktree is dirty after resolution: stage or remove ' + ', '.join(left[:6]))
        vcs.git(folder, 'commit', '--no-edit')
    tip = conflict.get('commit') or vcs.commit_of(folder, 'refs/heads/' + row['branch'])
    if not vcs.merged(folder, tip, 'HEAD'):  # the merge was given up: it is begun again, and the main agent told again
        run.update(conflict=None, state='working')
        if conflict.get('base'):
            take_base(service, run)
        else:
            row['state'] = 'done'
            merge(service, run)
        return
    vcs.marks_committed(folder, conflict['files'], (tip, conflict.get('onto') or 'HEAD^1'))
    commit = vcs.commit_of(folder, 'HEAD')
    if not conflict.get('base'):
        row.update(state='merged', mergeResult={'status': 'merged', 'commit': commit})
    run['conflict'] = None
    run.setdefault('resolutions', []).append({'track': conflict['track'], 'commit': commit, 'files': conflict['files'], 'at': now()})
    save(service.bus.root, run, 'conflict.resolved', {'track': conflict['track'], 'commit': commit})
    if not conflict.get('base') and Path(row['worktree']).is_dir() and vcs.commit_of(folder, 'refs/heads/' + row['branch']) != tip:
        row['state'] = 'done'  # its helper committed more meanwhile
    merge(service, run)


def take_base(service, run):
    """The project got commits of its own since the run began. They are brought into the copy and the result is checked again:
    nothing half merged and nothing unchecked ever stands in the person's own folder. Answers the commit that holds both, or ''
    when they conflict."""
    folder, tip = run['integrationWorktree'], vcs.commit_of(run['repo'], 'refs/heads/' + run['base'])
    was, run['state'], run['owner'] = run['state'], 'merging', this_worker()
    save(service.bus.root, run, 'merge.started', {'track': 'main', 'from': run['base']})
    try:
        if not join(service, run, run['main'], tip):
            return ''
        both = vcs.commit_of(folder, 'HEAD')
        save(service.bus.root, run, 'merge.completed', {'track': 'main', 'status': 'merged', 'commit': both})
        checks(service, run)
    except Exception:
        give_up_merge(run)
        run['state'] = was
        raise
    return both


def project_takes_it(run):
    """Refuse unless the person's own folder is on the branch this work goes into and holds nothing uncommitted."""
    repo, base = run['repo'], run['base']
    calm = vcs.shown(base, 'the branch where this began')
    if not vcs.commit_of(repo, 'refs/heads/' + base):
        raise ValueError('There is no branch ' + calm + ' in your project any more, so this work has no place to go. Make it again, then try again.')
    there = vcs.branch_of(repo)
    if there != base:
        raise ValueError(('Your project is on ' + vcs.shown(there, 'another branch') if there else 'Your project is on no branch') +
                         ' now, and this work goes into ' + calm + '. Switch to ' + calm + ', then try again; nothing was changed.')
    if mine := vcs.dirty(repo):
        raise ValueError('Your project has changes that are not committed: ' + vcs.named(mine) + '. Commit them or put them away, then try again; '
                         'nothing was changed.')


def seen_by_person(service, run):
    """Remember which result the person's own window was shown last."""
    commit = (run.get('checks') or {}).get('commit')
    if commit and not run.get('finish') and service.bus.get('parallel-seen:' + run['id'], '') != commit:
        service.bus.put('parallel-seen:' + run['id'], commit)


def finish(service, run, args, owner_approved):
    if run['finish']:
        return
    repo, folder, base = run['repo'], run['integrationWorktree'], run['base']
    unchecked = only_unchecked(run)
    again = owner_approved and run['state'] == 'checks_failed' and 'changed' in (run['checks'] or {})  # it passed, but did not count
    if unchecked and not owner_approved:
        raise ValueError(UNCHECKED + ', so only the person can bring it in, by saying yes to that in their own window. They can also add a check there first.')
    if not unchecked and not again and (run['state'] != 'ready' or not run['checks'] or not run['checks']['passed']):
        raise ValueError('Finish requires all merges and passing checks')
    if run.get('leftOut') and not owner_approved:
        raise ValueError('Some helpers were stopped before they handed in their part, so only the person can bring the rest in, in their own window.')
    if not run['settings']['allowFinish'] and not owner_approved:
        return
    if (args.get('into') or base) != base:
        raise ValueError('Finish only into the original base checked out in the main repository')
    if not Path(folder).is_dir():
        raise ValueError(GONE)
    project_takes_it(run)
    if left := edited(run):
        raise ValueError('The main agent has changes that are not committed: ' + vcs.named(left) + '. Ask it to commit or remove them, then try again.')
    def other_result():
        if owner_approved:
            seen_by_person(service, run)  # the sentence says that it is another result now
        if 'changed' in run['checks']:
            return ValueError('The main agent changed the result while it was checked, so that check does not count. Let it finish, then try again. '
                              'Nothing was added to your project.')
        return ValueError('The main agent changed the result after the check. ' +
                          ('Look at it, then try again.' if only_unchecked(run) else
                           'It was checked again and passes. Look at it, then try again.' if run['checks']['passed'] else
                           'It was checked again, and that did not pass.') + ' Nothing was added to your project.')
    head = vcs.commit_of(folder, 'HEAD')
    if again or head != run['checks'].get('commit'):
        # What was agreed to is no longer what is there.
        checks(service, run)
        raise other_result()
    if owner_approved and (seen := args.get('_seen') or service.bus.get('parallel-seen:' + run['id'], '')) and seen != head:
        seen_by_person(service, run)
        raise ValueError('The main agent changed the result since you saw it. Look at it, then try again. Nothing was added to your project.')
    began = run.get('baseCommit')
    if began and vcs.merged(folder, began, head) and not vcs.merged(repo, began, 'HEAD'):  # the person took commits out
        tell_main(service, run, 'The project of run ' + run['id'] + ' had its history rewritten: ' + began + ', where this work began, is not part of ' +
                  base + ' any more. In ' + folder + ' put only the work of this run on it (git rebase --onto ' + base + ' ' + began +
                  '), so that no old commit comes back. Do not call merge; the person tries to finish again.')
        raise ValueError('Commits of your project were changed or removed since this began, and adding this work would bring them back. '
                         'The main agent was asked to put it right; then try again.')
    if owner_approved:
        save(service.bus.root, run, 'finish.owner_approved', {'into': base, 'commit': head, **({'unchecked': True} if unchecked else {})})
    while not vcs.merged(folder, tip := vcs.commit_of(repo, 'HEAD'), head):
        both = take_base(service, run)
        if not both:
            raise ValueError('Your project has new commits that change the same lines as this work. The main agent was asked to bring them together; '
                             'then try again. Nothing was added to your project.')
        # Only what was agreed to and the project's own commits: the main agent may have committed before, during or after the check.
        if both != run['checks']['commit'] or both != vcs.commit_of(folder, 'HEAD') or vcs.commit_of(folder, both + '^1') != head and both != tip:
            raise other_result()
        if owner_approved:
            seen_by_person(service, run)  # what they said yes to, with their own commits
        if 'changed' in run['checks']:
            raise ValueError("The main agent's copy changed while the result was checked: " + vcs.named(run['checks']['changed']) + '. Let it commit, ignore or '
                             'remove that, then try again. Nothing was added to your project.')
        if not run['checks']['passed'] and not only_unchecked(run):
            raise ValueError('Your project has new commits, and together with them this work does not pass its check. Nothing was added to your project; '
                             'ask the main agent to look at it.')
        head = both
        project_takes_it(run)  # the check can take an hour, and the person went on meanwhile
    vcs.fast_forward(repo, head)
    left = vcs.dirty(folder)
    run.update(state='finished', finish={'into': base, 'commit': head, **({'unchecked': True} if unchecked else {}), **({'notIn': left[:200]} if left else {})})


AGREE_SECONDS = 600


def keep_commits(run, row, receipt):
    """Before a copy goes: commits that only its HEAD holds are put on its branch, or on one beside it when that one has others."""
    folder = row['worktree']
    if not (Path(folder) / '.git').exists() or vcs.worktree_status(run['repo'], run['id'], folder) == 'orphan':
        return
    try:
        vcs.follow_head(folder, row['branch'])
    except vcs.Astray:
        head = vcs.commit_of(folder, 'HEAD')
        if head and not vcs.git(folder, 'for-each-ref', '--contains', head, '--count=1', 'refs/heads', check=False).stdout.strip():
            kept = next(name for n in range(2, 100) if not vcs.commit_of(folder, 'refs/heads/' + (name := f"{row['branch']}-{n}")))
            vcs.git(folder, 'branch', '--no-track', kept, head)
            receipt['keptBranches'].append(kept)


def cut_off(run):
    """What a restart left undone in this run and nobody else takes up: "start", "merge", "tell" or "resolved"; "" when nothing."""
    if run['state'] == 'starting':
        return 'start'
    if run['state'] in BUSY or any(row['state'] == 'merging' for row in run['tracks']):
        return 'merge'
    if run['state'] == 'conflict':
        conflict, folder = run['conflict'], run['integrationWorktree']
        if not conflict:
            return 'merge'
        if conflict.get('commit') and Path(folder).is_dir() and not vcs.merging(folder) and vcs.merged(folder, conflict['commit'], 'HEAD'):
            return 'resolved'
        return 'tell' if 'left' in conflict and not conflict.get('told') else ''
    return 'merge' if run['state'] == 'working' and not run.get('error') and all(row['state'] in {'done', 'merged'} for row in run['tracks']) else ''


TAKE_UPS = 3


def take_up(service, identity):
    """Go on with a run that Neyvia was putting together, checking or starting when it was stopped."""
    from .chat_run_control import _stop_orphaned_runtime_processes
    from .chat_work_desk import _unlock
    root = service.bus.root
    with run_lock(root, identity):
        run = load(root, identity)
        what, owner = cut_off(run), run.get('owner') or {}
        if not what or owner and worker_place(owner) != 'gone':
            return
        if owner.get('check'):  # a check goes on without the program that started it, and would run beside the next one
            _stop_orphaned_runtime_processes({'runtimeProcesses': [{'processId': owner['check']['pid'], 'processStartedAt': owner['check']['startedAt']}]})
        run.pop('owner', None)
        if what in {'merge', 'resolved'}:  # only these run the check, which may be what takes Neyvia down
            run['takenUp'] = run.get('takenUp', 0) + 1
        save(root, run, 'run.taken_up', {'left': what, 'times': run.get('takenUp', 0)})
        try:
            relocate(service, run)
            if what == 'start':
                run.update(state='failed', startFailure={'settleable': True},
                           error='Neyvia was stopped while this work was being started. Clear it away, then start it again.')
            elif what != 'tell' and run['takenUp'] > TAKE_UPS:
                give_up_merge(run)
                run.update(state='failed', error='Neyvia was stopped three times while it put this work together or checked it. The finished parts are '
                                                 'kept. Ask the main agent to look at the check, then to put the parts together again.')
            elif what == 'tell':
                tell_conflict(service, run)
            else:
                if Path(run['integrationWorktree']).is_dir():
                    _unlock(run['integrationWorktree'])
                if what == 'resolved':
                    resolved(service, run)
                else:
                    if run['state'] == 'conflict':
                        run['state'] = 'working'
                    give_up_merge(run)
                    merge(service, run)
        except Exception as exc:  # noqa: BLE001 - said on the run, which can be tried again or cleared away
            run.update(state='failed' if run['state'] in BUSY else run['state'], error=str(exc))
        save(root, run, 'run.went_on', {'state': run['state'], 'error': run['error']})


def settle_cut_off(service) -> int:
    """After a restart: every run that waits for Neyvia itself goes on. Answers how many another program of this PC still works
    on (an old service that is ending): look again later."""
    elsewhere = 0
    for path in store(service.bus.root).glob('parallel-*.json'):
        try:
            run = json.loads(path.read_text(encoding='utf-8'))
            if run['state'] in {'settled', 'finished', 'failed', 'stopped'} or not cut_off(run):
                continue
            place = worker_place(run['owner']) if run.get('owner') else 'gone'
            if place == 'elsewhere':
                elsewhere += 1
            elif place == 'gone':
                threading.Thread(target=take_up, args=(service, run['id']), name='parallel-take-up-' + run['id'], daemon=True).start()
        except Exception:  # noqa: BLE001 - one damaged run never holds up the others
            logging.getLogger(__name__).exception('A run of parallel work could not be taken up: %s', path.name)
    return elsewhere


def relocate(service, run):
    """The project was renamed or moved while the work went on, and the copies with it: the run follows."""
    if run['state'] == 'settled' or (Path(run['repo']) / '.neyvia-worktrees' / run['id']).is_dir():
        return
    place = vcs.moved_to(service.bus.root, run['repo'], run['id'])
    if not place:
        return
    before = run['repo']
    def there(raw):
        return str(place / Path(raw).relative_to(before))
    for row in [run['main'], *run['tracks']]:
        row['worktree'] = there(row['worktree'])
    for row in (run['receipt'] or {}).get('tracks', []):
        row['worktree'] = there(row['worktree'])
    if run['receipt']:
        run['receipt']['removed'] = [there(raw) for raw in run['receipt']['removed']]
    run.update(repo=str(place), integrationWorktree=there(run['integrationWorktree']))
    save(service.bus.root, run, 'project.moved', {'from': before, 'to': run['repo']})


def without_project(service, run, op, owner):
    """The project's folder is not there. Its runs can still be cleared from the list, by the person alone."""
    if op != 'settle' or not owner:
        raise ValueError('The folder of this project is not where it was. Move it back or connect its disk, then try again.')
    gone, asked = {'project': [run['repo']]}, run.get('unsaved') or {}
    if not (asked.get('files') == gone and time.time() - asked.get('at', 0) <= AGREE_SECONDS):
        run['unsaved'] = {'files': gone, 'at': time.time()}
        raise ValueError('The folder of this project is gone. If you moved it, move it back first. If you deleted it, do this again within ten minutes '
                         'to clear this run away.')
    rows = [*run['tracks'], run['main']]
    run['receipt'] = {'removed': [r['worktree'] for r in rows], 'deletedBranches': [], 'keptBranches': [], 'worktrees': [], 'tracks': [
        {'track': r['id'], 'worktree': r['worktree'], 'branch': r['branch'], 'status': 'removed', 'method': 'already_absent', 'branchStatus': 'absent'}
        for r in rows]}
    for r in rows:
        r['state'] = 'settled'
    run['state'] = 'settled'
    run.pop('unsaved', None)


def track(run, identity):
    row = next((r for r in run['tracks'] if r['id'] == identity), None)
    if row is None:
        raise ValueError('Unknown worker track')
    return row


def stop_sessions(service, run):
    for row in [run['main'], *run['tracks']]:
        if row['runId']:
            broker = service.broker()
            follow(broker, row)
            live = broker._latest_runs([row['session']], recover=False).get(row['session']) if row['session'] else None
            live = live or broker.get_run(row['runId'])
            row['runId'] = live['runId']
            row.update(liveState=live['state'], pendingRequest=live.get('pendingRequest'), error=live.get('error'))
            if live['state'] in ACTIVE:
                stopped = service.broker().stop(row['runId'])
                row['liveState'] = stopped['state']
                if stopped['state'] in ACTIVE:
                    raise ValueError('Session is stopping; retry settle after it is idle: ' + row['id'])


def action(service, run, op, args, *, owner_approved=False, owner=False):
    if op in {'ask', 'answer', 'done'}:
        row = track(run, args['track'])
    if op == 'ask':
        if row['state'] not in {'working', 'asking'}:
            raise ValueError('This worker has already completed its track')
        question = next((q for q in row['questions'] if q['answer'] is None and q['question'] == args['question']), None)
        if question is None:
            question = {'id': uuid.uuid4().hex[:12], 'question': args['question'], 'answer': None,
                        'askedAt': now(), 'answeredAt': None, 'delivery': None}
            row['questions'].append(question)
            row['state'] = 'asking'
            save(service.bus.root, run, 'question.recorded', {'track': row['id'], **question})
        if not question['delivery']:
            question['delivery'] = deliver(service, run, run['main'], 'Worker ' + row['id'] + ' asks in run ' + run['id'] +
                                           ': ' + args['question'] + '. Reply using parallel.answer {run,track,answer}.')
    elif op == 'answer':
        question = next((q for q in reversed(row['questions']) if q['answer'] is None and
                         (not args.get('questionId') or q['id'] == args['questionId'])), None)
        if not question:
            raise ValueError('No unanswered question for this track')
        delivery = deliver(service, run, row, 'Main answer in run ' + run['id'] + ': ' + args['answer'])
        answered = now()
        for pending in row['questions']:
            if pending['answer'] is None and pending['question'] == question['question']:
                pending.update(answer=args['answer'], answeredAt=answered, delivery=delivery)
        if row['state'] == 'asking' and not any(q['answer'] is None for q in row['questions']):
            row['state'] = 'working'
    elif op == 'done':
        if row['state'] in {'settled', 'conflict'}:
            return
        copy = Path(row['worktree'])
        if copy.is_dir():
            keep_notes_out(run['repo'], copy)
        if row['state'] == 'merged' and (not copy.is_dir() or not vcs.dirty(copy) and vcs.merged(copy, 'HEAD', run['integrationBranch'])):
            return
        if run['finish']:
            raise ValueError('This run is already in ' + run['base'] + ', so these commits did not go in. They stay on ' + row['branch'] + '; tell the main agent.')
        again = row['state'] == 'done'
        finished_part(run, row)
        if any(q['answer'] is None for q in row['questions']):
            raise ValueError('Answer pending questions before done')
        row.update(state='done', commitsAhead=vcs.ahead(row['worktree'], run['baseCommit']) if copy.is_dir() else row['commitsAhead'])
        if not again:
            row['summary'] = args['summary']
        if run['state'] in {'ready', 'checks_failed'} or run['state'] == 'failed' and not run.get('startFailure'):  # the part came in after all (end_if_stuck)
            run.update(state='working', error=None)
        last = run['state'] == 'working' and all(r['state'] in {'done', 'merged'} or r['id'] in (run.get('leftOut') or ()) for r in run['tracks'])
        if last:
            run['owner'] = this_worker()
        save(service.bus.root, run, 'worker.done', {'track': row['id'], 'summary': row['summary']})
        if last:
            try:
                merge(service, run)
            except Exception as exc:  # noqa: BLE001 - this part is in; putting the parts together is the main agent's
                run.pop('owner', None)
                run['error'] = str(exc)
                save(service.bus.root, run, 'merge.failed', {'error': run['error']})
                tell_main(service, run, 'Every worker of run ' + run['id'] + ' is done, but their work could not be put together: ' + run['error'] +
                          ' Put it right, then call neyvia.parallel.merge {run}.')
    elif op == 'merge':
        merge(service, run)
    elif op == 'resolved':
        resolved(service, run)
    elif op == 'finish':
        finish(service, run, args, owner_approved)
    elif op == 'resume':
        # A restart used to leave every worker "interrupted" for good: nothing could send it back to its track.
        if run.get('conflict'):  # it waits for the main agent alone
            run['state'] = 'conflict'
            tell_conflict(service, run)
        elif not run.get('finish') and all(r['state'] in {'done', 'merged'} for r in run['tracks']):
            merge(service, run)
        else:
            resume(service, run)
    elif op == 'stop':
        stop_sessions(service, run)
        run['state'] = 'stopped'
    elif op == 'settle':
        rows = [*run['tracks'], run['main']]
        receipt = run['receipt'] or {'removed': [], 'deletedBranches': [], 'keptBranches': [], 'worktrees': []}
        run['receipt'] = receipt
        outcomes = {item['track']: item for item in receipt.setdefault('tracks', [])}
        for r in rows:
            outcomes.setdefault(r['id'], {'track': r['id'], 'worktree': r['worktree'], 'branch': r['branch'],
                                          'status': 'pending', 'branchStatus': 'pending'})
        receipt['tracks'] = list(outcomes.values())
        stop_sessions(service, run)
        for r in rows:
            if Path(r['worktree']).is_dir():
                keep_notes_out(run['repo'], r['worktree'])
        def uninitialized(r):
            return bool(run.get('startFailure') and r.get('checkoutReady') is False and not r['runId'] and
                        vcs.git(run['repo'], 'rev-parse', r['branch'], check=False).stdout.strip() == run['baseCommit'])
        folder = run['integrationWorktree']
        if run['conflict'] and Path(folder).is_dir() and run['conflict'].get('left') and vcs.stamp(folder) == run['conflict']['left']:
            vcs.git(folder, 'merge', '--abort')  # nobody has begun to resolve it, so nothing of anybody is in it
        # Look at every copy before removing any tree, preserving partial work on refusal.
        blocked = {}
        unsaved = {}
        holds = {}
        for r in rows:
            try:
                status = vcs.worktree_status(run['repo'], run['id'], r['worktree'])
                if status == 'missing' or uninitialized(r):
                    continue
                keep_commits(run, r, receipt)
                only = vcs.only_there(r['worktree'], **({'repo': run['repo'], 'branch': r['branch']} if status == 'orphan' else {}))
                if 'begun' in outcomes[r['id']]:  # half cleared away before, after a yes if it needed one: only what is new since counts
                    only = [name for name in only if name not in outcomes[r['id']]['begun'] and os.path.lexists(Path(r['worktree']) / name)]
                holds[r['id']] = only
                if r is run['main'] and (made := by_check(run, only)):  # what the check itself wrote is no work, and a copy of it stays
                    try:
                        set_apart(service, run, made)
                        only = [name for name in only if name not in made]
                    except ValueError:
                        pass  # it cannot be kept, so the person is asked about it like about any other file
                if only:
                    unsaved[r['id']] = only
            except Exception as exc:
                blocked[r['id']] = str(exc)
                outcomes[r['id']].update(status='failed', error=str(exc))
        if unsaved:
            asked = run.get('unsaved') or {}
            if not (owner and asked.get('files') == unsaved and time.time() - asked.get('at', 0) <= AGREE_SECONDS):
                run['unsaved'] = {'files': unsaved, 'at': time.time()}
                for identity in unsaved:
                    outcomes[identity].update(status='failed', error='Settle refuses uncommitted work: ' + ', '.join(unsaved[identity][:20]))
                names = [name for row in unsaved.values() for name in row]
                if not owner:
                    raise ValueError('Settle refuses uncommitted work, which is only in these copies: ' +
                                     '; '.join(key + ': ' + ', '.join(value[:6]) + (f' and {len(value) - 6} more' if len(value) > 6 else '') for key, value in unsaved.items())
                                     + '. Commit or remove it there. Only the person can clear it away as it is, in their own window.')
                raise ValueError('Not in your project and only in the copies of the helpers: ' + vcs.named(names) + '. Save what you need. '
                                 'Do this again within ten minutes to lose ' + ('it' if len(names) == 1 else 'them') + ' for good.')
            save(service.bus.root, run, 'settle.owner_agreed_to_lose', run['unsaved'])
        errors = []
        for r in rows:
            outcome = outcomes[r['id']]
            try:
                if r['id'] in blocked:
                    raise ValueError(blocked[r['id']])
                force = (uninitialized(r) or r['id'] in unsaved or 'begun' in outcome
                         or r is run['main'] and Path(folder).is_dir() and not edited(run))
                if outcome['status'] != 'removed':
                    outcome['begun'] = [*outcome.get('begun', ()), *holds.get(r['id'], ())]
                    save(service.bus.root, run, 'settle.removing', {'track': r['id']})
                removed = vcs.remove_worktree(run['repo'], run['id'], r['worktree'], uninitialized=force)
                # Retain the original recovery method across retries.
                if outcome.get('status') != 'removed':
                    outcome.update(removed)
                outcome.pop('error', None)
                outcome.pop('begun', None)
                if r['worktree'] not in receipt['removed']:
                    receipt['removed'].append(r['worktree'])
                r['state'] = 'settled'
                exists = vcs.git(run['repo'], 'show-ref', '--verify', 'refs/heads/' + r['branch'], check=False).returncode == 0
                unused = run.get('startFailure') and vcs.git(run['repo'], 'rev-parse', r['branch'], check=False).stdout.strip() == run['baseCommit']
                if exists and (unused or (r is not run['main'] and vcs.merged(run['repo'], r['branch'], run['integrationBranch']))):
                    vcs.git(run['repo'], 'branch', '-D', r['branch'])
                    if r['branch'] not in receipt['deletedBranches']:
                        receipt['deletedBranches'].append(r['branch'])
                    outcome['branchStatus'] = 'deleted'
                elif exists:
                    if r['branch'] not in receipt['keptBranches']:
                        receipt['keptBranches'].append(r['branch'])
                    outcome['branchStatus'] = 'kept'
                elif r['branch'] in receipt['deletedBranches']:
                    outcome['branchStatus'] = 'deleted'
                else:
                    outcome['branchStatus'] = 'absent'
            except Exception as exc:
                outcome.update(status='failed', error=str(exc))
                errors.append(r['id'] + ': ' + str(exc))
            receipt['tracks'] = list(outcomes.values())
            save(service.bus.root, run, 'settle.track', outcome)
        receipt['worktrees'] = vcs.worktrees(run['repo'])
        if errors:
            raise ValueError('Settle could not clean every track; inspect receipt: ' + '; '.join(errors))
        owned = str(Path(run['repo']) / '.neyvia-worktrees' / run['id']).replace('\\', '/').casefold()
        if any(p.replace('\\', '/').casefold().startswith(owned + '/') for p in receipt['worktrees']):
            raise ValueError('Owned worktree registration remains')
        container = Path(run['repo']) / '.neyvia-worktrees' / run['id']
        if container.exists():
            container.rmdir()
        parent = container.parent
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
        run['state'] = 'settled'
        run.pop('unsaved', None)
    else:
        raise ValueError('Unknown parallel operation')
    save(service.bus.root, run, op + '.completed', {'track': args.get('track')})


def call(service, name, args, *, owner_approved=False, pane=False, owner=False, asks=False):
    """``asks``: a chat's own call, so a start is put before the person first."""
    op = name.removeprefix('parallel.')
    args = {k: v for k, v in args.items() if k != '_owner'}  # never taken from a caller: set below from the route
    # A check for a run that was started without one. It runs as the person, so only they may give it.
    added = args.pop('checkCommand', None) if op == 'merge' and owner else None
    seen = args.pop('commit', None) if op == 'finish' else None  # the result that was on the screen of whoever pressed
    if seen is not None and not (isinstance(seen, str) and re.fullmatch(r'[0-9a-f]{40,64}', seen)):
        raise ValueError('Name the commit of the result that you saw')
    from jsonschema import Draft202012Validator
    definition = next((r for r in DEFINITIONS if r[0] == 'parallel.' + op), None)
    if definition is None:
        raise ValueError('Unknown parallel operation')
    validator = Draft202012Validator({'type': 'object', 'properties': definition[2],
                                     'required': definition[3], 'additionalProperties': False})
    invalid = next(validator.iter_errors(args), None)
    if invalid:
        location = '.'.join(str(p) for p in invalid.absolute_path) or '$'
        raise ValueError('Invalid Parallel arguments at ' + location + ': ' + invalid.validator)
    root = service.bus.root
    observer = pane_state if pane else observe
    if op == 'state' and not args.get('run'):
        from .state_recovery import each_record
        runs, unreadable = each_record(sorted(store(root).glob('parallel-*.json'), key=lambda p: p.stat().st_mtime, reverse=True), root,
                                       'One saved run of parallel work is damaged, so it is missing from the list. The others are there, and so are its branches.')
        found = [observer(service, run) for run in runs]
        for run in found if owner else ():
            seen_by_person(service, run)
        return {'ok': True, 'runs': found, **({'unreadable': unreadable} if unreadable else {})}
    if op == 'state':
        # Atomic snapshots let the pane inspect a long start/merge/stop in progress.
        run = observer(service, load(root, args['run']))
        if owner:
            seen_by_person(service, run)
        return {'ok': True, 'run': run}
    if op == 'start' and asks:
        return propose(service, args)
    if op == 'start':
        return start(service, {**args, '_owner': bool(owner)})
    with run_lock(root, args.get('run')):
        run = load(root, args.get('run'))
        if op != 'state':
            if run['state'] == 'settled' and op != 'settle':
                raise ValueError('This run is settled')
            if added is not None:
                if not isinstance(added, str) or not added.strip():
                    raise ValueError('Give the command that checks the merged work')
                if run['finish']:
                    raise ValueError('This run is already in ' + run['base'])
                if run['settings']['checkCommand'] and not run['settings'].get('checkAdded'):  # what it was started with stays
                    raise ValueError('This run already has a check')
                run['settings'].update(checkCommand=added.strip(), checkAdded=True)  # a mistyped one can be given again
                save(root, run, 'check.added', {'command': added.strip()})
            try:
                relocate(service, run)
                if Path(run['repo']).is_dir():
                    action(service, run, op, {**args, '_seen': seen} if seen else args, owner_approved=owner_approved, owner=owner)
                elif run['state'] != 'settled':
                    without_project(service, run, op, owner)
                    save(root, run, op + '.completed')
            except Exception as exc:
                save(root, run, op + '.failed', {'error': str(exc)})
                if owner and isinstance(exc, vcs.GitError):  # an agent can use Git's words, a person cannot
                    raise ValueError('Git could not do this step. Try it again, or ask the main agent to look at it; '
                                     'the reason is in the log of this work.') from exc
                raise
        result = {'ok': True, 'run': observe(service, run)}
        if owner:
            seen_by_person(service, run)
        if op == 'finish' and not run['settings']['allowFinish'] and not run['finish']:
            result['needsApproval'] = True
        if op == 'settle':
            result['receipt'] = run['receipt']
        return result
