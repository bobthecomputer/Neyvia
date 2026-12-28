"""Observer-bound desktop task effects on the existing isolated CUA owner."""
from __future__ import annotations

from copy import deepcopy
import json

SUPPORTED = {'neyvia.cua.task.run'}
IDENTITY = ('windowId', 'pid', 'exe', 'processStartTime')


def _service(protocol):
    from ..neyvia_cua import service_for
    return service_for(protocol.gateway.root)


def snapshot_for(protocol, name, args):
    if name not in SUPPORTED:
        return None
    service = _service(protocol)
    with service.action_lock:
        session = service.session(args)
        service.check_input(session)
        if session['status'] != 'active' or session['control'] != 'agent':
            raise ValueError('Desktop task requires an active agent grant')
        window = service.target(session, args)
        return {'sessionId': session['id'], 'identity': {k: window.get(k) for k in IDENTITY},
                'grants': deepcopy(session['allow']), 'sequence': service.sequence}


def _check(protocol, args, value, before):
    if not isinstance(before, dict) or not isinstance(value, dict) or not value.get('taskId'):
        return False
    from ..cua_task import receipt
    service = _service(protocol)
    with service.action_lock:
        session = service.session(args)
        service.check_input(session)
        window = service.target(session, args)
        if (session['id'] != before['sessionId'] or session['allow'] != before['grants']
                or session['status'] != 'active' or session['control'] != 'agent'
                or {k: window.get(k) for k in IDENTITY} != before['identity']
                or not service.native.guard or not service.native.guard.check().get('ok')):
            return False
        task = service.laya_tasks.get((session['id'], int(window['windowId'])))
        if not task or task.driver.task_id != value['taskId']:
            return False
        saved = json.loads((service.directory / 'tasks' / (value['taskId'] + '.json')).read_text(encoding='utf-8'))
        summary = task.driver.summary()
        rows = [row for row in summary['steps'] if row.get('dispatched')]
        if (saved != receipt(value) or session.get('layaDrive') != summary
                or any(value.get(key) != item for key, item in summary.items())
                or summary['totalSteps'] != len(rows)
                or summary['layaSteps'] != sum(row.get('decidedBy') == 'laya' and row.get('verified') is True for row in rows)
                or task.driver.goal != args['goal'] or task.inputs != args.get('inputs', {}) or task.expect != args['expect']):
            return False
        if args.get('learnOnly') is True:
            return value['status'] == 'watching' and not rows
        if args.get('allowModel') is not True and any(row.get('decidedBy') == 'agent' for row in rows):
            return False
        if value['status'] == 'complete':
            return value.get('ok') is True and all(row.get('verified') is True for row in rows) and task.verify(args['expect'])
        # A nondispatched abstention is an observed safe handoff; the caller's
        # separate CL goal still requires the native expected state to succeed.
        return value['status'] in {'agent_required', 'owner_required'} and not rows and value.get('ok') is False


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []
    def bind(arguments, value, previous):
        return 'cua:' + str(previous['sessionId']) + ':' + str(arguments['window_id']) + ':task'
    def check(arguments, value, previous):
        try:
            return _check(protocol, arguments, value, previous)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, TimeoutError):
            return False
    return [{'name': 'effect-neyvia-cua-task-run', 'observer': True, 'effect': True,
             'subjectKey': 'cua:' + str(args.get('sessionId')) + ':' + str(args.get('window_id')) + ':task',
             'bindSubject': bind, 'observerTool': 'neyvia.cua.verify+agent-desktop-guard+persisted-task-receipt',
             'subject': deepcopy(args), 'expectation': 'Fresh pinned app, intact grant/isolation, persisted attributed steps and stable native goal',
             'check': check}]
