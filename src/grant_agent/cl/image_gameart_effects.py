"""CL effect family for Image Studio's game-art actions: pixel art, recolours, slicing, atlases, atlas pages, layout
previews and the art ledger's judgements.

These actions are deterministic local pixel work, so the observer does not trust the receipt: it rereads every file the
call names, checks the bytes against the recorded hashes, confirms the inputs are still the ones the call read, and
re-derives the output from the inputs with the same functions (neyvia_image_gameart) to compare pixels. A judgement is
observed as its exact line, by id, at the end of the project's ledger. Whether the art is any good is never this
adapter's call: procedures add LAYA's pixel check (neyvia.image.check) with the brief the asset needs.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SUPPORTED = {'neyvia.image.pixelize', 'neyvia.image.recolor', 'neyvia.image.slice', 'neyvia.image.atlas',
             'neyvia.image.atlas_patch', 'neyvia.image.layout_preview', 'neyvia.image.judge'}
READS = {'neyvia.image.ledger'}


def readonly(name, args):
    # The ledger read parses JSON lines and summarises; it writes nothing. Its verb is not a protocol read verb.
    return True if name in READS else None


def _service(protocol):
    from ..neyvia_workspace_tools import workspace_for
    return workspace_for(protocol.gateway.root)


def _sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _pixels(path):
    from PIL import Image
    with Image.open(path) as image:
        return image.convert('RGBA').tobytes(), image.size


def _same_image(path, image):
    data, size = _pixels(path)
    return size == image.size and data == image.convert('RGBA').tobytes()


def _resolved(service, raw):
    from ..neyvia_image_gameart import _path
    return str(_path(service, raw, 'path'))


def snapshot_for(protocol, name, args):
    if name == 'neyvia.image.judge':
        from ..neyvia_image_gameart import _ledger_paths, _project_arg
        path = _ledger_paths(_service(protocol), _project_arg(_service(protocol), args))[0]
        return {'ledger': str(path), 'lines': len(path.read_text(encoding='utf-8').splitlines()) if path.is_file() else 0}
    return {}


def _batch(protocol, name, arguments, value):
    from ..neyvia_image_gameart import OPERATIONS, _open
    service = _service(protocol)
    outputs = value.get('outputs') or []
    sources = arguments.get('sources') or ([arguments['source']] if arguments.get('source') else None)
    if sources is not None:
        if [row.get('source') for row in outputs] != [_resolved(service, raw) for raw in sources]:
            return False
    elif len(outputs) != 1:
        return False
    if arguments.get('out') and outputs[0].get('path') != _resolved(service, arguments['out']):
        return False
    if arguments.get('outDir'):
        folder = Path(_resolved(service, arguments['outDir']))
        if any(Path(row['path']) != folder / (Path(row['source']).stem + '.png') for row in outputs):
            return False
    fn = OPERATIONS[name.rsplit('.', 1)[1]]
    for row in outputs:
        if _sha(row['path']) != row.get('sha256') or _sha(row['source']) != row.get('sourceSha256'):
            return False
        if not _same_image(row['path'], fn(_open(Path(row['source'])), arguments)):
            return False
    return bool(outputs)


def _slice(protocol, arguments, value):
    from ..neyvia_image_gameart import _open, _piece_name, read_atlas, slice_sheet
    service = _service(protocol)
    source = Path(_resolved(service, arguments['source']))
    out = Path(_resolved(service, arguments['out']))
    if _sha(source) != value.get('sourceSha256') or value.get('out') != str(out):
        return False
    index = json.loads((out / 'slices.json').read_text(encoding='utf-8'))
    if index.get('sourceSha256') != value['sourceSha256'] or index.get('pieces') != value.get('pieces'):
        return False
    atlas = read_atlas(Path(_resolved(service, arguments['atlas']))) if arguments.get('atlas') else None
    expected = slice_sheet(_open(source), arguments, atlas)
    rows = value.get('pieces') or []
    if len(expected) != len(rows) or not rows:
        return False
    for piece, row in zip(expected, rows):
        path = out / row['file']
        if _piece_name(piece['name']) != row['name'] or _sha(path) != row['sha256'] or not _same_image(path, piece['image']):
            return False
    return True


def _atlas(protocol, arguments, value):
    from ..neyvia_image_gameart import _tiles, batl, pack, read_atlas
    service = _service(protocol)
    files = value.get('files') or {}
    if any(_sha(row.get('path')) != row.get('sha256') for row in files.values()):
        return False
    tiles = _tiles(service, arguments.get('tiles') or [], arguments.get('folder'))
    sheet, rects = pack(tiles, arguments.get('width', 1024), arguments.get('padding', 1))
    png = Path(files['png']['path'])
    if png.parent != Path(_resolved(service, arguments['out'])) or not _same_image(png, sheet):
        return False
    if {k: list(v) for k, v in rects.items()} != value.get('rects'):
        return False
    if 'batl' in files and Path(files['batl']['path']).read_bytes() != batl(png.name, rects):
        return False
    if 'json' in files and read_atlas(Path(files['json']['path'])) != rects:
        return False
    wanted = {'both': {'png', 'batl', 'json'}, 'batl': {'png', 'batl'}, 'json': {'png', 'json'}}[arguments.get('format') or 'both']
    return set(files) == wanted


def _patch(protocol, arguments, value):
    from PIL import Image
    from ..neyvia_image_gameart import _open, _solid, read_atlas
    service = _service(protocol)
    page = Path(_resolved(service, arguments['page']))
    out = Path(_resolved(service, arguments['out']))
    saved = value.get('out') or {}
    if saved.get('path') != str(out) or _sha(out) != saved.get('sha256') or _sha(page) != value.get('pageSha256'):
        return False
    atlas = read_atlas(Path(_resolved(service, arguments['atlas'])))
    expected = _open(page)
    for row in arguments['tiles']:
        x, y, w, h = atlas[row['name']]
        tile = _solid(row, (w, h)) if row.get('solid') else _open(Path(_resolved(service, row['path'])))
        if tile.size != (w, h):
            tile = tile.resize((w, h), Image.LANCZOS)
        expected.paste(tile, (x, y))
    return value.get('outsideUnchanged') is True and _same_image(out, expected)


def _layout(protocol, arguments, value):
    from ..neyvia_image_layout import render
    service = _service(protocol)
    out = Path(_resolved(service, arguments['out']))
    saved = value.get('out') or {}
    if saved.get('path') != str(out) or _sha(out) != saved.get('sha256') or _sha(value.get('layout')) != value.get('layoutSha256'):
        return False
    atlas_path = Path(_resolved(service, arguments['atlas']))
    atlas = json.loads(atlas_path.read_text(encoding='utf-8'))
    sheet = atlas_path.parent / atlas.get('image', atlas_path.stem + '.png')
    if _sha(sheet) != value.get('sheetSha256'):
        return False
    data = arguments.get('data') or {}
    if isinstance(data, str):
        data = json.loads(Path(_resolved(service, data)).read_text(encoding='utf-8'))
    background = Path(_resolved(service, arguments['background'])) if arguments.get('background') else None
    size = tuple(int(v) for v in arguments['size'].split('x')) if arguments.get('size') else (1920, 1080)
    layout = json.loads(Path(value['layout']).read_text(encoding='utf-8'))
    image, missing = render(layout, data, atlas, sheet, background, arguments.get('focus', 0), size)
    return missing == value.get('missing') and _same_image(out, image)


def _judged(protocol, arguments, value, previous):
    row = value.get('judgement') or {}
    path = Path(previous.get('ledger') or '')
    if not path.is_file() or str(path) != value.get('ledger'):
        return False
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(lines) <= previous.get('lines', 0):
        return False
    written = [json.loads(line) for line in lines[previous.get('lines', 0):] if line.strip()]
    mine = [r for r in written if r.get('id') == row.get('id')]
    return (len(mine) == 1 and mine[0] == row and row.get('asset') == arguments.get('asset')
            and row.get('outcome') == arguments.get('outcome') and row.get('why') == str(arguments.get('why') or '').strip())


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or value.get('ok') is not True:
            return False
        try:
            if name in {'neyvia.image.pixelize', 'neyvia.image.recolor'}:
                return _batch(protocol, name, arguments, value)
            if name == 'neyvia.image.slice':
                return _slice(protocol, arguments, value)
            if name == 'neyvia.image.atlas':
                return _atlas(protocol, arguments, value)
            if name == 'neyvia.image.atlas_patch':
                return _patch(protocol, arguments, value)
            if name == 'neyvia.image.layout_preview':
                return _layout(protocol, arguments, value)
            return _judged(protocol, arguments, value, previous or {})
        except (KeyError, TypeError, ValueError, OSError):
            return False

    expectation = {
        'neyvia.image.pixelize': 'Every output is the source re-derived through the same trim, resize, matte, palette, alpha cut and outline, with the recorded bytes',
        'neyvia.image.recolor': 'Every output is the source re-derived through the same matrix or gradient map, with the recorded bytes',
        'neyvia.image.slice': 'slices.json and every piece file match a fresh slice of the unchanged source with the same arguments',
        'neyvia.image.atlas': 'The sheet, BATL and JSON atlas match a fresh pack of the same tiles: same pixels, same rectangles',
        'neyvia.image.atlas_patch': 'The written page equals the unchanged page with exactly the given tiles pasted into their rectangles',
        'neyvia.image.layout_preview': 'The render equals a fresh render of the same layout, data and atlas, with the same missing list',
        'neyvia.image.judge': 'The judgement is the one new line with this id at the end of the project ledger',
    }[name]
    subject = 'image-ledger:' + str(args.get('project') or 'studio') if name == 'neyvia.image.judge' else \
        'image-file:' + str(args.get('out') or args.get('outDir') or args.get('source') or 'current')
    return [{'name': 'image-gameart-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': subject, 'subject': {key: args[key] for key in args if key in ('source', 'sources', 'out', 'outDir', 'page', 'asset', 'project')},
             'observerTool': 'neyvia.image.check' if name != 'neyvia.image.judge' else 'neyvia.image.ledger',
             'expectation': expectation, 'check': verify}]
