"""Texture tools: seamless 4K PBR materials drawn by code and aged by their own weather (rust/texture-forge).

texture.make draws each material (brick, planks, cobbles, hullplate, silt, sailcloth, court) at up to 8192 px, then runs its
history as water on its own height field: droplets run down walls or downhill on floors, carry dirt into recesses
(grime), stain the faces they run over (streaks, concentrated under runoff sources on walls), carry rust off iron and
leave salt crust where they dry on porous ground. Per material it writes albedo (sRGB), normal (OpenGL +Y), roughness,
metallic, AO, 16-bit height, the weather masks (R grime, G streak, B salt, A rust), a lit preview and 1024 px Roblox
cuts, plus receipt.json with checks: seams against the tile's own strongest edges (fail), albedo too dark or hot, flat
albedo, aliasing normals, uniform roughness (warn). About 8 s per 4K material on 16 threads.

texture.check re-reads made maps from disk and runs the same checks: read-only.
texture.list names the materials (with how they lie, wall or floor) and the climates.
"""
from __future__ import annotations

import glob
import time

from .rust_tools import resolved, run_json

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
MATERIAL_NAMES = ("brick", "planks", "cobbles", "hullplate", "silt", "sailcloth", "court")  # texture-forge list order
CLIMATES = ("sea", "city", "dry", "none")
DEFINITIONS = [
    ("texture.make", "Draw seamless PBR materials by code at 4K by default (size 512..8192), aged by a weather "
     "simulation run on each material's own height field: no model calls, no uploads. materials from texture.list "
     "(default all: brick, planks, cobbles, hullplate, silt, sailcloth, court: Orb Clash's court drawn once over the "
     "Floor disc, not a tile; best with climate none); age in years (default 30) and climate "
     "(sea: salt crust and green runoff, city: soot, dry, none) set how much history shows; seed draws a variant "
     "(name-sN). Writes into out per material NAME-albedo/normal/roughness/metallic/ao.png, NAME-height.png (16-bit), "
     "NAME-weather.png (R grime, G streaks, B salt, A rust, for shader ageing), NAME-preview.png (lit 2x2 tiling beside "
     "the maps) and roblox/NAME-*.png at 1024 (the most Roblox takes; roblox=false skips), plus receipt.json with checks "
     "per material: seam (fail), dark, hot, flat, normal aliasing, uniform roughness (warns). About 8 s per 4K material.",
     {"out": TEXT, "materials": {"type": "array", "items": TEXT}, "size": NUMBER, "seed": NUMBER, "age": NUMBER,
      "climate": {"type": "string", "enum": list(CLIMATES)}, "roblox": {"type": "boolean"}}, ["out"]),
    ("texture.check", "Check made PBR maps in a folder the way they will tile: seam against the tile's own strongest "
     "edges, albedo darker or hotter than real surfaces, flat albedo, aliasing normals, uniform roughness. names picks "
     "materials (NAME as in NAME-albedo.png); default every material in dir. Read-only.",
     {"dir": TEXT, "names": {"type": "array", "items": TEXT}}, ["dir"]),
    ("texture.list", "List the texture.make materials (wall or floor, what each is) and the weather climates.", {}, []),
]
TIMEOUT = {"texture.make": 900, "texture.check": 300, "texture.list": 30}


def names_for(args: dict) -> list[str]:
    """The NAME prefixes texture.make writes for these arguments, in order (what texture.check re-reads)."""
    seed = int(float(args.get("seed") or 0))
    return [(m if seed == 0 else f"{m}-s{seed}") for m in (args.get("materials") or MATERIAL_NAMES)]


def argv_for(name: str, args: dict) -> list[str]:
    if name == "texture.list":
        return ["list"]
    if name == "texture.check":
        return ["check", resolved(args["dir"]), *[str(n) for n in args.get("names") or []]]
    argv = ["make", "--out", resolved(args["out"])]
    if args.get("materials"):
        argv += ["--materials", ",".join(str(m) for m in args["materials"])]
    for key in ("size", "seed"):
        if args.get(key) not in (None, ""):
            argv += ["--" + key, str(int(float(args[key])))]
    if args.get("age") not in (None, ""):
        argv += ["--age", str(float(args["age"]))]
    if args.get("climate"):
        argv += ["--climate", str(args["climate"])]
    if args.get("roblox") is False:
        argv.append("--no-roblox")
    return argv


def call(service, name: str, args: dict) -> dict:
    if name not in TIMEOUT:
        return {"ok": False, "error": f"unknown texture tool {name}"}
    if name == "texture.make" and not args.get("out"):
        return {"ok": False, "error": "Give out, the folder the maps go in"}
    if name == "texture.check" and not args.get("dir"):
        return {"ok": False, "error": "Give dir, the folder texture.make wrote"}
    if name == "texture.check":
        from .rust_tools import missing
        gone = missing([args["dir"]], "folder")
        if gone:
            return {"ok": False, "error": gone}
    started = time.time()
    from .kept_files import around
    kept = [(resolved(args["out"]), "receipt.json", *[folder + glob.escape(n) + "-*.png" for n in names_for(args) for folder in ("", "roblox/")])] \
        if name == "texture.make" else []
    answer = around(kept, lambda: run_json("texture-forge", argv_for(name, args), TIMEOUT[name]))
    if name == "texture.make" and answer.get("tool") == "texture-forge":
        from .eyes import mark_assets
        mark_assets(resolved(args["out"]), started)
        answer["receipt"] = resolved(args["out"]) + "/receipt.json"
        answer["look"] = "Open each NAME-preview.png (lit tiling) and a 1:1 crop of the albedo before using a material: the checks catch seams and broken values, not taste."
    return answer
