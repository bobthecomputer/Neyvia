"""CL effect family for the sidebar's Tidy (archive stale chats into Fallen leaves) and its undo.

sidebar.tidy with dryRun (or without confirmed=true) is a read (frontier_effects.readonly). A confirmed tidy and
undoLast=true are observed through what they change, read again from the owning UI bus after the action: the chats the
tidy reported archived are archived now and were not before, its undo record lists exactly them, and every other chat's
saved row is untouched; an undo un-archives exactly the chats of the last tidy that were still archived, clears that
record, and leaves every other row alone. The action's own answer only names the subject.

sidebar.receipt (the saved record of one Sort into folders, or of its undo) is a read.
"""
from __future__ import annotations

from copy import deepcopy

SUPPORTED = {'neyvia.sidebar.tidy'}


def readonly(name, args):
    return True if name == 'neyvia.sidebar.receipt' else None


def _bus(protocol):
    from ..ui_command_bus import bus_for
    return bus_for(protocol.gateway.root)


def snapshot_for(protocol, name, args):
    bus = _bus(protocol)
    return {'sessions': deepcopy(bus.get('sessions', {})), 'last': deepcopy(bus.get('cleanupLastArchive'))}


def _verify(protocol, arguments, value, before):
    if not isinstance(value, dict) or value.get('ok') is not True or not isinstance(before, dict):
        return False
    bus = _bus(protocol)
    sessions, earlier = bus.get('sessions', {}), before['sessions']
    if arguments.get('undoLast') is True:
        restored = value.get('restored')
        last = (before.get('last') or {}).get('archived', [])
        if value.get('status') != 'restored' or not isinstance(restored, list) or not set(restored) <= set(last):
            return False
        if bus.get('cleanupLastArchive') is not None:
            return False
        changed = set(restored)
        if any(earlier.get(sid, {}).get('archived') is not True or sessions.get(sid, {}).get('archived') is not False for sid in changed):
            return False
        # A chat of the last tidy that the person had already restored stays as it is.
    else:
        archived = value.get('archived')
        if value.get('status') != 'completed' or value.get('dryRun') is not False or not isinstance(archived, list):
            return False
        changed = set(archived)
        if any(earlier.get(sid, {}).get('archived') is True or sessions.get(sid, {}).get('archived') is not True for sid in changed):
            return False
        protected = {row.get('id') for row in value.get('protected') or []}
        if changed & protected:
            return False
        last = bus.get('cleanupLastArchive')
        if archived and (not isinstance(last, dict) or last.get('archived') != archived):
            return False
        if not archived and last != before.get('last'):
            return False
    for sid in set(sessions) | set(earlier):
        if sid in changed:
            if {k: v for k, v in sessions.get(sid, {}).items() if k != 'archived'} != {k: v for k, v in earlier.get(sid, {}).items() if k != 'archived'}:
                return False
        elif sessions.get(sid) != earlier.get(sid):
            return False
    return True


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (args.get('undoLast') is not True and (args.get('dryRun') is True or args.get('confirmed') is not True)):
        return []
    undo = args.get('undoLast') is True
    return [{'name': 'effect-sidebar-' + ('tidy-undo' if undo else 'tidy'), 'observer': True, 'effect': True, 'deferred': False,
             # One subject with sort preview/confirm/undo: each rewrites the shared sessions record, so the latest
             # verified transition supersedes the earlier one instead of failing a later call in the same session.
             'subjectKey': 'neyvia.sidebar:sessions',
             'subject': {key: args[key] for key in ('confirmed', 'undoLast') if key in args},
             'observerTool': 'durable-ui-bus',
             'expectation': ('Exactly the chats of the last tidy that were still archived are back, its record is cleared, nothing else changed'
                             if undo else 'Exactly the reported chats are archived now and in the tidy\'s undo record, nothing else changed'),
             'check': lambda arguments, value, previous: _verify(protocol, arguments, value, previous)}]
