"""LAYA inverse graphics adapter: sheet pixels -> CL observation -> CL shape program ->
native Blender mesh -> same-camera renders -> predicates.

The shared core owns judge, retention, rollback and episodes. This adapter only
observes and proposes the next program edit from a fixed ladder. No external mesh
generator, learned head, paid model or unrestricted program interpreter is used.
"""
import hashlib
import json
from pathlib import Path
import uuid

import numpy as np
from PIL import Image

from . import Adapter
from .gamedev import call, edit_session

MANUAL = Path(__file__).resolve().parents[3] / 'manuals/cl/laya-3d.cl'
# Each edit is one proposal; the core keeps it only if findings strictly shrink.
LADDER = [('visual-hull', {'hull': True, 'tolerance': 1, 'resolution': 64}),
          ('tight-silhouette', {'tolerance': 0}),
          ('finer-hull', {'resolution': 96}),
          # only for a left-right symmetric object (its front outline is its own mirror)
          ('symmetric-hull', {'symmetric': True}),
          ('smooth-surface', {'smooth': 1}),
          ('smoother-surface', {'smooth': 2}),
          ('project-texture', {'texture': True}),
          # deeper rungs, each kept only when the finer outline and colour bands shrink
          ('finest-hull', {'resolution': 128}),
          ('finest-smooth', {'smooth': 3}),
          ('clean-seams', {'seams': 3}),
          # one blended UV atlas (a game-ready single texture) instead of a material per drawn view
          ('blend-bake', {'bake': True, 'sharpness': 24}),
          ('soft-blend-bake', {'bake': True, 'sharpness': 12})]
# Loft route: a real mesh (a stack of superellipse sections) read from the outlines and fitted to every drawing.
LOFT_LADDER = [('read-profiles', {'loft': 'read'}),
               # every section and every non-anchor camera solved together from all drawings' outline edges, in a loop
               # of damped Gauss-Newton steps (about a second); trial-and-error refinement only polishes after it
               ('solve-sections', {'loft': 'solve', 'huber': 1.5}),
               ('refine-loft', {'loft': 'refine'}),
               # a box-like prop (a chest's lid lies on its side): the front and side outlines, each pushed along its
               # own line of sight, intersected; kept only when every drawing agrees better than with the loft
               ('carve-box', {'loft': 'box'}),
               ('blend-bake', {'bake': True, 'sharpness': 24}),
               # (registered-bake, the three-quarter drawings' outline band warped onto the model's own outline before
               # the bake (texture_register), is left out: reverted on every prop, see the laya-3d manual)
               ('soft-blend-bake', {'bake': True, 'sharpness': 12})]
LADDERS = {'hull': LADDER, 'loft': LOFT_LADDER}
LOFT_STAGES = {'fit': {'keys': ('a', 'b', 'cx', 'cy'), 'steps': (.03, .012)},
               'round': {'keys': ('n',), 'steps': (.03, .012)},
               'refit': {'keys': ('a', 'b', 'cx', 'cy', 'n'), 'steps': (.012,)},
               'refine': {'keys': ('a', 'b', 'cx', 'cy', 'n'), 'steps': (.006,)}}
GUARDS = {'outline_iou_mean': 'min', 'colour_error_mean': 'max'}


def vocabulary():
    return [r for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith('-- @predicate ')
            for r in [json.loads(line[14:])] if 'laya3d' in r.get('domains', [])]


def native(source):
    return {**source, 'domain': 'blender'}


def program(observation, options):
    """CL shape program text from the observation and the current option set."""
    name = observation['id']
    from .image_loft import with_cameras
    observation = with_cameras(observation, options.get('cameras'))
    used = [v for v in observation['views'] if not v.get('excluded')]
    if options.get('loftRows') or options.get('box'):
        from .image_loft import dense
        # a box kept where no loft was (a stool's loft explains less than the first block) needs no stack: the
        # placeholder rows below are replaced by the box's own operations
        rows = options.get('loftRows') or [[0, 0, 0, .1, .1, 2], [.1, 0, 0, .1, .1, 2]]
        sections = [[round(float(x), 5) for x in r] for r in dense(rows, 3)]
        body = {'name': name, 'sections': sections, 'sides': 96, 'colour': observation['colour']}
        if options.get('hollow'):
            body['hollow'] = {k: options['hollow'][k] for k in ('wall', 'depth')}
            top = options['hollow'].get('top')
            if top is not None:
                # the wall runs straight up to the drawn top at the rim's width (no rounded shoulder over the opening)
                at = max((r for r in sections if r[0] <= top + 1e-6), key=lambda r: r[0])
                body['sections'] = [r if r[0] <= top + 1e-6 else [r[0], r[1], r[2], at[3], at[4], r[5]] for r in sections]
        operations = [('sweep', body)]
        if options.get('box'):
            # the front prism intersected with the side prism: flat faces, sharp corners, an arch lying on its side
            # (and, when the drawings round the upright edges, a rounded rectangle seen from above)
            first, *others = options['box']
            def cut(target, piece):
                # what the drawing shows as background inside its outline (between legs, inside a handle) is cut out
                # along the same line of sight
                return [op for k, gap in enumerate(piece.get('gaps') or [])
                        for op in (('prism', {'name': f'{target}-gap-{k}', 'loop': gap, 'axis': piece['axis'],
                                              'depth': piece['depth'] + .5, 'colour': observation['colour']}),
                                   ('boolean', {'target': target, 'operand': f'{target}-gap-{k}', 'operation': 'DIFFERENCE'}))]
            operations = [('prism', {'name': name, 'loop': first['loop'], 'axis': first['axis'], 'depth': first['depth'],
                                     'colour': observation['colour']})] + cut(name, first)
            for k, other in enumerate(others):
                last = k == len(others) - 1
                operations += [('prism', {'name': f'{name}-{other["view"]}', 'loop': other['loop'], 'axis': other['axis'],
                                          'depth': other['depth'], 'colour': observation['colour']})] + \
                              cut(f'{name}-{other["view"]}', other) + \
                              [('boolean', {'target': name, 'operand': f'{name}-{other["view"]}', 'operation': 'INTERSECT',
                                            **({'smoothAngle': 35, 'detail': 3} if last else {})})]
        if options.get('box') and options.get('boxBumps'):
            pieces = []
            for b in options['boxBumps']:
                piece = f'{name}-{b["view"]}'
                operations.append(('prism', {'name': piece, 'loop': b['loop'], 'axis': b['axis'], 'depth': b['depth'],
                                             'colour': observation['colour']}))
                if b.get('clip'):
                    # the other drawing's whole outline, its see-through gaps cut: the piece shows only where both
                    # drawings have the prop (uncut, a bookshelf's plinth seen from the side ran on between its front
                    # feet, and Blender filled the gap the numpy splat, which clips by the drawn mask, left open)
                    clip = {k: b['clip'][k] for k in ('loop', 'axis', 'depth')}
                    operations += [('prism', {'name': piece + '-clip', **clip, 'colour': observation['colour']})] + \
                                  cut(piece + '-clip', b['clip']) + \
                                  [('boolean', {'target': piece, 'operand': piece + '-clip', 'operation': 'INTERSECT'})]
                pieces.append(piece)
            operations.append(('join', {'target': name, 'parts': pieces}))
        if options.get('legs') and not options.get('box'):
            # legs: straight tubes from under the body to the floor, their tops buried in it
            from .loft_parts import ops
            tubes = ops(f'{name}-leg', options['legs'], observation['colour'])
            operations += tubes + [('join', {'target': name, 'parts': [a['name'] for _, a in tubes]})]
        if options.get('loftParts') and not options.get('box'):
            # what one stack cannot make (a curved guard, a handle) is a tube along the part's drawn centreline,
            # joined into the body: one mesh, one atlas
            from .loft_parts import ops
            tubes = ops(name, options['loftParts'], observation['colour'])
            operations += tubes + [('join', {'target': name, 'parts': [a['name'] for _, a in tubes]})]
    elif not options.get('hull'):
        # Naive baseline: the anchor view's box, with depth equal to its shorter side.
        operations = [('primitive', {'name': name, 'kind': 'box', 'location': [0, 0, 0],
                                     'scale': observation['baselineHalfExtents'], 'colour': observation['colour']})]
    else:
        operations = [('visual_hull', {'name': name, 'bounds': observation['bounds'], 'resolution': options['resolution'],
                                       'tolerance': options['tolerance'], 'quorum': options.get('quorum', 0), 'colour': observation['colour'],
                                       'views': [{'view': v['view'], 'camera': v['camera'], 'maskHex': v['maskHex']} for v in used] +
                                                (mirrored_hull_views(observation, used) if options.get('symmetric') else [])})]
        # A remesh at the original voxel pitch can close a hull that intersects itself after relaxation.
        remesh_only = options.get('remeshOnly') and not options.get('smooth')
        operations.append(('smooth', {'target': name, 'pitch': 1.0 if remesh_only else .75, 'factor': .5,
                                      'iterations': 0 if remesh_only else max(2, 4 * int(options.get('smooth', 0))),
                                      'preserve': not remesh_only}))
        if options.get('mirror'):
            operations.append(('mirror', {'target': name, 'axis': 0}))
    if options.get('hull') or options.get('loftRows') or options.get('box'):
        if options.get('bake'):
            registered = options.get('registered') or {}
            used = [{**v, 'texture': registered[v['view']]['texture']} if v['view'] in registered else v for v in used]
            views = [{'view': v['view'], 'path': v['texture'], 'camera': v['camera']} for v in used]
            # a drawing that failed the outline check paints only what no trusted drawing covers (trust to the 4th:
            # where it is the only view facing the surface, a trusted neighbour still wins)
            trusted = options.get('viewTrust', {})
            views = [{**v, 'trust': round(float(trusted.get(v['view'].removesuffix('-mirrored'), 1.)) ** 4, 6)}
                     for v in views + mirrored_views(observation, used)]
            operations.append(('bake_texture', {'target': name, 'views': views,
                                                'sharpness': float(options.get('sharpness', 24)), 'size': 2048}))
        elif options.get('texture'):
            views = [{'view': v['view'], 'path': v['texture'], 'camera': v['camera']} for v in used]
            operations.append(('project_texture', {'target': name, 'views': views + mirrored_views(observation, used),
                                                   'seamPasses': int(options.get('seams', 0))}))
    return 'CL 1.1\nL shape-program v1 -- LAYA inverse graphics; fitted cameras are measurements, masks are observed data\n' + \
        '\n'.join('shape.' + op + '(' + json.dumps(args, separators=(',', ':')) + ')' for op, args in operations) + '\n'


def prepare(source):
    if '_observation' in source: return
    owner, session = edit_session(source, 'blender')  # Blender builds and renders the model
    if source.get('modelPath'):
        path = owner.safe_path(source['modelPath'], project=session['projectPath'])
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved.get('schema') != 'neyvia.shape-model.v2': raise ValueError('Expected a persisted LAYA shape model')
        for view in saved['observation']['views']:
            if hashlib.sha256(Path(view['path']).read_bytes()).hexdigest() != view['sha256']:
                raise ValueError('Persisted source view changed')
        source.update(_directory=str(path.parent), _observation=saved['observation'], _options=saved['options'],
                      _program=saved['program'], _ladder=saved['ladder'])
        if source.get('_allowBuild'): call(native(source), 'shape_program', {'program': source['_program']})
        return
    if not source.get('_allowBuild'):
        raise ValueError('Build with scene.improve(domain="laya3d") first; transcribe observes a live modelPath without rebuilding')
    from .image_sheets import see_sheet
    sheet = owner.safe_path(source['sheet'], project=session['projectPath'])
    directory = owner.safe_path('laya3d/' + source['spec']['object'] + '-' + uuid.uuid4().hex[:8], project=session['projectPath'])
    source['_observation'] = see_sheet(sheet, directory / 'eyes', source['spec'])
    route = source.get('route') or source['spec'].get('route') or 'hull'
    if route not in LADDERS: raise ValueError('LAYA 3D route is hull or loft')
    source.update(_directory=str(directory), _options={'route': route}, _ladder=0)
    source['_program'] = program(source['_observation'], source['_options'])
    call(native(source), 'shape_program', {'program': source['_program']})
    (directory / 'initial.cl').write_text(source['_program'], encoding='utf-8')
    persist(source)


def persist(source):
    path = Path(source['_directory']) / 'model.json'
    path.write_text(json.dumps({'schema': 'neyvia.shape-model.v2', 'program': source['_program'], 'options': source['_options'],
                                'ladder': source['_ladder'], 'observation': source['_observation']}, indent=1), encoding='utf-8')
    return str(path)


def _symmetric(view, limit=.85):
    """A front or back silhouette that matches its own left-right flip (about its centre column)."""
    from .image_cameras import hm
    mask = hm.decode(view['maskHex'])
    cols = np.nonzero(mask.any(axis=0))[0]
    if not len(cols):
        return False
    shift = int(round(cols[0] + cols[-1] - (mask.shape[1] - 1)))
    flipped = np.roll(mask[:, ::-1], shift, axis=1)
    return float((mask & flipped).sum() / max((mask | flipped).sum(), 1)) >= limit


def mirrored_views(observation, used):
    """Texture views for the side no drawing shows. A left-right symmetric object (its front or back silhouette is
    its own mirror) seen from one side looks, from the other side, exactly like that view flipped: the camera is
    yaw -> -yaw, roll -> -roll, with offsets solved so the mirror plane (the bounds centre) maps onto itself."""
    from .image_cameras import hm
    axis = {v['view']: hm.rotation(v['camera'])[2] for v in used}
    fronts = [v for v in used if abs(axis[v['view']][1]) > .8]
    if not fronts or not any(_symmetric(v) for v in fronts):
        return []
    low, high = (np.asarray(b, float) for b in observation['bounds'])
    centre = (low + high) / 2
    out = []
    for v in used:
        x = axis[v['view']][0]
        if abs(x) < .6 or any(axis[o['view']][0] * x < -.25 for o in used):
            continue  # not a side view, or the other side is drawn already
        path = Path(v['texture'])
        flipped = path.with_name(path.name.replace('-texture.png', '-texture-mirror.png'))
        if not flipped.is_file():
            continue
        out.append({'view': v['view'] + '-mirrored', 'path': str(flipped), 'camera': mirror_camera(v['camera'], centre)})
    return out


def mirror_camera(camera, centre):
    """The camera that sees the mirror image (about the plane x = centre[0]) of what this camera sees, flipped left-right:
    yaw -> -yaw, roll -> -roll, offsets solved so the centre maps onto the mirrored pixel."""
    from .image_cameras import hm
    mirrored = {**camera, 'yaw': -float(camera.get('yaw', 0)), 'roll': -float(camera.get('roll', 0)), 'offset': [0, 0]}
    ua, va, _ = hm.project(np.asarray(centre, float)[None], camera)
    ub, vb, _ = hm.project(np.asarray(centre, float)[None], mirrored)
    mirrored['offset'] = [float(hm.FRAME - ua[0] - ub[0]), float(va[0] - vb[0])]
    return mirrored


def symmetric(observation):
    used = [v for v in observation['views'] if not v.get('excluded')]
    from .image_cameras import hm
    fronts = [v for v in used if abs(hm.rotation(v['camera'])[2][1]) > .8]
    return bool(fronts) and all(_symmetric(v) for v in fronts)


def mirrored_hull_views(observation, used):
    """Each oblique view's silhouette flipped, seen by the mirrored camera: for a symmetric object it carves the
    corners on the side no oblique drawing shows (front and back mirrors add nothing, so they are skipped)."""
    from .image_cameras import hm
    low, high = (np.asarray(b, float) for b in observation['bounds'])
    centre = (low + high) / 2
    out = []
    for v in used:
        if abs(hm.rotation(v['camera'])[2][0]) < .15:
            continue
        flipped = np.ascontiguousarray(hm.decode(v['maskHex'])[:, ::-1])
        out.append({'view': v['view'] + '-mirrored', 'camera': mirror_camera(v['camera'], centre), 'maskHex': hm.encode(flipped)})
    return out


def _measure(expected, actual_path):
    target = Image.open(expected['path']).convert('RGBA'); rendered = Image.open(actual_path).convert('RGBA')
    t, r = np.asarray(target).astype(float), np.asarray(rendered).astype(float)
    a, b = t[:, :, 3] > 128, r[:, :, 3] > 128
    both = a & b
    # Regional colour: 8-pixel blocks, so drifted AI detail is not scored as wrong colour.
    def blocks(rgb, mask):
        weight = mask.reshape(16, 8, 16, 8).sum(axis=(1, 3))
        total = (rgb * mask[..., None]).reshape(16, 8, 16, 8, 3).sum(axis=(1, 3))
        return total / np.maximum(weight, 1)[..., None], weight >= 16
    ct, wt = blocks(t[:, :, :3], a); cr, wr = blocks(r[:, :, :3], b)
    shared = wt & wr
    colour = float(np.abs(ct - cr).mean(axis=2)[shared].mean() / 255) if shared.any() else 1.
    from .image_parts import components
    parts = len(components(b)) if b.any() else 0
    def extent(mask):
        yy, xx = np.nonzero(mask)
        return np.array([xx.max() - xx.min() + 1, yy.max() - yy.min() + 1]) if mask.any() else np.zeros(2)
    # Extent error relative to the object's size: a one-pixel slip on a thin prop is ~1%, not 15%.
    want, got = extent(a), extent(b)
    proportion = float(np.abs(want - got).max() / max(want.max(), 1))
    return {'outlineIoU': round(float(both.sum() / max((a | b).sum(), 1)), 6),
            'partMatch': round(min(expected['parts'], parts) / max(expected['parts'], parts, 1), 6),
            'proportionError': round(proportion, 6),
            'colourError': round(colour, 6)}


def transcribe(source):
    if "program" in source:
        from .forma import evaluate
        facts = evaluate(source["program"],asset=source.get("asset"))
        return {"surface":"authored-shape-program","nodes":facts["nodes"],"truncated":False,
                "provenance":{"provider":"forma","program":source["program"]}}
    prepare(source)
    from .image_loft import with_cameras
    views = with_cameras(source['_observation'], source['_options'].get('cameras'))['views']; directory = Path(source['_directory'])
    digest = hashlib.sha256(source['_program'].encode()).hexdigest()
    # Content-addressed renders: the same live program must yield the identical Scene.
    rendered = call(native(source), 'canonical', {'path': str(directory / 'renders' / digest[:16]), 'collection': 'LAYA shape program',
                                                  'framing': {'center': [0, 0, 0], 'size': 2.56}, 'views': [v['view'] for v in views],
                                                  'sourceColour': True, 'replace': True, 'allowBlank': True,
                                                  'cameras': {v['view']: v['camera'] for v in views}})
    if rendered['programSha256'] != digest:
        raise ValueError('This live session contains another model; resume the modelPath with scene.improve')
    nodes = []
    for expected, actual in zip(views, rendered['views']):
        nodes.append({'id': expected['view'], 'kind': 'reference-view' if expected.get('excluded') else 'view-measurement',
                      'certainty': 'observed', 'attributes': {'role': expected['role'], 'cell': expected['cell']['index'],
                                                              'sourceParts': expected['parts']},
                      'measurements': _measure(expected, actual['path']), 'relations': {}})
    judged = [n['measurements'] for n in nodes if n['kind'] == 'view-measurement']
    # exact drawings (front, side, back) are drawn to measure; three-quarter ones are the generator's guess at
    # perspective. Each view's outline error counts by its weight: the worst view is the worst weighted shortfall,
    # the mean is weighted. Raw per-view numbers stay as evidence (and the unweighted min/mean beside them).
    from .image_cameras import weight
    # a turned prop looks the same from every side: its in-between drawings are as exact as its front, and the
    # raised ones are the only drawings that show an open top, so every view counts fully
    turned = bool(source['_options'].get('lathe'))
    weights = [1. if turned else weight(v) for v, n in zip(views, nodes) if n['kind'] == 'view-measurement']
    for n, w in zip([n for n in nodes if n['kind'] == 'view-measurement'], weights): n['attributes']['weight'] = round(w, 4)
    worst = round(min(1 - w * (1 - m['outlineIoU']) for m, w in zip(judged, weights)), 6)
    mean = round(float(np.average([m['outlineIoU'] for m in judged], weights=weights)), 6)
    # an untextured model is one flat colour: its colour error against the painted drawings is shading noise, and a
    # shape edit must not win or lose on it. Until a texture exists, model colour is reported unmeasured (1.0, every
    # colour band open) and constant, so shape steps are judged on outlines; the per-view numbers stay as evidence
    textured = 'shape.bake_texture(' in source['_program'] or 'shape.project_texture(' in source['_program']
    colour_mean = round(float(np.mean([m['colourError'] for m in judged])), 6) if textured else 1.0
    colour_max = max(m['colourError'] for m in judged) if textured else 1.0
    # Predicates read the model node: per-view numbers are evidence; bands over the
    # worst and mean view make a continuous improvement a strict finding reduction.
    nodes.append({'id': 'model', 'kind': 'shape-model', 'certainty': 'observed',
                  'attributes': {'views': len(judged), 'options': source['_options']}, 'relations': {},
                  'measurements': {'outlineIoUMin': worst, 'outlineIoUMean': mean,
                                   'outlineIoUMinRaw': min(m['outlineIoU'] for m in judged),
                                   'outlineIoUMeanRaw': round(float(np.mean([m['outlineIoU'] for m in judged])), 6),
                                   'colourErrorMean': colour_mean, 'colourMeasured': textured,
                                   # sizes weigh like outlines: a three-quarter drawing's bounding box is the generator's guess
                                   'extentErrorMean': round(float(np.average([m['proportionError'] for m in judged], weights=weights)), 6),
                                   'extentErrorMeanRaw': round(float(np.mean([m['proportionError'] for m in judged])), 6),
                                   'partMatchMin': min(m['partMatch'] for m in judged),
                                   # a game asset carries one UV atlas texture (one material, one draw call)
                                   'textureAtlas': int('shape.bake_texture(' in source['_program'])}})
    from . import forma
    provider = "blender"
    # Keep the sheet-camera judge and measure the actual hull mesh for Blender-only operations.
    if forma.binary():
        cache = source.setdefault("_geometryByProgram",{})
        if digest not in cache:
            try:
                geometry = forma.evaluate(source['_program'])
            except (forma.Unsupported,ValueError):
                geometry = None
                if source.get("_allowBuild"):
                    import tempfile
                    from .forma_asset import optional_review
                    with tempfile.TemporaryDirectory(dir=directory) as temp:
                        exported = call(native(source),"export",{"path":str(Path(temp)/"candidate.glb"),"collection":"LAYA shape program"})
                        geometry = optional_review(exported["path"])
            cache[digest] = geometry and geometry.get("nodes",[])
        if cache[digest]:
            nodes.extend({**node,"id":"geometry:"+node["id"]} for node in cache[digest])
            provider = "blender+forma"
    metrics = {'outline_iou_min': worst, 'outline_iou_mean': mean,
               'outline_iou_mean_raw': round(float(np.mean([m['outlineIoU'] for m in judged])), 6),
               'colour_error_mean': colour_mean, 'colour_error_max': colour_max}
    return {'schema': 'neyvia.scene.v1', 'domain': 'laya3d', 'surface': 'native-render', 'nodes': nodes, 'metrics': metrics,
            'truncated': False,
            'provenance': {'provider':provider,'sourceSha256': source['_observation']['sourceSha256'], 'programSha256': digest,
                           'renderPixelSha256': [hashlib.sha256(np.asarray(Image.open(v['path']).convert('RGBA')).tobytes()).hexdigest() for v in rendered['views']], 'options': source['_options'],
                           'projection': source['_observation']['projection']},
            'unknown': ['Unseen surfaces and concavities are not recoverable from silhouettes alone.']}


def checkpoint(source):
    if "program" in source:
        return {"authored":source["program"]}
    return {'program': source['_program'], 'options': dict(source['_options'])}


def restore(source, saved):
    if "authored" in saved:
        source["program"] = saved["authored"]
        return
    call(native(source), 'shape_program', {'program': saved['program']})
    source['_program'], source['_options'] = saved['program'], saved['options']
    persist(source)


def next_edit(source):
    ladder = source['_ladder']
    steps = LADDERS[source['_options'].get('route', 'hull')]
    while ladder < len(steps):
        name, change = steps[ladder]
        if name == 'tight-silhouette' and not source['_options'].get('hull'):
            # The first carve was rolled back. Rebuild the hull from its masks before tightening it.
            return ladder, 'remeshed-silhouette', {'hull': True, 'tolerance': 0, 'resolution': 64, 'remeshOnly': True}
        if change.get('symmetric') and not symmetric(source['_observation']):
            ladder += 1; source['_ladder'] = ladder  # does not apply to this object
            continue
        if (change.get('loft') not in (None, 'read', 'box') or change.get('bake')) and source['_options'].get('route') == 'loft' \
                and not source['_options'].get('loftRows') and not (change.get('bake') and source['_options'].get('box')):
            ladder += 1; source['_ladder'] = ladder  # no profile (and no box) was kept: nothing to fit or bake
            continue
        if change.get('loft') == 'round' and source['_options'].get('lathe'):
            ladder += 1; source['_ladder'] = ladder  # a turned profile stays round
            continue
        return ladder, name, change
    return None


def refit(source, finding):
    edit = next_edit(source)
    if edit is None: raise ValueError('The program edit ladder is exhausted')
    index, name, change = edit
    source['_ladder'] = index + 1  # Advances even if the core reverts this edit.
    source['_options'] = {**source['_options'], **change}
    if change.get('loft'):
        from . import image_loft, loft_parts, supports
        seen = image_loft.with_cameras(source['_observation'], source['_options'].get('cameras'))
        # legs under a body (a stool, a table) are found in the front and side drawings, paired in depth by the
        # three-quarter ones and taken out of every drawing; parts (a guard's arms, a handle) are found in the front
        # drawing and taken out of every drawing, so the stack of sections is read and solved from the body alone
        legs = supports.find(seen, cameras=change['loft'] == 'read')
        if legs and legs.get('cameras'):
            # the legs set the drawings' cameras once, at the read; the solve then keeps them (a round seat alone
            # would let them turn)
            source['_options']['cameras'] = {**source['_options'].get('cameras', {}), **legs['cameras']}
            seen = image_loft.with_cameras(seen, legs['cameras'])
        seen = supports.body_observation(seen, legs)
        parts, body_front = loft_parts.find(seen)
        if parts:
            # depth first: the parts sit at the body's depth centre, which the body read gives
            rows = source['_options'].get('loftRows') or image_loft.read(loft_parts.body_observation(seen, parts, body_front))
            seen = loft_parts.body_observation(seen, loft_parts.seat(parts, rows), body_front)
        if change['loft'] == 'read':
            rows = image_loft.read(seen); turned = image_loft.lathe(rows)
            if legs and not turned:
                # legs stand under the body: it starts just square enough to cover every leg's top (a table's top is a
                # rounded rectangle; as the read's ellipse its corners, where the legs stand, were cut away)
                rows = [[*r[:5], supports.cover(legs['legs'], rows)] for r in rows]
            source['_options']['loftRows'] = turned or rows
            source['_options']['lathe'] = turned is not None
        elif change['loft'] == 'solve':
            # a loop at two levels: Gauss-Newton steps inside the solve; around it, each drawing's outline gap sets
            # its trust and the solve runs again, so an inconsistent drawing counts less in shape, cameras and bake
            lathe = bool(source['_options'].get('lathe'))
            rows, record, *cameras = image_loft.solve(seen, source['_options']['loftRows'], iterations=60, cameras=not legs,
                                                     huber=float(change.get('huber', 1.5)), lathe=lathe)
            cameras = cameras[0] if cameras else {}  # with legs the cameras stay as the legs set them
            seen = image_loft.with_cameras(seen, cameras)
            gaps = image_loft.view_gaps(seen, rows); trust = image_loft.trust(gaps)
            if any(t < 1 for t in trust.values()):
                rows, again, *more = image_loft.solve(seen, rows, iterations=60, cameras=not legs, lathe=lathe, weights=trust,
                                                     huber=float(change.get('huber', 1.5)))
                more = more[0] if more else {}
                cameras = {**cameras, **more}; record = {**record, 'again': again}
                gaps = image_loft.view_gaps(image_loft.with_cameras(seen, more), rows); trust = image_loft.trust(gaps)
            rows = image_loft.flatten(rows, seen['views'][0]['camera']['scale'])
            source['_options']['loftRows'] = rows
            source['_options']['cameras'] = {**source['_options'].get('cameras', {}), **cameras}
            source['_options']['viewTrust'] = trust
            # an open top (a mug, a bucket) is seen from above: darker inside the rim than the body below it
            source['_options']['hollow'] = loft_parts.hollow(image_loft.with_cameras(seen, cameras), rows)
            source['_options']['loftFit'] = {**source['_options'].get('loftFit', {}), name: {**record, 'viewGaps': gaps, 'trust': trust}}
        elif change['loft'] == 'box':
            from .outline_box import carve, top_prism
            # the box's own loop: two readings of the outlines (the body with its bumps added back, or the whole
            # drawn outline with its gaps cut), each with its cameras and corner fit and the round-prop guard
            # the box carves the whole prop from the drawings as drawn (a blade, a handle are its outline), so it reads
            # them with the parts left in; loft parts are not added to a box
            whole = image_loft.with_cameras(source['_observation'], source['_options'].get('cameras'))
            chosen = carve(whole, source['_options'].get('viewTrust'), loft=source['_options'].get('loftRows'))
            top = top_prism(chosen['extents'], chosen['corner'], 1.1 / float(seen['views'][0]['camera']['scale']))
            source['_options']['box'] = chosen['box'] + ([top] if top else [])
            source['_options']['boxBumps'] = chosen['bumps']
            source['_options']['cameras'] = {**source['_options'].get('cameras', {}), **chosen['cameras']}
            source['_options']['loftFit'] = {**source['_options'].get('loftFit', {}), name: chosen['record']}
        elif change['loft'] == 'cameras':
            cameras, record = image_loft.fit_cameras(seen, source['_options']['loftRows'])
            source['_options']['cameras'] = {**source['_options'].get('cameras', {}), **cameras}
            source['_options']['loftFit'] = {**source['_options'].get('loftFit', {}), 'cameras': record}
        else:
            stage = LOFT_STAGES[change['loft']]
            keys = ('r',) if source['_options'].get('lathe') else stage['keys']
            rows, record = image_loft.fit(seen, source['_options']['loftRows'], keys, stage['steps'])
            source['_options']['loftRows'] = image_loft.flatten(rows, seen['views'][0]['camera']['scale'])
            source['_options']['loftFit'] = {**source['_options'].get('loftFit', {}), change['loft']: record}
        # after every loft step the parts are read through the cameras as they now are and seated on the body as
        # it now is: no part floats free of it
        whole = image_loft.with_cameras(source['_observation'], source['_options'].get('cameras'))
        legs = supports.find(whole)
        source['_options']['legs'] = supports.seat(legs['legs'], source['_options']['loftRows'])             if legs and source['_options'].get('loftRows') else []
        if legs: source['_options']['loftFit'] = {**source['_options'].get('loftFit', {}), 'legs': legs['record']}
        parts = loft_parts.find(supports.body_observation(whole, legs))[0]
        source['_options']['loftParts'] = [{'kind': p['kind'], 'spine': np.round(p['spine'], 5).tolist(),
                                            'radius': np.round(p['radius'], 5).tolist(),
                                            **({'flat': p['flat']} if p.get('flat') else {})}
                                           for p in loft_parts.seat(parts, source['_options']['loftRows'])] \
            if source['_options'].get('loftRows') else []
    if change.get('register'):
        # the live model's own same-camera renders (content-addressed by the retained program) are the target
        from .image_cameras import weight
        from .image_loft import with_cameras
        from .texture_register import register
        digest = hashlib.sha256(source['_program'].encode()).hexdigest()
        seen = with_cameras(source['_observation'], source['_options'].get('cameras'))
        source['_options']['registered'] = register([v for v in seen['views'] if weight(v) < 1],
                                                    Path(source['_directory']) / 'renders' / digest[:16], digest[:8])
    source['_program'] = program(source['_observation'], source['_options'])
    (Path(source['_directory']) / f'candidate-{index}-{name}.cl').write_text(source['_program'], encoding='utf-8')
    result = call(native(source), 'shape_program', {'program': source['_program']})
    persist(source)
    return {'edit': name, **result}


def seat_authored(source, finding):
    if "program" not in source:
        return {"changed":False}
    from .forma import evaluate
    nodes = evaluate(source["program"],asset=source.get("asset"))["nodes"]
    facts = next(n["measurements"] for n in nodes if n["id"]==finding["node"])
    for name in facts["suspendedGroup"]:
        source["program"] += '\nshape.move(' + json.dumps({"target":name,"by":[0,0,-facts["groupFloorGap"]]}) + ')'
    return {"changed":True,"program":source["program"]}


def make_adapter():
    return Adapter(transcribe=transcribe, vocabulary=vocabulary, fixes={'shape.refit': refit,'shape.seat':seat_authored},
                   checkpoint=checkpoint, restore=restore)
