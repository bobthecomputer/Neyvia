"""Art-direction lenses on any image (rust/art-judge): the parts of taste that have numbers, in a few hundred ms.

art.judge measures one frame:
- values: does it fall into one dark and one light mass (Otsu split), its range and key;
- squint: what contrast survives a 16-pixel thumbnail;
- palette: OKLab k-means swatches, hue scheme, saturation budget, warm-light/cool-shadow split;
- focus: where the eye lands (multi-scale centre-surround saliency), how hard a second place competes, thirds, edge pull;
- subject: whether the place the eye lands is the most contrasted (and brightest, or darkest on light) part of the frame;
- silhouette: the subject's value separation from its ground and its two-value shape (advice: busy praised frames have rivals);
- surface: material on the surfaces or blocks of flat colour (fine-step p90, flat share);
- detail: whether detail gathers where the eye lands and leaves places to rest;
- tilt: an accidental, slightly-off horizon;
- banding: 8-bit steps in smooth gradients;
- shape: silhouette fill and outline complexity, when the image has alpha.
Each lens returns good, says (plain words), score and data. paul_fit (0..1) places the frame between the frames Paul
called slop and the ones he praised, from the three measures that told them apart (lightness range, surface, squint);
its calibration field names those frames. overlay writes the frame with thirds and the eye rings
beside its two-value read and its heat map, with the palette strip under them.

art.rank judges several variants with the same intent and orders them by the mean lens score, for keep-or-revert loops.

The store pipeline (where a Roblox game earns its clicks):
- art.cut cuts icon (512x512) or thumbnail (1920x1080) candidates from a frame around the places the eye lands, at
  several zooms, inside a safe area that leaves the HUD out;
- art.shelf judges candidates at the size players see them (icon tile 150 px, 100 px on a phone; thumbnail card
  300x169, 192x108) on a shelf of neighbouring games on Roblox's dark and light pages: how hard each pulls the eye
  there, whether it reads, subject span, colour accent, rivals, clutter, UI panels left in, corners the rounded tile
  clips, plus paul_fit at full size; sheet=PATH draws those shelves for a person to look at.
"""
from __future__ import annotations

import glob
from pathlib import Path

from .rust_tools import resolved, run_json

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
FRACTION = {"type": "number", "minimum": 0, "maximum": 1}
INTENT = {
    "sat_budget": NUMBER,
    # [x, y] fractions of the frame; the CL signature shows it as focus?: [0..1, 0..1] (8 Dec: "list" sent agents
    # trying names and boxes).
    "focus": {"type": "array", "items": FRACTION, "minItems": 2, "maxItems": 2,
              "description": "[x, y] fractions 0..1 of the frame: where the eye should land"},
    "key": {"type": "string", "enum": ["low", "mid", "high"]},
    "scheme": {"type": "string", "enum": ["neutral", "monochrome", "analogous", "complementary", "split", "triad"]},
}
DEFINITIONS = [
    ("art.judge", "Measure a frame's art direction (PNG or JPG): two-value read and range, squint (thumbnail contrast), palette "
     "(swatches, hue scheme, hue arcs, saturation budget, light/shadow temperature), where the eye lands and what competes "
     "with it, whether the subject is the most contrasted place, its silhouette, surface material (blocks of flat colour "
     "warn), whether detail leads the eye, accidental horizon tilt, banding, and silhouette when the image has alpha. Each "
     "lens answers good, says, score, data; clean is true when no lens warned. paul_fit {fit 0..1, reads_as, parts, "
     "calibration}: how close the frame sits to frames that were praised (wide range, material on surfaces, survives the squint) "
     "against frames called slop. Intent: sat_budget (vivid share allowed, "
     "default 0.2), focus [x,y] in 0..1 (where the eye should land), key low/mid/high, scheme. overlay=PATH writes the "
     "frame with thirds and eye rings beside its two-value read and heat map. A few hundred ms; measured lenses, not "
     "taste: look at the frame too.",
     {"image": TEXT, "overlay": TEXT, **INTENT}, ["image"]),
    ("art.rank", "Judge two or more variants of a frame with the same intent (see art.judge) and order them by mean lens "
     "score, best first, each with the lenses that warned: the measured half of a keep-or-revert choice. Read-only.",
     {"images": {"type": "array", "items": TEXT, "minItems": 2}, **INTENT}, ["images"]),
]
SAFE = {"type": "array", "items": FRACTION, "minItems": 4, "maxItems": 4,
        "description": "[x0, y0, x1, y1] fractions 0..1 of the frame the cut stays inside"}
DEFINITIONS += [
    ("art.cut", "Cut Roblox store candidates from a game frame (PNG or JPEG): kind icon (512x512) or thumb "
     "(1920x1080), around the strongest places the eye lands at several zooms (subject centred for icons, on a third "
     "for thumbnails), near-duplicates dropped. safe [x0,y0,x1,y1] in 0..1 keeps the cut inside an area (leave the "
     "HUD out, e.g. [0,0.09,1,0.84]); count (default 8). Writes PNGs into out and lists them with their crop rects; "
     "feed them to art.shelf. Under a second per 4K frame.",
     {"image": TEXT, "kind": {"type": "string", "enum": ["icon", "thumb"]}, "out": TEXT, "count": NUMBER, "safe": SAFE},
     ["image", "out"]),
    ("art.shelf", "Judge Roblox icon or thumbnail candidates where players see them: each at display size (icon "
     "tile 150 px and 100 px on a phone, thumbnail card 300x169 and 192x108) in the middle of a shelf of neighbours "
     "(other games' icons or frames; without them, the other candidates) on Roblox's dark and light pages. Per "
     "candidate: shelf_pull (its share of the eye against the tiles around it, above 1 it wins), read, phone_read, "
     "subject_span, accent, rivals, clutter, ui_panels (HUD left in), corner_clip, paul_fit, warned, score; ranked "
     "best first. sheet=PATH writes those shelves as one PNG to look at at 100%. Measured, not a click-through "
     "prediction.",
     {"images": {"type": "array", "items": TEXT, "minItems": 1}, "kind": {"type": "string", "enum": ["icon", "thumb"]},
      "neighbours": {"type": "array", "items": TEXT}, "sheet": TEXT}, ["images"]),
]
TIMEOUT = {"art.judge": 120, "art.rank": 600, "art.cut": 300, "art.shelf": 600}


def _intent(args: dict) -> list[str]:
    argv = []
    if args.get("sat_budget") not in (None, ""):
        argv += ["--sat-budget", str(float(args["sat_budget"]))]
    if args.get("focus"):
        argv += ["--focus", ",".join(str(float(v)) for v in args["focus"])]
    for key in ("key", "scheme"):
        if args.get(key):
            argv += ["--" + key, str(args[key])]
    return argv


def argv_for(name: str, args: dict) -> list[str]:
    if name == "art.cut":
        argv = ["cut", resolved(args["image"]), "--kind", str(args.get("kind") or "icon"), "--out", resolved(args["out"])]
        if args.get("count") not in (None, ""):
            argv += ["--count", str(int(float(args["count"])))]
        if args.get("safe"):
            argv += ["--safe", ",".join(str(float(v)) for v in args["safe"])]
        return argv
    if name == "art.shelf":
        argv = ["shelf", *[resolved(p) for p in args.get("images") or []], "--kind", str(args.get("kind") or "icon")]
        if args.get("neighbours"):
            argv += ["--neighbours", ",".join(resolved(p) for p in args["neighbours"])]
        if args.get("sheet"):
            argv += ["--sheet", resolved(args["sheet"])]
        return argv
    if name == "art.rank":
        return ["rank", *[resolved(p) for p in args.get("images") or []], *_intent(args)]
    argv = ["judge", resolved(args["image"]), *_intent(args)]
    if args.get("overlay"):
        argv += ["--overlay", resolved(args["overlay"])]
    return argv


def _as_png(path) -> str:
    """A lossless PNG copy of a JPG/WebP frame in the temp folder, keyed by the source's bytes."""
    import hashlib
    import tempfile
    from PIL import Image
    source = Path(resolved(path))
    if not source.is_file():
        return str(path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    target = Path(tempfile.gettempdir()) / "neyvia-art" / f"{source.stem}-{digest}.png"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            from .image_budget import upright
            upright(image).convert("RGB").save(target)
    return str(target)


def call(service, name: str, args: dict) -> dict:
    if name not in TIMEOUT:
        return {"ok": False, "error": f"unknown art tool {name}"}
    if name in ("art.judge", "art.cut") and not args.get("image") and args.get("path"):
        args = {**args, "image": args["path"]}  # 11 Dec: agents call it with path= and were refused
    if name == "art.judge" and not args.get("image"):
        return {"ok": False, "error": "Give image, the frame to judge"}
    if name == "art.judge" and Path(str(args["image"])).suffix.lower() in (".jpg", ".jpeg", ".webp", ".bmp"):
        args = {**args, "image": _as_png(args["image"])}  # the lenses read PNG; a JPG frame is measured as-is
    if name == "art.rank" and len(args.get("images") or []) < 2:
        return {"ok": False, "error": "Give images, two or more PNGs to compare"}
    if name == "art.cut" and not (args.get("image") and args.get("out")):
        return {"ok": False, "error": "Give image (a game frame) and out (the folder for the candidates)"}
    if name == "art.shelf" and not args.get("images"):
        return {"ok": False, "error": "Give images, the icon or thumbnail candidates"}
    from .rust_tools import missing
    inputs = [args.get("image")] if name in ("art.judge", "art.cut") else [*(args.get("images") or []), *(args.get("neighbours") or [])]
    gone = missing(inputs, "image")
    if gone:
        return {"ok": False, "error": gone}
    from .kept_files import around
    if name == "art.cut":
        kept = [(resolved(args["out"]), glob.escape(Path(str(args["image"])).stem) + "-*.png")]
    else:
        kept = [resolved(args[key]) for key, tool in (("overlay", "art.judge"), ("sheet", "art.shelf")) if name == tool and args.get(key)]
    answer = around(kept, lambda: run_json("art-judge", argv_for(name, args), TIMEOUT[name]))
    # The binary's JSON names its command, not its crate (11 Dec: a warned run came back "The tool failed").
    measured = "error" not in answer and (answer.get("tool") == "art-judge" or "command" in answer)
    if measured and answer.get("exit") in (0, 1) and name in ("art.cut", "art.shelf"):
        # Warned candidates are findings; clean says none warned.
        answer["clean"] = bool(answer.get("ok"))
        answer["ok"] = True
    if measured and answer.get("exit") in (0, 1) and name == "art.judge":
        # A lens warning is a finding, not a failed call: ok says the frame was measured, clean says nothing warned.
        answer["clean"] = bool(answer.get("ok"))
        answer["ok"] = True
        if answer.get("overlay"):
            from .eyes import mark_diagnostic
            mark_diagnostic(answer["overlay"])  # a measurement about the frame, never a delivery done() must look at
    return answer
