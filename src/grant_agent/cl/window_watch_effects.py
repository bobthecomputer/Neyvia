"""Verify stream rules and private control effects against fresh observations."""
import hashlib
import json
from .effects import _call

SUPPORTED = {'neyvia.perception.watch_rules', 'neyvia.perception.act'}
READ = 'neyvia.perception.watch_read'


def readonly(name, args):
    return True if name in {'neyvia.perception.watch', READ, 'neyvia.perception.surface', 'neyvia.perception.until'} else None


def snapshot_for(protocol, name, args):
    if name == 'neyvia.perception.act':
        # The private driver takes its own before and after at the point of input.
        # changed() performs the independent read needed by the CL host.
        return None
    return _call(protocol, READ, {'watch': args['watch'], 'limit': 1})['revision']


def _field_matches(current, field, delta):
    if field in {"text", "value"} and isinstance(delta, dict) and "sha256" in delta:
        return isinstance(current, str) and hashlib.sha256(current.encode()).hexdigest() == delta["sha256"]
    return current == delta


def checks_for(protocol, name, args):
    if name == 'neyvia.perception.act':
        def changed(arguments, value, before):
            surface = arguments['surface']
            def read(target):
                return _call(protocol, 'neyvia.perception.surface', {'surface': target}).get('state')
            if value.get("windowHandle"):
                # The input may rename its window, open a dialog or close its
                # window. The desktop keeps the same control and window IDs.
                now = read("desktop")
                if not now:
                    return False
                header = now.get(value["windowHandle"])
                now["surface"] = header or {**now["surface"], "closed": True}
            else:
                now = read(surface)
                if not now:
                    return False
            if arguments['action'] in {'type','select'} and 'value' in arguments:
                return now.get(arguments['control'], {}).get('value') == arguments['value']
            for line in value.get('lines', []):
                if line.startswith('D - ') and line[4:] not in now:
                    return True
                if line.startswith('D ') and not line.startswith('D - '):
                    key, fields = line.removeprefix('D ').removeprefix('+ ').split(' ', 1)
                    if key in now and all(_field_matches(now[key].get(k), k, v) for k,v in json.loads(fields).items()):
                        return True
            return False
        return [{'name': 'observed-control-effect', 'observer': True, 'effect': True, 'deferred': False,
                 'subjectKey': args['surface'] + ':' + args['control'], 'subject': {'surface': args['surface']},
                 'observerTool': 'neyvia.perception.surface', 'expectation': 'Read the private surface after dispatch',
                 'check': changed}]
    def verify(arguments, value, before):
        now = _call(protocol, READ, {'watch': arguments['watch'], 'limit': 1})
        return (now['watch'] == arguments['watch'] and now['rules'] == arguments['rules']
                and now['revision'] == value['revision'] == before + 1)
    return [{'name': 'installed-watch-rules', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'rules:' + args['watch'], 'subject': {'watch': args['watch']},
             'observerTool': READ, 'expectation': 'The same watch holds exactly the replacement rules',
             'check': verify}]
