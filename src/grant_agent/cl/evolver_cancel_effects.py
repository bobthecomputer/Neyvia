"""CL effect family for the Evolver's Stop (plan 37 B9, neyvia_evolver.cancel).

evolver.cancel is observed through the persisted job, reread after the action: the job reads cancelled and the worker
process that ran it (this module's --worker child, matched by its command line, never a reused PID) is gone. The
action's own answer only locates the job.
"""
from __future__ import annotations

SUPPORTED = {'neyvia.evolver.cancel'}


def readonly(name, args):
    return None


def snapshot_for(protocol, name, args):
    from ..neyvia_evolver import job
    try:
        saved = job(protocol.gateway.root, args.get('requestId'))['job']
    except ValueError:
        return {'state': None, 'pid': None}
    return {'state': saved['state'], 'pid': saved.get('pid')}


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, before):
        from ..neyvia_evolver import _worker_process, job
        if not isinstance(value, dict) or value.get('ok') is not True or (before or {}).get('state') not in {'queued', 'running'}:
            return False
        try:
            saved = job(protocol.gateway.root, arguments.get('requestId'))['job']
        except ValueError:
            return False
        return saved['state'] == 'cancelled' and _worker_process(saved.get('pid')) is None

    return [{'name': 'evolver-cancel-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'evolver-job:' + str(args.get('requestId') or ''), 'subject': {'requestId': args.get('requestId')},
             'observerTool': 'neyvia.evolver.job', 'expectation': 'The job reads cancelled and its worker process is gone',
             'check': verify}]
