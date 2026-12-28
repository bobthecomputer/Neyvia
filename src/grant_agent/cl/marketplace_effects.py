"""CL effect family for the app/mod store (source_marketplace.py, plan 37 B17/B18).

marketplace.list/get/read are reads. Every writer is observed through a fresh read of the store's own catalog after
the action, never through its answer: set through the item's state (and, for a built-in mod, the saved on/off list
module_plugins dispatches from), install and update through the recorded version whose saved copy still hashes to it,
remove through the source copy being gone (a built-in fallback may remain), rollback through the current and previous versions having swapped.
The action's answer only locates the subject. update(preview=true) changes nothing and is classified read-only.
"""
from __future__ import annotations

SUPPORTED = {'neyvia.marketplace.set', 'neyvia.marketplace.install', 'neyvia.marketplace.reinstall', 'neyvia.marketplace.update',
             'neyvia.marketplace.remove', 'neyvia.marketplace.rollback', 'neyvia.marketplace.restore'}
EXPECTATIONS = {
    'neyvia.marketplace.set': 'A fresh catalog read reports the item on or off as asked, and a module read agrees',
    'neyvia.marketplace.install': 'A fresh catalog read lists the item at the installed version, its saved copy intact',
    'neyvia.marketplace.reinstall': 'A fresh catalog read lists the same pinned version with its saved copy restored',
    'neyvia.marketplace.update': 'A fresh catalog read lists the item at the new version, its saved copy intact',
    'neyvia.marketplace.remove': 'A fresh catalog read no longer lists the installed source copy; a built-in fallback may remain',
    'neyvia.marketplace.rollback': 'A fresh catalog read lists the earlier version as current and the newer one as previous',
    'neyvia.marketplace.restore': 'A fresh catalog read lists the saved removed version switched off, intact, with its earlier version retained',
}


def readonly(name, args):
    if name in {'neyvia.marketplace.list', 'neyvia.marketplace.get', 'neyvia.marketplace.read'}:
        return True
    # The module map's reads (neyvia_modules.py): `source` returns one file a module owns, exactly, and writes nothing.
    # Its verb isn't in the protocol's read-verb list, so without this it was treated as a mutation and refused as a goal observer.
    if name in {'neyvia.modules.list', 'neyvia.modules.get', 'neyvia.modules.source', 'neyvia.modules.validate'}:
        return True
    if name == 'neyvia.marketplace.update' and args.get('preview') is True:
        return True
    return None


def _market(protocol):
    from ..source_marketplace import SourceMarketplace
    return SourceMarketplace(protocol.gateway.root)


def _fresh(market, identity):
    """The item as the store reads it now: an installed item, a built-in mod, or None."""
    item = market._load()['items'].get(identity)
    if item:
        return market._project(item)
    if identity in market.bundled_mods():
        return market._bundled_row(identity)
    return None


def snapshot_for(protocol, name, args):
    identity = str(args.get('id') or '')
    if name == 'neyvia.marketplace.restore':
        market = _market(protocol)
        removed = market._load().get('removed', {}).get(identity) or {}
        return {'removed': {key: removed.get(key) for key in ('version', 'previousVersion', 'pin')}}
    return {'item': _fresh(_market(protocol), identity) if identity else None}


def checks_for(protocol, name, args):
    market = _market(protocol)

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or value.get('ok') is not True:
            return False
        identity = str(arguments.get('id') or (value.get('item') or {}).get('id') or value.get('removed') or '')
        fresh = _fresh(market, identity)
        if name == 'neyvia.marketplace.remove':
            return fresh is None or fresh.get('origin') == 'bundled'
        if fresh is None:
            return False
        if name == 'neyvia.marketplace.set':
            wanted = 'active' if arguments.get('enabled') is True else 'disabled'
            if fresh['state'] != wanted:
                return False
            if fresh.get('origin') == 'bundled':
                return (identity in market.bundled_disabled()) is (wanted == 'disabled')
            return True
        if name == 'neyvia.marketplace.reinstall':
            before = (previous or {}).get('item') or {}
            return (fresh.get('version') == before.get('version') == (value.get('item') or {}).get('version')
                    and (fresh.get('pin') or {}).get('commit') == (before.get('pin') or {}).get('commit')
                    and fresh['state'] != 'integrity-blocked')
        if name == 'neyvia.marketplace.restore':
            before = (previous or {}).get('removed') or {}
            return (bool(before.get('version')) and fresh.get('version') == before['version']
                    and fresh.get('previousVersion') == before.get('previousVersion')
                    and fresh.get('pin') == before.get('pin')
                    and fresh['state'] in {'disabled', 'incompatible'} and fresh.get('enabled') is False
                    and identity not in market._load().get('removed', {}))
        if name in {'neyvia.marketplace.install', 'neyvia.marketplace.update'}:
            answered = (value.get('item') or {}).get('version')
            return bool(answered) and fresh.get('version') == answered and fresh['state'] != 'integrity-blocked'
        if name == 'neyvia.marketplace.rollback':
            before = (previous or {}).get('item') or {}
            return (fresh.get('version') == value.get('toVersion') == before.get('previousVersion')
                    and fresh.get('previousVersion') == value.get('fromVersion') == before.get('version')
                    and fresh['state'] != 'integrity-blocked')
        return False

    identity = str(args.get('id') or args.get('source') or '')
    return [{'name': 'marketplace-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'marketplace-item:' + identity, 'subject': {key: args[key] for key in ('id', 'source', 'enabled') if key in args},
             'observerTool': 'neyvia.marketplace.get', 'expectation': EXPECTATIONS[name], 'check': verify}]
