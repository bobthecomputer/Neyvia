"""CL effect family for live teams (neyvia.team.*, team_room.py): every write lands in the team record
``.neyvia/teams/<id>/team.json``, so the check re-reads that record after the call.

  team.start    the record exists with the asked goal and every asked role
  team.post     the record's revision reached the one the call returned, and the artifact / note it made is there
  team.direct   the record's revision reached the returned one and its newest direction is the director's
  team.join     the role names the calling chat
  team.finish   the record is done with the summary given

team.board and team.check are reads.
"""
from __future__ import annotations

from copy import deepcopy

SUPPORTED = {'neyvia.team.start', 'neyvia.team.post', 'neyvia.team.direct', 'neyvia.team.join', 'neyvia.team.finish'}
READS = {'neyvia.team.board', 'neyvia.team.check'}


def readonly(name, args):
    if name in READS:
        return True
    if name in SUPPORTED:
        return False
    return None


def snapshot_for(protocol, name, args):
    return None


def verify(protocol, name, args, value):
    from .. import team_room
    value = value or {}
    team_id = value.get('teamId') or args.get('teamId')
    try:
        team = team_room.load(protocol.gateway.root, team_id) if team_id else None
    except ValueError:
        team = None
    if not team:
        return False
    if name == 'neyvia.team.start':
        asked = {str(r.get('role') or '').lower() for r in args.get('roles') or []}
        return team['goal'] == ' '.join(str(args.get('goal') or '').split()) and asked <= set(team['roles'])
    if name == 'neyvia.team.post':
        made_artifact = not args.get('artifact') or (value.get('artifact') or {}).get('id') in {a['id'] for a in team['artifacts']}
        made_note = not args.get('note') or (value.get('note') or {}).get('id') in {n['id'] for n in team['notes']}
        return team['rev'] >= int(value.get('rev') or 0) > 0 and made_artifact and made_note
    if name == 'neyvia.team.direct':
        return team['rev'] >= int(value.get('rev') or 0) > 0 and bool(team['directions']) and team['directions'][-1]['by'] == 'director'
    if name == 'neyvia.team.join':
        role = team['roles'].get(str(args.get('role') or '').lower()) or {}
        return bool((role.get('member') or {}).get('sessionId'))
    if name == 'neyvia.team.finish':
        return team['state'] == 'done' and team.get('summary') == ' '.join(str(args.get('summary') or '').split())[:2000]
    return False


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (protocol.scope is not None and 'neyvia.team.board' not in protocol.scope):
        return []
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True,
             'subjectKey': name + ':' + str(args.get('teamId') or args.get('goal') or '')[:80],
             'bindSubject': lambda arguments, value, previous: name + ':' + str((value or {}).get('teamId') or arguments.get('teamId')),
             'observerTool': 'neyvia.team.board', 'subject': deepcopy(args),
             'expectation': 'A fresh read of the team record shows what the call says it wrote',
             'check': lambda arguments, value, previous: verify(protocol, name, arguments, value)}]
