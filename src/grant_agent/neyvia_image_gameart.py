"""Image Studio game-art post-processing: pixel art, kit slicing, atlas packing, atlas pages, recolours, layout previews
and the art ledger.

These were one-off scripts in a game mod (pixelize.py, pack_ui.py, compose_title.py, ledger.py,
preview_layout.py). They are native now so the next mod needs no custom scripts. Every operation is deterministic
local pixel work (Pillow + numpy, no provider, no model): the same inputs and arguments give the same bytes, which is
what the CL effect family (cl/image_gameart_effects.py) re-derives to prove a call did what it says. LAYA
(laya_craft.judge_file, the judge behind neyvia.image.check) looks at every sheet, page and preview: palette size,
hard alpha, full-bleed coverage, power-of-two sheets and atlas rectangles.

The art ledger is one JSON line per generation and per judgement, in <project>/ART-LEDGER.jsonl (the format the
mod started) plus a copy in the studio's own ledger, so generations per usable asset, rework rate and the lessons
("fix") of every mod are readable by the next one.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import time
from pathlib import Path
from typing import Any

from .ui_command_bus import now
from .plain_names import loses, plain_name

S = {"type": "string"}
B = {"type": "boolean"}
HEX = {"type": "string", "pattern": "^#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$"}
SIZE = {"type": "string", "pattern": "^[0-9]{1,4}x[0-9]{1,4}$"}
PATHS = {"type": "array", "items": S, "minItems": 1, "maxItems": 256}
MATRIX = {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}}
GRADIENT = {"type": "array", "minItems": 2, "maxItems": 16, "items": {"type": "array", "minItems": 2, "maxItems": 2}}
TILE = {"type": "object", "properties": {"name": S, "path": S, "solid": HEX, "width": {"type": "integer", "minimum": 1, "maximum": 4096},
                                         "height": {"type": "integer", "minimum": 1, "maximum": 4096}}, "required": ["name"]}
OUTCOMES = ("accepted", "reworked", "rejected")

DEFINITIONS = [
    ("image.pixelize",
     "Turn a painting into game pixel art (no provider): optional trim to the alpha box, one resize (size, width, fit, cover or "
     "scale; box, lanczos or nearest), a canvas and a matte, then a limited palette (median cut, or max coverage with "
     "Floyd-Steinberg dither), hard alpha at alphaCut and an optional 1px outline (one more colour on top of colors). One source or a batch (sources + outDir). "
     "Deterministic: the same source and arguments give the same bytes.",
     {"source": S, "sources": PATHS, "out": S, "outDir": S, "colors": {"type": "integer", "minimum": 2, "maximum": 256}, "dither": B,
      "alphaCut": {"type": "integer", "minimum": 0, "maximum": 255}, "outline": HEX, "trim": B, "size": SIZE,
      "width": {"type": "integer", "minimum": 1, "maximum": 4096}, "fit": SIZE, "cover": SIZE,
      "scale": {"type": "integer", "minimum": 1, "maximum": 64}, "resample": {"type": "string", "enum": ["box", "lanczos", "nearest"]},
      "canvas": B, "align": {"type": "string", "enum": ["center", "bottom", "top"]}, "matte": HEX, "replace": B}, []),
    ("image.recolor",
     "Recolour images without touching alpha (no provider): a 3x3 colour matrix (for example cobalt to crimson) or a gradient "
     "map by luminance ([[stop 0..1, \"#rrggbb\"], ...]). One source or a batch (sources + outDir).",
     {"source": S, "sources": PATHS, "out": S, "outDir": S, "matrix": MATRIX, "gradient": GRADIENT, "replace": B}, []),
    ("image.slice",
     "Cut a sheet into named pieces (no provider). mode components finds the separate pieces of a kit sheet by alpha (an "
     "opaque sheet's flat background is keyed first); grid cuts rows x columns; atlas cuts the named rectangles of an existing "
     "atlas (BATL .atlas or JSON). names is a list in reading order, or an object {name: [x, y]} that picks the piece whose "
     "top-left is nearest that point. Writes one PNG per piece and slices.json.",
     {"source": S, "out": S, "mode": {"type": "string", "enum": ["components", "grid", "atlas"]}, "names": {"type": ["array", "object"]},
      "alphaCut": {"type": "integer", "minimum": 0, "maximum": 254}, "gap": {"type": "integer", "minimum": 0, "maximum": 32},
      "minArea": {"type": "integer", "minimum": 1}, "rows": {"type": "integer", "minimum": 1, "maximum": 64},
      "columns": {"type": "integer", "minimum": 1, "maximum": 64}, "atlas": S, "prefix": S, "replace": B}, ["source", "out"]),
    ("image.atlas",
     "Pack tiles into one sheet for nearest-filter drawing (no provider): tiles are {name, path} or {name, solid:#rrggbbaa, "
     "width, height}, or every PNG of a folder (name = relative path). Shelf packing tallest first, 1px padding, fixed width, "
     "height grown to a power of two. Writes <name>.png plus the BATL atlas (<name>.atlas, the binary BATL format) and/or "
     "<name>.json {tiles: {name: [x, y, w, h]}}. LAYA checks the sheet and its rectangles.",
     {"tiles": {"type": "array", "items": TILE, "minItems": 1, "maxItems": 4096}, "folder": S, "out": S, "name": S,
      "width": {"type": "integer", "minimum": 16, "maximum": 8192}, "padding": {"type": "integer", "minimum": 0, "maximum": 16},
      "format": {"type": "string", "enum": ["batl", "json", "both"]}, "replace": B}, ["out"]),
    ("image.atlas_patch",
     "Rewrite named rectangles of an existing atlas page (for example a game's title screen) with new tiles, keeping the layout: "
     "each tile has its rectangle's size (or fit:true scales it in). Every pixel outside the patched rectangles is proven "
     "unchanged before the page is written; the .atlas file is not touched.",
     {"page": S, "atlas": S, "tiles": {"type": "array", "items": TILE, "minItems": 1, "maxItems": 4096}, "out": S, "fit": B, "replace": B},
     ["page", "atlas", "tiles", "out"]),
    ("image.layout_preview",
     "Render a JSON UI layout (image, 9-slice panel, layer, bar, text, list, button; anchors, {bindings}, focus) over a "
     "background with mock data and a JSON atlas, the way the game's UI kit draws it. Reports every missing tile and binding; "
     "LAYA checks the render.",
     {"layout": S, "data": {"type": ["string", "object"]}, "atlas": S, "background": S, "focus": {"type": "integer", "minimum": 0},
      "out": S, "size": SIZE, "replace": B}, ["layout", "atlas", "out"]),
    ("image.judge",
     "Record the judgement of one generated asset set in the art ledger: accepted, reworked or rejected, why, the "
     "post-processing it needed, what to change next time (fix) and the tiles it became. LAYA's pixel facts for the set's "
     "images are recorded with it. Joins the generation image.assets logged by name (and job).",
     {"asset": S, "outcome": {"type": "string", "enum": list(OUTCOMES)}, "why": S, "post": S, "fix": S, "tiles": {"type": "array", "items": S},
      "project": S, "jobId": S}, ["asset", "outcome", "why"]),
    ("image.ledger",
     "Read the art ledger: generations, judged sets, generations per usable asset, rework rate, median seconds, unjudged sets "
     "and the lessons (fix) every judged set left, for one project or across every project Image Studio generated for.",
     {"project": S, "pack": S}, []),
]
TOOLS = frozenset(row[0] for row in DEFINITIONS)
READS = frozenset({"image.ledger"})
WRITES = TOOLS - READS
LEDGER_NAME = "ART-LEDGER.jsonl"
LAYA_FACTS = ("width", "height", "coverage", "blank", "transparentCorners", "colours", "softAlpha", "pow2", "frames", "distinctFrames")


# ----------------------------------------------------------------- small helpers

def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _rgba(value: Any, alpha: bool = False) -> tuple[int, ...]:
    """#rrggbb or #rrggbbaa; alpha=True returns four channels (opaque when none was given)."""
    text = str(value or "").lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", text):
        raise ValueError("Colours are #rrggbb or #rrggbbaa")
    parts = tuple(int(text[i:i + 2], 16) for i in range(0, len(text), 2))
    if alpha:
        return parts if len(parts) == 4 else parts + (255,)
    return parts[:3]


def _wh(text: str, key: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{1,4})x(\d{1,4})", str(text or ""))
    if not match or not int(match.group(1)) or not int(match.group(2)):
        raise ValueError(f"{key} looks like 64x64")
    return int(match.group(1)), int(match.group(2))


def _path(service, raw: Any, key: str) -> Path:
    from .neyvia_image_tools import inside
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Give {key}")
    return inside(service, raw.strip())


def _source(service, raw: Any, key: str = "source") -> Path:
    path = _path(service, raw, key)
    if not path.is_file():
        raise ValueError(f"{key} is not a file: {path}")
    return path


def _current(service) -> Path:
    asset = service.bus.get("image:requested")
    if not asset:
        raise ValueError("Give source, or open an image first")
    return _source(service, asset["path"])


def _target(service, raw: Any, key: str, replace: bool) -> Path:
    path = _path(service, raw, key)
    if path.exists() and not replace:
        raise ValueError(f"{path.name} already exists; pass replace:true to rewrite it")
    return path


def _save(image, path: Path, optimize: bool = False) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    if optimize:
        image.save(path, "PNG", optimize=True)
    else:
        image.save(path, "PNG")
    return {"path": str(path), "sha256": _sha(path), "width": image.width, "height": image.height}


def _open(path: Path):
    from PIL import Image
    from .image_budget import upright
    with Image.open(path) as image:
        return upright(image).convert("RGBA")


def _studio_dir(service, *parts: str) -> Path:
    path = service.bus.root / ".agent_control" / "image-studio" / "gameart"
    for part in parts:
        path = path / part
    path.mkdir(parents=True, exist_ok=True)
    return path


def laya_facts(path: Path, brief: dict | None = None) -> dict:
    """LAYA's own reading of one output (laya_craft.judge_file, record off): pass/goal, brief misses and pixel facts."""
    from .laya_craft import judge_file
    verdict = judge_file(path, brief or {}, render=False, record=False)
    node = next((n for n in verdict["scene"]["nodes"] if n.get("kind") == "image"), None) or {}
    facts = node.get("measurements") or {}
    return {"passed": verdict["passed"], "goal": verdict["goal"], "errors": verdict["errors"], "warnings": verdict["warnings"],
            "misses": verdict["goals"]["misses"], "facts": {k: facts[k] for k in LAYA_FACTS if k in facts}}


# ----------------------------------------------------------------- pixel art (pixelize.py)

def quantize(image, colors: int = 32, dither: bool = False, alpha_cut: int = 110, outline=None):
    """Limited palette, hard alpha, optional 1px outline. Byte for byte the reference script's pixelize()."""
    import numpy as np
    from PIL import Image
    image = image.convert("RGBA")
    alpha = np.asarray(image.getchannel("A")) >= alpha_cut
    rgb = image.convert("RGB")
    q = rgb.quantize(colors=colors, method=Image.Quantize.MEDIANCUT if not dither else Image.Quantize.MAXCOVERAGE,
                     dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)
    out = np.dstack([np.asarray(q.convert("RGB")), np.where(alpha, 255, 0).astype(np.uint8)])
    if outline:
        grow = np.zeros_like(alpha)
        grow[1:, :] |= alpha[:-1, :]
        grow[:-1, :] |= alpha[1:, :]
        grow[:, 1:] |= alpha[:, :-1]
        grow[:, :-1] |= alpha[:, 1:]
        out[grow & ~alpha] = (*outline, 255)
    return Image.fromarray(out, "RGBA")


def alpha_box(image, threshold: int = 24):
    box = image.getchannel("A").point(lambda v: 255 if v > threshold else 0).getbbox()
    return image.crop(box) if box else image


def _resample(name: str):
    from PIL import Image
    return {"box": Image.BOX, "lanczos": Image.LANCZOS, "nearest": Image.NEAREST}[name]


def prepare(image, args: dict):
    """Trim, resize, canvas and matte before the palette step, in the order the reference scripts used."""
    from PIL import Image
    resample = _resample(args.get("resample") or "box")
    if args.get("trim"):
        image = alpha_box(image)
    given = [key for key in ("size", "width", "fit", "cover", "scale") if args.get(key) is not None]
    if len(given) > 1:
        raise ValueError("Give one of size, width, fit, cover or scale")
    align = args.get("align") or "center"
    target = None
    if args.get("size"):
        target = _wh(args["size"], "size")
        image = image.resize(target, resample)
    elif args.get("width"):
        width = args["width"]
        image = image.resize((width, max(1, round(image.height * width / image.width))), resample)
    elif args.get("scale"):
        image = image.resize((max(1, round(image.width / args["scale"])), max(1, round(image.height / args["scale"]))), resample)
    elif args.get("fit"):
        target = _wh(args["fit"], "fit")
        s = min(target[0] / image.width, target[1] / image.height)
        image = image.resize((max(1, round(image.width * s)), max(1, round(image.height * s))), resample)
    elif args.get("cover"):
        target = _wh(args["cover"], "cover")
        if image.width * target[1] > image.height * target[0]:  # wider than the target: crop the sides evenly
            crop_w = round(image.height * target[0] / target[1])
            left = (image.width - crop_w) // 2
            image = image.crop((left, 0, left + crop_w, image.height))
        else:  # taller: crop rows by align (bottom keeps a skyline, top keeps the sky)
            crop_h = round(image.width * target[1] / target[0])
            top = {"bottom": image.height - crop_h, "top": 0}.get(align, (image.height - crop_h) // 2)
            image = image.crop((0, top, image.width, top + crop_h))
        image = image.resize(target, resample)
    if args.get("canvas"):
        if not target:
            raise ValueError("canvas needs size, fit or cover")
        tile = Image.new("RGBA", target, (0, 0, 0, 0))
        y = {"bottom": target[1] - image.height, "top": 0}.get(align, (target[1] - image.height) // 2)
        tile.alpha_composite(image, ((target[0] - image.width) // 2, y))
        image = tile
    if args.get("matte"):
        base = Image.new("RGBA", image.size, _rgba(args["matte"], alpha=True))
        base.alpha_composite(image)
        image = base
    return image


def pixelize_image(image, args: dict):
    image = prepare(image.convert("RGBA"), args)
    outline = _rgba(args["outline"]) if args.get("outline") else None
    return quantize(image, args.get("colors", 32), bool(args.get("dither")), args.get("alphaCut", 110), outline)


# ----------------------------------------------------------------- recolour (pack_ui.recolor, compose_title.gradient_map)

def recolor_image(image, args: dict):
    import numpy as np
    from PIL import Image
    if bool(args.get("matrix")) == bool(args.get("gradient")):
        raise ValueError("Give matrix or gradient")
    a = np.asarray(image.convert("RGBA")).astype(np.float32)
    if args.get("matrix"):
        a[..., :3] = (a[..., :3] @ np.array(args["matrix"], np.float32).T).clip(0, 255)
        return Image.fromarray(a.astype(np.uint8), "RGBA")
    stops = []
    for row in args["gradient"]:
        if not isinstance(row, (list, tuple)) or len(row) != 2 or isinstance(row[0], bool) or not isinstance(row[0], (int, float)) or not 0 <= row[0] <= 1:
            raise ValueError("Gradient stops are [0..1, \"#rrggbb\"]")
        stops.append((float(row[0]), _rgba(row[1])))
    stops.sort(key=lambda s: s[0])
    lum = (0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]) / 255.0
    xs = [s[0] for s in stops]
    a[..., :3] = np.stack([np.interp(lum, xs, [s[1][c] for s in stops]) for c in range(3)], -1)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGBA")


OPERATIONS = {"pixelize": pixelize_image, "recolor": recolor_image}


def _batch(service, args: dict, operation: str) -> dict:
    fn = OPERATIONS[operation]
    if args.get("sources"):
        if args.get("source") or args.get("out"):
            raise ValueError("A batch takes sources and outDir, not source or out")
        sources = [_source(service, raw, "sources") for raw in args["sources"]]
        folder = _path(service, args.get("outDir"), "outDir")
        names = [p.stem for p in sources]
        if len(set(names)) != len(names):
            raise ValueError("Two sources share a file name; a batch writes <name>.png into outDir")
        pairs = [(src, folder / (src.stem + ".png")) for src in sources]
        for _, out in pairs:
            if out.exists() and not args.get("replace"):
                raise ValueError(f"{out.name} already exists; pass replace:true to rewrite it")
    else:
        src = _source(service, args["source"]) if args.get("source") else _current(service)
        out = _target(service, args["out"], "out", bool(args.get("replace"))) if args.get("out") else \
            _studio_dir(service, operation) / f"{src.stem}-{operation}-{int(time.time() * 1000)}.png"
        pairs = [(src, out)]
    outputs = []
    for src, out in pairs:
        made = fn(_open(src), args)
        outputs.append({"source": str(src), "sourceSha256": _sha(src), **_save(made, out)})
    return {"ok": True, "operation": operation, "count": len(outputs), "outputs": outputs,
            "arguments": {k: v for k, v in args.items() if k not in {"source", "sources", "out", "outDir", "replace"}}}


def _register_all(service, outputs: list[dict], operation: str) -> None:
    """Deliverables (atlas sheets, patched pages, layout previews) appear in the Image Studio library, never as the current
    revision. Intermediate tiles and slices are files with hashes only: a mod makes hundreds and the library keeps 400."""
    try:
        from .neyvia_image_studio import _register
        for row in outputs[:24]:
            _register(service, Path(row["path"]), {"operation": operation, "label": Path(row["path"]).stem})
    except Exception:  # noqa: BLE001 - the library is a courtesy; the files and their hashes are the result
        pass


# ----------------------------------------------------------------- slicing (pack_ui.kit_pieces)

def dilate(mask, iterations: int):
    """scipy.ndimage.binary_dilation with its default cross structure, outside = False."""
    grown = mask.copy()
    for _ in range(iterations):
        step = grown.copy()
        step[1:, :] |= grown[:-1, :]
        step[:-1, :] |= grown[1:, :]
        step[:, 1:] |= grown[:, :-1]
        step[:, :-1] |= grown[:, 1:]
        grown = step
    return grown


def components(mask) -> list[dict]:
    """4-connected components in raster order of their first pixel (scipy.ndimage.label order), from row runs.

    A sheet has a few runs per row, so this stays fast without scipy. Returns [{box: (y0, y1, x0, x1), runs}]."""
    import numpy as np
    parent: list[int] = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    runs: list[tuple[int, int, int]] = []
    previous: list[int] = []
    for y in range(mask.shape[0]):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0]))))
        current = []
        p = 0
        for x0, x1 in zip(edges[::2].tolist(), edges[1::2].tolist()):
            index = len(runs)
            runs.append((y, x0, x1))
            parent.append(index)
            current.append(index)
            while p < len(previous) and runs[previous[p]][2] <= x0:  # runs above that end before this one starts
                p += 1
            q = p
            while q < len(previous) and runs[previous[q]][1] < x1:  # 4-connectivity: the column ranges overlap
                a, b = find(index), find(previous[q])
                if a != b:
                    parent[max(a, b)] = min(a, b)
                q += 1
        previous = current
    groups: dict[int, dict] = {}
    for index, (y, x0, x1) in enumerate(runs):
        group = groups.setdefault(find(index), {"first": (y, x0), "runs": [], "box": [y, y + 1, x0, x1]})
        group["runs"].append((y, x0, x1))
        box = group["box"]
        box[0], box[1], box[2], box[3] = min(box[0], y), max(box[1], y + 1), min(box[2], x0), max(box[3], x1)
    return [{"box": tuple(g["box"]), "runs": g["runs"]} for g in sorted(groups.values(), key=lambda g: g["first"])]


def kit_pieces(image, alpha_cut: int = 40, gap: int = 3, min_area: int = 1500) -> list[dict]:
    """The separate pieces of a kit sheet: alpha > alpha_cut, grown by `gap` px so one piece's parts stay together, each
    piece cut to its box with alpha kept only on its own component. Byte for byte the reference script's kit_pieces()."""
    import numpy as np
    from PIL import Image
    pixels = np.asarray(image.convert("RGBA"))
    grown = dilate(pixels[..., 3] > alpha_cut, gap)
    found = []
    for comp in components(grown):
        y0, y1, x0, x1 = comp["box"]
        mask = np.zeros((y1 - y0, x1 - x0), bool)
        for y, a, b in comp["runs"]:
            mask[y - y0, a - x0:b - x0] = True
        if int(mask.sum()) < min_area:
            continue
        piece = pixels[y0:y1, x0:x1].copy()
        piece[..., 3] = np.where(mask, piece[..., 3], 0)
        found.append({"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0, "area": int(mask.sum()), "image": Image.fromarray(piece, "RGBA")})
    return found


def reading_order(pieces: list[dict]) -> list[dict]:
    """Rows top to bottom (a piece whose top is within half the median height of a row's first piece joins it), then left to right."""
    if not pieces:
        return []
    heights = sorted(p["height"] for p in pieces)
    band = max(1, heights[len(heights) // 2] // 2)
    rows: list[list[dict]] = []
    for piece in sorted(pieces, key=lambda p: (p["y"], p["x"])):
        if rows and piece["y"] - rows[-1][0]["y"] <= band:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    return [piece for row in rows for piece in sorted(row, key=lambda p: p["x"])]


def read_atlas(path: Path) -> dict[str, tuple[int, int, int, int]]:
    """Named rectangles of a BATL atlas (binary .atlas) or a JSON atlas ({tiles: {name: [x, y, w, h]}} or {rects})."""
    data = Path(path).read_bytes()
    if data[:4] == b"BATL":
        p, out = 4, {}
        while p < len(data):
            n = data[p]
            p += 1
            if n == 0:
                break
            p += n  # the page's file name
            while True:
                length = data[p]
                p += 1
                if length == 0:
                    break
                name = data[p:p + length].decode()
                p += length
                _, x, y, w, h, *_ = struct.unpack("<9H", data[p:p + 18])
                p += 18
                out[name] = (x, y, w, h)
        return out
    info = json.loads(data.decode("utf-8"))
    tiles = info.get("tiles") if isinstance(info, dict) else None
    if isinstance(tiles, dict):
        return {str(k): tuple(int(v) for v in rect) for k, rect in tiles.items()}
    rects = info.get("rects") if isinstance(info, dict) else None
    if isinstance(rects, list):
        return {f"frame-{i + 1:02d}": tuple(int(v) for v in rect) for i, rect in enumerate(rects)}
    raise ValueError("Not an atlas: expected BATL bytes or JSON with tiles or rects")


def _piece_name(name: str) -> str:
    plain = lambda text: re.sub(r"[^A-Za-z0-9_./-]+", "-", text).strip("-./")  # noqa: E731
    clean = plain(str(name)) if not loses(name) else "/".join(
        plain_name(part, plain, fallback="piece", limit=80) for part in str(name).strip("/").split("/") if part.strip())
    if not clean or ".." in clean.split("/") or loses(name) and ".." in str(name).split("/"):
        raise ValueError(f"Bad piece name: {name!r}")
    return clean


def slice_sheet(image, args: dict, atlas: dict | None = None) -> list[dict]:
    from .neyvia_image_studio import auto_key, slice_grid
    mode = args.get("mode") or "components"
    names = args.get("names")
    if mode == "atlas":
        if atlas is None:
            raise ValueError("mode atlas needs atlas")
        prefix = args.get("prefix") or ""
        wanted = list(names) if names else [n for n in atlas if n.startswith(prefix)]
        missing = [n for n in wanted if n not in atlas]
        if missing:
            raise ValueError("Not in the atlas: " + ", ".join(missing[:8]))
        rows = []
        for name in wanted:
            x, y, w, h = atlas[name]
            rows.append({"name": name, "x": x, "y": y, "width": w, "height": h, "image": image.crop((x, y, x + w, y + h)), "keyed": False})
        return rows
    keyed = False
    if image.getchannel("A").getextrema()[0] == 255:  # an opaque sheet: key its flat background colour first
        image, _key = auto_key(image)
        keyed = True
    if mode == "grid":
        pieces = [{k: c[k] for k in ("x", "y", "width", "height", "image")} for c in slice_grid(image, args.get("rows") or 1, args.get("columns") or 1)]
    else:
        pieces = kit_pieces(image, args.get("alphaCut", 40), args.get("gap", 3), args.get("minArea", 1500))
    if not pieces:
        raise ValueError("No piece found; lower minArea or alphaCut, or use mode grid")
    if isinstance(names, dict):
        rows = []
        for name, point in names.items():
            if not isinstance(point, list) or len(point) != 2 or not all(isinstance(v, (int, float)) for v in point):
                raise ValueError("names {name: [x, y]} picks the piece whose top-left is nearest the point")
            px, py = point
            best = min(pieces, key=lambda p: abs(p["y"] - py) + abs(p["x"] - px))
            rows.append({**best, "name": name})
    else:
        ordered = reading_order(pieces) if mode == "components" else pieces
        labels = list(names or [])
        if len(labels) > len(ordered):
            raise ValueError(f"{len(labels)} names for {len(ordered)} pieces")
        rows = [{**piece, "name": labels[i] if i < len(labels) else f"piece-{i + 1:02d}"} for i, piece in enumerate(ordered)]
    for row in rows:
        row["keyed"] = keyed
    return rows


# ----------------------------------------------------------------- atlas packing (pack_ui.pack)

def pack(tiles: dict, width: int = 1024, padding: int = 1):
    """Shelf packing tallest first (ties keep the given order), height grown to a power of two. pack_ui.pack()."""
    from PIL import Image
    order = sorted(tiles, key=lambda k: -tiles[k].height * 10000 - tiles[k].width)
    x, y, row_h, rects = padding, padding, 0, {}
    for key in order:
        tile = tiles[key]
        if tile.width + 2 * padding > width:
            raise ValueError(f"Tile {key} ({tile.width}px) is wider than the sheet")
        if x + tile.width + padding > width:
            x, y, row_h = padding, y + row_h + padding, 0
        rects[key] = (x, y, tile.width, tile.height)
        x += tile.width + padding
        row_h = max(row_h, tile.height)
    height = 1
    while height < y + row_h + padding:
        height *= 2
    sheet = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for key, (x, y, w, h) in rects.items():
        sheet.paste(tiles[key], (x, y))
    return sheet, rects


def batl(page: str, rects: dict) -> bytes:
    data = bytearray(b"BATL")
    data += bytes([len(page)]) + page.encode()
    for key, (x, y, w, h) in sorted(rects.items()):
        name = key.encode()
        if len(name) > 255:
            raise ValueError("BATL tile names are at most 255 bytes")
        data += bytes([len(name)]) + name + struct.pack("<9H", 0, x, y, w, h, 0, 0, w, h)
    data += b"\x00\x00"
    return bytes(data)


def _solid(row: dict, size: tuple[int, int]):
    from PIL import Image
    return Image.new("RGBA", size, _rgba(row["solid"], alpha=True))


def _tiles(service, rows: list, folder: Any = None) -> dict:
    tiles: dict = {}
    if folder:
        base = _path(service, folder, "folder")
        if not base.is_dir():
            raise ValueError("folder is not a folder")
        for file in sorted(base.rglob("*.png")):
            tiles[file.relative_to(base).with_suffix("").as_posix()] = _open(file)
    given: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict) or not row.get("name"):
            raise ValueError("Each tile is {name, path} or {name, solid, width, height}")
        name = _piece_name(row["name"])
        if name in given:
            raise ValueError(f"Two tiles got the same name: {name}")
        given.add(name)
        if row.get("solid"):
            if not row.get("width") or not row.get("height"):
                raise ValueError(f"Solid tile {name} needs width and height")
            tiles[name] = _solid(row, (row["width"], row["height"]))
        else:
            tiles[name] = _open(_source(service, row.get("path"), f"tile {name}"))
    if not tiles:
        raise ValueError("Give tiles or a folder of PNGs")
    return tiles


def _atlas(service, args: dict) -> dict:
    tiles = _tiles(service, args.get("tiles") or [], args.get("folder"))
    out = _path(service, args.get("out"), "out")
    base = plain_name(args.get("name") or "atlas", lambda text: re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-"), fallback="atlas", limit=120)
    fmt = args.get("format") or "both"
    files = {"png": out / f"{base}.png"}
    if fmt in ("batl", "both"):
        files["batl"] = out / f"{base}.atlas"
    if fmt in ("json", "both"):
        files["json"] = out / f"{base}.json"
    if not args.get("replace") and any(p.exists() for p in files.values()):
        raise ValueError(f"{base} atlas files already exist in out; pass replace:true to rewrite")
    sheet, rects = pack(tiles, args.get("width", 1024), args.get("padding", 1))
    out.mkdir(parents=True, exist_ok=True)
    written = {"png": _save(sheet, files["png"], optimize=True)}
    if "batl" in files:
        files["batl"].write_bytes(batl(files["png"].name, rects))
        written["batl"] = {"path": str(files["batl"]), "sha256": _sha(files["batl"])}
    if "json" in files:
        files["json"].write_text(json.dumps({"image": files["png"].name, "filter": "nearest", "tiles": rects}, indent=1), encoding="utf-8", newline="\n")
        written["json"] = {"path": str(files["json"]), "sha256": _sha(files["json"])}
    looked = laya_facts(files["png"], {"pow2": True})
    _register_all(service, [written["png"]], "atlas")
    return {"ok": True, "tiles": len(rects), "size": [sheet.width, sheet.height], "files": written,
            "rects": {k: list(v) for k, v in rects.items()},
            "tileSha256": {k: hashlib.sha256(t.tobytes()).hexdigest() for k, t in tiles.items()}, "laya": looked}


def _atlas_patch(service, args: dict) -> dict:
    import numpy as np
    from PIL import Image
    page_path = _source(service, args.get("page"), "page")
    atlas_path = _source(service, args.get("atlas"), "atlas")
    atlas = read_atlas(atlas_path)
    out = _target(service, args.get("out"), "out", bool(args.get("replace")))
    page = _open(page_path)
    before = np.asarray(page).copy()
    touched = np.zeros(before.shape[:2], bool)
    patched = []
    for row in args.get("tiles") or []:
        name = str(row.get("name") or "")
        if name not in atlas:
            raise ValueError(f"{name} is not in the atlas")
        x, y, w, h = atlas[name]
        tile = _solid(row, (w, h)) if row.get("solid") else _open(_source(service, row.get("path"), f"tile {name}"))
        if tile.size != (w, h):
            if not args.get("fit"):
                raise ValueError(f"{name} is {tile.width}x{tile.height}; its rectangle is {w}x{h} (fit:true scales it in)")
            tile = tile.resize((w, h), Image.LANCZOS)
        page.paste(tile, (x, y))  # paste replaces alpha too: the rectangle becomes exactly the tile
        touched[y:y + h, x:x + w] = True
        patched.append({"name": name, "rect": [x, y, w, h], "tileSha256": hashlib.sha256(tile.tobytes()).hexdigest()})
    after = np.asarray(page)
    if not bool((after[~touched] == before[~touched]).all()):
        raise ValueError("A pixel outside the patched rectangles changed; nothing written")
    saved = _save(page, out, optimize=True)
    looked = laya_facts(out, {"width": page.width, "height": page.height})
    _register_all(service, [saved], "atlas-patch")
    return {"ok": True, "out": saved, "patched": patched, "outsideUnchanged": True, "page": str(page_path), "pageSha256": _sha(page_path),
            "atlas": str(atlas_path), "laya": looked}


def _slice(service, args: dict) -> dict:
    source = _source(service, args.get("source"))
    out = _path(service, args.get("out"), "out")
    atlas = read_atlas(_source(service, args["atlas"], "atlas")) if args.get("atlas") else None
    pieces = slice_sheet(_open(source), args, atlas)
    names = [_piece_name(p["name"]) for p in pieces]
    if len(set(names)) != len(names):
        raise ValueError("Two pieces got the same name")
    if not args.get("replace") and any((out / (n + ".png")).exists() for n in names):
        raise ValueError("A piece file already exists in out; pass replace:true to rewrite")
    rows = []
    for piece, name in zip(pieces, names):
        saved = _save(piece["image"], out / (name + ".png"))
        rows.append({"name": name, "file": name + ".png", "path": saved["path"], "x": piece["x"], "y": piece["y"], "width": piece["width"],
                     "height": piece["height"], "area": piece.get("area"), "sha256": saved["sha256"]})
    index = {"schema": "neyvia.slices.v1", "source": str(source), "sourceSha256": _sha(source), "mode": args.get("mode") or "components",
             "keyed": bool(pieces[0].get("keyed")), "pieces": rows, "createdAt": now()}
    answer = {"ok": True, "count": len(rows), "out": str(out), "index": str(out / "slices.json"), "keyed": index["keyed"],
              "sourceSha256": index["sourceSha256"], "pieces": rows}
    from .kept_files import around  # a slices.json that is not this tool's own is kept as a copy
    return around([out / "slices.json"], lambda: (out / "slices.json").write_text(json.dumps(index, indent=1), encoding="utf-8") and answer)


# ----------------------------------------------------------------- layout preview (preview_layout.py)

def _layout(service, args: dict) -> dict:
    from .neyvia_image_layout import render
    layout_path = _source(service, args["layout"], "layout")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    data = args.get("data") or {}
    if isinstance(data, str):
        data = json.loads(_source(service, data, "data").read_text(encoding="utf-8"))
    atlas_path = _source(service, args["atlas"], "atlas")
    atlas = json.loads(atlas_path.read_text(encoding="utf-8"))
    sheet = _source(service, str(atlas_path.parent / atlas.get("image", atlas_path.stem + ".png")), "atlas image")
    background = _source(service, args["background"], "background") if args.get("background") else None
    size = _wh(args["size"], "size") if args.get("size") else (1920, 1080)
    out = _target(service, args["out"], "out", bool(args.get("replace")))
    image, missing = render(layout, data, atlas, sheet, background, args.get("focus", 0), size)
    saved = _save(image, out)
    looked = laya_facts(out, {"width": size[0], "height": size[1]})
    _register_all(service, [saved], "layout-preview")
    return {"ok": True, "out": saved, "missing": missing, "complete": not missing, "laya": looked,
            "layout": str(layout_path), "layoutSha256": _sha(layout_path), "atlas": str(atlas_path), "sheetSha256": _sha(sheet)}


# ----------------------------------------------------------------- the art ledger (ledger.py)

def _ledger_paths(service, project: Path | None) -> list[Path]:
    paths = [service.bus.root / ".agent_control" / "image-studio" / "ledger.jsonl"]
    if project is not None:
        paths.insert(0, project / LEDGER_NAME)
    return paths


def _append(paths: list[Path], record: dict) -> None:
    line = json.dumps(record, ensure_ascii=False) + "\n"
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)


def read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _pack_name(project: Path | None, given: str = "") -> str:
    if given:
        return given
    if project is not None:
        for row in reversed(read_ledger(project / LEDGER_NAME)):
            if row.get("pack"):
                return row["pack"]
        return project.name
    return "studio"


def _set_files(manifest: dict) -> list[str]:
    files = []
    if isinstance(manifest.get("sheet"), dict):
        files.append(manifest["sheet"].get("file"))
    files += [row.get("file") for row in manifest.get("items") or []]
    return [f for f in files if f and str(f).lower().endswith(".png")]


def record_generation(service, job_id: str, manifest: dict, folder: Path, project: Path | None, pack: str, seconds: float,
                      ok: bool, error: str | None, requested_size: str | None) -> dict:
    """Called by image.assets when its job settles: what was asked, what came back, how long, and LAYA's first look."""
    gen = (manifest.get("generated") or [{}])[0]
    record = {"type": "generation", "pack": _pack_name(project, pack), "asset": manifest.get("name"), "loggedAt": now(), "source": "image.assets",
              "ok": ok, "error": error, "seconds": round(seconds, 1), "kind": manifest.get("kind"), "subject": manifest.get("subject"),
              "style": manifest.get("style"), "jobId": job_id, "createdAt": manifest.get("createdAt"), "items": len(manifest.get("items") or []),
              "background": manifest.get("background", "key"), "backgroundKey": manifest.get("backgroundKey"), "keyedAway": manifest.get("keyedAway"),
              "providerSha256": gen.get("sha256"), "requestedSize": requested_size, "folder": str(folder), "project": str(project) if project else None}
    looks = []
    for name in _set_files(manifest)[:4]:
        try:
            looks.append({"file": name, **laya_facts(folder / name)["facts"]})
        except Exception:  # noqa: BLE001 - LAYA's look is extra evidence; the generation is recorded either way
            continue
    record["laya"] = looks
    _append(_ledger_paths(service, project), record)
    return record


def _project_arg(service, args: dict) -> Path | None:
    raw = args.get("project")
    if not raw:
        return None
    project = _path(service, raw, "project")
    if not project.is_dir():
        raise ValueError("project is a folder")
    return project


KEYED_AWAY_WARNING = 0.5  # the share of a picture that keying may remove before an accepted one is questioned


def lost_to_keying(row: dict) -> float:
    """How much of a picture keying took, when that is more than expected. The flat magenta that image.assets asks for is
    meant to go, however much of it there is; any other colour may have been the picture itself."""
    from .neyvia_image_studio import MAGENTA
    keys = row.get("backgroundKey") or []
    away = [part for at, part in enumerate(row.get("keyedAway") or [])
            if at >= len(keys) or max(abs(one - two) for one, two in zip(keys[at], MAGENTA)) > 60]
    return max([part for part in away if part > KEYED_AWAY_WARNING], default=0)


def judge(service, args: dict) -> dict:
    asset = str(args.get("asset") or "").strip()
    outcome = args.get("outcome")
    why = str(args.get("why") or "").strip()
    if not asset or outcome not in OUTCOMES or not why:
        raise ValueError("Give asset, outcome (accepted, reworked or rejected) and why")
    tiles = args.get("tiles") or []
    if not isinstance(tiles, list) or any(not isinstance(t, str) for t in tiles):
        raise ValueError("tiles is a list of names")
    project = _project_arg(service, args)
    ledger_path = _ledger_paths(service, project)[0]
    gens = [r for r in read_ledger(ledger_path) if r.get("type") == "generation" and r.get("asset") == asset
            and (not args.get("jobId") or r.get("jobId") == args["jobId"])]
    if not gens:
        raise ValueError(f"No generation named {asset} in {ledger_path}; judge what image.assets made (and name its project)")
    gen = gens[-1]
    looks = []
    folder = Path(gen["folder"]) if gen.get("folder") else (project / "neyvia-assets" / asset if project else None)
    if folder is not None and (folder / "manifest.json").is_file():
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        brief = {"fullBleed": True} if manifest.get("background") == "keep" else {}
        for name in _set_files(manifest)[:8]:
            if (folder / name).is_file():
                looks.append({"file": name, **laya_facts(folder / name, brief)})
    record = {"type": "judgement", "pack": gen.get("pack") or _pack_name(project), "asset": asset, "jobId": gen.get("jobId"), "loggedAt": now(),
              "outcome": outcome, "why": why, "post": args.get("post") or None, "fix": args.get("fix") or None, "tiles": tiles,
              "source": "image.judge", "id": hashlib.sha256(f"{asset}|{outcome}|{why}|{time.time_ns()}".encode()).hexdigest()[:16],
              "laya": [{"file": row["file"], "passed": row["passed"], "goal": row["goal"], "errors": row["errors"], "misses": row["misses"], **row["facts"]}
                       for row in looks]}
    from .chat_sharing import asking_chat, held_back
    chat = asking_chat(service.bus.root)
    if chat and held_back(service.bus.root, "openai", **chat):  # the picture provider reads the fixes with the next prompt
        record["staysHere"] = True
    _append(_ledger_paths(service, project), record)
    warning = None
    if outcome == "accepted" and looks and not all(row["goal"] for row in looks):
        warning = "Accepted although LAYA failed an image of this set: " + "; ".join(e for row in looks for e in row["errors"] + row["misses"])[:300]
    away = lost_to_keying(gen)
    if outcome == "accepted" and gen.get("kind") == "single" and away:
        warning = ((warning + "; ") if warning else "") + (f"Accepted although keying removed {round(away * 100)}% of the image; "
                                                           "a backdrop should be made with background keep")
    return {"ok": True, "judgement": record, "warning": warning, "ledger": str(ledger_path),
            "summary": summarize(read_ledger(ledger_path), record["pack"])}


def summarize(rows: list[dict], pack: str | None = None) -> dict:
    if pack:
        rows = [r for r in rows if r.get("pack") == pack]
    gens = [r for r in rows if r.get("type") == "generation"]
    last: dict[str, dict] = {}
    for row in rows:
        if row.get("type") == "judgement":
            last[row.get("asset")] = row
    usable = sum(1 for r in last.values() if r.get("outcome") in ("accepted", "reworked"))
    reworked = sum(1 for r in last.values() if r.get("outcome") == "reworked")
    rejected = sum(1 for r in last.values() if r.get("outcome") == "rejected")
    seconds = sorted(r["seconds"] for r in gens if isinstance(r.get("seconds"), (int, float)) and r["seconds"])
    kinds = {g.get("asset"): g.get("kind") for g in gens}
    return {"pack": pack, "generations": len(gens), "assetsJudged": len(last), "usable": usable, "reworked": reworked, "rejected": rejected,
            "generationsPerUsableAsset": round(len(gens) / usable, 2) if usable else None,
            "reworkRate": round(reworked / usable, 2) if usable else None,
            "medianSeconds": seconds[len(seconds) // 2] if seconds else None,
            "unjudged": sorted({g.get("asset") for g in gens if g.get("asset")} - set(last)),
            "lessons": [{"asset": a, "kind": kinds.get(a), "outcome": r.get("outcome"), "fix": r["fix"]} for a, r in last.items() if r.get("fix")]}


def ledger(service, args: dict) -> dict:
    project = _project_arg(service, args)
    path = _ledger_paths(service, project)[0]
    rows = read_ledger(path)
    packs = sorted({r.get("pack") for r in rows if r.get("pack")})
    pack = args.get("pack") or (packs[0] if project is not None and len(packs) == 1 else None)
    if pack:
        return {"ok": True, "ledger": str(path), **summarize(rows, pack)}
    return {"ok": True, "ledger": str(path), "packs": {name: summarize(rows, name) for name in packs}, **summarize(rows)}


def lessons_for(service, kind: str, project: Path | None) -> list[dict]:
    """What earlier judged sets of the same kind said to change (any project, newest first): image.assets asks for them.
    What a chat said that may not go to the picture provider is left out."""
    rows = read_ledger(_ledger_paths(service, None)[0])
    if project is not None:
        rows += read_ledger(project / LEDGER_NAME)
    kinds = {r.get("asset"): r.get("kind") for r in rows if r.get("type") == "generation"}
    seen, out = set(), []
    for row in reversed(rows):
        if row.get("type") == "judgement" and row.get("fix") and not row.get("staysHere") and kinds.get(row.get("asset")) == kind and row["fix"] not in seen:
            seen.add(row["fix"])
            out.append({"asset": row.get("asset"), "pack": row.get("pack"), "fix": row["fix"]})
    return out[:8]


# ----------------------------------------------------------------- dispatch

def call(service, name: str, args: dict) -> dict:
    if name == "image.pixelize":
        return _batch(service, args, "pixelize")
    if name == "image.recolor":
        return _batch(service, args, "recolor")
    if name == "image.slice":
        return _slice(service, args)
    if name == "image.atlas":
        return _atlas(service, args)
    if name == "image.atlas_patch":
        return _atlas_patch(service, args)
    if name == "image.layout_preview":
        return _layout(service, args)
    if name == "image.judge":
        return judge(service, args)
    if name == "image.ledger":
        return ledger(service, args)
    raise ValueError("Unknown game-art action")
