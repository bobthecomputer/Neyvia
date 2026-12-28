"""LAYA 3D model tool: a prompt, an image or an existing model in; an improved model and its stages out.

    python scripts/laya3d_model.py --prompt "a brass diving helmet" --out DIR
    python scripts/laya3d_model.py --image sheet.png [--layout side,front,top,back] --out DIR
    python scripts/laya3d_model.py --model <forge asset3d kit project> [--seconds 900]

prompt: (only when asked: forge.model3d draw=true; the default for words is scene_core/shape_program.py, no image call)
        Neyvia's image route (codex exec built-in image tool, subscription) draws an orthographic turnaround sheet in the
        tool's own layout, then it goes on as an image.
image:  a turnaround sheet; --layout names the views in reading order (default side,front,top,back on a 2x2 grid;
        one name = a single picture). LAYA splits the grid, mattes each view, fits the cameras, carves a visual hull
        and runs its edit ladder, keeping an edit only when the outline/colour findings strictly shrink.
model:  a Forge asset3d kit project is improved by forge_kit.refine (big design edits first, then detail).
Writes model.glb, stages.png (one row per stage, every sheet camera plus a presentation view), stages.json and
receipt.json into --out. No paid calls, no model calls in the loop.
"""
import argparse
import json
import math
from pathlib import Path
import shutil
import sys
import time

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))

CAMERAS = {'front': {'yaw': 0, 'elevation': 0, 'roll': 0}, 'back': {'yaw': 180, 'elevation': 0, 'roll': 0},
           # yaw +90 sees the object's left (it faces -Y); signs stay open lists because generators mix up left and right,
           # and the outline fit picks the side. 'flank' marks views that are never the same side.
           'side': {'yaw': [90, -90], 'elevation': 0, 'roll': 0}, 'left': {'yaw': [90, -90], 'elevation': 0, 'roll': 0, 'flank': 'L'},
           'right': {'yaw': [-90, 90], 'elevation': 0, 'roll': 0, 'flank': 'R'},
           'top': {'yaw': 0, 'elevation': 90, 'roll': [0, 90, -90, 180]},
           'bottom': {'yaw': 0, 'elevation': -90, 'roll': [0, 90, -90, 180]},
           # three-quarter views carve the diagonal corners a front/side/top hull leaves boxy; drawn angles are looser
           'front-right': {'yaw': [-45, 45], 'elevation': 25, 'roll': 0, 'within': {'yaw': 15, 'elevation': 8, 'roll': 8}, 'flank': 'R'},
           'front-left': {'yaw': [45, -45], 'elevation': 25, 'roll': 0, 'within': {'yaw': 15, 'elevation': 8, 'roll': 8}, 'flank': 'L'},
           'back-right': {'yaw': [-135, 135], 'elevation': 25, 'roll': 0, 'within': {'yaw': 15, 'elevation': 8, 'roll': 8}, 'flank': 'R'},
           'back-left': {'yaw': [135, -135], 'elevation': 25, 'roll': 0, 'within': {'yaw': 15, 'elevation': 8, 'roll': 8}, 'flank': 'L'}}
# three-quarter drawings show which side is which (their colours disagree when mirrored), so they are solved before
# the plain sides, whose outlines cannot tell left from right
ANCHORS = ('front', 'side', 'front-right', 'front-left', 'back-right', 'back-left', 'left', 'right', 'top', 'back', 'bottom')
DRAWN = {'front': 'exact front view', 'back': 'exact back view', 'side': 'exact side view (profile)',
         'right': 'exact right side view (profile)', 'left': 'exact left side view (profile)',
         'top': 'exact top view from directly above', 'bottom': 'exact bottom view from directly below',
         'front-right': 'three-quarter view from the front-right (turned 45 degrees, seen from 25 degrees above)',
         'front-left': 'three-quarter view from the front-left (turned 45 degrees, seen from 25 degrees above)',
         'back-right': 'three-quarter view from the back-right (turned 135 degrees, seen from 25 degrees above)',
         'back-left': 'three-quarter view from the back-left (turned 135 degrees, seen from 25 degrees above)'}
# Generators draw horizontal turnarounds reliably and true top views badly (they tilt them), so a prompt gets six
# views around the object: four distinct outlines (0, 45, 90, 135 degrees) for the hull, all six for the texture.
PROMPT_LAYOUT = 'front,front-right,right,back,back-right,left'
SHEET_PROMPT = ("Orthographic turnaround model sheet of ONE {subject}. Exactly a {rows} by {cols} grid ({rows} rows, {cols} "
                "columns) of equal square cells separated by thin straight dark grey lines, each cell on a perfectly flat solid "
                "chroma-key green background (#00B140), no gradient, no floor, no shadows, the object centred and filling about "
                "70% of its cell, the same object at the same scale in every cell, flat even studio lighting, no text, no labels, "
                "no numbers. {cells} Crisp silhouettes, orthographic projection, no perspective. The object must not be green.")



def box_receipt(source):
    """Whether the delivered body is the box (front and side prisms intersected), the round-prop guard's numbers, and
    roundBox: 1 if a prop the box explains much worse on the three-quarter drawings (or never checked) became a box."""
    from grant_agent.scene_core.outline_box import ROUND_GAP
    box = int('shape.prism(' in source['_program'])
    guard = (source['_options'].get('loftFit') or {}).get('carve-box') or {}
    gap = (guard['loftThreeQuarterIoU'] - guard['threeQuarterIoU']) if 'threeQuarterIoU' in guard else None
    return {'box': box, 'boxGuard': {k: guard[k] for k in ('threeQuarterIoU', 'loftThreeQuarterIoU') if k in guard},
            # front and side drawings alike do not make a prop round (a square lantern has them too): the three-quarter
            # drawings decide, so a box is a round prop's box only when it explained them ROUND_GAP worse than the loft
            'roundBox': int(bool(box) and (gap is None or gap > ROUND_GAP))}

def sheet_prompt(subject, layout):
    spec = layout_spec(subject, layout)
    roles = [r.strip().lower() for r in layout.split(',') if r.strip()]
    rows = []
    for r in range(spec['rows']):
        names = [DRAWN[x] for x in roles[r * spec['cols']:(r + 1) * spec['cols']]]
        rows.append(f"Row {r + 1}, left to right: " + '; '.join(names) + '.')
    return SHEET_PROMPT.format(subject=subject, rows=spec['rows'], cols=spec['cols'], cells=' '.join(rows))


def layout_spec(name, layout):
    roles = [r.strip().lower() for r in layout.split(',') if r.strip()]
    unknown = [r for r in roles if r not in CAMERAS]
    if unknown:
        raise SystemExit(f'Unknown view names {unknown}; use {sorted(CAMERAS)}')
    cols = math.ceil(math.sqrt(len(roles)))
    rows = math.ceil(len(roles) / cols)
    # turnaround sheets are drawn as exact orthographic views: fits may only correct small drawing error
    cells = [{'cell': i + 1, 'caption': 'Three-quarter' if '-' in r else r.title(), 'role': r,
              'camera': {'within': {'yaw': 10, 'elevation': 6, 'roll': 6}, 'sameScale': .04, **CAMERAS[r]}} for i, r in enumerate(roles)]
    # the first declared view is the anchor the cameras are solved from: a front or side when there is one
    cells.sort(key=lambda c: ANCHORS.index(c['role']))
    return {'object': name, 'rows': rows, 'cols': cols, 'cells': cells}


def generate_sheet(subject, out, layout=PROMPT_LAYOUT):
    from grant_agent.neyvia_image_generate import generate_image
    started = time.perf_counter()
    prompt = sheet_prompt(subject, layout)
    result = generate_image(root=out, request_id='laya3d-' + str(abs(hash(subject)))[:10], prompt_text=prompt,
                            size='1024x1024', out_path=out / 'sheet.png')
    if not result.get('ok'):
        raise SystemExit('Image generation failed: ' + str(result.get('message') or result.get('reason')))
    return out / 'sheet.png', {'prompt': prompt, 'seconds': round(time.perf_counter() - started, 1)}


# LAYA 3D's owned bridge pairs (its registered block 49101-49109, as laya3d_harness.OWNED_PAIRS lists them); an
# assigned block (NEYVIA_ASSIGNED_PORTS) replaces them
PAIRS = (49101, 49107, 49105)


def claim_pair(log=print):
    """A bridge port pair no other run holds: each pair is claimed with a lock file (created exclusively, holding this
    process id; a lock whose process has ended is stale) and both ports must also be free to bind, so a harness
    outside this lock (a driver on 49105) is passed over too. Every run took 49101/49102 before, and two at once
    collided ("Editor registration deadline"). Returns (port, lock)."""
    import os
    import socket
    import psutil
    from grant_agent.assigned_ports import assigned_block, state
    block = assigned_block()
    candidates = [a for a, _ in block.pairs()] if block else list(PAIRS)
    locks = state('laya3d/ports'); locks.mkdir(parents=True, exist_ok=True)

    def free(port):
        probe = socket.socket()
        try:
            probe.bind(('127.0.0.1', port)); return True
        except OSError:
            return False
        finally:
            probe.close()

    for port in candidates:
        lock = locks / f'{port}.lock'
        try:
            holder = int(lock.read_text().strip() or 0) if lock.exists() else 0
        except (OSError, ValueError):
            holder = 0
        if lock.exists() and not (holder and psutil.pid_exists(holder)):
            lock.unlink(missing_ok=True)
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        os.write(fd, str(os.getpid()).encode()); os.close(fd)
        if free(port) and free(port + 1):
            log(f'bridge ports {port}/{port + 1}')
            return port, lock
        lock.unlink(missing_ok=True)
    raise SystemExit(f'No free LAYA 3D bridge port pair among {candidates}: wait for a run to finish, or assign a block '
                     '(NEYVIA_ASSIGNED_PORTS=first-last with NEYVIA_ASSIGNED_PORTS_OWNER)')


def from_image(sheet, spec, out, log, route='loft'):
    from laya3d_harness import Harness
    from laya3d_kronos import present_camera
    port, lock = claim_pair(log)
    try:
        harness = Harness(out / 'run', port=port)
    except BaseException:
        lock.unlink(missing_ok=True); raise
    try:
        project = out / 'run' / 'blender'
        (project / 'inputs').mkdir(parents=True, exist_ok=True)
        shutil.copy2(sheet, project / 'inputs' / sheet.name)
        started = time.perf_counter()
        session = harness.launch('blender', project, ['--background', '--factory-startup', '--python',
                                                       str(REPO / 'scripts/gamedev/blender/laya3d_background.py'), '--', str(project)])
        startup = round(time.perf_counter() - started, 1)
        from grant_agent import scene_core
        from grant_agent.scene_core.image_model import next_edit, program
        began = time.perf_counter()
        source = {'root': str(harness.state), 'domain': 'laya3d', 'sessionId': session, '_allowBuild': True, 'route': route,
                  'sheet': str(project / 'inputs' / sheet.name), 'spec': spec}
        first = scene_core.transcribe('laya3d', source)
        observation = source['_observation']
        stages = [{'stage': 0, 'edit': 'first read: a box from the anchor view', 'status': 'start',
                   'iou': first['metrics'].get('outline_iou_mean'), 'colourError': first['metrics'].get('colour_error_mean'),
                   'program': program(observation, {}), 'at': round(time.perf_counter() - began, 1)}]
        while next_edit(source) is not None:
            name = next_edit(source)[1]
            try:
                outcome = scene_core.improve('laya3d', source, {'max_steps': 1, 'max_seconds': 240, 'allowed_fixes': ['shape.refit'],
                                                                'guards': {'outline_iou_mean': 'min'}}, root=harness.state)
            except Exception as exc:  # the core restored the last good model; the ladder has moved past this rung
                log(f"  failed   {name:18} {str(exc)[:160]}")
                stages.append({'stage': len(stages), 'edit': name, 'status': 'failed', 'error': str(exc)[:400],
                               'at': round(time.perf_counter() - began, 1)})
                continue
            if not outcome['steps']:
                break
            step = outcome['steps'][-1]
            now = scene_core.transcribe('laya3d', source)
            stages.append({'stage': len(stages), 'edit': name, 'status': step['status'],
                           'iou': now['metrics'].get('outline_iou_mean'), 'colourError': now['metrics'].get('colour_error_mean'),
                           'findings': len(outcome['verdict']['findings']), 'program': source['_program'],
                           'cameras': dict(source['_options'].get('cameras') or {}),
                           'at': round(time.perf_counter() - began, 1)})
            log(f"  {step['status']:8} {name:18} outline IoU {stages[-1]['iou']}  " + (f"colour error {stages[-1]['colourError']}" if (stages[-1]['colourError'] or 1) < 1 else 'untextured'))
        seconds = round(time.perf_counter() - began, 1)
        directory = Path(source['_directory'])
        cameras = {v['view']: v['camera'] for v in observation['views']}
        cameras['present'] = present_camera(observation)
        for s in stages:
            if s['status'] in ('reverted', 'failed'):
                continue
            harness.action(session, 'shape_program', {'program': s['program']})
            seen = {**cameras, **s.get('cameras', {})}  # a stage is shown through the cameras it was fitted with
            shot = harness.action(session, 'canonical', {'path': str(directory / 'stages' / f"stage-{s['stage']}"),
                                                          'collection': 'LAYA shape program', 'framing': {'center': [0, 0, 0], 'size': 2.56},
                                                          'views': list(seen), 'cameras': seen, 'sourceColour': True,
                                                          'replace': True, 'allowBlank': True, 'resolution': 512})
            s['renders'] = {v['view']: v['path'] for v in shot['views']}
        harness.action(session, 'shape_program', {'program': source['_program']})
        asset = harness.action(session, 'export', {'path': str(directory / 'model.glb')})
        shutil.copy2(asset['path'], out / 'model.glb')
        (out / 'retained.cl').write_text(source['_program'], encoding='utf-8')
        views = [v['view'] for v in observation['views']]
        rows = [('source views (matted)', [v['path'] for v in observation['views']], '')]
        rows += [(f"stage {s['stage']}: {s['edit']}", [s['renders'][v] for v in views] + [s['renders']['present']],
                  f"outline IoU {s['iou']}   " + (f"colour err {s['colourError']}" if (s['colourError'] or 1) < 1 else 'untextured') + f"   {s['at']} s") for s in stages if 'renders' in s]
        contact(rows, len(views) + 1, out / 'stages.png')
        kept = [s for s in stages if s['status'] in ('start', 'kept') and s.get('iou') is not None]
        from grant_agent.scene_core.forma_asset import optional_review
        checked = optional_review(out / "model.glb")
        return {'kind': 'image', 'provider':'blender','geometryReview':checked,'route': route, 'loftFit': source['_options'].get('loftFit'), 'lathe': bool(source['_options'].get('lathe')),
                'parts': [p['kind'] for p in source['_options'].get('loftParts') or []], 'partsJoined': len(__import__('re').findall(r'shape\.(?:tube|prism)\(\{"name":"[^"]*-part-', source['_program'])),
                'joined': int('shape.join(' in source['_program']), 'hollow': source['_options'].get('hollow'),
                # legs under a body (a stool, a table): found in the front and side drawings, each a tube joined in
                'legs': len(source['_options'].get('legs') or []) if not source['_options'].get('box') else 0,
                'legsJoined': len(__import__('re').findall(r'shape\.tube\(\{"name":"[^"]*-leg-part-', source['_program'])),
                **box_receipt(source),
                'firstIoU': kept[0]['iou'], 'finalIoU': kept[-1]['iou'], 'textureAtlas': int('shape.bake_texture(' in source['_program']), 'blenderStartupSeconds': startup, 'seconds': seconds,
                'stages': [{k: v for k, v in s.items() if k not in ('program', 'renders', 'cameras')} for s in stages],
                'issues': observation['issues'], 'model': str(out / 'model.glb'), 'stagesImage': str(out / 'stages.png')}
    finally:
        try:
            harness.close()
        finally:
            lock.unlink(missing_ok=True)


def contact(rows, width, destination, tile=240, label=320):
    sheet = Image.new('RGB', (label + tile * width, tile * len(rows)), (24, 26, 30))
    draw = ImageDraw.Draw(sheet)
    for r, (title, images, note) in enumerate(rows):
        draw.text((10, r * tile + 10), title, fill=(235, 235, 235))
        draw.text((10, r * tile + 30), note, fill=(170, 175, 185))
        for c, path in enumerate(images):
            image = Image.open(path).convert('RGBA')
            back = Image.new('RGBA', image.size, (205, 208, 214, 255))
            sheet.paste(Image.alpha_composite(back, image).convert('RGB').resize((tile - 6, tile - 6)), (label + c * tile, r * tile + 3))
    sheet.save(destination)


def from_model(project, out, seconds, log):
    project = Path(project).resolve()
    if not (project / 'packs' / 'asset.json').is_file():
        raise SystemExit('LAYA improves a Forge asset3d kit project (packs/asset.json). A bare GLB has no editable design yet: '
                         'make it a kit project with forge.new, or give an image.')
    from grant_agent.scene_core.forge_kit import refine
    receipt = refine(project, steps=1000, seconds=seconds, log=log)
    return {'kind': 'model', 'seconds': receipt['seconds'], 'receipt': str(project / 'out/forge/laya-refine.json'),
            'findings': [len(receipt['start']['findings']), len(receipt['end']['findings'])],
            'stages': [{k: s.get(k) for k in ('action', 'status', 'edit', 'findings', 'at')} for s in receipt['steps']]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    given = ap.add_mutually_exclusive_group(required=True)
    given.add_argument('--prompt', help='what to model; the tool draws the turnaround sheet first')
    given.add_argument('--image', type=Path, help='a turnaround sheet or a single view')
    given.add_argument('--model', type=Path, help='a Forge asset3d kit project to improve')
    ap.add_argument('--layout', default='side,front,top,back', help='views of --image in reading order')
    ap.add_argument('--route', choices=('loft', 'hull'), default='loft',
                    help='loft: a real mesh of fitted cross-sections (props); hull: carved silhouettes (any shape, rougher)')
    ap.add_argument('--name', default='model')
    ap.add_argument('--out', type=Path)
    ap.add_argument('--seconds', type=float, default=900, help='time budget for --model')
    args = ap.parse_args()
    out = (args.out or (args.model / 'out' / 'laya3d' if args.model else Path.cwd() / 'laya3d-out')).resolve()
    out.mkdir(parents=True, exist_ok=True)
    log = lambda line: print(line, flush=True)  # noqa: E731
    started = time.perf_counter()
    if args.model:
        result = from_model(args.model, out, args.seconds, log)
    else:
        generated = None
        sheet = args.image
        layout = args.layout
        if args.prompt:
            layout = PROMPT_LAYOUT if args.layout == ap.get_default('layout') else args.layout
            sheet, generated = generate_sheet(args.prompt, out, layout)
            log(f"  sheet drawn in {generated['seconds']} s -> {sheet}")
        result = from_image(Path(sheet).resolve(), layout_spec(args.name, layout), out, log, args.route)
        if generated:
            result['generated'] = {**generated, 'sheet': str(sheet)}
    result.update(schema='neyvia.laya3d-model/1', totalSeconds=round(time.perf_counter() - started, 1), modelCalls=0, paidCalls=0,
                  imageCalls=1 if result.get('generated') else 0)  # the drawn sheet is one provider image call, said plainly
    (out / 'receipt.json').write_text(json.dumps(result, indent=1, default=str), encoding='utf-8')
    print('LAYA 3D:', json.dumps({k: result.get(k) for k in ('kind', 'totalSeconds', 'model', 'stagesImage', 'findings')}), flush=True)


if __name__ == '__main__':
    main()
