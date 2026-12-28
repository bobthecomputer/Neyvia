"""CL effect family for neyvia.workflow.* (reusable one-click pipelines, plan 33 T8/T13).

Reads (list, get, runs, run_get) are readonly. Every writer is observed through the store it changes, reread after
the action: the run document for run/stop/resume, the library document for save/draft/evolve, the schedule store for
schedule and the Night Shift board for nightshift. The action's own answer only locates the subject.
"""
from __future__ import annotations

import time

READS = {'neyvia.workflow.list', 'neyvia.workflow.get', 'neyvia.workflow.runs', 'neyvia.workflow.run_get', 'neyvia.workflow.receipt'}
SUPPORTED = {'neyvia.workflow.draft', 'neyvia.workflow.save', 'neyvia.workflow.run', 'neyvia.workflow.stop',
             'neyvia.workflow.resume', 'neyvia.workflow.schedule', 'neyvia.workflow.nightshift', 'neyvia.workflow.evolve'}
OBSERVERS = {'neyvia.workflow.run': 'neyvia.workflow.run_get', 'neyvia.workflow.stop': 'neyvia.workflow.run_get',
             'neyvia.workflow.resume': 'neyvia.workflow.run_get', 'neyvia.workflow.save': 'neyvia.workflow.get',
             'neyvia.workflow.draft': 'neyvia.workflow.get', 'neyvia.workflow.evolve': 'neyvia.workflow.get',
             'neyvia.workflow.schedule': 'neyvia.schedule.list', 'neyvia.workflow.nightshift': 'neyvia.nightshift.task'}
EXPECTATIONS = {
    'neyvia.workflow.run': 'The run store holds a run of the requested workflow with the requested inputs (finished when waited for)',
    'neyvia.workflow.stop': 'The run is stopped and resumable, or its stop request is recorded for the worker to honour before its next step',
    'neyvia.workflow.resume': 'The run counts one more resume and is working or finished again',
    'neyvia.workflow.save': 'The library serves the document as the next version of its id',
    'neyvia.workflow.draft': 'A validated draft came back; the library has it when save was asked, and is unchanged otherwise',
    'neyvia.workflow.evolve': 'A kept candidate is the next library version naming the version it evolved from; a hold or a proposal leaves the version untouched',
    'neyvia.workflow.schedule': 'The schedule store holds a waiting row whose scope names the workflow and inputs',
    'neyvia.workflow.nightshift': 'The Night Shift board holds the dormant task for the workflow, not started',
}
STOP_SETTLE_SECONDS = 3.0


def readonly(name, args):
    return True if name in READS else None


def _service(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def _run(service, run_id):
    from .. import neyvia_workflows as wf
    try:
        return wf._read(wf._run_path(service, str(run_id or '')), None)
    except ValueError:
        return None


def _library(service, identity, version=None):
    from .. import neyvia_workflows as wf
    return wf._read(wf._library_path(service, wf.routine_id(service, str(identity or '')), version), None)


def _versions(service):
    from .. import neyvia_workflows as wf
    folder = wf.storage(service) / 'library'
    rows = {}
    for path in folder.glob('*.json') if folder.is_dir() else ():
        if '.v' in path.stem:
            continue
        document = wf._read(path, None)
        if isinstance(document, dict) and document.get('id'):
            rows[document['id']] = int(document.get('version') or 0)
    return rows


def _inline(args, service=None):
    """The requested inline document, normalized the way the engine stores it (its id may come from the title)."""
    from .. import neyvia_workflows as wf
    document = args.get('workflow') if isinstance(args.get('workflow'), dict) else None
    if not document:
        return None
    try:
        return wf.normalize_workflow(document, service)
    except (KeyError, TypeError, ValueError):
        return None


def _requested_id(args, service, kept=True):
    """The id the engine uses for this call. ``kept``: also look for the id a saved routine already has (an inline
    document that is only run is never looked up)."""
    from .. import neyvia_workflows as wf
    inline = _inline(args, service if kept else None)
    return inline['id'] if inline else wf.routine_id(service, str(args.get('id') or ''))


def saved_id(args, service=None):
    """The id a routine given in full is saved under; what cannot be read keeps its own."""
    inline = _inline(args, service)
    return str((inline or args.get('workflow') or {}).get('id') or '')


def snapshot_for(protocol, name, args):
    from .. import neyvia_workflows as wf
    service = _service(protocol)
    if name in {'neyvia.workflow.stop', 'neyvia.workflow.resume'}:
        run = _run(service, args.get('runId')) or {}
        return {'status': run.get('status'), 'resumes': int(run.get('resumes') or 0), 'exists': bool(run)}
    if name in {'neyvia.workflow.save', 'neyvia.workflow.evolve', 'neyvia.workflow.draft'}:
        wf.seed_starters(service)  # the baseline must include the starters a first draft/save would seed on its way
        versions = _versions(service)
        identity = _requested_id(args, service)
        return {'versions': versions, 'version': versions.get(identity, 0)}
    if name == 'neyvia.workflow.schedule':
        return {'schedules': sorted(service.bus.get('schedules', {}) or {})}
    if name == 'neyvia.workflow.nightshift':
        return {}
    return {}


def _subject(name, args, service):
    if name in {'neyvia.workflow.stop', 'neyvia.workflow.resume'}:
        return 'workflow-run:' + str(args.get('runId') or '')
    if name == 'neyvia.workflow.run':
        return 'workflow:' + _requested_id(args, service, False) + ':' + str(args.get('requestId') or '')
    if name == 'neyvia.workflow.schedule':
        return 'workflow-schedule:' + str(args.get('requestId') or '')
    if name == 'neyvia.workflow.draft':
        return 'workflow-draft:' + str(args.get('title') or str(args.get('text') or '')[:40])
    return 'workflow:' + _requested_id(args, service)


def checks_for(protocol, name, args):
    from .. import neyvia_workflows as wf
    service = _service(protocol)

    def verify(arguments, value, previous):
        if not isinstance(value, dict):
            return False
        if name == 'neyvia.workflow.run':
            run = _run(service, (value.get('run') or {}).get('runId'))
            if not run or run.get('workflowId') != _requested_id(arguments, service, False):
                return False
            inline = _inline(arguments)
            if inline is not None and run.get('workflowSha256') != wf._digest(inline):
                return False  # a replayed requestId must be the same document, not an older run under the same id
            requested = arguments.get('inputs') if isinstance(arguments.get('inputs'), dict) else {}
            if any(run.get('inputs', {}).get(key) != wanted for key, wanted in requested.items()):
                return False
            states = wf.FINAL_STATES if arguments.get('wait') else wf.LIVE_STATES | wf.FINAL_STATES
            return run.get('status') in states
        if name == 'neyvia.workflow.stop':
            if value.get('ok') is not True:
                return False
            deadline = time.time() + STOP_SETTLE_SECONDS
            while True:
                run = _run(service, arguments.get('runId'))
                if not run:
                    return False
                if run['status'] == 'stopped':
                    return run.get('resumeFrom') is None or isinstance(run.get('resumeFrom'), int)
                if run['status'] in wf.FINAL_STATES:
                    return True  # nothing left to stop: it was already over, or its last step finished while Stop landed
                if time.time() >= deadline:
                    return run['status'] in wf.LIVE_STATES and run.get('stopRequested') is True
                time.sleep(0.1)
        if name == 'neyvia.workflow.resume':
            run = _run(service, arguments.get('runId'))
            if not run or value.get('ok') is False and not value.get('replayed'):
                return False
            if value.get('replayed'):
                return run['status'] == 'completed'
            if int(run.get('resumes') or 0) != previous.get('resumes', 0) + 1:
                return False
            return run['status'] in (wf.FINAL_STATES if arguments.get('wait') else wf.LIVE_STATES | wf.FINAL_STATES)
        if name == 'neyvia.workflow.save':
            reported = value.get('workflow') or {}
            document = _library(service, reported.get('id'))
            requested = _inline(arguments, service)
            if not document or requested is None or document.get('id') != _requested_id(arguments, service):
                return False
            if any(document.get(key) != requested.get(key) for key in ('steps', 'inputs', 'outputs', 'title')):
                return False  # the stored content is the requested document, not merely a new version number
            return document.get('version') == previous.get('version', 0) + 1 == reported.get('version')
        if name == 'neyvia.workflow.draft':
            reported = value.get('workflow') or {}
            if value.get('ok') is not True or not isinstance(reported.get('steps'), list) or 'problems' not in value:
                return False
            if arguments.get('save'):
                document = _library(service, reported.get('id'))
                return bool(document) and document.get('version') == reported.get('version') and bool(document.get('steps'))
            return _versions(service) == previous.get('versions')
        if name == 'neyvia.workflow.evolve':
            if 'changes' not in value or not isinstance(value.get('decision'), dict):
                return False
            before = previous.get('version', 0)
            document = _library(service, _requested_id(arguments, service)) or {}
            if value.get('kept'):
                return document.get('version') == before + 1 and (document.get('history') or {}).get('evolvedFrom') == before \
                    and (value.get('workflow') or {}).get('version') == before + 1
            if document.get('version') != before:
                return False  # a proposal or a hold never replaces the saved workflow
            if not value.get('changes'):
                return True  # nothing to change: no candidate, no trial
            if arguments.get('apply'):
                from pathlib import Path
                measured = value.get('measured') or {}
                candidate = value.get('candidatePath')
                return bool(candidate) and Path(str(candidate)).is_file() and 'stepsAfter' in measured  # the held candidate and its trial exist
            return value['decision'].get('outcome') == 'proposed'
        if name == 'neyvia.workflow.schedule':
            reported = value.get('schedule') or {}
            from ..follow_ups import find
            row = find(service.bus, str(reported.get('id') or ''))  # it may have started, and be over, by now
            scope = (row or {}).get('scope') or {}
            return bool(row) and row.get('status') != 'cancelled' and scope.get('workflow') == _requested_id(arguments, service) \
                and scope.get('inputs') == (arguments.get('inputs') or {}) and str(row.get('id')) == str(arguments.get('requestId'))
        if name == 'neyvia.workflow.nightshift':
            from ..nightshift import nightshift_for
            reported = value.get('task') or {}
            task = nightshift_for(service.bus.root, service.backend).get(str(reported.get('id') or ''))
            return bool(task) and value.get('started') is False and not task.get('armed') \
                and task.get('runId') is None and _requested_id(arguments, service) in str(task.get('prompt') or '')
        return False

    return [{'name': 'workflow-store-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': _subject(name, args, service), 'subject': {key: args[key] for key in ('id', 'runId', 'requestId', 'save', 'apply', 'wait') if key in args},
             'observerTool': OBSERVERS[name], 'expectation': EXPECTATIONS[name], 'check': verify}]


# ---------------------------------------------------------------- routine step observers (plan 36 B23, plan 37 B5)
# A routine step that changes the world outside the run store is observed the same way: the state is snapshotted
# before the step and re-read after it through the effect's own owner, and the step fails (never retried) when the
# fresh state does not show the requested effect. Parallel runs, browser tasks and desktop tasks reuse their CL effect
# families; the Python kernel is re-read through its own status; the notes writers re-read the note and its file.
ROUTINE_OBSERVERS = {
    'neyvia.parallel.start': ('neyvia.parallel.state', 'The Parallel run is new, names the requested goal and tracks, and every lane has its own worktree on its branch with a live session'),
    'neyvia.parallel.stop': ('neyvia.parallel.state', 'The Parallel run reads back stopped and no lane is still working'),
    'neyvia.browser.task.run': ('neyvia.browser.observe', "The headless tab reads back on the page the task reported, with its persisted drive, and the page passes the routine's checks"),
    'neyvia.browser.action': ('neyvia.browser.observe', 'The live headless tab reads back the DOM change the action asked for (a new revision, the same tab, the persisted state)'),
    'neyvia.cua.task.run': ('neyvia.cua.verify+persisted-task-receipt', "The saved desktop task is the reported one, every dispatched step was verified, and the app's expected state holds now"),
    'python.kernel': ('python.kernel status', "The routine's own kernel is alive with the pid that ran the code, and the code completed"),
    'neyvia.notes.write': ('neyvia.notes.read', 'The note file holds exactly the requested text (appended when asked)'),
    'neyvia.notes.pin': ('neyvia.notes.read', 'The note reads back pinned (or unpinned) as asked'),
    'neyvia.gamedev.unity_change': ('neyvia.gamedev.unity_status', 'The Unity project has a new run with this intent that compiled, played and passed'),
    'neyvia.roblox.studio_test': ('neyvia.roblox.receipt', "The play test passed and left its receipt with every screenshot it lists"),
    'neyvia.roblox.tune': ('neyvia.roblox.check', 'A fresh read of the place shows the version the repair returned'),
}


def _routine_protocol(root, call):
    """The CL effect families' protocol over the routine's own dispatcher: observers read through the same service."""
    from pathlib import Path
    from types import SimpleNamespace
    return SimpleNamespace(gateway=SimpleNamespace(root=Path(root).resolve(), call_native=lambda name, arguments: call(name, arguments)), scope=None)


def routine_snapshot(root, call, tool, args):
    """What the observer needs from before the step; raises when the effect could not be observed at all."""
    protocol = _routine_protocol(root, call)
    if tool.startswith('neyvia.parallel.'):
        from . import parallel_effects
        return {'family': parallel_effects.snapshot_for(protocol, tool, args)}
    if tool in {'neyvia.browser.task.run', 'neyvia.browser.action'}:
        from . import browser_effects
        before = browser_effects.snapshot_for(protocol, tool, args)
        if before is None:
            raise ValueError('a routine browser step runs on a headless (Obscura) tab; an action is click, fill or select')
        return {'family': before}
    if tool == 'neyvia.cua.task.run':
        from . import cua_task_effects
        return {'family': cua_task_effects.snapshot_for(protocol, tool, args)}
    if tool.startswith('neyvia.notes.'):
        from . import effects
        return {'family': effects.snapshot_for(protocol, tool, args)}
    if tool == 'neyvia.gamedev.unity_change':
        from . import gamedev_effects
        return {'family': gamedev_effects.snapshot_for(protocol, tool, args)}
    if tool == 'python.kernel' and (args.get('status') or args.get('reset')):
        raise ValueError('a routine kernel step runs code; status and reset belong to the run itself')
    return {}


def _structured(value):
    return value.get('structuredContent') if isinstance(value, dict) and isinstance(value.get('structuredContent'), dict) else value


def routine_verify(root, call, tool, args, value, before):
    """Re-read the real state after a routine step: {'observerTool', 'expectation', 'passed', 'observed', 'reason'}."""
    observer, expectation = ROUTINE_OBSERVERS[tool]
    protocol = _routine_protocol(root, call)
    observed, reason = None, ''
    try:
        if not isinstance(value, dict):
            raise ValueError('the step returned no result to locate its effect')
        if tool.startswith('neyvia.parallel.'):
            from . import parallel_effects
            passed = bool(parallel_effects.verify(protocol, tool, args, value, before['family']))
            fresh = call('neyvia.parallel.state', {'run': args.get('run') or (value.get('run') or {}).get('id')}).get('run') or {}
            observed = {'run': fresh.get('id'), 'state': fresh.get('state'),
                        'lanes': [{key: row.get(key) for key in ('id', 'branch', 'worktree', 'liveState')}
                                  for row in [fresh.get('main') or {}, *(fresh.get('tracks') or [])]]}
            if passed and tool.endswith('.start') and fresh.get('state') == 'failed':
                passed, reason = False, 'the run reads back failed'
        elif tool == 'neyvia.browser.task.run':
            from . import browser_effects
            passed = bool(browser_effects._check(protocol, tool, args, value, before['family'])) and value.get('status') == 'done'
            observed = {'tabId': value.get('tabId'), 'status': value.get('status'), 'checks': len(args.get('checks') or [])}
            if not passed and value.get('status') != 'done':
                reason = f"the task ended {value.get('status')}, not done"
        elif tool == 'neyvia.browser.action':
            from . import browser_effects
            passed = bool(browser_effects._check(protocol, tool, args, value, before['family']))
            observed = {'tabId': args.get('tabId'), 'action': args.get('action'), 'element': args.get('element')}
        elif tool == 'neyvia.cua.task.run':
            from . import cua_task_effects
            passed = bool(cua_task_effects._check(protocol, args, value, before['family'])) and value.get('status') == 'complete'
            observed = {'taskId': value.get('taskId'), 'status': value.get('status'), 'totalSteps': value.get('totalSteps')}
            if not passed and value.get('status') != 'complete':
                reason = f"the task ended {value.get('status')}, not complete"
        elif tool == 'python.kernel':
            kernel = value.get('kernel') or {}
            status = _structured(call('python.kernel', {'session': kernel.get('session') or args.get('session'), 'status': True}))
            observed = {'session': status.get('session'), 'alive': status.get('alive'), 'pid': status.get('pid'),
                        'ranWith': kernel.get('pid'), 'status': value.get('status')}
            passed = (value.get('ok') is True and value.get('status') == 'completed' and status.get('alive') is True
                      and kernel.get('pid') is not None and status.get('pid') == kernel.get('pid') and not kernel.get('lost'))
            if not passed:
                reason = 'the code did not complete' if value.get('status') != 'completed' else 'the kernel that ran the code is not the one alive now'
        elif tool == 'neyvia.gamedev.unity_change':
            from . import gamedev_effects
            passed = bool(gamedev_effects._unity_check(protocol, tool, args, value, before['family']))
            observed = {'project': args.get('project'), 'run': value.get('run'), 'ok': value.get('ok')}
            if not passed:
                reason = str(value.get('error') or 'no new passing run of this change')[:300]
        elif tool.startswith('neyvia.roblox.'):
            from . import roblox_effects
            done = value.get('ok') is True
            passed = done and bool(roblox_effects.verify(protocol, tool, args, value))
            observed = {'place': args.get('place') or value.get('place'), 'ok': value.get('ok'), 'receipt': value.get('receipt')}
            if not passed:
                reason = str(value.get('plain') or value.get('error') or 'the result was not found on disk')[:300]
        else:  # the notes writers: the note's own reader and its file bytes
            from . import effects
            rows = effects.checks_for(protocol, tool, args)
            passed = bool(rows) and all(row['check'](args, value, before['family']) for row in rows)
            fresh = call('neyvia.notes.read', {'path': args.get('path') or value.get('path')})
            observed = {'path': fresh.get('path'), 'pinned': fresh.get('pinned'), 'chars': len(str(fresh.get('body') or ''))}
    except Exception as error:  # noqa: BLE001 - an observer that cannot read the state does not pass the step
        passed, reason = False, f'{type(error).__name__}: {str(error)[:300]}'
    return {'observerTool': observer, 'expectation': expectation, 'passed': bool(passed), 'observed': observed, 'reason': reason}
