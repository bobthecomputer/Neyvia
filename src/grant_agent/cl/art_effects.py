"""CL effect family for the art-direction lenses (neyvia.art.judge, rank, cut, shelf; rust/art-judge).

art.cut writes candidate PNGs into out: observed as every listed candidate a fresh PNG in out. art.shelf with sheet
writes one PNG: observed like the judge overlay. art.shelf without sheet and art.rank are read-only.

Both measure PNGs in a hidden process. art.rank and an art.judge without overlay write nothing. An art.judge with
overlay writes one PNG at that path; the effect is observed there after the call: a file modified after the snapshot
taken before it, starting with the PNG signature, and the call's own answer naming the same overlay.
"""
from __future__ import annotations

import time
from pathlib import Path

SUPPORTED = {'neyvia.art.judge', 'neyvia.art.cut', 'neyvia.art.shelf'}
PNG = b'\x89PNG\r\n\x1a\n'


def readonly(name, args):
    if name == 'neyvia.art.rank':
        return True
    if name == 'neyvia.art.judge':
        return True if not (args or {}).get('overlay') else None
    if name == 'neyvia.art.shelf':
        return True if not (args or {}).get('sheet') else None
    return None


def _target(name, args):
    return args.get('overlay') if name == 'neyvia.art.judge' else args.get('sheet') if name == 'neyvia.art.shelf' else None


def snapshot_for(protocol, name, args):
    target = _target(name, args)
    try:
        before = Path(str(target)).expanduser().resolve().stat().st_mtime if target else None
    except OSError:
        before = None
    return {'at': time.time(), 'overlayMtime': before}


def _png_new(path, previous, before=None):
    try:
        mtime = path.stat().st_mtime
        with path.open('rb') as handle:
            head = handle.read(8)
    except OSError:
        return False
    if head != PNG or mtime < previous['at'] - 2:
        return False
    return before is None or mtime > before


def _cut_written(arguments, value, previous):
    # Every candidate the answer lists is a fresh PNG inside out, and there is at least one.
    if not isinstance(value, dict) or not isinstance(previous, dict) or not arguments.get('out'):
        return False
    out = Path(str(arguments['out'])).expanduser().resolve()
    rows = value.get('candidates') or []
    if not rows:
        return False
    for row in rows:
        path = Path(str(row.get('file') or '')).resolve()
        if path.parent != out or not _png_new(path, previous):
            return False
    return True


def _written(arguments, value, previous, key='overlay'):
    if not isinstance(value, dict) or not isinstance(previous, dict) or not arguments.get(key):
        return False
    path = Path(str(arguments[key])).expanduser().resolve()
    try:
        mtime = path.stat().st_mtime
        with path.open('rb') as handle:
            head = handle.read(8)
    except OSError:
        return False
    if head != PNG or mtime < previous['at'] - 2:
        return False
    if previous.get('overlayMtime') is not None and mtime <= previous['overlayMtime']:
        return False
    said = value.get(key)
    return bool(said) and Path(str(said)).resolve() == path


def checks_for(protocol, name, args):
    if name == 'neyvia.art.cut':
        def cut_verify(arguments, value, previous):
            try:
                return _cut_written(arguments, value, previous)
            except (KeyError, TypeError, ValueError):
                return False
        return [{'name': 'art-candidates-written', 'observer': True, 'effect': True, 'deferred': False,
                 'subjectKey': 'art-cut:' + str(Path(str(args.get('out') or '.')).expanduser().resolve()), 'subject': dict(args),
                 'observerTool': 'neyvia.art.shelf',
                 'expectation': 'Every candidate the answer lists is a PNG in out written by this call, and there is at least one',
                 'check': cut_verify}]
    if name == 'neyvia.art.shelf':
        if not args.get('sheet'):
            return []
        def sheet_verify(arguments, value, previous):
            try:
                return _written(arguments, value, previous, 'sheet')
            except (KeyError, TypeError, ValueError):
                return False
        return [{'name': 'art-shelf-sheet-written', 'observer': True, 'effect': True, 'deferred': False,
                 'subjectKey': 'art-shelf:' + str(Path(str(args['sheet'])).expanduser().resolve()), 'subject': dict(args),
                 'observerTool': 'neyvia.art.shelf',
                 'expectation': 'The shelf sheet PNG at the given path, written by this call and named in its answer',
                 'check': sheet_verify}]
    if name not in SUPPORTED or not args.get('overlay'):
        return []

    def verify(arguments, value, previous):
        try:
            return _written(arguments, value, previous)
        except (KeyError, TypeError, ValueError):
            return False

    return [{'name': 'art-overlay-written', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'art:' + str(Path(str(args['overlay'])).expanduser().resolve()), 'subject': dict(args),
             'observerTool': 'neyvia.art.judge',
             'expectation': 'The overlay PNG at the given path, written by this call (newer than before it) and named in its answer',
             'check': verify}]
