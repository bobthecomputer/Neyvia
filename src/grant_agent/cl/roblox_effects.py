"""CL effect family for Roblox Studio (neyvia.roblox.*, roblox_studio.py): every write lands in a place, model or file
tree on disk, so the check re-reads it after the call.

  roblox.new       the place file exists, parses, and has a spawn and a goal
  roblox.export    the manifest lists every script file the call returned, and each file exists
  roblox.build     the built place parses and hashes to the sha256 the call returned
  roblox.asset     export: the .rbxmx exists and parses; import: every added instance is in the place
  roblox.tune      a fresh reach check of the place shows the unreachable list the call returned
  roblox.playtest  a played test left its receipt next to the place; a test that did not run wrote nothing
  roblox.project   the built place parses and its short hash is the one the call returned
  roblox.studio_test  the run folder holds the receipt the call returned, and every screenshot it lists (and the
                      contact sheet) exists

roblox.check, roblox.read, roblox.receipt and roblox.contracts are reads.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

SUPPORTED = {'neyvia.roblox.new', 'neyvia.roblox.export', 'neyvia.roblox.build', 'neyvia.roblox.asset',
             'neyvia.roblox.tune', 'neyvia.roblox.playtest', 'neyvia.roblox.project', 'neyvia.roblox.studio_test'}
READS = {'neyvia.roblox.check', 'neyvia.roblox.contracts', 'neyvia.roblox.read', 'neyvia.roblox.receipt',
         'neyvia.roblox.status', 'neyvia.roblox.judge'}


def readonly(name, args):
    if name in READS:
        return True
    if name in SUPPORTED:
        return False
    return None


def snapshot_for(protocol, name, args):
    return None


def verify(protocol, name, args, value):
    from .. import roblox_studio as rs
    value = value or {}
    try:
        if name == 'neyvia.roblox.new':
            place = rs.Place.load(value['place'])
            return place.find('Workspace/Level/Goal') is not None and any(i.get('class') == 'SpawnLocation' for _, i in place.walk())
        if name == 'neyvia.roblox.export':
            folder = Path(value['folder'])
            listed = {row['file'] for row in json.loads((folder / 'neyvia-roblox.json').read_text(encoding='utf-8'))['scripts']}
            return set(value.get('files') or []) <= listed and all((folder / file).is_file() for file in listed)
        if name == 'neyvia.roblox.build':
            return rs.Place.load(value['place']).sha256() == value['sha256']
        if name == 'neyvia.roblox.asset':
            if value.get('model'):
                return rs.Place.load(value['model']).find(str(args.get('instance') or '').split('/')[-1]) is not None
            place = rs.Place.load(value['place'])
            return all(place.find(path) is not None for path in value.get('added') or [])
        if name == 'neyvia.roblox.tune':
            return rs.reach(rs.Place.load(value['place']))['unreachable'] == value['after']['unreachable']
        if name == 'neyvia.roblox.project':
            return not value.get('place') or rs.Place.load(value['place']).sha256()[:16] == value.get('sha256')
        if name == 'neyvia.roblox.studio_test':
            # The compact answer lists shot file names in the receipt's folder; detail=true lists shot rows with paths.
            folder = Path(value['receipt']).parent
            files = [Path(s['path']) if isinstance(s, dict) else folder / s for s in value.get('shots') or []
                     if (isinstance(s, dict) and s.get('path')) or (isinstance(s, str) and not s.endswith(')'))]
            return Path(value['receipt']).is_file() and all(f.is_file() for f in files)                 and (not value.get('contact') or Path(value['contact']).is_file())
        if name == 'neyvia.roblox.playtest':
            return value.get('status') != 'played' or Path(value['receipt']).is_file()
    except (KeyError, OSError, ValueError, TypeError):
        return False
    return False


def checks_for(protocol, name, args):
    if name not in SUPPORTED or (protocol.scope is not None and 'neyvia.roblox.check' not in protocol.scope):
        return []
    return [{'name': 'effect-' + name.replace('.', '-'), 'observer': True, 'effect': True,
             'subjectKey': name + ':' + str(args.get('place') or args.get('folder') or args.get('project') or '')[:120],
             'bindSubject': lambda arguments, value, previous: name + ':' + str((value or {}).get('place') or (value or {}).get('folder') or ''),
             'observerTool': 'neyvia.roblox.check', 'subject': deepcopy(args),
             'expectation': 'A fresh read of the place, model or files shows what the call says it wrote',
             'check': lambda arguments, value, previous: verify(protocol, name, arguments, value)}]
