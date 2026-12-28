"""LAYA box route: flat faces, sharp corners and an arch that lies on its side.

A loft is a stack of sections going up; a chest's lid is a half-cylinder lying along the chest, which no stack of
horizontal sections makes (each one near the top must be a blob, so every side comes out bell-shaped). A box-like prop
(a chest, a crate, a cabinet, a house) is instead what its front drawing and its side drawing both allow: each drawn
outline pushed straight along its own camera's line of sight is a prism (the exact silhouette cone of an orthographic
view), and the prop is the intersection of the two prisms. The front outline gives the width and the front's top line;
the side outline gives the depth and the arch. Each outline is read row by row like the loft read (a three-row median,
wobble under `bend` pixels smoothed, a bigger step kept) and simplified to straight runs within half a pixel, so a
straight edge is one edge and a drawn rivet is not a dent. numpy only; Blender builds and intersects (shape.prism,
shape.boolean intersect). LAYA keeps it only when it explains every drawing, the three-quarter views included, better
than the loft did, so a mug or a bottle keeps its loft.
"""
import numpy as np
from scipy import ndimage as ndi

from .image_cameras import hm
from .image_loft import F, used_views, _front, _side


def _simplify(points, tolerance):
    """Douglas-Peucker on an open polyline (N x 2)."""
    keep = np.zeros(len(points), bool); keep[[0, -1]] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1: continue
        p, q = points[a], points[b]; d = q - p; length = np.hypot(*d)
        seg = points[a + 1:b] - p
        dist = np.abs(seg[:, 0] * d[1] - seg[:, 1] * d[0]) / length if length > 1e-9 else np.hypot(seg[:, 0], seg[:, 1])
        k = int(np.argmax(dist))
        if dist[k] > tolerance:
            keep[a + 1 + k] = True; stack += [(a, a + 1 + k), (a + 1 + k, b)]
    return points[keep]


def _body(mask):
    """The box's own outline: sideways bumps shorter than a quarter of the height (a padlock seen from the side, a
    side handle, a band's lip) are not the box; an opening with an upright line takes them off and the largest piece
    left is the box. They come back as their own pieces (bumps)."""
    rows = np.nonzero(mask.any(axis=1))[0]
    if len(rows) < 3: return None
    tall = max(5, int(.25 * (rows[-1] - rows[0] + 1)) | 1)
    opened = ndi.binary_opening(np.pad(mask, tall), structure=np.ones((tall, 1), bool))[tall:-tall, tall:-tall]
    labels, count = ndi.label(opened)
    return labels == 1 + int(np.argmax(ndi.sum(opened, labels, range(1, count + 1)))) if count else mask


def outline(mask, bend=3.5, tolerance=.8, whole=False):
    """A closed outline (u, v pixel coordinates, counter-clockwise on screen) from a drawn mask: each pixel row's
    outer edges, cleaned like the loft read, then simplified to straight runs. Rows sit at their centres; the top and
    bottom edges sit on the drawn first and last rows' outer boundaries. A box's drawn bands, rivets and lock stick
    out a few pixels; they are texture, so steps under `bend` are smoothed (a loft keeps steps over 2)."""
    mask = mask if whole else _body(mask)
    if mask is None: return None
    has = mask.any(axis=1); rows = np.nonzero(has)[0]
    if len(rows) < 3: return None
    left = mask[rows].argmax(axis=1).astype(float); right = (F - mask[rows][:, ::-1].argmax(axis=1)).astype(float)
    for edge in (left, right):
        edge[:] = ndi.median_filter(edge, 3, mode='nearest')
        smooth = ndi.gaussian_filter1d(edge, 2.5, mode='nearest')
        edge[:] = np.where(np.abs(edge - smooth) < bend, smooth, edge)
    # a one-pixel row smoothed from both sides must not fold the outline over itself
    middle = (left + right) / 2; left = np.minimum(left, middle - .25); right = np.maximum(right, middle + .25)
    v = rows + .5
    v[0], v[-1] = rows[0], rows[-1] + 1.
    down = _simplify(np.stack([left, v], 1), tolerance)          # left edge, top to bottom
    up = _simplify(np.stack([right, v], 1)[::-1], tolerance)      # right edge, bottom to top
    return np.concatenate([down, up])


# the whole reading is a flat prop's exact silhouette: a 6 px handle loses a tenth of its outline IoU to the body
# reading's texture smoothing, so only one-pixel wobble is smoothed and runs are simplified within half a pixel
EXACT = {'bend': 1., 'tolerance': .5}


def gaps(mask, area=.002, whole=False):
    """Where the drawing shows background inside the box's own outline (between a table's legs, under a shelf, inside
    a handle loop): the outline is read row by row from its outer edges, so these must be cut back out. Each gap is a
    loop like an outline; a drawn line's anti-aliasing (under 2 px across) and specks under `area` are not gaps."""
    body = mask if whole else _body(mask)
    if body is None or not body.any(): return []
    span = np.zeros_like(mask)
    for y in np.nonzero(body.any(axis=1))[0]:
        xs = np.nonzero(body[y])[0]; span[y, xs[0]:xs[-1] + 1] = True
    hole = ndi.binary_opening(span & ~mask, np.ones((2, 2), bool))
    labels, count = ndi.label(hole); out = []
    on = np.nonzero(body.any(axis=1))[0]
    for k in range(1, count + 1):
        part = labels == k
        if part.sum() < area * F * F: continue
        # a gap open below or above (the row past it is outside the drawn span there: between a table's legs, under
        # an axe's beard) runs 4 px out through that opening, so the cut never ends in the box's own face (a
        # coplanar boolean) or short of the outline's step from a beard's tip to the handle
        ys = np.nonzero(part.any(axis=1))[0]; part = part.copy()
        for row, step in ((ys[-1], 1), (ys[0], -1)):
            xs = np.nonzero(part[row])[0]; cols = slice(xs[0], xs[-1] + 1); past = row + step
            if 0 <= past < F and span[past, cols].mean() > .5: continue
            for k in range(1, 5):
                r = row + step * k
                if 0 <= r < F: part[r, cols] |= ~mask[r, cols]
        loop = outline(part, **(EXACT if whole else {'bend': 1.5, 'tolerance': .6}), whole=True)
        if loop is not None: out.append(loop)
    return out


def _world(loop, cam):
    s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    r0, r1, _ = (np.asarray(r, float) for r in hm.rotation(cam))
    a = (loop[:, 0] - F / 2 - du) / s; b = (F / 2 + dv - loop[:, 1]) / s
    return np.round(a[:, None] * r0 + b[:, None] * r1, 5).tolist()


def prism(view, depth=4., whole=False):
    """The view's outline as a prism along its camera's line of sight: world points of the outline in the plane
    through the origin, and the direction it is pushed both ways (whole: the drawn outline with its bumps), with the
    see-through gaps inside it, each cut along the same line of sight."""
    mask = hm.decode(view['maskHex']); loop = outline(mask, whole=whole, **EXACT if whole else {})
    if loop is None: return None
    cam = view['camera']; r2 = np.asarray(hm.rotation(cam)[2], float)
    return {'view': view['view'], 'loop': _world(loop, cam), 'axis': np.round(r2, 6).tolist(), 'depth': depth,
            'gaps': [_world(g, cam) for g in gaps(mask, whole=whole)], 'whole': whole}


def prisms(observation, trust=None, whole=False):
    """The front prism and the side prism (the best-trusted of the near-side views), or None without a side view."""
    views = used_views(observation); front = _front(views)
    sides = [v for v in views if abs(hm.rotation(v['camera'])[2][0]) > .8]
    if not sides: return None
    trust = trust or {}
    side = max(sides, key=lambda v: (trust.get(v['view'], 1.), abs(hm.rotation(v['camera'])[2][0])))
    out = [prism(front, whole=whole), prism(side, whole=whole)]
    return None if any(p is None for p in out) else out


def _inside(points, view, scale=4, whole=False):
    """Which world points project inside the view's cleaned outline (rasterised at `scale` x the frame)."""
    from PIL import Image, ImageDraw
    mask = hm.decode(view['maskHex']); loop = outline(mask, whole=whole, **EXACT if whole else {})
    canvas = Image.new('1', (F * scale, F * scale)); draw = ImageDraw.Draw(canvas)
    draw.polygon([(u * scale, v * scale) for u, v in loop], fill=1)
    for gap in gaps(mask, whole=whole): draw.polygon([(u * scale, v * scale) for u, v in gap], fill=0)
    image = np.asarray(canvas, bool)
    u, v, _ = hm.project(points, view['camera'])
    x, y = np.floor(u * scale).astype(int), np.floor(v * scale).astype(int)
    ok = (x >= 0) & (x < F * scale) & (y >= 0) & (y < F * scale)
    out = np.zeros(len(points), bool); out[ok] = image[y[ok], x[ok]]
    return out


def rounded(cx, cy, hx, hy, r, steps=8):
    """A rounded rectangle (top view) as a closed loop, counter-clockwise."""
    r = min(r, hx, hy); loop = []
    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        ox, oy = cx + sx * (hx - r), cy + sy * (hy - r)
        for t in np.linspace(0, np.pi / 2, steps + 1):
            angle = k * np.pi / 2 + t
            loop.append([ox + r * np.cos(angle), oy + r * np.sin(angle)])
    return np.asarray(loop)


def volume(observation, box, corner=0., spacing=None):
    """Points filling the box: inside the front and side outlines and, with a corner radius, inside a rounded
    rectangle seen from above (the chest's vertical edges rounded as drawn). Returns (points, extents)."""
    views = {v['view']: v for v in observation['views']}
    front, side = views[box[0]['view']], views[box[1]['view']]
    loops = np.concatenate([np.asarray(box[0]['loop']), np.asarray(box[1]['loop'])])
    lo, hi = loops.min(0) - .02, loops.max(0) + .02
    g = spacing or 1.1 / float(front['camera']['scale'])
    axes = [np.arange(lo[k], hi[k] + g, g) for k in range(3)]
    grid = np.stack(np.meshgrid(*axes, indexing='ij'), -1).reshape(-1, 3)
    whole = bool(box[0].get('whole'))
    keep = _inside(grid, front, whole=whole) & _inside(grid, side, whole=whole)
    pts = grid[keep]
    if not len(pts): return pts, None
    pl, ph = pts.min(0), pts.max(0); cx, cy = (pl[:2] + ph[:2]) / 2; hx, hy = (ph[:2] - pl[:2]) / 2
    if corner > 0:
        r = corner * min(hx, hy)
        dx = np.maximum(np.abs(pts[:, 0] - cx) - (hx - r), 0); dy = np.maximum(np.abs(pts[:, 1] - cy) - (hy - r), 0)
        pts = pts[dx * dx + dy * dy <= r * r]
    return pts, (float(cx), float(cy), float(hx), float(hy))


ROUND_GAP = .10  # a box this much worse than the loft on the in-between drawings is a round prop's box (measured
# 21 Oct: chests -0.02..0.07, a mug forced off the lathe 0.125, a sword 0.22)


def fit(observation, box, corners=(0., .1, .2, .35), log=None, loft=None):
    """The box's own loop, no model: the cameras of the drawings the box was not built from (inside their declared
    readings, as the loft's are), then the corner radius (a fraction of the shorter half-width; drawn chests round
    their upright edges a little, and past about a third a box turns into a pill, which is the loft's job), by mean
    outline IoU over every drawing. Returns (corner, extents, cameras, record).

    Round props never become boxes: front, side and back drawings of a barrel, a pot or a lamp are rectangles, so only
    the in-between (three-quarter) drawings tell round from square. A box there is wider than the drawn outline by up
    to the square root of two; a chest's box is only a little off, because generated three-quarter drawings are flatter
    than any solid. When the box explains them `ROUND_GAP` worse than the loft does, it is refused."""
    from .image_loft import outline as splat, with_cameras, fit_cameras
    source = {box[0]['view'], box[1]['view']}
    pts, _ = volume(observation, box, 0.)
    if not len(pts): raise ValueError('The front and side outlines do not overlap')
    cameras, fitted = fit_cameras(observation, None, points=pts, skip=source, deltas=(4, 2, 1, .5))
    seen = with_cameras(observation, cameras)
    def score(c):
        pts, ext = volume(seen, box, c)
        return float(np.mean([hm.iou(splat(pts, v['camera']), hm.decode(v['maskHex'])) for v in used_views(seen)])), ext
    scored = {c: score(c) for c in corners}
    corner = max(scored, key=lambda c: scored[c][0])
    record = {'cameras': fitted, 'corners': {c: round(v[0], 4) for c, v in scored.items()}, 'corner': corner,
              'meanIoU': round(scored[corner][0], 4)}
    from .image_cameras import weight
    between = [v for v in used_views(observation) if weight(v) < 1]
    if loft is not None and between:
        from .image_loft import surface
        box_pts = volume(seen, box, corner)[0]; loft_pts = surface(np.asarray(loft, float))
        # each solid under its own cameras: the box's just fitted, the loft's as the solve left them
        box_q = float(np.mean([hm.iou(splat(box_pts, seen_v['camera']), hm.decode(seen_v['maskHex']))
                               for seen_v in used_views(seen) if weight(seen_v) < 1]))
        loft_q = float(np.mean([hm.iou(splat(loft_pts, v['camera']), hm.decode(v['maskHex'])) for v in between]))
        record.update(threeQuarterIoU=round(box_q, 4), loftThreeQuarterIoU=round(loft_q, 4))
        if log: log(f'box fit: {record}')
        if box_q < loft_q - ROUND_GAP:
            raise ValueError(f'A round prop: the box explains the three-quarter drawings {box_q:.3f}, the loft {loft_q:.3f}')
    elif log: log(f'box fit: {record}')
    return corner, scored[corner][1], cameras, record


def bumps(observation, box, extents, area=.0007, most=8, corner=None, keep_samples=False):
    """What the box's outline opening took off the front and side drawings (side handles, a lock, a hinge) as small
    prisms joined to the box, so the box keeps the drawn size. Each is its drawn shape (convex hull, reaching 2 px into
    the box so it is attached) pushed along its own view's line of sight, centred on the box's middle in that
    direction (a handle sits mid-side, a lock mid-front): a lip up to 3 px proud is trim and runs the whole face, a
    bigger knob is as deep as it is tall, never deeper than the box. Every piece is clipped by the other drawing's
    whole outline (bumps included), so a piece read from one drawing never shows where the other has nothing."""
    from scipy.spatial import ConvexHull
    if extents is None: return []
    views = {v['view']: v for v in observation['views']}; cx, cy, hx, hy = extents; out = []
    for piece in box[:2]:
        view = views[piece['view']]; mask = hm.decode(view['maskHex']); body = _body(mask)
        if body is None: continue
        other = next(p for p in box[:2] if p is not piece)
        clip = prism(views[other['view']], whole=True)
        cam = view['camera']; s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
        r0, r1, r2 = (np.asarray(r, float) for r in hm.rotation(cam))
        left = mask & ~body; labels, count = ndi.label(left)
        near = ndi.binary_dilation(body, iterations=2)
        for k in range(1, count + 1):
            part = labels == k
            if part.sum() < area * F * F or not (part & near).any(): continue
            grown = (ndi.binary_dilation(part, iterations=2) & mask) | part
            yy, xx = np.nonzero(grown)
            pix = np.c_[np.r_[xx, xx + 1, xx, xx + 1], np.r_[yy, yy, yy + 1, yy + 1]].astype(float)
            try:
                hull = pix[ConvexHull(pix).vertices]
            except Exception:
                continue
            a = (hull[:, 0] - F / 2 - du) / s; b = (F / 2 + dv - hull[:, 1]) / s
            centre = np.array([cx, cy, 0.]); shift = float(centre @ r2)
            pts = a[:, None] * r0 + b[:, None] * r1 + shift * r2
            half_box = abs(r2[0]) * hx + abs(r2[1]) * hy
            # a lip one to three pixels proud is drawn trim (a band, a plinth, a lid's overhang): it runs the whole
            # face, so it is as deep as the box; a knob that stands out further (a lock, a handle) is as deep as tall
            px = np.nonzero(part)[1]; proud = px.max() - px.min() + 1
            depth = half_box if proud <= 3 else min(.5 * (yy.max() - yy.min() + 1) / s, half_box)
            out.append({'view': f'{piece["view"]}-bump-{k}', 'loop': np.round(pts, 5).tolist(),
                        'axis': np.round(r2, 6).tolist(), 'depth': round(float(depth), 5), 'pixels': int(part.sum()),
                        **({'clip': {k: clip[k] for k in ('loop', 'axis', 'depth', 'gaps')}} if clip else {}),
                        '_sample': (grown, piece['view'], other['view'], shift, half_box,
                                    min(.5 * (yy.max() - yy.min() + 1) / s, half_box))})
    out = sorted(out, key=lambda b: -b['pixels'])[:most]
    if corner is not None: _decide(observation, box, corner, out)
    if not keep_samples:
        for b in out: b.pop('_sample', None)
    return out


def carve(observation, trust=None, loft=None, log=None):
    """The box route's two readings of the drawings, judged like everything else. The body reading opens sideways
    bumps away (a chest's lock and handles would otherwise run across a whole face) and adds them back as small
    pieces; the whole reading takes each outline as drawn, with its see-through gaps cut, which is the exact silhouette
    cone of a flat prop (an axe's blade, a shield, a sign), whose sideways parts are its shape. Each gets its own
    camera and corner fit and the round-prop guard; the one whose solid (bumps included) explains the drawings better
    wins, exact front/side/back drawings weighing three times a three-quarter one. Returns a dict for the program,
    or raises ValueError when neither reading is a box."""
    from .image_cameras import weight
    from .image_loft import outline as splat, with_cameras
    # the drawings drawn to measure (front, side, back: level and square) are taken as drawn square: a box's faces
    # are perpendicular, and a side prism pushed through a camera the loft solve had turned to the edges of its
    # reading (yaw 6 degrees, elevation 6, roll 5) made a bookshelf lean like a parallelogram seen from the side
    square = {v['view']: {**v['camera'], 'yaw': 90. * round(float(v['camera'].get('yaw', 0)) / 90.), 'elevation': 0., 'roll': 0.}
              for v in used_views(observation) if weight(v) >= 1}
    # a squared camera keeps the drawing's top and bottom at the anchor (front) drawing's heights: its scale and
    # vertical offset were fitted with the tilt, and without it the side outline would sit higher or lower than the
    # front one and the intersection would lose a slice
    front = _front(used_views(observation))
    def rows(v):
        on = np.nonzero(hm.decode(v['maskHex']).any(axis=1))[0]; return float(on[0]), float(on[-1] + 1)
    ft, fb = rows(front); fs = float(front['camera']['scale']); fdv = float(front['camera'].get('offset', (0, 0))[1])
    top, bottom = (F / 2 + fdv - ft) / fs, (F / 2 + fdv - fb) / fs
    for v in used_views(observation):
        if v['view'] not in square or v['view'] == front['view']: continue
        t, b_ = rows(v); scale = (b_ - t) / max(top - bottom, 1e-6)
        if abs(scale / fs - 1) > .25: continue  # a drawing that is not the same height is left as fitted
        square[v['view']] = {**square[v['view']], 'scale': round(scale, 4),
                             'offset': [float(v['camera'].get('offset', (0, 0))[0]), round(top * scale + t - F / 2, 4)]}
    drawn = observation
    readings, refused = {}, []
    # squared and as fitted are both read, the better explanation is kept: squaring took a bookshelf +0.006 and a
    # lantern +0.007, and cost an ornate chest 0.008 and an axe 0.020 (their drawings are not quite level)
    for squared, whole in ((True, False), (True, True), (False, False), (False, True)):
        box = prisms(with_cameras(drawn, square) if squared else drawn, trust, whole)
        if box is None: raise ValueError('The box route needs a front and a side drawing')
        # only the two drawings the box is built from are squared; every other camera refits from where it was
        # (refitted from square, a bookshelf's left drawing fell 0.961 -> 0.864)
        source = {b['view']: square[b['view']] for b in box if b['view'] in square} if squared else {}
        observation = with_cameras(drawn, source)
        try:
            corner, extents, cameras, record = fit(observation, box, loft=loft, log=log)
        except ValueError as exc:
            refused.append(str(exc)); continue
        seen = with_cameras(observation, cameras)
        pieces = [] if whole else bumps(seen, box, extents, corner=corner, keep_samples=True)
        pts = np.concatenate([volume(seen, box, corner)[0]] +
                             [_bump_points(seen, b['_sample'], b['depth']) for b in pieces])
        for b in pieces: b.pop('_sample', None)
        views = used_views(seen); w = np.array([weight(v) for v in views])
        score = float(np.average([hm.iou(splat(pts, v['camera']), hm.decode(v['maskHex'])) for v in views], weights=w))
        readings[('whole' if whole else 'body') + ('' if squared else '-fitted')] = {'box': box, 'corner': corner, 'extents': extents, 'cameras': {**source, **cameras},
                                                  'bumps': pieces, 'record': {**record, 'score': round(score, 4)}}
    if not readings: raise ValueError(refused[0])
    best = max(readings, key=lambda k: readings[k]['record']['score'])
    chosen = readings[best]
    chosen['record'] = {**chosen['record'], 'reading': best,
                        'readings': {k: r['record']['score'] for k, r in readings.items()}, 'refused': refused}
    if log: log(f'box readings: {chosen["record"]["readings"]} -> {best}')
    return chosen


def _bump_points(observation, sample, depth):
    """World points filling one bump: its drawn pixels pushed `depth` each way along its view's line of sight from
    the box's middle, kept where the other drawing has the prop (its whole mask)."""
    grown, own, other, shift, _, _ = sample
    views = {v['view']: v for v in observation['views']}; cam = views[own]['camera']
    s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    r0, r1, r2 = (np.asarray(r, float) for r in hm.rotation(cam))
    yy, xx = np.nonzero(grown); g = 1.1 / s
    a = (xx + .5 - F / 2 - du) / s; b = (F / 2 + dv - yy - .5) / s
    ts = np.arange(-depth, depth + g / 2, g)
    pts = (a[:, None, None] * r0 + b[:, None, None] * r1 + (shift + ts)[None, :, None] * r2).reshape(-1, 3)
    u, v, _ = hm.project(pts, views[other]['camera'])
    x, y = np.floor(u).astype(int), np.floor(v).astype(int)
    ok = (x >= 0) & (x < F) & (y >= 0) & (y < F)
    keep = np.zeros(len(pts), bool); keep[ok] = hm.decode(views[other]['maskHex'])[y[ok], x[ok]]
    return pts[keep]


DECIDE = .01  # a 2 px lip moves an in-between outline by about 0.003 IoU, the generator's own drift


def _decide(observation, box, corner, out):
    """Each bump's depth, by the drawings that can see it: front and side drawings show a lock or a lip only as a
    bump on the outline, so how far it runs along the face is read from the three-quarter drawings. Greedy, biggest
    bump first: a lip running the whole face, or a knob as deep as it is tall; the drawn-size rule (a lip up to 3 px
    proud runs the face) stands unless the other makes the in-between outlines agree better by DECIDE (mean IoU,
    numpy splats), and without three-quarter drawings."""
    from .image_cameras import weight
    from .image_loft import outline as splat
    between = [v for v in used_views(observation) if weight(v) < 1]
    if not between or not out: return
    base = volume(observation, box, corner)[0]
    masks = [hm.decode(v['maskHex']) for v in between]
    def score(points):
        return float(np.mean([hm.iou(splat(points, v['camera']), m) for v, m in zip(between, masks)]))
    kept = [base]
    for b in out:
        _, _, _, _, full, knob = b['_sample']
        options = {d: _bump_points(observation, b['_sample'], d) for d in {round(full, 5), round(knob, 5)}}
        scored = {d: score(np.concatenate(kept + [p])) for d, p in options.items()}
        rule = round(b['depth'], 5); best = max(scored, key=scored.get)
        if rule in scored and scored[best] < scored[rule] + DECIDE: best = rule
        b['depth'] = best; b['chosenBy'] = {str(d): round(v, 4) for d, v in scored.items()}
        kept.append(options[best])


def top_prism(extents, corner, spacing=0.):
    """The rounded rectangle seen from above as a prism along the upright axis (None for a sharp box)."""
    if corner <= 0 or extents is None: return None
    cx, cy, hx, hy = extents; hx += spacing / 2; hy += spacing / 2
    loop = rounded(cx, cy, hx, hy, corner * min(hx, hy))
    return {'view': 'top', 'loop': np.round(np.c_[loop, np.zeros(len(loop))], 5).tolist(), 'axis': [0., 0., 1.], 'depth': 4.}
