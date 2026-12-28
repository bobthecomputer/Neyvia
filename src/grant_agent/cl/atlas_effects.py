"""CL effect family for the Idea Atlas (neyvia.atlas.*, atlas_tools.py over options_engine/atlas_open.py).

Every write lands in one file, .neyvia/idea-atlas/open/<id>/atlas.json, so that file is the observable: the check
re-reads it after the call and compares it with the snapshot taken before. Reads are classified as reads: scout,
look without a question (the list, or re-reading one atlas; it only refreshes the derived archive cache) and brief
without a brief to store. atlas.run (the games lab) stays frontier: it writes run records this family does not read.

Before 18 Nov there was no family, so CL refused every atlas write ("has no grounded observer") and outside
agents could not use the atlas at all.
"""
from __future__ import annotations

import time

SUPPORTED = {'neyvia.atlas.look', 'neyvia.atlas.add', 'neyvia.atlas.propose', 'neyvia.atlas.test', 'neyvia.atlas.brief'}


def readonly(name, args):
    if name == 'neyvia.atlas.scout':
        return True
    if name == 'neyvia.atlas.look' and not str(args.get('question') or '').strip():
        return True
    if name == 'neyvia.atlas.brief' and args.get('brief') is None:
        return True
    return None


def _target(protocol, name, args):
    from ..options_engine.atlas_open import id_for
    if args.get('atlas'):
        return str(args['atlas'])
    if name == 'neyvia.atlas.look':
        try:
            return id_for(protocol.gateway.root, args.get('title'), args.get('question'))
        except ValueError:
            return None
    return None


def _record(protocol, atlas_id):
    from ..options_engine.atlas_open import _path
    from ..transition_memory import read_json
    if not atlas_id:
        return None
    try:
        return read_json(_path(protocol.gateway.root, atlas_id), None)
    except ValueError:
        return None


def snapshot_for(protocol, name, args):
    record = _record(protocol, _target(protocol, name, args)) or {}
    return {'at': time.time(), 'exists': bool(record), 'items': len(record.get('items') or []), 'questions': len(record.get('questions') or []),
            'ideas': {row['id']: row.get('status') for row in record.get('ideas') or []},
            'briefAt': (record.get('brief') or {}).get('writtenAt')}


def _kept_wishes(protocol, wishes):
    from ..options_engine.atlas_open import _person_path
    from ..transition_memory import read_json
    kept = {row.get('id') for row in (read_json(_person_path(protocol.gateway.root), None) or {}).get('preferences', [])} if wishes else set()
    return kept.issuperset(wishes)


def _verify(protocol, name, arguments, value, previous):
    if not isinstance(value, dict) or not isinstance(previous, dict):
        return False
    atlas_id = (value.get('atlas') or {}).get('id') if name == 'neyvia.atlas.look' else value.get('atlas')
    record = _record(protocol, atlas_id)
    if not record or record.get('id') != atlas_id:
        return False
    if name == 'neyvia.atlas.look':
        # Opened (or resumed) for this question: the file holds it, and a new atlas was created by this call.
        return bool(record.get('question')) and (previous['exists'] or record.get('createdAt', 0) >= previous['at'] - 2)
    if name == 'neyvia.atlas.add':
        # A question goes to the atlas's own list of questions and a wish to the one list for every atlas; "added" counts all three.
        items, questions = len(record.get('items') or []), len(record.get('questions') or [])
        wishes = [str((row.get('args') or {}).get('requestId') or '').removeprefix('atlas-') for row in value.get('alsoRemember') or []]
        return items == value.get('items') and questions == value.get('questions', questions) and _kept_wishes(protocol, wishes) \
            and items - previous['items'] + questions - previous['questions'] + len(wishes) == int(value.get('added') or 0)
    if name == 'neyvia.atlas.propose':
        ids = {row['id'] for row in record.get('ideas') or []}
        placed = [row.get('id') for row in value.get('placed') or []]
        return all(idea in ids and idea not in previous['ideas'] for idea in placed) and len(ids) == len(previous['ideas']) + len(placed)
    if name == 'neyvia.atlas.test':
        idea = next((row for row in record.get('ideas') or [] if row['id'] == value.get('idea')), None)
        if idea is None or idea.get('status') != value.get('status'):
            return False
        # A test that could not run records nothing; one that ran has a fresh testedAt.
        return (idea.get('testedAt') or 0) >= previous['at'] - 2 if value.get('ran') else idea.get('status') == previous['ideas'].get(idea['id'])
    if name == 'neyvia.atlas.brief':
        brief = record.get('brief') or {}
        return bool(brief) and brief.get('writtenAt') == (value.get('brief') or {}).get('writtenAt') and brief['writtenAt'] >= previous['at'] - 2
    return False


def checks_for(protocol, name, args):
    def verify(arguments, value, previous):
        return _verify(protocol, name, arguments, value, previous)
    return [{'name': 'atlas-file-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': name + ':' + str(_target(protocol, name, args) or args.get('question') or ''),
             'subject': dict(args), 'observerTool': 'neyvia.atlas.look',
             'expectation': "The atlas's own file shows the change this call reports: opened, items added, ideas placed, "
                            "the idea judged, or the brief stored",
             'check': verify}]
