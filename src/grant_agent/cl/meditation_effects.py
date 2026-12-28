"""CL sealed-rooms runs are checked against the run record the engine keeps, read fresh after the call."""
from __future__ import annotations

from copy import deepcopy

SUPPORTED = {'neyvia.meditation.run'}


def readonly(name, args):
    return True if name in {'neyvia.meditation.read', 'neyvia.meditation.check'} else None


def snapshot_for(protocol, name, args):
    return None


def verify(protocol, name, args, value, before):
    from .. import meditation
    from ..chat_sharing import clean
    run_id = (value or {}).get('runId')
    record = meditation.read(protocol.gateway.root, run_id) if run_id else None
    return bool(record) and record.get('task') == clean(str(args.get('task') or '').strip()) and record.get('state') in {'running', 'done'}


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (protocol.scope is not None and 'neyvia.meditation.read' not in protocol.scope):
        return []
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True,
             'subjectKey': name + ':' + str(args.get('task', ''))[:80],
             'bindSubject': lambda arguments, value, previous: name + ':' + str((value or {}).get('runId')),
             'observerTool': 'neyvia.meditation.read', 'subject': deepcopy(args),
             'expectation': 'A fresh read of the run record has the same task and is running or done',
             'check': lambda arguments, value, previous: verify(protocol, name, arguments, value, previous)}]
