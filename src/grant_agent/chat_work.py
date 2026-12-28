"""Orchestration functions of an existing main chat; workers remain connected chats."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import threading
import time

from . import chat_work_policy as policy, learning_results as results
from .connected_sessions.registry import parse_session_id
from . import orchestration_planner as planner
from . import chat_work_team as team
from . import chat_work_desk as desk

from .neyvia_time_tools import ESTIMATE_GUIDANCE

MAIN_CHAT_GUIDANCE = ESTIMATE_GUIDANCE + "\n" + (
    "Orchestration is a function of this ordinary chat. Before dispatching a substantial task, "
    "load main-chat-work and run its plan procedure through CL with an observer G. It recalls shared "
    "memory and asks the existing options engine for distinct approaches. Show any Better way card, "
    "then start the selected approach and follow compact worker handbacks. Keep short summaries and "
    "memory ids, not transcripts. A comparison that cannot run never holds the plan back; stale usage or low memory "
    "delays its workers visibly. Do not bypass those gates with raw worker launches. Workers keep their existing connected chats. "
    "For visual work on games or apps, launch and inspect the running build through the private agent-desktop "
    "CUA session, or open its web build in Obscura; the person watches it in this chat's Live view and can take over. "
    "Never launch visual work on the owner's desktop.\n"
    "Post concrete milestones, failures and owner questions with neyvia.attention.raise, using a stable "
    "source and id, the main chat id, and one line saying what happened. Never post routine chatter.\n"
    + team.INTEGRATOR_GUIDANCE
)

CALLER = ContextVar('chat_work_caller', default=None)
# The calling Claude Code chat (raw session id), set by the mod host; mainChatId "this" resolves to it.
CALLER_CHAT = ContextVar('chat_work_caller_chat', default=None)
LOG = logging.getLogger(__name__)
DANGER_OVER = ('This plan had full access from Danger mode, which is off now, so no more workers start from it. '
               'Make the plan again: it then has the access of this chat.')
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 4000}
IDENTITY = {'type': 'string', 'minLength': 1, 'maxLength': 240}


def _lent_access(broker, chat):
    lent = getattr(broker, 'lent_access', None)
    return lent(chat) if callable(lent) else None


def mode_of(root, row):
    """What the workers of a plan may do now: the access it was made with, unless that was only Danger mode's (danger_access)."""
    from .danger_access import still
    return still(root, row['permissionMode'], row.get('lent'))


CONTINUATION_POLICY_SCHEMA = {'type': 'object', 'additionalProperties': False,
    'properties': {'version': {'type': 'integer', 'enum': [1]},
                   'mode': {'type': 'string', 'enum': ['owner-resume']},
                   'maxSuccessorsPerPause': {'type': 'integer', 'enum': [1]}},
    'required': ['version', 'mode', 'maxSuccessorsPerPause']}
DEFINITIONS = [
    ('agents.work_adopt', 'Owner-only observational adoption of complete existing session mappings into an approved plan; no actor is launched or steered.',
     {'workId': IDENTITY, 'requestId': IDENTITY,
      'mapping': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {'type': 'object', 'additionalProperties': False,
                  'properties': {'workerId': IDENTITY, 'sessionId': IDENTITY}, 'required': ['workerId', 'sessionId']}}},
     ['workId', 'requestId', 'mapping']),
    ('agents.work_plan', 'Before delegating a substantial task from this normal chat, recall shared memory and ask the options engine for three distinct approaches. Returns a Better way card when an alternative wins. Does not dispatch. Each worker has role, task and an optional kind (claude-code, codex, native).',
     {'mainChatId': IDENTITY, 'goal': TEXT, 'idea': TEXT, 'requestId': IDENTITY,
      'recoveryPolicy': {'type': 'object', 'additionalProperties': False,
                         'properties': {'maxAttempts': {'type': 'integer', 'enum': [1]}}, 'required': ['maxAttempts']},
      'continuationPolicy': CONTINUATION_POLICY_SCHEMA,
      'workers': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': planner.WORKER_SCHEMA}},
     ['mainChatId', 'goal', 'idea', 'requestId', 'workers']),
    ('agents.work_start', 'Dispatch the selected approach to connected worker chats. Model by role, live usage with read time, free physical memory, at most two active Neyvia or Codex jobs (three Claude Code chats). Inherits this chat permissions; no substitute model. Also pause, resume or stop only these workers, rescope one (workerId, text: its new task with Files: and Done when:), and run the merge desk: prepare, resolve (decision first|second|skip), accept or reject. Legacy retry starts failed workers once. Approved recovery plans can transfer verified, settled CL work once with the same task, model and finite grants.',
     {'workId': IDENTITY, 'choice': {'type': 'string', 'enum': ['original', 'practical', 'inventive']},
      'expectedRecoveryPolicy': {'anyOf': [{'type': 'null'}, {'type': 'object', 'additionalProperties': False,
          'properties': {'maxAttempts': {'type': 'integer', 'enum': [1]}}, 'required': ['maxAttempts']}]},
      'expectedContinuationPolicy': {'anyOf': [{'type': 'null'}, CONTINUATION_POLICY_SCHEMA]},
      'action': {'type': 'string', 'enum': planner.CONTROL_ACTIONS}, **planner.CONTROL_FIELDS}, ['workId']),
    ('agents.work_follow', 'Inspect worker handbacks. Approved recovery plans reserve one continuation for verified settled CL work; legacy watchdog recovery keeps its original bounds. Stop, pending approval, denial and unknown effects block replay. Updates this main chat and shared result receipts.',
     {'workId': IDENTITY}, ['workId']),
    ('agents.work_state', 'Read short worker summaries, memory ids and dated resource readings for work in this main chat. No worker transcript, model launch, or automatic recovery.',
     {'workId': IDENTITY, 'mainChatId': IDENTITY, 'requestId': IDENTITY}, []),
    ('agents.work_board', "The plan's shared board. A worker posts a finding, decision or question (action post), reads the others' posts (read), or claims files before editing them (claim; refused when another worker owns them). Leave workerId out to post as the owner.",
     {'workId': IDENTITY, 'workerId': {'type': 'string', 'minLength': 1, 'maxLength': 100},
      'action': {'type': 'string', 'enum': ['post', 'read', 'claim']},
      'kind': {'type': 'string', 'enum': ['finding', 'decision', 'question', 'note']}, 'text': {'type': 'string', 'minLength': 1, 'maxLength': 1200},
      'files': {'type': 'array', 'items': {'type': 'string', 'minLength': 1, 'maxLength': 400}, 'minItems': 0, 'maxItems': 20},
      'since': {'type': 'string', 'minLength': 0, 'maxLength': 40}}, ['workId']),
]
NAMES = frozenset(row[0] for row in DEFINITIONS)


def _clip(value, size=700):
    from .task_memory import strip_secrets
    return strip_secrets(' '.join(str(value or '').split()))[:size]


def _handback(page):
    return planner.compact_handback(page)


def _card_for_chat(value):
    return {k: value[k] for k in ('id', 'title', 'gain', 'cost', 'scores') if k in value} if value else None


def _options_for_chat(value):
    result = {k: value[k] for k in ('status', 'source', 'route', 'durationMs', 'message', 'hook', 'errorType', 'missingResource') if k in value}
    packet = value.get('packet')
    if packet:
        result['packet'] = {k: packet[k] for k in ('id', 'idea', 'goal', 'recommendation', 'confidence', 'reason')}
        result['packet'].update(original=_card_for_chat(packet['original']),
                                alternatives=[_card_for_chat(option) for option in packet['alternatives']])
    return result


def worker_options(root, row, worker):
    """Model, access and way of running for one turn of a plan's worker: its first, a resumed one and a message to it alike."""
    options = {'model': worker['model'], 'effort': 'medium', 'permissionMode': mode_of(root, row),
               'parentSessionId': row['mainChatId']}
    if planner.contract(worker, row['cwd'])['readOnly']:
        options['permissionMode'] = 'read-only'
    if (worker.get('app') or 'neyvia') == 'claude-code':
        from .neyvia_parallel import claude_transport
        options.update(transport=claude_transport(), effort=None)  # the plan's own limits where that mode exists
        # Claude Code's own mode names (acceptEdits, auto, bypassPermissions, manual, dontAsk, plan) do not include
        # Neyvia's "workspace" or "read-only": both made the CLI exit at once (2 Nov scratch run). In its own folder
        # under the guard hook (no edits for readers, no other worker's files, no kills by name) a worker runs in
        # Claude's auto mode, so nothing waits on a person; without the hook a reader is held to look-only tools.
        reader = options['permissionMode'] == 'read-only'
        if reader and not team.on('NEYVIA_CHAT_WORK_GUARD'):
            options.update(toolScope={'name': 'read-only', 'tools': []}, permissionMode='plan')
        elif options['permissionMode'] not in {'full', 'full-access', 'danger-full-access'}:
            options['permissionMode'] = 'auto'
    return options


class ChatWork:
    def __init__(self, service):
        self.service, self.bus = service, service.bus
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.thread = None

    def start_monitor(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._monitor, name='main-chat-workers', daemon=True)
                self.thread.start()

    def _monitor(self):
        while not self.closed.wait(15):
            try:
                with self.bus.connect() as db:
                    ids = [json.loads(r[0])['id'] for r in db.execute(
                        "SELECT value FROM state WHERE key LIKE 'chat-work:%' AND (json_extract(value,'$.status') IN ('running','paused','stopping') "
                        # the helpers have ended, one without success: the chat may still have to be asked (team.ask_for_review)
                        "OR json_extract(value,'$.status')='needs_attention' AND (json_extract(value,'$.recipe') IS NOT NULL "
                        "OR json_extract(value,'$.asksMain')=1))")]
                for identity in ids:
                    try:
                        self.follow(identity)
                    except Exception:
                        LOG.exception('Worker plan %s remains under reconciliation', identity)
                desk.resume(self)
            except Exception:
                LOG.exception('Main chat worker observation failed; saved work remains inspectable')

    def load(self, identity):
        row = self.bus.get('chat-work:' + identity)
        if not row:
            raise ValueError('Unknown main-chat work id')
        policy.without_comparison(row)
        from .agent_message_authority import admit_plan
        admit_plan(self.service.broker(), row)
        caller = CALLER.get()
        if caller and row.get('memoryOwner') and getattr(caller.get('memory'), 'owner', None) != row['memoryOwner']:
            raise PermissionError('This work has memory bound to another owner')
        if caller and caller.get('scope') and not caller.get('ownerChannel'):
            parsed = parse_session_id(row['mainChatId'])
            if caller['scope'] not in {row['mainChatId'], parsed[2]}:
                raise PermissionError('This work belongs to another main chat')
        return row

    def save(self, row):
        from . import chat_work_transition as transition
        row['updatedAt'] = time.time()
        row.setdefault('stateRoot', str(self.bus.root))
        with transition.store_lock(self.bus):
            transition.validate_save(self.bus, row)
            if row.get('decisionId'):
                # Never save a plan after board synchronization failed: ownership may be unresolved.
                team.sync(row, {w['id']: planner.contract(w, row['cwd']) for w in row['workers']})
            else:
                from . import chat_work_guard as guard
                path = team.board_path(row)
                with guard.locked(path):
                    guard.require_settled(guard.read(path))
            self.bus.put('chat-work:' + row['id'], row)

    def view(self, row):
        fields = ('id', 'mainChatId', 'goal', 'status', 'message', 'memoryIds', 'memoryNote', 'options',
                  'approach', 'decisionId', 'resources', 'updatedAt', 'memorySummary', 'learned', 'desk', 'recoveryPolicy',
                  'recoveryPolicyDescription')
        board = None
        if row.get('decisionId'):
            try:
                board = team.view({**row, 'stateRoot': row.get('stateRoot') or str(self.bus.root)})
            except Exception:
                LOG.exception('Plan board unreadable')
        folders = row.get('team')
        return {'ok': True, 'schema': 'neyvia.chat-work.v1', **{k: row.get(k) for k in fields},
                **{k: row[k] for k in ('continuationPolicy', 'continuationPolicyDescription') if k in row},
                'options': _options_for_chat(row['options']), 'approach': _card_for_chat(row.get('approach')),
                'outcomeVerified': team.all_accepted(row), 'billingNote': policy.billing_note(row['workers']),
                'handins': row.get('handins', {}), 'handinHistory': row.get('handinHistory', []), 'board': board,
                'maxActive': team.max_active(next((w.get('app') for w in row['workers'] if w.get('app')), 'neyvia')),
                'folders': {'commit': folders['commit'][:10], 'dirty': len(folders.get('dirty') or [])} if folders else None,
                **planner.projection(row)}

    def plan(self, args):
        broker = self.service.broker()
        recovery_policy = policy.plan_recovery_policy(args.get('recoveryPolicy'))
        continuation_policy = policy.plan_continuation_policy(args.get('continuationPolicy'))
        if 'continuationPolicy' in args and continuation_policy is None:
            raise ValueError('A requested continuation policy must be explicit and valid.')
        if continuation_policy is not None and recovery_policy is None:
            raise ValueError('Plan continuation requires the existing recovery policy; this combination is unsupported.')
        args = {**args, 'mainChatId': resolve_chat(args.get('mainChatId'))}
        main = main_summary(broker, args['mainChatId'])
        from .agent_message_authority import admit_plan
        admit_plan(broker, {'mainChatId': main.id}, control=True)
        parsed = parse_session_id(main.id)
        if not parsed or parsed[0] not in {'neyvia', 'claude-code', 'codex'} or not main.cwd:
            raise ValueError('Choose the existing main chat (Neyvia, Claude Code or Codex) with a workspace')
        caller = CALLER.get() or {}
        if caller.get('scope') and not caller.get('ownerChannel') and caller['scope'] not in {main.id, parsed[2]}:
            raise PermissionError('Plan work only for this main chat')
        identity = results.key([main.id, args['requestId']])
        previous = self.bus.get('chat-work:' + identity)
        if previous:
            asked = previous.get('askedWorkers') or [{'role': w['role'], 'task': w['task']} for w in previous['workers']]
            previous_continuation = policy.plan_continuation_policy(previous.get('continuationPolicy'))
            if 'continuationPolicy' in previous and previous_continuation is None:
                raise ValueError('Saved continuation policy is invalid.')
            if (previous['goal'] != args['goal'] or previous['idea'] != args['idea'] or asked != args['workers']
                    or previous.get('recoveryPolicy') != recovery_policy
                    or previous_continuation != continuation_policy):
                raise ValueError('Request id already names different work')
            return self.view(self.load(identity))
        memory_ids, memory_summary, note = [], '', 'Memory scope unavailable; no private memory was exported.'
        context = caller.get('memory')
        if context is not None and caller.get('ownerChannel'):
            # The authenticated host derives the project from the stored main chat, never a model-supplied path.
            context = replace(context, project_path=Path(main.cwd), source_id=parsed[2])
        if context is not None and context.project_path.resolve() == Path(main.cwd).resolve():
            from .memory_recall import recall
            packet = recall(context, {'intent': args['goal'], 'app': 'Neyvia', 'task': 'orchestration'},
                            budget=650, destination='provider', session_id=parsed[2])
            memory_ids = [r['id'] for r in packet['selected']]
            note = packet['reason']
            memory_summary = packet['section']
            if memory_summary:  # the plan shows it to the main chat's agent, so that chat has these memories from now on
                from .cue_memory import CueMemoryStore
                CueMemoryStore(context).record_given([main.id], packet['given'])
        learned = results.advisory(results.relevant, main.cwd, args['goal'], limit=2, default=[])
        memory_ids += [r['id'] for r in learned]
        workers = []
        for i, w in enumerate(args['workers']):
            kind = w.get('kind') or team.default_kind(main.id)
            app, model = team.route(w['role'], kind, self.bus.root)
            workers.append({'id': str(i + 1), 'role': w['role'], 'task': w['task'], 'kind': kind, 'app': app, 'model': model,
                            'status': 'pending', 'summary': '', 'resumes': 0})
        planner.validate(workers, main.cwd)
        if recovery_policy and any(w['app'] != 'neyvia' or planner.contract(w, main.cwd)['readOnly'] for w in workers):
            raise ValueError('Plan recovery is limited to Native writable workers; create a separate plan for other workers.')
        if recovery_policy and caller.get('permissionMode', 'read-only') == 'read-only':
            raise ValueError('Plan recovery requires the original writable permission mode.')
        shaped = None
        try:  # earlier plans in this project, kept ones first; can only grow a matching worker's own files
            shaped = team.apply(args['goal'], workers, main.cwd)
            if shaped and shaped.get('applied'):
                planner.validate(workers, main.cwd)
        except ValueError:
            for i, w in enumerate(args['workers']):
                workers[i]['task'] = w['task']  # a lesson that would break ownership is dropped, never forced
            shaped = {**(shaped or {}), 'applied': [], 'line': ''}
        from .connected_sessions.live_limits import service_for as live_limits_for
        from .better_options import planner_held
        proposal = policy.options(args['idea'], args['goal'], Path(main.cwd), active=team.active_jobs(broker, {'mainChatId': main.id}),
                                  limits=live_limits_for(self.bus.root).snapshot(), held=planner_held(self.bus.root, {'session_id': main.id}))
        from .native_spawn_contracts import parent_turn_id
        row = {'id': identity, 'mainChatId': main.id, 'cwd': main.cwd, 'goal': args['goal'], 'idea': args['idea'],
               'status': 'planned', 'requestId': args['requestId'], 'options': proposal, 'stateRoot': str(self.bus.root),
               'askedWorkers': args['workers'], 'integrationVersion': 1,
               'learned': {k: shaped[k] for k in ('line', 'applied', 'from', 'models') if k in shaped} if shaped and shaped.get('line') else None,
               'workers': workers, 'memoryIds': memory_ids[:8], 'memoryNote': note, 'memorySummary': memory_summary,
               'memoryOwner': getattr(context, 'owner', None), 'permissionMode': caller.get('permissionMode', 'read-only'),
               **({'lent': lent} if (lent := _lent_access(broker, main.id)) else {}),
               'message': policy.plan_message(proposal, workers),
               'sourceTurnId': parent_turn_id(broker, main.id), 'createdAt': time.time()}
        if recovery_policy:
            row['recoveryPolicy'] = recovery_policy
            row['recoveryPolicyDescription'] = policy.PLAN_RECOVERY_DESCRIPTION
        if continuation_policy is not None:
            row['continuationPolicy'] = continuation_policy
            row['continuationPolicyDescription'] = policy.PLAN_CONTINUATION_DESCRIPTION
        if args.get('recipe'):
            row['recipe'] = str(args['recipe'])  # the person ran a kept recipe here (nightshift_recipes.rerun)
        with self.lock:
            if self.bus.get('chat-work:' + identity):  # the same call came twice while the approaches were compared
                return self.plan(args)  # answers with that plan, or says that the id already names other work
            if proposal['status'] == 'ready':
                self.offer(row)
            self.save(row)
        if row.get('recipe'):
            planner.place_card(self.bus, broker, row)
        else:
            planner.place_unseen(self.bus, broker, row)
        return self.view(row)

    def offer(self, row):
        packet = row['options']['packet']
        if packet['recommendation'] == 'original':
            return
        from .better_options import finish
        (Path(row['cwd']) / '.agent_control/options').mkdir(parents=True, exist_ok=True)
        finish('```neyvia-options\n' + json.dumps(packet) + '\n```',
               {'id': packet['id'], 'sessionId': parse_session_id(row['mainChatId'])[2], 'proposal': True}, root=row['cwd'])
        self.notice(row, 'A better way may be available: ' + packet['reason'], options=packet)

    def control(self, args):
        from .agent_message_authority import admit_plan
        admit_plan(self.service.broker(), self.load(args['workId']), control=True)
        if args.get('action') in {'prepare', 'accept', 'resolve'}:
            team.require_handins(self.load(args['workId']))
        if self.load(args['workId']).get('recoveryPolicy') and args.get('action') not in {'prepare', 'accept', 'reject', 'resolve'}:
            result = self._recovery_control(args)
        else:
            result = self._control_legacy(args)
        team.reconcile_handins(self, args['workId'])
        team.ask_for_review(self, args['workId'])
        return {**result, **self.view(self.load(args['workId']))}

    def _control_legacy(self, args, *, _defer_follow=False):
        with self.lock:
            row = self.load(args['workId'])
            caller = CALLER.get()
            action = args.get('action', 'start')
            if action in {'start', 'resume'} and not row.get('decisionId'):
                saved_continuation = policy.plan_continuation_policy(row.get('continuationPolicy'))
                if 'continuationPolicy' in row and saved_continuation is None:
                    raise ValueError('Saved continuation policy is invalid.')
                if saved_continuation is not None and policy.plan_recovery_policy(row.get('recoveryPolicy')) is None:
                    raise ValueError('Plan continuation requires the existing recovery policy; this combination is unsupported.')
                expected_continuation = policy.plan_continuation_policy(args.get('expectedContinuationPolicy'))
                if (expected_continuation != saved_continuation
                        or (saved_continuation is not None and 'expectedContinuationPolicy' not in args)):
                    raise ValueError('Displayed continuation policy changed or was not confirmed; inspect the plan before approval.')
                expected = args.get('expectedRecoveryPolicy')
                if expected != row.get('recoveryPolicy') or (expected is not None and
                        (not isinstance(expected, dict) or type(expected.get('maxAttempts')) is not int)):
                    raise ValueError('Displayed recovery policy changed or was not confirmed; inspect the plan before approval.')
            if row.get('recoveryApproval') and action in {'revise', 'add', 'rescope', 'retry', 'message'}:
                raise ValueError('Approved recovery scope is frozen; create a separate plan for changes or further turns.')
            if any(w.get('adopted') for w in row['workers']):
                if action in {'pause', 'stop'}:
                    row.update(status='paused' if action == 'pause' else 'stopped',
                               message='Plan ' + ('paused' if action == 'pause' else 'stopped') + '; adopted sessions were not controlled.')
                    self.save(row)
                    return self.view(row)
                raise PermissionError('Adopted sessions are observational; plan controls and reassignment are disabled')
            levels = {'read-only': 0, 'workspace': 1, 'full-access': 2}
            if action not in {'pause', 'stop', 'stop_worker'} and caller and levels.get(caller.get('permissionMode'), 0) < levels[row['permissionMode']]:
                raise PermissionError('This work needs its original caller permission mode; inspect or stop it before changing authority')
            if action == 'rescope':
                worker = next((w for w in row['workers'] if w['id'] == args.get('workerId')), None)
                if worker and (worker.get('sessionId') or worker.get('runId')) and str(args.get('text') or '').strip():
                    before = planner.contract(worker, row['cwd'])
                    after = planner.contract({**worker, 'task': args['text']}, row['cwd'])
                    if any(path not in after['files'] for path in before['files']):
                        raise ValueError('Cannot remove an existing writer\'s scope without explicit verified relinquishment; a run status alone does not release it.')
            handled = planner.control(self, row, args)
            if handled is None and action in {'prepare', 'accept', 'reject', 'resolve'}:
                handled = desk.control(self, row, args)
            if handled is not None:
                return handled
            if action in {'pause', 'stop'}:
                if action == 'stop' and not any(w.get('runId') for w in row['workers']):
                    for worker in row['workers']:
                        worker.update(status='cancelled', summary='Stopped before launch. No worker started.')
                    row.update(status='stopped', message='Plan stopped before launch. No workers started; the plan is preserved.')
                    self.save(row)
                    return self.view(row)
                row['status'] = 'paused' if action == 'pause' else 'stopping'
                self.save(row)  # persist cancellation before interrupting owned workers
                if action == 'stop':
                    for worker in row['workers']:
                        planner.control(self, row, {'action': 'stop_worker', 'workerId': worker['id']})
                self.start_monitor()
                return self._follow_legacy(row['id'])
            planner.validate(row['workers'], row['cwd'])
            if row['status'] in {'completed', 'stopped'}:
                return self.view(row)
            if action == 'refresh' and row.get('decisionId'):
                raise ValueError('This plan is already approved. Inspect or resume its existing workers instead.')
            if row['options']['status'] != 'ready' and action in {'resume', 'refresh'}:
                from .connected_sessions.live_limits import service_for as live_limits_for
                from .better_options import planner_held
                row['options'] = policy.options(row['idea'], row['goal'], Path(row['cwd']), active=team.active_jobs(self.service.broker(), row),
                                                limits=live_limits_for(self.bus.root).snapshot(),
                                                held=planner_held(self.bus.root, {'session_id': row['mainChatId']}))
                row['message'] = policy.plan_message(row['options'], row['workers'])
                if not row.get('decisionId'):
                    row['status'] = 'planned'  # proposal saved; options may still be waiting
                if row['options']['status'] == 'ready':
                    self.offer(row)
                self.save(row)
            if action == 'refresh':
                return self.view(row)  # rechecking never constitutes owner approval
            if row.get('recoveryPolicy') and not row.get('decisionId') and not _defer_follow:
                raise ValueError('Recovery approval requires the fenced lifecycle path. No workers started.')
            if row['options']['status'] != 'ready':
                return self.view(row)
            if action == 'retry':
                for worker in row['workers']:
                    if worker['status'] != 'failed' or worker.get('retries', 0) >= 1:
                        continue
                    results.advisory(results.observe, row['cwd'], row['decisionId'], 'failed',
                                    {'workerId': worker['id'], 'runId': worker['runId'], 'summary': worker['summary'], 'retryRequested': True})
                    worker.setdefault('previousRuns', []).append(worker['runId'])
                    worker.update(status='pending', runId=None, sessionId=None, retries=worker.get('retries', 0) + 1)
                self.save(row)
            packet = row['options']['packet']
            from .better_options import _path
            path = _path(row['cwd'], packet['id'])
            recorded = json.loads(path.read_text(encoding='utf-8')).get('choice') if path.is_file() else None
            if recorded in {'combine', 'dismiss'}:
                row.update(status='blocked', message='Your card choice needs a revised plan before dispatch: ' + recorded)
                self.save(row)
                return self.view(row)
            if recorded and args.get('choice') and recorded != args['choice']:
                raise ValueError('Dispatch must respect the choice recorded on your Better way card')
            choice = recorded or args.get('choice') or row.get('choice') or packet['recommendation']
            if row.get('choice') and choice != row['choice']:
                raise ValueError('Work already dispatched with another approach')
            row['choice'] = choice
            if not row.get('decisionId'):
                row['asksMain'] = True  # a plan approved by an earlier version, without this, wakes nobody (team.ask_for_review)
            row['approach'] = packet['original'] if choice == 'original' else next(a for a in packet['alternatives'] if a['id'] == choice)
            row['decisionId'] = results.advisory(results.decide, row['cwd'], default=row['id'], loop='main-chat', question=row['goal'],
                options=[packet['original'], *packet['alternatives']], chosen=row['approach'],
                source={'mainChatId': row['mainChatId'], 'workId': row['id']}, decision_id=row['id'])
            if row.get('recoveryPolicy') and _defer_follow:
                from .chat_work_recovery import approval_payload
                row['recoveryApproval'] = approval_payload(row)
            if 'team' not in row:
                row['team'] = team.begin(row)  # one commit every worker folder starts from; None = shared folder
            for worker in row['workers']:
                if worker['status'] == 'interrupted':  # the person starts the plan again: a helper that was cut off goes on
                    worker.update(status='needs_attention' if worker.get('runId') else 'pending', askedRun=worker.get('runId'), restarts=0)
                    worker.pop('triedSince', None)
                    if worker.get('runId'):
                        worker.pop('cutOffRun', None)
            row['status'] = 'running'
            self.save(row)
            from .neyvia_notify import notifier
            notifier(self.bus.root).resolve(request_id='options:' + packet['id'])
        if _defer_follow:
            return self.view(row)
        self.start_monitor()
        return self.follow(row['id'])

    def notice(self, row, text, *, options=None, owner_run=None, owner_result=None):
        from .neyvia_conversations import NeyviaConversationStore
        parsed = parse_session_id(row['mainChatId'])
        if parsed[0] == 'neyvia':
            store = NeyviaConversationStore(self.bus.root)
            store.append_turn(parsed[2], role='assistant', content=text, source='worker-summary',
                              metadata={'chatWorkId': row['id'], 'runtimeResult': {'options': options} if options else {}},
                              turn_id='chat-work-' + results.key([row['id'], text]), idempotent=True)
        elif parsed[0] == 'claude-code':
            # A Claude Code parent hears it as a Neyvia note at its next step; the plan card shows it at once either way.
            try:
                from .claude_code_host import queue_message
                queue_message(parsed[2], text, sender='Neyvia plan')
            except Exception:
                LOG.exception('Plan notice not queued for the Claude Code parent')
        from .fading_memory import ledger_for
        from .main_chat import notes_of
        digest = results.key(text)
        known = row.setdefault('notificationIds', [])
        if digest not in known:
            ledger = notes_of(self.bus.root, ledger_for(self.bus.root, 'chat:' + parsed[2]))
            index = ledger.note('Work ' + row['id'][:8] + ': ' + _clip(text, 220), clip_text=True, chat={'session_id': row['mainChatId']})
            reference = 'ledger:chat:' + parsed[2] + '#' + str(index)
            row['memoryIds'] = (row.get('memoryIds', []) + [reference])[-8:]
            row['notificationIds'] = (known + [digest])[-24:]
            self.save(row)
        try:
            broker = self.service.broker()
            page = broker.read(row['mainChatId'], limit=10)
            for item in page.get('items', [])[-3:]:
                broker._publish({'type': 'item.added', 'sessionId': row['mainChatId'], 'item': item})
        except Exception:
            LOG.exception('Worker summary is saved; live projection will recover on the next chat read')
        if owner_run and owner_result:
            try:
                from .neyvia_notify import raise_attention, route
                title = 'Main chat'
                if parsed[0] == 'neyvia':
                    title = (NeyviaConversationStore(self.bus.root).get_conversation(parsed[2], include_semantic=False) or {}).get('title') or title
                # Share the broker result's reference so a handback and its run raise one notice.
                raise_attention(self.bus.root, 'job', 'job:run:' + owner_run, owner_result[0], title,
                                owner_result[1], route('job', chatSessionId=row['mainChatId']), phase='run-result')
            except Exception:
                LOG.exception('Could not raise the saved worker handback for the owner')

    def follow(self, identity):
        if self.load(identity).get('recoveryPolicy'):
            result = self._recovery_follow(identity)
        else:
            result = self._follow_legacy(identity)
        team.reconcile_handins(self, identity)
        team.ask_for_review(self, identity)
        return self.view(self.load(identity))

    def _follow_legacy(self, identity):
        with self.lock:
            row = self.load(identity)
            if row['status'] not in {'running', 'paused', 'stopping'}:
                return self.view(row)
            broker = self.service.broker()
            for worker in row['workers']:
                previous_status = worker['status']
                try:
                    self.observe(row, worker, broker, allow_start=row['status'] == 'running')
                except Exception as exc:
                    worker['status'] = 'needs_attention'
                    worker['summary'] = 'Worker control failed (' + type(exc).__name__ + '); inspect its saved run before retrying.'
                    row['message'] = worker['summary']
                    self.save(row)
                if worker['status'] == 'resume_pending' and worker.get('cutOffRun'):
                    if worker['status'] != previous_status:  # it goes on by itself: a line in the chat, no call for the person
                        self.save(row)
                        self.notice(row, 'Worker ' + worker['id'] + ': ' + worker['recoveryReason'] + ' It goes on as soon as there is room.')
                elif worker['status'] != previous_status and worker['status'] in {'needs_attention', 'failed', 'cancelled', 'interrupted', 'waiting_approval', 'waiting_input', 'resume_pending'}:
                    self.save(row)
                    results.advisory(results.observe, row['cwd'], row['decisionId'], 'failed' if worker['status'] == 'failed' else 'blocked',
                                    {'workerId': worker['id'], 'runId': worker.get('runId'), 'state': worker['status'], 'summary': worker['summary'],
                                     'model': worker.get('model'), 'role': worker.get('role'), 'task': str(worker.get('task') or '')[:300]})
                    self.notice(row, 'Worker ' + worker['id'] + ' needs attention: ' + (
                        worker.get('recoveryReason', 'No output watchdog interruption.') + ' Recovery is waiting for a slot and fresh usage.'
                        if worker['status'] == 'resume_pending' else worker['summary']),
                        owner_run=worker.get('runId'), owner_result=(
                            'failed' if worker['status'] == 'failed' else 'needs_you', worker['summary']))
            done = all(w['status'] == 'completed' for w in row['workers'])
            if done and team.all_accepted(row):
                row.update(status='completed', message='All workers reported. Their summaries are observations; verify the actual changes before calling the task proven.')
                results.advisory(results.observe, row['cwd'], row['decisionId'], 'completed', {'workers': [
                    {'sessionId': w.get('sessionId'), 'summary': w['summary'], 'verified': False} for w in row['workers']],
                    'shape': team.shape(row)})
            elif done:
                row['message'] = row.get('reviewHeld') or 'All workers handed in. Main-chat review is required before acceptance.'
            else:
                planner.settle(row)
            if team.all_accepted(row) and desk.wanted(row) and not row.get('desk'):
                desk.start(self, row)  # merge desk: the workers' folders become one change to accept
            self.save(row)
            return self.view(row)

    @staticmethod
    def _recovery_scope(row, worker):
        dispatch = worker['recoveryDispatch']
        return {'workId': row['id'], 'workerId': worker['id'], 'decisionId': row['decisionId'],
                'dispatchRequestId': dispatch['requestId'], 'scopeDigest': dispatch['scopeDigest']}

    @staticmethod
    def _pause_hold_scope(row, worker):
        # Bind a reversible hold to the same frozen approval and plan identity.
        from .chat_work_recovery import _digest, validate_approval
        approval = validate_approval(row)
        return _digest(approval, {'workId': row['id'], 'workerId': worker['id'],
                                  'mainChatId': row['mainChatId'], 'cwd': row['cwd']})

    @staticmethod
    def _never_dispatched(worker):
        # A saved intent is authoritative even if no provider run can be found.
        return ('recoveryDispatch' not in worker
                and all(worker.get(key) is None for key in
                        ('runId', 'sessionId', 'effectiveRunId', 'recoveryRunId',
                         'startedAt', 'previousRuns'))
                and not worker.get('adopted'))

    def _recovery_control(self, args):
        from .chat_work_recovery import plan_control_fence, validate_approval
        identity, action = args['workId'], args.get('action', 'start')
        targets = []
        broker = self.service.broker()
        with plan_control_fence(self.bus.root, identity), self.lock:
            row = self.load(identity)
            caller = CALLER.get()
            levels = {'read-only': 0, 'workspace': 1, 'full-access': 2}
            if action not in {'pause', 'stop', 'stop_worker'} and caller and levels.get(caller.get('permissionMode'), 0) < levels.get(row['permissionMode'], 0):
                raise PermissionError('This work needs its original caller permission mode; inspect or stop before changing authority')
            if action in {'pause', 'stop', 'stop_worker'}:
                selected = row['workers'] if action != 'stop_worker' else [w for w in row['workers'] if w['id'] == args.get('workerId')]
                if not selected:
                    raise ValueError('Choose a worker in this plan.')
                if action == 'pause' and row['status'] in {'stopping', 'stopped'}:
                    raise ValueError('A stopped plan cannot be paused or resumed; create a new plan.')
                was_running = row['status'] == 'running'
                row.pop('resumeIntent', None)
                from .chat_work_recovery import record_owner_pause_locked, invalidate_owner_pause_locked
                if action == 'pause' and was_running:
                    actual_targets = []
                    for worker in selected:
                        if worker.get('recoveryDispatch') and worker.get('status') != 'completed':
                            scope = self._recovery_scope(row, worker)
                            _, records = broker._plan_runs_locked(worker['recoveryDispatch']['requestId'], scope)
                            actual_targets.append((worker, records))
                    # This closes original authority before the row-save and
                    # slow provider interrupt. A crash cannot reopen producers.
                    record_owner_pause_locked(self.bus.root, row, args, actual_targets)
                elif action in {'stop', 'stop_worker'}:
                    invalidate_owner_pause_locked(self.bus.root, row, action, args.get('workerId'))
                if action != 'stop_worker':
                    row['status'] = 'paused' if action == 'pause' else 'stopping'
                for worker in selected:
                    if worker.get('status') == 'completed':
                        continue
                    if action != 'pause':
                        # An explicit Stop always wins over an earlier Pause.
                        worker.pop('pauseOnlyHold', None)
                    elif (was_running and row.get('recoveryApproval')
                          and worker.get('status') == 'pending'
                          and 'stopRequested' not in worker and 'pauseOnlyHold' not in worker
                          and self._never_dispatched(worker)):
                        worker['pauseOnlyHold'] = self._pause_hold_scope(row, worker)
                    worker['stopRequested'] = True
                    worker['status'] = 'stopping' if worker.get('recoveryDispatch') else 'cancelled'
                self.save(row)  # lifecycle linearization point; no later child admission is allowed
                for worker in selected:
                    if worker.get('recoveryDispatch') and worker.get('stopRequested'):
                        scope = self._recovery_scope(row, worker)
                        broker.cancel_plan_recovery_locked(worker['recoveryDispatch']['requestId'], scope)
                        targets.append((worker['recoveryDispatch']['requestId'], scope))
                if action == 'stop' and not targets:
                    row.update(status='stopped', message='Stopped before any worker was admitted.')
                    self.save(row)
            elif row.get('recoveryApproval'):
                validate_approval(row)
                if action not in {'start', 'resume'}:
                    raise ValueError('Approved recovery scope is frozen; inspect, pause or stop it, or create a separate plan.')
                if row['status'] == 'paused':
                    if any(w.get('recoveryDispatch') and w.get('stopRequested') for w in row['workers']):
                        from .chat_work_recovery import resume_paused_locked
                        resume_paused_locked(self.bus.root, broker, row, args)
                    for worker in row['workers']:
                        hold = worker.get('pauseOnlyHold')
                        if (isinstance(hold, str) and worker.get('stopRequested') is True
                                and worker.get('status') == 'cancelled'
                                and self._never_dispatched(worker)
                                and hold == self._pause_hold_scope(row, worker)):
                            worker.pop('pauseOnlyHold')
                            worker.pop('stopRequested')
                            worker['status'] = 'pending'
                    row['status'] = 'running'
                    self.save(row)
            else:
                # The existing approval/options/capacity path records the real decision; no synthetic approval.
                self._control_legacy(args, _defer_follow=True)
        # Provider control can take seconds. The saved lifecycle and revoked bindings already fence effects.
        for original, scope in targets:
            try:
                result = broker.stop_plan_recovery(original, scope)
                if action == 'pause':
                    from .chat_work_recovery import record_pause_cancellation_locked
                    with plan_control_fence(self.bus.root, identity), self.lock:
                        record_pause_cancellation_locked(self.bus.root, self.load(identity), original, result)
                if not result['confirmed']:
                    LOG.warning('Plan worker stop is not yet confirmed: %s', original)
            except Exception:
                LOG.exception('Plan cancellation persisted, but provider stop is unconfirmed: %s', original)
        self.start_monitor()
        return self._recovery_follow(identity)

    def _recovery_follow(self, identity):
        from .chat_work_recovery import plan_control_fence, validate_approval, dispatch_record, scope_for_dispatch
        from .connected_sessions.live_limits import service_for
        from .connected_sessions.authors import automation
        broker, dispatch_job, cancel_jobs = self.service.broker(), None, []
        successor_jobs = []
        with plan_control_fence(self.bus.root, identity), self.lock:
            row = self.load(identity)
            if not row.get('decisionId'):
                return self.view(row)
            validate_approval(row)
            from .chat_work_recovery import _read_pause
            saved_pause = _read_pause(self.bus.root, identity)
            update_resume = (saved_pause and saved_pause['phase'] == 'pause_requested'
                and saved_pause['ownerEvent'].get('kind') == 'app-update'
                and saved_pause['ownerEvent'].get('producerPid') != os.getpid())
            if row['status'] == 'paused' and (row.get('resumeIntent') or update_resume):
                from .chat_work_recovery import resume_paused_locked
                try:
                    resume_paused_locked(self.bus.root, broker, row)
                except ValueError as exc:
                    row['message'] = str(exc)[:700]
                self.save(row)
            if row['status'] == 'running':
                from .chat_work_recovery import pending_owner_pause_locked
                intent = pending_owner_pause_locked(self.bus.root, row)
                if intent is not None and intent['phase'] != 'resumed':
                    # The private intent is durable BEFORE row.save. Honour it
                    # after an interrupted save without creating any new turn.
                    stopping = intent['phase'] == 'stopped'
                    for worker in row['workers']:
                        if stopping:
                            worker.pop('pauseOnlyHold', None)
                        elif (worker.get('status') == 'pending'
                              and 'stopRequested' not in worker and 'pauseOnlyHold' not in worker
                              and self._never_dispatched(worker)):
                            worker['pauseOnlyHold'] = self._pause_hold_scope(row, worker)
                        worker['stopRequested'] = True
                        worker['status'] = 'stopping' if worker.get('recoveryDispatch') else 'cancelled'
                    row.update(status='stopping' if stopping else 'paused',
                               message='Honouring the saved owner control; cancellation and host drain remain under observation.')
                    self.save(row)
                    for worker in row['workers']:
                        if worker.get('recoveryDispatch'):
                            scope = self._recovery_scope(row, worker)
                            broker.cancel_plan_recovery_locked(worker['recoveryDispatch']['requestId'], scope)
                            cancel_jobs.append((worker['recoveryDispatch']['requestId'], scope))
            for worker in row['workers']:
                dispatch = worker.get('recoveryDispatch')
                if not dispatch:
                    continue
                scope = self._recovery_scope(row, worker)
                linked = broker.resolve_plan_recovery_locked(dispatch['requestId'], scope)
                run = linked['effective']
                if run is None:
                    continue  # saved intent before admission: reconcile it below using its SAME request
                worker.update(runId=dispatch['requestId'], sessionId=run.get('sessionId'), effectiveRunId=run['runId'],
                              recoveryRunId=linked['recoveryRunId'])
                if row['status'] == 'running' and not worker.get('stopRequested') and any(
                        c['workerId'] == worker['id'] and broker.store.run_binding(c['runId']) is None
                        for c in row.get('continuations', [])):
                    worker['status'] = 'dispatch_pending'
                    continue  # A reserved successor owns the next admission, not its terminal predecessor.
                previous = worker['status']
                if worker.get('stopRequested'):
                    from .agent_host_requests import lineage_status
                    # resolve_plan_recovery_locked has validated the immutable
                    # original and exact child link under this same plan fence.
                    # Never treat the effective child's exit/drain as the end of
                    # an original handler that outlived its provider process.
                    _, all_records = broker._plan_runs_locked(dispatch['requestId'], scope)
                    lineage = {item['runId']: item for item in all_records}
                    provider_pending = any(item['state'] in {'queued', 'running', 'waiting_input', 'waiting_approval'}
                                           for item in lineage.values())
                    if provider_pending and not any(original == dispatch['requestId'] for original, _ in cancel_jobs):
                        # Retry a lost or unconfirmed interrupt after the saved Stop/Pause.
                        # Provider control happens only after leaving the plan fence.
                        cancel_jobs.append((dispatch['requestId'], scope))
                    try:
                        host_requests = lineage_status(self.bus.root, list(lineage))
                        host_pending = host_requests['handlersDrained'] is not True
                        worker['hostRequests'] = host_requests
                    except (OSError, ValueError):
                        host_pending = True
                        worker['hostRequests'] = {'tracked': None, 'handlersDrained': None,
                                                  'message': 'Host request state unavailable; stopping is unconfirmed.'}
                    pending = provider_pending or host_pending
                    worker['status'] = 'stopping' if pending else 'cancelled'
                    worker['summary'] = ('Waiting for already-admitted host tool requests to return; do not replay them.'
                                         if host_pending else 'Cancellation is pending in the provider.' if pending else
                                         'Stopped from the parent plan; existing work is preserved.')
                elif (run['state'] in {'failed', 'interrupted'} and row['status'] == 'running'
                      and ((broker.store.run_binding(run['runId']) or {}).get('runtimeRecovery') or {}).get('stage') != 'initialize') and not any(
                        c['workerId'] == worker['id'] and c['pauseGeneration'] is None for c in row.get('continuations', [])):
                    from .chat_work_quiescence import inspect_run
                    from .chat_work_recovery import reserve_continuation_locked
                    actual = broker.store.run_binding(run['runId'])
                    evidence = inspect_run(self.bus.root, broker, actual)
                    if evidence['eligible'] and not actual.get('stopSource'):
                        reserve_continuation_locked(self.bus.root, row, worker, actual, evidence)
                        worker.update(status='dispatch_pending', summary='Transferring the same task, evidence and finite authority to its recovery worker.')
                    else:
                        worker.setdefault('recoveryWaitingSince', time.time())
                        waiting = time.time() - worker['recoveryWaitingSince'] < 90 and not actual.get('stopSource')
                        worker.update(status='recovery_pending' if waiting else 'needs_attention',
                            summary='Recovery awaits reconciliation: ' + ', '.join(evidence['reasons']))
                elif run['state'] == 'completed':
                    worker.update(status='completed', summary='Worker finished. Inspect its chat and verify the actual result; completion is not proof.')
                    if previous != 'completed':
                        results.advisory(results.observe, row['cwd'], row['decisionId'], 'completed',
                                        {'workerId': worker['id'], 'runId': run['runId'], 'originalRunId': dispatch['requestId'], 'verified': False})
                elif not linked['recoveryRunId'] and run['state'] in {'failed', 'interrupted'}:
                    original = broker.store.run_binding(dispatch['requestId']) or {}
                    evidence = original.get('runtimeRecovery') or {}
                    eligible = (evidence.get('stage') == 'initialize' and not original.get('stopSource')
                                and not original.get('pendingRequest') and not original.get('recoveryUnsafeWait')
                                and not original.get('recoveryAttempts'))
                    if eligible:
                        worker.setdefault('recoveryWaitingSince', time.time())
                        worker['status'] = 'recovery_pending' if time.time() - worker['recoveryWaitingSince'] < 90 else 'needs_attention'
                        worker['summary'] = 'Waiting for the broker to verify and admit the one permitted recovery.' if worker['status'] == 'recovery_pending' else 'Recovery was not admitted within90seconds; inspect the saved admission refusal.'
                    else:
                        worker.update(status=run['state'], summary=_clip(run.get('error')) or 'Worker ended; no safe automatic recovery was admitted.')
                else:
                    worker.update(status=run['state'], summary=_clip(run.get('error')))
            if row['status'] == 'stopping' and all(w['status'] in {'completed', 'failed', 'cancelled', 'interrupted'} for w in row['workers']):
                row.update(status='stopped', message='Owned worker turns have ended. Their chats and changes are preserved.')
            elif row['status'] == 'running' and team.all_accepted(row):
                row.update(status='completed', message='All workers finished; verify their actual changes before acceptance.')
            elif row['status'] == 'running':
                planner.settle(row)
            self.save(row)
            if row['status'] == 'running':
                from .chat_work_recovery import pending_successor_locked
                successor = pending_successor_locked(self.bus.root, broker, row)
                if successor:
                    successor_jobs.append(successor)
                # At most one new admission per observation; the normal monitor admits other independent workers.
                for worker in row['workers']:
                    if successor_jobs:
                        break
                    if worker.get('stopRequested') or worker['status'] not in {'pending', 'dispatch_pending'} or not team.ready(row, worker):
                        continue
                    active = team.active_jobs(broker, row)
                    resources = policy.admission(service_for(self.bus.root).snapshot(), policy.limits_app(worker, self.bus.root, broker),
                                                 active, cap=team.max_active(worker['app']))
                    row.update(resources=resources, message=resources['message'])
                    if not resources['allowed']:
                        self.save(row)
                        break
                    if not worker.get('recoveryDispatch'):
                        if mode_of(self.bus.root, row) != row['permissionMode']:
                            row['message'] = DANGER_OVER
                            self.save(row)
                            break
                        options = {'model': worker['model'], 'effort': 'medium', 'permissionMode': row['permissionMode'],
                                   'parentSessionId': row['mainChatId'], 'recoveryPolicy': {'maxAttempts': 1}, 'attempts': 1, 'routing': 'off'}
                        cwd = team.folder(row, worker, False)
                        brief = policy.worker_brief(row, worker, resume=False) + planner.worker_guidance(row, worker)
                        request = 'chat-work-' + row['id'] + '-' + worker['id']
                        worker['recoveryDispatch'] = dispatch_record(row, worker, request, cwd, brief, options)
                        worker.update(runId=request, status='dispatch_pending', startedAt=time.time())
                    dispatch = worker['recoveryDispatch']
                    # A reconciled intent also has a fresh capacity reading. Save that exact row
                    # before the helper compares it with authoritative storage.
                    self.save(row)
                    scope = scope_for_dispatch(self.bus.root, row, worker, dispatch['requestId'], dispatch['options'])
                    dispatch_job = (worker['id'], dict(dispatch), scope)
                    break
            view = self.view(row)
        for original, scope in cancel_jobs:
            try:
                broker.stop_plan_recovery(original, scope)
            except Exception:
                LOG.exception('Saved owner control remains closed; provider cancellation is unconfirmed: %s', original)
        for claim_id in successor_jobs:
            from .chat_work_recovery import dispatch_successor
            try:
                dispatch_successor(broker, identity, claim_id)
            except Exception:
                LOG.exception('Continuation intent is preserved for reconciliation: %s', claim_id)
        if dispatch_job is None:
            return view
        worker_id, dispatch, scope = dispatch_job
        try:
            started = broker.new('neyvia', dispatch['cwd'], dispatch['taskText'], dispatch['requestId'], dispatch['options'],
                                 sender=automation('chat-work', identity + ':' + worker_id), plan_recovery_scope=scope)
            failure = None
        except Exception as exc:
            # Admission may have succeeded before a local read failed. Preserve and reconcile this SAME intent.
            started = broker.store.run_binding(dispatch['requestId'])
            failure = type(exc).__name__
        with plan_control_fence(self.bus.root, identity), self.lock:
            row = self.load(identity)
            worker = next(w for w in row['workers'] if w['id'] == worker_id)
            if worker.get('recoveryDispatch') != dispatch:
                raise ValueError('Saved dispatch changed; do not overwrite the plan.')
            if started:
                worker.update(runId=dispatch['requestId'], sessionId=started.get('sessionId'))
                if not worker.get('stopRequested'):
                    worker['status'] = started['state']
            elif row['status'] == 'running':
                worker.update(status='needs_attention', summary='Dispatch was not admitted (' + str(failure) + '); the saved intent is preserved.')
            self.save(row)
            return self.view(row)

    def observe(self, row, worker, broker, *, allow_start=True):
        if worker.get('adopted'):
            return  # never steer, resend, retry, stop or run the watchdog for an adopted session
        if planner.observe_stop(worker, broker):
            return
        if worker['status'] == 'cancelled' or (not worker.get('runId') and not team.ready(row, worker)):
            return
        if worker.get('runId'):
            run = broker.get_run(worker['runId'])
            if run.get('sessionId'):
                worker['sessionId'] = run['sessionId']
            state = run['state']
            if state == 'completed' and worker['status'] != 'completed':
                page = broker.read(worker['sessionId'], limit=12)
                worker.update(status='completed', summary=_handback(page) or 'Worker finished without a text handback. Inspect its chat.')
                # How it went, for the planner's next similar plan (idea 10): time, reported tokens and the model it ran on.
                worker.update(seconds=round(time.time() - worker['startedAt']) if worker.get('startedAt') else None,
                              tokens=(run.get('usage') or {}).get('totalTokens'))
                results.advisory(results.observe, row['cwd'], row['decisionId'], 'completed', {'workerId': worker['id'], 'runId': run['runId'], 'summary': worker['summary'], 'verified': False,
                                                                             'model': worker.get('model'), 'seconds': worker['seconds'], 'tokens': worker['tokens']})
                self.save(row)
                from .neyvia_notify import quiet_result
                owner_result = quiet_result(worker['summary'])
                self.notice(row, 'Worker ' + worker['id'] + ' reports: ' + worker['summary'],
                            owner_run=worker.get('runId'), owner_result=(owner_result[0], worker['summary']) if owner_result else None)
                return
            if state == 'interrupted' and 'No output for ' in str(run.get('error', '')):
                if worker['resumes'] >= 1:
                    worker.update(status='needs_attention', summary='This worker stalled again after one recovery. Inspect its chat before another attempt.')
                    return
                worker['recoveryReason'] = _clip(run.get('error'))
                worker['status'] = 'resume_pending'
                if worker.get('sessionId'):
                    page = broker.read(worker['sessionId'], limit=8)
                    worker['summary'] = _handback(page) or worker['summary']
            elif state == 'interrupted' and (after := self._after_cut_off(row, worker, broker)):
                if after == 'wait':
                    return
            elif (state == 'failed' and worker['app'] == 'claude-code' and 'trust prompt' in str(run.get('error', ''))
                  and not worker.get('trustRelaunched')):
                # Any Claude Code on this PC writes back the config it read, which can erase this folder's trust mark
                # between Neyvia's write and the launch (2 Nov, twice). The worker never started: mark the folder again
                # and launch it once more, under a new request id.
                worker.update(trustRelaunched=True, status='pending', runId=None, sessionId=None, summary='')
                team.folder(row, worker, planner.contract(worker, row['cwd'])['readOnly'])
                self.save(row)
                return
            elif state in {'failed', 'cancelled', 'interrupted', 'waiting_approval', 'waiting_input'}:
                worker.update(status=state, summary=_clip(run.get('error')) or 'Worker needs attention in its own chat.')
                return
            else:
                worker['status'] = state
                limit = float(team.switch('NEYVIA_CHAT_WORK_WORKER_MINUTES', '45') or 45)
                if state in {'queued', 'running'} and limit > 0 and worker.get('startedAt') and time.time() - worker['startedAt'] > limit * 60:
                    # A wall-clock cap per worker turn: a runaway worker is stopped, its chat and work are kept.
                    worker.update(stopRequested=True, status='stopping', summary='Stopped after ' + str(int(limit)) +
                                  ' minutes (the per-worker time limit). Its chat and changes are kept.')
                    broker.stop(worker['runId'])
                return
        if not allow_start or worker['status'] not in {'pending', 'resume_pending'}:
            return
        from .connected_sessions.live_limits import service_for
        active = team.active_jobs(broker, row)
        resources = policy.admission(service_for(self.bus.root).snapshot(), policy.limits_app(worker, self.bus.root, broker), active,
                                     cap=team.max_active(worker['app']))
        row['resources'] = resources
        row['message'] = policy.plan_message(resources, row['workers'])  # the card shows this line while the plan runs
        if not resources['allowed']:
            return
        options = worker_options(self.bus.root, row, worker)
        resume = worker['status'] == 'resume_pending'
        request = ('chat-work-' + row['id'] + '-' + worker['id'] + ('-retry-' + str(worker['retries']) if worker.get('retries') else '')
                   + ('-trust' if worker.get('trustRelaunched') else '')
                   # One request id for each interruption: however often this is tried, the helper goes on once.
                   + ('-after-' + results.key(worker['cutOffRun'])[:12] if worker.get('cutOffRun') else '') + ('-resume' if resume else ''))
        if worker['app'] == 'claude-code':
            # Every Claude Code worker's folder is made and trusted before the first one starts: a starting Claude Code
            # writes back the config it read, which erased worker 2's trust mark (2 Nov: "Accept Claude Code's trust
            # prompt" for worker 2 of 2, its entry gone from the config).
            for other in row['workers']:
                if other is not worker and other['app'] == 'claude-code' and other['status'] == 'pending' and not other.get('folder'):
                    team.folder(row, other, planner.contract(other, row['cwd'])['readOnly'])
        cwd = team.folder(row, worker, planner.contract(worker, row['cwd'])['readOnly'])  # own Git folder, or the parent's
        self.save(row)  # stable broker request id reconciles a crash before the returned run was saved
        brief = policy.worker_brief(row, worker, resume=resume or bool(worker.get('cutOffRun'))) + planner.worker_guidance(row, worker)
        from .connected_sessions.authors import automation
        sender = automation("chat-work", row['id'] + ":" + worker['id'])
        try:
            if resume:
                started = broker.send(worker['sessionId'], brief, request, options, sender=sender)
            else:
                started = broker.new(worker['app'], cwd, brief, request, options, sender=sender)
        except Exception as exc:
            started = broker.store.run_binding(request) if worker.get('cutOffRun') else None
            if started is None:
                if not worker.get('cutOffRun'):
                    raise
                self._not_yet(worker, exc)
                return
        restarted = worker.pop('cutOffRun', None)
        worker.update(runId=started['runId'], sessionId=started.get('sessionId'), status='dispatched', startedAt=time.time())
        if restarted:
            worker['restarts'] = worker.get('restarts', 0) + 1
            worker.pop('triedSince', None)
        elif resume:
            worker['resumes'] += 1
        results.advisory(results.observe, row['cwd'], row['decisionId'], 'acted', {'workerId': worker['id'], 'runId': started['runId'], 'resumed': resume})
        self.save(row)
        self.notice(row, ('Worker ' + worker['id'] + ': ' + worker.get('recoveryReason', 'No output watchdog interruption.') + ' I resumed it with its task and saved context.' if resume else
                         'I sent worker ' + worker['id'] + ' (' + worker['model'] + ') this part: ' + worker['task']))

    @staticmethod
    def _after_cut_off(row, worker, broker):
        """A helper whose turn ended with Neyvia (it was closed, updated or crashed) goes on in its own chat and folder, once
        for each interruption. The plan was approved and still runs, so nobody has to ask for it again.

        'go' leaves the worker 'resume_pending', or 'pending' when its brief never reached the agent. 'wait': another turn in
        its chat already goes on, or is about to. None leaves it to the person: a turn that waited for their answer or
        approval, that was stopped, or that ended with Neyvia RESTARTS times. Starting the plan again asks for each of these."""
        from .connected_sessions.runs import never_sent, restart_interrupted
        run_id, session = worker['runId'], worker.get('sessionId')
        record = broker.store.run_binding(run_id) or {}
        asked, resumed = worker.get('askedRun') == run_id, record.get('autoResume')
        if row['status'] == 'stopping' or not (asked or resumed or restart_interrupted(record)):
            return None
        if not asked and (worker['status'] == 'interrupted' or record.get('stopSource') or worker.get('restarts', 0) >= RESTARTS
                          or (record.get('interruption') or {}).get('previousState') in {'waiting_approval', 'waiting_input'}):
            return None
        later = broker.latest_run(session) if session else None
        if later and later['runId'] != run_id:
            worker.update(runId=later['runId'], status='dispatched')  # that turn is the helper's now
            worker.pop('cutOffRun', None)
            return 'wait'
        parsed = parse_session_id(session) if session else None
        known = (bool(parsed) and not parsed[2].startswith('pending:')
                 and not (record.get('pendingSessionId') and never_sent(record)))  # its app opened a chat, and its brief never went in
        if not known and not never_sent(record) and not asked:
            return None  # its agent may have started, and nobody knows in which chat
        if worker.get('cutOffRun') != run_id:
            worker.update(cutOffRun=run_id, cutOffAt=time.time(), summary='',
                          recoveryReason='It goes on because you started the plan again.' if asked else 'A restart cut it off while it worked.')
            worker.pop('triedSince', None)
        if known:
            worker['status'] = 'resume_pending'
            if (record.get('senderChannel') != 'chat-work' and not asked and not resumed and getattr(broker, 'auto_resume', False)
                    and time.time() - worker['cutOffAt'] < OTHERS_SECONDS):
                return 'wait'  # a message from the person or the main chat: the chat itself goes on with that one
        else:
            worker.setdefault('previousRuns', []).append(run_id)
            worker.update(status='pending', runId=None, sessionId=None)
        return 'go'

    @staticmethod
    def _not_yet(worker, exc):
        """A cut-off helper could not go on. Its app may still be loading after the restart, so the next look tries again;
        after LOADING_SECONDS, or for another reason, it is left to the person with that reason."""
        code = getattr(exc, 'code', None)
        if (code not in LOADING | {'adapter_unavailable', 'session_busy', 'session_not_found'}
                or time.time() - worker.setdefault('triedSince', time.time()) > LOADING_SECONDS):
            worker.update(status='interrupted', summary='A restart cut it off, and it could not go on: ' +
                          (_clip(getattr(exc, 'message', None) or exc) or type(exc).__name__))


RESTARTS = 3  # a helper that takes Neyvia down with it must not do so forever
LOADING_SECONDS = 600
OTHERS_SECONDS = 150  # longer than a chat waits for its app before it goes on with a turn of its own (_RESUME_WAIT_SECONDS)
LOADING = {'adapter_busy', 'adapter_timeout', 'rpc_timeout', 'app_server_starting'}


def main_summary(broker, identity, wait=60):
    """The main chat's summary. Right after a restart the app may still be listing its chats while that very chat is
    running and asking for a plan (seen 2 Nov on scratch: two plan calls refused "still loading", and a chat started a
    minute earlier "not found"); its stored running run already knows its folder, otherwise wait for the list a bounded
    time."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return broker.require_summary(identity)
        except Exception as exc:  # noqa: BLE001 - only the loading codes are retried
            code = getattr(exc, 'code', None)
            if code not in LOADING and code != 'session_not_found':  # a brand-new chat is not in the cached list yet
                raise
            run = None
            with getattr(broker, '_lock', threading.RLock()):  # a new chat's run is stored as "new:<run>" until it ends
                live = next((r for r in getattr(broker, '_live', {}).values() if r.data.get('sessionId') == identity), None)
                if live is not None:
                    run = {'state': live.data.get('state'), 'workspaceRoot': live.data.get('workspaceRoot') or getattr(live, 'cwd', None)}
            store = getattr(broker, 'store', None)
            if run is None and hasattr(store, 'latest'):
                run = store.latest(identity)  # the stored run keeps its folder
            cwd = (run or {}).get('workspaceRoot')
            if cwd and run.get('state') in {'running', 'queued'} and os.path.isdir(cwd):
                from types import SimpleNamespace
                return SimpleNamespace(id=identity, cwd=cwd)
            if code == 'session_not_found' or time.monotonic() >= deadline:
                raise
            time.sleep(2)


def caller_session(session, run_id, broker_of):
    """The calling Claude Code chat's session id for CALLER_CHAT. The plugin's tool server cannot know Claude's session
    id and names itself "mcp-<pid>"; it sends the run Neyvia started the chat with (NEYVIA_RUN_ID, or a mod token's run),
    and the run knows its chat (seen 2 Nov: a new chat's plan call looked for "mcp-44196" and was refused "That session
    was not found on this PC")."""
    if session and session != 'unscoped' and not session.startswith('mcp-'):
        return session
    if not run_id:
        return ''
    try:
        from .connected_sessions.claude_items import parse_identity
        return parse_identity(broker_of().get_run(run_id).get('sessionId') or '')
    except Exception:  # noqa: BLE001 - an unknown run names no chat; "this" then asks for the chat id
        return ''


def resolve_chat(value):
    """mainChatId "this" (or empty) is the calling Claude Code chat, known to the mod host, never model-supplied."""
    raw = CALLER_CHAT.get()
    if value not in (None, '', 'this') and not (raw and value == raw):  # a chat giving its own bare id means "this"
        return value
    if not raw:
        raise ValueError('mainChatId "this" works only from a Claude Code chat started by Neyvia; give the chat id')
    from .connected_sessions.claude_items import session_identity
    return session_identity(raw)


def service_for(service):
    with service.lock:
        if not hasattr(service, '_chat_work'):
            service._chat_work = ChatWork(service)
        return service._chat_work


def call(service, name, args):
    if name == 'agents.work_plan':
        import os
        from .orchestration_planner import TURN_POLICY
        policy = TURN_POLICY.get()
        if os.environ.get('NEYVIA_PLAN_APPROVAL_AVAILABLE') == '0' or policy is not None and not policy.get('approvalAvailable'):
            raise ValueError('No orchestration approval is available for this turn. Do the work yourself with your current tools; do not wait for worker capacity or an approval click.')
        # A Native tool may cross the service bridge, where its process-local
        # context/env no longer exists. The admitted parent run remains the
        # authority for whether this was an owner planning request.
        from .orchestration_planner import execution_guidance, PLANNER_GUIDANCE
        chat = resolve_chat(args.get('mainChatId'))
        parent = service.broker().store.latest(chat)
        if (parent and parent.get('state') in {'queued', 'running', 'waiting_approval', 'waiting_input'}
                and execution_guidance(str(parent.get('taskText') or ''), bool(parent.get('approvalAvailable'))) != PLANNER_GUIDANCE):
            raise ValueError('This turn is executing the work, without a requested plan approval. Continue the task yourself; do not wait for workers or an approval click.')
    work = service_for(service)
    if name == 'agents.work_adopt':
        from .chat_work_adoption import adopt
        from .chat_work_recovery import plan_control_fence
        with plan_control_fence(work.bus.root, args['workId']):
            if work.load(args['workId']).get('recoveryPolicy'):
                raise ValueError('Recovery plans cannot adopt observational sessions; use a separate plan.')
            return adopt(work, args, CALLER.get())
    if name == 'agents.work_plan':
        # Without the lock: comparing the approaches can take minutes, and every other plan's helpers and buttons need it.
        return work.plan({key: value for key, value in args.items() if key != 'recipe'})  # only the person runs a recipe
    if name == 'agents.work_start':
        return work.control(args)
    if name == 'agents.work_follow':
        return work.follow(args['workId'])
    if name == 'agents.work_board':
        return team.call(work, args)
    if name == 'agents.work_state':
        identity = args.get('workId')
        if not identity and args.get('requestId'):
            identity = results.key([resolve_chat(args.get('mainChatId')), args['requestId']])
        if not identity:
            raise ValueError('Supply workId, or mainChatId and requestId')
        if work.bus.get('chat-work:' + identity) is None:
            return {'ok': True, 'schema': 'neyvia.chat-work.v1', 'id': identity, 'status': 'not_started', 'workers': []}
        return work.view(work.load(identity))
    raise ValueError('Unknown main chat work function')
