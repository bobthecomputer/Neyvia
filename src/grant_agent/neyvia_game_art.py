"""Game art tools: one end-to-end tool per 2D job (pixel art, sprite sheets, character animation, cut-outs, scan cleanup).

Each call runs LAYA 2D (scene_core/game_art.py) in its own hidden process. A prompt becomes our own shape program,
improved by LAYA (scene_core/shape_program.py) and rendered by Blender: that render is the first picture (Paul, 19 Nov:
assets come from LAYA, not image generation). Neyvia's image route draws it only when asked (draw=true, or
motion="draw" for an animation). Every improvement after it is a measured, reversible edit kept only when the findings
shrink, with no model call in the loop. The answer carries the receipt (neyvia.laya2d/1) and the files: the cleaned asset, the
engine-ready extras (palette, sheet + JSON, preview GIF, line art) and stages.png, a picture of every kept and reverted
edit to look at before trusting the result.
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .rust_tools import binary, resolved

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
GIVEN = {"prompt": TEXT, "image": TEXT, "out": TEXT, "name": TEXT, "seconds": NUMBER, "draw": {"type": "boolean"}}
PROMPT_NOTE = (" A prompt is built by LAYA: a shape program fixed by LAYA and rendered by Blender (no image generation); "
               "draw=true has Neyvia's image route draw it instead (provider, only when asked).")
DEFINITIONS = [
    ("gameart.pixel_art", "Make or clean a pixel-art sprite, no model calls in the loop: give an image (AI 'pixel art' with fake "
     "pixels, an upscale, a sprite on a flat background) or a prompt (Neyvia draws it first). LAYA keys the background, finds the "
     "real pixel grid and samples it to native size, cuts the palette step by step (colours, default 16), removes stray and "
     "key-coloured pixels, smooths outline spurs and notches, adds a selective outline where it is missing and trims. "
     "Returns name.png, name@Nx.png, palette.png, stages.png and receipt.json in out." + PROMPT_NOTE,
     {**GIVEN, "size": NUMBER, "colours": NUMBER, "outline": {"type": "boolean"}}, []),
    ("gameart.sprites", "Make or clean an animation sprite sheet, no model calls in the loop: give a sheet image (rows x columns, "
     "or loose figures on a flat background) or a prompt. LAYA splits the frames, keys the background, removes key spill and "
     "fringes, aligns every frame on one anchor (feet, centre or none), evens scale and colour drift between frames and packs "
     "an engine sheet. Returns frames/, name-sheet.png (bled edges), name-sheet.json (neyvia.spritesheet/1 with pivots), "
     "name-preview.gif, stages.png (onion skin per stage) and receipt.json. A prompt gives a four-direction turnaround sheet." + PROMPT_NOTE,
     {**GIVEN, "rows": NUMBER, "columns": NUMBER, "anchor": {"enum": ["feet", "centre", "none"]},
      "style": {"enum": ["painted", "pixel"]}}, []),
    ("gameart.animate", "Animate a game character: give a character picture (any flat background or transparent) or a prompt "
     "(LAYA builds the character from a shape program; draw=true has the image route draw it) and an action (idle, walk, run, "
     "attack, cast, jump, hurt, death, or a short description). motion breathe (default), bob, squash or flash: frames are made "
     "from the picture alone, no model at all. motion draw (only when asked): the image route draws the whole action as one "
     "sheet from the character picture, one provider call. Then LAYA runs "
     "the sprite ladder with the character as reference, no model calls: keys the frames, scales them to the game size "
     "(size: median figure height, default 128), mirrors frames drawn facing the wrong way, moves colour drift back onto the "
     "character's palette, aligns feet, removes spill and fringes. Returns frames/, name-sheet.png, name-sheet.json, "
     "name-aseprite.json (Phaser, Unity, Defold importers), name.tres (Godot 4 SpriteFrames), name-preview.gif, "
     "character.png, stages.png and receipt.json.",
     {**GIVEN, "action": TEXT, "motion": {"enum": ["draw", "breathe", "bob", "squash", "flash"]}, "frames": NUMBER,
      "size": NUMBER, "fps": NUMBER, "loop": {"type": "boolean"}, "style": {"enum": ["painted", "pixel"]}}, []),
    ("gameart.cutout", "Cut out a painted game asset (item, prop, portrait, UI piece) cleanly, no model calls in the loop: give an "
     "image on a flat background or a prompt. LAYA keys the background with soft edges unmixed from it, removes key spill, "
     "halos, haze, specks and pinholes, resizes to the subject size, trims with a pad, bleeds edge colour under clear pixels "
     "(no dark fringe in engines) and can fit a power-of-two canvas. Returns name.png, stages.png and receipt.json." + PROMPT_NOTE,
     {**GIVEN, "size": NUMBER, "pad": NUMBER, "pow2": {"type": "boolean"}}, []),
    ("gameart.scan", "Clean a phone photo or scan of a drawing into flat art, no model calls in the loop: give an image (a prompt "
     "is refused, a scan starts from a real page). LAYA finds the page and squares it from perspective, crops the desk, clears "
     "objects on the edge, evens lamp light, whitens the paper, repaints invented areas as paper, takes colour casts out of "
     "the paper, deepens faint ink and removes specks and paper grain while keeping hatching. Returns name.png, name-lineart.png (ink on clear), stages.png and receipt.json.",
     {"image": TEXT, "out": TEXT, "name": TEXT, "seconds": NUMBER}, ["image"]),
    ("gameart.check", "Measure one image for a 2D job without changing it (kind: pixel, sprites, cutout or scan): the LAYA "
     "findings with their evidence and the fix each would run. Read-only and quick.",
     {"kind": {"enum": ["pixel", "sprites", "cutout", "scan"]}, "image": TEXT, "rows": NUMBER, "columns": NUMBER},
     ["kind", "image"]),
]
KIND = {"gameart.pixel_art": "pixel", "gameart.sprites": "sprites", "gameart.cutout": "cutout", "gameart.scan": "scan",
        "gameart.animate": "animate"}
TIMEOUT = {"gameart.pixel_art": 900, "gameart.sprites": 900, "gameart.cutout": 900, "gameart.scan": 900, "gameart.check": 300,
           "gameart.animate": 900}
MANUAL = Path(__file__).resolve().parents[2] / "manuals/cl/laya-2d.cl"
# the build of laya2d that measures what this tree's game_art.py measures: a checksum of rust/laya2d/src (main.rs, source()).
# After a change there, tests/test_game_art_check.py names the new one.
RUST_SOURCE = "96b8af87"


# findings that, still there at the end, mean the job was not done: the files are kept to look at, the answer is not ok
NOT_DONE = {
    "pixel-empty": "There is nothing to see in this picture: it is empty, or one flat colour.",
    "cutout-empty": "There is nothing to see in this picture: it is empty, or one flat colour.",
    "sheet-grid-cuts-figures": "The rows and columns given cut through the figures. Leave them out, or give the grid the figures sit in "
                               "(output names it).",
    "cutout-nothing-cut-out": "Nothing was cut out: this picture has no flat, even background to remove. Give the subject on a plain "
                              "background, or remove the background in another tool first.",
    "sheet-nothing-cut-out": "Nothing was cut out: no flat, even background goes around the figures of every frame. Give them on one plain "
                             "colour with some room on every side, or remove the background in another tool first. If the frames are "
                             "meant to fill their cells, nothing is missing.",
    "sheet-empty": "There is no figure on this sheet: it is empty, or one flat colour.",
    "scan-blank": "Nothing drawn was found on this page. Check that the picture shows the drawing.",
    "scan-ink-lost": "Part of the drawing was lost while cleaning. Compare the result with the scan and use the scan where lines are missing.",
    "scan-page-lost": "Part of the page was cut away while cleaning. Photograph the whole page again, with a little of the table around it.",
}


def _hidden(argv: list[str], timeout: int, held: str = "") -> subprocess.CompletedProcess:
    from .chat_sharing import kept_here_env
    src = Path(__file__).resolve().parents[1]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(argv, cwd=src, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=timeout, env={**kept_here_env(held), "PYTHONIOENCODING": "utf-8"}, **flags)


def _image(args: dict) -> str | None:
    if not args.get("image"):
        return None
    path = Path(resolved(args["image"]))
    return str(path) if path.is_file() else None


def _laya_source(prompt: str, folder: Path, kind: str, style: str, held: str = "") -> dict:
    """The first picture for a prompt from our own code: a LAYA-refined shape program rendered by Blender (transparent)."""
    done = _hidden([sys.executable, "-m", "grant_agent.scene_core.shape_program", "--prompt", prompt, "--out", str(folder),
                    "--name", "source", "--style", style], 600, held)
    from .neyvia_forge import reason
    receipt = folder / "receipt.json"
    if done.returncode or not receipt.is_file():
        return {"ok": False, "exit": done.returncode, "error": reason(done.stderr or done.stdout)}
    data = json.loads(receipt.read_text(encoding="utf-8"))
    image = data.get("turntable") if kind == "sprites" and data.get("turntable") else data.get("preview")
    return {"ok": bool(image) and Path(image).is_file(), "image": image, "model": data.get("model"), "findings": data.get("findings"),
            "designCalls": data.get("designCalls"), "seconds": data.get("totalSeconds"), "error": None if image else "no render"}


def _numbers(args: dict, keys: tuple) -> tuple[list[str], str | None]:
    """The given numbers as arguments, or one sentence about a number that cannot be one. 0 and nothing mean the default."""
    argv = []
    for key in keys:
        if args.get(key) in (None, ""):
            continue
        try:
            number = float(args[key])
            whole = int(number)
        except (TypeError, ValueError, OverflowError):
            number = whole = -1
        if whole < 0 or key in ("rows", "columns") and whole != number:
            return [], f"{key} is a whole number from 1 up, not {args[key]}. Leave it out for the default."
        if whole:
            argv += ["--" + key, str(whole)]
    return argv, None


def _rust_check(argv: list[str]) -> dict | None:
    """The same read-only measurements from rust/laya2d (same keys, 25-100x faster); None means use Python.

    laya2d exits 3 for what it does not measure (kind scan, not a PNG). Any failure, a missing build or a build of other
    sources falls back to the Python module, which stays the reference."""
    exe = binary("laya2d")
    if exe is None:
        return None
    try:
        done = _hidden([str(exe), "check", *argv, "--manual", str(MANUAL), "--compact"], TIMEOUT["gameart.check"])
        answer = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return {"ok": True, **answer} if answer.get("source") == RUST_SOURCE else None


def check(args: dict) -> dict:
    image = _image(args)
    if not image:
        return {"ok": False, "error": f"no image at {args.get('image')}"}
    grid, wrong = _numbers(args, ("rows", "columns"))
    if wrong:
        return {"ok": False, "error": wrong}
    argv = [str(args["kind"]), "--image", image, *grid]
    fast = _rust_check(argv)
    if fast is not None:
        return fast
    done = _hidden([sys.executable, "-m", "grant_agent.scene_core.game_art", *argv, "--out", ".", "--check"], TIMEOUT["gameart.check"])
    if done.returncode:
        return {"ok": False, "exit": done.returncode, "error": (done.stderr or "").strip()[-2000:]}
    return {"ok": True, **json.loads(done.stdout)}


# Every name a run can write in its out folder, besides its own scratch folder.
WRITES = ("palette.png", "stages.png", "receipt.json", "reference.png", "input.png", "character*.png", "frames/*", "generation/**/*",
          "source/*", "source/build/*")


def run(name: str, args: dict, *, held: str = "") -> dict:
    """``held``: why this chat may not reach the image and text models of a company (chat_sharing.last_look)."""
    kind = KIND[name]
    given = [k for k in ("prompt", "image") if args.get(k)]
    if len(given) != 1:
        return {"ok": False, "error": "Give exactly one of prompt or image"}
    if args.get("image") and not _image(args):
        return {"ok": False, "error": f"no image at {args['image']}"}
    if kind == "scan" and args.get("prompt"):
        return {"ok": False, "error": "A scan starts from a real photo or scan of a page: give image"}
    numbers, wrong = _numbers(args, ("size", "colours", "rows", "columns", "pad", "frames", "fps"))
    if wrong:
        return {"ok": False, "error": wrong}
    if held and (args.get("prompt") and args.get("draw") or kind == "animate" and args.get("motion") == "draw"):
        return {"ok": False, "error": held, "hint": "give an image, or leave out draw; then everything is made on this PC"}
    label = str(args.get("name") or kind)
    out = Path(args["out"]).expanduser().resolve()
    if label in {".", ".."} or any(mark in label for mark in "/\\"):
        return {"ok": False, "error": "name is a file name, not a path; the folder goes in out"}
    try:
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=out):
            pass
    except OSError as wrong:
        return {"ok": False, "error": f"Nothing can be written to {out} ({wrong.strerror}). Give another folder as out."}
    from .kept_files import around
    return around([(out, glob.escape(label) + "*", *WRITES)], lambda: _run(name, args, kind, label, out, held, numbers))


def _run(name: str, args: dict, kind: str, label: str, out: Path, held: str, numbers: list) -> dict:
    seconds = min(300.0, max(10.0, float(args.get("seconds") or 180)))
    argv = [sys.executable, "-m", "grant_agent.scene_core.game_art", kind, "--out", str(out), "--name", label,
            "--seconds", str(seconds)]
    built = None
    if args.get("image"):
        argv += ["--image", _image(args)]
    elif args.get("draw"):
        argv += ["--prompt", str(args["prompt"])]   # provider image route, asked for explicitly
    else:
        built = _laya_source(str(args["prompt"]), out / "source", kind, "lowpoly" if args.get("style") == "pixel" or kind == "pixel" else "smooth", held)
        if not built.get("ok"):
            return {"ok": False, "exit": built.get("exit"), "out": str(out), "error": "LAYA could not build the picture from the prompt: "
                    + str(built.get("error") or "")[:1500], "hint": "give an image, or draw=true for Neyvia's image route"}
        argv += ["--image", built["image"]]
        if kind == "sprites" and "--rows" not in numbers and "--columns" not in numbers:
            argv += ["--rows", "1", "--columns", "4"]
    if kind == "animate" and not args.get("motion"):
        argv += ["--motion", "breathe"]   # no model at all by default; motion="draw" is the provider route, only when asked
    argv += numbers   # 0 = LAYA's own default (procedures pass it when no size is given)
    for key in ("anchor", "style", "action", "motion"):
        if args.get(key):
            argv += ["--" + key, str(args[key])]
    if args.get("pow2"):
        argv.append("--pow2")
    if kind == "pixel" and args.get("outline") is False:
        argv.append("--no-outline")
    if kind == "animate" and args.get("loop") is not None:
        argv += ["--loop", "yes" if args["loop"] else "no"]
    done = _hidden(argv, TIMEOUT[name], held)
    lines = [l for l in (done.stdout or "").splitlines() if l.startswith(("  ", "LAYA 2D "))]
    from .neyvia_forge import reason
    answer = {"ok": done.returncode == 0, "exit": done.returncode, "out": str(out), "output": chr(10).join(lines)[-6000:],
              "error": reason(done.stderr) or None if done.returncode else None,
              "source": "image" if args.get("image") else "draw" if args.get("draw") else "laya-program"}
    if built:
        answer["sourceModel"] = {k: built.get(k) for k in ("image", "model", "findings", "designCalls", "seconds")}
    receipt = out / "receipt.json"
    if done.returncode == 0 and receipt.is_file():
        data = json.loads(receipt.read_text(encoding="utf-8"))
        answer.update(files=data.get("files"), start=len(data["start"]["findings"]), end=data["end"]["findings"],
                      notJudged=data["end"].get("notJudged"),
                      kept=[s["action"] for s in data["steps"] if s["status"] in ("kept", "kept-bundle")],
                      seconds=data.get("totalSeconds"), modelCalls=data.get("modelCalls"), receipt=str(receipt),
                      imageCalls=data.get("imageCalls", 1 if data.get("generated") else 0), animation=data.get("animation"),
                      look="Open files.stages and the result before trusting it; findings at 0 on wrong art is still wrong.")
        left = {finding.split("@")[0] for finding in answer["end"]}
        why = [text for finding, text in NOT_DONE.items() if finding in left]
        if why:
            answer.update(ok=False, error=" ".join(why))
    return answer


def place(out, root) -> Path:
    """The folder that ``out`` names. A relative one is in the chat's project, else in Neyvia's data folder: never beside the
    program, which an update replaces."""
    from .caller_paths import chat_folder, in_program
    path = Path(str(out)).expanduser()
    if not path.is_absolute():
        folder = chat_folder(root)
        path = (folder if folder and not in_program(folder) else Path(root)) / path
    return path.resolve()


def call(service, name: str, args: dict) -> dict:
    if name == "gameart.check":
        return check(args)
    if name in KIND:
        if not args.get("out"):
            from .caller_paths import results_folder
            args = {**args, "out": str(results_folder(service.bus.root, "gameart", str(args.get("name") or KIND[name])))}
        args = {**args, "out": str(place(args["out"], service.bus.root))}
        from .chat_sharing import last_look
        return run(name, args, held=last_look(service.bus.root, "openai"))
    return {"ok": False, "error": f"unknown game art tool {name}"}
