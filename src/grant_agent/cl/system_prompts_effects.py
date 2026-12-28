"""CL favourite system prompt actions are checked against the PC's favourites file and the Chat prompt on disk."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from .. import system_prompt_favourites as fav
from ..agent_prompt_library import DEFAULT_ROLES, compiled_role_prompt

SUPPORTED = {'neyvia.system_prompts.save', 'neyvia.system_prompts.use', 'neyvia.system_prompts.remove'}
READS = {'neyvia.system_prompts.list', 'neyvia.system_prompts.read'}


def readonly(name, args):
    return True if name in READS else None


def _root(protocol):
    return Path(protocol.gateway.root)


def snapshot_for(protocol, name, args):
    data = fav._load(_root(protocol))
    return {'ids': [row['id'] for row in data['items']], 'dismissed': list(data.get('dismissed') or [])}


def verify(protocol, name, args, value, before):
    root = _root(protocol)
    data = fav._load(root)
    items = {row['id']: row for row in data['items']}
    if name == 'neyvia.system_prompts.save':
        saved = items.get((value.get('saved') or {}).get('id'))
        if not saved or saved['name'] != str(args.get('name') or '').strip() or saved['hash'] != fav._hash(saved['text']):
            return False
        if args.get('text') is not None:
            return saved['text'] == fav._clean(args['text'])
        return args.get('id') is None or saved['id'] == args['id'] or saved['id'] not in before['ids']
    if name == 'neyvia.system_prompts.use':
        chat = compiled_role_prompt(root, 'chat')
        if args.get('default'):
            return value.get('applied') == 'default' and chat.endswith(DEFAULT_ROLES['chat'])
        item = items.get(args.get('id'))
        return bool(item) and value.get('applied') == item['id'] and chat == item['text']
    identity = args.get('id')
    if str(identity).startswith('past-'):
        return len(data.get('dismissed') or []) > len(before['dismissed']) and all(row['id'] != identity for row in fav._past_prompts(root, data))
    return identity in before['ids'] and identity not in items


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (protocol.scope is not None and 'neyvia.system_prompts.list' not in protocol.scope):
        return []
    subject = name + ':' + str(args.get('id') or args.get('name') or ('default' if args.get('default') else ''))
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True,
             'subjectKey': subject,
             'bindSubject': lambda arguments, value, previous: name + ':' + str((value.get('saved') or {}).get('id') or value.get('applied') or value.get('removed')),
             'observerTool': 'neyvia.system_prompts.list', 'subject': deepcopy(args),
             'expectation': 'The favourites file and the Chat prompt on disk match the exact favourite saved, used or removed',
             'check': lambda arguments, value, previous: verify(protocol, name, arguments, value, previous)}]
