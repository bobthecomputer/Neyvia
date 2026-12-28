"""LAYA silhouette-registered bake: each drawing's texture warped so its drawn outline lands on the model's own
rendered outline under that drawing's fitted camera, before the one-atlas bake reads it.

A generated three-quarter drawing is drawn lower and flatter than any solid seen from there: its camera pins at the
declared limit and its pixels land beside the surface they show (a chest's lid planks smear over its top, its edges
tear). The model's same-camera render (alpha = outline) is the registration target. The warp is a backward map from
the render frame to the drawing frame, built in four steps:

1. one affine map (scale, shear, roll, shift) fitted on blurred outlines, so the whole drawing stands where the
   render stands;
2. separable edge-to-edge passes (each row maps its drawn left/right edges to the rendered ones, each column its
   top/bottom), the per-row and per-column maps smoothed along the other axis, twice;
3. by default only the outline band follows the map: it fades to the drawing as drawn at least BAND pixels, and at
   least twice the local shift, inside the render, so the model's rim takes the drawn rim instead of the canvas's
   stretched edge colours and the band is squeezed at most two to one;
4. a fold check: where the map's Jacobian drops below a quarter, the residual is smoothed and pulled back toward
   the drawing as drawn (a few pixels at sharp outline corners can stay folded; the receipt reports minJacobian).

A drawing that already agrees with its render (outline IoU >= AGREE) is left as drawn. numpy/scipy/PIL only.
"""
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from scipy.optimize import minimize

F = 128
AGREE = .985     # an exact drawing that already sits on its render is not touched
SMOOTH = 2.5     # rows (columns) whose edge maps are averaged, in frame pixels (gaussian sigma)
TRIM = 3         # rows within this many pixels of a silhouette's top or bottom read no edges (they are interpolated)
# Only the outline band moves by default. The judge scores each drawing against its own render in its own frame, where
# the unwarped projection is exact for every pixel that drawing paints; moving a three-quarter drawing's interior onto
# the model's outline cost more there than it gained on the exact views (21 Oct, see the F note in laya-3d.cl).
BAND = 4.


def _mask(path):
    return np.asarray(Image.open(path).convert('RGBA'))[:, :, 3] > 128


def _sample(image, x, y, order=1):
    """image sampled at continuous frame coordinates (pixel centre i is at i + .5)."""
    return ndi.map_coordinates(image, [y - .5, x - .5], order=order, mode='nearest')


def _iou(a, b):
    return float((a & b).sum() / max((a | b).sum(), 1))


def _affine(drawn, rendered):
    """Backward affine map (render frame -> drawing frame) fitted on blurred outlines, started from the boxes."""
    yy, xx = np.mgrid[0:F, 0:F] + .5
    def box(m):
        ys, xs = np.nonzero(m)
        return xs.min(), xs.max() + 1., ys.min(), ys.max() + 1.
    dl, dr, dt, db = box(drawn); rl, rr, rt, rb = box(rendered)
    sx, sy = (dr - dl) / (rr - rl), (db - dt) / (rb - rt)
    start = np.array([sx, 0, dl - sx * rl, 0, sy, dt - sy * rt])
    soft_d = ndi.gaussian_filter(drawn.astype(float), 2.)
    soft_r = ndi.gaussian_filter(rendered.astype(float), 2.)
    def cost(p):
        x = p[0] * xx + p[1] * yy + p[2]; y = p[3] * xx + p[4] * yy + p[5]
        return float(((_sample(soft_d, x, y) - soft_r) ** 2).mean())
    best = minimize(cost, start, method='Powell', options={'xtol': 1e-3, 'ftol': 1e-6, 'maxfev': 3000})
    p = best.x if best.fun <= cost(start) else start
    a = np.array([[p[0], p[1]], [p[3], p[4]]])
    if np.linalg.det(a) < .25 or np.abs(a).max() > 2.5:
        p = start  # a degenerate fit: the box map is the safe one
    return p[0] * xx + p[1] * yy + p[2], p[3] * xx + p[4] * yy + p[5]


def _edges(mask, axis):
    """Per line (row for axis=1, column for axis=0): first and last+1 filled index, NaN where the line is empty."""
    m = mask if axis == 1 else mask.T
    filled = m.any(axis=1)
    first = np.where(filled, m.argmax(axis=1), -1).astype(float)
    last = np.where(filled, F - m[:, ::-1].argmax(axis=1), -1).astype(float)
    first[~filled] = np.nan; last[~filled] = np.nan
    return first, last


def _pass(drawn, rendered, x_map, y_map, axis):
    """One separable pass: along each row (axis=1) or column (axis=0) of the render, the drawn outline's two edges (as
    the current map shows them) are mapped onto the rendered ones by a line map whose scale and shift vary smoothly
    across lines. Returns the composed map."""
    warped = _sample(drawn.astype(float), x_map, y_map) > .5
    df, dl = _edges(warped, axis); rf, rl = _edges(rendered, axis)
    lines = np.arange(F) + .5
    valid = ~(np.isnan(df) | np.isnan(rf))
    if valid.any():
        # the outline's own ends (a lid's crown, a base) read noisy edges: they take their neighbours' map
        both = np.nonzero(valid)[0]
        for f, l in ((df, dl), (rf, rl)):
            span = np.nonzero(~np.isnan(f))[0]
            valid &= (np.arange(F) >= span[0] + TRIM) & (np.arange(F) <= span[-1] - TRIM)
        valid &= (dl - df >= 3) & (rl - rf >= 3)
        if not valid.any(): valid[both] = True
    if not valid.any():
        return x_map, y_map
    scale = np.where(valid, (dl - df) / np.where(valid, rl - rf, 1), np.nan)
    shift = np.where(valid, df - scale * rf, np.nan)
    good = np.nonzero(valid)[0]
    scale = np.interp(np.arange(F), good, scale[good]); shift = np.interp(np.arange(F), good, shift[good])
    # smooth the line maps across lines: written as the positions the two rendered edges map to, so a smooth edge
    # stays smooth (smoothing scale and shift separately would swing the far edge)
    centre = np.nanmean(np.where(np.isnan(rf), np.nan, (rf + rl) / 2)) if valid.any() else F / 2
    at_c = ndi.gaussian_filter1d(scale * centre + shift, SMOOTH, mode='nearest')
    scale = np.clip(ndi.gaussian_filter1d(scale, SMOOTH, mode='nearest'), .6, 1.7)
    shift = at_c - scale * centre
    yy, xx = np.mgrid[0:F, 0:F] + .5
    if axis == 1:
        along = scale[:, None] * xx + shift[:, None]
        return _sample(x_map, along, yy) + _overflow(along), _sample(y_map, along, yy)
    along = scale[None, :] * yy + shift[None, :]
    return _sample(x_map, xx, along), _sample(y_map, xx, along) + _overflow(along)


def _overflow(c):
    """Beyond the frame the sampled map is clamped; continue it with unit slope so far background stays ordered."""
    return np.where(c < .5, c - .5, 0) + np.where(c > F - .5, c - (F - .5), 0)


def _unfold(x_map, y_map):
    """Where the warp's Jacobian determinant drops below a quarter (a squeeze about to fold), its residual (map minus
    identity) is smoothed and pulled halfway back to the drawing as drawn, until none is left."""
    yy, xx = np.mgrid[0:F, 0:F] + .5
    for _ in range(16):
        jx = np.gradient(x_map); jy = np.gradient(y_map)
        bad = jx[1] * jy[0] - jx[0] * jy[1] < .25
        if not bad.any(): break
        region = ndi.gaussian_filter(ndi.binary_dilation(bad, iterations=3).astype(float), 1.5)
        region = np.clip(region / max(region.max(), 1e-9) * 1.5, 0, 1)
        dx, dy = x_map - xx, y_map - yy
        sx, sy = ndi.gaussian_filter(dx, 2.), ndi.gaussian_filter(dy, 2.)
        keep = 1 - .5 * region
        x_map = xx + keep * (dx * (1 - region) + sx * region); y_map = yy + keep * (dy * (1 - region) + sy * region)
    jx = np.gradient(x_map); jy = np.gradient(y_map)
    return x_map, y_map, float((jx[1] * jy[0] - jx[0] * jy[1]).min())


def field(drawn, rendered, band=None):
    """Backward map (x, y source positions in the drawing frame for every render-frame pixel) and its receipt.
    `band` (pixels) keeps everything deeper than that inside the render as drawn; None moves the whole drawing."""
    yy, xx = np.mgrid[0:F, 0:F] + .5
    before = _iou(drawn, rendered)
    if not drawn.any() or not rendered.any() or before >= AGREE:
        return xx, yy, {'iouBefore': round(before, 4), 'iouAfter': round(before, 4), 'shiftMean': 0., 'warped': False}
    x_map, y_map = _affine(drawn, rendered)
    for _ in range(2):
        x_map, y_map = _pass(drawn, rendered, x_map, y_map, axis=1)
        x_map, y_map = _pass(drawn, rendered, x_map, y_map, axis=0)
    if band:
        # only the outline band moves: deeper than `band` pixels inside the render the drawing stays as drawn
        # the band is at least twice as deep as the local shift, so it is squeezed at most two to one and never folds
        inside = ndi.distance_transform_edt(rendered)
        depth = np.maximum(band, 2 * ndi.gaussian_filter(np.hypot(x_map - xx, y_map - yy), 3.))
        w = ndi.gaussian_filter(np.clip(1 - inside / depth, 0, 1), 1.5)
        x_map = xx + w * (x_map - xx); y_map = yy + w * (y_map - yy)
    x_map, y_map, det = _unfold(x_map, y_map)
    after = _iou(_sample(drawn.astype(float), x_map, y_map) > .5, rendered)
    if after <= before:
        return xx, yy, {'iouBefore': round(before, 4), 'iouAfter': round(before, 4), 'shiftMean': 0., 'warped': False}
    shift = np.hypot(x_map - xx, y_map - yy)[rendered]
    return x_map, y_map, {'iouBefore': round(before, 4), 'iouAfter': round(after, 4),
                          'shiftMean': round(float(shift.mean()), 3), 'shiftMax': round(float(shift.max()), 3),
                          'minJacobian': round(det, 3), 'warped': True}


def warp_texture(texture, x_map, y_map):
    """The opaque texture (any multiple of the frame) resampled through the frame-resolution backward map."""
    rgb = np.asarray(Image.open(texture).convert('RGB')).astype(float)
    k = rgb.shape[0] / F
    # the frame map read at the texture's pixel centres, in frame units
    centres = (np.arange(rgb.shape[0]) + .5) / k
    ty, tx = np.meshgrid(centres, centres, indexing='ij')
    sx, sy = _sample(x_map, tx, ty) + _overflow(tx), _sample(y_map, tx, ty) + _overflow(ty)
    out = np.stack([ndi.map_coordinates(rgb[:, :, c], [sy * k - .5, sx * k - .5], order=1, mode='nearest')
                    for c in range(3)], axis=2)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def register(views, render_dir, tag, band=BAND):
    """Warped textures for every drawing with a render: {view: {'texture': path, ...receipt}}. Each warped texture is
    written beside its drawing's texture with its mirror (the same file flipped, read by the mirrored camera of a
    left-right symmetric prop), named by `tag` (the registered program's digest) so a stale image is never reused."""
    out = {}
    for v in views:
        rendered_path = Path(render_dir) / (v['view'] + '.png')
        if v.get('excluded') or not rendered_path.is_file() or not v.get('texture'):
            continue
        x_map, y_map, receipt = field(_mask(v['path']), _mask(rendered_path), band)
        if not receipt['warped']:
            continue
        source = Path(v['texture'])
        target = source.with_name(source.name.replace('-texture.png', f'-reg{tag}-texture.png'))
        rgb = warp_texture(source, x_map, y_map)
        Image.fromarray(rgb, 'RGB').save(target)
        Image.fromarray(np.ascontiguousarray(rgb[:, ::-1]), 'RGB').save(target.with_name(target.name.replace('-texture.png', '-texture-mirror.png')))
        out[v['view']] = {'texture': str(target), 'band': band, **receipt}
    return out
