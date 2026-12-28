"""Prove Image Studio's game-art actions on real generated images against the scripts they replace.

The fixtures in config/proofs/fixtures/image-gameart are real provider output from a game mod: the raw HUD
kit sheet (opaque magenta background) and the raw title sky, plus that mod's art ledger. The portrait is drawn by code
for Neyvia (tests/test_release_laya2_works.py). references.json was written by running the mod's own scripts
(pixelize.py, pack_ui.py, compose_title.py, ledger.py, preview_layout.py) and scipy on the inputs, as pixels (sha256 of
size + RGBA bytes) or, for the BATL and JSON atlas, as exact bytes. What the portrait is part of was recorded again on
25 Dec 2026, when the portrait was replaced, with the native actions, which gave the scripts' results on the old one
(except, on a Mac, single steps of colour in the matrix recolour; the new portrait has no colour that close to a step).

image.assets runs with a local provider that answers with the real sky, so keying, the background option, the ledger
record and LAYA's look are real; remote generation quality is not claimed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from .proofs_image_studio_tools import Witness, _service

CONTRACTS = ("image.pixelize.native", "image.recolor.native", "image.slice.components", "image.atlas.batl", "image.atlas-patch.protected",
             "image.layout.preview", "image.assets.full-bleed", "image.ledger.judged", "image.gameart.effects", "image.gameart.checks-bound")
FIXTURES = Path(__file__).resolve().parents[2] / "config" / "proofs" / "fixtures" / "image-gameart"
MATRIX = [[0.35, 0.25, 0.95], [0.04, 0.04, 0.12], [0.08, 0.06, 0.22]]


def _px(path) -> str:
    from PIL import Image
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        return hashlib.sha256(f"{rgba.width}x{rgba.height}|".encode() + rgba.tobytes()).hexdigest()


def _refused(call, *args) -> str:
    try:
        call(*args)
    except (ValueError, PermissionError) as error:
        return str(error) or "refused"
    return ""


def _sky_provider(sky: Path):
    from PIL import Image

    def provider(prompt, size, out_path, input_image):
        width, height = (int(v) for v in size.split("x"))
        with Image.open(sky) as image:
            image.convert("RGBA").resize((width, height), Image.LANCZOS).save(out_path, "PNG")
        return {"ok": True, "elapsedMs": 1, "threadId": "fixture-sky"}
    return provider


def _cases(service, case: Path, witness: Witness) -> list[dict]:
    from . import neyvia_image_studio as studio
    from .cl import image_gameart_effects as effects
    from .manual_check_proof import require
    from .neyvia_image_tools import call
    (pixel, recolor, sliced, atlas_c, patch_c, layout_c, bleed, ledger_c, effect, bound) = CONTRACTS
    refs = json.loads((FIXTURES / "references.json").read_text(encoding="utf-8"))
    src = case / "in"
    shutil.copytree(FIXTURES, src)
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=case))
    proved: list[dict] = []

    def prove(contract, key, observed, **kwargs):
        try:
            proved.append(require("image-studio", "overview", key, observed, root=case, **kwargs))
        except (AssertionError, KeyError) as error:
            witness.check(contract, False, f"check {key}: {error}"[:220])

    def effect_holds(tool, arguments, value, tamper, label, previous=None):
        check = effects.checks_for(protocol, tool, arguments)[0]["check"]
        witness.check(effect, check(arguments, value, previous) is True, f"{tool} effect accepts the real call")
        path, mutate = tamper
        kept = path.read_bytes()
        try:
            mutate(path)
            witness.check(effect, check(arguments, value, previous) is False, f"{tool} effect refuses {label}")
        finally:
            path.write_bytes(kept)

    def flip_pixel(path):
        from PIL import Image
        with Image.open(path) as image:
            rgba = image.convert("RGBA")
        x, y = rgba.width // 2, rgba.height // 2
        r, g, b, a = rgba.getpixel((x, y))
        rgba.putpixel((x, y), ((r + 97) % 256, g, b, 255))
        rgba.save(path, "PNG")

    def look(path, **brief):
        return call(service, "image.check", {"path": str(path), **brief})

    # --- pixelize: the real portrait at its in-atlas size, palette and hard alpha, equal to pixelize.py ---
    tile = case / "px" / "hero.png"
    args = {"source": str(src / "portrait-hero.png"), "out": str(tile), "size": "64x64", "colors": 32, "outline": "#0a0412"}
    made = call(service, "image.pixelize", args)
    witness.check(pixel, made["count"] == 1 and _px(tile) == refs["pixelize"], "the native pixel art equals pixelize.py's (box to 64x64, 32 colours, outline)")
    tiled, painted = look(tile, maxColours=33, hardAlpha=True), look(src / "portrait-hero.png", maxColours=33, hardAlpha=True)
    witness.check(pixel, tiled["goal"] is True and painted["goal"] is False and look(tile, maxColours=32)["goal"] is False,
                  "LAYA passes the pixel art's 32 colours plus its outline and hard alpha, and fails the painted source", misses=painted["images"][0]["misses"])
    witness.check(pixel, "replace" in _refused(call, service, "image.pixelize", args), "an existing output is refused unless replace")
    plain = case / "px" / "hero-plain.png"
    call(service, "image.pixelize", {"source": str(src / "portrait-hero.png"), "out": str(plain), "colors": 32})
    prove(bound, "laya-pixel-art", look(plain, maxColours=32, hardAlpha=True), inputs={"out": str(plain), "colors": 32},
          misses=[look(src / "portrait-hero.png", maxColours=32, hardAlpha=True)], tool="neyvia.image.check",
          args={"path": str(plain), "maxColours": 32, "hardAlpha": True})
    effect_holds("neyvia.image.pixelize", args, made, (tile, flip_pixel), "an output whose pixels changed")

    # --- recolour: matrix (pack_ui.recolor) and gradient map (compose_title.gradient_map) ---
    night, warm = case / "px" / "hero-night.png", case / "px" / "hero-gradient.png"
    by_matrix = call(service, "image.recolor", {"source": str(tile), "out": str(night), "matrix": MATRIX})
    gradient_args = {"source": str(tile), "out": str(warm), "gradient": refs["gradient"]}
    by_gradient = call(service, "image.recolor", gradient_args)
    witness.check(recolor, _px(night) == refs["recolorMatrix"] and _px(warm) == refs["recolorGradient"],
                  "the matrix and gradient recolours equal pack_ui.recolor and compose_title.gradient_map")
    witness.check(recolor, "matrix or gradient" in _refused(call, service, "image.recolor", {"source": str(tile), "out": str(case / "px" / "both.png"),
                                                                                              "matrix": MATRIX, "gradient": refs["gradient"]}),
                  "matrix and gradient together are refused")
    prove(bound, "laya-output", look(warm), inputs={"out": str(warm)}, misses=[{"goal": False, "count": 1}])
    effect_holds("neyvia.image.recolor", gradient_args, by_gradient, (warm, flip_pixel), "a recolour whose pixels changed")
    witness.check(recolor, by_matrix["outputs"][0]["sourceSha256"] == made["outputs"][0]["sha256"], "each output records the exact source it read")

    # --- slice: the raw provider kit (opaque magenta) keyed and cut, equal to scipy's labels ---
    kit = case / "kit"
    slice_args = {"source": str(src / "hud-kit-provider.png"), "out": str(kit), "gap": 2, "minArea": 375}
    pieces = call(service, "image.slice", slice_args)
    witness.check(sliced, pieces["count"] == len(refs["slice"]) == 12 and pieces["keyed"] is True, "the opaque kit sheet is keyed and cut into its 12 pieces",
                  count=pieces["count"])
    witness.check(sliced, sorted(_px(row["path"]) for row in pieces["pieces"]) == refs["slice"], "every piece equals scipy's labelled component with its own alpha")
    merged = call(service, "image.slice", {**slice_args, "out": str(case / "kit-gap3"), "gap": 3})
    witness.check(sliced, merged["count"] == refs["sliceGap3Count"] == 11, "a wider gap merges two close pieces, as scipy does")
    index = json.loads((kit / "slices.json").read_text(encoding="utf-8"))
    witness.check(sliced, [row["name"] for row in index["pieces"]] == [f"piece-{i:02d}" for i in range(1, 13)] and index["sourceSha256"] == pieces["sourceSha256"],
                  "slices.json lists the pieces in reading order with the source hash")
    first = pieces["pieces"][0]["path"]
    prove(bound, "laya-piece", look(first), results={"made": pieces}, misses=[{"goal": False, "count": 1}, {"goal": True, "count": 0}],
          tool="neyvia.image.check", args={"path": first})
    effect_holds("neyvia.image.slice", slice_args, pieces, (Path(first), flip_pixel), "a piece file whose pixels changed")

    # --- atlas: pieces pixelized as pack_ui did, the portrait and a dim layer, packed to a BATL + JSON atlas ---
    call(service, "image.pixelize", {"sources": [row["path"] for row in pieces["pieces"]], "outDir": str(case / "kit-px"), "scale": 2, "colors": 24, "alphaCut": 100})
    tiles = [{"name": "kit/" + row["name"], "path": str(case / "kit-px" / row["file"])} for row in pieces["pieces"]]
    tiles += [{"name": "portrait/hero", "path": str(tile)}, {"name": "bg/dim", "solid": "#00000096", "width": 64, "height": 36}]
    atlas_args = {"tiles": tiles, "out": str(case / "atlas"), "name": "ui", "format": "both"}
    packed = call(service, "image.atlas", atlas_args)
    files = packed["files"]
    witness.check(atlas_c, [t["name"] for t in tiles] == refs["atlasOrder"] and _px(files["png"]["path"]) == refs["atlasPng"],
                  "the packed sheet equals pack_ui.pack's for the same tiles")
    witness.check(atlas_c, files["batl"]["sha256"] == refs["atlasBatl"] and files["json"]["sha256"] == refs["atlasJson"],
                  "the BATL atlas and the JSON atlas are byte-equal to pack_ui.pack's")
    laya = look(files["png"]["path"], pow2=True)
    witness.check(atlas_c, laya["goal"] is True and laya["images"][0]["facts"].get("frames") == 14, "LAYA reads the power-of-two sheet with its 14 rectangles",
                  facts={k: laya["images"][0]["facts"].get(k) for k in ("frames", "width", "height")})
    sidecar = Path(files["json"]["path"])
    good = sidecar.read_bytes()
    broken = json.loads(good)
    broken["tiles"]["bg/dim"] = list(broken["tiles"]["portrait/hero"][:2]) + [64, 36]
    sidecar.write_text(json.dumps(broken), encoding="utf-8")
    try:
        overlapped = look(files["png"]["path"], pow2=True)
    finally:
        sidecar.write_bytes(good)
    witness.check(atlas_c, overlapped["goal"] is False, "LAYA fails a sheet whose atlas rectangles overlap", misses=overlapped["images"][0]["misses"][:2])
    prove(bound, "laya-atlas", laya, results={"made": packed}, misses=[overlapped], tool="neyvia.image.check", args={"path": files["png"]["path"], "pow2": True})
    effect_holds("neyvia.image.atlas", atlas_args, packed, (Path(files["batl"]["path"]), lambda p: p.write_bytes(p.read_bytes()[:-3] + b"\x01\x00\x00")),
                 "a BATL atlas whose bytes changed")

    # --- atlas page patch: the gradient portrait into its rectangle, every other pixel unchanged ---
    page = case / "atlas" / "ui-patched.png"
    patch_args = {"page": files["png"]["path"], "atlas": files["batl"]["path"], "tiles": [{"name": "portrait/hero", "path": str(warm)}], "out": str(page)}
    patched = call(service, "image.atlas_patch", patch_args)
    witness.check(patch_c, patched["outsideUnchanged"] is True and _px(page) == refs["patchedPage"], "the patched page equals the reference paste, outside pixels unchanged")
    witness.check(patch_c, bool(_refused(call, service, "image.atlas_patch", {**patch_args, "tiles": [{"name": "portrait/hero", "path": str(src / "portrait-hero.png")}],
                                                                             "out": str(case / "atlas" / "wrong.png")})),
                  "a tile whose size differs from its rectangle is refused")
    prove(bound, "laya-page", look(page), inputs={"out": str(page)}, misses=[{"goal": False, "count": 1}])
    effect_holds("neyvia.image.atlas_patch", patch_args, patched, (page, flip_pixel), "a page whose pixels changed")

    # --- layout preview over that atlas: equal to preview_layout.py, missing tiles listed ---
    preview = case / "preview.png"
    layout_args = {"layout": str(src / "layout.json"), "data": str(src / "layout-data.json"), "atlas": files["json"]["path"], "out": str(preview)}
    shown = call(service, "image.layout_preview", layout_args)
    witness.check(layout_c, shown["complete"] is True and shown["missing"] == [] and _px(preview) == refs["layoutPreview"],
                  "the preview is complete and equal to preview_layout.py's render")
    gap = call(service, "image.layout_preview", {**layout_args, "data": {"data": {"panel": "piece-01", "hero": "nobody", "badge": "piece-05"}},
                                                 "out": str(case / "preview-missing.png")})
    witness.check(layout_c, gap["complete"] is False and gap["missing"] == ["tile:portrait/nobody"], "a tile the atlas lacks is listed as missing", missing=gap["missing"])
    prove(bound, "laya-preview", look(preview), inputs={"out": str(preview)}, misses=[{"goal": False, "count": 1}])
    effect_holds("neyvia.image.layout_preview", layout_args, shown, (preview, flip_pixel), "a render whose pixels changed")

    # --- full bleed: the real sky keyed by default loses most of itself; background keep never keys ---
    mod = case / "mod"
    mod.mkdir()
    saved = studio.PROVIDER_OVERRIDE
    studio.PROVIDER_OVERRIDE = _sky_provider(src / "sky-provider.png")
    try:
        keyed = call(service, "image.assets", {"kind": "single", "name": "sky-keyed", "subject": "night sky over a shrine", "project": str(mod), "wait": True})
        kept = call(service, "image.assets", {"kind": "single", "name": "sky", "subject": "night sky over a shrine", "project": str(mod), "background": "keep",
                                               "wait": True})
    finally:
        studio.PROVIDER_OVERRIDE = saved
    manifest = lambda job: json.loads((Path(job["result"]["folder"]) / "manifest.json").read_text(encoding="utf-8"))
    witness.check(bleed, keyed.get("status") == "done" and kept.get("status") == "done", "both sky jobs settle done", errors=[keyed.get("error"), kept.get("error")])
    away, keep = manifest(keyed), manifest(kept)
    witness.check(bleed, max(away.get("keyedAway") or [0]) > 0.5 and "background keep" in json.dumps(call(service, "image.job", {"id": keyed["id"]})["job"].get("steps", [])),
                  "auto-keying the real sky removes most of it and the job says so", keyedAway=away.get("keyedAway"))
    witness.check(bleed, keep.get("background") == "keep" and not keep.get("keyedAway"), "background keep records no keying", keyedAway=keep.get("keyedAway"))
    full, holed = call(service, "image.check", {"job": kept["id"], "fullBleed": True}), call(service, "image.check", {"job": keyed["id"], "fullBleed": True})
    witness.check(bleed, full["goal"] is True and holed["goal"] is False, "LAYA's fullBleed passes the kept sky and fails the keyed one",
                  misses=holed["images"][0]["misses"] if holed["images"] else None)
    prove(bound, "laya-full-bleed", full, results={"made": kept}, misses=[holed], tool="neyvia.image.check", args={"job": kept["id"], "fullBleed": True})

    # --- ledger: both generations logged with LAYA's look; judgements; the reference summary equals ledger.py ---
    logged = call(service, "image.ledger", {"project": str(mod)})
    witness.check(ledger_c, logged["generations"] == 2 and set(logged["unjudged"]) == {"sky", "sky-keyed"} and (mod / "ART-LEDGER.jsonl").is_file(),
                  "image.assets logged both generations in the project's ART-LEDGER.jsonl", generations=logged["generations"])
    record = [json.loads(line) for line in (mod / "ART-LEDGER.jsonl").read_text(encoding="utf-8").splitlines()]
    witness.check(ledger_c, all(row["laya"] and row["jobId"] for row in record) and {row["background"] for row in record} == {"key", "keep"},
                  "each generation carries its job, background and LAYA's first look")
    prove(bound, "ledger-logged", logged, inputs={"project": str(mod)}, misses=[{**logged, "generations": 0}], tool="neyvia.image.ledger", args={"project": str(mod)})
    judge_args = {"asset": "sky", "outcome": "accepted", "why": "full-bleed night sky, nothing keyed away", "project": str(mod)}
    previous = effects.snapshot_for(protocol, "neyvia.image.judge", judge_args)
    judged = call(service, "image.judge", judge_args)
    witness.check(ledger_c, judged["warning"] is None and judged["judgement"]["laya"] and judged["judgement"]["laya"][0]["goal"] is True,
                  "an accepted full-bleed set is judged with LAYA's facts and no warning")
    after = call(service, "image.ledger", {"project": str(mod)})
    prove(bound, "ledger-judged", after, inputs={"project": str(mod), "asset": "sky"}, misses=[logged, {**after, "generations": 0}], tool="neyvia.image.ledger")
    check = effects.checks_for(protocol, "neyvia.image.judge", judge_args)[0]["check"]
    witness.check(effect, check(judge_args, judged, previous) is True and check({**judge_args, "outcome": "rejected"}, judged, previous) is False
                  and check(judge_args, judged, effects.snapshot_for(protocol, "neyvia.image.judge", judge_args)) is False,
                  "the judgement effect accepts its own new ledger line and refuses other arguments or an old line")
    warned = call(service, "image.judge", {"asset": "sky-keyed", "outcome": "accepted", "why": "looked fine in the thumbnail", "project": str(mod)})
    witness.check(ledger_c, bool(warned["warning"]) and warned["summary"]["usable"] == 2, "accepting a set LAYA failed is recorded with a warning",
                  warning=(warned["warning"] or "")[:120])
    reference = case / "reference"
    reference.mkdir()
    shutil.copyfile(src / "ART-LEDGER.jsonl", reference / "ART-LEDGER.jsonl")
    summary = call(service, "image.ledger", {"project": str(reference)})
    witness.check(ledger_c, {k: summary.get(k) for k in refs["ledger"]} == refs["ledger"], "the reference ledger summary equals ledger.py's",
                  summary={k: summary.get(k) for k in refs["ledger"]})
    witness.check(ledger_c, len(summary["lessons"]) >= 1, "earlier judgements leave lessons for the next generation", lessons=len(summary["lessons"]))
    witness.check(bound, len(proved) == 9, "every game-art check passed on its goal and failed on its misses", checks=len(proved))
    return proved


def self_check(root=None, selected=None) -> dict:
    from .contract_gate import wants

    started = time.perf_counter()
    if selected is not None and not set(selected).intersection(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    if not wants(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    case = (Path(root) if root else Path(tempfile.gettempdir()) / "neyvia-image-gameart") / uuid.uuid4().hex
    case.mkdir(parents=True, exist_ok=False)
    witness = Witness()
    previous_state = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(case)
    try:
        proved = _cases(_service(case), case, witness)
        return {"ok": not witness.failures, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case), "manualChecks": proved,
                "frontier": "Proves the game-art actions on real provider images against the mod scripts they replace (pixels and atlas bytes), "
                            "LAYA's palette, alpha, full-bleed and atlas checks, the art ledger and the CL effect family; image.assets uses a local "
                            "provider that answers with the real sky, so remote generation quality and taste are not claimed."}
    except Exception as error:  # noqa: BLE001 - report, never hide
        if not witness.failures:
            witness.failures.append(f"{type(error).__name__}: {error}")
            witness.cases.append({"id": "image-gameart", "contracts": list(CONTRACTS), "ok": False, "error": f"{type(error).__name__}: {error}"})
        return {"ok": False, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case)}
    finally:
        if previous_state is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous_state
