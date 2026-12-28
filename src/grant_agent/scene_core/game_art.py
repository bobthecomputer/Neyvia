"""LAYA 2D game art: pixel art, sprite sheets, cut-outs and scans, improved one reversible pixel edit at a time.

Each job is one tool. An image (or a prompt: Neyvia's image route draws the first picture, the only model call) goes in;
LAYA measures crisp facts (palette size, fake-pixel grid, stray pixels, halo pixels, frame jitter, skew angle, paper
noise ...), the shared Scene core judges them with the predicates in manuals/cl/laya-2d.cl and applies one fix at a time,
keeping it only when the findings strictly shrink (a big edit with its clean-ups is kept when it moves toward a
finished asset: errors cleared for warnings, or the opaque background cleared with the shape held). Big edits go before small ones; the loop stops when no edit helps or
the time budget runs out. Writes the result, stages.png (every kept and reverted edit) and receipt.json.

    python -m grant_agent.scene_core.game_art pixel   --image IN.png --out DIR [--size 32] [--colours 16]
    python -m grant_agent.scene_core.game_art sprites --image SHEET.png --out DIR [--rows 2 --columns 4]
    python -m grant_agent.scene_core.game_art cutout  --prompt "a crystal key" --out DIR [--size 256] [--pow2]
    python -m grant_agent.scene_core.game_art scan    --image PHOTO.jpg --out DIR
    python -m grant_agent.scene_core.game_art animate --image HERO.png --action walk --out DIR [--frames 8] [--size 128]

animate is sprites with a character: the image route draws the action as a sheet from the character picture (or a
procedural motion is built from it with no model at all), then the sprites ladder runs with the character as reference:
facing, identity colour, scale, alignment and the engine exports (Godot SpriteFrames, Aseprite JSON).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from . import Adapter, adapter as _adapter, improve, judge, register, transcribe as _transcribe

DOMAIN = 'game-art'
MANUAL = Path(__file__).resolve().parents[3] / 'manuals/cl/laya-2d.cl'
KINDS = ('pixel', 'sprites', 'cutout', 'scan')
MAGENTA = (255, 0, 255)
MOST = 4096 * 4096  # pixels: a scan is worked at this size, other art may have four times as many (about 6 GB of memory)
TILES = {8, 16, 24, 32, 48, 64, 96, 128}  # canvas sides engines cut tiles and sprites at: the room around the figure is meant

# big edits first (each tier is tried before the next); within a tier the predicate order decides
# a fringe is peeled before what is left of the key colour is taken out: recolouring it first would make it part of the figure
TIERS = {
    'pixel': [('pixel.key',), ('pixel.regrid', 'pixel.downscale'), ('pixel.quantize',),
              ('pixel.binarize', 'pixel.despill', 'pixel.despeckle', 'pixel.fill_holes', 'pixel.strays', 'pixel.bumps'),
              ('pixel.outline',), ('pixel.trim',)],
    'sprites': [('sprite.key',), ('sprite.resize',), ('sprite.face_reference', 'sprite.unflip'),
                ('sprite.rescale',), ('sprite.align',), ('sprite.match_reference',), ('sprite.match_colour', 'sprite.palette'),
                ('sprite.defringe',), ('sprite.despill', 'sprite.despeckle', 'sprite.dehaze', 'sprite.binarize'), ('sprite.repack',)],
    'cutout': [('cutout.key',), ('cutout.resize',),
               ('cutout.defringe',), ('cutout.despill', 'cutout.despeckle', 'cutout.dehaze', 'cutout.fill_holes'),
               ('cutout.trim',), ('cutout.bleed', 'cutout.pow2')],
    'scan': [('scan.deskew',), ('scan.crop',), ('scan.clear_edges',), ('scan.flatten',), ('scan.levels',), ('scan.despeckle', 'scan.clean_paper', 'scan.match_fill', 'scan.neutral_paper')],
}
# a big edit can uncover small defects (a key leaves a fringe, a regrid leaves strays, a peeled fringe leaves haze); the loop lets small fixes clean
# up after it and keeps the bundle only when the findings end a strict subset of where they started
BUNDLED = {'pixel.key', 'pixel.regrid', 'pixel.downscale', 'pixel.quantize', 'sprite.key', 'sprite.rescale', 'sprite.align',
           'sprite.resize', 'sprite.face_reference', 'sprite.unflip', 'sprite.match_reference',
           'sprite.palette', 'cutout.key', 'cutout.resize', 'cutout.trim', 'cutout.defringe', 'sprite.defringe', 'scan.deskew', 'scan.crop', 'scan.clear_edges', 'scan.flatten', 'scan.levels'}
SMALL = {'pixel.despill', 'cutout.despill', 'sprite.despill', 'pixel.binarize', 'pixel.despeckle', 'pixel.fill_holes', 'pixel.strays', 'pixel.bumps', 'pixel.outline', 'pixel.trim',
         'pixel.quantize', 'sprite.despeckle', 'sprite.defringe', 'sprite.dehaze', 'sprite.binarize', 'sprite.repack',
         'cutout.despeckle', 'cutout.defringe', 'cutout.dehaze', 'cutout.fill_holes', 'cutout.bleed', 'cutout.trim', 'cutout.pow2',
         'scan.despeckle', 'scan.clean_paper', 'scan.match_fill', 'scan.neutral_paper', 'scan.levels', 'scan.crop'}


def vocabulary():
    return [r for line in MANUAL.read_text(encoding='utf-8').splitlines() if line.startswith('-- @predicate ')
            for r in [json.loads(line[14:])] if DOMAIN in r.get('domains', [])]


# ------------------------------------------------------------------------------------------------ pixels

def load(path):
    """RGBA with 8 bits a channel, the way up the camera says. Pillow turns every grey above 255 white, so a 16-bit scan
    would come out as an empty page: those are scaled down here."""
    from ..image_budget import upright
    try:
        img = upright(Image.open(path))
        img.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as wrong:
        raise SystemExit(f'{path} cannot be read as a picture ({wrong}). Save it as PNG or JPEG and try again.')
    if img.mode[0] in 'IF':
        grey = np.nan_to_num(np.asarray(img).astype(np.float64), posinf=0, neginf=0).clip(0)
        if img.mode[0] == 'F' and grey.max() <= 1:
            grey *= 255
        top = max(float(grey.max()), 65535 if img.mode.startswith('I;') or grey.max() > 255 else 255)
        img = Image.fromarray((grey * 256 / (top + 1)).astype(np.uint8))
    return np.asarray(img.convert('RGBA')).copy()


def save(arr, path):
    Image.fromarray(np.ascontiguousarray(arr.astype(np.uint8)), 'RGBA').save(path, optimize=False)


def lum(img):
    out = img[..., 0].astype(np.float32) / 255 * .299
    for c, share in ((1, .587), (2, .114)):
        out += img[..., c].astype(np.float32) / 255 * share
    return out


def dist(rgb, colour):
    off = np.zeros(rgb.shape[:-1], np.float32)
    for c, value in enumerate(np.asarray(colour, np.float32)):  # one channel at a time: a 4096 px picture is large
        off += (rgb[..., c].astype(np.float32) - value) ** 2
    return np.sqrt(off)


def border_key(img, band=4):
    """The background colour a generated asset sits on: the median of a border band, and how uniform it is."""
    h, w = img.shape[:2]
    strips = np.concatenate([img[:band].reshape(-1, 4), img[-band:].reshape(-1, 4), img[:, :band].reshape(-1, 4), img[:, -band:].reshape(-1, 4)])
    colour = np.median(strips[:, :3], 0)
    uniform = float((dist(strips, colour) < 40).mean())
    opaque = float((strips[:, 3] == 255).mean())
    return tuple(int(c) for c in colour), uniform, opaque


def opaque_background(img):
    _, uniform, opaque = border_key(img)
    return round(uniform, 3) if opaque > .95 and uniform > .8 else 0.0


def key_out(img, colour, lo=28.0, hi=110.0):
    """Key a flat background: near-exact background pixels anywhere, looser ones only where they join the background.
    Partly keyed pixels get a soft alpha and their colour unmixed from the background (no spill)."""
    d = dist(img, colour)
    loose = d < hi
    labels, n = ndimage.label(loose)
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    core_count = ndimage.sum(d < lo, labels, index=np.arange(1, n + 1)) if n else np.array([])
    keep = np.zeros(n + 1, bool)
    keep[border] = True
    keep[1:][core_count >= 12] = True  # enclosed gaps of exact key colour (between an arm and the body) are holes
    keep[0] = False
    region = keep[labels]
    a = np.where(region, np.clip((d - lo) / (hi - lo), 0, 1), 1.0)
    out = img.copy()
    bg = np.asarray(colour, np.float32)
    soft = (a > .02) & (a < 1)
    out[soft, :3] = np.clip((img[soft, :3].astype(np.float32) - (1 - a[soft, None]) * bg) / a[soft, None], 0, 255).round()
    out[..., 3] = np.minimum(img[..., 3], a * 255).round()
    out[a <= .02, :3] = 0
    return out


def solid(img, t=128):
    return img[..., 3] >= t


def body(img, line=None):
    """The solid figure without the line drawn around it: a selection on some frames moves, grows and recolours no figure."""
    mask = solid(img)
    bare = mask & (img[..., :3] != np.asarray(line, np.uint8)).any(-1) if line else mask
    return bare if bare.any() else mask


def edge_band(mask, width=2):
    """Opaque pixels within ``width`` of a transparent pixel or the canvas edge."""
    padded = np.pad(mask, 1, constant_values=False)
    eroded = ndimage.binary_erosion(padded, iterations=width)[1:-1, 1:-1]
    return mask & ~eroded


def interior_colour(img, mask, inset=3, at=...):
    """For every pixel (or those ``at``), the colour of the nearest pixel ``inset`` steps inside the shape (no fringe, no
    spill)."""
    inner = ndimage.binary_erosion(mask, iterations=inset)
    if not inner.any():
        inner = mask
    if not inner.any():
        return img[at][..., :3].astype(np.float32)
    iy, ix = ndimage.distance_transform_edt(~inner, return_distances=False, return_indices=True)
    return img[iy[at], ix[at], :3].astype(np.float32)


def key_mix(img, key, at):
    """How much of the key the pixels ``at`` carry: their position t on the line from the colour just inside the shape
    (0) to the key (1), and their distance off that line. Returns (t, off, inside, d_ref)."""
    inside = interior_colour(img, solid(img), at=at)
    k = np.asarray(key, np.float32)
    seg = k - inside
    d_ref = np.sqrt((seg ** 2).sum(-1))
    rel = img[at][..., :3].astype(np.float32) - inside
    mix = np.clip((rel * seg).sum(-1) / np.maximum(d_ref ** 2, 1e-3), 0, 1)
    off = np.sqrt(((rel - mix[..., None] * seg) ** 2).sum(-1))
    return mix, off, inside, d_ref


def halo_mask(img, key):
    """Fringe pixels: edge pixels mixed with the background colour, i.e. lying at least 12% of the way from the colour
    just inside them toward the key and close to that line (so a deliberate rim colour is not mistaken for one)."""
    mask = img[..., 3] > 0
    band = edge_band(mask, 2)
    if key is None or not band.any():
        return band & False, int(band.sum())
    mix, off, _, d_ref = key_mix(img, key, band)
    halo = np.zeros(band.shape, bool)
    halo[band] = (d_ref > 80) & (mix > .12) & (off < np.maximum(30, .3 * d_ref * mix + 20))
    return halo, int(band.sum())


def defringe(img, key, passes=4):
    """A fringe wider than the edge band shows again under the peeled one, so it takes a few passes."""
    out, n = img, 0
    for _ in range(passes):
        halo, _ = halo_mask(out, key)
        if not halo.any():
            break
        n += int(halo.sum())
        mix, _, inside, _ = key_mix(out, key, halo)
        out = out.copy()
        out[halo, :3] = inside
        out[halo, 3] = (out[halo, 3] * (1 - mix)).round()
        opened = pinholes(out) & ~pinholes(img)  # thinning the fringe must never open a hole inside the shape
        out[..., 3][opened] = img[..., 3][opened]
    return out, n


def hsv(rgb):
    c = rgb.astype(np.float32) / 255
    mx, mn = c.max(-1), c.min(-1)
    d = mx - mn + 1e-9
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    h = np.where(mx == r, (g - b) / d % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
    return h, np.where(mx > 0, (mx - mn) / (mx + 1e-9), 0), mx


LUMA = np.array([.299, .587, .114], np.float32)


def key_tint(img, key, width=3):
    """Edge pixels tinted by the key: in the outer ``width`` px, how much more key-coloured chroma a pixel has than
    the colour just inside the shape would have at the same brightness (a painted outline gone purple on magenta).
    Returns (that band, and for its pixels the tint in 0..255 units and the expected clean colour)."""
    vis = img[..., 3] > 16
    band = edge_band(vis, width)
    p = img[band][:, :3].astype(np.float32)
    ins = interior_colour(img, solid(img), inset=width + 1, at=band)
    lp, li = (p * LUMA).sum(-1, keepdims=True), (ins * LUMA).sum(-1, keepdims=True)
    expect = np.clip(ins * lp / np.maximum(li, 1), 0, 255)
    k = np.asarray(key, np.float32)
    kc = k - (k * LUMA).sum()
    kc /= np.linalg.norm(kc) + 1e-6
    # the pixel's own colour must lean toward the key too: a grey outline next to green moss is "less green", which
    # also points at magenta, but carries no key
    own = (p - lp) @ kc
    return band, np.where(own > 10, np.minimum((p - expect) @ kc, own), 0), expect


def spill_mask(img, key, parts=False):
    """Visible pixels (soft edges included) still carrying the key colour: hue within 20 degrees of it, saturated and
    bright. Half-transparent edge pixels count: in-engine they draw a key-coloured rim over any backdrop."""
    m = img[..., 3] > 16
    none = np.zeros(m.shape, bool)
    if key is None or not m.any():
        return (none, none) if parts else none
    kh, ks, _ = hsv(np.asarray(key, np.uint8)[None, None])
    if ks[0, 0] < .5:  # a grey or white backdrop has no hue to spill
        return (none, none) if parts else none
    hue = m.copy()
    for y in range(0, len(img), 256):
        h, s, v = hsv(img[y:y + 256, :, :3])
        hue[y:y + 256] &= (np.abs((h - kh[0, 0] + 180) % 360 - 180) < 20) & (s > .3) & (v > .3)
    band, tint, _ = key_tint(img, key)
    tinted = none.copy()
    tinted[band] = tint > 14
    tinted &= m & ~hue
    return (hue, tinted) if parts else hue | tinted


SCREENS = ((120, 25), (300, 12))  # the hues art is keyed from, and how far real ones stray: painted green screens vary, magenta is exact


def rim_key(img):
    """The screen colour a badly keyed figure still wears, read from its rim: a pure green or magenta line that runs
    around the whole figure on pixels whose inside has another colour. A leaf, a stem or a dark purple outline is none
    of these. Returns (colour or None, whether the line may as well be drawn): a screen leaves pixels mixed with the
    figure, so a line in one exact colour can be a selection or highlight outline."""
    seen = img[..., 3] > 16
    if seen.all() or not seen.any():
        return None, False
    x0, y0, x1, y1 = bbox(seen)
    img, seen = img[y0:y1, x0:x1], seen[y0:y1, x0:x1]
    long_side = max(seen.shape)
    width = max(2, min(3, long_side // 64), long_side // 200)
    inner = ndimage.binary_erosion(solid(img), iterations=width + 1)
    if not inner.any():
        return None, False
    # only the pixels of the rim are looked at: a hue for every pixel of a 4096 px picture takes a gigabyte
    band = np.nonzero(edge_band(seen, width))
    iy, ix = (axis[band] for axis in ndimage.distance_transform_edt(~inner, return_distances=False, return_indices=True))
    body = np.hypot(band[0] - iy, band[1] - ix) <= 2 * width + 3  # a stem or a tip thinner than a rim says nothing about a rim
    line = edge_band(seen, 1)[band]
    if (line & body).sum() < .4 * line.sum():
        return None, False
    ys, xs = (axis[line & body] for axis in band)
    quarter = (ys > ys.mean()) * 2 + (xs > xs.mean())
    rim = img[band][:, :3]
    (h, s, v), (inside_h, inside_s, _) = hsv(rim), hsv(img[iy, ix, :3])
    found, drawn, best = None, False, .35
    for hue, stray in SCREENS:
        def off(angle):
            return np.abs((angle - hue + 180) % 360 - 180)
        worn = body & (off(h) < 25) & (s > .45) & (v > .35) & ~((off(inside_h) < 45) & (inside_s > .2))
        if not worn.any():
            continue
        where = np.zeros(seen.shape, bool)
        where[band] = worn
        near = ndimage.binary_dilation(where, iterations=2)[ys, xs]
        px = rim[worn].astype(np.int16)
        chroma = px.max(1) - px.min(1)
        key = np.median(px[chroma >= np.sort(chroma)[::-1][(len(chroma) - 1) // 10]], 0).astype(np.uint8)
        kh, ks, kv = (float(c[0]) for c in hsv(key[None]))
        share = float(near.mean())
        if (share > best and ks >= .83 and kv >= .6 and off(kh) <= stray
                and all((quarter == q).any() and near[quarter == q].mean() >= .15 for q in range(4))):
            found, best = tuple(int(c) for c in key), share
            # a drawn line that was smoothed is still one colour in its half-clear pixels
            alpha, off_key = img[band][worn][:, 3], np.abs(px - key.astype(np.int16)).max(1)
            soft = (alpha > 64) & (alpha < 250)
            drawn = bool((off_key[soft] <= 6).mean() >= .8 if soft.mean() >= .15 else (off_key == 0).mean() >= .95)
    return found, drawn


def without_rim(img, key):
    """The figure without the screen colour its edge still wears: what the guards compare an edit with."""
    if not key:
        return img
    out = img.copy()
    worn = edge_band(img[..., 3] > 16, max(4, max(img.shape[:2]) // 200)) & (dist(img[..., :3], key) < 90)
    out[worn] = 0
    return out


def despill(img, key, pixel=False, passes=4):
    """Pixel art: a key-hued run joined to clear space becomes clear (key showing through a gap), other key-hued
    pixels take the nearest clean colour. Tinted edge pixels take the inside colour at their own brightness; key-hued
    pixels further in lose the hue (brightness kept). Repeats, because opening a gap makes a new edge."""
    out, total = img, 0
    for _ in range(passes):
        out, n = _despill_once(out, key, pixel)
        if not n:
            break
        total += n
    return out, total


def _despill_once(img, key, pixel):
    hue, tinted = spill_mask(img, key, parts=True)
    mask = hue | tinted
    out = img.copy()
    if not mask.any():
        return out, 0
    if pixel:
        # only key-hued runs that reach clear space are see-through gaps; a tinted edge pixel is art and is recoloured
        labels, n = ndimage.label(hue)
        clear = ndimage.binary_dilation(~solid(img))
        touching = np.unique(labels[clear & mask])
        gap = np.isin(labels, touching[touching > 0])
        out[gap] = 0
        rest = hue & ~gap
        if rest.any():
            out = fill_from_neighbours(out, rest)
        if tinted.any():
            band, _, expect = key_tint(img, key)
            out[tinted, :3] = expect[tinted[band]].round()
    else:
        # edge pixels take the inside colour at their own brightness; key-hued pixels further in lose the hue
        band, tint, expect = key_tint(img, key)
        edge = np.zeros(mask.shape, bool)
        edge[band] = tint > 14
        edge &= mask
        deep = mask & ~edge
        rgb = out[deep, :3].astype(np.float32)
        out[deep, :3] = np.clip((rgb * LUMA).sum(-1, keepdims=True) * .85 + rgb * .15, 0, 255).round()
        out[edge, :3] = expect[edge[band]].round()
    return out, int(mask.sum())


def islands(img, share):
    """Small separate bits (specks) and the main shapes: components under ``share`` of the largest one."""
    mask = solid(img)
    labels, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if n <= 1:
        return np.zeros_like(mask), 0
    sizes = ndimage.sum(mask, labels, index=np.arange(1, n + 1))
    small = sizes < max(2, share * sizes.max())
    return np.isin(labels, np.nonzero(small)[0] + 1), int(small.sum())


def haze(img):
    faint = (img[..., 3] > 0) & (img[..., 3] < 40)
    if not faint.any():
        return faint
    far = ndimage.distance_transform_edt(~solid(img)) > 3
    return faint & far


def pinholes(img, share=.0005):
    clear = ~solid(img)
    labels, n = ndimage.label(clear)
    if n == 0:
        return np.zeros_like(clear)
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    sizes = ndimage.sum(clear, labels, index=np.arange(1, n + 1))
    limit = max(1, share * solid(img).sum())
    holes = [i + 1 for i, s in enumerate(sizes) if s <= limit and i + 1 not in border]
    return np.isin(labels, holes)


def fill_from_neighbours(img, mask):
    out = img.copy()
    if mask.any():
        keep = ~mask & solid(img)
        if keep.any():
            _, (iy, ix) = ndimage.distance_transform_edt(~keep, return_indices=True)
            out[mask] = img[iy[mask], ix[mask]]
            out[..., 3][mask] = 255
    return out


def bbox(mask):
    ys, xs = np.nonzero(mask.any(1))[0], np.nonzero(mask.any(0))[0]
    if not len(ys):
        return None
    return int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1


def crop_mask(mask):
    x0, y0, x1, y1 = bbox(mask)
    return mask[y0:y1, x0:x1]


def pow2(v):
    return 1 << (int(v) - 1).bit_length()


def margin_excess(img, pad, square2=False):
    """Clear canvas beyond the pad around the subject, as a share of the long side. With ``square2`` the canvas may be
    the next power of two around subject plus pad, so only space beyond that counts."""
    box = bbox(solid(img))
    if box is None:
        return 0.0
    h, w = img.shape[:2]
    x0, y0, x1, y1 = box
    if square2:
        extra = max(0, w - pow2(x1 - x0 + 2 * pad)) + max(0, h - pow2(y1 - y0 + 2 * pad))
    else:
        extra = max(0, x0 - pad) + max(0, y0 - pad) + max(0, w - x1 - pad) + max(0, h - y1 - pad)
    return round(extra / max(h, w), 4)


def on_tile(img):
    return set(img.shape[:2]) <= TILES


def trim(img, pad, square2=False):
    box = bbox(solid(img))
    if box is None:
        return img, (0, 0)
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    cw, ch = (pow2(bw), pow2(bh)) if square2 else (bw, bh)
    ox, oy = (cw - bw) // 2 + pad, (ch - bh) // 2 + pad
    out = np.zeros((ch, cw, 4), np.uint8)
    out[oy:oy + y1 - y0, ox:ox + x1 - x0] = img[y0:y1, x0:x1]
    return out, (x0 - ox, y0 - oy)


def bleed_share(img):
    clear = img[..., 3] == 0
    mask = solid(img)
    if not mask.any() or not clear.any():
        return 0.0
    ys, xs = np.nonzero(clear & ndimage.binary_dilation(mask, iterations=5))
    iy, ix = (axis[ys, xs] for axis in ndimage.distance_transform_edt(~mask, return_distances=False, return_indices=True))
    near = np.hypot(ys - iy, xs - ix) <= 3
    if not near.any():
        return 0.0
    diff = np.abs(img[ys, xs, :3].astype(np.int16) - img[iy, ix, :3].astype(np.int16)).max(-1)
    return round(float((diff[near] > 24).mean()), 4)


def bleed(img):
    """Colour under fully transparent pixels = the nearest solid colour, so bilinear filtering and mipmaps never pull
    a dark or background-coloured fringe into the edge (Unity's alpha-is-transparency, Godot's fix alpha border)."""
    mask = solid(img)
    out = img.copy()
    if mask.any():
        iy, ix = ndimage.distance_transform_edt(~mask, return_distances=False, return_indices=True)
        clear = img[..., 3] == 0
        out[clear, :3] = img[iy[clear], ix[clear], :3]
    return out


def colours(img):
    px = img[solid(img)][:, :3]
    if not len(px):
        return 0
    return int(len(np.unique(px.astype(np.uint32) @ np.array([65536, 256, 1], np.uint32))))


def to_lab(rgb):
    c = np.asarray(rgb, np.float64) / 255
    c = np.where(c > .04045, ((c + .055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ np.array([[.4124, .2126, .0193], [.3576, .7152, .1192], [.1805, .0722, .9505]]) / [.9505, 1, 1.089]
    f = np.where(xyz > .008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def palette_of(px, k):
    """k colours for these pixels: k-means in Lab, weighted by pixel count, started from maximin picks so a small
    accent (a lantern glow, eyes, a flower) keeps its own colour instead of being averaged away."""
    codes = px.astype(np.uint32) @ np.array([65536, 256, 1], np.uint32)
    uniq, counts = np.unique(codes, return_counts=True)
    cols = np.stack([(uniq >> 16) & 255, (uniq >> 8) & 255, uniq & 255], 1).astype(np.uint8)
    if len(cols) <= k:
        return cols
    if len(cols) > 20000:  # bound the work: the most used colours
        keep = np.argsort(-counts, kind='stable')[:20000]
        cols, counts = cols[keep], counts[keep]
    lab = to_lab(cols)
    w = counts.astype(np.float64)
    centres = [int(np.argmax(w))]
    d = ((lab - lab[centres[0]]) ** 2).sum(1)
    for _ in range(int(k) - 1):
        pick = int(np.argmax(np.sqrt(d) * np.minimum(1, w / 3)))
        centres.append(pick)
        d = np.minimum(d, ((lab - lab[pick]) ** 2).sum(1))
    c = lab[centres].copy()
    for _ in range(12):
        lbl = ((lab[:, None] - c[None]) ** 2).sum(-1).argmin(1)
        for j in range(len(c)):
            sel = lbl == j
            if sel.any():
                c[j] = (lab[sel] * w[sel, None]).sum(0) / w[sel].sum()
    lbl = ((lab[:, None] - c[None]) ** 2).sum(-1).argmin(1)
    # each palette entry is a real colour of the art: the most used member near its cluster's centre
    pal = []
    for j in range(len(c)):
        sel = np.nonzero(lbl == j)[0]
        if len(sel):
            # rounded and stable: two colours equally near are a tie, so every computer picks the same one
            near = sel[np.argsort(((lab[sel] - c[j]) ** 2).sum(1).round(6), kind='stable')[:max(1, len(sel) // 4)]]
            pal.append(cols[near[np.argmax(w[near])]])
    return np.unique(np.array(pal, np.uint8), axis=0)


def quantize(img, k, palette=None):
    """Opaque pixels to at most k colours (perceptual k-means, accents kept), no dither. With ``palette``, map to it."""
    out = img.copy()
    mask = solid(img)
    px = img[mask][:, :3]
    if not len(px):
        return out, np.zeros((0, 3), np.uint8)
    if palette is None:
        palette = palette_of(px, k)
    pal = to_lab(palette)
    lab = to_lab(px)
    best = np.empty(len(px), np.int64)
    for s in range(0, len(px), 65536):
        best[s:s + 65536] = ((lab[s:s + 65536, None, :] - pal[None]) ** 2).sum(-1).argmin(1)
    out[mask, :3] = palette[best]
    return out, palette


def premultiplied_resize(img, size, method=Image.BOX):
    full = img[..., 3].astype(np.float32)
    alpha = np.asarray(Image.fromarray(full).resize(size, method))
    a, a2 = full / 255, np.clip(alpha / 255, 1e-6, 1)
    out = np.empty((*alpha.shape, 4), np.uint8)
    out[..., 3] = np.clip(alpha.round(), 0, 255)
    for c in range(3):
        chan = np.asarray(Image.fromarray(img[..., c].astype(np.float32) * a).resize(size, method))
        out[..., c] = np.clip(np.where(alpha > .5, chan / a2, 0).round(), 0, 255)
    return out


# ------------------------------------------------------------------------------------------------ pixel-art eyes

def _period(profile, low=3, high=80):
    """Block size of fake pixels along one axis: autocorrelation of the colour-change profile, then a fractional
    period and phase that put grid lines on the change peaks. Returns (period, phase, strength)."""
    n = len(profile)
    if n < 4 * low:
        return 0.0, 0.0, 0.0
    p = profile - ndimage.uniform_filter1d(profile, 31)
    p = np.clip(p, 0, None)
    if p.max() <= 0:
        return 0.0, 0.0, 0.0
    ac = np.correlate(p, p, 'full')[n - 1:]
    ac = ac / (ac[0] + 1e-9)
    high = min(high, n // 4)
    if high <= low:
        return 0.0, 0.0, 0.0
    seg = ac[low:high + 1]
    peaks = [i + low for i in range(1, len(seg) - 1) if seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1]]
    if not peaks:
        return 0.0, 0.0, 0.0
    top = max(ac[i] for i in peaks)
    lag = next(i for i in peaks if ac[i] >= .6 * top)
    best = (-1.0, float(lag), 0.0)
    smooth = ndimage.uniform_filter1d(p, 3)
    for period in np.arange(lag - .6, lag + .61, .05):
        k = np.arange(0, n / period + 1)
        for phase in np.arange(0, period, .25):
            idx = np.round(phase + k * period).astype(int)
            idx = idx[(idx >= 0) & (idx < n)]
            score = smooth[idx].mean() if len(idx) else 0
            if score > best[0]:
                best = (score, float(period), float(phase))
    return best[1], best[2], float(ac[lag])


def _fit(profile, period):
    """Best phase of a grid with this period on one change profile, and how well its lines sit on the peaks."""
    n = len(profile)
    k = np.arange(0, n / period + 1)
    best = (-1.0, 0.0)
    for phase in np.arange(0, period, .25):
        idx = np.round(phase + k * period).astype(int)
        idx = idx[(idx >= 0) & (idx < n)]
        score = profile[idx].mean() if len(idx) else 0
        if score > best[0]:
            best = (score, float(phase))
    return best


def grid(img):
    """Fake pixels are square: one period for both axes, fitted on both change profiles together; a phase per axis."""
    h, w = img.shape[:2]
    px, py = np.zeros(w - 1), []
    for y in range(0, h, 256):  # in strips: the whole picture as numbers takes 16 times its size
        f = img[y:y + 257].astype(np.int16)
        px += np.abs(np.diff(f[:256], axis=1)).sum((0, 2))
        py.append(np.abs(np.diff(f, axis=0)).sum((1, 2)))
    px, py = px / h, np.concatenate(py) / w
    gx, gy = _period(px), _period(py)
    if gx[0] < 2 or gy[0] < 2:
        return {'x': gx, 'y': gy}
    prof = []
    for p in (px, py):
        q = np.clip(p - ndimage.uniform_filter1d(p, 31), 0, None)
        q = ndimage.uniform_filter1d(q, 3)
        prof.append(q / (q.mean() + 1e-9))
    best = (-1.0, 0.0, 0.0, 0.0)
    for period in np.arange(min(gx[0], gy[0]) - .8, max(gx[0], gy[0]) + .81, .05):
        (sx, phx), (sy, phy) = _fit(prof[0], period), _fit(prof[1], period)
        if sx + sy > best[0]:
            best = (sx + sy, float(period), phx, phy)
    _, period, phx, phy = best
    return {'x': (period, phx, gx[2]), 'y': (period, phy, gy[2])}


def steps(img):
    """Across, then down: the pixels, their colour as one number, and where it differs from the next pixel's."""
    for px in (img, img.transpose(1, 0, 2)):
        px = np.ascontiguousarray(px)
        one = np.where(px[..., 3] == 0, 0, px.view(np.uint32)[..., 0])
        yield px, one, one[:, 1:] != one[:, :-1]


def whole_grid(img):
    """The grid of art enlarged by a whole number without smoothing: every colour change lies on it, at any picture
    size; over 256 px a few stray pixels may lie beside it, but no small sprite. A few straight lines can share a grid by
    chance, so it takes six changes each way."""
    lines = [step.sum(0) for _, _, step in steps(img)]
    at = [np.flatnonzero(n) for n in lines]
    if min(map(len, at)) < 6:
        return None
    step = int(np.gcd.reduce(np.concatenate([np.diff(a) for a in at])))
    if step > 1:
        return {axis: (float(step), float(a[0] % step), 1.0) for axis, a in zip('xy', at)}
    for step in range(80, 1, -1) if max(img.shape[:2]) > 256 else ():
        phases = [max(range(step), key=lambda p: n[p::step].sum()) for n in lines]
        beside = [np.where(np.arange(len(n)) % step == p, 0, n) for n, p in zip(lines, phases)]
        if all(off.max() <= 2 and off.sum() <= .06 * n.sum() for off, n in zip(beside, lines)):
            return {axis: (float(step), float(p), 1.0) for axis, p in zip('xy', phases)}
    return None


def off_blocks(img, g):
    """How much changes inside the blocks of a grid, against the step from block to block: near 0 for enlarged pixels,
    toward 1 and over it when the grid is only a spacing in the drawing. The rim of a block is left out (smoothing)."""
    at = []
    for axis, n in (('y', img.shape[0]), ('x', img.shape[1])):
        size, phase, _ = g[axis]
        where = (np.arange(n) - phase - .5) / size
        block = np.floor(where)
        inner = np.nonzero(np.abs(where - block - .5) < .25)[0]
        first, last = block.min(), block.max()
        centre = np.clip(np.round(phase + .5 + (np.arange(first, last + 1) + .5) * size), 0, n - 1).astype(int)
        at.append((inner, centre[(block[inner] - first).astype(int)], centre))
    (ys, own_y, rows), (xs, own_x, columns) = at

    def cut(y, x):
        px = img[np.ix_(y, x)].astype(np.int16)
        px[px[..., 3] == 0] = 0
        return px
    blocks = cut(rows, columns)
    step = (np.abs(np.diff(blocks, axis=0)).mean() + np.abs(np.diff(blocks, axis=1)).mean()) / 2 if min(blocks.shape[:2]) > 1 else 0
    return float(np.abs(cut(ys, xs) - cut(own_y, own_x)).mean() / max(step, 1e-3))


def own_size(img):
    """Whether art over 256 px is pixel art at its own size: few exact colours, hard edges, shapes that move on by single
    pixels. False: painted. None: hard pixels, but it may be painted art stored with few colours, or enlarged by an uneven
    factor. Asked once, of the picture as it came: an edit makes no painting native."""
    if ((img[..., 3] > 0) & (img[..., 3] < 255)).any() or colours(img) > 256:
        return False
    changes, blends, runs, sides = 0, 0, [], []
    for px, one, step in steps(img):
        changes += int(step.sum())
        still = np.flatnonzero(np.concatenate([[True], ~step.any(0), [True]]))
        runs.append(int(np.diff(still).max()) - 1)
        ys, xs = np.nonzero(step[:, 1:] & step[:, :-1])
        left, own, right = px[ys, xs], px[ys, xs + 1], px[ys, xs + 2]
        blends += int(((own >= np.minimum(left, right)) & (own <= np.maximum(left, right))).all(1)[(left[:, 3] > 0) & (right[:, 3] > 0)].sum())
        every = max(1, len(px) // 1024)  # enough lines to know the shades by
        ys, xs = np.nonzero(step[::every])
        left, right = px[::every][ys, xs], px[::every][ys, xs + 1]
        near = (np.abs(left.astype(np.int16) - right).max(1) <= 16)
        sides += [(one[::every][ys, xs], near), (one[::every][ys, xs + 1], near)]
    if not changes or blends >= .3 * changes:
        return False
    # paint leaves most of its colours beside a shade nearly their own; pixel art does so in a sky or in stepped light, up
    # to about .45 of them
    shades, which = np.unique(np.concatenate([code for code, _ in sides]), return_inverse=True)
    near = np.bincount(which, np.concatenate([near for _, near in sides]))
    share = (near >= .5 * np.bincount(which)).mean()
    if share >= .25:
        return False if share >= .5 and len(shades) > 64 else None
    # an uneven factor doubles a line every few lines; shapes drawn pixel by pixel change on many lines in a row
    return True if min(runs) >= 12 else None


def fake_pixel(img, own):
    """(block size or 0, its grid). ``own`` is what own_size said of the picture as it came."""
    g = whole_grid(img)
    if g is None and own is False and max(img.shape[:2]) > 256:  # too few blocks to hunt an uneven grid in a smaller sprite
        g = grid(img)
        (px, _, sx), (py, _, sy) = g['x'], g['y']
        # sprites side by side repeat like blocks do: a grid counts only when its blocks are plain inside, but for the
        # noise a picture of few colours does not have
        if min(px, py) < 2 or min(sx, sy) < .25 or off_blocks(img, g) >= (.8 if colours(img) > 256 else .1):
            g = None
    return (round((g['x'][0] + g['y'][0]) / 2, 2), g) if g else (0.0, None)


def regrid(img, g):
    """Sample each fake pixel at its centre (the pixel nearest the cell's median colour), giving the native image."""
    (px, phx, _), (py, phy, _) = g['x'], g['y']
    h, w = img.shape[:2]
    # the profile index i is the change between pixel i and i+1, so a grid line sits at phase + 1
    xs = np.arange(phx + 1 - px * np.ceil((phx + 1) / px), w + px, px)
    ys = np.arange(phy + 1 - py * np.ceil((phy + 1) / py), h + py, py)
    # only whole cells: a part cell at the border samples the image's own edge line, not art
    xs, ys = xs[(xs >= -px * .25) & (xs + px * .75 <= w)], ys[(ys >= -py * .25) & (ys + py * .75 <= h)]
    out = np.zeros((len(ys), len(xs), 4), np.uint8)
    for j, y0 in enumerate(ys):
        a0 = max(0, int(round(y0 + py * .25)))
        a1 = min(h, max(int(round(y0 + py * .75)), a0 + 1))
        for i, x0 in enumerate(xs):
            b0 = max(0, int(round(x0 + px * .25)))
            b1 = min(w, max(int(round(x0 + px * .75)), b0 + 1))
            cell = img[a0:a1, b0:b1].reshape(-1, 4)
            if not len(cell):
                continue
            med = np.median(cell.astype(np.float32), 0)
            out[j, i] = cell[((cell.astype(np.float32) - med) ** 2).sum(-1).argmin()]
    region = (float(xs[0]) / w, float(ys[0]) / h, float(xs[-1] + px) / w, float(ys[-1] + py) / h)
    return out, region


def neighbours8(img):
    h, w = img.shape[:2]
    p = np.pad(img, ((1, 1), (1, 1), (0, 0)))
    return [p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]


def strays(img, contrast=48):
    """Isolated low-contrast pixels: no neighbour shares the colour, yet one is close to it (noise, not a highlight)."""
    mask = solid(img)
    rgb = img[..., :3].astype(np.int32)
    same = np.zeros(mask.shape, bool)
    near = np.full(mask.shape, 1e9, np.float32)
    best = np.zeros_like(img)
    for nb in neighbours8(img):
        ok = nb[..., 3] >= 128
        d = np.sqrt(((nb[..., :3].astype(np.int32) - rgb) ** 2).sum(-1).astype(np.float32))
        same |= ok & (d == 0)
        closer = ok & (d < near)
        near = np.where(closer, d, near)
        best[closer] = nb[closer]
    stray = mask & ~same & (near < contrast)
    return stray, best


def bumps(img):
    """One-pixel stubs sticking out of a flat edge and one-pixel bites into one. A line end or a narrow crevice is not
    a bump: the pixels beside the open side must continue the flat edge."""
    m = solid(img)
    p = np.pad(m, 1)
    n, s, w, e = p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]
    nw, ne, sw, se = p[:-2, :-2], p[:-2, 2:], p[2:, :-2], p[2:, 2:]
    n4 = n.astype(int) + s + w + e
    # stub: one 4-neighbour (its base) and both pixels beside the base solid
    stub = m & (n4 == 1) & ((s & sw & se) | (n & nw & ne) | (w & nw & sw) | (e & ne & se))
    # bite: three solid 4-neighbours and both diagonals on the open side clear
    bite = ~m & (n4 == 3) & ((~s & ~sw & ~se) | (~n & ~nw & ~ne) | (~w & ~nw & ~sw) | (~e & ~ne & ~se))
    return stub, bite


def outline_gap(img):
    m = solid(img)
    edge = edge_band(m, 1)
    if edge.sum() < 8:
        return 0.0, edge, None
    inside = interior_colour(img, m, 2)
    li = (inside * [.299, .587, .114]).sum(-1) / 255
    le = lum(img)
    dark = (le < .6 * li) | (le < .14)
    # one exact colour around the whole figure, another inside: an outline of its own (a sticker, a selection)
    tone = np.median(img[edge][:, :3], 0)
    if ((img[edge][:, :3] == tone).all(1) & (np.abs(inside[edge] - tone).max(1) > 24)).mean() >= .8:
        return 0.0, edge & False, li
    return round(1 - float(dark[edge].mean()), 4), edge & ~dark, li


def drift(img, ref, region):
    """Colour drift, silhouette agreement and lost colour (share of pixels moved over 35 in Lab: an accent averaged
    away) against the reference subject, resampled to this canvas."""
    if ref is None:
        return 0.0, 1.0, 0.0
    rh, rw = ref.shape[:2]
    x0, y0, x1, y1 = region
    # the region may reach past the reference (a grid line outside the canvas, a pow2 pad): pad with clear pixels
    crop = crop_cell(ref, (int(round(x0 * rw)), int(round(y0 * rh)), int(round(x1 * rw)), int(round(y1 * rh))), None)
    if crop.size == 0:
        return 1.0, 0.0, 1.0
    h, w = img.shape[:2]
    small = premultiplied_resize(crop, (w, h))
    a, b = solid(small), solid(img)
    union = (a | b).sum()
    iou = float((a & b).sum() / union) if union else 1.0
    both = a & b
    if not both.any():
        return 1.0, round(iou, 4), 1.0
    was, now = small[both, :3], img[both, :3]
    err = float(np.abs(was.astype(np.int16) - now).mean() / 255)
    far = sum(int((np.sqrt(((to_lab(was[i:i + 500000]) - to_lab(now[i:i + 500000])) ** 2).sum(-1)) > 35).sum())
              for i in range(0, len(was), 500000)) / len(was)
    return round(err, 4), round(iou, 4), round(far, 4)


# ------------------------------------------------------------------------------------------------ scan eyes

def otsu(values):
    hist, edges = np.histogram(values, 256, (0, 1))
    w = np.cumsum(hist)
    m = np.cumsum(hist * (edges[:-1] + edges[1:]) / 2)
    total, mean = w[-1], m[-1]
    between = (mean * w - m * total) ** 2 / np.maximum(w * (total - w), 1)
    return float(edges[np.argmax(between)])


def paper_mask(img):
    """The page: bright and unsaturated (a wooden or coloured desk is darker or more saturated), largest piece, holes
    filled (the drawing is inside it)."""
    most, least = (f(-1).astype(np.float32) / 255 for f in (img[..., :3].max, img[..., :3].min))
    l = ndimage.gaussian_filter(lum(img) - .6 * ((most - least) / (most + 1e-9)), 3)
    lo, span = float(l.min()), float(np.ptp(l)) or 1.0
    t = otsu(((l[::4, ::4] - lo) / span).ravel()) * span + lo
    m = l > t
    labels, n = ndimage.label(m)
    if not n:
        return m, t
    sizes = ndimage.sum(m, labels, index=np.arange(1, n + 1))
    paper = ndimage.binary_fill_holes(labels == (np.argmax(sizes) + 1))
    return paper, t


def min_rect_angle(mask):
    """Rotation of the smallest rectangle around a shape (rotating calipers on its hull), in degrees in [-45, 45]."""
    from scipy.spatial import ConvexHull
    ys, xs = np.nonzero(mask[::2, ::2])
    pts = np.stack([xs, ys], 1).astype(np.float64) * 2
    if len(pts) < 10:
        return 0.0
    hull = pts[ConvexHull(pts).vertices]
    best = (np.inf, 0.0)
    for i in range(len(hull)):
        e = hull[(i + 1) % len(hull)] - hull[i]
        ang = np.arctan2(e[1], e[0])
        c, s = np.cos(-ang), np.sin(-ang)
        r = hull @ np.array([[c, s], [-s, c]])
        area = np.ptp(r[:, 0]) * np.ptp(r[:, 1])
        if area < best[0]:
            best = (area, np.degrees(ang))
    a = (best[1] + 45) % 90 - 45
    return float(a)


def page_sides(paper):
    """Fit a straight line to each side of the page where its edge is seen (not along the frame); a side that runs
    off the frame is the frame's own edge. Returns {side: (point, direction, found)} and the corners TL, TR, BR, BL."""
    h, w = paper.shape
    smooth = ndimage.gaussian_filter(paper.astype(np.float32), 2)
    gy, gx = np.gradient(smooth)
    edge = paper & ~ndimage.binary_erosion(paper)
    edge[:4], edge[-4:], edge[:, :4], edge[:, -4:] = False, False, False, False
    ys, xs = np.nonzero(edge)
    sides = {}
    if len(ys):
        ang = np.degrees(np.arctan2(gy[ys, xs], gx[ys, xs]))  # the normal points into the page
        groups = {'left': np.abs(ang) < 40, 'top': np.abs(ang - 90) < 40, 'right': np.abs(np.abs(ang) - 180) < 40,
                  'bottom': np.abs(ang + 90) < 40}
        rng = np.random.default_rng(7)
        for side, sel in groups.items():
            pts = np.stack([xs[sel], ys[sel]], 1).astype(np.float64)
            if len(pts) < 60:
                continue
            # RANSAC: the straight run of the page edge wins over a pen, a shadow or a dog-ear on it
            best = None
            for _ in range(300):
                a, b = pts[rng.choice(len(pts), 2, replace=False)]
                d = b - a
                if np.hypot(*d) < 20:
                    continue
                n = np.array([-d[1], d[0]]) / np.hypot(*d)
                inl = np.abs((pts - a) @ n) < 2.5
                if best is None or inl.sum() > best.sum():
                    best = inl
            if best is None or best.sum() < 60:
                continue
            q = pts[best]
            c = q.mean(0)
            u = np.linalg.svd(q - c, full_matrices=False)[2][0]
            if np.ptp(q @ u) > .3 * (h if side in ('left', 'right') else w):
                sides[side] = (c, u, True)
    frame = {'left': (np.array([0., h / 2]), np.array([0., 1.])), 'right': (np.array([w - 1., h / 2]), np.array([0., 1.])),
             'top': (np.array([w / 2, 0.]), np.array([1., 0.])), 'bottom': (np.array([w / 2, h - 1.]), np.array([1., 0.]))}
    for side, (c, u) in frame.items():
        sides.setdefault(side, (c, u, False))

    def meet(a, b):
        (p1, d1, _), (p2, d2, _) = sides[a], sides[b]
        m = np.array([d1, -d2]).T
        if abs(np.linalg.det(m)) < 1e-6:
            return None
        s = np.linalg.solve(m, p2 - p1)
        return p1 + s[0] * d1
    corners = [meet('top', 'left'), meet('top', 'right'), meet('bottom', 'right'), meet('bottom', 'left')]
    return sides, corners


def side_tilt(sides):
    """Largest angle between a seen page side and its axis, in degrees."""
    worst = 0.0
    for side, (_, u, found) in sides.items():
        if not found:
            continue
        a = np.degrees(np.arctan2(u[1], u[0]))
        target = 90 if side in ('left', 'right') else 0
        worst = max(worst, abs((a - target + 90) % 180 - 90))
    return worst


def homography(src, dst):
    a = []
    for (x, y), (u, v) in zip(src, dst):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    hvec = np.linalg.solve(np.array(a), np.array(dst, np.float64).ravel())
    return np.append(hvec, 1).reshape(3, 3)


def rectify(img, corners, fill):
    """Warp the page quad to an upright rectangle (bilinear, inverse mapping)."""
    tl, tr, br, bl = [np.asarray(c, np.float64) for c in corners]
    wd = int(round((np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2))
    ht = int(round((np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2))
    if wd < 32 or ht < 32 or wd * ht > 40_000_000:
        return None
    inv = homography([(0, 0), (wd - 1, 0), (wd - 1, ht - 1), (0, ht - 1)], [tuple(tl), tuple(tr), tuple(br), tuple(bl)])
    yy, xx = np.mgrid[:ht, :wd].astype(np.float64)
    q = inv @ np.stack([xx.ravel(), yy.ravel(), np.ones(xx.size)])
    sx, sy = q[0] / q[2], q[1] / q[2]
    h, w = img.shape[:2]
    inside = (sx >= 0) & (sx <= w - 1) & (sy >= 0) & (sy <= h - 1)
    out = np.empty((ht * wd, 4), np.uint8)
    for c in range(3):
        out[:, c] = np.where(inside, ndimage.map_coordinates(img[..., c].astype(np.float32), [sy, sx], order=1, mode='nearest'),
                             fill[c]).round().clip(0, 255)
    out[:, 3] = 255
    rectify.outside = (~inside).reshape(ht, wd)
    return out.reshape(ht, wd, 4), float(1 - inside.mean())


def largest_rect(mask):
    """Largest axis-aligned rectangle of True cells (histogram stack per row). Returns (x0, y0, x1, y1)."""
    h, w = mask.shape
    heights = np.zeros(w, np.int64)
    best = (0, (0, 0, w, h))
    for y in range(h):
        heights = np.where(mask[y], heights + 1, 0)
        stack = []
        for x in range(w + 1):
            cur = heights[x] if x < w else 0
            start = x
            while stack and stack[-1][1] >= cur:
                s, hh = stack.pop()
                area = hh * (x - s)
                if area > best[0]:
                    best = (area, (s, y - hh + 1, x, y + 1))
                start = s
            stack.append((start, cur))
    return best[1]


def ink_angle(img):
    """Skew of a page that fills the frame: the angle that makes the ink's row profile most peaked."""
    l = lum(img)
    ys, xs = np.nonzero(l < min(.5, otsu(l[::4, ::4].ravel()) - .1))
    if len(ys) < 200:
        return 0.0, 0.0
    sel = np.random.default_rng(0).choice(len(ys), min(len(ys), 40000), replace=False)
    ys, xs = ys[sel].astype(np.float64), xs[sel].astype(np.float64)
    score = {}
    for a in np.arange(-8, 8.01, .25):
        t = np.radians(a)
        proj = ys * np.cos(t) - xs * np.sin(t)
        hist, _ = np.histogram(proj, int(np.ptp(proj) / 2) + 1)
        score[round(a, 2)] = float((hist.astype(np.float64) ** 2).sum())
    best = max(score, key=score.get)
    gain = score[best] / max(score[0.0], 1) - 1
    return (float(best), gain) if gain > .05 else (0.0, gain)


def background_light(img, paper=None):
    """The paper's light without the ink: max filter (ink is dark) then a wide blur, at quarter size."""
    small = img[::4, ::4, :3].astype(np.float32) / 255
    k = max(5, int(min(small.shape[:2]) / 40) | 1)
    bg = np.stack([ndimage.gaussian_filter(ndimage.maximum_filter(small[..., c], k), k) for c in range(small.shape[-1])], -1)
    h, w = img.shape[:2]
    zoom = (h / bg.shape[0], w / bg.shape[1], 1)
    return np.clip(ndimage.zoom(bg, zoom, order=1)[:h, :w], 1e-3, 1)


def ink_count(img, area):
    """Ink relative to the paper's own light (stable under levels and flattening): pixels under 60% of it."""
    rel = lum(img) / np.clip((background_light(img) * [.299, .587, .114]).sum(-1), 1e-3, 1)
    return int((area & (rel < .6)).sum())


def mark_count(img, page=None, seen=()):
    """Anything drawn at all, faint pencil and pale colour too: pixels darker than the paper around them by more than
    its own noise. With ``page``, the paper's mask, the rest (a desk, a shadow, the dark side of a lamp) has its own noise,
    and the step from one to the other does not count. ``seen``: the sides of the page that are seen; with all four
    the rest is a desk. Returns the marks on the paper, beside it on what can be the same paper in the shade, and beside it on
    a colour of its own: a painted part of the page, or a desk whose grain cannot be told from strokes."""
    l = lum(img).astype(np.float32)
    soft = ndimage.gaussian_filter(l, .7)
    light = background_light(soft[..., None] * 255)[..., 0]
    dark = (light - soft) / np.maximum(light, .2)

    def marked(on):
        # neighbours differ by noise more often than by a line; hatching is read across the direction it runs in
        steps = [np.abs(np.diff(l, axis=a))[on[1:] if a == 0 else on[:, 1:]] for a in (0, 1)]
        noise = min((float(np.median(step)) for step in steps if step.size), default=0.0)
        # the paper itself lies a little under its light, which is read from its brightest grains
        least = np.clip(2 * noise / max(.2, float(np.median(light[on]))), .05, .3)
        return on & (dark - min(.06, float(np.median(dark[on]))) > least)
    if page is None:
        return int(marked(np.ones(l.shape, bool)).sum()), 0, 0

    def far(mask, px):  # further than px from the mask, both at quarter size
        return ndimage.distance_transform_edt(~mask) > px / 4 if mask.any() else ~mask

    def full(small):
        return small.repeat(4, 0).repeat(4, 1)[:l.shape[0], :l.shape[1]]
    wide = max(8, min(l.shape) // 40)
    small = far(far(page[::4, ::4], wide), wide)  # strokes that run off the paper are part of it, a desk is wider
    clear = far(~small, wide) & small
    on_paper = int((marked(full(small)) & full(clear)).sum()) if clear.any() else 0
    # the rest is dark against the light of the paper beside it, as far as background_light spreads that
    clear = far(small, 14 * max(5, min(l.shape) // 160)) & ~small
    if len(seen) == 4 or not clear.any():
        return on_paper, 0, 0
    marks, shade = marked(full(~small)), clear
    if small.any():  # shaded paper keeps nearly its colour; wood, cloth and paint have one of their own
        lit = background_light(img)[::4, ::4]
        lit /= np.median(lit[small], 0)
        shade = clear & (lit.max(-1) > .25) & (lit.min(-1) > .7 * lit.max(-1))
    room = full(clear & ~shade)
    strokes = marks & room
    # grain is weak and all over the desk (a fifth of it and more), lines are strong or few (a twentieth). Crayon looks the
    # same: only a corner of the page shows that it lies on something, else the page can be painted in part
    corner = {'left', 'right'} & set(seen) and {'top', 'bottom'} & set(seen)
    grain = corner and strokes.sum() >= .15 * room.sum() and np.median(dark[strokes]) < .4 if strokes.any() else False
    return on_paper, int((marks & full(shade)).sum()), 0 if grain else int(strokes.sum())


def bare_paper(img, area=None):
    """Pixels that are paper and nothing else: above the ink/paper split and at least 4 px from any ink."""
    l = lum(img)
    region = area if area is not None else np.ones(l.shape, bool)
    thr = otsu(l[region][::5]) if region.any() else .5
    ink = l < thr - .03
    near = ndimage.binary_dilation(ink, iterations=4)
    return region & (l > thr) & ~near, thr


def paper_light(img, area=None, order=3):
    """The lamp's light on the paper: a smooth cubic surface per channel fitted to bare paper only, so a drawing's
    own heavy shading is never mistaken for uneven light. Returns (h, w, 3) in 0..1, or None."""
    bare, _ = bare_paper(img, area)
    ys, xs = np.nonzero(bare[::4, ::4])
    if len(ys) < 200:
        return None
    h, w = img.shape[:2]
    ys, xs = ys * 4, xs * 4
    if len(ys) > 30000:
        pick = np.random.default_rng(3).choice(len(ys), 30000, replace=False)
        ys, xs = ys[pick], xs[pick]
    def basis(y, x):
        y, x = y / h - .5, x / w - .5
        return np.stack([x ** i * y ** j for i in range(order + 1) for j in range(order + 1 - i)], -1)
    a = basis(ys.astype(np.float64), xs.astype(np.float64))
    vals = img[ys, xs, :3].astype(np.float64) / 255
    coef = np.linalg.lstsq(a, vals, rcond=None)[0]
    gy, gx = np.mgrid[0:h:4, 0:w:4]
    small = (basis(gy.astype(np.float64), gx.astype(np.float64)) @ coef).astype(np.float32)
    full = ndimage.zoom(small, (h / small.shape[0], w / small.shape[1], 1), order=1)[:h, :w]
    return np.clip(full, .05, 1)


def grain(img, area=None):
    """Paper grain: faint dots (darker than the paper by 2.5 spreads, at most a dozen pixels each) away from the ink.
    A light pencil stroke is long and joined, so it is never grain. Returns (mask, share of bare paper)."""
    l = lum(img)
    region = area if area is not None else np.ones(l.shape, bool)
    thr = otsu(l[region][::5]) if region.any() else .5
    side = region & (l > thr)
    bare, _ = bare_paper(img, area)
    if bare.sum() < 100:
        return np.zeros(l.shape, bool), 0.0
    m = float(np.median(l[bare]))
    s = max(.004, 1.4826 * float(np.median(np.abs(l[bare] - m))))
    faint = side & (l < m - 2.5 * s)
    labels, n = ndimage.label(faint, structure=np.ones((3, 3)))
    if not n:
        return np.zeros(l.shape, bool), 0.0
    sizes = ndimage.sum(faint, labels, index=np.arange(1, n + 1))
    dots = np.isin(labels, np.nonzero(sizes <= max(12, 1e-5 * l.size))[0] + 1)
    dots &= ndimage.binary_dilation(bare, iterations=2)
    return dots, round(float(dots.sum()) / float(bare.sum()), 4)


def edge_blobs(img):
    """Things lying on the page at its edge (a pen, a cup, a thumb, a shadow): dark, solid (filling most of their
    box, unlike strokes) and touching the frame. Returns (mask, share of the image)."""
    l = ndimage.gaussian_filter(lum(img), 2)
    thr = otsu(l[::4, ::4].ravel())
    dark = l < thr
    labels, n = ndimage.label(dark)
    if not n:
        return np.zeros(dark.shape, bool), 0.0
    border = set(np.unique(np.concatenate([labels[:3].ravel(), labels[-3:].ravel(), labels[:, :3].ravel(), labels[:, -3:].ravel()])))
    border.discard(0)
    keep = []
    for i, sl in enumerate(ndimage.find_objects(labels), 1):
        if i not in border or sl is None:
            continue
        part = labels[sl] == i
        area = part.sum()
        if area > 1e-3 * dark.size and area / part.size > .45 and ndimage.binary_erosion(part, iterations=6).sum() > .25 * area:
            keep.append(i)
    mask = np.isin(labels, keep)
    if mask.any():
        mask = ndimage.binary_dilation(mask, iterations=6)
    return mask, round(float(mask.mean()), 4)


def scan_facts(img, state=None):
    paper, t = paper_mask(img)
    share = float(paper.mean())
    desk = 1 - share if share > .2 else 0.0
    sides = {}
    if desk > .02:
        sides, _ = page_sides(paper)
        skew = side_tilt(sides)
        source = 'page sides'
    else:
        skew, _ = ink_angle(img)
        source = 'ink rows'
    area = paper if share > .2 else np.ones(paper.shape, bool)
    light = paper_light(img, area)
    if light is not None:
        vals = (light * [.299, .587, .114]).sum(-1)[area]
        uneven = float((np.percentile(vals, 95) - np.percentile(vals, 5)) / max(np.percentile(vals, 95), 1e-3))
    else:
        uneven = 0.0
    l = lum(img)
    thr = otsu(l[area][::7])
    paper_px = area & (l > thr)
    pc = np.median(img[paper_px][:, :3], 0) / 255 if paper_px.any() else np.ones(3)
    ink = area & (l < thr - .05)
    ink_level = float(np.percentile(l[ink], 3)) if ink.sum() > 50 else 0.0
    noise = grain(img, area)[1]
    blobs = edge_blobs(img)[1] if desk <= .02 else 0.0
    specks = scan_specks(img, area)
    seen = sorted(k for k, v in sides.items() if v[2])
    marks, shaded, coloured = mark_count(img, paper if desk > .02 else None, seen)
    on_paper = marks
    marks += shaded + coloured if marks < 30 else shaded
    kept = {}
    if state and state.get('paperArea0'):
        kept['pageKept'] = round(float(area.sum()) / state['paperArea0'], 4)
        # pale pencil or crayon is no ink at all: then what was drawn is followed by its marks; an empty page has nothing to lose
        if state['ink0'] >= 30:
            kept['inkKept'] = round(ink_count(img, area) / state['ink0'], 4)
        elif state['marks0'] >= 30:
            kept['inkKept'] = round(marks / state['marks0'], 4)
        if state['marks0'] < 30:
            marks = min(marks, state['marks0'])  # no edit draws anything: marks that appear now are noise made darker
    blind = ['shade'] if on_paper < 30 <= marks else []
    # said from the picture as it came: once the painted part is cut away nothing shows that it was there
    if on_paper >= 30 and coloured >= 30 or state and state.get('painted'):
        blind.append('painted')
    return {**kept, 'skewDeg': round(skew, 2), 'skewAbs': round(abs(skew), 2), 'skewFrom': source,
            'sidesSeen': seen, 'deskVisible': round(desk, 4),
            'unevenLight': round(uneven, 4), 'paperGrey': round(1 - float((pc * [.299, .587, .114]).sum()), 4),
            'paperTint': round(float(pc.max() - pc.min()), 4), 'inkLevel': round(ink_level, 4),
            'paperNoise': round(noise, 4), 'specks': int(specks[1]), 'edgeBlobs': blobs, 'marks': marks}, blind


def filled_mask(source, shape):
    """Pixels this run invented rather than photographed (page outside the photo, a cleared object), or None."""
    path = _work(source) / 'filled.png'
    if not path.is_file():
        return None
    m = np.asarray(Image.open(path).convert('L')) > 127
    return m if m.shape == tuple(shape[:2]) else None


def add_filled(source, mask, shape):
    old = filled_mask(source, shape)
    m = mask if old is None else (old | mask)
    Image.fromarray((m * 255).astype(np.uint8), 'L').save(_work(source) / 'filled.png')


def fill_off(img, filled):
    """How far the invented pixels sit from the finished paper colour (largest channel gap, mean over the non-ink
    ones, 0..1), and that paper colour."""
    if filled is None or not filled.any():
        return 0.0, None
    bare, thr = bare_paper(img)
    real = bare & ~ndimage.binary_dilation(filled, iterations=6)
    if real.sum() < 100:
        return 0.0, None
    paper = np.median(img[real][:, :3], 0)
    light = filled & (lum(img) > thr)
    if not light.any():
        return 0.0, paper
    gap = np.abs(img[light][:, :3].astype(np.float32) - paper).max(-1) / 255
    return round(float(gap.mean()), 4), paper


def scan_specks(img, area=None):
    l = lum(img)
    thr = otsu(l[::4, ::4].ravel())
    ink = l < min(thr - .08, .75)
    if area is not None:
        ink &= area
    labels, n = ndimage.label(ink, structure=np.ones((3, 3)))
    if not n:
        return np.zeros_like(ink), 0
    sizes = ndimage.sum(ink, labels, index=np.arange(1, n + 1))
    limit = max(3, int(2.5e-5 * ink.size))
    big = np.isin(labels, np.nonzero(sizes > 10 * limit)[0] + 1)
    near = ndimage.distance_transform_edt(~big) <= 6 if big.any() else np.zeros_like(big)
    small_ids = np.nonzero(sizes <= limit)[0] + 1
    small = np.isin(labels, small_ids)
    lone = small & ~near
    lone_ids = np.unique(labels[lone])
    return np.isin(labels, lone_ids[lone_ids > 0]), int(len(lone_ids[lone_ids > 0]))


# ------------------------------------------------------------------------------------------------ the working copy

def _work(source):
    return Path(source['work'])


def _state(source):
    return json.loads((_work(source) / 'state.json').read_text(encoding='utf-8'))


def _set_state(source, state):
    (_work(source) / 'state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')


def _files(source):
    return sorted(p for p in _work(source).rglob('*') if p.is_file())


def _sha(source):
    h = hashlib.sha256()
    for p in _files(source):
        h.update(p.relative_to(_work(source)).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def checkpoint(source):
    return {p.relative_to(_work(source)).as_posix(): p.read_bytes() for p in _files(source)}


def restore(source, saved):
    root = _work(source)
    for p in _files(source):
        if p.relative_to(root).as_posix() not in saved:
            p.unlink()
    for name, data in saved.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)


def _ref(source):
    if '_ref' not in source:
        path = Path(source['reference'])
        source['_ref'] = load(path) if path.is_file() else None
    return source['_ref']


def _frames(source):
    return sorted((_work(source) / 'frames').glob('f*.png'))


# ------------------------------------------------------------------------------------------------ observe

# What can hide some facts of a picture. The answer then gives them as null, never as 0, and says why; the ladder keeps
# working with the plain numbers, and they become real once an edit takes the cause away.
EDGES = {'keySpill', 'keySpillShare', 'specks', 'pinholes', 'strayShare', 'bumps', 'outlineGap', 'marginExcess',
         'haloShare', 'haze', 'bleedShare', 'baselineOff', 'centreOff', 'scaleOff', 'colourShift', 'facingFlip'}
BLIND = {
    'backdrop': (EDGES, 'Edges, margins, single pixels and how the frames line up: the picture is still on its background.'),
    'faint': (EDGES, 'Edges, margins, single pixels and how the frames line up: nothing in the picture is more than half opaque.'),
    'large': ({'strayShare', 'bumps', 'outlineGap', 'marginExcess'},
              'Single pixels, the outline and the margin: they are judged on pixel art up to 256 px.'),
    'scale': ({'fakePixel', 'overSize'},
              'Whether this is pixel art at its own size: it may be painted art with few colours, or pixels enlarged by an uneven '
              'factor such as 1.5. It is kept at the size it has; if it is one of these, give size.'),
    'shrunk': (set(), 'Whether this is painted art: it has few exact colours and no soft edge, as pixel art has, but is shaded like a '
                      'painting, so it is meant to be 64 px. If it is pixel art at its own size, give its longest side as size.'),
    'palette': ({'strayShare'}, 'Stray pixels: they are judged once the picture has no more colours than the target palette.'),
    'key': ({'keySpill', 'keySpillShare', 'haloShare'},
            'A white, grey or black fringe: the colour this was cut out from is not known.'),
    'line': ({'keySpill', 'keySpillShare', 'haloShare'},
             'Whether the green or magenta line around the figure belongs to it: in one exact colour it can be an outline or '
             'what is left of a screen. It is kept; if it is left over, cut the picture out again, closer to the figure.'),
    'shade': ({'marks'},
              'Whether anything is drawn: the only marks lie beside the bright paper. They can be a drawing on a coloured area or in '
              'the shade, or the grain of a desk. If the page is empty, there is nothing to clean.'),
    'painted': ({'deskVisible'},
                'Whether the coloured area beside the white paper is a desk or a painted part of the drawing: there are lines on it '
                'too. It is taken for a desk and may be cut away; if it belongs to the drawing, use your own scan.'),
    'touch': ({'gridOff'},
              'Whether the frames were split in the right places: figures touch each other, or fewer than two stand apart. Count '
              'the frames; if they are wrong, give both rows and columns, or clear space between the figures.'),
    'tiles': ({'uncut'},
              'Whether figures should have been cut out: no flat background with room around every figure was found, which is right for '
              'ground or water that fills its whole cell. If they are figures, give each some room on one plain colour.'),
}


def told(node):
    """A node's facts as the answer gives them: null where something hides them."""
    hidden = set().union(*(BLIND[r][0] for r in node['attributes'].get('blind', ())))
    return {k: None if k in hidden else v for k, v in node['measurements'].items()}


def not_judged(nodes):
    return [text for reason, (_, text) in BLIND.items() if any(reason in n['attributes'].get('blind', ()) for n in nodes)]


def _single_facts(source, kind):
    state = _state(source)
    img = load(_work(source) / 'image.png')
    m = solid(img)
    box = bbox(m)
    long_side = max(box[2] - box[0], box[3] - box[1]) if box else 0
    key = tuple(state['key']) if state.get('key') else None
    bg = opaque_background(img)
    halo, band = halo_mask(img, key) if not bg else (np.zeros(m.shape, bool), 0)
    specks_mask, specks = islands(img, .004 if kind == 'pixel' else .002)
    spill = int(spill_mask(img, key).sum()) if not bg else 0
    seen = seen_pixels(img)
    facts = {'width': img.shape[1], 'height': img.shape[0], 'opaqueBackground': bg, 'seen': seen, 'longSide': long_side,
             'keySpill': spill, 'keySpillShare': round(spill / max(1, int(m.sum())), 4),
             'specks': specks, 'pinholes': int(pinholes(img).sum()) if not bg else 0,
             'cutOff': int(bool(state['cutSide'])), 'cutSide': state['cutSide']}
    if not state.get('look'):
        facts.update(zip(('colourDrift', 'silhouetteIoU', 'lostColour'), drift(img, _ref(source), state['region'])))
    if kind == 'pixel':
        fake, g = fake_pixel(img, state['native'])
        # no target unless asked: fake pixels are sampled to their own grid, and art already at sprite scale (no fake
        # grid, 256 px or less, or drawn in exact pixels) is native; only big painted "pixel" art is shrunk to 64 px
        target = state.get('size') or (64 if state['native'] is False and not fake and max(img.shape[:2]) > 256 else 0)
        cols = colours(img)
        partial = int(((img[..., 3] > 0) & (img[..., 3] < 255)).sum())
        native = max(img.shape[:2]) <= 256
        # a stray is only meaningful at the target palette (before that near-equal shades are separate colours)
        stray, _ = strays(img) if native and not bg and cols <= state['colours'] else (np.zeros(m.shape, bool), None)
        spur, notch = bumps(img) if native and not bg else (np.zeros(m.shape, bool),) * 2
        gap = outline_gap(img)[0] if native and state.get('outline') and not bg else 0.0
        facts.update(fakePixel=fake, grid=None if g is None else {k: [round(v, 2) for v in g[k]] for k in g},
                     overSize=max(0, long_side - target) if target else 0, targetSize=target, colours=cols,
                     paletteOver=max(0, cols - state['colours']), partialAlpha=partial,
                     strayShare=round(float(stray.sum()) / max(1, m.sum()), 4) if native else 0.0, bumps=int(spur.sum() + notch.sum()),
                     outlineGap=gap, marginExcess=margin_excess(img, 1) if native and not bg and not (state['tile'] and on_tile(img)) else 0.0)
    else:
        facts.update(clearPixels=int((~m).sum()), haloShare=round(halo.sum() / max(1, band), 4), haze=int(haze(img).sum()),
                     overSize=max(0, long_side - subject_size(state)) if state.get('size') else 0,
                     marginExcess=margin_excess(img, state['pad'], bool(state.get('pow2'))) if not bg else 0.0,
                     bleedShare=bleed_share(img) if not bg else 0.0,
                     pow2Miss=int(bool(state.get('pow2')) and any(v & (v - 1) for v in img.shape[:2])))
    hides = {'backdrop': bg, 'faint': seen and not m.any(), 'large': kind == 'pixel' and not native,
             'scale': kind == 'pixel' and state['native'] is None and not (native or fake or target),
             'shrunk': kind == 'pixel' and state['native'] is False and state['few'] and not (fake or state['size']), 'palette': kind == 'pixel' and cols > state['colours'],
             'line': bool(state.get('line')), 'key': key is None and not bg and not state.get('line')}
    return {'id': 'image', 'kind': 'pixel-art' if kind == 'pixel' else 'cutout',
            'attributes': {'file': 'image.png', 'blind': [r for r, yes in hides.items() if yes]}, 'measurements': facts}


def figure_box(img):
    """The figure's box whether or not the frame is keyed yet: on a flat backdrop the figure is what differs from it."""
    m = dist(img, border_key(img)[0]) > 60 if opaque_background(img) else solid(img)
    return bbox(m)


def cut_off(img):
    """The side where the picture's edge slices through the figure, or None: a wide, flat, fully solid end on the edge
    with room left on the other side. The bottom does not count (busts and standing things end there), nor does a
    figure cropped to its own box, which touches every side."""
    m = dist(img, border_key(img)[0]) > 60 if opaque_background(img) else img[..., 3] > 250
    box = bbox(m)
    if not box:
        return None
    (h, w), (x0, y0, x1, y1) = m.shape, box
    for side, lines, tall, room in (('left', m.T, y1 - y0, w - x1), ('right', m.T[::-1], y1 - y0, x0), ('top', m, x1 - x0, h - y1)):
        edge, inside = int(lines[0].sum()), int(lines[min(len(lines) - 1, max(3, len(lines) // 50))].sum())
        if room >= max(2, .02 * len(lines)) and edge >= max(6, .4 * tall, .6 * inside):
            return side
    return None


def seen_pixels(img):
    """How much there is to see: on a flat background what differs from it, else what is not clear. Soft art counts."""
    m = dist(img, border_key(img)[0]) > 12 if opaque_background(img) else img[..., 3] > 16
    return int(m.sum())


def missing_frames(cells, seen):
    """Empty cells that should hold a frame: one before a later figure of its row, any in a single strip, and a whole
    empty row above a figure. Empty cells at the end of a row are normal, animations differ in length."""
    rows = {}
    for i, cell in enumerate(cells):
        rows.setdefault(cell[1], []).append(i)
    last = [max((i for i in row if seen[i]), default=-1) for row in rows.values()]
    return {i for n, row in enumerate(rows.values()) for i in row
            if not seen[i] and (i < last[n] or max(last[n:]) >= 0 > last[n] or len(rows) == 1 and last[n] >= 0)}


def still(frames):
    """Every frame shows the same picture in the same place: a sheet that does not move."""
    shots = []
    for f in frames:
        box = figure_box(f)
        if box:
            shot = f[box[1]:box[3], box[0]:box[2]].copy()
            shot[shot[..., 3] == 0] = 0
            shots.append((box, shot))
    return len(shots) > 1 and all(abs(b[0] - shots[0][0][0]) <= 1 and abs(b[1] - shots[0][0][1]) <= 1
                                  and np.array_equal(s, shots[0][1]) for b, s in shots[1:])


def thumb(img, m=None, box=None, size=48):
    """A frame's figure as a small premultiplied RGBA picture (fit in size x size, feet on the bottom, box centred):
    poses compare by picture distance, mirrored or not, at any drawing scale."""
    m = solid(img) if m is None else m
    box = bbox(m) if box is None else box
    out = np.zeros((size, size, 4), np.float32)
    if box is None:
        return out
    x0, y0, x1, y1 = box
    s = min(size / (x1 - x0), size / (y1 - y0))
    nw, nh = max(1, int(round((x1 - x0) * s))), max(1, int(round((y1 - y0) * s)))
    small = premultiplied_resize(img[y0:y1, x0:x1], (nw, nh), Image.BOX).astype(np.float32) / 255
    small[..., :3] *= small[..., 3:]
    ox = (size - nw) // 2
    out[size - nh:, ox:ox + nw] = small
    return out


def thumb_dist(a, b):
    """Mean colour+coverage difference over the pixels either figure covers (0 = same picture)."""
    cover = (np.maximum(a[..., 3], b[..., 3]) > .5).sum()
    return float(np.abs(a - b).sum() / (4 * max(1, cover)))


def _character(source, state):
    """The character an animation was drawn from (keyed), as a thumb and its palette; None for a plain sheet."""
    if not state.get('character'):
        return None
    if '_char' not in source:
        img = load(state['character'])
        m = solid(img)
        source['_char'] = {'thumb': thumb(img, m), 'palette': np.asarray(state['charPalette'], np.float32)}
    return source['_char']


def palette_miss(img, m, palette, far=48.0):
    """Share of a frame's solid pixels farther than ``far`` (rgb) from every colour of the character's palette."""
    px = img[m][:, :3].astype(np.float32)
    if not len(px) or not len(palette):
        return 0.0
    near = np.full(len(px), np.inf, np.float32)
    for c in palette:
        near = np.minimum(near, ((px - c) ** 2).sum(-1))
    return round(float((near > far * far).mean()), 4)


def facing_flags(thumbs):
    """Frames drawn facing the other way: the frame's mirror is clearly closer to the other frames than the frame is."""
    n = len(thumbs)
    flags = [0] * n
    if n < 3:
        return flags
    for a in range(n):
        others = [b for b in range(n) if b != a]
        own = float(np.median([thumb_dist(thumbs[a], thumbs[b]) for b in others]))
        mirror = float(np.median([thumb_dist(thumbs[a][:, ::-1], thumbs[b]) for b in others]))
        flags[a] = int(mirror < .8 * own and own - mirror > .015)
    return flags


def _sprite_facts(source):
    state = _state(source)
    key = tuple(state['key']) if state.get('key') else None
    pixel = state.get('style') == 'pixel'
    frames = [load(p) for p in _frames(source)]
    char = _character(source, state)
    boxes = [figure_box(f) for f in frames]
    seen = [seen_pixels(f) for f in frames]
    missing = missing_frames(state['cells'], seen)
    rows = []
    for img, fig in zip(frames, boxes):
        m = body(img, state.get('line'))
        box = bbox(m)
        if box is None:
            rows.append(None)
            continue
        ys, xs = np.nonzero(m)
        bg = opaque_background(img)
        halo, band = halo_mask(img, key) if not bg else (np.zeros(m.shape, bool), 0)
        px = img[m][:, :3].astype(np.float32) / 255
        spill = int(spill_mask(img, key).sum()) if not bg else 0
        rows.append({'spill': round(spill / max(1, int(m.sum())), 4),
                     'box': box, 'baseline': box[3], 'top': box[1], 'cx': float(xs.mean()), 'cy': float(ys.mean()),
                     'height': box[3] - box[1], 'area': int(m.sum()), 'bg': bg, 'halo': round(halo.sum() / max(1, band), 4),
                     'specks': islands(img, .002 if not pixel else .004)[1], 'haze': int(haze(img).sum()),
                     'partial': int(((img[..., 3] > 0) & (img[..., 3] < 255)).sum()),
                     # summed in 32 bits, many pixels drift by .0004
                     'mean': px.mean(0, dtype=np.float64), 'std': px.std(0, dtype=np.float64),
                     'touches': int(bool(fig) and not state['tiles'] and (fig[0] == 0 or fig[1] == 0 or fig[2] == img.shape[1] or fig[3] == img.shape[0])),
                     'mask': crop_mask(solid(img)),
                     'thumb': thumb(img, m, box) if not bg else None,
                     'miss': palette_miss(img, m, char['palette']) if char is not None and not bg else 0.0})
    ok = [r for r in rows if r]
    # poses compare only once every frame is keyed (a cell still on its background is one big rectangle)
    posed = bool(ok) and all(r['thumb'] is not None for r in ok)
    thumbs = [r['thumb'] for r in ok] if posed else []
    flips = facing_flags(thumbs) if posed else [0] * len(ok)
    for r, f in zip(ok, flips):
        r['flip'] = f
    loop = bool(state.get('loop'))
    facing_ref, seam, motion = 0, 0.0, 0.0
    if posed and len(thumbs) >= 2:
        steps = [thumb_dist(thumbs[k], thumbs[k + 1]) for k in range(len(thumbs) - 1)]
        motion = round(float(np.median(steps)), 4)
        if loop and len(thumbs) >= 3:
            # a still pose (a float, a breathe) has near-zero steps: resampling noise is not a seam, so the step has a floor
            seam = round(thumb_dist(thumbs[-1], thumbs[0]) / max(.03, float(np.median(steps))), 3)
        if char is not None:
            own = float(np.median([thumb_dist(t, char['thumb']) for t in thumbs]))
            mirror = float(np.median([thumb_dist(t[:, ::-1], char['thumb']) for t in thumbs]))
            facing_ref = int(mirror < .85 * own and own - mirror > .015)
    target = int(state.get('size') or 0)
    # game size is a figure measure, the same before and after keying (on a backdrop the figure is what differs from it)
    figs = [b[3] - b[1] for b in boxes if b]
    over = max(0, int(np.ceil(float(np.median(figs)))) - target) if target and figs else 0
    hmed = float(np.median([r['height'] for r in ok])) if ok else 1
    smed = float(np.median([np.sqrt(r['area']) for r in ok])) if ok else 1
    anchor = state.get('anchor', 'feet')
    base = float(np.median([r['baseline'] if anchor == 'feet' else (r['top'] + r['baseline']) / 2 for r in ok])) if ok else 0
    cxm = float(np.median([r['cx'] for r in ok])) if ok else 0
    meanm = np.median([r['mean'] for r in ok], 0) if ok else np.zeros(3)
    originals = state.get('originals', {})
    nodes = []
    for i, (path, r) in enumerate(zip(_frames(source), rows)):
        if not seen[i]:
            nodes.append({'id': path.stem, 'kind': 'empty-frame', 'attributes': {}, 'measurements': {'empty': 1, 'missing': int(i in missing)}})
            continue
        if r is None:
            nodes.append({'id': path.stem, 'kind': 'frame', 'attributes': {'file': 'frames/' + path.name, 'blind': ['faint']},
                          'measurements': {**dict.fromkeys(('empty', 'opaqueBackground', 'haloShare', 'specks', 'keySpillShare', 'haze', 'partialAlpha',
                                                            'baselineOff', 'centreOff', 'scaleOff', 'colourShift', 'touchesEdge', 'facingFlip', 'offPalette'), 0),
                                           **({} if state.get('look') else {'shapeIoU': 1.0})}})
            continue
        y = r['baseline'] if anchor == 'feet' else (r['top'] + r['baseline']) / 2
        shape = 1.0
        orig = originals.get(path.stem)
        if orig:
            om = np.asarray(Image.open(_work(source) / orig).convert('L')) > 127
            cur = Image.fromarray(r['mask'].astype(np.uint8) * 255).resize((om.shape[1], om.shape[0]), Image.NEAREST)
            cm = np.asarray(cur) > 127
            # a mirrored frame (unflip, face_reference) keeps its figure: the guard is about edits eating the shape
            shape = round(max(float((om & c).sum() / max(1, (om | c).sum())) for c in (cm, cm[:, ::-1])), 4)
        hides = ['backdrop'] if r['bg'] else [] if key else ['line' if state.get('line') else 'key']
        nodes.append({'id': path.stem, 'kind': 'frame', 'attributes': {'file': 'frames/' + path.name, 'blind': hides},
                      'measurements': {'empty': 0, 'opaqueBackground': r['bg'], 'haloShare': r['halo'], 'specks': r['specks'],
                                       'keySpillShare': r['spill'],
                                       'haze': r['haze'], 'partialAlpha': r['partial'] if pixel else 0,
                                       'baselineOff': round(abs(y - base) / hmed, 4) if anchor != 'none' else 0.0,
                                       'centreOff': round(abs(r['cx'] - cxm) / hmed, 4) if anchor != 'none' else 0.0,
                                       'scaleOff': round(abs(np.sqrt(r['area']) / smed - 1), 4),
                                       'colourShift': round(float(np.abs(r['mean'] - meanm).max()), 4),
                                       'touchesEdge': r['touches'], **({} if state.get('look') else {'shapeIoU': shape}),
                                       'facingFlip': r.get('flip', 0), 'offPalette': r['miss']}})
    grid = state['grid'] or ('', '', 0)
    sheet_cols = 0
    if pixel and frames:
        allpx = np.concatenate([f[solid(f)][:, :3] for f in frames]) if frames else np.zeros((0, 3))
        sheet_cols = int(len(np.unique(allpx.astype(np.uint32) @ np.array([65536, 256, 1], np.uint32)))) if len(allpx) else 0
    nodes.append({'id': 'sheet', 'kind': 'sprite-sheet', 'attributes': {'frames': len(frames), 'anchor': anchor, 'blind': [r for r in ('touch', 'tiles') if state[r]]},
                  'measurements': {'frames': len(frames), 'gridAsked': grid[0], 'gridFound': grid[1], 'gridOff': grid[2], 'uncut': state['uncut'], 'figures': sum(map(bool, seen)), 'still': state['still'], 'paletteOver': max(0, sheet_cols - state['colours']) if pixel else 0,
                                   'colours': sheet_cols, 'overSize': over, 'facingOffReference': facing_ref,
                                   'loopSeam': seam, 'motion': motion}})
    return nodes


def transcribe(source):
    sha = _sha(source)
    cache = source.setdefault('_cache', {})
    if sha not in cache:
        kind = source['kind']
        if kind in ('pixel', 'cutout'):
            nodes = [_single_facts(source, kind)]
        elif kind == 'sprites':
            nodes = _sprite_facts(source)
        else:
            img = load(_work(source) / 'image.png')
            facts, blind = scan_facts(img, _state(source))
            facts['fillOff'] = fill_off(img, filled_mask(source, img.shape))[0]
            facts['paperTintPatch'] = tint_patches(img)
            nodes = [{'id': 'page', 'kind': 'scan', 'attributes': {'file': 'image.png', 'blind': blind}, 'measurements': facts}]
        if _state(source).get('look'):
            for n in nodes:
                n['measurements'] = told(n)
        metrics = {}
        for n in nodes:
            for k, v in n['measurements'].items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    metrics[f"{n['id']}.{k}"] = v
        cache[sha] = {'surface': 'game-art-' + kind, 'nodes': nodes, 'metrics': metrics, 'truncated': False,
                      'provenance': {'workSha256': sha}}
    return json.loads(json.dumps(cache[sha]))


# ------------------------------------------------------------------------------------------------ act (reversible pixel edits)

# The only folder a run empties. The folder it writes into can be a game's own, with a work or attempts folder of the person's.
SCRATCH = '.neyvia-gameart'


def _snap(source, action, note, **extra):
    """Every attempt leaves a picture, kept or reverted, for stages.png."""
    folder = Path(source['out']) / SCRATCH / 'attempts'
    folder.mkdir(parents=True, exist_ok=True)
    n = len(source.setdefault('_attempts', []))
    path = folder / f"{n:03d}-{action.replace('.', '-')}.png"
    render_state(source, path)
    source['_attempts'].append({'action': action, 'note': note, 'png': str(path), **extra})
    return {'edit': note, 'changed': True, **extra}


def _single(fn):
    def fix(source, finding):
        path = _work(source) / 'image.png'
        img = load(path)
        state = _state(source)
        result = fn(source, img, state)
        if result is None:
            return {'edit': 'nothing to change', 'changed': False}
        out, note = result[0], result[1]
        # a cut-out whose clear pixels already carry the bled edge colour stays bled after any edit to its edge
        if source['kind'] == 'cutout' and (img[..., 3] == 0).any() and bleed_share(img) <= 0 < bleed_share(out):
            out = bleed(out)
        save(out, path)
        _set_state(source, state)
        return _snap(source, finding['fix']['action'], note)
    return fix


def _key(source, img, state):
    colour, uniform, _ = border_key(img)
    state['key'] = list(colour)
    out = key_out(img, colour)
    return out, f'keyed background rgb{colour} ({int((out[..., 3] == 0).mean() * 100)}% clear)'


def _regrid(source, img, state):
    fake, g = fake_pixel(img, state['native'])
    if not fake:
        return None
    out, region = regrid(img, g)
    state['native'] = True
    x0, y0, x1, y1 = state['region']
    state['region'] = [x0 + region[0] * (x1 - x0), y0 + region[1] * (y1 - y0), x0 + region[2] * (x1 - x0), y0 + region[3] * (y1 - y0)]
    return out, f'fake pixels {fake:.1f} px -> native {out.shape[1]}x{out.shape[0]}'


def _downscale(source, img, state):
    box = bbox(solid(img))
    target = state.get('size') or 64
    if box is None:
        return None
    long_side = max(box[2] - box[0], box[3] - box[1])
    if long_side <= target:
        return None
    s = target / long_side
    h, w = img.shape[:2]
    size = (max(1, int(round(w * s))), max(1, int(round(h * s))))
    for _ in range(4):
        out = premultiplied_resize(img, size)
        got = bbox(solid(out))
        got = max(got[2] - got[0], got[3] - got[1]) if got else 0
        if got <= target:
            break
        # rounding and the box filter's soft edge can land the subject a pixel over (177 -> 65 for 64): shrink by
        # what was measured, or the over-size finding stays and the whole downscale is reverted
        s = (target - .5) / got
        size = (max(1, int(size[0] * s)), max(1, int(size[1] * s)))
    return out, f'downscaled {w}x{h} -> {size[0]}x{size[1]} (subject {long_side} -> {got} px, target {target})'


def _quantize(source, img, state):
    n = colours(img)
    target = state['colours']
    if n <= target:
        return None
    k = next(b for b in (64, 32, 24, target) if n > b) if n > target else target
    k = max(k, target)
    out, pal = quantize(img, k)
    return out, f'palette {n} -> {len(pal)} colours'


def _binarize(source, img, state):
    a = img[..., 3]
    if not ((a > 0) & (a < 255)).any():
        return None
    out = img.copy()
    out[..., 3] = np.where(a >= 128, 255, 0)
    out[out[..., 3] == 0, :3] = 0
    return out, f'alpha 0/255 ({int(((a > 0) & (a < 255)).sum())} soft pixels)'


def _despeckle(source, img, state):
    mask, n = islands(img, .004 if source['kind'] == 'pixel' else .002)
    if not n:
        return None
    out = img.copy()
    # the speck's own soft edge goes with it (left behind it is faint haze); pixels nearer the kept shapes stay
    rim = ndimage.binary_dilation(mask, iterations=3) & (img[..., 3] < 128)
    keep = solid(img) & ~mask
    near_kept = ndimage.distance_transform_edt(~keep) <= ndimage.distance_transform_edt(~mask) if keep.any() else np.zeros_like(mask)
    out[mask | (rim & ~near_kept)] = 0
    return out, f'removed {n} specks ({int(mask.sum())} px)'


def _fill_holes(source, img, state):
    holes = pinholes(img)
    if not holes.any():
        return None
    return fill_from_neighbours(img, holes), f'filled {int(holes.sum())} pinhole px'


def _strays(source, img, state):
    out, total = img.copy(), 0
    for _ in range(3):  # merging one stray can leave its neighbour alone: settle in up to three passes
        stray, best = strays(out)
        if not stray.any():
            break
        total += int(stray.sum())
        out[stray] = best[stray]
    if not total:
        return None
    return out, f'merged {total} stray pixels into their neighbours'


def _bumps(source, img, state):
    spur, notch = bumps(img)
    if not (spur.any() or notch.any()):
        return None
    out = img.copy()
    out[spur] = 0
    if notch.any():
        dark = np.full(img.shape[:2], 9.0)
        pick = np.zeros_like(img)
        l = lum(img)
        h, w = img.shape[:2]
        p, pl = np.pad(img, ((1, 1), (1, 1), (0, 0))), np.pad(l, 1, constant_values=9)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nb, nl = p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w], pl[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
            better = (nb[..., 3] >= 128) & (nl < dark)
            dark = np.where(better, nl, dark)
            pick[better] = nb[better]
        out[notch] = pick[notch]
    return out, f'cleaned {int(spur.sum())} spurs and {int(notch.sum())} notches on the outline'


def _outline(source, img, state):
    gap, light, li = outline_gap(img)
    if not light.any():
        return None
    out = img.copy()
    pal = np.unique(img[solid(img)][:, :3], axis=0).astype(np.float32)
    pl = (pal * [.299, .587, .114]).sum(-1) / 255
    for y, x in zip(*np.nonzero(light)):
        own = img[y, x, :3].astype(np.float32)
        want = own * .4
        ok = pl < max(.6 * li[y, x], .14)
        cand = pal[ok] if ok.any() else pal[[int(pl.argmin())]]
        out[y, x, :3] = cand[((cand - want) ** 2).sum(-1).argmin()]
    return out, f'selective outline: {int(light.sum())} light edge pixels darkened to palette shades'


def _trim_px(pad):
    def fn(source, img, state):
        square2 = bool(state.get('pow2'))
        if margin_excess(img, pad, square2) <= 0:
            return None
        out, (ox, oy) = trim(img, pad, square2)
        h, w = img.shape[:2]
        x0, y0, x1, y1 = state['region']
        sx, sy = (x1 - x0) / w, (y1 - y0) / h
        state['region'] = [x0 + ox * sx, y0 + oy * sy, x0 + (ox + out.shape[1]) * sx, y0 + (oy + out.shape[0]) * sy]
        return (bleed(out) if square2 else out), f'trimmed {w}x{h} -> {out.shape[1]}x{out.shape[0]} ({pad} px pad' + (', power-of-two canvas)' if square2 else ')')
    return fn


def _defringe(source, img, state):
    if not state.get('key'):
        return None
    out, n = defringe(img, tuple(state['key']))
    return (out, f'decontaminated {n} fringe pixels') if n else None


def _despill(source, img, state):
    if not state.get('key'):
        return None
    out, n = despill(img, tuple(state['key']), pixel=source['kind'] == 'pixel' or state.get('style') == 'pixel')
    return (out, f'removed key colour from {n} pixels') if n else None


def _dehaze(source, img, state):
    mask = haze(img)
    if not mask.any():
        return None
    out = img.copy()
    out[mask] = 0
    return out, f'cleared {int(mask.sum())} faint stray pixels'


def subject_size(state):
    """The subject's target long side: the size itself, or with pow2 the canvas, so subject + pad fills it exactly."""
    return pow2(state['size']) - 2 * state['pad'] if state.get('pow2') else state['size']


def _resize(source, img, state):
    target = subject_size(state)
    res = _downscale(source, img, {**state, 'size': target})
    if res is None:
        return None
    h, w = img.shape[:2]
    size = (res[0].shape[1], res[0].shape[0])
    for _ in range(4):
        out = premultiplied_resize(img, size, Image.LANCZOS)
        box = bbox(solid(out))
        got = max(box[2] - box[0], box[3] - box[1]) if box else 0
        if got <= target:
            break
        # rounding and the resampled soft edge can leave the subject a pixel or two over: shrink by what was measured
        s = (target - .5) / got
        size = (max(1, int(size[0] * s)), max(1, int(size[1] * s)))
    note = f'resized {w}x{h} -> {out.shape[1]}x{out.shape[0]} (subject -> {got} px, target {target})'
    if state.get('pow2'):
        # the target was sized for a power-of-two canvas: land on it in the same edit, or the few spare pixels of the
        # scaled canvas push the next power of two up (258 px -> 512)
        fitted = _trim_px(int(state.get('pad', 4)))(source, out, state)
        if fitted is not None:
            out, note = fitted[0], note + '; ' + fitted[1]
    return out, note


def _bleed(source, img, state):
    if bleed_share(img) <= 0:
        return None
    return bleed(img), 'bled edge colour under transparent pixels (no dark fringe when filtered)'


def _pow2(source, img, state):
    h, w = img.shape[:2]
    nh, nw = 1 << (h - 1).bit_length(), 1 << (w - 1).bit_length()
    if (nh, nw) == (h, w):
        return None
    out = np.zeros((nh, nw, 4), np.uint8)
    oy, ox = (nh - h) // 2, (nw - w) // 2
    out[oy:oy + h, ox:ox + w] = img
    x0, y0, x1, y1 = state['region']
    sx, sy = (x1 - x0) / w, (y1 - y0) / h
    state['region'] = [x0 - ox * sx, y0 - oy * sy, x0 + (nw - ox) * sx, y0 + (nh - oy) * sy]
    return bleed(out), f'centred on a {nw}x{nh} power-of-two canvas'


# scans ---------------------------------------------------------------------------------------------

def _deskew(source, img, state):
    f, _ = scan_facts(img)
    if f['skewAbs'] < .2:
        return None
    paper, _ = paper_mask(img)
    desk = np.median(img[~paper][:, :3], 0) if (~paper).sum() > 100 else np.median(img[..., :3].reshape(-1, 3), 0)
    if f['skewFrom'] == 'page sides':
        sides, corners = page_sides(paper)
        if all(c is not None for c in corners):
            # page corners outside the photo are unknown: they become plain paper of the page's own colour
            l = lum(img)
            sheet = paper & (l > otsu(l[paper][::5]))
            tone = np.median(img[sheet][:, :3], 0) if sheet.any() else desk
            done = rectify(img, corners, tone)
            if done is not None:
                out, outside = done
                if outside > 0:
                    # the warp's edge pixels blend photo and fill: they count as invented too
                    Image.fromarray((ndimage.binary_dilation(rectify.outside, iterations=3) * 255).astype(np.uint8), 'L').save(
                        _work(source) / 'filled.png')
                else:
                    (_work(source) / 'filled.png').unlink(missing_ok=True)
                seen = ', '.join(k for k, v in sides.items() if v[2])
                return out, (f"squared the page (perspective from its {seen} sides, worst tilt {f['skewAbs']:.1f} deg) -> "
                             f"{out.shape[1]}x{out.shape[0]}" + (f"; {outside:.0%} of the page was outside the photo, filled as paper" if outside > .002 else ''))
        return None
    rgb = Image.fromarray(img[..., :3].copy(), 'RGB')
    out = rgb.rotate(f['skewDeg'], resample=Image.BICUBIC, expand=True, fillcolor=tuple(int(c) for c in desk))
    a = np.asarray(out.convert('RGBA')).copy()
    return a, f"rotated {f['skewDeg']:+.2f} deg (from the {f['skewFrom']})"


def _crop(source, img, state):
    paper, _ = paper_mask(img)
    if paper.mean() > .98 or paper.mean() < .2:
        return None
    # the largest upright rectangle that lies wholly on the page (found at quarter size)
    small = paper[::4, ::4]
    x0, y0, x1, y1 = (v * 4 for v in largest_rect(small))
    x1, y1 = min(x1, img.shape[1]), min(y1, img.shape[0])
    inset = int(.006 * max(img.shape[:2]))
    out = img[y0 + inset:y1 - inset, x0 + inset:x1 - inset].copy()
    filled = filled_mask(source, img.shape)
    if filled is not None:
        Image.fromarray((filled[y0 + inset:y1 - inset, x0 + inset:x1 - inset] * 255).astype(np.uint8), 'L').save(_work(source) / 'filled.png')
    return out, f'cropped to the page {out.shape[1]}x{out.shape[0]} (desk removed)'


def _clear_edges(source, img, state):
    mask, share = edge_blobs(img)
    if not mask.any():
        return None
    bare, _ = bare_paper(img)
    tone = np.median(img[bare][:, :3], 0) if bare.sum() > 100 else np.array([255, 255, 255])
    near = ndimage.binary_dilation(mask, iterations=12) & ~mask & bare
    if near.sum() > 50:
        tone = np.median(img[near][:, :3], 0)
    out = img.copy()
    out[mask, :3] = tone.round().astype(np.uint8)
    # the object's soft shadow and reflected colour reach about 2% of the page beyond it: those pixels are not paper either
    add_filled(source, ndimage.binary_dilation(mask, iterations=max(6, int(.02 * max(img.shape[:2])))), img.shape)
    painted = paint_filled(out, filled_mask(source, img.shape))
    if painted is not None:
        out = painted[0]
    return out, f'cleared {share:.1%} of the page: dark objects lying on its edge (filled with the paper around them)'


def tint_patches(img):
    """Share of bare paper that is visibly coloured (chroma over 0.06): a warm lamp patch, a reflection, a cast.
    Only meaningful once the paper is levelled to near white."""
    bare, _ = bare_paper(img)
    if bare.sum() < 100 or float(np.median(lum(img)[bare])) < .85:
        return 0.0
    rgb = img[..., :3].astype(np.float32) / 255
    chroma = rgb.max(-1) - rgb.min(-1)
    return round(float((chroma[bare] > .06).mean()), 4)


def paint_filled(img, filled):
    """The light (non-ink) invented pixels take the paper colour, feathered over 3 px so no seam shows.
    Returns (image, pixels painted, paper colour) or None when there is nothing off."""
    off, paper = fill_off(img, filled)
    if off <= 0 or paper is None:
        return None
    _, thr = bare_paper(img)
    light = filled & (lum(img) > thr)
    soft = np.clip(ndimage.gaussian_filter(light.astype(np.float32), 1.5) * 1.6, 0, 1) * (lum(img) > thr)
    out = img.copy()
    out[..., :3] = (img[..., :3] * (1 - soft[..., None]) + paper * soft[..., None]).round().astype(np.uint8)
    return out, int(light.sum()), paper


def _neutral_paper(source, img, state):
    """Colour out of the paper side only (brightness kept): ink and graphite are neutral, so hatching keeps its tone
    while a warm patch or a colour cast goes grey and then white."""
    share = tint_patches(img)
    if share <= 0:
        return None
    _, thr = bare_paper(img)
    rgb = img[..., :3].astype(np.float32)
    grey = (rgb * LUMA).sum(-1, keepdims=True)
    w = np.clip((lum(img) - thr) / .1, 0, 1)[..., None]
    out = img.copy()
    out[..., :3] = np.clip(rgb * (1 - w) + grey * w, 0, 255).round()
    return out, f'took the colour out of the paper ({share:.1%} of bare paper was tinted); brightness and strokes kept'


def _match_fill(source, img, state):
    done = paint_filled(img, filled_mask(source, img.shape))
    if done is None:
        return None
    out, n, paper = done
    return out, f'matched {n} invented pixels (outside the photo, cleared objects) to the paper rgb{tuple(int(c) for c in paper)}'


def _flatten(source, img, state):
    paper, _ = paper_mask(img)
    area = paper if paper.mean() > .2 else None
    light = paper_light(img, area)
    if light is None:
        return None
    rgb = img[..., :3].astype(np.float32) / 255
    out = img.copy()
    level = float(np.percentile((light * [.299, .587, .114]).sum(-1), 90))
    out[..., :3] = np.clip(rgb / light * level, 0, 1) * 255
    return out, 'evened the lamp light (divided out a smooth surface fitted to bare paper)'


def _levels(source, img, state):
    l = lum(img)
    thr = otsu(l[::3, ::3].ravel())
    paper = l > thr
    if not paper.any():
        return None
    white = np.median(img[paper][:, :3].astype(np.float32), 0)
    ink = l < thr - .05
    black = np.percentile(img[ink][:, :3].astype(np.float32), 1, axis=0) if ink.sum() > 50 else np.zeros(3)
    black = np.minimum(black, white - 40)
    # the white point is the paper's own light at each pixel (a smooth fit to bare paper), so a stretch never
    # turns a faint falloff back into uneven light
    light = paper_light(img)
    local = light * 255 if light is not None else np.broadcast_to(white, img[..., :3].shape)
    out = img.copy()
    out[..., :3] = np.clip((img[..., :3].astype(np.float32) - black) / np.maximum(local - black, 20), 0, 1) * 255
    return out, f'levels: paper (rgb{tuple(int(c) for c in white)}, per-pixel from its own light) -> white, ink rgb{tuple(int(c) for c in black)} -> black'


def _scan_despeckle(source, img, state):
    mask, n = scan_specks(img)
    if not n:
        return None
    out = img.copy()
    grown = ndimage.binary_dilation(mask, iterations=1)
    keep = ~grown
    _, (iy, ix) = ndimage.distance_transform_edt(~keep, return_indices=True)
    out[grown] = img[iy[grown], ix[grown]]
    return out, f'removed {n} lone specks'


def _clean_paper(source, img, state):
    """Paper grain dots take the paper's own colour around them; strokes (long, joined) are untouched."""
    dots, share = grain(img)
    if not dots.any():
        return None
    grown = ndimage.binary_dilation(dots)
    keep = ~grown
    _, (iy, ix) = ndimage.distance_transform_edt(~keep, return_indices=True)
    out = img.copy()
    out[grown] = img[iy[grown], ix[grown]]
    return out, f'cleared {int(dots.sum())} px of paper grain ({share:.1%} of the bare paper); strokes kept'


# sprites -------------------------------------------------------------------------------------------

def _per_frame(fn):
    def fix(source, finding):
        state = _state(source)
        notes, changed = [], 0
        for path in _frames(source):
            img = load(path)
            if not solid(img).any() and not opaque_background(img):
                continue
            result = fn(source, img, state)
            if result is None:
                continue
            save(result[0], path)
            changed += 1
            notes.append(result[1])
        _set_state(source, state)
        if not changed:
            return {'edit': 'nothing to change', 'changed': False}
        return _snap(source, finding['fix']['action'], f'{changed} frames: ' + (notes[0] if notes else ''))
    return fix


def _sprite_key(source, img, state):
    if not opaque_background(img):
        return None
    colour = tuple(state.get('key') or border_key(img)[0])
    state['key'] = list(colour)
    return key_out(img, colour), f'keyed rgb{colour}'


def _frame_rows(source):
    out, line = [], _state(source).get('line')
    for path in _frames(source):
        img = load(path)
        m = body(img, line)
        box = bbox(m)
        out.append((path, img, m, box))
    return out


def sprite_align(source, finding):
    """Put every frame's anchor (feet: bottom centre; centre: middle) at the same point of its cell."""
    state = _state(source)
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    if not rows:
        return {'edit': 'nothing to change', 'changed': False}
    anchor = state.get('anchor', 'feet')
    h, w = rows[0][1].shape[:2]
    heights = [b[3] - b[1] for _, _, _, b in rows]
    pad = max(2, int(.04 * h), *(bbox(solid(img))[3] - box[3] for _, img, _, box in rows))  # room for a line under the feet
    moved = 0
    for path, img, m, box in rows:
        ys, xs = np.nonzero(m)
        if anchor == 'feet':
            dy = (h - pad) - box[3]
        else:
            dy = int(round(h / 2 - (box[1] + box[3]) / 2))
        dx = int(round(w / 2 - xs.mean()))
        if dx or dy:
            out = np.zeros_like(img)
            ys0, ys1 = max(0, -dy), min(h, h - dy)
            xs0, xs1 = max(0, -dx), min(w, w - dx)
            out[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx] = img[ys0:ys1, xs0:xs1]
            save(out, path)
            moved += 1
    return _snap(source, finding['fix']['action'], f'aligned {moved} frames on the {anchor} anchor (median height {int(np.median(heights))} px)')


def sprite_rescale(source, finding):
    state = _state(source)
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    smed = float(np.median([np.sqrt(m.sum()) for _, _, m, _ in rows]))
    pixel = state.get('style') == 'pixel'
    changed = []
    for path, img, m, box in rows:
        s = smed / np.sqrt(m.sum())
        if abs(s - 1) <= .12:
            continue
        x0, y0, x1, y1 = bbox(solid(img))
        crop = img[y0:y1, x0:x1]
        nw, nh = max(1, int(round(crop.shape[1] * s))), max(1, int(round(crop.shape[0] * s)))
        part = premultiplied_resize(crop, (nw, nh), Image.NEAREST if pixel else Image.LANCZOS)
        out = np.zeros_like(img)
        h, w = img.shape[:2]
        cx = int(round((x0 + x1) / 2 - nw / 2))
        by = y1 - nh
        sx0, sy0 = max(0, -cx), max(0, -by)
        dx0, dy0 = max(0, cx), max(0, by)
        ww, hh = min(nw - sx0, w - dx0), min(nh - sy0, h - dy0)
        out[dy0:dy0 + hh, dx0:dx0 + ww] = part[sy0:sy0 + hh, sx0:sx0 + ww]
        save(out, path)
        changed.append(f'{path.stem} x{s:.2f}')
    if not changed:
        return {'edit': 'nothing to change', 'changed': False}
    return _snap(source, finding['fix']['action'], 'rescaled ' + ', '.join(changed) + ' to the median size')


def sprite_match_colour(source, finding):
    """Colour flicker between frames: shift each frame's colour statistics to the sheet's median frame."""
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    stats = [(img[m][:, :3].astype(np.float32).mean(0), img[m][:, :3].astype(np.float32).std(0) + 1) for _, img, m, _ in rows]
    mean_t = np.median([s[0] for s in stats], 0)
    std_t = np.median([s[1] for s in stats], 0)
    changed = 0
    for (path, img, m, _), (mu, sd) in zip(rows, stats):
        if np.abs(mu - mean_t).max() / 255 <= .03:
            continue
        out = img.copy()
        px = img[m][:, :3].astype(np.float32)
        out[m, :3] = np.clip((px - mu) / sd * std_t + mean_t, 0, 255).round()
        save(out, path)
        changed += 1
    if not changed:
        return {'edit': 'nothing to change', 'changed': False}
    return _snap(source, finding['fix']['action'], f'matched colour of {changed} frames to the median frame')


def sprite_palette(source, finding):
    state = _state(source)
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    allpx = np.concatenate([img[solid(img)][:, :3] for _, img, _, _ in rows])
    _, pal = quantize(np.concatenate([allpx.reshape(1, -1, 3), np.full((1, len(allpx), 1), 255, np.uint8)], -1), state['colours'])
    for path, img, m, _ in rows:
        out, _ = quantize(img, state['colours'], pal)
        save(out, path)
    return _snap(source, finding['fix']['action'], f'one shared palette of {len(pal)} colours for all frames')


def sprite_repack(source, finding):
    """Grow every cell so no frame touches its edge (uniform cell size, frames keep their anchor)."""
    rows = _frame_rows(source)
    h, w = rows[0][1].shape[:2]
    need = 0
    for _, img, _, _ in rows:
        box = bbox(solid(img))
        if box is None:
            continue
        need = max(need, -box[0], -box[1], box[2] - w, box[3] - h, *(4 - v for v in (box[0], box[1], w - box[2], h - box[3])))
    grow = max(4, int(need) + 4)
    for path, img, m, box in rows:
        out = np.zeros((h + 2 * grow, w + 2 * grow, 4), np.uint8)
        out[grow:grow + h, grow:grow + w] = img
        save(out, path)
    return _snap(source, finding['fix']['action'], f'cells grown by {grow} px on every side ({w + 2 * grow}x{h + 2 * grow})')


def sprite_resize(source, finding):
    """Every cell scaled by one factor so the median figure height is the target (game size), measured and shrunk again
    when resampling lands over it."""
    state = _state(source)
    target = int(state.get('size') or 0)
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    if not target or not rows:
        return {'edit': 'nothing to change', 'changed': False}
    method = Image.NEAREST if state.get('style') == 'pixel' else Image.LANCZOS
    originals = [(p, load(p)) for p in _frames(source)]
    med = float(np.median([b[3] - b[1] for b in (figure_box(img) for _, img in originals) if b]))
    s = (target - .5) / med
    for _ in range(4):
        out = []
        for p, img in originals:
            h, w = img.shape[:2]
            out.append((p, premultiplied_resize(img, (max(4, int(round(w * s))), max(4, int(round(h * s)))), method)))
        heights = [b[3] - b[1] for b in (figure_box(o) for _, o in out) if b]
        now = float(np.median(heights)) if heights else 0
        if np.ceil(now) <= target:
            break
        s *= target / now * .995
    for p, img in out:
        save(img, p)
    h, w = out[0][1].shape[:2]
    return _snap(source, finding['fix']['action'], f'all frames x{s:.3f}: median figure {med:.0f} -> {now:.0f} px, cells {w}x{h}')


def _posed(source):
    rows = [r for r in _frame_rows(source) if r[3] is not None]
    return rows, [thumb(img, m, box) for _, img, m, box in rows]


def sprite_unflip(source, finding):
    """A frame drawn facing the other way is mirrored back (its mirror is clearly closer to the other frames)."""
    rows, thumbs = _posed(source)
    flags = facing_flags(thumbs)
    names = []
    for (path, img, _, _), f in zip(rows, flags):
        if f:
            save(img[:, ::-1].copy(), path)
            names.append(path.stem)
    if not names:
        return {'edit': 'nothing to change', 'changed': False}
    return _snap(source, finding['fix']['action'], 'mirrored ' + ', '.join(names) + ' to face like the other frames')


def sprite_face_reference(source, finding):
    """The whole sheet faces away from the character it was drawn from: every frame mirrored."""
    rows = _frame_rows(source)
    for path, img, _, _ in rows:
        save(img[:, ::-1].copy(), path)
    return _snap(source, finding['fix']['action'], f'mirrored all {len(rows)} frames to face like the character')


def sprite_match_reference(source, finding):
    """A frame whose colours left the character's palette: its colour statistics moved onto the character's."""
    state = _state(source)
    char = _character(source, state)
    if char is None:
        return {'edit': 'nothing to change', 'changed': False}
    ref = load(state['character'])
    rm = solid(ref)
    mu_t = ref[rm][:, :3].astype(np.float32).mean(0)
    sd_t = ref[rm][:, :3].astype(np.float32).std(0) + 1
    changed = []
    for path, img, m, box in _frame_rows(source):
        if box is None or palette_miss(img, m, char['palette']) <= .08:
            continue
        px = img[m][:, :3].astype(np.float32)
        out = img.copy()
        out[m, :3] = np.clip((px - px.mean(0)) / (px.std(0) + 1) * sd_t + mu_t, 0, 255).round()
        save(out, path)
        changed.append(path.stem)
    if not changed:
        return {'edit': 'nothing to change', 'changed': False}
    return _snap(source, finding['fix']['action'], f"colours of {', '.join(changed)} moved onto the character's")


def make_adapter():
    fixes = {
        'pixel.key': _single(_key), 'pixel.regrid': _single(_regrid), 'pixel.downscale': _single(_downscale),
        'pixel.quantize': _single(_quantize), 'pixel.binarize': _single(_binarize), 'pixel.despeckle': _single(_despeckle),
        'pixel.fill_holes': _single(_fill_holes), 'pixel.strays': _single(_strays), 'pixel.bumps': _single(_bumps),
        'pixel.outline': _single(_outline), 'pixel.trim': _single(_trim_px(1)), 'pixel.despill': _single(_despill),
        'cutout.despill': _single(_despill), 'sprite.despill': _per_frame(_despill),
        'cutout.key': _single(_key), 'cutout.resize': _single(_resize), 'cutout.despeckle': _single(_despeckle),
        'cutout.defringe': _single(_defringe), 'cutout.dehaze': _single(_dehaze), 'cutout.fill_holes': _single(_fill_holes),
        'cutout.trim': _single(lambda s, i, st: _trim_px(st['pad'])(s, i, st)), 'cutout.bleed': _single(_bleed),
        'cutout.pow2': _single(_pow2),
        'scan.deskew': _single(_deskew), 'scan.crop': _single(_crop), 'scan.flatten': _single(_flatten),
        'scan.clear_edges': _single(_clear_edges), 'scan.match_fill': _single(_match_fill),
        'scan.neutral_paper': _single(_neutral_paper),
        'scan.levels': _single(_levels), 'scan.despeckle': _single(_scan_despeckle), 'scan.clean_paper': _single(_clean_paper),
        'sprite.key': _per_frame(_sprite_key), 'sprite.despeckle': _per_frame(_despeckle), 'sprite.defringe': _per_frame(_defringe),
        'sprite.dehaze': _per_frame(_dehaze), 'sprite.binarize': _per_frame(_binarize), 'sprite.align': sprite_align,
        'sprite.rescale': sprite_rescale, 'sprite.match_colour': sprite_match_colour, 'sprite.palette': sprite_palette,
        'sprite.repack': sprite_repack, 'sprite.resize': sprite_resize, 'sprite.unflip': sprite_unflip,
        'sprite.face_reference': sprite_face_reference,
        'sprite.match_reference': sprite_match_reference,
    }
    return Adapter(transcribe=transcribe, vocabulary=vocabulary, checkpoint=checkpoint, restore=restore, fixes=fixes)


def ensure():
    try:
        return _adapter(DOMAIN)
    except ValueError:
        a = make_adapter()
        register(DOMAIN, a)
        return a


# ------------------------------------------------------------------------------------------------ pictures

def checker(w, h, cell=8):
    y, x = np.mgrid[:h, :w]
    c = np.where(((x // cell) + (y // cell)) % 2, 205, 232).astype(np.uint8)
    return np.stack([c, c, c, np.full_like(c, 255)], -1)


def on_checker(img, size):
    """Fit an RGBA image into a size x size tile on a checkerboard (nearest neighbour when enlarging pixel art)."""
    h, w = img.shape[:2]
    s = min(size / w, size / h)
    method = Image.NEAREST if s >= 2 or max(h, w) <= 256 else Image.LANCZOS
    nw, nh = max(1, int(w * s)), max(1, int(h * s))
    part = Image.fromarray(img, 'RGBA').resize((nw, nh), method)
    tile = Image.fromarray(checker(size, size), 'RGBA')
    tile.alpha_composite(part, ((size - nw) // 2, (size - nh) // 2))
    return tile


def sprite_strip(frames, tile=200, onion=True, anchor='feet'):
    """One row: onion skin of every frame (alignment shows as a crisp ghost) plus the frames themselves."""
    h, w = frames[0].shape[:2]
    over = np.zeros((h, w, 4), np.float32)
    for f in frames:
        if f.shape[:2] != (h, w):
            continue
        a = f[..., 3:].astype(np.float32) / 255 / len(frames) * 1.6
        over[..., :3] = over[..., :3] * (1 - a) + f[..., :3] * a
        over[..., 3:] = over[..., 3:] + a * 255 * (1 - over[..., 3:] / 255)
    cells = ([np.clip(over, 0, 255).astype(np.uint8)] if onion else []) + list(frames)
    row = Image.new('RGBA', (tile * len(cells), tile), (30, 32, 36, 255))
    for i, c in enumerate(cells):
        t = on_checker(c, tile - 6)
        if anchor == 'feet':
            d = ImageDraw.Draw(t)
            s = min((tile - 6) / c.shape[1], (tile - 6) / c.shape[0])
            y = int((tile - 6 - c.shape[0] * s) / 2 + (c.shape[0] - max(2, int(.04 * c.shape[0]))) * s)
            d.line([(0, y), (tile, y)], fill=(0, 160, 255, 160), width=1)
        row.paste(t, (i * tile + 3, 3))
    return row


def render_state(source, path, tile=320):
    if source['kind'] == 'sprites':
        frames = [load(p) for p in _frames(source)]
        sprite_strip(frames, 180, anchor=_state(source).get('anchor', 'feet')).convert('RGB').save(path)
    else:
        on_checker(load(_work(source) / 'image.png'), tile).convert('RGB').save(path)


def stages_image(rows, destination, title):
    """rows: [(caption, note, png, status)] -> a grid of tiles (single images) or stacked strips (sprites)."""
    pics = [Image.open(r[2]).convert('RGB') for r in rows]
    wide = pics[0].width > 1.5 * pics[0].height
    colour = {'start': (150, 160, 175), 'kept': (90, 200, 120), 'kept-bundle': (90, 200, 120), 'reverted': (230, 100, 90),
              'result': (120, 190, 255)}
    if wide:
        label = 330
        width = label + max(p.width for p in pics)
        sheet = Image.new('RGB', (width, 40 + sum(p.height + 8 for p in pics)), (22, 24, 28))
        d = ImageDraw.Draw(sheet)
        d.text((10, 12), title, fill=(240, 240, 240))
        y = 40
        for (caption, note, _, status), p in zip(rows, pics):
            d.text((10, y + 8), caption[:52], fill=colour.get(status, (230, 230, 230)))
            for k, line in enumerate(_wrap(note, 50)[:6]):
                d.text((10, y + 28 + 14 * k), line, fill=(175, 180, 190))
            sheet.paste(p, (label, y))
            y += p.height + 8
    else:
        t = pics[0].width
        cols = min(5, len(pics))
        nrows = -(-len(pics) // cols)
        sheet = Image.new('RGB', (cols * (t + 10) + 10, 40 + nrows * (t + 74)), (22, 24, 28))
        d = ImageDraw.Draw(sheet)
        d.text((10, 12), title, fill=(240, 240, 240))
        for i, ((caption, note, _, status), p) in enumerate(zip(rows, pics)):
            x, y = 10 + (i % cols) * (t + 10), 40 + (i // cols) * (t + 74)
            sheet.paste(p, (x, y))
            if status == 'reverted':
                d.rectangle([x, y, x + t - 1, y + t - 1], outline=(230, 100, 90), width=3)
            d.text((x, y + t + 4), caption[:48], fill=colour.get(status, (230, 230, 230)))
            for k, line in enumerate(_wrap(note, 46)[:3]):
                d.text((x, y + t + 20 + 14 * k), line, fill=(175, 180, 190))
    sheet.save(destination)


def _wrap(text, n):
    words, lines, cur = str(text).split(), [], ''
    for w in words:
        if len(cur) + len(w) + 1 > n:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + ' ' + w).strip()
    return lines + ([cur] if cur else [])


# ------------------------------------------------------------------------------------------------ setup per kind

def tight_backdrop(cells, colour):
    """Whether one flat colour goes around the figure of every cell, with less room than border_key wants. What meets a
    ring of the cell on all of it is a card or a tile with a frame, not a figure, and so are many pieces of a size: bricks or
    stones with mortar around each. Magenta in the corners is always a backdrop: nothing else is drawn on it."""
    magenta = dist(np.array(colour), MAGENTA) < 12
    for cell in cells:
        flat, share = (dist(cell, colour) < 12) & (cell[..., 3] == 255), 1
        if magenta and flat[[0, 0, -1, -1], [0, -1, 0, -1]].all():
            continue
        pieces = np.bincount(ndimage.label(~flat, structure=np.ones((3, 3)))[0].ravel())[1:]
        if len(pieces) and pieces.max() < .75 * pieces.sum():  # a figure with its loose sword is mostly one piece
            return False
        for depth in range((min(flat.shape) + 1) // 2):
            inner = flat[1:-1, 1:-1]
            share = (flat.sum() - inner.sum()) / (flat.size - inner.size)
            if share < .8:
                break
            flat = inner
        if share < .8 and (depth == 0 or share < .2):
            return False
    return True


def refuse_grid(img, rows, columns):
    """Rows and columns that cannot be a sheet end in one plain sentence. 0 means not given."""
    h, w = img.shape[:2]
    if rows < 0 or columns < 0:
        raise SystemExit('Rows and columns are whole numbers from 1 up. Leave them out to have the figures found.')
    if max(rows, 1) * max(columns, 1) > 1000 or rows > 1 and h // rows < 4 or columns > 1 and w // columns < 4:
        raise SystemExit(f'{rows or 1} rows and {columns or 1} columns do not fit on a picture of {w}x{h} px: a sheet has at most '
                         '1000 frames of at least 4x4 px. Give the rows and columns the sheet was drawn with, or leave them out.')


def grid_off(mask, lines, rows, columns, used):
    """How the asked grid misses the figures: (asked, found, 2 when it was used and cuts through them, else 1), None
    when it fits or the figures sit in no even grid of their own (a hole, a loose part and an effect prove nothing),
    or True when whole frames may touch each other: then a right line between two of them looks like a cut."""
    per, boxes = len(lines[0]), [b for line in lines for b in line]
    found = len(lines), per
    r, c = rows or found[0], columns or per
    sizes = [(b[2] - b[0]) * (b[3] - b[1]) for b in boxes]
    if (r, c) == found or any(len(line) != per for line in lines) or max(sizes) > 2.5 * min(sizes):
        return None
    middles = [sorted((b[0] + b[2]) / 2 for b in line) for line in lines]
    middles.append([float(np.median([(b[1] + b[3]) / 2 for b in line])) for line in lines])
    for at in middles:
        steps = np.diff(at)
        if len(steps) > 1 and steps.max() > 1.25 * steps.min():
            return None
    ch, cw = mask.shape[0] // r, mask.shape[1] // c
    # a line through a third of a figure cuts a body, not a sword tip that reaches into the next frame
    cut = any(mask[b[1]:b[3], x].sum() >= .3 * (b[3] - b[1]) for b in boxes for x in range(cw, cw * c, cw) if b[0] < x < b[2]) \
        or any(mask[y, b[0]:b[2]].sum() >= .3 * (b[2] - b[0]) for b in boxes for y in range(ch, ch * r, ch) if b[1] < y < b[3])
    cells = {((b[1] + b[3]) // 2 // ch, (b[0] + b[2]) // 2 // cw) for b in boxes}
    if not cut and len(cells) == len(boxes):
        return None
    spans = [(b[2] - b[0]) / cw for b in boxes] + [(b[3] - b[1]) / ch for b in boxes]
    whole_frames = r % found[0] == c % per == 0 and any(round(n) > 1 and abs(n - round(n)) <= .25 for n in spans)
    if found == (1, 1) or used and whole_frames:
        return True
    return f'{rows or "?"}x{columns or "?"}', f'{found[0]}x{per}', 2 if cut and used else 1


def split_sheet(img, rows=0, columns=0):
    """Frames of a sprite sheet: separate figures found on the keyed mask (reading order), or an even grid when the
    figure count does not match rows x columns. Returns (cells as (x0,y0,x1,y1), how). After a figure split,
    split_sheet.owner is (label map, the figure label of each cell): a cell wider than the spacing must not keep a
    neighbour's staff tip. split_sheet.off tells when rows and columns do not fit, or that this cannot be told (see
    grid_off)."""
    split_sheet.owner, split_sheet.off = None, None
    refuse_grid(img, rows, columns)
    colour, uniform, opaque = border_key(img)
    # on an opaque sheet the figures are what differs from the colour its border has; a scene has no such colour
    mask = solid(img) if opaque < .95 or uniform <= .5 else dist(img, colour) > 60
    mask &= not mask.all()
    want = rows * columns

    def figures(iterations):
        labels, n = ndimage.label(ndimage.binary_dilation(mask, iterations=iterations) if iterations else mask)
        found = []
        if n:
            sizes = ndimage.sum(mask, labels, index=np.arange(1, n + 1))
            for i in np.nonzero(sizes > .15 * sizes.max())[0] + 1:
                found.append((*bbox((labels == i) & mask), int(i)))  # the figure's own pixels, not the grown gap
        figures.labels = labels
        return found
    # a loose part (a staff tip, a hat star) joins its figure through a small grown gap; figures drawn close together
    # need a smaller one, so when the count misses the asked grid the gap shrinks until it matches
    wide = max(2, int(.01 * max(img.shape[:2])))
    boxes = figures(wide)
    labels = figures.labels
    if want and len(boxes) != want:
        for iterations in sorted({wide // 2, wide // 4, 2, 1}, reverse=True):
            tried = figures(iterations)
            if len(tried) == want:
                boxes, labels = tried, figures.labels
                break
    lines = []
    if boxes:
        heights = np.median([b[3] - b[1] for b in boxes])
        boxes.sort(key=lambda b: (b[1] + b[3]) / 2)
        lines, cur = [], [boxes[0]]
        for b in boxes[1:]:
            if (b[1] + b[3]) / 2 - (cur[-1][1] + cur[-1][3]) / 2 > heights * .5:
                lines.append(cur)
                cur = [b]
            else:
                cur.append(b)
        lines.append(cur)
        split_sheet.off = grid_off(mask, lines, rows, columns, used=want and len(boxes) != want)
    if len(boxes) < 2 and (rows, columns) != (1, 1) and split_sheet.off is None and (not boxes or not rows and not columns):
        split_sheet.off = True
    if boxes and (not want or len(boxes) == want) and not (len(boxes) == 1 and max(rows, columns) > 1):
        # a finished sheet (an export, or art laid on an exact grid): every figure inside its own equal cell -> those cells
        per = len(lines[0])
        H, W = img.shape[:2]
        if all(len(line) == per for line in lines) and W % per == 0 and H % len(lines) == 0:
            gw, gh = W // per, H // len(lines)
            exact = [(c * gw, r * gh, (c + 1) * gw, (r + 1) * gh) for r, line in enumerate(lines)
                     for c, _ in enumerate(sorted(line, key=lambda b: b[0]))]
            placed = [b for line in lines for b in sorted(line, key=lambda b: b[0])]
            if all(e[0] <= b[0] and b[2] <= e[2] and e[1] <= b[1] and b[3] <= e[3] for e, b in zip(exact, placed)):
                return exact, f'{len(exact)} figures on an exact {len(lines)}x{per} grid'
        # room around the widest figure for the ladder's aligning (a lunge frame moves far): the grown gap on each side
        cw = int(max(b[2] - b[0] for b in boxes) * 1.12) + 8 + 2 * wide
        ch = int(max(b[3] - b[1] for b in boxes) * 1.12) + 8 + 2 * wide
        cells, ids = [], []
        # cells sit on an even grid fitted to the figures' spacing, so each frame keeps the drift it was drawn with
        # (aligning is the ladder's job, visible and reversible, not the splitter's)
        for line in lines:
            line = sorted(line, key=lambda b: b[0])
            cx = np.array([(b[0] + b[2]) / 2 for b in line])
            k = np.arange(len(line))
            fit = np.polyval(np.polyfit(k, cx, 1), k) if len(line) > 1 else cx
            bottom = float(np.median([b[3] for b in line]))
            for b, x in zip(line, fit):
                cells.append((int(round(x - cw / 2)), int(round(bottom + .06 * ch - ch)), cw, ch))
                ids.append(b[4])
        split_sheet.owner = (labels, ids)
        return [(x, y, x + w, y + h) for x, y, w, h in cells], f'{len(cells)} figures found ({len(lines)} rows)'
    rows, columns = rows or 1, columns or max(1, len(boxes))
    h, w = img.shape[:2]
    cw, ch = w // columns, h // rows  # one cell size for every frame (engines and the ladder expect equal cells)
    return [(c * cw, r * ch, (c + 1) * cw, (r + 1) * ch) for r in range(rows) for c in range(columns)], f'even {rows}x{columns} grid'


def grid_clean(img, rows, columns, band=2, share=.02):
    """True when an even rows x columns grid cuts through no figure: each line between cells touches the figure on
    less than `share` of its length (the model drew every frame inside its own cell)."""
    colour, uniform, opaque = border_key(img)
    mask = solid(img) if opaque < .95 else dist(img, colour) > 60
    h, w = mask.shape
    cw, ch = w // columns, h // rows
    lines = [mask[:, max(0, c * cw - band):c * cw + band].any(1) for c in range(1, columns)]
    lines += [mask[max(0, r * ch - band):r * ch + band, :].any(0) for r in range(1, rows)]
    return all(float(line.mean()) < share for line in lines)


def cut_grid(img, rows, columns, reach=.3, graze=.2):
    """Frames cut where the least ink is: each row line near its even place, then each column line near its even place
    inside that row. Refused (None) when a cut crosses the drawing on more than `graze` of the row height (that would
    cut a body, not graze an effect) or a part holds no figure. Pixels past a cut belong to the neighbour's cell."""
    colour, uniform, opaque = border_key(img)
    mask = solid(img) if opaque < .95 else dist(img, colour) > 60
    H, W = mask.shape
    rp = mask.sum(1)
    ys = [0]
    for r in range(1, rows):
        n, d = r * H // rows, int(reach * H / rows)
        ys.append(n - d + int(np.argmin(rp[n - d:n + d])))
    ys.append(H)
    parts = []
    for r in range(rows):
        band = mask[ys[r]:ys[r + 1]]
        cp, hb = band.sum(0), band.shape[0]
        xs = [0]
        for c in range(1, columns):
            n, d = c * W // columns, int(reach * W / columns)
            x = n - d + int(np.argmin(cp[n - d:n + d]))
            if cp[x] > graze * hb:
                return None
            xs.append(x)
        xs.append(W)
        parts += [(xs[c], ys[r], xs[c + 1], ys[r + 1]) for c in range(columns)]
    ink = [int(mask[y0:y1, x0:x1].sum()) for x0, y0, x1, y1 in parts]
    if min(ink) < .1 * float(np.median(ink)):
        return None
    labels = np.zeros(mask.shape, np.int64)
    for i, (x0, y0, x1, y1) in enumerate(parts):
        labels[y0:y1, x0:x1][mask[y0:y1, x0:x1]] = i + 1
    cw = max(x1 - x0 for x0, y0, x1, y1 in parts)
    ch = max(y1 - y0 for x0, y0, x1, y1 in parts)
    cells = []
    for x0, y0, x1, y1 in parts:  # equal cells centred on each part, bottoms on the row's lower line
        cx = (x0 + x1) // 2
        cells.append((cx - cw // 2, y1 - ch, cx - cw // 2 + cw, y1))
    split_sheet.owner = (labels, list(range(1, len(parts) + 1)))
    return cells, f'{len(parts)} frames cut between figures where the least ink is ({rows}x{columns})'


def crop_cell(img, box, fill):
    x0, y0, x1, y1 = box
    h, w = img.shape[:2]
    out = np.zeros((max(0, y1 - y0), max(0, x1 - x0), 4), np.uint8)
    if out.size == 0:
        return out
    out[...] = list(fill) + [255] if fill is not None else 0
    sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if sx1 > sx0 and sy1 > sy0:
        out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = img[sy0:sy1, sx0:sx1]
    return out


def setup(kind, image, out, opts, look=False):
    """The working copy of one image. ``look``: it will only be measured, so nothing to compare an edit with is kept."""
    work = out / SCRATCH / 'work'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    img = load(image)
    state = {'kind': kind, 'region': [0.0, 0.0, 1.0, 1.0], 'key': None, 'look': look}
    source = {'kind': kind, 'work': str(work), 'out': str(out), 'reference': str(out / 'reference.png')}
    notes = []
    h, w = img.shape[:2]
    if kind == 'scan' and h * w > MOST:  # a phone photo of 48 million pixels holds no more line than one of 16
        s = (MOST / (h * w)) ** .5
        img = premultiplied_resize(img, (int(w * s), int(h * s)))
        notes.append(f'worked at {img.shape[1]}x{img.shape[0]} px, the picture has {w}x{h}')
    elif h * w > 4 * MOST:
        raise SystemExit(f'This picture has {w}x{h} px, more than fits in memory while it is worked on. Give one of at most 8192x8192 px, '
                         'or its parts one by one.')
    flat = bool(opaque_background(img)) and kind != 'scan'
    if kind in ('pixel', 'cutout') and not flat:
        rim, drawn = rim_key(img)
        state['line' if drawn else 'key'] = rim
    if kind in ('pixel', 'cutout'):  # read now: a pad around the figure would hide it; a tile may well end at its edge
        state['cutSide'] = None if kind == 'pixel' and on_tile(img) else cut_off(img)
    if not look:  # the subject the fidelity guards compare against
        save(key_out(img, border_key(img)[0]) if flat else without_rim(img, state['key']), out / 'reference.png')
    if not flat:
        if img[..., 3].min() < 255 and kind != 'scan':
            corners = img[[0, 0, -1, -1], [0, -1, 0, -1]]
            if corners[:, 3].max() == 0:
                notes.append('input already transparent')
    if kind == 'pixel':
        state.update(size=int(opts.get('size') or 0), colours=int(opts.get('colours') or 16), outline=bool(opts.get('outline', True)),
                     tile=on_tile(img), native=max(img.shape[:2]) <= 256 or own_size(img))
        state['few'] = state['native'] is False and np.isin(img[..., 3], (0, 255)).all().item() and colours(img) <= 256
        save(img, work / 'image.png')
    elif kind == 'cutout':
        # a transparent input already on a power-of-two canvas (a finished asset being re-checked) keeps that canvas
        is_pow2 = not opaque_background(img) and not any(v & (v - 1) for v in img.shape[:2])
        state.update(size=int(opts.get('size') or 0), pad=int(opts.get('pad') or 4), pow2=bool(opts.get('pow2')) or is_pow2)
        save(img, work / 'image.png')
    elif kind == 'scan':
        save(img, work / 'image.png')
        if not look:
            paper, _ = paper_mask(img)
            area = paper if paper.mean() > .2 else np.ones(paper.shape, bool)
            facts, blind = scan_facts(img)
            state.update(paperArea0=int(area.sum()), ink0=ink_count(img, area), marks0=facts['marks'], painted='painted' in blind)
    else:
        state.update(anchor=opts.get('anchor') or 'feet', style=opts.get('style') or 'painted', colours=int(opts.get('colours') or 24),
                     size=int(opts.get('size') or 0), fps=int(opts.get('fps') or 10), action=opts.get('action') or 'default',
                     loop=bool(opts.get('loop')), columns=int(opts.get('columns') or 0))
        if opts.get('character'):
            # an animation: the character it was drawn from is the reference for facing and identity colour
            char = load(opts['character'])
            state.update(character=str(Path(opts['character']).resolve()),
                         charPalette=palette_of(char[solid(char)][:, :3], 32).astype(int).tolist())
        rows_, cols_ = int(opts.get('rows') or 0), int(opts.get('columns') or 0)
        cells, how = split_sheet(img, rows_, cols_)
        off = None if opts.get('figures') else split_sheet.off
        state.update(grid=None if off is True else off, touch=off is True)
        if opts.get('figures') and how.startswith('even') and rows_ * cols_ and not grid_clean(img, rows_, cols_):
            # a drawn sheet whose frames do not sit in an even grid: cut each row where the least ink is, when those cuts
            # only graze effects (a seal or a spray reaching toward the next frame); otherwise keep the figures the
            # model drew, never cut one
            cut = cut_grid(img, rows_, cols_)
            if cut:
                cells, how = cut
            else:
                cells, how = split_sheet(img)
                how += f' (asked {rows_ * cols_})'
        colour, uniform, opaque = border_key(img)
        fill = colour if opaque > .95 and uniform > .8 else None
        room = 0
        if fill is None and opaque > .95 and len(cells) > 1:  # figures that nearly fill their cells: the sheet's edge shows what they stand on
            edge = border_key(img, 1)[0]
            if tight_backdrop([crop_cell(img, box, None) for box in cells], edge):
                fill, room = edge, 8
        (work / 'frames').mkdir()
        (work / 'originals').mkdir()
        frames = []
        owner = split_sheet.owner
        for i, box in enumerate(cells):
            cell = crop_cell(img, box, fill)
            if owner is not None:
                # pixels of another figure that reach into this cell become background
                x0, y0, x1, y1 = box
                part = np.zeros(cell.shape[:2], np.int64)
                sy0, sx0 = max(0, y0), max(0, x0)
                sy1, sx1 = min(img.shape[0], y1), min(img.shape[1], x1)
                part[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = owner[0][sy0:sy1, sx0:sx1]
                other = (part > 0) & (part != owner[1][i])
                cell[other] = list(fill) + [255] if fill is not None else 0
            if room:
                cell = crop_cell(cell, (-room, -room, cell.shape[1] + room, cell.shape[0] + room), fill)
            save(cell, work / 'frames' / f'f{i:02d}.png')
            frames.append(cell)
        # an opaque sheet without a backdrop: nothing will be cut out of it. Pixel tiles of ground or water are meant to be so
        uncut = 0 if fill is not None or (img[..., 3] < 128).any() else sum(not opaque_background(cell) for cell in frames)
        tiles = bool(uncut and rows_ and cols_ and (state['style'] == 'pixel' or colours(img) <= 256))
        state.update(uncut=0 if tiles else uncut, tiles=tiles)
        rims = [found for found in map(rim_key, frames) if found[0]] if fill is None else []
        # a selection or a hit flash goes around some frames only: a rim is a leftover when a frame has it mixed with the figure
        state['key'] = next((rim for rim, drawn in rims if not drawn), None)
        state['line'] = rims[0][0] if rims and not state['key'] else None
        originals = {}
        for i, cell in enumerate([] if look else frames):
            # the frame's own shape as the source drew it: the guard that no edit eats the figure
            ref = key_out(cell, colour) if fill is not None else without_rim(cell, state['key'])
            m = solid(ref)
            b = bbox(m)
            if b:
                Image.fromarray(m[b[1]:b[3], b[0]:b[2]].astype(np.uint8) * 255).save(work / 'originals' / f'f{i:02d}.png')
                originals[f'f{i:02d}'] = f'originals/f{i:02d}.png'
        # read now: lining the frames up takes a bob away, and that must not look like a sheet that never moved
        state.update(cells=cells, split=how, originals=originals, still=int(still(frames)))
        notes.append('split: ' + how)
        if state['grid']:
            notes.append('the figures sit in %s (rows x columns), not in the %s given' % (state['grid'][1], state['grid'][0]))
    if state['key']:
        notes.append('its rim still wears the screen it was cut from: %d,%d,%d' % tuple(state['key']))
    if state.get('line'):
        notes.append('a line in one exact colour runs around the figure and is kept: %d,%d,%d' % tuple(state['line']))
    (work / 'state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')
    return source, notes


# ------------------------------------------------------------------------------------------------ the loop

def _keys(verdict):
    return {(f['predicate'], f['node']) for f in verdict['findings']}


def _errors(verdict):
    return {(f['predicate'], f['node']) for f in verdict['findings'] if f.get('severity') == 'error'}


BUNDLE_FLOOR_SECONDS = 45  # clean-up time a big edit always gets, even past the run's budget
SILHOUETTE_FLOOR = .8   # a swap toward transparency may cost a cut-out at most a fifth of its silhouette


def toward_asset(before, after):
    """Why a bundle moved the image toward a finished game asset, or None. Findings that strictly shrink always count.
    So does clearing errors while trading them only for warnings (a 24 px downscale that leaves outline gaps, a key that
    leaves a 1% halo): the warnings have their own fixes next. And clearing the opaque background counts even when it
    surfaces a silhouette error, as long as the subject keeps at least SILHOUETTE_FLOOR of its shape."""
    old, new = _keys(before), _keys(after)
    if new < old:
        return 'findings shrank'
    e0, e1 = _errors(before), _errors(after)
    if e1 < e0:
        return f"errors {len(e0)} -> {len(e1)}, traded for warnings only"
    opaque = {k for k in e0 if k[0].endswith('-opaque-background')}
    if opaque and not opaque & e1:
        added = e1 - e0
        shape = [f['evidence'].get('measurements.silhouetteIoU', 1.0) for f in after['findings'] if '-silhouette-below-' in f['predicate']]
        if all('-silhouette-below-' in p for p, _ in added) and min(shape, default=1.0) >= SILHOUETTE_FLOOR:
            return 'opaque background cleared' + (f" (silhouette {min(shape):.2f})" if shape else '')
    return None


def _status_of(source, start):
    return source.get('_attempts', [])[start:]


def rung(source, action):
    return next((i for i, tier in enumerate(TIERS[source['kind']]) if action in tier), -1)


def _bundle(source, finding, root, deadline, log):
    """Apply a big edit the core reverted, let small fixes clean up after it (up to 8), keep the lot when it moved toward
    a finished asset (toward_asset: findings shrank, errors traded for warnings, or the opaque background cleared with
    the shape held); otherwise restore and prove the restore. Running out of time ends the clean-up, not the edit."""
    saved = checkpoint(source)
    base = _transcribe(DOMAIN, source)
    base_verdict = judge(base, root=str(root), record=False)
    base_keys = _keys(base_verdict)
    action = finding['fix']['action']
    note = _adapter(DOMAIN).fixes[action](source, finding)
    after = judge(_transcribe(DOMAIN, source), root=str(root), record=False)
    steps, tried = [], set()
    # a loaded PC can spend the whole budget on the edit itself: its clean-ups always get a short floor
    deadline = max(deadline, time.perf_counter() + BUNDLE_FLOOR_SECONDS)
    if (finding['predicate'], finding['node']) in _keys(after):
        restore(source, saved)
        return None
    fixes = _adapter(DOMAIN).fixes
    for _ in range(8):
        if _keys(after) < base_keys or time.perf_counter() > deadline:
            break
        # only what this edit introduced is cleaned up: older findings wait for their own tier
        fresh = [f for f in after['findings'] if (f['predicate'], f['node']) not in base_keys]
        # ... by a small fix or a later rung of the ladder, never the edit itself or an earlier rung
        allowed = sorted({a for f in fresh for a in [f['fix']['action'], *f['fix'].get('alternatives', [])]
                          if a in fixes and (a in SMALL or rung(source, a) > rung(source, action)) and a not in tried and a != action})
        if not allowed:
            break
        result = improve(DOMAIN, source, {'max_steps': 1, 'max_seconds': min(300, max(5, deadline - time.perf_counter())),
                                          'allowed_fixes': allowed}, root=str(root))
        if not result['steps']:
            break
        st = result['steps'][-1]
        act = st['finding']['fix']['action']
        steps.append({'action': act, 'status': st['status'], 'edit': (st.get('fix') or {}).get('edit')})
        if source.get('_attempts'):
            source['_attempts'][-1]['status'] = 'bundle-' + st['status']
        log(f"      bundle {st['status']:8} {act:20} {steps[-1]['edit']}")
        if st['status'] == 'kept':
            after = result['verdict']
        else:
            tried.add(act)
    why = toward_asset(base_verdict, after)
    if why:
        return {'edit': note.get('edit'), 'followUps': steps, 'findings': len(after['findings']), 'why': why}
    left = sorted(f"{p}@{n}" for p, n in _keys(after) - base_keys)
    gone = sorted(f"{p}@{n}" for p, n in base_keys - _keys(after))
    log(f"      bundle dropped: new {left or '-'}; removed {gone or '-'}")
    restore(source, saved)
    if _transcribe(DOMAIN, source)['sha256'] != base['sha256']:
        raise RuntimeError('Bundle rollback did not restore the observed scene')
    return None


def refine(source, *, seconds=120, steps=200, root=None, log=print):
    """LAYA's ladder: big edits first; one reversible edit at a time through the shared Scene core, kept only when the
    findings strictly shrink; a reverted big edit gets a bundle try; stop when no edit helps or time runs out."""
    ensure()
    root = Path(root or source['out'])
    started = time.perf_counter()
    first = _transcribe(DOMAIN, source)
    first_verdict = judge(first, root=str(root), record=False)
    verdict = first_verdict
    tiers = TIERS[source['kind']]
    blocked, history = set(), []
    log(f"LAYA 2D {source['kind']}: {len(verdict['findings'])} findings at start "
        f"({', '.join(sorted({f['predicate'] for f in verdict['findings']}))})")
    while len(history) < steps and time.perf_counter() - started < seconds:
        open_actions = {f['fix']['action'] for f in verdict['findings']} | \
                       {a for f in verdict['findings'] for a in f['fix'].get('alternatives', [])}
        tier = next((t for t in tiers if any(a in open_actions and a not in blocked for a in t)), None)
        if tier is None:
            break
        allowed = [a for a in tier if a not in blocked]
        left = seconds - (time.perf_counter() - started)
        if left < 2:
            break
        mark = len(source.get('_attempts', []))
        result = improve(DOMAIN, source, {'max_steps': 1, 'max_seconds': min(300, left), 'allowed_fixes': allowed}, root=str(root))
        if not result['steps']:
            blocked.update(allowed)
            continue
        st = result['steps'][-1]
        action = st['finding']['fix']['action']
        edit = (st.get('fix') or {}).get('edit')
        status = st['status']
        verdict = result['verdict']
        attempt = (source.get('_attempts') or [None])[-1] if len(source.get('_attempts', [])) > mark else None
        row = {'action': action, 'predicate': st['finding']['predicate'], 'node': st['finding']['node'], 'status': status,
               'edit': edit, 'findings': len(verdict['findings']), 'at': round(time.perf_counter() - started, 1),
               'png': attempt['png'] if attempt else None}
        history.append(row)
        log(f"  {status:8} {action:20} {st['finding']['predicate']} on {st['finding']['node']}: {edit}  [{row['at']} s]")
        if status == 'kept':
            blocked.clear()
            continue
        if (st.get('fix') or {}).get('changed') is False:
            blocked.add(action)
            continue
        if action in BUNDLED:
            mark = len(source.get('_attempts', []))
            kept = _bundle(source, st['finding'], root, started + seconds, log)
            if kept:
                shot = Path(source['out']) / SCRATCH / 'attempts' / f"{len(source['_attempts']):03d}-bundle.png"
                render_state(source, shot)
                history.append({'action': action, 'predicate': st['finding']['predicate'], 'node': st['finding']['node'],
                                'status': 'kept-bundle', 'edit': kept['edit'], 'followUps': kept['followUps'],
                                'findings': kept['findings'], 'why': kept['why'], 'at': round(time.perf_counter() - started, 1), 'png': str(shot)})
                log(f"  kept bundle: {kept['edit']} + {sum(f['status'] == 'kept' for f in kept['followUps'])} clean-ups, "
                    f"{kept['findings']} findings ({kept['why']})  [{history[-1]['at']} s]")
                blocked.clear()
                verdict = judge(_transcribe(DOMAIN, source), root=str(root), record=False)
                continue
        blocked.add(action)
    final = _transcribe(DOMAIN, source)
    end = judge(final, root=str(root), record=False)
    return {'seconds': round(time.perf_counter() - started, 1), 'steps': history,
            'start': {'findings': [f['predicate'] + '@' + f['node'] for f in first_verdict['findings']],
                      'nodes': [{'id': n['id'], 'measurements': told(n)} for n in first['nodes']]},
            'end': {'findings': [f['predicate'] + '@' + f['node'] for f in end['findings']],
                    'nodes': [{'id': n['id'], 'measurements': told(n)} for n in final['nodes']],
                    'notJudged': not_judged(final['nodes'])}}


# ------------------------------------------------------------------------------------------------ outputs

def export(source, out, name):
    kind = source['kind']
    work = _work(source)
    files = {}
    if kind in ('pixel', 'cutout', 'scan'):
        img = load(work / 'image.png')
        main = out / f'{name}.png'
        save(img, main)
        files['image'] = str(main)
        if kind == 'pixel':
            s = max(1, 512 // max(img.shape[:2]))
            Image.fromarray(img, 'RGBA').resize((img.shape[1] * s, img.shape[0] * s), Image.NEAREST).save(out / f'{name}@{s}x.png')
            pal = np.unique(img[solid(img)][:, :3], axis=0)
            if len(pal):
                order = np.argsort((pal * [.299, .587, .114]).sum(-1))
                sw = Image.new('RGB', (24 * len(pal), 24))
                for i, c in enumerate(pal[order]):
                    sw.paste(tuple(int(v) for v in c), (24 * i, 0, 24 * i + 24, 24))
                sw.save(out / 'palette.png')
                files['palette'] = [('#%02x%02x%02x' % tuple(int(v) for v in c)) for c in pal[order]]
            files['preview'] = str(out / f'{name}@{s}x.png')
        if kind == 'scan':
            l = lum(img)
            a = np.clip((.94 - l) / .8, 0, 1) ** .85
            art = np.zeros_like(img)
            rgb = img[..., :3].astype(np.float32)
            safe = np.maximum(a, 1e-3)[..., None]
            art[..., :3] = np.clip((rgb - (1 - a[..., None]) * 255) / safe, 0, 255).round()
            art[..., 3] = (a * 255).round()
            save(art, out / f'{name}-lineart.png')
            files['lineart'] = str(out / f'{name}-lineart.png')
    else:
        frames = [load(p) for p in _frames(source)]
        h, w = frames[0].shape[:2]
        state = _state(source)
        cols = min(len(frames), max(1, int(state.get('columns') or round(np.sqrt(len(frames) * 2)))))
        rows = -(-len(frames) // cols)
        sheet = np.zeros((rows * h, cols * w, 4), np.uint8)
        (out / 'frames').mkdir(exist_ok=True)
        meta = []
        pad = max(2, int(.04 * h))
        for i, f in enumerate(frames):
            r, c = divmod(i, cols)
            sheet[r * h:(r + 1) * h, c * w:(c + 1) * w] = f
            save(f, out / 'frames' / f'{name}_{i:02d}.png')
            pivot = [0.5, round((h - pad) / h, 4)] if state.get('anchor', 'feet') == 'feet' else [0.5, 0.5]
            meta.append({'name': f'{name}_{i:02d}', 'x': c * w, 'y': r * h, 'w': w, 'h': h, 'pivot': pivot})
        save(bleed(sheet), out / f'{name}-sheet.png')
        fps = int(state.get('fps') or 10)
        action = str(state.get('action') or 'default')
        loop = bool(state.get('loop', True)) if state.get('character') else True
        (out / f'{name}-sheet.json').write_text(json.dumps({'schema': 'neyvia.spritesheet/1', 'image': f'{name}-sheet.png',
                                                            'cell': [w, h], 'fps': fps, 'loop': loop, 'animation': action,
                                                            'anchor': state.get('anchor', 'feet'),
                                                            'pivotMeaning': 'fraction of the cell from top-left (Unity/Godot)',
                                                            'frames': meta}, indent=1), encoding='utf-8')
        # engine imports: Aseprite JSON (Phaser, Unity and Defold importers read it) and a Godot 4 SpriteFrames resource
        ms = round(1000 / fps)
        ase = {'frames': [{'filename': f['name'], 'frame': {'x': f['x'], 'y': f['y'], 'w': w, 'h': h}, 'rotated': False,
                           'trimmed': False, 'spriteSourceSize': {'x': 0, 'y': 0, 'w': w, 'h': h}, 'sourceSize': {'w': w, 'h': h},
                           'duration': ms} for f in meta],
               'meta': {'app': 'Neyvia LAYA 2D', 'version': '1', 'image': f'{name}-sheet.png', 'format': 'RGBA8888',
                        'size': {'w': cols * w, 'h': rows * h}, 'scale': '1',
                        'frameTags': [{'name': action, 'from': 0, 'to': len(frames) - 1,
                                       'direction': 'forward', 'repeat': '0' if loop else '1'}]}}
        (out / f'{name}-aseprite.json').write_text(json.dumps(ase, indent=1), encoding='utf-8')
        tres = [f'[gd_resource type="SpriteFrames" load_steps={len(frames) + 2} format=3]', '',
                f'[ext_resource type="Texture2D" path="res://{name}-sheet.png" id="1"]', '']
        for i, f in enumerate(meta):
            tres += [f'[sub_resource type="AtlasTexture" id="AtlasTexture_{i}"]', 'atlas = ExtResource("1")',
                     f"region = Rect2({f['x']}, {f['y']}, {w}, {h})", '']
        body = ', '.join('{\n"duration": 1.0,\n"texture": SubResource("AtlasTexture_%d")\n}' % i for i in range(len(meta)))
        tres += ['[resource]', 'animations = [{', f'"frames": [{body}],', f'"loop": {str(loop).lower()},',
                 f'"name": &"{action}",', f'"speed": {float(fps)}', '}]', '']
        (out / f'{name}.tres').write_text('\n'.join(tres), encoding='utf-8')
        gif = [Image.alpha_composite(Image.fromarray(checker(w, h, 16)), Image.fromarray(f)).convert('RGB') for f in frames]
        gif[0].save(out / f'{name}-preview.gif', save_all=True, append_images=gif[1:], duration=ms, loop=0)
        files.update(sheet=str(out / f'{name}-sheet.png'), json=str(out / f'{name}-sheet.json'),
                     aseprite=str(out / f'{name}-aseprite.json'), godot=str(out / f'{name}.tres'),
                     preview=str(out / f'{name}-preview.gif'), frames=str(out / 'frames'))
    return files


PROMPTS = {
    'pixel': "Pixel art game sprite of {p}, chunky pixels, limited palette, dark outline, centred, on a perfectly flat solid "
             "magenta background (#FF00FF), no shadow, no text.",
    'sprites': "Game sprite sheet: {p}. Exactly {rows} rows by {columns} columns of equal cells, one frame per cell, the same "
               "character size in every frame, on a perfectly flat solid magenta background (#FF00FF), no grid lines, no text, no shadows.",
    'cutout': "{p}. A single 2D game asset, centred, on a perfectly flat solid magenta background (#FF00FF), no shadow, no text. "
              "The asset itself must not be magenta.",
}


def generate(kind, prompt, out, opts):
    from grant_agent.neyvia_image_generate import generate_image
    text = PROMPTS[kind].format(p=prompt, rows=opts.get('rows') or 2, columns=opts.get('columns') or 4)
    started = time.perf_counter()
    result = generate_image(root=out / 'generation', request_id='gameart-' + hashlib.sha1(text.encode()).hexdigest()[:10],
                            prompt_text=text, size='1024x1024', out_path=out / 'input.png')
    if not result.get('ok'):
        raise SystemExit('Image generation failed: ' + str(result.get('message') or result.get('reason')))
    return out / 'input.png', {'prompt': text, 'seconds': round(time.perf_counter() - started, 1)}


def run(kind, *, image=None, prompt=None, out, name='asset', seconds=120, log=print, **opts):
    if kind not in KINDS:
        raise SystemExit(f'kind is one of {KINDS}')
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    generated = None
    if prompt:
        if kind == 'scan':
            raise SystemExit('A scan starts from a real photo or scan: give image')
        image, generated = generate(kind, prompt, out, opts)
        log(f"  drew the first picture in {generated['seconds']} s -> {image}")
    image = Path(image).resolve()
    if not image.is_file():
        raise SystemExit(f'No image at {image}')
    attempts = out / SCRATCH / 'attempts'
    if attempts.exists():
        shutil.rmtree(attempts)
    source, notes = setup(kind, image, out, opts)
    for n in notes:
        log('  ' + n)
    attempts.mkdir(exist_ok=True)
    first = attempts / 'start.png'
    render_state(source, first)
    receipt = refine(source, seconds=float(seconds), log=log)
    files = export(source, out, name)
    last = attempts / 'result.png'
    render_state(source, last)
    kept = [s for s in receipt['steps'] if s['status'] in ('kept', 'kept-bundle')]
    rows = [('input', f"{len(receipt['start']['findings'])} findings: " + ', '.join(sorted({f.split('@')[0] for f in receipt['start']['findings']})),
             str(first), 'start')]
    for s in receipt['steps']:
        if s.get('png'):
            follow = ''.join(f" +{f['action'].split('.')[1]}" for f in s.get('followUps', []) if f['status'] == 'kept')
            rows.append((f"{s['status']} {s['action']}", (s.get('edit') or '') + follow + f"  ({s['findings']} findings)", s['png'], s['status']))
    rows.append(('result', f"{len(receipt['end']['findings'])} findings left: " + ', '.join(sorted({f.split('@')[0] for f in receipt['end']['findings']})),
                 str(last), 'result'))
    stages_image(rows, out / 'stages.png', f"LAYA 2D {kind}: {len(kept)} edits kept, "
                 f"{sum(s['status'] == 'reverted' for s in receipt['steps'])} reverted, {receipt['seconds']} s, 0 model calls in the loop")
    files['stages'] = str(out / 'stages.png')
    result = {'schema': 'neyvia.laya2d/1', 'kind': kind, 'input': str(image), 'name': name, 'options': opts,
              'setup': notes, 'generated': generated, **receipt, 'files': files, 'modelCalls': 0, 'paidCalls': 0,
              'totalSeconds': round(time.perf_counter() - started, 1)}
    for s in result['steps']:
        s.pop('png', None)
    (out / 'receipt.json').write_text(json.dumps(result, indent=1, default=str), encoding='utf-8')
    log(f"LAYA 2D {kind}: {len(receipt['start']['findings'])} -> {len(receipt['end']['findings'])} findings, {len(kept)} kept, "
        f"{receipt['seconds']} s -> {out}")
    return result


# ------------------------------------------------------------------------------------------------ animation

# action -> (frames, fps, loops, what the drawing shows)
ACTIONS = {
    'idle': (4, 6, True, 'an idle loop: breathing, the chest rising and falling, a slight bob of the head and shoulders, feet planted'),
    'walk': (8, 10, True, 'a walk cycle: contact, down, passing and up poses for each leg, arms swinging opposite the legs'),
    'run': (6, 12, True, 'a run cycle with a flight phase where both feet leave the ground, body leaning forward, arms pumping'),
    'attack': (6, 12, False, 'a melee attack: an anticipation wind-up, a fast strike, follow-through, then recovery to the ready pose'),
    'cast': (6, 10, False, 'casting a spell: gathering energy, raising the hands, releasing it, recovering'),
    'jump': (6, 10, False, 'a jump: crouch, take-off, rising, peak, falling, landing crouch'),
    'hurt': (4, 10, False, 'taking a hit: recoiling backwards, wincing, recovering'),
    'death': (6, 8, False, 'a defeat: staggering, falling, lying still'),
}
# procedural motions: made from the character picture alone, no model at all (props, pickups, NPC idles, hit feedback)
MOTIONS = {'breathe': (4, 6), 'bob': (6, 8), 'squash': (6, 12), 'flash': (4, 12)}
SQUASH = [(1.0, 1.0), (1.06, .93), (1.12, .86), (1.06, .93), (.95, 1.07), (.98, 1.03)]
CHARACTER = ("Full-body 2D game character: {p}. Side view facing right, standing in a neutral ready pose, the whole body "
             "visible, centred, on a perfectly flat solid magenta background (#FF00FF), no shadow, no text. The character "
             "must not be magenta.")


def sheet_grid(n):
    rows = 1 if n <= 4 else 2
    return rows, -(-n // rows)


def animation_prompt(brief, n, loop, style):
    rows, cols = sheet_grid(n)
    return (f"Use the attached picture as the character reference. Draw a 2D game animation sprite sheet of exactly this "
            f"character - the same design, proportions, colours, outfit and art style{' (pixel art, chunky pixels)' if style == 'pixel' else ''} "
            f"- performing {brief}. {n} frames laid out in {rows} row{'s' if rows > 1 else ''} of {cols}, read left to right"
            f"{', top row first' if rows > 1 else ''}. Every frame shows the whole body facing the same direction as the reference, "
            f"at the same size, on the same ground line, with clear empty space between frames. "
            f"{'The last frame leads smoothly back into the first. ' if loop else ''}"
            f"Perfectly flat solid magenta background (#FF00FF), no grid lines, no frame numbers, no text, no shadows, "
            # a custom move (a blood spray, a seal glyph, a veil) is its effect: it stays, touching the figure in its own
            # frame so the splitter keeps it with that frame; the stock actions are the body alone
            f"{'no effects apart from the body' if brief in {v[3] for v in ACTIONS.values()} else 'effects that are part of the move stay inside the frame and touch the body, never reaching the next frame'}. "
            f"The character and its effects must not be magenta.")


def procedural(char, motion, n, pixel=False):
    """A one-row transparent sheet of n frames made from the character picture alone: breathe (squash and stretch about
    the feet), bob (float up and back), squash (jump anticipation and landing), flash (hit feedback)."""
    m = solid(char)
    x0, y0, x1, y1 = bbox(m)
    fig = char[y0:y1, x0:x1]
    fh, fw = fig.shape[:2]
    W, H = int(fw * 1.3) + 8, int(fh * 1.3) + 8
    method = Image.NEAREST if pixel else Image.LANCZOS
    sheet = np.zeros((H, W * n, 4), np.uint8)
    for i in range(n):
        t = i / n
        sx = sy = 1.0
        dy, flash = 0, 0.0
        if motion == 'breathe':
            k = np.sin(2 * np.pi * t)
            sx, sy = 1 - .015 * k, 1 + .03 * k
        elif motion == 'bob':
            dy = int(round(.06 * fh * (1 - np.cos(2 * np.pi * t)) / 2))
        elif motion == 'squash':
            sx, sy = SQUASH[i * len(SQUASH) // n]
        elif motion == 'flash' and i % 2:
            flash, sx, sy = .7, 1.03, .97
        nw, nh = max(1, int(round(fw * sx))), max(1, int(round(fh * sy)))
        part = premultiplied_resize(fig, (nw, nh), method) if (nw, nh) != (fw, fh) else fig.copy()
        if flash:
            pm = part[..., 3] > 0
            part[pm, :3] = np.clip(part[pm, :3] * (1 - flash) + 255 * flash, 0, 255).astype(np.uint8)
        bottom = H - int(.08 * H) - dy
        x = i * W + (W - nw) // 2
        sheet[bottom - nh:bottom, x:x + nw] = part
    return sheet


def animate(*, image=None, prompt=None, action='idle', frames=0, motion='breathe', out, name='character', seconds=180,
            size=128, style='painted', fps=0, loop=None, log=print):
    """A character (picture or prompt) and an action in; a game-ready animation out. Drawn: the image route draws the
    whole action as one sheet from the character picture (one call). Procedural: frames are made from the picture alone.
    Then the sprites ladder runs with the character as reference (no model calls) and the engine files are written."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    drawn = []
    if prompt and not image:
        from grant_agent.neyvia_image_generate import generate_image
        text = CHARACTER.format(p=prompt) + (' Pixel art, chunky pixels, limited palette, dark outline.' if style == 'pixel' else '')
        t = time.perf_counter()
        res = generate_image(root=out / 'generation', request_id='gameart-char-' + hashlib.sha1(text.encode()).hexdigest()[:10],
                             prompt_text=text, size='1024x1024', out_path=out / 'character-input.png')
        if not res.get('ok'):
            raise SystemExit('Image generation failed (character): ' + str(res.get('message') or res.get('reason')))
        drawn.append({'what': 'character', 'prompt': text, 'seconds': round(time.perf_counter() - t, 1)})
        image = out / 'character-input.png'
        log(f"  drew the character in {drawn[-1]['seconds']} s")
    image = Path(image).resolve()
    if not image.is_file():
        raise SystemExit(f'No image at {image}')
    src = load(image)
    keyed = key_out(src, border_key(src)[0]) if opaque_background(src) else src
    box = bbox(solid(keyed))
    if box is None:
        raise SystemExit('The character picture has no figure on it')
    pad = max(4, int(.04 * max(box[2] - box[0], box[3] - box[1])))
    char = crop_cell(keyed, (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), None)
    save(char, out / 'character.png')
    procedural_motion = motion in MOTIONS
    if procedural_motion:
        n0, fps0 = MOTIONS[motion]
        n = int(frames or n0)
        loops = True if loop is None else bool(loop)
        save(procedural(char, motion, n, style == 'pixel'), out / 'input.png')
        log(f"  {motion}: {n} frames made from the character picture (no model)")
        anchor = 'none' if motion == 'bob' else 'feet'
        action_name = motion
    elif motion == 'draw':
        n0, fps0, loops0, brief = ACTIONS.get(action, (6, 10, False, str(action)))
        n = max(2, min(12, int(frames or n0)))
        loops = loops0 if loop is None else bool(loop)
        on_key = np.zeros_like(char)
        on_key[...] = list(MAGENTA) + [255]
        a = char[..., 3:].astype(np.float32) / 255
        on_key[..., :3] = (char[..., :3] * a + np.asarray(MAGENTA) * (1 - a)).round().astype(np.uint8)
        save(on_key, out / 'character-on-key.png')
        from grant_agent.neyvia_image_generate import generate_image
        text = animation_prompt(brief, n, loops, style)
        t = time.perf_counter()
        res = generate_image(root=out / 'generation', request_id='gameart-anim-' + hashlib.sha1(text.encode()).hexdigest()[:10],
                             prompt_text=text, size='1536x1024', out_path=out / 'input.png', input_image=out / 'character-on-key.png')
        if not res.get('ok'):
            raise SystemExit('Image generation failed (animation): ' + str(res.get('message') or res.get('reason')))
        drawn.append({'what': 'animation', 'prompt': text, 'seconds': round(time.perf_counter() - t, 1)})
        log(f"  drew {action} ({n} frames) from the character in {drawn[-1]['seconds']} s")
        anchor = 'feet'
        action_name = str(action) if action in ACTIONS else 'custom'
    else:
        raise SystemExit(f"motion is draw or one of {sorted(MOTIONS)}")
    rows, cols = (1, n) if procedural_motion else sheet_grid(n)
    result = run('sprites', image=out / 'input.png', out=out, name=name, seconds=seconds, log=log, rows=rows, columns=cols,
                 anchor=anchor, style=style, size=int(size or 0), fps=int(fps or fps0), action=action_name, loop=loops,
                 character=str(out / 'character.png'), figures=True)
    result.update(kind='animate', animation={'action': action_name, 'motion': motion, 'framesAsked': n,
                                             'framesMade': len(list((out / 'frames').glob('*.png'))), 'fps': int(fps or fps0),
                                             'loop': loops, 'character': str(out / 'character.png'), 'from': str(image)},
                  generated=drawn or None, imageCalls=len(drawn), totalSeconds=round(time.perf_counter() - started, 1))
    result['files']['character'] = str(out / 'character.png')
    (out / 'receipt.json').write_text(json.dumps(result, indent=1, default=str), encoding='utf-8')
    return result


def check(kind, image, out=None, opts=None):
    """Measure and judge one image without changing it (a read-only look). The guard rules compare an edit with what was
    there before it; here nothing was edited, so they do not apply. ``complete`` is false when a rule had no fact, and
    ``notJudged`` says which part of the picture that leaves open."""
    import tempfile
    ensure()
    with tempfile.TemporaryDirectory() as tmp:
        source, notes = setup(kind, Path(image).resolve(), Path(tmp), dict(opts or {}), look=True)
        scene = _transcribe(DOMAIN, source)
        verdict = judge(scene, [r for r in vocabulary() if not r.get('guard')], record=False)
        return {'kind': kind, 'nodes': [{'id': n['id'], 'measurements': n['measurements']} for n in scene['nodes']],
                'findings': [{'predicate': f['predicate'], 'node': f['node'], 'severity': f['severity'], 'fix': f['fix']['action'],
                              'evidence': f['evidence']} for f in verdict['findings']],
                'complete': verdict['complete'], 'notJudged': not_judged(scene['nodes']), 'setup': notes}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('kind', choices=KINDS + ('animate',))
    given = ap.add_mutually_exclusive_group(required=True)
    given.add_argument('--image')
    given.add_argument('--prompt')
    ap.add_argument('--out', required=True)
    ap.add_argument('--name', default='asset')
    ap.add_argument('--seconds', type=float, default=120)
    ap.add_argument('--size', type=int)
    ap.add_argument('--colours', type=int)
    ap.add_argument('--no-outline', action='store_true')
    ap.add_argument('--rows', type=int)
    ap.add_argument('--columns', type=int)
    ap.add_argument('--anchor', choices=['feet', 'centre', 'none'])
    ap.add_argument('--style', choices=['painted', 'pixel'])
    ap.add_argument('--pad', type=int)
    ap.add_argument('--pow2', action='store_true')
    ap.add_argument('--check', action='store_true', help='measure and list findings only')
    ap.add_argument('--action', default='idle', help='animate: ' + ', '.join(ACTIONS) + ' or a short description')
    ap.add_argument('--motion', default='breathe', choices=['draw', *MOTIONS])  # draw = provider image route, only when asked (19 Nov)
    ap.add_argument('--frames', type=int)
    ap.add_argument('--fps', type=int)
    ap.add_argument('--loop', choices=['yes', 'no'])
    a = ap.parse_args(argv)
    if a.kind == 'animate' and not a.check:
        result = animate(image=a.image, prompt=a.prompt, action=a.action, frames=a.frames or 0, motion=a.motion, out=a.out,
                         name=a.name, seconds=a.seconds, size=128 if a.size is None else a.size, style=a.style or 'painted',
                         fps=a.fps or 0, loop=None if a.loop is None else a.loop == 'yes', log=lambda line: print(line, flush=True))
        print('LAYA 2D:', json.dumps({k: result.get(k) for k in ('kind', 'totalSeconds', 'files')}, default=str), flush=True)
        return 0
    if a.kind == 'animate':
        a.kind = 'sprites'
    opts = {k: v for k, v in {'size': a.size, 'colours': a.colours, 'rows': a.rows, 'columns': a.columns, 'anchor': a.anchor,
                              'style': a.style, 'pad': a.pad, 'pow2': a.pow2 or None}.items() if v is not None}
    if a.check:
        print(json.dumps(check(a.kind, a.image, opts=opts), indent=1, default=str))
        return 0
    if a.kind == 'pixel':
        opts['outline'] = not a.no_outline
    result = run(a.kind, image=a.image, prompt=a.prompt, out=a.out, name=a.name, seconds=a.seconds,
                 log=lambda line: print(line, flush=True), **opts)
    print('LAYA 2D:', json.dumps({k: result.get(k) for k in ('kind', 'totalSeconds', 'files')}, default=str), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
