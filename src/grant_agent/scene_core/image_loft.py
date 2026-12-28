"""LAYA loft route: a real mesh built from shape, fitted to the drawings.

A visual hull only knows where the object is not. Most props are a stack of cross-sections along their upright axis:
a bottle's are circles, a chest's rounded rectangles, a blade's diamonds. Each control row is
[z, centre x, centre y, half width, half depth, roundness] (a superellipse |x/a|^n + |y/b|^n = 1). The widths are read
from the front and side drawings, then every row is fitted so the loft's outline matches every drawing, the oblique
ones deciding roundness. Outlines here are numpy splats (fast enough to try thousands of edits); the Blender sweep it
becomes is judged by LAYA on real renders. Same weak-perspective cameras as the hull (hull_math).
"""
import numpy as np
from scipy import ndimage as ndi

from .image_cameras import hm

F = hm.FRAME
CONTROLS = 40
CLOSE = np.ones((3, 3), bool)


def used_views(observation):
    return [v for v in observation['views'] if not v.get('excluded')]


def _front(views):
    return max(views, key=lambda v: -hm.rotation(v['camera'])[2][1])


def _side(views):
    side = max(views, key=lambda v: abs(hm.rotation(v['camera'])[2][0]))
    return side if abs(hm.rotation(side['camera'])[2][0]) > .8 else None


def _extent(mask, row):
    """Column span of the nearest non-empty mask row."""
    rows = np.nonzero(mask.any(axis=1))[0]
    r = int(rows[np.argmin(np.abs(rows - row))])
    cols = np.nonzero(mask[r])[0]
    return float(cols[0]), float(cols[-1] + 1)


def _profile(observation, z):
    """[z, cx, cy, a, b, 2] for each height z, from the front and side outlines (roundness 2: an ellipse)."""
    views = used_views(observation)
    front = _front(views); side = _side(views)
    fm = hm.decode(front['maskHex']); cam = front['camera']
    s = float(cam['scale']); du, dv = cam.get('offset', (0, 0))
    if side is not None:
        sm = hm.decode(side['maskHex']); sc = side['camera']; ss = float(sc['scale']); sdu, sdv = sc.get('offset', (0, 0))
        r0, r1 = hm.rotation(sc)[0], hm.rotation(sc)[1]
    rows = []
    for zk in z:
        u0, u1 = _extent(fm, F / 2 + dv - s * zk)
        x0, x1 = (u0 - F / 2 - du) / s, (u1 - F / 2 - du) / s
        cx, a = (x0 + x1) / 2, (x1 - x0) / 2
        cy, b = 0., a
        if side is not None:
            v0, v1 = _extent(sm, F / 2 + sdv - ss * (r1[0] * cx + r1[2] * zk))
            ys = sorted(((u - F / 2 - sdu) / ss - r0[0] * cx - r0[2] * zk) / r0[1] for u in (v0, v1))
            cy, b = (ys[0] + ys[1]) / 2, (ys[1] - ys[0]) / 2
        rows.append([float(zk), float(cx), float(cy), float(max(a, .005)), float(max(b, .005)), 2.])
    return np.asarray(rows), s


def read(observation, controls=CONTROLS, even=12, tolerance=.6, bend=2.):
    """Control rows from the front and side outlines. Every pixel row is read; a three-row median takes out the
    drawn outline's one-row wobble but keeps a crossguard or a rim, and wobble of a pixel or two (a drawn band, a
    rivet) is smoothed while a bigger step stays. Rows are then kept where the profile turns:
    a dozen evenly spaced, then, one at a time, the row the kept ones explain worst, until every pixel row is within
    `tolerance` pixels of the kept profile (a straight blade needs few, a guard or a lip a few more)."""
    views = used_views(observation)
    front = _front(views); fm = hm.decode(front['maskHex']); cam = front['camera']
    s = float(cam['scale']); dv = cam.get('offset', (0, 0))[1]
    filled = np.nonzero(fm.any(axis=1))[0]
    top, bottom = (F / 2 + dv - filled[0]) / s, (F / 2 + dv - (filled[-1] + 1)) / s
    # rows sit half a pixel inside the outline ends, so the caps land on the drawn top and bottom
    z = np.linspace(bottom + .5 / s, top - .5 / s, max(controls, int(filled[-1] - filled[0] + 1)))
    arr, s = _profile(observation, z)
    for i in (1, 2, 3, 4):
        arr[:, i] = ndi.median_filter(arr[:, i], 3, mode='nearest')
        # wobble under `bend` pixels is smoothed away; a bigger step (a guard, a lid lip) is kept as drawn
        smooth = ndi.gaussian_filter1d(arr[:, i], 2.5, mode='nearest')
        arr[:, i] = np.where(np.abs(arr[:, i] - smooth) * s < bend, smooth, arr[:, i])
    kept = set(np.linspace(0, len(arr) - 1, min(even, len(arr))).round().astype(int).tolist())
    while len(kept) < controls:
        k = sorted(kept)
        error = np.max([np.abs(np.interp(arr[:, 0], arr[k, 0], arr[k, i]) - arr[:, i]) for i in (1, 2, 3, 4)], 0) * s
        worst = int(np.argmax(error))
        if error[worst] <= tolerance: break
        kept.add(worst)
    return [[float(v) for v in arr[i]] for i in sorted(kept)]


def lathe(rows, agreement=.1):
    """A turned object (a bottle, a vase, a column): when the front and side widths agree row by row (median
    difference under `agreement`), the profile is snapped to one radius per row on one straight axis, roundness 2,
    and fitted as radii only, so drawing-to-drawing disagreement cannot make it lumpy. None when it is not round."""
    arr = np.asarray(rows, float)
    if np.median(np.abs(arr[:, 3] - arr[:, 4]) / np.maximum(arr[:, 3], arr[:, 4])) >= agreement: return None
    out = arr.copy()
    out[:, 3] = out[:, 4] = (arr[:, 3] + arr[:, 4]) / 2
    out[:, 1], out[:, 2], out[:, 5] = np.median(arr[:, 1]), np.median(arr[:, 2]), 2.
    return out.tolist()


def flatten(rows, scale, pixel=1.):
    """A width that is higher or lower than both its neighbours by under `pixel` drawing pixels (on either side) is
    drawn wobble, not shape: it takes the nearer neighbour's width, until none is left. Smooth-shaded, those rows
    made a stool's seat edge a stack of lips (0.641, 0.649, 0.611, 0.627); a hoop or a lip several rows tall stays."""
    arr = np.asarray(rows, float).copy(); least = pixel / float(scale)
    for col in (3, 4):
        w = arr[:, col]
        for _ in range(len(w)):
            moved = False
            for i in range(1, len(w) - 1):
                d0, d1 = w[i] - w[i - 1], w[i] - w[i + 1]
                if d0 * d1 > 0 and min(abs(d0), abs(d1)) < least:
                    w[i] = w[i - 1] if abs(d0) < abs(d1) else w[i + 1]; moved = True
            if not moved: break
    return [[round(float(x), 5) for x in r] for r in arr]


def dense(rows, per=3):
    """Control rows linearly interpolated (roundness in log space) to the rows the sweep is built from."""
    rows = np.asarray(rows, float)
    k = len(rows); t = np.linspace(0, k - 1, (k - 1) * per + 1)
    out = np.stack([np.interp(t, np.arange(k), rows[:, i]) for i in range(5)] +
                   [np.exp(np.interp(t, np.arange(k), np.log(rows[:, 5])))], 1)
    return out


def ring(d, sides, fine=4):
    """Superellipse rings sampled evenly by arc length (by angle, a boxy section bunches its points in the corners)."""
    t = np.linspace(0, 2 * np.pi, sides * fine, endpoint=False)
    c, s = np.cos(t)[None], np.sin(t)[None]
    e = 2 / d[:, 5:6]
    x = d[:, 1:2] + d[:, 3:4] * np.sign(c) * np.abs(c) ** e
    y = d[:, 2:3] + d[:, 4:5] * np.sign(s) * np.abs(s) ** e
    step = np.hypot(np.diff(x, append=x[:, :1], axis=1), np.diff(y, append=y[:, :1], axis=1))
    length = np.concatenate([np.zeros((len(d), 1)), np.cumsum(step, 1)], 1)
    # every row at once: each row's arc length scaled to [0, 1] and shifted by its index, one interpolation
    k = np.arange(len(d))[:, None]
    along = (length / np.maximum(length[:, -1:], 1e-12) + k).ravel()
    at = (np.arange(sides)[None] / sides + k).ravel()
    xs = np.interp(at, along, np.concatenate([x, x[:, :1]], 1).ravel()).reshape(len(d), sides)
    ys = np.interp(at, along, np.concatenate([y, y[:, :1]], 1).ravel()).reshape(len(d), sides)
    return xs, ys


def surface(rows, sides=160, per=3):
    """Points on the loft surface and its two caps, for outline splats."""
    d = dense(rows, per)
    x, y = ring(d, sides)
    z = np.repeat(d[:, 0:1], sides, 1)
    walls = np.stack([x, y, z], -1).reshape(-1, 3)
    caps = []
    for i in (0, -1):
        for f in np.linspace(0, 1, 12)[:-1]:
            cx, cy = d[i, 1], d[i, 2]
            caps.append(np.stack([cx + f * (x[i] - cx), cy + f * (y[i] - cy), z[i]], -1))
    return np.concatenate([walls] + caps)


def outline(points, camera):
    """Silhouette as a renderer sees it: a pixel is inside when its centre is. Splatted at twice the resolution and
    sampled at the pixel centres, so the outline is not fattened by the half pixel any touched pixel would add."""
    u, v, _ = hm.project(points, camera)
    x, y = np.floor(2 * u).astype(int), np.floor(2 * v).astype(int)
    ok = (x >= 0) & (x < 2 * F) & (y >= 0) & (y < 2 * F)
    image = np.zeros((2 * F, 2 * F), bool); image[y[ok], x[ok]] = True
    image = ndi.binary_closing(np.pad(image, 4), CLOSE, iterations=3)[4:-4, 4:-4] | image
    return image[1::2, 1::2]


BUMP = np.array([.25, .6, 1., .6, .25])  # an edit moves a row and, less, its neighbours: profiles stay smooth
# penalties: second differences of widths/centres (per object size), and total variation of log roundness. Roundness
# changes only where it pays (a square body to a round neck): a slow drift toward the ends costs as much as a step,
# so a chest stays one box. It is never below 1 (a diamond): under 1 a section is a concave star, which no prop is.
SMOOTH = (.6, .3)


WOBBLE = .03  # a bend sharper than this (per object size) is a feature (a guard, a lip), not wobble: its cost is capped


def roughness(arr, size):
    def curve(x, cap=np.inf): return float(np.minimum(np.abs(np.diff(x, 2)), cap).mean()) if len(x) > 2 else 0.
    return SMOOTH[0] * sum(curve(arr[:, i] / size, WOBBLE) for i in (1, 2, 3, 4)) + SMOOTH[1] * float(np.abs(np.diff(np.log(arr[:, 5]))).mean())


def score(rows, targets, size=None):
    arr = np.asarray(rows, float)
    points = surface(arr)
    fit = float(np.mean([hm.iou(outline(points, camera), mask) for camera, mask in targets]))
    return fit if size is None else fit - roughness(arr, size)


def _move(arr, k, col, amount, log_scale=False):
    trial = arr.copy()
    if k < 0:
        weights = np.ones(len(arr))  # the whole profile at once
    else:
        weights = np.zeros(len(arr))
        lo, hi = max(0, k - 2), min(len(arr), k + 3)
        weights[lo:hi] = BUMP[lo - k + 2:hi - k + 2]
    w = weights[:, None] if isinstance(col, list) else weights
    if log_scale: trial[:, col] = np.clip(trial[:, col] * np.exp(amount * w), 1., 16)
    else: trial[:, col] += amount * w
    if col in (3, 4, [3, 4]): trial[:, col] = np.maximum(trial[:, col], .004)
    return trial


def fit(observation, rows, keys=('a', 'b', 'cx', 'cy'), steps=(.03, .012), sweeps=3, log=None):
    """Coordinate descent on the control rows: an edit is kept when the mean outline IoU over every drawing, less a
    smoothness penalty, rises. Edits are smooth bumps on one row and its neighbours, or a whole-profile move."""
    targets = [(v['camera'], hm.decode(v['maskHex'])) for v in used_views(observation)]
    arr = np.asarray(rows, float)
    size = float(max(arr[:, 0].ptp(), 2 * arr[:, 3].max(), 2 * arr[:, 4].max()))
    column = {'cx': 1, 'cy': 2, 'a': 3, 'b': 4, 'n': 5, 'r': [3, 4]}  # r: a turned profile's radius (a and b together)
    best = score(arr, targets, size); start = score(arr, targets); tried = 0
    for step in steps:
        for _ in range(sweeps):
            improved = False
            for k in [-1] + list(range(len(arr))):
                for key in keys:
                    for d in (1, -1):
                        col = column[key]
                        trial = _move(arr, k, col, d * step * 25, True) if key == 'n' else _move(arr, k, col, d * step * size)
                        tried += 1
                        value = score(trial, targets, size)
                        if value > best + 1e-5:
                            arr, best, improved = trial, value, True
                            break
            if not improved:
                break
    after = score(arr, targets)
    if log: log(f'loft fit {keys}: IoU {start:.4f} -> {after:.4f} in {tried} trials')
    return [[round(float(v), 5) for v in r] for r in arr], {'before': round(start, 6), 'after': round(after, 6), 'trials': tried}


def with_cameras(observation, cameras):
    """The observation with refitted cameras (kept in the model options, so a reverted rung reverts them too)."""
    if not cameras: return observation
    return {**observation, 'views': [{**v, 'camera': cameras.get(v['view'], v['camera'])} for v in observation['views']]}


def fit_cameras(observation, rows, deltas=(4, 2, 1, .5), log=None, points=None, skip=()):
    """Each drawing's camera refitted to the loft's outline (the anchor stays fixed), inside its declared reading:
    the hull the cameras were first solved against is fatter than the object, the loft is not. `points` fits them
    to another shape's points instead (the box route); `skip` keeps those views' cameras."""
    from .image_cameras import outside
    points = surface(rows) if points is None else points; cameras = {}; record = {}
    for v in used_views(observation)[1:]:
        if v['view'] in skip: continue
        cam = {**v['camera'], 'offset': list(v['camera'].get('offset', (0, 0)))}; mask = hm.decode(v['maskHex'])
        declared = v.get('declared') or {}
        best = start = hm.iou(outline(points, cam), mask)
        for delta in deltas:
            improved = True
            while improved:
                improved = False
                for key, d in (('yaw', delta), ('yaw', -delta), ('elevation', delta), ('elevation', -delta), ('roll', delta),
                               ('roll', -delta), ('scale', .005 * delta), ('scale', -.005 * delta), ('du', delta / 2),
                               ('du', -delta / 2), ('dv', delta / 2), ('dv', -delta / 2)):
                    trial = {**cam, 'offset': list(cam['offset'])}
                    if key == 'scale': trial['scale'] *= 1 + d
                    elif key in ('du', 'dv'): trial['offset'][key == 'dv'] += d
                    else: trial[key] += d
                    if outside(declared, trial): continue
                    value = hm.iou(outline(points, trial), mask)
                    if value > best + 1e-4: best, cam, improved = value, trial, True
        cameras[v['view']] = {k: (round(float(x), 4) if not isinstance(x, list) else [round(float(o), 4) for o in x]) for k, x in cam.items()}
        record[v['view']] = [round(start, 4), round(best, 4)]
    if log: log(f'loft cameras: {record}')
    return cameras, record


def _edges(mask):
    """Per pixel row: drawn left and right outline edges (pixel boundaries), NaN where the row is empty."""
    has = mask.any(axis=1)
    left = np.where(has, mask.argmax(axis=1), np.nan)
    right = np.where(has, mask.shape[1] - mask[:, ::-1].argmax(axis=1), np.nan)
    return left, right


def _boundary(xs, ys, z, camera, rows_px):
    """The loft's outline edges per screen row and which ring point makes each: rings are projected, binned by pixel
    row, and the leftmost and rightmost point of each row kept (ring spacing is under a pixel, so no row is skipped)."""
    pts = np.stack([xs, ys, np.repeat(z[:, None], xs.shape[1], 1)], -1).reshape(-1, 3)
    u, v, _ = hm.project(pts, camera)
    r = np.floor(v).astype(int); ok = (r >= 0) & (r < rows_px)
    idx = np.nonzero(ok)[0]; r = r[ok]; uu = u[ok]
    left = np.full(rows_px, np.inf); right = np.full(rows_px, -np.inf)
    np.minimum.at(left, r, uu); np.maximum.at(right, r, uu)
    li = np.full(rows_px, -1); ri = np.full(rows_px, -1)
    hit_l = uu == left[r]; li[r[hit_l]] = idx[hit_l]
    hit_r = uu == right[r]; ri[r[hit_r]] = idx[hit_r]
    return left, right, li, ri


CAM_KEYS, CAM_STEP = ('yaw', 'elevation', 'roll', 'scale', 'du', 'dv'), (.5, .5, .5, .005, .5, .5)


def _nudge(cam, key, d):
    c = {**cam, 'offset': list(cam['offset'])}
    if key == 'scale': c['scale'] *= 1 + d
    elif key in ('du', 'dv'): c['offset'][key == 'dv'] += d
    else: c[key] += d
    return c


P = 5  # solved per control row: centre x, centre y, half width, half depth, log roundness


def _linearise(arr, cams, drawn, per, cameras, jacobian=True):
    """Edge gaps (drawn minus loft, pixels) on every row of every view, and their derivatives in the control rows'
    centre, half widths and log roundness (and, with cameras, in each non-anchor camera)."""
    k = len(arr); nshape = P * k; ncam = 6 * (len(cams) - 1) if cameras else 0
    t = np.linspace(0, k - 1, (k - 1) * per + 1); j0 = np.minimum(np.floor(t).astype(int), k - 2); w1 = t - j0
    d = dense(arr, per); xs, ys = ring(d, 160); z = d[:, 0]
    blocks, gaps, which = [], [], []
    for vi, (cam, (dl, dr)) in enumerate(zip(cams, drawn)):
        ml, mr, li, ri = _boundary(xs, ys, z, cam, F)
        moved = [_boundary(xs, ys, z, _nudge(cam, key, h), F) for key, h in zip(CAM_KEYS, CAM_STEP)] \
            if jacobian and cameras and vi > 0 else []
        r0 = hm.rotation(cam)[0]; s = float(cam['scale'])
        for side, (model, edge, owner) in enumerate(((ml, dl, li), (mr, dr, ri))):
            sel = np.nonzero(np.isfinite(model) & np.isfinite(edge) & (owner >= 0))[0]
            if not len(sel): continue
            gaps.append(edge[sel] - model[sel]); which.append(np.full(len(sel), vi))
            if not jacobian: continue
            ring_i, pt_i = owner[sel] // 160, owner[sel] % 160; dd = d[ring_i]
            ox, oy = xs[ring_i, pt_i] - dd[:, 1], ys[ring_i, pt_i] - dd[:, 2]
            xn, yn = ox / dd[:, 3], oy / dd[:, 4]
            # roundness: along the point's own direction the radius is r = f^(-1/n), f = |cos/a|^n + |sin/b|^n
            n = dd[:, 5]; rad = np.hypot(ox, oy) + 1e-12; cu, su = np.abs(ox) / rad / dd[:, 3], np.abs(oy) / rad / dd[:, 4]
            with np.errstate(divide='ignore', invalid='ignore'):
                pu, pv = cu ** n, su ** n; f = pu + pv
                lu = np.where(cu > 1e-9, np.log(np.maximum(cu, 1e-12)), 0.); lv = np.where(su > 1e-9, np.log(np.maximum(su, 1e-12)), 0.)
                dlnr = np.log(f) / n ** 2 - (pu * lu + pv * lv) / (n * f)
            dlogn = s * (r0[0] * ox + r0[1] * oy) * dlnr * n  # du / d(log n)
            du = np.stack([np.full_like(xn, s * r0[0]), np.full_like(xn, s * r0[1]), s * r0[0] * xn, s * r0[1] * yn, dlogn], 1)
            J = np.zeros((len(sel), nshape + ncam)); m_ = np.arange(len(sel))
            for c in range(P):
                np.add.at(J, (m_, j0[ring_i] * P + c), du[:, c] * (1 - w1[ring_i]))
                np.add.at(J, (m_, (j0[ring_i] + 1) * P + c), du[:, c] * w1[ring_i])
            for ci, (m, h) in enumerate(zip(moved, CAM_STEP)):
                J[:, nshape + 6 * (vi - 1) + ci] = (m[side][sel] - model[sel]) / h
            J[~np.isfinite(J)] = 0
            blocks.append(J)
    return np.concatenate(gaps), (np.concatenate(blocks) if jacobian else None), np.concatenate(which)


def view_gaps(observation, rows):
    """Mean outline-edge gap (pixels) of every used drawing against the loft."""
    views = used_views(observation)
    drawn = [_edges(hm.decode(v['maskHex'])) for v in views]
    gaps, _, which = _linearise(np.asarray(rows, float), [v['camera'] for v in views], drawn, 3, False, False)
    return {v['view']: round(float(np.abs(gaps[which == i]).mean()), 3) if (which == i).any() else None
            for i, v in enumerate(views)}


def trust(gaps, spread=2.):
    """A drawing whose outline sits much further from the solved shape than the others' (over `spread` times the
    median gap) was drawn from another angle than its camera says, or drawn inconsistently: it counts less, by the
    square of how far over it is, in the next solve and in the texture bake."""
    values = [g for g in gaps.values() if g is not None]
    if not values: return {k: 1. for k in gaps}
    limit = spread * max(float(np.median(values)), .5)
    return {k: (1. if g is None or g <= limit else round((limit / g) ** 2, 4)) for k, g in gaps.items()}


def solve(observation, rows, iterations=40, smooth=.1, huber=1.5, bend=2., hold=10., cameras=False, lathe=False,
          weights=None, log=None):
    """Sections solved from every drawing at once, in a loop of cheap damped Gauss-Newton steps (Levenberg-Marquardt),
    not trial and error. For each view, the loft's left and right outline edge on each pixel row is made by one ring
    point; its gap to the drawn edge is linear in that ring's centre, half widths and roundness (du/da = s*R0x*x/a,
    ...), spread to the control rows the ring is interpolated from. All views' gaps, a smoothness prior on the control
    rows (a bend over `bend` pixels is a feature: it costs linearly), a `hold` on roundness changing along the object
    (a chest stays one box) and damping are solved together; Huber weights let a drawing that disagrees with the
    others count less. A step is kept only when the objective falls; otherwise damping grows and the step is retried.
    With cameras=True every non-anchor camera is solved jointly (numeric derivatives, kept inside its declared
    reading): bundle adjustment of shape and cameras. With lathe=True a turned profile stays turned."""
    from .image_cameras import outside
    views = used_views(observation); per = 3
    arr = np.asarray(rows, float); k = len(arr); nshape = P * k
    cams = [{**v['camera'], 'offset': list(v['camera'].get('offset', (0, 0)))} for v in views]
    drawn = [_edges(hm.decode(v['maskHex'])) for v in views]
    s0 = float(cams[0]['scale'])
    D2 = np.zeros((max(k - 2, 0), k))
    for i in range(k - 2): D2[i, i:i + 3] = (1, -2, 1)
    D1 = np.diff(np.eye(k), axis=0)

    def robust(e): return float(np.mean(np.where(np.abs(e) <= huber, e * e / 2, huber * (np.abs(e) - huber / 2))))

    def rough(x): return float(np.mean(np.where(np.abs(x) <= bend, x * x, bend * (2 * np.abs(x) - bend))))

    view_weight = np.array([float((weights or {}).get(v['view'], 1.)) for v in views])

    def objective(a, c):
        gaps, _, which = _linearise(a, c, drawn, per, cameras, False)
        gaps = gaps * np.sqrt(view_weight[which])
        return (robust(gaps) + smooth * rough(D2 @ a[:, 1:5] * s0) + float(np.mean((hold * D1 @ np.log(a[:, 5])) ** 2)),
                float(np.mean(np.abs(gaps))))

    def apply(a, step):
        out = a.copy()
        if lathe:
            r = step[2:nshape:P] + step[3:nshape:P]  # a and b move together: one radius
            out[:, 3] += r / 2; out[:, 4] += r / 2
        else:
            for c in range(4): out[:, 1 + c] += step[c:nshape:P]
            out[:, 5] = np.clip(out[:, 5] * np.exp(np.clip(step[4:nshape:P], -.5, .5)), 1., 16.)
        out[:, 3:5] = np.maximum(out[:, 3:5], .004)
        return out

    best, gap0 = objective(arr, cams); gap = gap0; lam = 1.; kept = 0
    for _ in range(iterations):
        e, J, which = _linearise(arr, cams, drawn, per, cameras)
        vw = np.sqrt(view_weight[which]); e = e * vw; J = J * vw[:, None]
        if lathe:  # centre and roundness fixed, a and b tied: one radius
            J = J.copy(); J[:, 0:nshape:P] = 0; J[:, 1:nshape:P] = 0; J[:, 4:nshape:P] = 0
            J[:, 2:nshape:P] = J[:, 3:nshape:P] = (J[:, 2:nshape:P] + J[:, 3:nshape:P]) / 2
        w = np.sqrt(np.where(np.abs(e) <= huber, 1., huber / np.maximum(np.abs(e), 1e-9)))
        scale = np.sqrt(len(e) / max(k - 2, 1))
        A = [J * w[:, None]]; b = [e * w]
        for c in range(4):  # roughness of each control column, in anchor pixels
            bent = np.abs(D2 @ arr[:, 1 + c]) * s0
            wr = s0 * scale * np.sqrt(smooth) * np.sqrt(np.where(bent <= bend, 1., bend / np.maximum(bent, 1e-9)))[:, None]
            R = np.zeros((k - 2, J.shape[1])); R[:, c:nshape:P] = D2 * wr
            A.append(R); b.append(-(D2 @ arr[:, 1 + c]) * wr[:, 0])
        R = np.zeros((k - 1, J.shape[1])); R[:, 4:nshape:P] = D1 * hold * scale  # roundness held along the object
        A.append(R); b.append(-(D1 @ np.log(arr[:, 5])) * hold * scale)
        A = np.concatenate(A); b = np.concatenate(b)
        H = A.T @ A; g = A.T @ b
        while lam < 1e6:
            step = np.linalg.solve(H + lam * np.diag(np.diag(H) + 1e-6), g)
            trial = apply(arr, step)
            tcams = list(cams)
            if cameras:
                for vi in range(1, len(cams)):
                    c2 = cams[vi]
                    for ci, key in enumerate(CAM_KEYS):
                        c2 = _nudge(c2, key, float(np.clip(step[nshape + 6 * (vi - 1) + ci], -2, 2)))
                    if not outside(views[vi].get('declared') or {}, c2): tcams[vi] = c2
            value, tgap = objective(trial, tcams)
            if value < best - 1e-6:
                arr, cams, best, gap = trial, tcams, value, tgap; lam = max(lam / 3, 1e-3); kept += 1
                break
            lam *= 4
        else:
            break
    if log: log(f'loft solve: mean edge gap {gap0:.2f} px -> {gap:.2f} px, {kept} steps kept')
    out = [[round(float(x), 5) for x in r] for r in arr]
    record = {'edgeGapBefore': round(gap0, 3), 'edgeGapAfter': round(gap, 3), 'steps': kept}
    if cameras:
        return out, record, {v['view']: {**c, 'offset': [round(float(o), 4) for o in c['offset']]}
                             for v, c in zip(views[1:], cams[1:])}
    return out, record
