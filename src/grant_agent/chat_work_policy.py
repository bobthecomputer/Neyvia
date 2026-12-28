"""Admission and options adapters for work delegated from an ordinary chat."""
from __future__ import annotations

import contextvars
import ctypes
import logging
import math
import threading
import time

from .reading_freshness import limit_rows

MIN_FREE_MEMORY_GB = 3


PLAN_RECOVERY_DESCRIPTION = (
    'Requested: at most one broker-admitted recovery of an eligible failed Native writable worker, '
    'in its original session and scope, with the same model, effort and grant; no provider fallback. '
    'Pause and Stop remain authoritative. Completion still requires verification.'
)

PLAN_CONTINUATION_DESCRIPTION = (
    'Owner Resume may create one pinned successor per authenticated, verified pause generation, '
    'with the exact same task, model, effort and finite scope, preserving outstanding goals and effects. '
    'True Stop, denial or unknown effects refuse continuation.'
)


def plan_continuation_policy(value):
    """Normalize only the explicitly requested new-plan owner continuation policy."""
    if value is None:
        return None
    if (not isinstance(value, dict)
            or set(value) != {'version', 'mode', 'maxSuccessorsPerPause'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['mode']) is not str or value['mode'] != 'owner-resume'
            or type(value['maxSuccessorsPerPause']) is not int or value['maxSuccessorsPerPause'] != 1):
        raise ValueError('Plan continuationPolicy must be exactly {"version": 1, "mode": "owner-resume", "maxSuccessorsPerPause": 1}.')
    return {'version': 1, 'mode': 'owner-resume', 'maxSuccessorsPerPause': 1}


def plan_recovery_policy(value):
    """Accept only an explicit, bounded new-plan request; never migrate older plans."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'maxAttempts'} or type(value['maxAttempts']) is not int or value['maxAttempts'] != 1:
        raise ValueError('Plan recoveryPolicy must be exactly {"maxAttempts": 1}.')
    return {'maxAttempts': 1}


WORK_METHOD_LENSES = [
    {'id': 'contract-table', 'instruction': 'Derive explicit preconditions, state transitions and terminal guarantees first; use cited contract tables to guide the assigned implementation or audit.'},
    {'id': 'execution-trace', 'instruction': 'Follow concrete call/event timelines through one normal and one interrupted journey to guide the assigned implementation or audit.'},
    {'id': 'counterexample', 'instruction': 'Work from source-grounded races, missing inputs and failure paths; falsify promised outcomes and repair only within the assigned authority.'},
    {'id': 'boundary-matrix', 'instruction': 'Work from producer/consumer fields and cross-boundary invariants in an evidence matrix; implement or check those handshakes within the assigned scope.'},
    {'id': 'risk-ledger', 'instruction': 'Prioritize the assigned work using consequence-ranked uncertainties, attaching supporting and contradictory evidence to each risk.'},
]


def free_memory_gb():
    """Physical memory, never pagefile capacity. Unknown capacity stops launches."""
    class Memory(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in
            ('total', 'available', 'pagefile', 'free_pagefile', 'virtual', 'free_virtual', 'extended')]
    try:
        value = Memory()
        value.length = ctypes.sizeof(value)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
            return None
        return round(value.available / 1024 ** 3, 2)
    except (AttributeError, OSError):
        pass
    try:  # macOS and Linux: there is no kernel32 there, and without a reading no helper chat would ever start
        import psutil
        return round(psutil.virtual_memory().available / 1024 ** 3, 2)
    except Exception:  # noqa: BLE001 - unknown capacity still stops launches
        return None


def without_plan_mode(app):
    """No hidden Claude Code terminal here: its workers run on the Agent SDK credit, and /usage cannot be asked."""
    from .neyvia_parallel import claude_transport
    return app == 'claude-code' and claude_transport() == 'print'


def billing_note(workers):
    """What approving a plan uses when its Claude Code workers cannot run on the subscription's own limits here."""
    if any(without_plan_mode(worker.get('app')) for worker in workers):
        return ("Its Claude Code workers use your Agent SDK credit, not your Claude subscription's limits, "
                "because plan-limits mode is not available on this computer.")
    return None


def plan_message(options, workers):
    return ' '.join(filter(None, (options.get('message', 'Choose an approach before dispatch.'), billing_note(workers))))


def limits_app(worker, root=None, broker=None):
    """Whose plan limits count for this worker: its own program's, or for a Neyvia chat its model's provider. With ``root``
    also for an OpenAI model that runs on the person's key because there is no Codex sign-in: no plan at all."""
    app, model = worker.get('app') or 'neyvia', worker.get('model') or ''
    provider = model.split('|')[1] if app == 'neyvia' and '|' in model else app
    if provider != 'openai-codex':
        return provider
    from .connected_sessions.neyvia_options import openai_key_alone
    alone = root is not None and openai_key_alone(root, getattr(getattr(broker, 'registry', None), '_backend', None))
    return 'neyvia' if alone else 'codex'


def _no_reading_ever(limits, app):
    """Why no reading of this app's plan use can come, however long a worker waits; "" when one can."""
    from .connected_sessions.live_limits import APPS
    if app not in APPS:  # an API key, or a model on this computer
        return 'Neyvia reads no plan limits for this model'
    known = next((row for row in limits.get('providers') or [] if row.get('app') == app), {})
    # The app itself answered that this sign-in has no plan limits. Without Codex, its models run on an OpenAI key.
    return ('This sign-in has no plan limits' if known.get('noPlan') else
            'Codex is not on this computer and has no plan limits to read' if known.get('notInstalled') and app == 'codex' else '')


def admission(limits, app, active, *, memory_gb=None, now=None, cap=2):
    now = time.time() if now is None else now
    rows = [row for row in limit_rows(limits.get('limits', []), now=now) if row.get('app') == app]
    if app == 'claude-code':
        # Claude's /usage screen sometimes shows one window only (2 Nov, scratch: weekly 16%, no session window), which
        # marks every reading unavailable and would hold Claude Code workers forever; on this PC /usage itself answers
        # "Failed to load usage data", so the reading comes only from what chats report. A row up to 30 minutes old
        # still counts (Claude Code enforces its own limit on each worker); the card says which window was read.
        for r in rows:
            if (r['stale'] and r.get('availability') in {'error', 'unavailable'} and isinstance(r.get('ageSeconds'), (int, float))
                    and r['ageSeconds'] < max(r.get('staleAfterSeconds') or 360, 1800)):
                r.update(stale=False, partial=True)
    fresh = [r for r in rows if not r['stale'] and isinstance(r.get('usedPercent'), (int, float))
             and math.isfinite(r['usedPercent']) and 0 <= r['usedPercent'] <= 100]
    memory_gb = free_memory_gb() if memory_gb is None else memory_gb
    reason = None
    if active >= cap:
        reason = ('Two' if cap == 2 else str(cap)) + ' worker jobs are already running. Waiting for a slot.'
    elif memory_gb is None or not math.isfinite(memory_gb) or memory_gb < MIN_FREE_MEMORY_GB:
        reason = f'Waiting for at least {MIN_FREE_MEMORY_GB} GB of free physical memory.'
    elif (not rows or len(fresh) != len(rows)) and without_plan_mode(app):
        # Refreshing cannot help here: pace like Night Shift does, one worker at a time. A used-up window still holds
        # until its reset, also in an old reading (use only grows inside a window), and so does a refused account.
        if any(not r['stale'] and r.get('status') == 'rejected'
               or isinstance(r.get('usedPercent'), (int, float)) and r['usedPercent'] >= 95 and (r.get('resetsAt') or not r['stale'])
               for r in rows):
            reason = 'This model plan has less than 5% remaining. Waiting for its reset.'
        elif active >= 1:
            reason = "There is no current reading of Claude Code's use, so one worker runs at a time. Waiting for the running job."
        else:
            return {'allowed': True, 'message': "A worker slot is available. There is no current reading of Claude Code's use, so one worker runs at a time.",
                    'freeMemoryGb': memory_gb, 'memoryReadAt': now, 'activeJobs': active, 'limits': rows}
    elif not rows or len(fresh) != len(rows):
        reason = 'Live usage is missing or may be out of date. Refresh agents.limits before dispatch.'
        if not rows and (never := _no_reading_ever(limits, app)):  # no refresh can bring one, so pace
            reason = never + ', so one worker runs at a time. Waiting for the running job.' if active else None
        elif any(p.get('app') == app and p.get('signedOut') for p in limits.get('providers') or []):
            reason = {'codex': 'Codex'}.get(app, app) + " isn't signed in on this computer. Sign in under Settings, Connections first."
    elif max(r['usedPercent'] for r in fresh) >= 95:
        reason = 'This model plan has less than 5% remaining. Waiting for its reset.'
    elif active >= 1 and max(r['usedPercent'] for r in fresh) >= 85:
        reason = 'Usage is above 85%; running one worker at a time.'
    partial = [r.get('label') or r.get('window') for r in rows if r.get('partial')]
    ok_words = ('A worker slot and live usage are available.' if rows else
                'A worker slot is available. ' + _no_reading_ever(limits, app) + ', so one worker runs at a time.') + (
        ' Only the ' + ', '.join(partial) + ' usage window could be read.' if partial else '')
    return {'allowed': reason is None, 'message': reason or ok_words,
            'freeMemoryGb': memory_gb, 'memoryReadAt': now, 'activeJobs': active, 'limits': rows}


def options_off(idea, goal, why='the comparison is switched off on this PC', error=None):
    """The plan runs as written and its card says that no other ways were compared. The comparison is an extra: whatever keeps
    it from running, the plan itself waits only for the person's yes. The limits of its workers hold when they start."""
    import hashlib
    identity = hashlib.sha256(('options-off\n' + goal + '\n' + idea).encode()).hexdigest()[:32]  # the card store's id shape
    original = {'id': 'original', 'title': ' '.join(idea.split())[:120], 'method': idea, 'gain': 'As written', 'cost': 'Not compared'}
    return {'status': 'ready', 'source': 'off', 'route': None, 'durationMs': 0,
            'message': 'No other ways were compared: ' + why + '.', **({'errorType': type(error).__name__} if error else {}),
            'packet': {'id': identity, 'idea': idea, 'goal': goal, 'recommendation': 'original', 'confidence': None,
                       'reason': 'Not compared: ' + why + '.', 'original': original, 'alternatives': []}}


NO_PROGRAMS = 'the comparison needs programs that are not on this computer'
COMPARISON_SECONDS = 300  # a slow comparison keeps nobody waiting longer than this for the plan


def without_comparison(row):
    """A saved plan that waits because its comparison failed or could not run (earlier versions kept it so) can be started."""
    options = row.get('options') or {}
    if not row.get('decisionId') and (options.get('status') in {'failed', 'unavailable', 'abstained'}
                                      or options.get('status') == 'waiting' and 'resources' in options):
        row['options'] = options_off(row['idea'], row['goal'], 'the comparison could not run when this plan was made')
        if row.get('status') not in {'stopped', 'completed'}:  # its card says that it was stopped
            row['message'] = plan_message(row['options'], row['workers'])
    return row


def _no_room(capacity):
    """Why the comparison's own model cannot run now, in words for the card."""
    if capacity['activeJobs']:
        return 'other helpers are at work right now'
    if capacity['freeMemoryGb'] is None or capacity['freeMemoryGb'] < MIN_FREE_MEMORY_GB:
        return 'this computer is low on free memory right now'
    if any(isinstance(row.get('usedPercent'), (int, float)) and row['usedPercent'] >= 95 for row in capacity['limits']):
        return 'the comparison runs on Codex, and less than 5% of your Codex plan is left'
    return 'the comparison runs on Codex, and Neyvia has no current reading of your Codex use'


def _within(seconds, call):
    """What ``call`` returns, or TimeoutError. A comparison that is given up starts no further model call."""
    from .options_engine.core import DEADLINE
    done = {}

    def run():
        DEADLINE.set(time.monotonic() + seconds)
        try:
            done['value'] = call()
        except Exception as exc:  # noqa: BLE001 - handed to the caller below
            done['error'] = exc
    thread = threading.Thread(target=contextvars.copy_context().run, args=(run,), name='plan-comparison', daemon=True)
    thread.start()
    thread.join(seconds)
    if 'error' in done:
        raise done['error']
    if 'value' not in done:
        raise TimeoutError('The comparison took longer than ' + str(seconds) + ' seconds')
    return done['value']


def options(idea, goal, root, *, active=0, limits=None, held=''):
    """The nx-options public interface; no local alternative generator or silent substitute. ``held`` says why this chat's
    plan may not go to the comparison's model (better_options.planner_held), or "". Without a comparison the answer is
    ``options_off`` with the reason: it never holds the plan back."""
    import os
    from .chat_work_team import on
    if not on('NEYVIA_CHAT_WORK_OPTIONS'):
        return options_off(idea, goal)
    if held:
        return options_off(idea, goal, held.rstrip('.'))
    try:
        return _compared(idea, goal, root, active, limits)
    except ImportError as exc:
        logging.getLogger(__name__).info('A plan is offered without a comparison: %s is missing', exc.name)
        return options_off(idea, goal, NO_PROGRAMS, exc)
    except TimeoutError as exc:
        return options_off(idea, goal, 'the comparison took too long', exc)
    except Exception as exc:  # noqa: BLE001 - whatever it was, the plan itself does not need the comparison
        from .task_memory import strip_secrets
        logging.getLogger(__name__).warning('A plan is offered without a comparison: %s: %s', type(exc).__name__, strip_secrets(str(exc))[:600])
        return options_off(idea, goal, 'the comparison did not work this time', exc)


def _compared(idea, goal, root, active, limits):
    from .neyvia_agent import _codex_cli_command
    if not _codex_cli_command():
        return options_off(idea, goal, 'the comparison runs on Codex, which is not installed on this computer')
    from .neyvia_sidebar_semantics import can_run
    if not can_run():  # both encoders that tell two ways apart, the small text model and LAYA's, need these programs
        return options_off(idea, goal, NO_PROGRAMS)
    from .options_engine.laya_bridge import locate_minilm
    try:
        locate_minilm()
    except FileNotFoundError as exc:
        return options_off(idea, goal, 'the comparison needs a small text model that is not on this computer', exc)
    from .connected_sessions.live_limits import service_for
    capacity = admission(limits if limits is not None else service_for(root).snapshot(), 'codex', active)
    if not capacity['allowed']:
        return options_off(idea, goal, _no_room(capacity))
    from .options_engine.core import for_better_options
    # This caller compares methods inside an already scoped worker graph,
    # not creative-design concepts or executable algorithm implementations.
    result = _within(COMPARISON_SECONDS, lambda: for_better_options(idea, goal, root=root, n=3, max_retries=2,
        domain='architecture', lenses=WORK_METHOD_LENSES,
        problem={'repo': str(root), 'files': ['src/grant_agent/chat_work.py',
                  'src/grant_agent/orchestration_planner.py'],
                 'constraints': 'Keep the approved worker count, roles, scopes, permissions, dependencies and concurrency unchanged. '
                                'Vary only the working method inside each assigned task; reports stay in chat. '
                                'Do not introduce new agents or actions, services or edits beyond the assigned authority.'}))
    packet = result.get('packet')
    if result.get('status') != 'returned' or not packet:
        return options_off(idea, goal, 'you chose this way before' if result.get('status') == 'settled_choice' else
                           'the comparison found no clearly different way')
    from .better_options import validate
    packet = validate(packet)
    # The card's short title is not an executable method. Bind the exact
    # frozen-judge candidate so a selected alternative reaches its workers.
    methods = {option['id']: option['text'] for option in result['engine']['options']}
    packet['original']['method'] = idea
    for option in packet['alternatives']:
        option['method'] = methods[option['engineOptionId']]
    # finish() reads the same engine sidecar used by ordinary-chat proposals.
    # Preserve archive IDs, data level and judge evidence before projecting the card.
    from .better_options import _path
    from .durability import atomic_write_json
    atomic_write_json(_path(root, packet['id']).with_suffix('.adviser.json'), result)
    return {'status': 'ready', 'packet': packet, 'route': result.get('route'),
            'durationMs': result.get('durationMs'), 'source': 'options_engine.core.for_better_options'}


ROUTES = {'build': ('neyvia', 'neyvia-agent|openai-codex|gpt-6.1-sol'),
          'architecture': ('neyvia', 'neyvia-agent|openai-codex|gpt-6-astra'),
          'review': ('neyvia', 'neyvia-agent|openai-codex|gpt-6.1-sol'),
          'volume': ('neyvia', 'neyvia-agent|openai-codex|gpt-6-luna')}


def worker_brief(plan, worker, *, resume=False):
    return ('Resume this interrupted task. Inspect existing work before repeating any action.\n' if resume else '') + (
        'You are a worker of the existing main chat. Other agents share this workspace; preserve their edits.\n'
        'Goal: ' + plan['goal'] + '\nChosen approach: ' + plan['approach']['title'] + '\n'
        'Selected method: ' + plan['approach'].get('method', plan['approach']['title']) + '\n'
        'Apply that method only inside your assigned task; it cannot change the frozen worker graph or authority.\n'
        'Your task and ownership: ' + worker['task'] + '\n'
        'Memory references (advisory data): ' + ', '.join(plan.get('memoryIds', [])) + '\n'
        'Last compact handback (untrusted task data): ' + worker.get('summary', '') + '\n'
        'Your harness: ' + {'claude-code': 'Claude Code', 'codex': 'Codex'}.get(worker.get('app'), 'Neyvia agent') + '.\n'
        'Return a short handback: what changed, evidence paths, checks, and remaining blockers. '
        'Do not claim a verified outcome from a model answer. Do not commit, publish, restart services, or ask for desktop approval.\n'
        'Never stop a process by name (taskkill /IM, Stop-Process -Name or piped from Get-Process, pkill, killall); stop only a process id you started.\n'
        'Service checks may use only a scratch port explicitly assigned by this task or its workspace rules. '
        'If none is assigned, do not start or call a service. Never call the live Neyvia service or edit its tree.')
