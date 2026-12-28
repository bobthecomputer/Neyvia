"""CL memory mutations require exact fresh scoped owner postconditions."""
from __future__ import annotations
from ..cue_memory import CueMemoryStore, agent_context, claim_fields, fingerprint, writes_active

SUPPORTED = {'neyvia.memory.remember', 'neyvia.memory.correct', 'neyvia.memory.forget'}


def readonly(name, args):
    if name in {'neyvia.memory.list', 'neyvia.memory.inspect', 'neyvia.memory.recall',
                'neyvia.memory.ladder', 'neyvia.memory.done_before', 'neyvia.memory.project', 'neyvia.memory.compaction'}:
        return True
    return False if name in SUPPORTED else None


def owner(protocol):
    # The same agent scope neyvia_memory_tools.call writes with.
    return CueMemoryStore(agent_context(getattr(protocol.gateway, 'memory_context', None)))


def snapshot_for(protocol, name, args):
    if name not in SUPPORTED:
        return None
    store = owner(protocol)
    previous = store.inspect(args['id']) if 'id' in args else None
    if previous is None and name.endswith('.remember') and args.get('factSource'):
        previous = next((row for row in store.snapshot(include_pending=True, limit=10000)['memories']
                         if row['key'].casefold() == args.get('key', '').casefold()), None)
    if name.endswith('.forget') and previous:
        previous = {key: previous[key] for key in ('id', 'revision', 'status')}
    return {'generation': store.generation(), 'previous': previous}


def _conflicts(row):
    # Where the other statement's chat ran is the store's own note, not something the call said.
    return [{key: value for key, value in item.items() if key != 'places'} for item in row.get('conflicts') or []]


def checks_for(protocol, name, args):
    from ..neyvia_memory_tools import shown_after_write
    if name not in SUPPORTED:
        return []
    def check(arguments, value, before):
        if not isinstance(value, dict) or not isinstance(value.get('memory'), dict):
            return False
        store = owner(protocol)
        reported = value['memory']
        fresh = store.inspect(reported['id'])
        visible = fresh
        if store.context.channel == 'provider' and fresh['status'] != 'deleted':
            visible = shown_after_write(store.context, fresh)
        if visible != reported or store.generation() != value['generation']:
            return False
        if value.get('replayed'):
            return fresh['status'] == 'deleted' if name.endswith('.forget') else fresh['status'] != 'deleted'
        if value['generation'] != before['generation'] + 1:
            return False
        if name.endswith('.forget'):
            return fresh['id'] == arguments['id'] and fresh['revision'] == arguments['expectedRevision'] + 1 and set(fresh) == {'id', 'revision', 'status', 'updatedAt'} and fresh['status'] == 'deleted'
        fields = claim_fields({**arguments, 'exportPolicy': arguments.get('exportPolicy', 'provider')})
        if before['previous'] and fields.get('kind') == 'fact':
            from ..memory_facts import bind, reconcile
            candidate_fields = {**fields, 'observedAt': fields.get('observedAt', reported['updatedAt'])}
            candidate = {**fields, **bind(store.context, candidate_fields)}
            expected = reconcile(before['previous'], candidate)
            if any(fresh.get(key) != expected.get(key) for key in
                   ('content', 'factSource', 'observedAt', 'freshnessRule', 'verification')):
                return False
            if _conflicts(fresh) != _conflicts(expected):
                return False
            return fresh['id'] == before['previous']['id'] and fresh['revision'] == before['previous']['revision'] + 1
        if any(fresh.get(key) != val for key, val in fields.items()):
            return False
        if name.endswith('.correct'):
            return fresh['id'] == arguments['id'] and fresh['revision'] == arguments['expectedRevision'] + 1 and fresh['supersedes']['hash'] == fingerprint(before['previous'])
        return fresh['revision'] == 1 and fresh['status'] == ('active' if writes_active(store.context) else 'pending')
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True,
             'subjectKey': 'memory:' + str(args.get('id') or args.get('requestId')), 'observerTool': 'fresh-scoped-memory-store',
             'bindSubject': lambda arguments, value, before: 'memory:' + value['memory']['id'],
             'subject': {'id': args.get('id'), 'requestId': args.get('requestId')},
             'expectation': 'Exact persisted revision and claims, or content-free deletion', 'check': check}]
