"""Neyvia tool surface shared by native, Codex, Claude Code and mods."""
from pathlib import Path

TEXT = {'type': 'string', 'minLength': 1}
DEFINITIONS = [
    ('scoreboard.show', 'Is Neyvia getting better at turning intent into finished work? Read the twelve plain-word scoreboard rows, all thirteen SPEC metrics, evidence and a dismissible chat card. Missing evidence says not measured yet.', {'run': TEXT}, []),
    ('scoreboard.blind', 'Run a blind same-model comparison on this PC, show its comparison cards, record a card reply, or reveal after the person picked every complete pair. Generation uses the exact requested Codex model and Neyvia loop versus bare; model-judge picks stay separate.',
     {'action': {'type': 'string', 'enum': ['start', 'cards', 'pick', 'reveal']}, 'run': TEXT,
      'tasks': {'type': 'array', 'minItems': 1, 'items': {'type': 'object', 'properties': {
          'prompt': TEXT, 'fixture': TEXT, 'output': TEXT, 'effort': TEXT}, 'required': ['prompt', 'fixture', 'output'], 'additionalProperties': False}},
      'model': TEXT, 'seed': {'type': 'integer'}, 'reply': TEXT,
      'judge': TEXT, 'judgeKind': {'type': 'string', 'enum': ['human', 'model']}}, ['action', 'run']),
]


def call(service, name, args):
    if name == 'scoreboard.show':
        from . import show
        value = show(Path(__file__).resolve().parents[3], state_root=service.bus.root)
        if args.get('run'):
            from .blind import inspect
            value['blind'] = inspect(args['run'])
        return value
    if name == 'scoreboard.blind':
        from . import blind
        action, folder = args['action'], Path(args['run']).expanduser().resolve()
        if action == 'start':
            return blind.start(args['tasks'], args['model'], folder, seed=args.get('seed'))
        if action == 'cards':
            return blind.cards(folder)
        if action == 'pick':
            return blind.pick(folder, args['reply'], judge=args.get('judge', 'owner'), judge_kind=args.get('judgeKind', 'human'))
        if action == 'reveal':
            return blind.reveal(folder)
    raise KeyError(name)


def mcp_tools():
    return [{'name': 'neyvia.' + name, 'title': name, 'description': description,
             'inputSchema': {'type': 'object', 'properties': props, 'required': required},
             'annotations': {'readOnlyHint': name == 'scoreboard.show', 'destructiveHint': False}}
            for name, description, props, required in DEFINITIONS]
