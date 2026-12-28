"""CL effect family for the code-drawn PBR materials (neyvia.texture.make, check, list; rust/texture-forge).

texture.make runs one hidden texture-forge process that writes, per material, NAME-albedo/normal/roughness/metallic/
ao/height/weather/preview.png (and roblox/ cuts) plus receipt.json into ``out`` (neyvia_texture.call). The effect is
observed in that folder after the call: a receipt.json written by this call (newer than the snapshot taken before it)
from tool texture-forge, naming every requested material, whose albedo, normal, roughness, height and preview files
start with the PNG signature. Whether the maps tile cleanly is the caller's G: texture.check re-reads them from disk.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

SUPPORTED = {'neyvia.texture.make'}
PNG = b'\x89PNG\r\n\x1a\n'
MAPS = ('albedo', 'normal', 'roughness', 'height', 'preview')


def readonly(name, args):
    # check and list read maps or print the material table in a hidden process; they write nothing.
    return True if name in {'neyvia.texture.check', 'neyvia.texture.list'} else None


def snapshot_for(protocol, name, args):
    try:
        before = (Path(str(args['out'])).expanduser().resolve() / 'receipt.json').stat().st_mtime if args.get('out') else None
    except OSError:
        before = None
    return {'at': time.time(), 'receiptMtime': before}


def _written(arguments, value, previous):
    from ..neyvia_texture import names_for
    if not isinstance(value, dict) or not isinstance(previous, dict) or not arguments.get('out'):
        return False
    out = Path(str(arguments['out'])).expanduser().resolve()
    receipt = out / 'receipt.json'
    try:
        mtime = receipt.stat().st_mtime
        data = json.loads(receipt.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if mtime < previous['at'] - 2 or (previous.get('receiptMtime') is not None and mtime <= previous['receiptMtime']):
        return False
    made = [m.get('name') for m in data.get('materials') or []]
    if data.get('tool') != 'texture-forge' or made != names_for(arguments):
        return False
    for name in made:
        for kind in MAPS:
            try:
                with (out / f'{name}-{kind}.png').open('rb') as handle:
                    if handle.read(8) != PNG:
                        return False
            except OSError:
                return False
    return True


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        try:
            return _written(arguments, value, previous)
        except (KeyError, TypeError, ValueError):
            return False

    subject = 'texture:' + str(Path(str(args['out'])).expanduser().resolve()) if args.get('out') else 'texture:make'
    return [{'name': 'texture-receipt-written', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'subject': dict(args), 'observerTool': 'neyvia.texture.check',
             'expectation': 'A receipt.json written by this call in out (tool texture-forge, every requested material) '
                            'whose albedo, normal, roughness, height and preview maps carry the PNG signature',
             'check': verify}]
