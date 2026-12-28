"""CL effect family for neyvia.update.* (Apply update, grant_agent.neyvia_apply).

update.status is a read. apply and rollback start a detached worker; the effect is observed in the job file that
worker writes (the same file the Settings button and update.status read): a new job of the asked action, or, for
stopWaiting / restartNow, the request file the waiting worker honours (or a job already past waiting).
"""
from __future__ import annotations

import time

READS = {'neyvia.update.status'}
SUPPORTED = {'neyvia.update.apply', 'neyvia.update.rollback'}
SETTLE_SECONDS = 20.0  # the worker is its own process; its first write takes a moment


def readonly(name, args):
    return True if name in READS else None


def _job_folder(protocol):
    from .. import neyvia_apply as engine
    backend = type('Root', (), {'root': protocol.gateway.root})()
    return engine.state_dir(engine._source_of(backend), engine._own_port())


def snapshot_for(protocol, name, args):
    from ..neyvia_apply import read_json
    job = read_json(_job_folder(protocol) / 'apply.json')
    return {'startedAt': float(job.get('startedAt') or 0), 'stage': job.get('stage')}


def verify(protocol, name, args, value, before):
    from ..neyvia_apply import read_json
    folder = _job_folder(protocol)
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        job = read_json(folder / 'apply.json')
        if args.get('stopWaiting'):
            done = value.get('cancelling') and ((folder / 'apply-cancel').exists() or job.get('stage') != 'waiting')
        elif args.get('restartNow'):
            done = value.get('restartingNow') and ((folder / 'apply-resume-now').exists() or job.get('stage') != 'waiting')
        else:
            action = 'rollback' if name == 'neyvia.update.rollback' else 'apply'
            done = (value.get('started') and job.get('action') == action
                    and float(job.get('startedAt') or 0) > before['startedAt'])
        if done or time.monotonic() > deadline:
            return bool(done)
        time.sleep(0.25)


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (protocol.scope is not None and 'neyvia.update.status' not in protocol.scope):
        return []
    subject = name + ':' + ('stopWaiting' if args.get('stopWaiting') else 'restartNow' if args.get('restartNow') else 'start')
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True, 'subjectKey': subject,
             'bindSubject': lambda arguments, value, previous: subject + ':' + str((value.get('job') or {}).get('startedAt') or ''),
             'observerTool': 'neyvia.update.status', 'subject': dict(args),
             'expectation': 'The Apply update job file shows a new job of the asked action, or the waiting job took the stop or restart-now request',
             'check': lambda arguments, value, previous: verify(protocol, name, arguments, value, previous)}]
