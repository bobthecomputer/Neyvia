"""LAYA on Forge kits: a parts spec (packs/asset.json) -> fast native preview -> Scene facts -> predicates -> spec edits.

The Forge asset3d kit turns a design written as data into a game asset. A cheap model writes that design; this
adapter lets LAYA's shared core polish it with no model at all: the kit's --preview build renders the high poly with
its live materials in ~30 s (beauty, slot id, wear / dirt / roughness masks, part gaps), the facts below are plain
pixel and mesh measurements, and every fix is one reversible edit of the spec that the core keeps only when the
findings strictly shrink. Previews are cached by spec hash, so a rollback re-observes the identical Scene.

    python -m grant_agent.scene_core.forge_kit <project> [--steps 20] [--seconds 600]
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np
from PIL import Image

from . import Adapter, adapter as _adapter, improve, judge, register, transcribe as _transcribe

DOMAIN = 'forge3d'
MANUAL = Path(__file__).resolve().parents[3] / 'manuals/cl/laya-3d.cl'
BLENDER = r'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
FIXES = ('forge.glow_up', 'forge.separate', 'forge.wear_up', 'forge.wear_down', 'forge.grime_up', 'forge.grime_down',
         'forge.texture_up', 'forge.seat_part', 'forge.calm_slot', 'forge.panelize', 'forge.colorblock', 'forge.mount')


def vocabulary():
    return [r for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith('-- @predicate ')
            for r in [json.loads(line[14:])] if DOMAIN in r.get('domains', [])]


# ------------------------------------------------------------------------------------------------ observe

def _spec_path(source):
    return Path(source['project']) / 'packs' / 'asset.json'


def _spec_sha(source):
    return hashlib.sha256(_spec_path(source).read_bytes() + (Path(source['project']) / 'build.py').read_bytes()).hexdigest()


def _blender(source):
    from ..neyvia_gamedev import mac_program
    return source.get('blender') or shutil.which('blender') or mac_program('blender') or BLENDER


def _read_until_answer(proc, tail):
    """Lines from a resident preview until its FORGE-PREVIEW answer (None when the process ended)."""
    for line in proc.stdout:
        tail.append(line.rstrip())
        del tail[:-40]
        if line.startswith('FORGE-PREVIEW'):
            return line.split()[1] if len(line.split()) > 1 else ''
    return None


def _cold(source, project, out):
    """Start a resident Blender that builds the current spec, previews it into out, then waits for restyle requests."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0  # hidden: nothing on the desktop, no sound
    proc = subprocess.Popen([_blender(source), '-b', '--factory-startup', '-noaudio', '--python-exit-code', '1', '--python',
                             str(project / 'build.py'), '--', str(project), str(out), '--preview', '--serve'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding='utf-8', errors='replace', creationflags=flags)
    source['_server'] = proc
    tail = []
    answer = _read_until_answer(proc, tail)
    if answer != 'ok':
        stop(source)
        spec = [l for l in tail if 'FORGE-BUILD' in l]
        raise RuntimeError('kit preview failed: ' + ('; '.join(spec) or '\n'.join(tail[-12:])))


def stop(source):
    """End this run's resident Blender (only the process this adapter started)."""
    proc = source.pop('_server', None)
    if proc is not None and proc.poll() is None:
        try:
            proc.stdin.close()
            proc.wait(timeout=20)
        except Exception:  # noqa: BLE001
            proc.kill()


def preview(source):
    """Run (or reuse) the kit's preview for the current spec; returns the preview folder. A resident Blender keeps
    the built geometry, so a material-only edit is a restyle and re-render (~10 s) instead of a full start (~35 s)."""
    project = Path(source['project'])
    out = project / 'out' / 'forge' / 'laya' / _spec_sha(source)[:16]
    from . import forma
    from .forma_kit import kit_program
    asset = json.loads(_spec_path(source).read_text(encoding="utf-8"))["entries"][0]
    reason = "Forma unavailable (set FORMA_BIN or add forma to PATH)"
    if forma.binary():
        try:
            program, omissions = kit_program(asset, bodies_only=source.get("bodiesOnly", False))
            if not source.get("bodiesOnly") and (asset.get("materials") or asset.get("palette")):
                raise forma.Unsupported("Full material inspection needs Blender slot and shader masks")
            result = forma.evaluate(program)
        except (ValueError,TypeError,KeyError,IndexError) as exc:
            reason = str(exc)
            if source.get("bodiesOnly"):
                raise
        else:
            folder = out / ("forma-bodies" if source.get("bodiesOnly") else "forma")
            nodes = result["nodes"]
            facts = {"nodes": nodes, "metrics": {}, "parts": {}, "regions": {},
                     "findings": result["findings"], "omissions": omissions}
            folder.mkdir(parents=True, exist_ok=True)
            import tempfile
            with tempfile.NamedTemporaryFile(mode="w",dir=folder,delete=False,encoding="utf-8") as handle:
                json.dump(facts, handle)
            os.replace(handle.name, folder / "scene.json")
            source["_previewProvider"] = "forma"
            source["_routeReason"] = "body study" if omissions else "supported solid geometry"
            source.setdefault("_previews", []).append({"sha":out.name,"mode":"geometry","provider":"forma",
                                                       "milliseconds":result["elapsedMs"]})
            return folder
    if source.get("bodiesOnly"):
        raise ValueError(reason)
    source["_previewProvider"] = "blender"
    source["_routeReason"] = reason
    if (out / 'preview' / 'scene.json').is_file() or (out / 'preview' / 'preview.json').is_file():
        return out / 'preview'
    started = time.perf_counter()
    mode = 'cold'
    proc = source.get('_server')
    if proc is not None and proc.poll() is None:
        proc.stdin.write(json.dumps({'spec': str(_spec_path(source)), 'out': str(out)}) + '\n')
        proc.stdin.flush()
        tail = []
        answer = _read_until_answer(proc, tail)
        if answer == 'ok':
            mode = 'restyle'
        elif answer == 'error':
            stop(source)
            raise RuntimeError('kit restyle failed: ' + tail[-1])
        else:
            stop(source)  # geometry changed (or the process ended): build it fresh
    if mode == 'cold':
        _cold(source, project, out)
    if not (out / 'preview' / 'preview.json').is_file():
        raise RuntimeError('kit preview wrote no preview.json')
    source.setdefault('_previews', []).append({'sha': out.name, 'provider': 'blender', 'mode': mode, 'seconds': round(time.perf_counter() - started, 1)})
    return out / 'preview'


def _rgba(path):
    return np.asarray(Image.open(path).convert('RGBA')).astype(np.float32) / 255


def _lum(rgba):
    return rgba[..., 0] * .2126 + rgba[..., 1] * .7152 + rgba[..., 2] * .0722


CELL = 16  # px of the 384 px side view, about 11 mm on a 25 cm asset


def _largest_rect(grid):
    """Largest all-True axis-aligned rectangle in a boolean grid: (area, r0, c0, r1, c1) inclusive, or None."""
    rows, cols = grid.shape
    heights = np.zeros(cols, int)
    best = None
    for r in range(rows):
        heights = np.where(grid[r], heights + 1, 0)
        stack = []
        for c in range(cols + 1):
            h = heights[c] if c < cols else 0
            start = c
            while stack and stack[-1][1] >= h:
                start, hh = stack.pop()
                area = hh * (c - start)
                if hh and (best is None or area > best[0]):
                    best = (area, r - hh + 1, start, r, c - 1)
            stack.append((start, h))
    return best


def bare_regions(folder, meta):
    """Per part: the share of its flat camera-facing side-view area with no detail at all, and the largest such
    rectangle in spec coordinates (x, z). A detail is any change in the true geometry normal inside a cell."""
    views = meta['views']['side']
    if 'partid' not in views or 'normal' not in views:
        return {}
    pid_img = _rgba(folder / views['partid'])
    part = np.where(pid_img[..., 3] > .9, np.rint(pid_img[..., 0] * 64).astype(int), 0)
    nrm = _rgba(folder / views['normal'])[..., :3]
    res = part.shape[0]
    rows, cols = res // CELL, res // CELL
    owner = np.zeros((rows, cols), int)
    bare = np.zeros((rows, cols), bool)
    for r in range(rows):
        for c in range(cols):
            cp = part[r * CELL:(r + 1) * CELL, c * CELL:(c + 1) * CELL]
            cn = nrm[r * CELL:(r + 1) * CELL, c * CELL:(c + 1) * CELL]
            ids, counts = np.unique(cp, return_counts=True)
            owner[r, c] = ids[np.argmax(counts)]
            if len(ids) == 1 and ids[0] > 0:
                facing = abs(float(cn[..., 1].mean()) - 0.0) < 0.12  # normal -Y encodes as green 0
                flat = float(np.abs(cn - cn.reshape(-1, 3).mean(0)).max()) < 0.03
                bare[r, c] = facing and flat
    frame = meta['frame']
    scale, (cx, _, cz) = frame['orthoScale'], frame['centre']
    out = {}
    for k, pid in enumerate(meta['partIds'], start=1):
        mine = owner == k
        if mine.sum() < 12:
            continue
        rect = _largest_rect(bare & mine)
        entry = {'cells': int(mine.sum()), 'bareCells': int((bare & mine).sum()),
                 'bareFraction': round(float((bare & mine).sum() / mine.sum()), 4)}
        if rect and rect[0] >= 4:
            _, r0, c0, r1, c1 = rect
            to_x = lambda c: cx + (c * CELL / res - .5) * scale
            to_z = lambda r: cz - (r * CELL / res - .5) * scale
            entry['bareRect'] = [round(to_x(c0), 4), round(to_z(r1 + 1), 4), round(to_x(c1 + 1), 4), round(to_z(r0), 4)]
        out[pid] = entry
    return out


def measure(folder):
    """Plain pixel and mesh facts from one preview folder (deterministic for the same files)."""
    from scipy import ndimage
    from scipy.spatial import ConvexHull
    meta = json.loads((folder / 'preview.json').read_text(encoding='utf-8'))
    slots = {s['index']: s for s in meta['slots']}
    views = meta['views']
    ids, beauty = {}, {}
    for view, files in views.items():
        idp = _rgba(folder / files['id'])
        ids[view] = np.where(idp[..., 3] > .9, np.rint(idp[..., 0] * 64).astype(int), 0)
        if 'beauty' in files:
            beauty[view] = _rgba(folder / files['beauty'])
    stats = {i: {'px': 0, 'lum': [], 'rough': [], 'wear': [], 'dirt': [], 'glow': []} for i in slots}
    for view in ('front', 'three', 'close'):  # the flat masks exist for the three-quarter and close-up views
        if 'masks' in views[view]:  # one render: wear red, dirt green, roughness blue
            masks = _rgba(folder / views[view]['masks'])
            passes = {'wear': masks[..., 0], 'dirt': masks[..., 1], 'rough': masks[..., 2]}
        else:
            passes = {k: _rgba(folder / views[view][k])[..., 0] for k in ('wear', 'dirt', 'rough') if k in views[view]}
        lum = _lum(beauty[view])
        for i in slots:
            m = ids[view] == i
            if not m.any():
                continue
            st = stats[i]
            st['px'] += int(m.sum())
            st['lum'].append(lum[m])
            for k, img in passes.items():
                st[k].append(img[m])
    for view in ('front', 'three'):
        lum = _lum(beauty[view])
        for i in slots:
            m = ids[view] == i
            if m.sum() >= 12:
                stats[i]['glow'].append(lum[m])
    close_lum = _lum(beauty['close'])
    lap = np.abs(ndimage.laplace(ndimage.gaussian_filter(close_lum, .6)))
    total = sum(st['px'] for st in stats.values()) or 1
    nodes, slot_rows = [], []
    for i, s in slots.items():
        st = stats[i]
        if st['px'] < 40:
            continue
        cat = {k: np.concatenate(st[k]) if st[k] else np.zeros(1, np.float32) for k in ('lum', 'rough', 'wear', 'dirt')}
        inner = ndimage.binary_erosion(ids['close'] == i, iterations=2)
        row = {'share': round(st['px'] / total, 4), 'lum': round(float(cat['lum'].mean()), 4),
               'rough': round(float(cat['rough'].mean()), 4), 'wear': round(float(cat['wear'].mean()), 4),
               'dirt': round(float(cat['dirt'].mean()), 4),
               'texture': round(float(lap[inner].mean() * 100), 3) if inner.sum() >= 200 else None,
               'glow': round(float(np.percentile(np.concatenate(st['glow']), 90)), 4) if st['glow'] else None}
        median = float(np.median(cat['lum']))
        if median < .4 and st['px'] >= 200:
            # paint and plastic: scuffs that read as white patches; metal: only near-white flare (ribs and knurl
            # legitimately carry bright highlights)
            spill = cat['lum'] > (.8 if s['preset'] == 'metal' else median + .22)
            row['blotch'] = round(float(spill.mean()), 4)
        spec_slot = ':' not in s['slot']
        nodes.append({'id': 'slot:' + s['slot'], 'kind': 'material-slot', 'certainty': 'observed',
                      'attributes': {'preset': s['preset'], 'texture': s['texture'], 'spec': spec_slot},
                      'measurements': {k: v for k, v in row.items() if v is not None}, 'relations': {}})
        slot_rows.append((s, row, spec_slot))
    regions = bare_regions(folder, meta)
    for pid, p in meta['parts'].items():
        found = {'gapMm': round(p['gapM'] * 1000, 2)}
        if pid in regions:
            found['bareFraction'] = regions[pid]['bareFraction']
        attrs = {'nearest': p['nearest']}
        if p.get('joint'):
            found['jointCut'] = p['joint']['cut']
            attrs['cutBy'] = p['joint']['cutBy']
        nodes.append({'id': 'part:' + pid, 'kind': 'part', 'certainty': 'observed', 'attributes': attrs,
                      'measurements': found, 'relations': {}})
    # model-level facts: the numbers a release art director keeps reading
    glows = [r['glow'] for s, r, spec in slot_rows if s['preset'] == 'emissive' and spec and r['glow'] is not None]
    solid = [(s, r) for s, r, spec in slot_rows if spec and s['preset'] != 'emissive' and r['share'] >= .02]
    pair, sep = None, None
    for a in range(len(solid)):
        for b in range(a + 1, len(solid)):
            d = abs(solid[a][1]['lum'] - solid[b][1]['lum']) + .5 * abs(solid[a][1]['rough'] - solid[b][1]['rough'])
            if sep is None or d < sep:
                sep, pair = d, [solid[a][0]['slot'], solid[b][0]['slot']]
    blotchy = [(r.get('blotch', 0), s['slot']) for s, r, spec in slot_rows if spec and r['share'] >= .02]
    blotch, blotch_slot = max(blotchy) if blotchy else (0, None)
    painted = [(r['share'], r['wear']) for s, r, spec in slot_rows if s['preset'] in ('painted', 'polymer') and spec]
    dirty = [(r['share'], r['dirt']) for s, r, spec in slot_rows if s['preset'] != 'emissive']
    # tonal monotony: the largest share of the three-quarter view inside one 0.16-wide brightness window
    obj_lum = _lum(beauty['three'])[ids['three'] > 0]
    hist, _ = np.histogram(obj_lum, bins=50, range=(0, 1))
    monotony = float(np.convolve(hist, np.ones(8), 'valid').max() / max(len(obj_lum), 1))
    dominant = max(((r['share'], s['slot']) for s, r, spec in slot_rows if spec and s['preset'] == 'painted'), default=(0, None))[1]
    side = ids['side'] > 0  # the id pass's alpha is the silhouette
    yy, xx = np.nonzero(side)
    hull = ConvexHull(np.stack([xx, yy], 1)).volume if len(xx) > 10 else 1.
    model = {'glowMin': round(min(glows), 4) if glows else 1.0,
             'separationMin': round(sep, 4) if sep is not None else 1.0,
             'wearCover': round(sum(a * w for a, w in painted) / max(sum(a for a, _ in painted), 1e-6), 4) if painted else .05,
             'dirtCover': round(sum(a * w for a, w in dirty) / max(sum(a for a, _ in dirty), 1e-6), 4) if dirty else .05,
             'sideSolidity': round(float(side.sum() / max(hull, 1)), 4),
             'floating': sum(1 for p in meta['parts'].values() if p['gapM'] * 1000 > .3),
             'blotchMax': round(blotch, 2), 'monotony': round(monotony, 4)}  # 2 decimals: a guard, so pixel noise must not revert real edits
    nodes.append({'id': 'model', 'kind': 'forge-model', 'certainty': 'observed',
                  'attributes': {'asset': meta['asset'], 'separationPair': pair, 'blotchSlot': blotch_slot, 'dominantPaint': dominant},
                  'measurements': model, 'relations': {}})
    nodes = [n for n in nodes if n['kind'] == 'part'] + [n for n in nodes if n['kind'] != 'part']
    return {'nodes': nodes, 'metrics': {k: model[k] for k in ('glowMin', 'separationMin', 'wearCover', 'dirtCover', 'blotchMax')},
            'previewSeconds': meta['seconds'], 'parts': meta['parts'], 'regions': regions}


def transcribe(source):
    folder = preview(source)
    cached = folder / 'scene.json'
    if cached.is_file():
        facts = json.loads(cached.read_text(encoding='utf-8'))
    else:
        facts = measure(folder)
        cached.write_text(json.dumps(facts), encoding='utf-8')
    if source['_previewProvider']=='blender':
        from . import forma
        from .forma_kit import kit_program
        if forma.binary():
            asset = json.loads(_spec_path(source).read_text(encoding="utf-8"))["entries"][0]
            try:
                program, omissions = kit_program(asset,bodies_only=True)
                solids = forma.evaluate(program)
            except (forma.Unsupported,ValueError,KeyError,IndexError) as exc:
                source['_routeReason'] += "; body study unavailable: "+str(exc)
            else:
                source['_previewProvider'] = "blender+forma"
                facts["nodes"] = facts["nodes"] + [{**n,"id":"geometry:"+n["id"]} for n in solids["nodes"]]
                source.setdefault("_geometryTimes",[]).append(solids["elapsedMs"])
    source['_solidNodes'] = {n['id']:n for n in facts['nodes'] if n['kind']=='solid'}
    source['_parts'] = facts['parts']
    source['_regions'] = facts.get('regions', {})
    return {'surface': 'forge-kit-preview', 'nodes': facts['nodes'], 'metrics': facts['metrics'], 'truncated': False,
             'provenance': {'specSha256': folder.parent.name, 'provider':source['_previewProvider'], 'reason':source['_routeReason']}, 'unknown': facts.get("omissions",[]) if source['_previewProvider']=="forma" else ['Preview renders the high poly with live materials; the bake and LODs are checked by forge gate.']}


# ------------------------------------------------------------------------------------------------ act (reversible spec edits)

def checkpoint(source):
    return _spec_path(source).read_text(encoding='utf-8')


def restore(source, saved):
    _spec_path(source).write_text(saved, encoding='utf-8')


def _edit(source, change):
    path = _spec_path(source)
    pack = json.loads(path.read_text(encoding='utf-8'))
    before = json.dumps(pack, indent=1)
    note = change(pack['entries'][0])
    after = json.dumps(pack, indent=1)
    path.write_text(after, encoding='utf-8')
    return {'edit': note, 'changed': after != before}


def _clamp(v, lo, hi):
    return round(max(lo, min(hi, v)), 4)


def glow_up(source, finding):
    def change(a):
        hit = []
        for key, m in a['materials'].items():
            if m.get('preset') == 'emissive':
                m['strength'] = _clamp(float(m.get('strength', 6)) * 1.6, 1, 60)
                hit.append(f"{key} strength {m['strength']}")
        return 'brighter glow: ' + ', '.join(hit)
    return _edit(source, change)


def separate(source, finding):
    pair = finding['evidence'].get('attributes.separationPair') or []
    def change(a):
        mats = a['materials']
        if len(pair) != 2 or not all(k in mats for k in pair):
            return 'no separable pair'
        defaults = {'painted': .58, 'metal': .32, 'polymer': .62, 'rubber': .88}
        r = {k: float(mats[k].get('roughness', defaults.get(mats[k].get('preset'), .5))) for k in pair}
        rough_k, gloss_k = sorted(pair, key=lambda k: -r[k])
        mats[rough_k]['roughness'] = _clamp(r[rough_k] + .12, .15, .92)
        mats[gloss_k]['roughness'] = _clamp(r[gloss_k] - .1, .15, .92)
        return f"roughness apart: {rough_k} {mats[rough_k]['roughness']}, {gloss_k} {mats[gloss_k]['roughness']}"
    return _edit(source, change)


def _wear(step):
    def fix(source, finding):
        def change(a):
            hit = []
            for key, m in a['materials'].items():
                # chips reveal primer on paint; rubber and plastic only ever lose wear, never gain white chips
                if m.get('preset') == 'painted' or (step < 0 and m.get('preset') == 'polymer'):
                    base = {'painted': .5, 'polymer': .3}[m['preset']]
                    m['wear'] = _clamp(float(m.get('wear', base)) + step, .05, .95)
                    hit.append(f"{key} {m['wear']}")
            return 'wear ' + ('up: ' if step > 0 else 'down: ') + ', '.join(hit)
        return _edit(source, change)
    return fix


def _grime(step):
    def fix(source, finding):
        def change(a):
            a['grime'] = _clamp(float(a.get('grime', .45)) + step, .05, 1.2)
            for m in a['materials'].values():
                if 'grime' in m:
                    m['grime'] = _clamp(float(m['grime']) + step, .05, 1.2)
            return f"grime {a['grime']}"
        return _edit(source, change)
    return fix


def texture_up(source, finding):
    key = finding['node'].split(':', 1)[1]
    def change(a):
        m = a['materials'].get(key)
        if not m:
            return 'no such slot'
        m['texture_strength'] = _clamp(float(m.get('texture_strength', .35)) * 1.5, .05, 1.6)
        return f"{key} texture_strength {m['texture_strength']}"
    return _edit(source, change)


def seat_solid(source, finding):
    node = source['_solidNodes'].get(finding['node'])
    if not node or source['_previewProvider']!='forma':
        return {"changed":False}
    def change(asset):
        members = node["measurements"]["suspendedGroup"]
        for part in asset["parts"]:
            if part["id"] in members or (part.get("mirror") and part["id"]+"_mirror" in members):
                shift = list(part.get("offset",[0,0,0]))
                shift[2] -= node['measurements']['groupFloorGap']
                part['offset'] = shift
        return ", ".join(members)+" seated on the floor"
    return _edit(source,change)


def seat_part(source, finding):
    pid = finding['node'].split(':', 1)[1]
    info = (source.get('_parts') or {}).get(pid) or {}
    towards, gap = info.get('towards'), float(info.get('gapM') or 0)
    def change(a):
        part = next((p for p in a['parts'] if p.get('id') == pid), None)
        if part is None or not towards or gap <= 0:
            return f'{pid}: not a spec part or no direction'
        k = (gap + .0003) / gap  # close the gap and sink 0.3 mm
        off = part.get('offset', [0, 0, 0])
        part['offset'] = [round(o + t * k, 5) for o, t in zip(off, towards)]
        return f"{pid} offset {part['offset']}"
    return _edit(source, change)


def calm_slot(source, finding):
    """White blotches on a dark slot: less wear there, and a metal a little rougher so polish stops flaring."""
    key = finding['evidence'].get('attributes.blotchSlot')
    def change(a):
        m = a['materials'].get(key)
        if not m:
            return 'no such slot'
        base = {'painted': .5, 'metal': .4, 'polymer': .3}.get(m.get('preset'), .3)
        m['wear'] = _clamp(float(m.get('wear', base)) - .3, 0, .95)
        if m.get('preset') == 'metal':
            m['roughness'] = _clamp(float(m.get('roughness', .32)) + .1, .15, .92)
        return f"{key} calmer: wear {m['wear']}" + (f", roughness {m['roughness']}" if m.get('preset') == 'metal' else '')
    return _edit(source, change)


def _keepouts(part, pad=.002):
    """Spec rectangles (x0, z0, x1, z1) the side detail already uses for printed marks, which the normal pass can't see."""
    boxes = []
    for d in part.get('details', []):
        if d.get('type') == 'stencil' and d.get('face', 'both') in ('both', '+y', '-y'):
            u, v = d.get('at', [0, 0])
            h = float(d.get('height', .005))
            w = len(str(d.get('text', 'A'))) * h * .62
            boxes.append((u - w / 2 - pad, v - h / 2 - pad, u + w / 2 + pad, v + h / 2 + pad))
    return boxes


def _clear_of(rect, boxes):
    """Largest axis-aligned piece of rect that overlaps none of the boxes (left/right/below/above each one)."""
    x0, z0, x1, z1 = rect
    for b in boxes:
        if b[0] < x1 and b[2] > x0 and b[1] < z1 and b[3] > z0:
            pieces = [(x0, z0, min(x1, b[0]), z1), (max(x0, b[2]), z0, x1, z1),
                      (x0, z0, x1, min(z1, b[1])), (x0, max(z0, b[3]), x1, z1)]
            pieces = [_clear_of(q, boxes) for q in pieces if q[2] - q[0] > 0 and q[3] - q[1] > 0]
            return max(pieces, key=lambda q: (q[2] - q[0]) * (q[3] - q[1]), default=(x0, z0, x0, z0))
    return rect


def panelize(source, finding):
    """A design move on the largest bare flat area of a part's side: a recessed panel with corner screws, or a bank
    of vent slots when the area is long and low. Profile parts drawn in the side view only (face both)."""
    pid = finding['node'].split(':', 1)[1]
    rect = ((source.get('_regions') or {}).get(pid) or {}).get('bareRect')
    def change(a):
        part = next((p for p in a['parts'] if p.get('id') == pid), None)
        if part is None or rect is None or part.get('type') != 'profile' or part.get('view', 'xz') != 'xz':
            return f'{pid}: no side-view profile or no bare area'
        m = .003
        x0, z0, x1, z1 = _clear_of((rect[0] + m, rect[1] + m, rect[2] - m, rect[3] - m), _keepouts(part))
        w, h = x1 - x0, z1 - z0
        if w < .012 or h < .008:
            return f'{pid}: bare area too small'
        details = part.setdefault('details', [])
        if w / h > 2.2 and h >= .012:
            count = max(2, min(7, int((h - .004) / .0045)))
            step = (h - .004) / max(count - 1, 1)
            details.append({'type': 'inset', 'face': 'both', 'rect': [round(x0, 4), round(z0, 4), round(x1, 4), round(z1, 4)], 'depth': .0008})
            details.append({'type': 'slots', 'face': 'both', 'at': [round((x0 + x1) / 2, 4), round(z0 + .002, 4)],
                            'size': [round(w * .78, 4), .0022], 'count': count, 'step': [0, round(step, 4)], 'depth': .0018})
            return f'{pid}: vent bank {round(w * 1000)}x{round(h * 1000)} mm, {count} slots'
        details.append({'type': 'inset', 'face': 'both', 'rect': [round(x0, 4), round(z0, 4), round(x1, 4), round(z1, 4)], 'depth': .0012})
        if w >= .02 and h >= .016:
            k = .0035
            details.append({'type': 'screws', 'face': 'both', 'r': .0013, 'head': 'hex',
                            'at': [[round(x0 + k, 4), round(z0 + k, 4)], [round(x1 - k, 4), round(z0 + k, 4)],
                                   [round(x0 + k, 4), round(z1 - k, 4)], [round(x1 - k, 4), round(z1 - k, 4)]]})
        if h >= .03:
            zm = round((z0 + z1) / 2, 4)
            details.append({'type': 'groove', 'face': 'both', 'path': [[round(x0 + .006, 4), zm], [round(x1 - .006, 4), zm]],
                            'width': .0011, 'depth': .0007})
        return f'{pid}: recessed panel {round(w * 1000)}x{round(h * 1000)} mm with screws'
    return _edit(source, change)


def colorblock(source, finding):
    """One flat tone covers most of the view: paint the lower part of the dominant painted slot a second, darker colour
    (a two-tone body, material only: a restyle, no geometry). The band sits at 38% of that slot's side-view height."""
    key = finding['evidence'].get('attributes.dominantPaint')
    def change(a):
        m = a['materials'].get(key)
        if not m or m.get('band'):
            return f'{key}: no painted slot or already two-tone'
        zs = [pt[1] for part in a['parts'] if part.get('material') == key and part.get('type') == 'profile'
              and part.get('view', 'xz') == 'xz' for pt in part.get('points', [])]
        if not zs:
            return f'{key}: no side-view profile to band'
        z0, z1 = min(zs), max(zs)
        dark = next((v.get('color') for k, v in a['materials'].items() if v.get('preset') in ('metal', 'painted') and k != key
                     and sum(int(v.get('color', '#ffffff')[i:i + 2], 16) for i in (1, 3, 5)) < 300), '#3a3d42')
        m['band'] = {'color': dark, 'below_z': round(z0 + .38 * (z1 - z0), 4)}
        return f"{key}: two-tone, {dark} below z {m['band']['below_z']}"
    return _edit(source, change)


def mount(source, finding):
    """A turned part (barrel, lens, boss) wider than the face it sinks into: that part's edges cut through its skin.
    Seat it on the face instead: its buried end becomes a neck that fits inside the face and flares out to its own
    radius, and every coaxial turned part beyond it moves out by the length it gained, so the assembly stays together."""
    pid = finding['node'].split(':', 1)[1]
    joint = ((source.get('_parts') or {}).get(pid) or {}).get('joint') or {}
    def change(a):
        part = next((q for q in a['parts'] if q.get('id') == pid), None)
        if part is None or part.get('type') != 'lathe' or 'face' not in joint:
            return f'{pid}: not a spec lathe part or no joint measured'
        toward, face, prof = joint['toward'], joint['face'], [list(q) for q in part['profile']]
        # work in the direction away from the host: s = distance out of the face along the free direction
        out = [[-toward * q[0], q[1]] for q in prof]
        if out[0][0] > out[-1][0]:
            out.reverse()
        f = -toward * face
        back = out[0][0]
        r_back = max(q[1] for q in out if abs(q[0] - back) < 1e-6)
        rb = round(min(joint['faceR'] - .002, r_back), 4)
        if rb < .003:
            return f'{pid}: face too small for a neck'
        ramp = round(max(.004, (r_back - rb) * 1.1), 4)
        shift = f + ramp - back
        body = [[q[0] + shift, q[1]] for q in out if not (abs(q[0] - back) < 1e-6 and q[1] <= 1e-7)]
        neck = [[f - .003, 0.0], [f - .003, rb], [f, rb]]
        new = [[round(-toward * q[0], 5), round(q[1], 5)] for q in neck + body]
        part['profile'] = new
        ax = 'xyz'.index(part.get('axis', 'x'))
        at = [x + o for x, o in zip(part.get('at', [0, 0, 0]), part.get('offset', [0, 0, 0]))]
        start = at[ax] + (min(q[0] for q in prof) if toward < 0 else max(q[0] for q in prof))  # the buried end
        moved = []
        for other in a['parts']:
            if other is part or other.get('type') != 'lathe' or other.get('axis', 'x') != part.get('axis', 'x'):
                continue
            oat = [x + o for x, o in zip(other.get('at', [0, 0, 0]), other.get('offset', [0, 0, 0]))]
            if any(abs(oat[i] - at[i]) > .001 for i in range(3) if i != ax):
                continue
            o_start = oat[ax] + (min(q[0] for q in other['profile']) if toward < 0 else max(q[0] for q in other['profile']))
            if (o_start - start) * -toward > .0005:  # beyond this part's buried end, on the free side
                off = list(other.get('offset', [0, 0, 0]))
                off[ax] = round(off[ax] - toward * shift, 5)
                other['offset'] = off
                moved.append(other['id'])
        return (f"{pid}: seated on {joint['cutBy']} face, neck r {round(rb * 1000)} mm flaring to {round(r_back * 1000)} mm; "
                f"{', '.join(moved) or 'nothing'} moved out {round(shift * 1000)} mm")
    return _edit(source, change)


def make_adapter():
    return Adapter(transcribe=transcribe, vocabulary=vocabulary, checkpoint=checkpoint, restore=restore,
                   fixes={'shape.seat':seat_solid,'forge.glow_up': glow_up, 'forge.separate': separate, 'forge.wear_up': _wear(.25),
                          'forge.wear_down': _wear(-.15), 'forge.grime_up': _grime(.15), 'forge.grime_down': _grime(-.15),
                          'forge.texture_up': texture_up, 'forge.seat_part': seat_part, 'forge.calm_slot': calm_slot,
                          'forge.panelize': panelize, 'forge.colorblock': colorblock, 'forge.mount': mount})


def ensure():
    try:
        return _adapter(DOMAIN)
    except ValueError:
        a = make_adapter()
        register(DOMAIN, a)
        return a


# ------------------------------------------------------------------------------------------------ the loop

# structural edits change what the camera sees (a part moves, a face is uncovered), so they can add findings that
# other fixes then clear; the loop tries them as a bundle instead of dropping them
BUNDLED = {'forge.mount', 'forge.panelize', 'forge.colorblock'}


# big design edits first (form, joints, two-tone, panels); detail and tuning only once no big edit lands
BIG = ('forge.mount', 'forge.seat_part', 'forge.colorblock', 'forge.panelize')


def _keys(verdict):
    return {(f['predicate'], f['node']) for f in verdict['findings']}


def _bundle(source, finding, root, allowed, deadline, log):
    """Apply a structural edit the core reverted, let up to five ordinary fixes clean up after it, and keep the lot only
    if the findings end a strict subset of where they started and the blotch guard holds. Otherwise restore the spec
    and check the restored scene is the one we started from. Returns the follow-up steps when kept, else None."""
    saved = checkpoint(source)
    base = _transcribe(DOMAIN, source)
    base_keys = _keys(judge(base, root=str(root), record=False))
    action = finding['fix']['action']
    note = _adapter(DOMAIN).fixes[action](source, finding)
    verdict = judge(_transcribe(DOMAIN, source), root=str(root), record=False)
    steps, tried, dead = [], {action}, set()
    every = [n['id'] for n in base['nodes']]
    if (finding['predicate'], finding['node']) not in _keys(verdict):
        for _ in range(8):
            if _keys(verdict) < base_keys or time.perf_counter() > deadline:
                break
            budget = {'max_steps': 1, 'max_seconds': min(300, max(5, deadline - time.perf_counter())),
                      'allowed_fixes': [f for f in FIXES if f in allowed and f not in tried], 'guards': {'blotchMax': 'max'}}
            if dead:
                budget['nodes'] = [n for n in every if n not in dead]
            result = improve(DOMAIN, source, budget, root=str(root))
            if not result['steps']:
                break
            st = result['steps'][-1]
            steps.append({'action': st['finding']['fix']['action'], 'predicate': st['finding']['predicate'],
                          'node': st['finding']['node'], 'status': st['status'], 'edit': (st.get('fix') or {}).get('edit')})
            log(f"    bundle {st['status']:8} {steps[-1]['action']:18} {st['finding']['predicate']} on {st['finding']['node']}: {steps[-1]['edit']}")
            if st['status'] == 'kept':
                verdict = result['verdict']
                tried = {action}
            elif (st.get('fix') or {}).get('changed') is False:  # nothing to do on that node: skip it, keep the fix
                dead.add(st['finding']['node'])
            else:
                tried.add(steps[-1]['action'])
    final = _transcribe(DOMAIN, source)
    if _keys(verdict) < base_keys and final['metrics'].get('blotchMax', 0) <= base['metrics'].get('blotchMax', 0):
        return {'edit': note.get('edit'), 'followUps': steps, 'findings': len(verdict['findings'])}
    restore(source, saved)
    if _transcribe(DOMAIN, source)['sha256'] != base['sha256']:
        raise RuntimeError('Bundle rollback did not restore the observed scene')
    return None


def refine(project, *, steps=20, seconds=600, root=None, log=print, preview_mode='full'):
    """Run LAYA's improve loop on a Forge kit project until no allowed fix shrinks the findings. A fix the core reverted
    is not offered again until another fix lands (the spec changed). Returns a receipt with every step and timing."""
    ensure()
    project = Path(project).resolve()
    root = Path(root or project)
    source = {'project': str(project), 'bodiesOnly':preview_mode=='geometry'}
    started = time.perf_counter()
    first = _transcribe(DOMAIN, source)
    first_verdict = judge(first, root=str(root), record=False)
    blocked, history, dead = set(), [], set()
    every = [n['id'] for n in first['nodes']]
    verdict_now = first_verdict
    log(f"LAYA forge3d: {len(first_verdict['findings'])} findings at start ({', '.join(sorted({f['predicate'] for f in first_verdict['findings']}))})")
    while len(history) < steps and time.perf_counter() - started < seconds:
        big = [f for f in BIG if f not in blocked]
        open_big = [f['fix']['action'] for f in verdict_now['findings']
                    if f['fix']['action'] in big and f['node'] not in dead] if big else []
        allowed = big if open_big else [f for f in FIXES if f not in blocked]
        if source['_previewProvider']=='forma':
            allowed = [] if 'shape.seat' in blocked else ['shape.seat']
        left = seconds - (time.perf_counter() - started)
        if left < 5:
            break
        # guard: no edit may add white blotches (scuffs or flare) to a dark material, whatever it fixes
        budget = {'max_steps': 1, 'max_seconds': min(300, left), 'allowed_fixes': allowed, 'guards': {'blotchMax': 'max'} if 'blotchMax' in first['metrics'] else {}}
        if dead:  # a fix that could not change anything on a node is not tried there again
            budget['nodes'] = [n for n in every if n not in dead]
        result = improve(DOMAIN, source, budget, root=str(root))
        if not result['steps']:
            if open_big:  # no big edit applies any more: go on to detail
                blocked.update(big)
                continue
            break
        st = result['steps'][-1]
        verdict_now = result['verdict']
        action = st['finding']['fix']['action']
        history.append({'action': action, 'predicate': st['finding']['predicate'], 'node': st['finding']['node'],
                        'status': st['status'], 'edit': (st.get('fix') or {}).get('edit'),
                        'findings': len(result['verdict']['findings']), 'at': round(time.perf_counter() - started, 1)})
        log(f"  {st['status']:8} {action:18} {st['finding']['predicate']} on {st['finding']['node']}: {(st.get('fix') or {}).get('edit')}  [{history[-1]['at']} s]")
        if st['status'] == 'kept':
            blocked.clear()
        elif (st.get('fix') or {}).get('changed') is False:
            dead.add(st['finding']['node'])
        elif action in BUNDLED and (kept := _bundle(source, st['finding'], root, allowed, started + seconds, log)):
            history[-1].update(status='kept-bundle', followUps=kept['followUps'], findings=kept['findings'],
                               at=round(time.perf_counter() - started, 1))
            log(f"  kept bundle: {kept['edit']} + {sum(f['status'] == 'kept' for f in kept['followUps'])} follow-up fixes, "
                f"{kept['findings']} findings  [{history[-1]['at']} s]")
            blocked.clear()
            dead.clear()
            verdict_now = judge(_transcribe(DOMAIN, source), root=str(root), record=False)
        else:
            blocked.add(action)
    final = _transcribe(DOMAIN, source)
    verdict = judge(final, root=str(root), record=False)
    stop(source)
    receipt = {'schema': 'forge.laya-refine/1', 'project': str(project), 'seconds': round(time.perf_counter() - started, 1),
               'provider':source['_previewProvider'], 'geometryMs':source.get('_geometryTimes',[]), 'routeReason':source['_routeReason'], 'modelCalls': 0, 'start': {'preview': first['provenance']['specSha256'],
                                          'findings': [f['predicate'] + '@' + f['node'] for f in first_verdict['findings']],
                                          'metrics': first['metrics']},
               'end': {'preview': final['provenance']['specSha256'], 'findings': [f['predicate'] + '@' + f['node'] for f in verdict['findings']], 'metrics': final['metrics']},
               'steps': history, 'previews': source.get('_previews', [])}
    out = project / 'out' / 'forge' / 'laya-refine.json'
    out.write_text(json.dumps(receipt, indent=1), encoding='utf-8')
    log(f"LAYA forge3d: {len(verdict['findings'])} findings left after {len(history)} steps, {receipt['seconds']} s, 0 model calls -> {out}")
    return receipt


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='LAYA refine loop on a Forge asset3d kit project (no model calls)')
    ap.add_argument('project')
    ap.add_argument('--steps', type=int, default=1000, help='edit limit; the time budget is the real bound')
    ap.add_argument('--seconds', type=float, default=600)
    ap.add_argument('--preview-mode',choices=['full','geometry'],default='full')
    ap.add_argument('--observe', action='store_true', help='only transcribe and judge, print the findings')
    args = ap.parse_args(argv)
    if args.observe:
        ensure()
        scene = _transcribe(DOMAIN, {'project': str(Path(args.project).resolve())})
        verdict = judge(scene, record=False)
        print(json.dumps({'metrics': scene['metrics'], 'nodes': [n for n in scene['nodes'] if n['kind'] != 'part'],
                          'findings': [(f['predicate'], f['node'], f['evidence']) for f in verdict['findings']]}, indent=1))
        return 0
    refine(args.project, steps=args.steps, seconds=args.seconds, preview_mode=args.preview_mode)
    return 0


if __name__ == '__main__':
    sys.exit(main())
