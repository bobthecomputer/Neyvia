"""LAYA supports: legs under a body (a stool, a table, a bench).

A loft is one stack of sections, and a box is two outlines intersected: a stool's three splayed legs are neither (the
stack makes a skirt, the box makes six crossing slabs). The front and side drawings each show the body as a band of
full rows over a band of open rows (two or more runs: legs). Each leg there is a straight line (its run centres per
row) with a thickness. A leg in 3D pairs a front leg with a side leg (its x from one, its depth from the other); which
pairs are real is what the three-quarter drawings show, so legs are chosen greedily by how much better every drawing
agrees with the body and the legs so far, then each chosen leg's ends are nudged by pixel steps while that helps. The
body is read and solved from the drawings with the legs taken out; the legs are tubes joined into it. numpy + scipy
only, no model.
"""
import numpy as np
from scipy import ndimage as ndi

from .image_cameras import hm
from .image_loft import F, used_views, _front, _side, outline as splat, surface as loft_surface

EIGHT = np.ones((3, 3), bool)


def _band(mask, open_=.6, least=.2, runs=.5):
    """(last body row, first support row) when the drawing is a body over legs, else None: the bottom band of open
    rows (filled under `open_` of their extent) is at least `least` of the height, at least `runs` of its rows have
    two or more runs (legs, not a stem), and full rows are above it."""
    rows = np.nonzero(mask.any(axis=1))[0]
    if len(rows) < 12: return None
    top, bottom = int(rows[0]), int(rows[-1])
    count = mask.sum(axis=1).astype(float); extent = np.zeros(F); many = np.zeros(F, bool)
    for r in rows:
        on = np.nonzero(mask[r])[0]; extent[r] = on[-1] - on[0] + 1
        many[r] = (np.diff(on) > 1).any()
    open_rows = (count < open_ * np.maximum(extent, 1)) | ~mask.any(axis=1)
    r = bottom
    while r > top and open_rows[r]: r -= 1
    first = r + 1
    if bottom - first + 1 < least * (bottom - top + 1): return None
    if many[first:bottom + 1].mean() < runs: return None
    body = np.arange(top, first)
    if (count[body] >= .85 * np.maximum(extent[body], 1)).sum() < max(3, .04 * (bottom - top + 1)): return None
    return first - 1, first


def _legs(mask, first, cam, side=None, least=.03):
    """Each leg in one level drawing below row `first`: {'top', 'bottom' (z), 'line' (world offset along the
    camera's right axis = c0 + c1 z), 'radius'}."""
    s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    below = mask.copy(); below[:first] = False
    labels, n = ndi.label(below, EIGHT)
    if not n: return []
    sizes = ndi.sum(below, labels, range(1, n + 1))
    out = []
    for k in range(1, n + 1):
        if sizes[k - 1] < least * sizes.sum(): continue
        c = labels == k
        ys = np.nonzero(c.any(axis=1))[0]
        centre = np.array([np.nonzero(c[r])[0].mean() + .5 for r in ys])
        width = np.array([c[r].sum() for r in ys], float)
        slope, at = np.polyfit(ys, centre, 1)
        # a slanted leg's row is wider than the leg by 1/cos of its lean
        radius = float(np.median(width)) * np.cos(np.arctan(slope)) / 2 / s
        z = (F / 2 + dv - ys) / s
        # the world offset along the camera's right axis, as a line in z: u = at + slope * row, row = F/2 + dv - s z
        c0 = (at + slope * (F / 2 + dv) - F / 2 - du) / s; c1 = -slope
        out.append({'top': float(z.max()), 'bottom': float(z.min()), 'line': (float(c0), float(c1)), 'radius': radius})
    return out


def _point(front, side, f, g, z):
    """World (x, y) at height z where the front leg's line and the side leg's line meet."""
    rf = np.asarray(hm.rotation(front['camera'])[0], float); rs = np.asarray(hm.rotation(side['camera'])[0], float)
    a = np.array([[rf[0], rf[1]], [rs[0], rs[1]]])
    b = np.array([f['line'][0] + f['line'][1] * z - rf[2] * z, g['line'][0] + g['line'][1] * z - rs[2] * z])
    return np.linalg.solve(a, b)


def _tube(top, bottom, radius, points=4):
    t = np.linspace(0, 1, points)[:, None]
    return {'spine': (np.asarray(top) * (1 - t) + np.asarray(bottom) * t).tolist(), 'radius': [radius] * points}


def _body_rows(observation, front, side, last_f, last_s, roundness):
    """A crude body for choosing legs: an ellipse (or rounded rectangle) per row from the front and side extents of
    the body band."""
    fm = hm.decode(front['maskHex']); sm = hm.decode(side['maskHex'])
    cf, cs = front['camera'], side['camera']
    s = float(cf['scale']); dv = cf.get('offset', (0, 0))[1]
    rows = np.nonzero(fm[:last_f + 1].any(axis=1))[0]
    zs = np.linspace((F / 2 + dv - rows.max() - .5) / s, (F / 2 + dv - rows.min() - .5) / s, 8)
    from .image_loft import _profile
    body = {**observation, 'views': [{**front, 'maskHex': hm.encode(_cut(fm, last_f))},
                                     {**side, 'maskHex': hm.encode(_cut(sm, last_s))}]}
    prof, _ = _profile(body, zs)
    prof[:, 5] = roundness
    return prof


def _cut(mask, last):
    out = mask.copy(); out[last + 1:] = False; return out


def find(observation, log=None, cameras=False, keep=None):
    """Legs under the body: {'legs': [{'spine', 'radius'}], 'bodyBottom': z, 'record', 'cameras'} or None. With
    `cameras`, every drawing but the front and side ones (which place the legs) is refitted to the body and the
    legs as first chosen, inside its declared reading, and the legs are nudged again through those cameras: a round
    seat alone says nothing about which way a three-quarter drawing looks, three legs do. The pairing stays the one
    the drawings' own cameras chose: refitted to it, the cameras can drift toward the front-to-back mirror image
    (measured on the stool: the mirrored legs then fit the three-quarter drawings 0.65-0.69 against 0.47, where
    before the refit the drawn pairing led 0.59-0.65 against 0.44). `keep` = (pairs, roundness) skips choosing."""
    if cameras:
        first = find(observation)
        if first is None: return None
        from .image_loft import fit_cameras, with_cameras
        from .loft_parts import surface
        views = used_views(observation); front = _front(views); side = _side(views)
        fm = hm.decode(front['maskHex']); sm = hm.decode(side['maskHex'])
        rows = _body_rows(observation, front, side, _band(fm)[0], _band(sm)[0], first['record']['roundness'])
        points = np.concatenate([loft_surface(rows)] + [surface(l) for l in first['legs']])
        # only the three-quarter cameras move: the level drawings are drawn to measure (and a refitted left drawing
        # could turn more side-on than the right one and become the side the legs were read from)
        from .image_cameras import weight
        fitted, record = fit_cameras(observation, None, points=points, skip=[v['view'] for v in views if weight(v) >= 1])
        again = find(with_cameras(observation, fitted), log=log,
                     keep=([tuple(q) for q in first['record']['pairs']], first['record']['roundness']))
        if again is None or again['record']['score'] < first['record']['score']: return first
        return {**again, 'cameras': fitted, 'record': {**again['record'], 'cameras': record}}
    views = used_views(observation); front = _front(views); side = _side(views)
    if side is None: return None
    fm = hm.decode(front['maskHex']); sm = hm.decode(side['maskHex'])
    bf, bs = _band(fm), _band(sm)
    if bf is None or bs is None: return None
    fl = _legs(fm, bf[1], front['camera']); sl = _legs(sm, bs[1], side['camera'])
    if not fl or not sl or len(fl) * len(sl) > 64: return None
    s = float(front['camera']['scale'])
    floor = float(np.mean([g['bottom'] for g in fl + sl]))
    seat = float(np.mean([g['top'] for g in fl] + [g['top'] for g in sl]))
    masks = [hm.decode(v['maskHex']) for v in views]

    def leg(f, g, dt=(0., 0.), db=(0., 0.)):
        top = _point(front, side, f, g, seat) + dt; bottom = _point(front, side, f, g, floor) + db
        radius = (f['radius'] + g['radius']) / 2
        # the top runs on into the body by about a leg's thickness, so it is buried, never floating under it
        lift = 2.5 * radius; slope = (top - bottom) / max(seat - floor, 1e-6)
        return _tube([*(top + slope * lift), seat + lift], [*bottom, floor + radius * .5], radius)

    def splats(t):
        from .loft_parts import surface
        points = surface(t)
        return [splat(points, v['camera']) for v in views]

    def score(body, legs):
        ious = []
        for k, m in enumerate(masks):
            drawn = body[k].copy()
            for l in legs: drawn |= l[k]
            ious.append((drawn & m).sum() / max((drawn | m).sum(), 1))
        return float(np.mean(ious))

    best = None
    if keep:
        body = [splat(loft_surface(_body_rows(observation, front, side, bf[0], bs[0], keep[1])), v['camera']) for v in views]
        cand = {p: splats(leg(fl[p[0]], sl[p[1]])) for p in keep[0]}
        best = (score(body, list(cand.values())), keep[1], body, list(keep[0]), cand)
    for roundness in (() if keep else (2., 6.)):
        body = [splat(loft_surface(_body_rows(observation, front, side, bf[0], bs[0], roundness)), v['camera']) for v in views]
        pairs = [(i, j) for i in range(len(fl)) for j in range(len(sl))]
        cand = {p: splats(leg(fl[p[0]], sl[p[1]])) for p in pairs}
        chosen = []; current = score(body, [])
        while True:
            gains = {p: score(body, [cand[q] for q in chosen] + [cand[p]]) for p in pairs if p not in chosen}
            if not gains: break
            p = max(gains, key=gains.get)
            # a leg hidden behind another in the front and side drawings (a table's back legs) shows only in the
            # three-quarter drawings, a small gain; a leg where none is drawn loses
            if gains[p] < current + .0005: break
            chosen.append(p); current = gains[p]
        # every drawn leg is some leg: a leg the three-quarter drawings could not place takes its best pair
        for i in range(len(fl)):
            if not any(p[0] == i for p in chosen):
                p = max((q for q in pairs if q[0] == i), key=lambda q: score(body, [cand[r] for r in chosen] + [cand[q]]))
                chosen.append(p)
        for j in range(len(sl)):
            if not any(p[1] == j for p in chosen):
                p = max((q for q in pairs if q[1] == j), key=lambda q: score(body, [cand[r] for r in chosen] + [cand[q]]))
                chosen.append(p)
        current = score(body, [cand[p] for p in chosen])
        if best is None or current > best[0]: best = (current, roundness, body, chosen, cand)
    current, roundness, body, chosen, cand = best
    # each leg's ends move by pixel steps (top x, y, bottom x, y) while every drawing agrees better
    shift = {p: [np.zeros(2), np.zeros(2)] for p in chosen}
    made = {p: cand[p] for p in chosen}
    for step in (2. / s, 1. / s):
        for _ in range(3):
            moved = False
            for p in chosen:
                for end in (0, 1):
                    for axis in (0, 1):
                        for sign in (1, -1):
                            trial = [shift[p][0].copy(), shift[p][1].copy()]; trial[end][axis] += sign * step
                            t = splats(leg(fl[p[0]], sl[p[1]], *trial))
                            value = score(body, [made[q] if q != p else t for q in chosen])
                            if value > current + 1e-4:
                                shift[p], made[p], current, moved = trial, t, value, True
            if not moved: break
    legs = [leg(fl[p[0]], sl[p[1]], *shift[p]) for p in chosen]
    record = {'frontLegs': len(fl), 'sideLegs': len(sl), 'legs': len(legs), 'pairs': [list(p) for p in chosen],
              'roundness': roundness, 'score': round(current, 4), 'seat': round(seat, 5), 'floor': round(floor, 5)}
    # a leg at every front and side leg's crossing (a table's four), each nudged like the chosen ones: added one at
    # a time, a hidden back leg gains too little alone (table: greedy two diagonal legs 0.778, the four 0.7825)
    every = [(i, j) for i in range(len(fl)) for j in range(len(sl))]
    if not keep and len(every) <= 9 and len(chosen) < len(every):
        grid = find(observation, keep=(every, roundness))
        if grid and grid['record']['score'] > current:
            if log: log(f'supports: every crossing {grid["record"]["score"]} over {round(current, 4)}')
            return grid
    if log: log(f'supports: {record}')
    return {'legs': [{'spine': np.round(l['spine'], 5).tolist(), 'radius': np.round(l['radius'], 5).tolist()} for l in legs],
            'bodyBottom': seat, 'record': record}


def _reach(point, rows, radius, n=None):
    rows = np.asarray(rows, float); z = float(np.clip(point[2], rows[0, 0], rows[-1, 0]))
    cx, cy, a, b, m = (np.interp(z, rows[:, 0], rows[:, k]) for k in (1, 2, 3, 4, 5))
    n = m if n is None else n
    a, b = max(a - radius, 1e-3), max(b - radius, 1e-3)
    return (abs((point[0] - cx) / a) ** n + abs((point[1] - cy) / b) ** n) ** (1 / n), cx, cy


def cover(legs, rows, choices=(2., 3., 4., 6., 8.)):
    """The least roundness of a body section that holds every leg's top (the squarest offered when none does)."""
    for n in choices:
        if all(_reach(l['spine'][0], rows, float(l['radius'][0]), n)[0] <= 1 for l in legs): return n
    return choices[-1]


def seat(legs, rows):
    """Each leg's buried top pulled inside the solved body's section at its height by the leg's radius (a
    superellipse of the row's half widths and roundness), so a leg never runs beside the body: a table's back leg
    chosen 0.42 deep under a body solved shallower showed as its own piece in a raised drawing (part-mismatch)."""
    rows = np.asarray(rows, float); out = []
    for l in legs:
        spine = np.asarray(l['spine'], float).copy(); r = float(l['radius'][0])
        reach, cx, cy = _reach(spine[0], rows, r)
        if reach > 1: spine[0, :2] = [cx + (spine[0, 0] - cx) / reach, cy + (spine[0, 1] - cy) / reach]
        # the leg stays straight from its seated top to its foot
        t = np.linspace(0, 1, len(spine))[:, None]; spine = spine[0] * (1 - t) + spine[-1] * t
        out.append({**l, 'spine': np.round(spine, 5).tolist()})
    return out


def body_observation(observation, found):
    """Every drawing with the legs taken out below the body's bottom: the largest piece left is the body, and each row
    keeps the drawn pixels between that body's edges."""
    if not found: return observation
    from .loft_parts import surface
    seat = found['bodyBottom']
    pieces = []
    for l in found['legs']:
        spine = np.asarray(l['spine'], float); keep = spine[:, 2] <= seat + 1e-6
        # only the leg below the body comes out (its buried top would cut the body's own underside)
        top = spine[0] + (spine[-1] - spine[0]) * (spine[0, 2] - seat) / max(spine[0, 2] - spine[-1, 2], 1e-9)
        pieces.append(surface({'spine': [top.tolist(), spine[-1].tolist()], 'radius': [l['radius'][0]] * 2}))
    points = np.concatenate(pieces)
    out = []
    for v in observation['views']:
        if v.get('excluded'): out.append(v); continue
        mask = hm.decode(v['maskHex'])
        remain = mask & ~ndi.binary_dilation(splat(points, v['camera']), EIGHT, 2)
        labels, count = ndi.label(remain, EIGHT)
        if count: remain = labels == 1 + int(np.argmax(ndi.sum(remain, labels, range(1, count + 1))))
        body = mask.copy(); cols = np.arange(F)
        for r in range(F):
            on = np.nonzero(remain[r])[0]
            body[r] &= (cols >= on[0]) & (cols <= on[-1]) if len(on) else False
        out.append({**v, 'maskHex': hm.encode(body)})
    return {**observation, 'views': out}
