"""VFX tools: anime spell and ability flipbooks drawn by code (rust/vfx-forge), no model calls and no uploads.

vfx.make draws cel-banded flipbooks (charge, slash, impact, bolt, shockring, puff, sparkle, salt, speedlines) as
4-bit palette indices: one sheet takes any rim/core colour at runtime. Per effect it writes a preview PNG, a Luau
module a Roblox game decodes into an EditableImage (no texture upload), and receipt.json with the checks: nothing cut
off at a frame edge, no blank frame before the effect has played, a hot core, warned when busy or popping. The whole
nine-effect set draws in about a second on 16 threads (the Python prototype took 1 to 20 s per sheet).

vfx.check re-reads Luau modules the way the game will and runs the same checks: read-only, a few hundred ms.
vfx.list names the effects with their role (windup, strike, aftermath) and frame rate.
"""
from __future__ import annotations

import time
from pathlib import Path

from .rust_tools import resolved, run_json

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
COLOUR = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}
DEFINITIONS = [
    ("vfx.make", "Draw anime VFX flipbooks by code, no model calls and no uploads: effects (default all) from vfx.list "
     "(charge = wind-up, slash/impact/bolt/salt = strike, shockring/puff/sparkle = aftermath, speedlines). Each is a "
     "Roblox flipbook (size 256/512/1024, grid 2/4/8 for Grid2x2/4x4/8x8) of hard cel bands stored as 4-bit palette "
     "indices, so one sheet takes any rim and core colour at runtime. seed draws a variant (name-sN). Writes per effect "
     "name.png (preview in rim/core), name.luau (decode into an EditableImage) and sheets.png (every frame in a row) "
     "plus receipt.json with checks per sheet: clipped (cut at a frame edge), blank (empty before half played), flat "
     "(no white-hot core), busy, pop. About a second for all nine.",
     {"out": TEXT, "effects": {"type": "array", "items": TEXT}, "size": NUMBER, "grid": NUMBER, "ss": NUMBER,
      "seed": NUMBER, "rim": COLOUR, "core": COLOUR}, ["out"]),
    ("vfx.check", "Check Luau flipbook modules made by vfx.make the way a game will read them: decode (base64, RLE, "
     "16-entry palette, size), then per frame coverage, core and edge pixels with the same verdict (fails: clipped, "
     "blank, unreadable; warns: flat, busy, pop). Read-only and quick.",
     {"paths": {"type": "array", "items": TEXT, "minItems": 1}}, ["paths"]),
    ("vfx.list", "List the vfx.make effects with their role (windup, strike, aftermath), frame rate and what each looks like.",
     {}, []),
]
EFFECT_NAMES = ("charge", "slash", "impact", "bolt", "shockring", "puff", "sparkle", "salt", "speedlines")  # vfx-forge list order
TIMEOUT = {"vfx.make": 300, "vfx.check": 120, "vfx.list": 30}
def _colour(value) -> str:
    return ",".join(str(float(v)) for v in value)


def argv_for(name: str, args: dict) -> list[str]:
    if name == "vfx.list":
        return ["list"]
    if name == "vfx.check":
        return ["check", *[resolved(p) for p in args.get("paths") or []]]
    argv = ["make", "--out", resolved(args["out"])]
    if args.get("effects"):
        argv += ["--effects", ",".join(str(e) for e in args["effects"])]
    for key in ("size", "grid", "ss", "seed"):
        if args.get(key) not in (None, ""):
            argv += ["--" + key, str(int(float(args[key])))]
    for key in ("rim", "core"):
        if args.get(key):
            argv += ["--" + key, _colour(args[key])]
    return argv


def call(service, name: str, args: dict) -> dict:
    if name not in TIMEOUT:
        return {"ok": False, "error": f"unknown vfx tool {name}"}
    if name == "vfx.make" and not args.get("out"):
        return {"ok": False, "error": "Give out, the folder the sheets go in"}
    if name == "vfx.check":
        from .rust_tools import missing
        gone = missing(args.get("paths") or [], "sheet")
        if gone:
            return {"ok": False, "error": gone}
    # The shared finder also looks in the checkout a frozen release was built from (releases carry no rust/).
    from .kept_files import around
    kept = [(resolved(args["out"]), *[e + end for e in EFFECT_NAMES for end in (".png", ".luau", "-s*.png", "-s*.luau")],
             "sheets.png", "receipt.json")] if name == "vfx.make" else []
    answer = around(kept, lambda: run_json("vfx-forge", argv_for(name, args), TIMEOUT[name]))
    if name == "vfx.make" and answer.get("tool") == "vfx-forge":
        from .eyes import mark_assets
        mark_assets(Path(resolved(args["out"])), time.time() - answer["seconds"])
        answer["receipt"] = str(Path(resolved(args["out"])) / "receipt.json")
        answer["look"] = "Open sheets.png before using a sheet: the checks catch cuts, blanks and blobs, not taste."
    return answer
