"""LAYA loft parts: what one stack of sections cannot make.

A loft is one stack of sections along the upright axis. A crossguard's arms curve, a mug's handle loops, a cup is
open. Parts are read from the front drawing: the body's own width is a running median of each row's run around the
axis, and whatever sticks out past it by more than a few pixels is a part. Each part is thinned to its centreline
(Zhang-Suen), and the centreline runs from where it meets the body to its tip (an arm) or between its two
attachments (a loop around a hole: a handle). Its thickness is the distance to its own outline. The part becomes a
tube along that curved spine (shape.tube) in the front plane; the body is read and solved from the drawings with
the parts' pixels taken out. An open top is seen in the raised views: inside the top section's outline the drawing
is much darker than the body, so the body becomes hollow (shape.sweep hollow). numpy + scipy only, no model.
"""
from collections import deque

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

from .image_cameras import hm
from .image_loft import F, used_views, _front, outline as splat

EIGHT = np.ones((3, 3), bool)


def _thin(mask):
    """Zhang-Suen thinning to a one-pixel centreline."""
    img = np.pad(mask.astype(np.uint8), 1)
    while True:
        changed = False
        for step in (0, 1):
            p = [np.roll(np.roll(img, -dy, 0), -dx, 1) for dy, dx in
                 ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))]  # P2..P9
            b = sum(p)
            a = sum(((p[i] == 0) & (p[(i + 1) % 8] == 1)).astype(int) for i in range(8))
            if step == 0: c = (p[0] * p[2] * p[4] == 0) & (p[2] * p[4] * p[6] == 0)
            else: c = (p[0] * p[2] * p[6] == 0) & (p[0] * p[4] * p[6] == 0)
            remove = (img == 1) & (b >= 2) & (b <= 6) & (a == 1) & c
            if remove.any(): img[remove] = 0; changed = True
        if not changed: break
    return img[1:-1, 1:-1].astype(bool)


def _neighbours(y, x, on):
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if (dy or dx) and 0 <= y + dy < on.shape[0] and 0 <= x + dx < on.shape[1] and on[y + dy, x + dx]:
                yield y + dy, x + dx


def _path(on, start, goal=None):
    """Shortest 8-connected path over `on` from start to goal, or to the farthest pixel when goal is None."""
    prev = {start: None}; queue = deque([start]); last = start
    while queue:
        cur = queue.popleft(); last = cur
        if cur == goal: break
        for nxt in _neighbours(*cur, on):
            if nxt not in prev: prev[nxt] = cur; queue.append(nxt)
    end = goal if goal in prev else last
    path = []
    while end is not None: path.append(end); end = prev[end]
    return path[::-1]


def _body_runs(mask):
    """Per row: the run of mask pixels around the axis column (left, right edges in pixels), NaN when empty."""
    cols = np.nonzero(mask.any(axis=0))[0]
    axis = int(np.median(np.nonzero(mask)[1])) if mask.any() else F // 2
    left = np.full(F, np.nan); right = np.full(F, np.nan)
    for r in range(F):
        on = np.nonzero(mask[r])[0]
        if not len(on): continue
        runs = np.split(on, np.nonzero(np.diff(on) > 1)[0] + 1)
        run = min(runs, key=lambda q: 0 if q[0] <= axis <= q[-1] else min(abs(q[0] - axis), abs(q[-1] - axis)))
        left[r], right[r] = run[0], run[-1] + 1
    return left, right


def protrusions(mask, reach=.12, area=.012):
    """What sticks out of the body in one drawing. The body's own width per row is a running median of the run
    around the axis; a tall part (a mug's handle) is as tall as the median window, so its arms read as body rows, and
    what an opening sized to the body's thickness removes is thin too: thin away from the axis (not a bottle's
    neck) is a part. A piece is kept when it reaches past the body by `reach` of the body's widest width (3 px at
    least) and covers `area` of the drawing. Returns (labels, count, kept, left, right, threshold, filled rows) or None."""
    left, right = _body_runs(mask)
    filled = np.nonzero(np.isfinite(left))[0]
    if not len(filled): return None
    window = max(5, int(.14 * len(filled)) | 1)
    lb = np.full(F, np.nan); rb = np.full(F, np.nan)
    lb[filled] = ndi.median_filter(left[filled], window, mode='nearest')
    rb[filled] = ndi.median_filter(right[filled], window, mode='nearest')
    width = float(np.nanmax(rb - lb)); threshold = max(3., reach * width)
    cols = np.arange(F)[None, :]
    core = mask & (cols >= np.nan_to_num(lb, nan=F)[:, None] - 1.5) & (cols < np.nan_to_num(rb, nan=0)[:, None] + 1.5)
    extra = mask & ~core
    r = float(np.clip(.22 * ndi.distance_transform_edt(mask).max(), 1, 8))
    yy, xx = np.mgrid[-int(r) - 1:int(r) + 2, -int(r) - 1:int(r) + 2]
    thin = mask & ~ndi.binary_opening(np.pad(mask, 10), structure=xx * xx + yy * yy <= r * r)[10:-10, 10:-10]
    axis = int(np.median(np.nonzero(mask)[1]))
    tl, tn = ndi.label(thin, EIGHT)
    # a thin piece on the axis is a neck (a bottle's), unless it closes a see-through hole with the body: a bucket's
    # bail arching over the top crosses the axis too, and as body it split into two arms under a wide flat fin
    holes = ndi.label(ndi.binary_fill_holes(mask) & ~mask)[0]
    for k in range(1, tn + 1):
        piece = tl == k
        if not (tl[:, axis - 1:axis + 2] == k).any(): extra |= piece; continue
        around = holes[ndi.binary_dilation(piece, EIGHT, 2) & (holes > 0)]
        if len(around) and max(np.bincount(holes[holes > 0])[h] for h in np.unique(around)) >= max(12, .002 * mask.sum()):
            extra |= piece
    labels, count = ndi.label(extra, EIGHT)
    kept = np.zeros_like(mask)
    for k in range(1, count + 1):
        c = labels == k
        if c.sum() < max(12, area * mask.sum()): continue
        ys, xs = np.nonzero(c)
        if np.nanmax(np.maximum(lb[ys] - xs, xs + 1 - rb[ys])) >= threshold: kept |= c
    return labels, count, kept, lb, rb, threshold, filled


def find(observation, reach=.12, area=.012, most=8):
    """Parts sticking out of the body in the front drawing: [{'kind', 'spine', 'radius', 'pixels'}] plus the body-only
    front mask. A part must reach past the body's running-median width by `reach` of the body's widest width (3 px at
    least) and cover `area` of the drawing: a bottle's lip or a rivet stays part of the body."""
    views = used_views(observation); front = _front(views)
    mask = hm.decode(front['maskHex']); cam = front['camera']; s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    split = protrusions(mask, reach, area)
    if split is None: return [], mask
    labels, count, kept, lb, rb, threshold, filled = split
    core = mask & ~kept
    inside = ndi.distance_transform_edt(core)
    near_core = ndi.distance_transform_edt(~core)
    parts = []
    for k in range(1, count + 1):
        c = labels == k
        if c.sum() < max(12, area * mask.sum()): continue
        ys, xs = np.nonzero(c)
        beyond = np.maximum(lb[ys] - xs, xs + 1 - rb[ys])
        if np.nanmax(beyond) < threshold: continue
        skeleton = _thin(c)
        if skeleton.sum() < 3: continue
        sk = [tuple(p) for p in np.argwhere(skeleton)]
        d = np.array([near_core[p] for p in sk])
        enclosed = ndi.binary_fill_holes(c | core) & ~(c | core)
        hole = ndi.label(enclosed)[0]
        touching = set(np.unique(hole[ndi.binary_dilation(c, EIGHT, 2) & (hole > 0)])) - {0}
        loop = any((hole == h).sum() >= 6 for h in touching)
        attach = [p for p, dist in zip(sk, d) if dist <= d.min() + 2]
        touching_core = np.zeros_like(skeleton)
        for p, dist in zip(sk, d):
            if dist <= d.min() + 3: touching_core[p] = True
        groups, ngroups = ndi.label(touching_core, EIGHT)
        at = np.argwhere(touching_core)
        if loop and ngroups >= 2 and np.ptp(at[:, 1]) > np.ptp(at[:, 0]):
            # a handle attached side by side (a bucket's bail, at the two ends of its rim): between the two largest
            # attached runs of the centreline, each at its point farthest from the other
            sizes = ndi.sum(touching_core, groups, range(1, ngroups + 1))
            runs = [np.argwhere(groups == 1 + g) for g in np.argsort(-sizes)[:2]]
            ends_at = [max(runs[i], key=lambda q: float(np.hypot(*(q - runs[1 - i].mean(axis=0))))) for i in (0, 1)]
            path = _path(skeleton, tuple(ends_at[0]), tuple(ends_at[1]))
        elif loop:
            # a handle attached one above the other (a mug's): from its top attachment to its bottom one
            top = min(sk, key=lambda p: (near_core[p] > d.min() + 3, p[0]))
            bottom = max(sk, key=lambda p: (near_core[p] <= d.min() + 3, p[0]))
            path = _path(skeleton, top, bottom)
        else:
            start = min(attach, key=lambda p: near_core[p])
            path = _path(skeleton, start)
        if len(path) < 3: continue
        pts = np.asarray(path, float)
        thick = ndi.distance_transform_edt(c)
        radius = np.array([max(1., thick[int(y), int(x)]) for y, x in path])
        # resample along the path every ~2 px and smooth (the skeleton zig-zags a pixel)
        step = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
        at = np.linspace(0, step[-1], max(3, int(step[-1] / 2) + 1))
        ry = ndi.gaussian_filter1d(np.interp(at, step, pts[:, 0]), 1.2, mode='nearest')
        rx = ndi.gaussian_filter1d(np.interp(at, step, pts[:, 1]), 1.2, mode='nearest')
        rr = np.interp(at, step, radius); typical = float(np.median(rr))
        # a guard or a handle is about as thick all along: the skeleton's distance to the outline is noisy (and thin
        # where the part meets the body), so the thickness stays within 80-125% of its median and varies slowly
        rr = ndi.gaussian_filter1d(np.clip(rr, .8 * typical, 1.25 * typical), 4., mode='nearest')
        # the end(s) that meet the body run on into it until buried by the part's own radius (thinning trims a
        # centreline's ends, so a fixed overlap leaves a handle floating a few pixels off the wall)
        ends = [0, -1] if loop else [0]
        cx = (np.nanmean(lb[filled]) + np.nanmean(rb[filled])) / 2
        for e in ends:
            inward = np.array([0., np.sign(cx - rx[e]) or 1.])
            y0, x0 = ry[e], rx[e]; seat = []
            for step in range(1, 2 * F):
                y, x = y0 + inward[0] * step * .5, x0 + inward[1] * step * .5
                if not (0 <= int(y) < F and 0 <= int(x) < F): break
                if inside[int(y), int(x)] >= min(rr[e], inside[int(y)].max() * .8): seat = [y, x]; break
            if not seat: seat = [y0, x0 + inward[1] * (rr[e] + 2)]
            if e == 0: ry, rx, rr = np.r_[seat[0], ry], np.r_[seat[1], rx], np.r_[rr[0], rr]
            else: ry, rx, rr = np.r_[ry, seat[0]], np.r_[rx, seat[1]], np.r_[rr, rr[-1]]
        x = (rx - F / 2 - du) / s; z = (F / 2 + dv - ry) / s
        part = {'kind': 'loop' if loop else 'arm', 'spine': np.stack([x, np.zeros_like(x), z], 1),
                'radius': rr / s, 'pixels': int(c.sum()), 'ends': ends}
        flat = _flat(views, front, c, mask, 2 * typical / s)
        if flat: part.update(kind='blade', flat=flat)
        parts.append(part)
    # the largest few only: a program is at most 100 operations, and a drawing with dozens of spikes is noise
    parts = sorted(parts, key=lambda p: -p['pixels'])[:most]
    return parts, mask & ~kept if parts else mask


def _flat(views, front, part, mask, diameter, thin=.6):
    """A blade, a fin, a flag: a part the side drawing shows much thinner than a round tube of its drawn width
    (under `thin` of it, the side outline's median width over the part's rows; the side outline there includes the
    body, so a part hidden by the body from the side, a mug's handle, is never called flat). Returns the part's front
    outline (reaching 3 px into the body, so it is attached) as a world loop, the front line of sight and the half
    thickness, or None."""
    from .image_loft import _side
    from .outline_box import outline
    side = _side(views)
    if side is None or side is front: return None
    cam = front['camera']; s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    scam = side['camera']; ss = float(scam['scale']); sdv = scam.get('offset', (0, 0))[1]
    widths = hm.decode(side['maskHex']).sum(axis=1)
    ys = np.unique(np.nonzero(part)[0]); z = (F / 2 + dv - ys - .5) / s
    rows = np.clip(np.round(F / 2 + sdv - ss * z - .5).astype(int), 0, F - 1)
    thickness = float(np.median(widths[rows])) / ss
    if not thickness or thickness >= thin * diameter: return None
    grown = (ndi.binary_dilation(part, iterations=3) & mask) | part
    loop = outline(grown, bend=1.5, tolerance=.6, whole=True)
    if loop is None: return None
    r0, r1, r2 = (np.asarray(r, float) for r in hm.rotation(cam))
    a = (loop[:, 0] - F / 2 - du) / s; b = (F / 2 + dv - loop[:, 1]) / s
    return {'loop': np.round(a[:, None] * r0 + b[:, None] * r1, 5).tolist(), 'axis': np.round(r2, 6).tolist(),
            'depth': round(thickness / 2, 5), 'thickness': round(thickness, 5), 'tube': round(float(diameter), 5)}


def surface(part, sides=32):
    """Points on a round tube along the part's spine (for outline splats), the spine resampled every 0.005 units
    (a quarter pixel at the usual scale) so a thin part splats solid."""
    spine = np.asarray(part['spine'], float); radius = np.asarray(part['radius'], float)
    along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(spine, axis=0), axis=1))]
    at = np.linspace(0, along[-1], max(2, int(along[-1] / .005) + 1))
    spine = np.stack([np.interp(at, along, spine[:, k]) for k in range(3)], 1); radius = np.interp(at, along, radius)
    tangent = np.gradient(spine, axis=0); tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-9)
    side = np.array([0., 1., 0.]) - tangent[:, 1:2] * tangent; side /= np.maximum(np.linalg.norm(side, axis=1, keepdims=True), 1e-9)
    normal = np.cross(tangent, side)
    t = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    ring = spine[:, None] + radius[:, None, None] * (np.cos(t)[None, :, None] * normal[:, None] + np.sin(t)[None, :, None] * side[:, None])
    return np.concatenate([ring.reshape(-1, 3), spine])


def body_observation(observation, parts, body_front):
    """The observation with the parts taken out of every drawing, so the body is read and solved from the body alone.
    The loft reads only each row's outer edges, so a part is taken out of a row's extent, never out of its middle:
    the front loses exactly the part's pixels; another view loses the part's splatted outline (one pixel wider), the
    largest piece left is the body, and each row keeps the drawn pixels between that body's edges (a row the part
    covers entirely, a crossguard seen end-on, keeps its drawn row)."""
    if not parts: return observation
    front = _front(used_views(observation))['view']
    points = np.concatenate([surface(p) for p in parts])
    views = []
    for v in observation['views']:
        if v.get('excluded'): views.append(v); continue
        mask = hm.decode(v['maskHex'])
        if v['view'] == front: body = body_front
        else:
            # the part as projected, and whatever sticks out of this drawing by itself (a generated sheet draws a
            # handle a little differently in every view)
            own = protrusions(mask)
            remain = mask & ~ndi.binary_dilation(splat(points, v['camera']), EIGHT) & ~(own[2] if own else False)
            labels, count = ndi.label(remain, EIGHT)
            if count: remain = labels == 1 + int(np.argmax(ndi.sum(remain, labels, range(1, count + 1))))
            body = mask.copy(); cols = np.arange(F); kept = np.nonzero(remain.any(axis=1))[0]
            for r in kept:
                on = np.nonzero(remain[r])[0]; body[r] &= (cols >= on[0]) & (cols <= on[-1])
            # rows past the body's own top and bottom are the part's alone (a bail arching over a bucket)
            if len(kept): body[:kept[0]] = False; body[kept[-1] + 1:] = False
        views.append({**v, 'maskHex': hm.encode(body)})
    return {**observation, 'views': views}


def seat(parts, rows):
    """Each part sits at the body's depth centre (the spine's y is the loft's cy at the spine's height), and every
    attached end is pulled inside the solved body's section at its height by the part's own radius, so a part can
    never float free of the body in any view, whatever the drawing or the solve did."""
    rows = np.asarray(rows, float)
    for p in parts:
        spine = np.asarray(p['spine'], float).copy(); radius = np.asarray(p['radius'], float)
        spine[:, 1] = np.interp(spine[:, 2], rows[:, 0], rows[:, 2])
        for e in p.get('ends', [0]):
            z = float(np.clip(spine[e, 2], rows[0, 0], rows[-1, 0])); spine[e, 2] = z
            cx, a = np.interp(z, rows[:, 0], rows[:, 1]), np.interp(z, rows[:, 0], rows[:, 3])
            room = max(a - radius[e], 0.)
            if abs(spine[e, 0] - cx) > room: spine[e, 0] = cx + np.sign(spine[e, 0] - cx) * room
        p['spine'] = spine
        if p.get('flat'):
            # a blade sits at the body's depth centre at its own height
            loop = np.asarray(p['flat']['loop'], float).copy(); z = float(np.mean(loop[:, 2]))
            loop[:, 1] = np.interp(z, rows[:, 0], rows[:, 2]); p['flat'] = {**p['flat'], 'loop': np.round(loop, 5).tolist()}
    return parts


def ops(name, parts, colour):
    """CL tube operations for the parts (round sections, one per spine point)."""
    out = []
    for k, p in enumerate(parts):
        if p.get('flat'):
            # a blade is its front outline pushed both ways by half the thickness the side drawing shows
            f = p['flat']
            out.append(('prism', {'name': f'{name}-part-{k + 1}', 'loop': np.round(np.asarray(f['loop'], float), 5).tolist(),
                                  'axis': np.round(np.asarray(f['axis'], float), 6).tolist(),
                                  'depth': round(float(f['depth']), 5), 'colour': colour}))
            continue
        spine = [[round(float(c), 5) for c in q] for q in np.asarray(p['spine'], float)]
        sections = [[round(float(r), 5), round(float(r), 5)] for r in np.asarray(p['radius'], float)]
        out.append(('tube', {'name': f'{name}-part-{k + 1}', 'spine': spine, 'sections': sections, 'sides': 24,
                             'colour': colour}))
    return out


def hollow(observation, rows, darker=.62, mouth=.6):
    """An open top. Only a wide mouth counts (the top rows at least `mouth` of the widest radius: a mug, a bowl, a
    bucket, never a bottle's neck). In every raised view (elevation over 10 degrees) the opening is the band just
    under the silhouette's top, as tall as the rim's ellipse and inside its width; it is compared with the body
    below. Drawings are not exactly orthographic, so the band is found from the drawing's own top edge, not from
    the projected rim. When the band is much darker (luminance ratio under `darker`) the top is open.
    Returns {'wall', 'depth', 'ratio'} or None."""
    rows = np.asarray(rows, float); height = rows[-1, 0] - rows[0, 0]
    radius = np.maximum(rows[:, 3], rows[:, 4])
    near_top = rows[:, 0] >= rows[-1, 0] - .1 * height
    rim = float(radius[near_top].max())
    if rim < mouth * radius.max(): return None
    z, cx, cy = rows[-1, :3]
    ratios = []
    for v in used_views(observation):
        el = float(v['camera'].get('elevation', 0))
        if el < 10 or not v.get('path'): continue
        image = np.asarray(Image.open(v['path']).convert('RGB').resize((F, F)), float).mean(axis=2)
        mask = hm.decode(v['maskHex']); s = float(v['camera']['scale'])
        on = np.nonzero(mask.any(axis=1))[0]
        if not len(on): continue
        top = on[0]; h = max(4., 2 * rim * np.sin(np.radians(el)) * s)
        u, _, _ = hm.project(np.array([[cx, cy, z]]), v['camera'])
        rr, cc = np.mgrid[:F, :F]
        band = mask & (rr >= top + .25 * h) & (rr <= top + .85 * h) & (np.abs(cc - u[0]) < .6 * rim * s)
        body = mask & (rr > top + 1.2 * h) & (rr < top + 1.2 * h + .4 * height * s)
        if band.sum() < 8 or body.sum() < 8: continue
        ratios.append(float(np.median(image[band]) / max(np.median(image[body]), 1.)))
    if not ratios: return None
    ratio = float(np.median(ratios))
    if ratio >= darker: return None
    # an open top ends at full width: the solve rounds the top shoulder over the last rows (the drawn rim ellipse),
    # which would leave a small hole in a flat lid; the rim is the highest row still within 8% of the top's widest
    widest = radius[near_top].max()
    top_z = float(rows[near_top][radius[near_top] >= .92 * widest][:, 0].max())
    return {'wall': round(float(max(.08 * widest, .03)), 4), 'depth': round(float(.85 * height), 4),
            'top': round(top_z, 5), 'ratio': round(ratio, 3)}
