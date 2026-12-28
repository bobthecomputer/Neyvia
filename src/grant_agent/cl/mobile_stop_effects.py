"""CL effect family for Mobile Studio's Stop (plan 37 B15, neyvia.mobile.stop).

mobile.stop is observed through the job as mobile.status lists it, reread after the action: the job was running
before, it reads stopped now, its worker thread ended, and every program the stop ended (pid plus start time, so never
a reused pid) is gone. The action's own answer only names what it ended.
"""
from __future__ import annotations

SUPPORTED = {'neyvia.mobile.stop'}


def readonly(name, args):
    return None


def _service(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def snapshot_for(protocol, name, args):
    from ..neyvia_mobile_studio import job_record
    row = job_record(_service(protocol), str(args.get('job') or ''))
    return {'status': row.get('status') if row else None}


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, before):
        from ..neyvia_mobile_studio import _alive, _threads, job_record
        identity = str(arguments.get('job') or '')
        if not isinstance(value, dict) or value.get('ok') is not True or (before or {}).get('status') != 'running':
            return False
        row = job_record(_service(protocol), identity)
        thread = _threads.get(identity)
        return (bool(row) and row.get('status') == 'stopped' and value.get('workerEnded') is True
                and (thread is None or not thread.is_alive())
                and not any(_alive(ended) for ended in row.get('killed') or []))

    return [{'name': 'mobile-stop-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'mobile-job:' + str(args.get('job') or ''), 'subject': {'job': args.get('job')},
             'observerTool': 'neyvia.mobile.status',
             'expectation': 'The job reads stopped, its worker ended and every program it started is gone',
             'check': verify}]
