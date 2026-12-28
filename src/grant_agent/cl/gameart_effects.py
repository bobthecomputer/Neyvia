"""CL effect family for the LAYA 2D makers (neyvia.gameart.pixel_art, cutout, sprites, scan, animate).

Each maker runs one hidden LAYA 2D process that writes the asset, stages.png and receipt.json into ``out``
(neyvia_game_art.run). The effect is observed in that folder after the call: a receipt.json written by this call
(newer than the snapshot taken before it), of schema neyvia.laya2d/1, of the requested kind and name, whose every
named file exists, and whose main file (the image, or the sheet for sprites and animate) decodes as a PNG. Whether
the art is any good is not this adapter's call: the caller's G re-measures it with the read-only gameart.check.

Before 22 Oct the makers had no effect family, so CL refused them ("has no grounded observer") and the direct call
only answered cl_goal_required: lanes rebuilt the 24 px regrid by hand in PIL.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

KINDS = {'neyvia.gameart.pixel_art': 'pixel', 'neyvia.gameart.cutout': 'cutout', 'neyvia.gameart.sprites': 'sprites',
         'neyvia.gameart.scan': 'scan', 'neyvia.gameart.animate': 'animate'}
SUPPORTED = set(KINDS)
# gameart.check measures pixel, sprites, cutout and scan; an animation is a sprite sheet.
CHECK_KIND = {'pixel': 'pixel', 'cutout': 'cutout', 'sprites': 'sprites', 'scan': 'scan', 'animate': 'sprites'}


def readonly(name, args):
    # gameart.check decodes one image in a hidden process and prints its findings; it writes nothing. Its registry
    # class is the legacy "none", which alone made a direct call answer cl_goal_required.
    return True if name == 'neyvia.gameart.check' else None


def main_file(name, args):
    """The file a maker's G should re-measure: out/<name>.png, or out/<name>-sheet.png for sheets."""
    kind = KINDS[name]
    label = str(args.get('name') or kind)
    return str(Path(str(args['out'])).expanduser().resolve() / (label + ('-sheet.png' if kind in {'sprites', 'animate'} else '.png')))


def _out(protocol, args, value):
    from ..neyvia_game_art import place
    target = args.get('out') or (value or {}).get('out')
    return place(target, protocol.gateway.root) if target else None


def snapshot_for(protocol, name, args):
    receipt = _out(protocol, args, None) / 'receipt.json' if args.get('out') else None
    try:
        before = receipt.stat().st_mtime if receipt else None
    except OSError:
        before = None
    return {'at': time.time(), 'receiptMtime': before}


def _png(path):
    from PIL import Image
    try:
        with Image.open(path) as image:
            if image.format != 'PNG':
                return False
            image.load()
        return True
    except (OSError, ValueError):
        return False


def _written(protocol, name, arguments, value, previous):
    if not isinstance(value, dict) or value.get('ok') is not True or not isinstance(previous, dict):
        return False
    out = _out(protocol, arguments, value)
    if out is None or (value.get('out') and Path(str(value['out'])).resolve() != out):
        return False
    receipt = out / 'receipt.json'
    try:
        mtime = receipt.stat().st_mtime
        data = json.loads(receipt.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    # Written by this call: after the snapshot (2 s for timestamp precision) and not the receipt that was there before.
    if mtime < previous['at'] - 2 or (previous.get('receiptMtime') is not None and mtime <= previous['receiptMtime']):
        return False
    kind = KINDS[name]
    if data.get('schema') != 'neyvia.laya2d/1' or data.get('kind') != kind or data.get('name') != str(arguments.get('name') or kind):
        return False
    files = data.get('files') or {}
    paths = [Path(v) for v in files.values() if isinstance(v, str)]
    main = files.get('sheet') if kind in {'sprites', 'animate'} else files.get('image')
    return bool(main) and all(p.is_file() for p in paths) and _png(main)


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        try:
            return _written(protocol, name, arguments, value, previous)
        except (KeyError, TypeError, ValueError):
            return False

    subject = 'gameart:' + str(_out(protocol, args, None)) if args.get('out') else 'gameart:' + KINDS[name]
    return [{'name': 'laya2d-receipt-written', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'subject': dict(args), 'observerTool': 'neyvia.gameart.check',
             'expectation': 'A receipt.json written by this call in out (neyvia.laya2d/1, requested kind and name) whose '
                            'files all exist and whose main image decodes as a PNG',
             'check': verify}]
