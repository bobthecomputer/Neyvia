"""Compact observations from local OCR and measured pixels (all boxes are xywh)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageOps
from scipy import ndimage

from .durability import atomic_write_json
from .laya_glance_image import OCR_IDENTITY, _box, _contrast, _recognize
from .manual_state import encoded


def location(box):
    return ",".join(map(str, box))


def palette(image):
    small = image.copy()
    small.thumbnail((192, 128))
    indexed = small.quantize(12)
    colors = np.array(indexed.getpalette()[:36]).reshape(-1, 3)
    ranked = [colors[i] for count, i in sorted(indexed.getcolors(), reverse=True)]
    accent = max(ranked, key=lambda rgb: int(rgb.max()) - int(rgb.min()))
    return ["#%02x%02x%02x" % tuple(rgb) for rgb in (ranked[0], accent)]


def text_rows(image, cache):
    # Cache the decoded pixels, including dimensions, so different encodings share OCR.
    raw = image.tobytes()
    digest = hashlib.sha256(str(image.size).encode() + raw).hexdigest()
    memo = cache / (OCR_IDENTITY + "-multiscale1-" + digest + ".json")
    if memo.exists():
        return json.loads(memo.read_text("utf-8")), True
    scale = min(1.0, 4000 / max(image.size))
    sample = (
        image
        if scale == 1
        else image.resize(tuple(max(1, round(d * scale)) for d in image.size))
    )
    lines = []
    readings = _recognize(sample.convert("RGBA"))
    if not readings and max(sample.size) >= 800:
        # Oversized titles can exceed the local OCR engine's character-size range.
        scale *= 0.2
        sample = image.resize(tuple(max(1, round(d * scale)) for d in image.size))
        readings = _recognize(sample.convert("RGBA"))
    for _, words in readings:
        # Windows sometimes joins labels from different columns into one line.
        run = []
        for word, x, y, w, h in words:
            if run and x / scale - (run[-1][1] + run[-1][3]) > max(h / scale * 2, 20):
                lines.append(run)
                run = []
            run.append([word, x / scale, y / scale, w / scale, h / scale])
        if run:
            lines.append(run)
    atomic_write_json(memo, lines)
    return lines, False


def measure_text(rgb, words):
    height, width = rgb.shape[:2]
    x, y, r, b = map(round, _box(words))
    x, y, r, b = max(0, x), max(0, y), min(width, r), min(height, b)
    if r <= x or b <= y:
        return None
    patch = rgb[y:b, x:r]
    outer = rgb[max(0, y - 2) : min(height, b + 2), max(0, x - 2) : min(width, r + 2)]
    border = np.concatenate((outer[0], outer[-1], outer[:, 0], outer[:, -1]))
    bg = np.median(border, axis=0)
    distance = np.abs(patch - bg).max(axis=2)
    peak = np.percentile(distance, 97)
    fg = np.median(patch[distance >= peak], axis=0)
    ink = distance > max(5, peak * 0.45)
    # Estimate painted cap height from distinct glyph components, excluding dots.
    heights = [
        s[0].stop - s[0].start for s in ndimage.find_objects(ndimage.label(ink)[0]) if s
    ]
    cap = round(float(np.percentile(heights, 80))) if heights else 0
    cut = [
        name
        for name, touches, edge in (
            ("left", x == 0, ink[:, 0]),
            ("right", r == width, ink[:, -1]),
            ("top", y == 0, ink[0]),
            ("bottom", b == height, ink[-1]),
        )
        if touches and edge.sum() >= 2
    ]
    contrast = round(_contrast(fg, bg), 2)
    ambiguous = (distance > peak * 0.15) & (distance < peak * 0.85)
    soft = cap >= 15 and peak > 45 and ambiguous.sum() > 0.85 * max(1, ink.sum())
    # A straight strip crossing glyphs and continuing beyond both sides is
    # measurable overlap. Underlines and the edges of a text box are excluded.
    crossed = None
    if x >= 8 and r + 8 <= width and b - y >= 12:
        strip = rgb[y:b, x - 8 : r + 8]
        mid = strip[(b - y) // 4 : 3 * (b - y) // 4]
        if len(mid):
            flat = np.ptp(mid[:, 8:-8], axis=1).max(axis=1) < 8
            different = np.abs(mid[:, 8].astype(int) - bg).max(axis=1) > 35
            where = np.flatnonzero(flat & different)
            if 0 < len(where) <= (b - y) * 0.25:
                scan_y = y + (b - y) // 4 + int(where[0])
                scan = (
                    np.abs(rgb[scan_y].astype(int) - rgb[scan_y, x].astype(int)).max(
                        axis=1
                    )
                    < 8
                )
                before, after = np.flatnonzero(~scan[:x]), np.flatnonzero(~scan[r:])
                left = int(before[-1] + 1) if len(before) else 0
                right = int(r + after[0]) if len(after) else width
                crossed = [left, scan_y, right - left, int(where[-1] - where[0]) + 1]
    return {
        "crossed": crossed,
        "text": " ".join(w[0] for w in words),
        "box": [x, y, r - x, b - y],
        "cap": cap,
        "cut": cut,
        "contrast": contrast,
        "soft": bool(soft),
    }


def trailing_clip(rgb, line):
    """Report a possible internal crop when multiple shortened glyphs end on one hard edge.

    Inspect the continuation past an OCR line. This supplies geometry only:
    there is no attempt to fill in the missing letters.
    """
    x, y, w, h = line["box"]
    height, width = rgb.shape[:2]
    if line["cap"] < 25 or h < 30 or x + w + 10 >= width or y + h + 4 >= height:
        return None
    left, top = x + w, max(0, y - h // 4)
    patch = rgb[top : min(height, y + h + h // 2), left : min(width, left + 3 * h)]
    bg = np.median(patch[0], axis=0)
    ink = np.abs(patch - bg).max(axis=2) > 90
    ends = {}
    for region in ndimage.find_objects(ndimage.label(ink)[0]):
        if not region:
            continue
        yy, xx = region
        gh, gw = yy.stop - yy.start, xx.stop - xx.start
        if not (0.18 * h < gh < 0.5 * h and gw > 0.18 * h and yy.stop + 3 < len(ink)):
            continue
        last = ink[yy.stop - 1, xx].sum()
        if last < 0.15 * gw or ink[yy.stop : yy.stop + 3, xx].sum() > 0.15 * gw:
            continue
        edge = next((e for e in ends if abs(e - yy.stop) <= 1), yy.stop)
        ends.setdefault(edge, []).append((xx.start, yy.start, xx.stop))
    for bottom, glyphs in ends.items():
        if (
            len(glyphs) >= 2
            and glyphs[0][0] < h
            and abs(top + bottom - y - h) < h * 0.20
            and max(g[1] for g in glyphs) - min(g[1] for g in glyphs) <= 2
            and max(g[2] for g in glyphs) - min(g[0] for g in glyphs) < 1.4 * h
        ):
            x0, y0 = min(g[0] for g in glyphs), min(g[1] for g in glyphs)
            return [left + x0, top + y0, max(g[2] for g in glyphs) - x0, bottom - y0]
    return None


def layout(image, lines):
    """Flat rectangular interiors bounded by a visible colour transition."""
    scale = max(1, (max(image.size) + 959) // 960)
    a = np.asarray(image)[::scale, ::scale].astype(np.int16)
    edge = np.zeros(a.shape[:2], dtype=bool)
    edge[1:] |= np.abs(np.diff(a, axis=0)).max(axis=2) >= 8
    edge[:, 1:] |= np.abs(np.diff(a, axis=1)).max(axis=2) >= 8
    labels, _ = ndimage.label(~edge)
    area = np.bincount(labels.ravel())
    blocks = []
    for i, bounds in enumerate(ndimage.find_objects(labels), 1):
        if not bounds or area[i] < 80:
            continue
        ys, xs = bounds
        x, y = xs.start * scale, ys.start * scale
        w, h = min(image.width - x, (xs.stop - xs.start) * scale), min(
            image.height - y, (ys.stop - ys.start) * scale
        )
        if (
            w < 24
            or h < 12
            or area[i] * scale**2 < w * h * 0.72
            or w * h > 0.89 * image.width * image.height
        ):
            continue
        if any(
            tx - 2 <= x
            and ty - 2 <= y
            and x + w <= tx + tw + 2
            and y + h <= ty + th + 2
            for tx, ty, tw, th in (line["box"] for line in lines)
        ):
            continue  # OCR glyph stems also have flat rectangular interiors.
        inside = [
            line
            for line in lines
            if x <= line["box"][0] + 2
            and y <= line["box"][1] + 2
            and sum(line["box"][::2]) <= x + w + 2
            and sum(line["box"][1::2]) <= y + h + 2
        ]
        role = "panel" if h > image.height * 0.48 else "card"
        if h > image.height * 0.75 and w < image.width * 0.45:
            role = "column"
        elif (
            len(inside) >= 3
            and max(l["box"][0] for l in inside) - min(l["box"][0] for l in inside) < 6
        ):
            role = "list?"
        elif len(inside) == 1 and h <= 90 and w > h:
            tx, ty, tw, th = inside[0]["box"]
            role = (
                "button?" if abs(2 * (tx - x) + tw - w) < max(7, w * 0.12) else "input?"
            )
        elif not inside and 1.65 < w / h < 2.45 and 12 <= h <= 44:
            # A switch has a contrasting, solid, roughly circular thumb on one end.
            inner = a[ys, xs]
            mask = (
                np.abs(inner - np.median(inner.reshape(-1, 3), axis=0)).max(axis=2) > 45
            )
            for thumb in ndimage.find_objects(ndimage.label(mask)[0]):
                if thumb:
                    yy, xx = thumb
                    diam = (yy.stop - yy.start) * scale
                    if (
                        0.55 * h < diam < h
                        and abs((xx.stop - xx.start) * scale - diam) < 0.2 * diam
                    ):
                        role = "toggle?"
                        break
        blocks.append([role, [x, y, w, h]])
    for role, box in blocks:
        if role == "button?":
            peers = [
                b
                for r, b in blocks
                if r in {"button?", "tab?"}
                and abs(b[1] - box[1]) <= 2
                and abs(b[3] - box[3]) <= 2
                and abs(b[0] - box[0]) <= max(box[2], b[2]) + 6
            ]
            if len(peers) >= 2:
                blocks[blocks.index([role, box])][0] = "tab?"
    return blocks


def sprite_grid(image):
    """Look for repeated rows of similarly spaced foreground silhouettes."""
    s = max(1, max(image.size) // 600)
    a = np.asarray(image)[::s, ::s].astype(np.int16)
    bg = np.median(a.reshape(-1, 3)[::9], axis=0)
    mask = np.abs(a - bg).max(axis=2) > 64
    mask[mask.mean(axis=1) > 0.55] = False  # printed baselines
    parts = []
    for obj in ndimage.find_objects(ndimage.label(mask)[0]):
        if obj:
            y, x = obj
            if y.stop - y.start >= max(5, len(a) * 0.075) and x.stop - x.start >= max(
                3, a.shape[1] * 0.015
            ):
                parts.append(((x.start + x.stop) * s / 2, y.stop * s))
    rows = []
    for cx, b in sorted(parts, key=lambda pair: pair[1]):
        if not rows or abs(rows[-1][0][1] - b) > image.height * 0.035:
            rows.append([])
        rows[-1].append((cx, b))
    if not rows or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
        return None
    centers = np.array([sorted(row) for row in rows])
    xs = np.median(centers[:, :, 0], axis=0)
    dx = np.median(np.diff(xs))
    if (
        max(abs(np.diff(xs) - dx)) > 0.22 * dx
        or np.max(abs(centers[:, :, 0] - xs)) > 0.25 * dx
    ):
        return None
    # Single rows need stronger repetition to distinguish a sprite strip from two objects.
    if len(rows) == 1 and len(xs) < 4:
        return None
    ys = np.median(centers[:, :, 1], axis=1)
    if len(ys) > 2 and np.ptp(np.diff(ys)) > 0.25 * np.median(np.diff(ys)):
        return None
    xb = (
        np.rint(np.r_[xs[0] - dx / 2, (xs[:-1] + xs[1:]) / 2, xs[-1] + dx / 2])
        .astype(int)
        .clip(0, image.width)
    )
    dy = np.median(np.diff(ys)) if len(ys) > 1 else image.height
    yb = np.rint(np.r_[ys[0] - dy, ys]).astype(int).clip(0, image.height)
    return [
        [(int(l), int(t), int(r), int(b)) for l, r in zip(xb, xb[1:])]
        for t, b in zip(yb, yb[1:])
    ]


def rgb_frame(opened):
    rgba = ImageOps.exif_transpose(opened).convert("RGBA")
    bg = Image.new("RGB", rgba.size, "white")
    bg.paste(rgba, mask=rgba.getchannel("A"))
    return bg


def pixel_change(before, after, frame):
    with (
        Image.open(io.BytesIO(before)) as first,
        Image.open(io.BytesIO(after)) as second,
    ):
        first.seek(frame or 0)
        second.seek(frame or 0)
        a, b = rgb_frame(first), rgb_frame(second)
        if a.size != b.size:
            return f"resized {a.width}x{a.height} to {b.width}x{b.height}"
        box = ImageChops.difference(a, b).getbbox()
        if not box:
            return "unchanged"
        x, y, r, bottom = box
        return "changed at=" + location([x, y, r - x, bottom - y])


def cell_change(previous, current):
    if previous is None:
        return "baseline"
    # Register to the current cell's dimensions before measuring changed pixels.
    delta = (
        np.abs(
            np.asarray(previous.resize(current.size)).astype(np.int16)
            - np.asarray(current)
        ).max(axis=2)
        > 24
    )
    y, x = np.nonzero(delta)
    if not len(x):
        return "unchanged"
    return f"pixels={len(x)} at={x.min()},{y.min()},{x.max()-x.min()+1},{y.max()-y.min()+1}"


def project(raw, cache, frame=None, sequence=None):
    key = hashlib.sha256(raw).hexdigest()
    memo = cache / f"projection-v2-{OCR_IDENTITY}-{key}-{frame}-{sequence}.json"
    if memo.exists():
        record = json.loads(memo.read_bytes())
        if (
            hashlib.sha256(encoded(record["value"]).encode()).hexdigest()
            != record["digest"]
        ):
            raise ValueError("Local image cache integrity failed")
        return record["value"], True
    value, hit = _measure(raw, cache, frame, sequence)
    if "ocr" not in value["rows"]:
        atomic_write_json(
            memo,
            {
                "value": value,
                "digest": hashlib.sha256(encoded(value).encode()).hexdigest(),
            },
        )
    return value, hit


SEQUENCE_FRAMES = 600  # one line each; a small file can hold a million


def _measure(raw, cache, frame, sequence):
    with Image.open(io.BytesIO(raw)) as opened:
        frames = getattr(opened, "n_frames", 1)
        if opened.width * opened.height > 32_000_000:
            raise ValueError("Image exceeds 32 megapixels")
        opened.seek(frame or 0)
        image = rgb_frame(opened)
        w, h = image.size
        rows = {}

        def add(key, value):
            rows[key] = value

        add("size", f"image {w}x{h} box=xywh px")
        dominant, accent = palette(image)
        add("palette", f"palette dominant={dominant} accent={accent}")
        rgb = np.asarray(image)
        try:
            runs, hit = text_rows(image, cache)
        except (RuntimeError, ImportError, OSError, subprocess.TimeoutExpired) as exc:
            runs, hit = [], False
            add("ocr", "unknown ocr=" + json.dumps(str(exc)))
        lines = [line for words in runs if (line := measure_text(rgb, words))]
        for i, line in enumerate(lines):
            box, cap, cut, ratio = (
                line["box"],
                line["cap"],
                line["cut"],
                line["contrast"],
            )
            at = location(box)
            add(
                f"t{i}",
                f'text {json.dumps(line["text"],ensure_ascii=False)} at={at} cap~{cap} cut={",".join(cut) or "none"} contrast~{ratio}',
            )
            faults = ["cut-text", "clipped-content"] if cut else []
            if 0 < cap < 9:
                faults.append("small-text")
            if ratio < (3 if cap >= 18 else 4.5):
                faults.append("low-contrast")
            if line["soft"]:
                faults.append("soft-text")
            if faults:
                add(f"f{i}", f'defect {",".join(faults)} t{i} at={at}')
            clipped = trailing_clip(rgb, line)
            if clipped:
                add(
                    f"clip{i}",
                    f"candidate clipped-content edge=bottom after=t{i} at={location(clipped)}",
                )
            if line["crossed"]:
                add(
                    f"cross{i}",
                    f'defect overlap stroke t{i} at={location(line["crossed"])}',
                )
            for j, other in enumerate(lines[:i]):
                x, y, bw, bh = box
                l, t, ow, oh = other["box"]
                iw, ih = min(x + bw, l + ow) - max(x, l), min(y + bh, t + oh) - max(
                    y, t
                )
                if iw > 2 and ih > 2 and iw * ih > 0.2 * min(bw * bh, ow * oh):
                    add(
                        f"over{j}-{i}",
                        f"defect overlap t{j} t{i} at={max(x,l)},{max(y,t)},{iw},{ih}",
                    )
        for i, (kind, box) in enumerate(layout(image, lines)):
            add(f"b{i}", f"{kind} at={location(box)}")
        sample = rgb[::4, ::4].astype(np.int16)
        median = np.median(sample.reshape(-1, 3)[::8], axis=0)
        if (np.abs(sample - median).max(axis=2) > 18).mean() < 0.001:
            add("empty", f"defect near-empty at=0,0,{w},{h}")
        previous, truncated = None, False
        if frames > 1 and frame is None:
            shown = min(frames, SEQUENCE_FRAMES)
            if shown * w * h > 300_000_000:
                raise ValueError("Sequence exceeds 300 megapixels; select source.frame")
            truncated = shown < frames
            add("grid", f"animation frames={frames}" + (f" read=0..{shown - 1}; the rest was not looked at, select source.frame" if truncated else ""))
            for i in range(shown):
                opened.seek(i)
                current = rgb_frame(opened)
                add(
                    f"c{i}",
                    f"frame {i} ms={opened.info.get('duration','unknown')} "
                    + cell_change(previous, current),
                )
                previous = current
        elif sequence or (frame is None and sequence is not False):
            grid = sprite_grid(image)
            if sequence and not grid:
                add("grid", "grid unknown")
            if grid:
                add("grid", f"grid rows={len(grid)} columns={len(grid[0])}")
                for r, row in enumerate(grid):
                    for c, (x, y, right, bottom) in enumerate(row):
                        current = image.crop((x, y, right, bottom))
                        add(
                            f"c{r}.{c}",
                            f"cell {r+1},{c+1} at={location([x,y,right-x,bottom-y])} "
                            + cell_change(previous, current),
                        )
                        previous = current
        return {
            "kind": "visual",
            "source": {
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
                "frame": frame or 0,
                "frames": frames,
            },
            "dimensions": {"width": w, "height": h},
            "rows": rows,
            **({"truncated": True} if truncated else {}),
        }, hit


def read_image(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(20_000_001)
    if len(raw) > 20_000_000:
        raise ValueError("Image exceeds 20 MB observation limit")
    return raw


def render(result):
    lines = [f'S image [untrusted pixels] handle={result["handle"]}']
    if "pixelChange" in result:
        lines.append("E pixels " + result["pixelChange"])
    if result["mode"] == "diff" or "comparison" in result:
        for op in result.get("comparison", result.get("diff", [])):
            lines.append("D " + encoded(op))
    else:
        lines.extend(
            "E " + key + " " + value for key, value in result["imageRows"].items()
        )
    return "\n".join(lines)
