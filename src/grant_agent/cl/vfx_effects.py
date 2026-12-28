"""CL effect family for the code-drawn anime VFX flipbooks (neyvia.vfx.make, check, list; rust/vfx-forge).

vfx.make runs one hidden vfx-forge process that writes, per effect, name.png and name.luau plus sheets.png and
receipt.json into ``out`` (neyvia_vfx.call). The effect is observed in that folder after the call: a receipt.json
written by this call (newer than the snapshot taken before it) from tool vfx-forge, listing every requested effect,
whose every named PNG starts with the PNG signature and whose every Luau module exists. Whether a sheet is clean is
the caller's G: vfx.check re-reads the modules the way a game does (decode, clipped, blank, flat, busy, pop).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

SUPPORTED = {'neyvia.vfx.make'}
PNG = b'\x89PNG\r\n\x1a\n'


def readonly(name, args):
    # check and list read modules or print the effect table in a hidden process; they write nothing.
    return True if name in {'neyvia.vfx.check', 'neyvia.vfx.list'} else None


def modules(args):
    """The Luau modules vfx.make writes for these arguments, in order (what a G line re-checks)."""
    from ..neyvia_vfx import EFFECT_NAMES
    out = Path(str(args['out'])).expanduser().resolve()
    seed = int(float(args.get('seed') or 0))
    names = [str(e) for e in (args.get('effects') or EFFECT_NAMES)]
    return [str(out / ((n if seed == 0 else f'{n}-s{seed}') + '.luau')) for n in names]


def snapshot_for(protocol, name, args):
    try:
        before = (Path(str(args['out'])).expanduser().resolve() / 'receipt.json').stat().st_mtime if args.get('out') else None
    except OSError:
        before = None
    return {'at': time.time(), 'receiptMtime': before}


def _written(arguments, value, previous):
    if not isinstance(value, dict) or not isinstance(previous, dict) or not arguments.get('out'):
        return False
    receipt = Path(str(arguments['out'])).expanduser().resolve() / 'receipt.json'
    try:
        mtime = receipt.stat().st_mtime
        data = json.loads(receipt.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if mtime < previous['at'] - 2 or (previous.get('receiptMtime') is not None and mtime <= previous['receiptMtime']):
        return False
    sheets = data.get('sheets') or []
    asked = [str(e) for e in arguments.get('effects') or []]
    if data.get('tool') != 'vfx-forge' or not sheets or (asked and [s.get('effect') for s in sheets] != asked):
        return False
    for sheet in sheets:
        png, luau = Path(str(sheet.get('png'))), Path(str(sheet.get('luau')))
        try:
            with png.open('rb') as handle:
                if handle.read(8) != PNG:
                    return False
        except OSError:
            return False
        if not luau.is_file():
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

    subject = 'vfx:' + str(Path(str(args['out'])).expanduser().resolve()) if args.get('out') else 'vfx:make'
    return [{'name': 'vfx-receipt-written', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'subject': dict(args), 'observerTool': 'neyvia.vfx.check',
             'expectation': 'A receipt.json written by this call in out (tool vfx-forge, every requested effect) whose '
                            'PNGs carry the PNG signature and whose Luau modules exist',
             'check': verify}]
