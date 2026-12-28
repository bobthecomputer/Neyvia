"""CL effect family for What's running › Switched on and Remove (plan 37, agents_switched_on.py).

agents.switched_on is a read. Every writer is observed through what it changes, reread after the action: switch through
the owner's own report in a fresh switched_on read (the item is gone or reports the requested on/off), dismiss through
the rebuilt overview (the row is out of the list and under Removed: a stored Remove, or an Autopilot run its owner
marked dismissed), restore through the stored Remove (the row is no longer held out). The action's own answer only
locates the subject.
"""
from __future__ import annotations

SUPPORTED = {'neyvia.agents.switch', 'neyvia.agents.dismiss', 'neyvia.agents.restore'}
OBSERVERS = {'neyvia.agents.switch': 'neyvia.agents.switched_on', 'neyvia.agents.dismiss': 'neyvia.agents.overview',
             'neyvia.agents.restore': 'neyvia.agents.overview'}
EXPECTATIONS = {
    'neyvia.agents.switch': 'A fresh read of the owners no longer lists the item, or lists it with the requested on/off',
    'neyvia.agents.dismiss': 'The rebuilt What\'s running no longer lists the row and lists it under Removed',
    'neyvia.agents.restore': 'No Remove is stored for the row any more',
}


def readonly(name, args):
    return True if name == 'neyvia.agents.switched_on' else None


def _service(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def _item(service, identity):
    from ..agents_switched_on import switched_on
    return next((item for item in switched_on(service)['items'] if item['id'] == identity), None)


def _removed(service):
    from ..agents_switched_on import _read_removed
    return _read_removed(service)


def snapshot_for(protocol, name, args):
    service = _service(protocol)
    identity = str(args.get('id') or '')
    if name == 'neyvia.agents.switch':
        item = _item(service, identity)
        return {'on': None if item is None else bool(item['on'])}
    return {'removed': identity in _removed(service)}


def checks_for(protocol, name, args):
    service = _service(protocol)

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or value.get('ok') is not True:
            return False
        identity = str(arguments.get('id') or '')
        if name == 'neyvia.agents.switch':
            wanted = bool(arguments.get('on', False))
            item = _item(service, identity)
            return (item is None and not wanted) or (item is not None and bool(item['on']) == wanted)
        if name == 'neyvia.agents.dismiss':
            from ..agents_overview import overview
            graph = overview(service)
            return (any(row.get('id') == identity for row in graph.get('removed') or [])
                    and not any(row.get('id') == identity for row in graph.get('nodes') or []))
        if name == 'neyvia.agents.restore':
            return identity not in _removed(service)
        return False

    subject = ('agents-item:' if name == 'neyvia.agents.switch' else 'agents-row:') + str(args.get('id') or '')
    return [{'name': 'agents-manage-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'subject': {key: args[key] for key in ('id', 'on') if key in args},
             'observerTool': OBSERVERS[name], 'expectation': EXPECTATIONS[name], 'check': verify}]
