"""Inline planning contracts for the existing ChatWork scheduler, not another executor.

Task text stays the canonical brief. Files / Read only / After / Done when lines
add a bounded contract without requiring a second model call or a new tool.
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path
import re
import threading
import time
import uuid
import hashlib
from contextvars import ContextVar

TURN_POLICY = ContextVar("chat_execution_policy", default=None)

AUTONOMOUS_GUIDANCE = """Do the requested work in this turn using your own tools and existing permissions.
There is no plan approver for this turn, or the person asked you to proceed. You may reason about a work plan,
but do not save a dormant orchestration plan, wait for worker capacity, or end only to request an Approve and start
click. If workers are unavailable, do the work yourself. Planning is optional; permission and safety gates for
actual actions still apply. Complete the work and report concrete evidence or an actual blocker."""


_START = re.compile(r"\b(?:just do it|just (?:do|start|proceed|execute)|work (?:alone|on (?:your|its) own)|do (?:it|the work) yourself|without (?:approval|orchestration|waiting)|don.t wait|go ahead)\b", re.I)
# "Make a plan but don't go ahead until I approve" holds the words and says the opposite.
_NOT_YET = re.compile(r"\b(?:don.t|do not|not|never|nothing|before|until|till|unless|once|after|when|if|should|shall|can|may|wait (?:for|with)|ask me|only)\b", re.I)


def _told_to_start(message):
    """Whether some sentence of the message tells the agent to start, and does not put it off or make it depend on something."""
    for said in re.findall(r"[^.!?;\n]+[.!?;]?", str(message or "")):
        if _START.search(said) and not said.endswith("?") and not _NOT_YET.search(_START.sub(" ", said)):
            return True
    return False


def execution_guidance(message, approval_available=False):
    """A planning card is a requested mode, never the default for a large task."""
    execute = _told_to_start(message)
    request = re.search(r"\b(?:propose|save|make|create|show|draft)\b.{0,40}\b(?:plan|orchestration)\b|\b(?:orchestrate|use workers|split (?:this|the) work)\b", message, re.I | re.S)
    if not approval_available or execute:
        return AUTONOMOUS_GUIDANCE
    if request:
        return PLANNER_GUIDANCE
    return ("Complete this request yourself in the current turn. You may suggest orchestration as an option, "
            "but only save an approval plan if the person asks for one. If helper capacity is unavailable, continue yourself. "
            "Never end a turn only to wait for a plan approval nobody requested.")


PLANNER_CORE = """Choose 2-4 workers: volume for bounded reading and routine work, build for implementation, review
for independent checks, architecture for design. Each workers entry accepts ONLY role, task and an optional kind:
{"role":"build","task":"..."} or {"role":"volume","task":"...","kind":"codex"}. kind is claude-code (a Claude Code
chat), codex (a Codex chat) or native (a Neyvia agent); leave it out to use this chat's own kind. Do not add title,
model, effort or files keys; role and kind freeze the route/effort. Put Title: and the scope/check
lines inside task with actual newline characters, not literal backslash-n text. State the exact scope using:
Files: relative/file.ext, another/file.ext   OR   Read only: paths or subject
After: 1, 2   (only if it depends on those numbered workers; omit for independent parallel work)
Done when: an observable check, not a claim of success
Write scopes must be disjoint, including parent/child folders; choose the real existing paths, never invent files
to make a split look useful. You may inspect relevant files first. A worker must not delegate further.
Once work_plan returns, STOP and say the plan is ready for approval in the chat. Do not call work_start or
session.new: the person's Approve and start click dispatches the frozen plan. If options or capacity are unavailable,
say why and leave the card waiting, never bypass. A message addressed to an existing worker of the plan should use
agents.work_start(workId, action="message", workerId, text); do not start another worker instead. Keep the parent
chat as home."""

PLANNER_GUIDANCE = """The person explicitly requested an orchestration plan. Propose work in this chat. One-step questions, greetings, single mechanical edits, and a request
to work alone do NOT need orchestration. Use the existing main-chat-work CL plan procedure with an observer G;
its stored result is rendered as the inline plan card. Never replace its options, usage or memory gates.
After help("main-chat-work"), a suitable observer is:
G: agents.work_state(mainChatId="<this chat id>", requestId="<your request id>")["status"] != "not_started"
Then run main-chat-work.plan with the same ids, the goal, idea and workers; done() closes that planning step.
Use this chat's canonical id for mainChatId and a fresh requestId for the user's request. """ + PLANNER_CORE

HANDOFF_GUIDANCE = """Finish with exactly these four short headings: Done, Proof, Not done, Risks.
Proof must name actual checks/results and evidence paths. Say 'None' explicitly for empty sections.
These are reported observations, not independent verification. Never claim unrun checks passed."""

WORKER_SCHEMA = {'type': 'object', 'additionalProperties': False,
                 'properties': {'role': {'type': 'string', 'enum': ['build', 'architecture', 'review', 'volume']},
                                'task': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
                                'kind': {'type': 'string', 'enum': ['native', 'claude-code', 'codex']}},
                 'required': ['role', 'task']}
CONTROL_FIELDS = {
    'workerId': {'type': 'string', 'minLength': 1, 'maxLength': 100},
    'worker': WORKER_SCHEMA,
    'workers': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': WORKER_SCHEMA},
    'text': {'type': 'string', 'minLength': 1, 'maxLength': 4000},
    'decision': {'type': 'string', 'enum': ['first', 'second', 'skip']},
    'commit': {'type': 'string', 'pattern': '^[0-9a-f]{40,64}$'},  # accept: the change that was on the screen (desk.commit)
}
# rescope: change one worker's task/files mid-run; prepare/accept/reject/resolve: the merge desk (chat_work_desk).
CONTROL_ACTIONS = ['start', 'pause', 'resume', 'stop', 'retry', 'revise', 'add', 'stop_worker', 'message', 'refresh',
                   'rescope', 'prepare', 'accept', 'reject', 'resolve']


def instruction_file(control_root, runtime_workspace, payload, instructions):
    """Freeze host planning policy in Native's actual system file, not workspace-data text.

    Identity/lineage comes from the stored conversation, never user-authored
    systemContext. Non-chat launches and child chats do not become planners.
    """
    from .neyvia_conversations import NeyviaConversationStore
    from .connected_sessions.registry import make_session_id
    from .external_chat_inventory import _host
    cid = str(payload.get('conversationId') or payload.get('sessionId') or '')
    try:
        row = NeyviaConversationStore(Path(control_root)).get_conversation(cid)
    except (KeyError, FileNotFoundError):
        row = {}
    text = instructions.replace('\r\n', '\n').replace('\r', '\n')
    metadata = row.get('metadata') or {}
    approval_available = bool(payload.get('_approvalAvailable')) and not metadata.get('parentSessionId')
    text += '\n\nCurrent chat id: ' + make_session_id('neyvia', _host()['deviceId'], cid) + '.\n'
    text += execution_guidance(str(payload.get('message') or ''), approval_available)
    if len(text) > 250000:
        raise ValueError('Native planning policy and the saved prompt exceed the 250000-character instruction limit.')
    digest = hashlib.sha256(text.encode()).hexdigest()
    from .project_privacy import private_folder
    path = private_folder(Path(runtime_workspace) / '.agent_control') / 'neyvia_agent/instructions' / (digest + '.txt')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(text, encoding='utf-8', newline='\n')
    return path, digest


def contract(worker, cwd):
    task = worker['task']
    fields = dict((key.lower(), value.strip()) for key, value in re.findall(
        r'^[ \t]*(Files|Read only|After|Done when):[ \t]*(.+)$', task, flags=re.M | re.I))
    # A Files line wins: a builder that also lists "Read only: check.mjs" still writes its files. Planners write both;
    # before 2 Nov such builders ran in read-only mode and the plan card called them read only.
    read_only = 'files' not in fields and ('read only' in fields or worker['role'] != 'build')
    paths = [p.strip().strip('`') for p in fields.get('files', '').split(',') if p.strip()]
    # Legacy build briefs own the whole workspace, exclusively; no silent unsafe parallelism.
    if not read_only and not paths:
        paths = ['.']
    root = Path(cwd).resolve()
    normalized = []
    for value in paths:
        if any(c in value for c in '*?[]'):
            raise ValueError('File ownership needs exact paths or folders, not globs: ' + value)
        candidate = root / value
        if not candidate.is_relative_to(root):
            raise ValueError('A worker file is outside the parent workspace: ' + value)
        path = candidate.resolve()
        if not path.is_relative_to(root):
            raise ValueError('A worker file is outside the parent workspace: ' + value)
        relative = path.relative_to(root).as_posix()
        if relative not in normalized:  # "index.html, index.html" once showed twice after a scope change (2 Nov)
            normalized.append(relative)
    needs = [part.strip() for part in fields.get('after', '').split(',') if part.strip()]
    return {'files': normalized, 'readOnly': read_only, 'needs': needs,
            'check': fields.get('done when', ''),
            'title': re.sub(r'^Title:\s*', '', task.splitlines()[0].strip(), flags=re.I)[:120]}


def validate(workers, cwd):
    # Cancellation stops execution; it does not prove that a writer has
    # relinquished its files. Keep its contract in overlap checks until an
    # explicit, safe scope transfer has actually removed those paths.
    contracts = {w['id']: contract(w, cwd) for w in workers}
    owners = []
    for identity, value in contracts.items():
        for need in value['needs']:
            if need not in contracts or need == identity:
                raise ValueError('Worker ' + identity + ' has an unknown or self prerequisite: ' + need)
        for path in value['files']:
            key = path.casefold().rstrip('/')
            for other, known in owners:
                if other != identity and (key == known or key == '.' or known == '.' or
                                          key.startswith(known + '/') or known.startswith(key + '/')):
                    raise ValueError('Workers ' + other + ' and ' + identity + ' both own ' + path + '. Give them disjoint files.')
            owners.append((identity, key))
    visiting, visited = set(), set()
    def visit(identity):
        if identity in visiting:
            raise ValueError('Worker prerequisites form a cycle.')
        if identity in visited:
            return
        visiting.add(identity)
        for need in contracts[identity]['needs']:
            visit(need)
        visiting.remove(identity)
        visited.add(identity)
    for identity in contracts:
        visit(identity)
    return contracts


def ready(row, worker):
    """Run only explicit prerequisites; independent workers retain normal admission."""
    value = contract(worker, row['cwd'])
    by_id = {w['id']: w for w in row['workers']}
    return all(by_id[need]['status'] == 'completed' for need in value['needs'])


def worker_guidance(row, worker):
    value = contract(worker, row['cwd'])
    scope = ('Read only; do not change files.' if value['readOnly'] else
             'You own ONLY these paths relative to the workspace: ' + ', '.join(value['files']) +
             '. Other workers own other files. Do not edit theirs; report a needed cross-scope change.')
    from .chat_work_team import brief, WORKER_MARK
    checklist = ('your task list (TaskCreate/TaskUpdate, or neyvia.plan.update)' if worker.get('app') == 'claude-code'
                 else 'neyvia.plan.update')
    return ('\n' + WORKER_MARK + ' Perform your assigned task now; '
            'earlier proposal-only wording describes the parent approval stage, not a new approval request.\n' + scope +
            '\nDo not delegate. Publish a short live checklist with ' + checklist + ' at the start; '
            'update it as real steps finish, not only in your final prose.' + brief(row, worker) + '\n' + HANDOFF_GUIDANCE)


def _bounded_section(text, cap):
    if len(text) <= cap:
        return text
    head = (cap - 5) // 2
    return text[:head] + ' ... ' + text[-(cap - 5 - head):]


def handoff(text):
    """Keep all four sections; never convert a model's report into a verified result."""
    text = re.sub(r'```neyvia-options\b.*?```', '', str(text or ''), flags=re.S).strip()
    result = {'done': '', 'proof': '', 'notDone': '', 'risks': ''}
    names = {'done': 'done', 'proof': 'proof', 'not done': 'notDone', 'risks': 'risks'}
    active = None
    for line in text.splitlines():
        match = re.match(r'^\s*(?:#{1,6}\s*)?(?:\*\*)?(Done|Proof|Not done|Risks)(?=\s|:|\*|$)(?:\*\*)?\s*:?(?:\*\*)?\s*(.*)$', line, re.I)
        if match:
            active = names[match[1].lower()]
            result[active] = match[2]
        elif active:
            result[active] += '\n' + line
    if not any(result.values()):
        result['done'] = text[:500] or 'No handoff reported.'
    result = {key: _bounded_section(value.strip(), 700) for key, value in result.items()}
    return {**result, 'complete': all(v and v != 'Not reported' for v in result.values()), 'verified': False}


def compact_handback(page):
    from .task_memory import strip_secrets
    text = next((str((item.get('data') or {}).get('text') or '') for item in reversed(page.get('items', []))
                 if item.get('kind') == 'assistant' and not (item.get('data') or {}).get('intentReport')), '')
    if not text.strip():
        return ''
    value = handoff(strip_secrets(text))
    lines = []
    for label, key, cap in [('Done', 'done', 150), ('Proof', 'proof', 240),
                            ('Not done', 'notDone', 130), ('Risks', 'risks', 130)]:
        section = value[key] or 'Not reported'
        section = _bounded_section(section, cap)
        lines.append(label + ': ' + section)
    return '\n'.join(lines)  # <=683 characters; full report stays in the worker chat


def projection(row):
    return {'workers': [{**{key: w.get(key) for key in ('id', 'role', 'model', 'sessionId', 'runId', 'status', 'resumes', 'retries',
                                                        'kind', 'app', 'branch', 'startedAt', 'scopeChanges')},
                         'summary': re.sub(r'```neyvia-options\b.*?```', '', w.get('summary', ''), flags=re.S).strip(),
                         'task': w['task'], **contract(w, row['cwd']),
                         'handoff': handoff(w.get('summary', '')) if w.get('summary') else None}
                        for w in row['workers']]}


def settle(row):
    states = [w['status'] for w in row['workers']]
    if states and all(state in {'completed', 'failed', 'cancelled', 'interrupted'} for state in states) and 'completed' != row['status']:
        if row['status'] == 'stopping':
            row.update(status='stopped', message='Owned workers have stopped. Finished work and all worker chats are preserved.')
        elif all(state == 'cancelled' for state in states):
            row.update(status='stopped', message='All workers stopped. Their chats and existing work are preserved.')
        elif not all(state == 'completed' for state in states):
            row.update(status='needs_attention', message='Workers have ended, but some work is unfinished. Read the handoffs before continuing.')


def observe_stop(worker, broker):
    if not worker.get('stopRequested'):
        return False
    run = broker.get_run(worker['runId'])
    if run.get('state') in {'queued', 'running', 'waiting_approval', 'waiting_input'}:
        worker['status'] = 'stopping'
        return True  # keep its write ownership until the runtime actually ends
    worker.pop('stopRequested', None)
    if run.get('state') == 'completed':
        return False  # the normal completion path reads its actual handoff
    worker.update(status='cancelled', summary='Stopped from the parent chat. Existing work and chat are preserved.')
    return True


def control(work, row, args):
    """Edits remain dormant; additions require their own explicit UI click and normal gates."""
    from . import chat_work_policy as policy
    action = args.get('action')
    if action not in {'revise', 'add', 'stop_worker', 'message', 'rescope'}:
        return None
    if action == 'message':
        return message(work, row, args)
    if action == 'rescope':
        return rescope(work, row, args)
    if action == 'stop_worker':
        worker = next((w for w in row['workers'] if w['id'] == args.get('workerId')), None)
        if worker is None:
            raise ValueError('Choose a worker in this plan.')
        if worker['status'] not in {'completed', 'failed', 'cancelled', 'interrupted'}:
            if worker.get('runId'):
                run = work.service.broker().get_run(worker['runId'])
                if worker['status'] == 'resume_pending' and worker.get('sessionId'):  # its chat may already go on with another turn
                    run = work.service.broker().latest_run(worker['sessionId']) or run
                    worker['runId'] = run['runId']
                if run.get('state') in {'queued', 'running', 'waiting_approval', 'waiting_input'}:
                    worker.update(stopRequested=True, status='stopping')
                    work.save(row)
                    work.service.broker().stop(worker['runId'])
                    observe_stop(worker, work.service.broker())
                elif worker['status'] == 'resume_pending':  # it had ended and only waited to go on
                    worker.update(status='cancelled', summary='Stopped from the parent chat. Existing work and chat are preserved.')
                else:
                    work.observe(row, worker, work.service.broker(), allow_start=False)
            else:
                worker.update(status='cancelled', summary='Stopped before launch. No worker started.')
        work.save(row)
        return work.view(row)
    if action == 'revise' and (row.get('decisionId') or any(w.get('runId') for w in row['workers'])):
        raise ValueError('This plan has started. Steer its workers or add one instead.')
    if action == 'add' and row['status'] not in {'running', 'paused'}:
        raise ValueError('Start the plan before adding a worker.')
    incoming = args.get('workers') if action == 'revise' else [args.get('worker')]
    if not incoming or any(not isinstance(w, dict) or w.get('role') not in policy.ROUTES or not str(w.get('task') or '').strip()
                           for w in incoming):
        raise ValueError('Each worker needs a role and a task.')
    if len(incoming) + (len(row['workers']) if action == 'add' else 0) > 8:
        raise ValueError('A plan has at most eight workers. Steer an existing worker instead.')
    offset = max((int(w['id']) for w in row['workers']), default=0) if action == 'add' else 0
    from .chat_work_team import route, default_kind, sync
    made = []
    for i, w in enumerate(incoming):
        kind = w.get('kind') or default_kind(row['mainChatId'])
        app, model = route(w['role'], kind, work.bus.root)
        made.append({'id': str(offset + i + 1), 'role': w['role'], 'task': w['task'], 'kind': kind, 'app': app, 'model': model,
                     'status': 'pending', 'summary': '', 'resumes': 0})
    candidate = row['workers'] + made if action == 'add' else made
    contracts = validate(candidate, row['cwd'])
    if action == 'add' and row.get('decisionId'):
        sync({**row, 'workers': candidate}, contracts)
    if action == 'revise':
        from .better_options import planner_held
        from .connected_sessions.live_limits import service_for
        idea = 'Work on these bounded parts: ' + '; '.join(w['task'] for w in made)
        options = policy.options(idea[:4000], row['goal'], Path(row['cwd']),
                                 active=len(work.service.broker().store.active()), limits=service_for(work.bus.root).snapshot(),
                                 held=planner_held(work.bus.root, {'session_id': row['mainChatId']}))
        row.update(idea=idea[:4000], options=options, status='planned',
                   message=options.get('message', 'Revised plan is ready for approval.'))
        row.pop('choice', None)
        row.pop('approach', None)
    row['workers'] = candidate
    work.save(row)
    if action == 'revise' and row['options']['status'] == 'ready':
        work.offer(row)
    return work.view(row)


def message(work, row, args):
    """Exact steering, or an explicit idle continuation, remains part of this worker."""
    from . import chat_work_policy as policy
    from .connected_sessions.authors import current_sender
    from .connected_sessions.live_limits import service_for
    worker = next((w for w in row['workers'] if w['id'] == args.get('workerId')), None)
    text = str(args.get('text') or '')
    if not worker or not worker.get('sessionId') or not text.strip():
        raise ValueError('Choose a started worker and write a message.')
    broker = work.service.broker()
    run = broker.latest_run(worker['sessionId'])
    if run and run['state'] in {'queued', 'running', 'waiting_approval', 'waiting_input'}:
        if not run.get('canSteer'):
            raise ValueError("This worker cannot take a message mid-step. Nothing was sent; try when it finishes.")
        from .agents_message import NOT_TAKEN
        try:
            result = broker.steer(run['runId'], text, sender=current_sender())
        except Exception as exc:  # noqa: BLE001 - said in words the caller can act on
            if getattr(exc, 'code', '') not in NOT_TAKEN:
                raise
            raise ValueError('This worker is just finishing its turn. Nothing was sent; send it again in a moment, and it '
                             'starts the next turn.') from exc
        delivery = 'steered'
    else:
        candidate = [{**w, 'status': 'pending'} if w['id'] == worker['id'] else w for w in row['workers']]
        validate(candidate, row['cwd'])
        app = worker.get('app') or 'neyvia'
        from .chat_work_team import active_jobs, max_active
        resources = policy.admission(service_for(work.bus.root).snapshot(), policy.limits_app(worker, work.bus.root, broker), active_jobs(broker, row), cap=max_active(app))
        if not resources['allowed']:
            raise ValueError(resources['message'] + ' Nothing was sent.')
        from .chat_work import worker_options
        options = worker_options(work.bus.root, row, worker)  # the same as its first turn: steerable, and access names its own program knows
        result = broker.send(worker['sessionId'], text, 'worker-message-' + uuid.uuid4().hex, options, sender=current_sender())
        worker.pop('stopRequested', None)
        worker.setdefault('previousRuns', []).append(worker.get('runId'))
        import time
        worker.update(summary='', status='dispatched', startedAt=time.time())
        row.update(status='running', message='Message sent to worker ' + worker['id'] + ' as a new turn.')
        delivery = 'new turn'
    worker.update(runId=result['runId'])
    worker.pop('cutOffRun', None)  # this turn goes on instead
    from .chat_work_desk import set_aside
    set_aside(row)  # a change prepared from this worker's earlier work is not the plan's change any more
    from .agents_message import _sent
    _sent(work.service, row['mainChatId'], worker['sessionId'], delivery)
    work.save(row)
    work.start_monitor()
    return {**work.view(row), 'delivery': delivery}


def rescope(work, row, args):
    """Change one worker's task or owned files mid-run, without restarting the plan; a running worker is told now."""
    import time
    from .chat_work_team import sync
    from . import learning_results as results
    worker = next((w for w in row['workers'] if w['id'] == args.get('workerId')), None)
    text = str(args.get('text') or '').strip()
    if worker is None or not text:
        raise ValueError('Choose a worker of this plan and write its new task, Files: and Done when: lines.')
    if worker['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
        raise ValueError('This worker has ended. Add a new worker instead.')
    before = contract(worker, row['cwd'])
    fixed = re.compile(r'^[ 	]*(Title|Files|Read only|After|Done when):', re.I)
    old_lines = {line.strip() for line in worker['task'].splitlines()}
    # Other edited lines are new instructions; only Files and Done when reached the worker before (seen 2 Nov).
    new_lines = [line.strip() for line in text.splitlines()[1:] if line.strip() and line.strip() not in old_lines and not fixed.match(line)]
    candidate = [{**w, 'task': text} if w is worker else w for w in row['workers']]
    contracts = validate(candidate, row['cwd'])  # a scope that overlaps another worker's is refused here
    after = contracts[worker['id']]
    if after['readOnly'] != before['readOnly'] and worker.get('runId'):
        raise ValueError('A started worker keeps its read-only or write mode. Stop it and add a new worker instead.')
    worker['task'] = text
    added = [f for f in after['files'] if f not in before['files']]
    removed = [f for f in before['files'] if f not in after['files']]
    worker.setdefault('scopeChanges', []).append({'at': time.time(), 'added': added, 'removed': removed})
    if row.get('decisionId'):
        sync(row, contracts)
        results.advisory(results.observe, row['cwd'], row['decisionId'], 'superseded', {
            'type': 'scope-change', 'workerId': worker['id'], 'title': after['title'], 'role': worker['role'],
            'added': added, 'removed': removed})
    note = ('Your scope changed from the parent chat. ' + ('You are read only.' if after['readOnly'] else
            'You now own: ' + ', '.join(after['files']) + '.') +
            (' Added: ' + ', '.join(added) + '.' if added else '') +
            (' No longer yours, do not edit: ' + ', '.join(removed) + '.' if removed else '') +
            (' Done when: ' + after['check'] + '.' if after['check'] else '') +
            (' New instructions: ' + ' '.join(new_lines) if new_lines else '') + ' Continue from where you are.')
    delivery = 'saved'
    if worker.get('sessionId'):
        broker = work.service.broker()
        run = broker.latest_run(worker['sessionId'])
        if run and run['state'] in {'queued', 'running'} and run.get('canSteer'):
            from .connected_sessions.authors import current_sender
            from .agents_message import NOT_TAKEN
            try:
                broker.steer(run['runId'], note, sender=current_sender())
                delivery = 'steered'
            except Exception as exc:  # noqa: BLE001 - the scope itself is changed and must be saved below
                if getattr(exc, 'code', '') not in NOT_TAKEN:
                    raise
                delivery = ('saved, but the worker was just finishing its turn and was not told; if it has to do more, '
                            'send it a message or add a new worker')
        elif run and run['state'] in {'queued', 'running', 'waiting_approval', 'waiting_input'}:
            delivery = 'saved; this worker cannot take a message mid-step, its file guard already follows the new scope'
    row['message'] = 'Worker ' + worker['id'] + ' scope changed (' + delivery + ').'
    work.save(row)
    return {**work.view(row), 'delivery': delivery}


def plan_items(root, session_id, turn_ids, source_items=()):
    """Project a saved plan onto its real planning call, preserving native cursors.

    Native turns have only 100 integer sequence slots. Inventing a million-slot
    tail makes proposals negative and invisible. The actual CL call already has
    a durable identity/position; it becomes the card, without a duplicate row.
    """
    from .ui_command_bus import bus_for
    from .connected_sessions.model import Item
    bus = bus_for(root)
    with bus.connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'chat-work:%' "
                          "AND json_extract(value, '$.mainChatId') = ? ORDER BY json_extract(value, '$.createdAt'), key", (session_id,)).fetchall()
    items = []
    for (raw,) in rows:
        row = json.loads(raw)
        turn = row.get('sourceTurnId')
        def matches(item):
            if turn not in turn_ids or not item.id.startswith(turn + '#') or item.kind != 'tool':
                return False
            text = str(item.data.get('input') or '')
            if 'main-chat-work.plan' not in text and item.data.get('name') != 'neyvia.agents.work_plan':
                return False
            request = row.get('requestId')
            if request:
                return request in text
            # Older durable records omitted requestId. Recover its binding from
            # the exact identity hash, not from a guessed tool position. Inputs
            # may be clipped JSON, so do not require parsing the whole string.
            from .learning_results import key
            candidates = re.findall(r'''requestId\s*=\s*\\*["']([^"'\\]+)''', text)
            return any(key([row['mainChatId'], candidate]) == row['id'] for candidate in candidates)
        source = next((item for item in reversed(source_items)
                       if matches(item)), None)
        if source is None:
            continue
        items.append(Item(id=source.id, seq=source.seq, kind='tool', at=source.at,
                          data={**_card(row), 'sourceTool': source.data}))
    return items


def _card(row):
    """What a chat's item holds to be drawn as this plan's card."""
    from .chat_work import _options_for_chat
    from .chat_work_policy import without_comparison
    without_comparison(row)
    snapshot = {key: row.get(key) for key in ('id', 'goal', 'status', 'decisionId', 'message', 'recoveryPolicy',
                                              'recoveryPolicyDescription')}
    snapshot.update(options=_options_for_chat(row['options']), **projection(row), outcomeVerified=False)
    return {'name': 'neyvia.orchestration.proposal', 'title': 'Work plan', 'status': 'ok',
            'input': '', 'output': '', 'workId': row['id'], 'category': 'orchestration', 'workSnapshot': snapshot,
            'workerSessionIds': [w['sessionId'] for w in row['workers'] if w.get('sessionId')]}


# A plan the person started from a kept recipe has no call of the chat's agent that could become its card, in no app. Its
# place in the chat is saved instead: [{workId, seq, at}] for each chat.
PLACED = 'chat-work-placed:'


def _placed_item(row, place, last):
    return {'id': 'work-plan:' + row['id'], 'seq': place['seq'] or last + 1, 'kind': 'tool', 'at': place['at'], 'data': _card(row)}


def place_card(bus, broker, row):
    """Give this plan its place after the chat's newest message, and draw it in the windows that show the chat now."""
    from datetime import datetime, timezone
    session = row['mainChatId']
    try:
        seq = max((int(item.get('seq') or 0) for item in broker.read(session, limit=10).get('items') or []), default=0) + 1
    except Exception:  # noqa: BLE001 - the chat cannot be read now: until it can, the card stands at its end
        seq = None
    place = {'workId': row['id'], 'seq': seq, 'at': datetime.now(timezone.utc).isoformat()}
    kept = [other for other in bus.get(PLACED + session) or [] if other['workId'] != row['id']]
    bus.put(PLACED + session, [*kept, place])
    if seq is not None:
        broker._publish({'type': 'item.added', 'sessionId': session, 'item': _placed_item(row, place, 0)})


_PLAN_CALL = re.compile(r'(?:^|[._])agents[._]work_plan$', re.I)
_REQUEST = re.compile(r'requestId\\?"?\s*[=:]\s*\\?"([^"\\]{1,240})\\?"')


def drawn_from_its_call(item, row):
    """Whether the windows draw this tool call as the plan's card themselves (web nxSubAgentModel.js, workPlanRequest)."""
    data = item.get('data') or {}
    if item.get('kind') != 'tool':
        return False
    if data.get('workId') == row['id']:
        return True
    if data.get('status') == 'error' and not re.search(r'R (?:agents\.work_plan|main-chat-work\.plan) ok', str(data.get('output') or '')):
        return False
    name = re.sub(r'^mcp__(?:plugin_neyvia_)?neyvia__', '', str(data.get('name') or data.get('tool') or ''))
    given = data.get('input') if data.get('input') is not None else data.get('args')
    text = given if isinstance(given, str) else json.dumps(given or {}, ensure_ascii=False)
    if not (_PLAN_CALL.search(re.split(r'[/:]', name)[-1]) or re.search(r'(?:^|[._])cl$', name) and 'main-chat-work.plan(' in text):
        return False
    named = _REQUEST.search(text)  # the first one only, as in the window: a second plan of the same call has no card there
    return bool(named) and named.group(1) == row['requestId']


PLACE_LOOKS = 8  # seconds in which the call that made a plan shows in its chat


def place_unseen(bus, broker, row):
    """A plan can be made through any door: a program, a command line, the tool that calls other tools. Only some of those calls
    are drawn as the plan's card. When none of them stands in the chat, the card gets a place of its own, or nobody could start
    the plan."""
    def look():
        for _ in range(PLACE_LOOKS):
            try:
                if any(drawn_from_its_call(item, row) for item in broker.read(row['mainChatId'], limit=30).get('items') or []):
                    return
            except Exception:  # noqa: BLE001 - a chat that cannot be read now gets the card at its end
                pass
            time.sleep(1)
        with contextlib.suppress(Exception):  # the plan is saved; the chat can still say what it is
            place_card(bus, broker, row)
    threading.Thread(target=look, name='plan-card-' + row['id'][:8], daemon=True).start()


def placed_plans(root, session_id):
    """(plan, its place) of every plan with a saved place in this chat."""
    from .ui_command_bus import bus_for
    bus = bus_for(root)
    found = ((bus.get('chat-work:' + place['workId']), place) for place in bus.get(PLACED + session_id) or [])
    return [(row, place) for row, place in found if row]


def with_placed_plans(root, session_id, data, before=None, *, incremental=False):
    """This page of a chat with the cards of the placed plans that stand on it.

    A window asks for the messages before the first one it shows, so a card from longer ago waits for its own page:
    on the newest one it would hide every message between the two."""
    items = list(data.get('items') or [])
    numbers = [int(item.get('seq') or 0) for item in items]
    if incremental and not items:
        return data
    first = min(numbers, default=0) if incremental or data.get('has_earlier') else 0
    cards = [_placed_item(row, place, max(numbers, default=0)) for row, place in placed_plans(root, session_id)
             if place['seq'] or before is None]
    cards = [card for card in cards if card['seq'] >= first and (before is None or card['seq'] < before)]
    if not cards:
        return data
    return {**data, 'items': sorted([*items, *cards], key=lambda item: (item.get('seq') or 0, item.get('at') or ''))}
