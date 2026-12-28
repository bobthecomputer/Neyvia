"""Contracts for the ArtCraft Craft apps (craft_apps): installed only from the user's own copy, run headless,
every output observed independently, and one real round trip per app, checked where the effect happens."""
from __future__ import annotations

import inspect
import json
import os
import sys
import zipfile
from functools import wraps
from pathlib import Path

CRAFT = ("filmcraft", "photocraft", "wordcraft", "pdfcraft", "vectorcraft", "lightcraft", "designcraft", "effectcraft",
         "gridcraft", "cadcraft", "deckcraft", "soundcraft", "figcraft")
ROUND_TRIPS = {app: f"craft.{app}.round-trip" for app in CRAFT if app not in {"filmcraft", "photocraft"}}
CONTRACTS = ("craft.install.own-copy", "craft.output.observed", "craft.effects.grounded", "craft.filmcraft.cut-title-export",
             "craft.photocraft.image-studio-psd", "craft.mod-assets.luanti-loaded", *ROUND_TRIPS.values())


class ProofFailure(AssertionError):
    """A Craft contract did not hold; never a ValueError, so refusal checks cannot swallow it."""


def _require(condition, identity, message):
    if not condition:
        raise ProofFailure(f"Contract {identity}: {message}")


def checked(identity):
    """Wrap a production function: every successful call is checked against the contract it claims."""
    def decorate(function):
        signature = inspect.signature(function)

        @wraps(function)
        def call(*args, **kwargs):
            arguments = signature.bind(*args, **kwargs)
            arguments.apply_defaults()
            result = function(*args, **kwargs)
            check(identity, arguments.arguments, result)
            return result
        return call
    return decorate


def check(identity, args, result):
    if identity == "craft.output.observed":
        # Every reported output is the file on disk now: re-observed, same bytes and hash.
        from .craft_apps import observe
        _require(result.get("ok") is True and isinstance(result.get("outputs"), list), identity, "a Craft result reports ok and its outputs")
        for reported in result["outputs"]:
            seen = observe(reported["path"])
            _require(seen["exists"], identity, f"{reported['path']} exists")
            _require(seen["sha256"] == reported.get("sha256") and seen["bytes"] == reported.get("bytes"), identity,
                     f"{reported['path']} is the file that was observed when the result was made")
            _require("error" not in seen, identity, f"{reported['path']} reads as {seen.get('format')}: {seen.get('error')}")
        return
    raise ValueError("Unknown Craft contract: " + identity)


# ---------------------------------------------------------------- self-check cases

def check_install(root, base):
    from . import craft_apps as C
    identity = "craft.install.own-copy"
    refused = []
    for bad in (base / "missing-folder", Path(sys.executable)):
        try:
            C.link("filmcraft", bad, root)
        except C.CraftError as exc:
            refused.append(str(exc)[:160])
    _require(len(refused) == 2, identity, "a missing path and a program that is not the app's CLI are refused")
    evil = base / "filmcraft-0.0.0-windows-x64-portable.zip"
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("../escaped.txt", "x")
        archive.writestr("filmcraft-0.0.0/filmcraft-cli.exe", "not a program")
    before = set((Path.home() / ".neyvia/craft/apps").glob("*")) if (Path.home() / ".neyvia/craft/apps").is_dir() else set()
    try:
        C.link("filmcraft", evil, root)
        escaped = False
    except C.CraftError as exc:
        escaped = "outside" in str(exc)
    after = set((Path.home() / ".neyvia/craft/apps").glob("*")) if (Path.home() / ".neyvia/craft/apps").is_dir() else set()
    _require(escaped and after == before and not (Path.home() / ".neyvia/craft/escaped.txt").exists(), identity,
             "a zip member outside its folder is refused before anything is extracted")
    from unittest import mock
    empty = base / "no-install"
    empty.mkdir(exist_ok=True)
    unset = {key: "" for key in os.environ if key.startswith("NEYVIA_") and key.endswith("_CLI")}
    with mock.patch.dict(os.environ, {**unset, "USERPROFILE": str(empty), "HOME": str(empty), "NEYVIA_CRAFT_HOME": "", "NEYVIA_GATE_RESOURCE_HOME": "",
                                      "ProgramFiles": str(empty), "LOCALAPPDATA": str(empty)}):
        try:
            C.binary("filmcraft", empty)
            unlinked = ""
        except C.CraftError as exc:
            unlinked = str(exc)
    _require("never downloads" in unlinked, identity, f"with no copy anywhere the app is not found and says how to link it ({unlinked[:120]})")
    linked = {}
    for app in CRAFT:
        path, source = C.locate(app, None)
        if path is None:
            continue
        row = C.link(app, path, root)
        state = C.status(app, root)
        _require(state["ok"] and state["source"] in {"linked", f"env:NEYVIA_{app.upper()}_CLI"} and state["version"] == row["version"], identity,
                 f"{app}: a linked copy reports its own version ({state})")
        linked[app] = row["version"]
    if linked:
        run = C.cli(next(iter(linked)), ["--version"], root=root)
        _require(Path(run["cwd"]).is_relative_to(Path(root) / ".agent_control" / "craft" / "runs"), identity, "each run gets its own scratch working folder")
        _require(C.NO_WINDOW == getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0), identity, "runs are started without a window")
    return {"refused": refused, "linked": linked}


def check_effects(root, base):
    from . import craft_apps as C
    from .cl import craft_effects as E
    from .module_plugins import manifests
    identity = "craft.effects.grounded"
    mutating = [a["name"] for row in manifests() if row["id"] in CRAFT or row["id"] == "craft" for a in row["actions"] if a["mutability"] != "read"]
    reads = [a["name"] for row in manifests() if row["id"] in CRAFT or row["id"] == "craft" for a in row["actions"] if a["mutability"] == "read"]
    _require(len(mutating) >= len(CRAFT) * 4, identity, f"every Craft mod declares its writes ({len(mutating)})")
    _require(set(mutating) <= E.SUPPORTED and not set(mutating) & E.READS and set(reads) <= E.READS, identity,
             "every mutating Craft action has a grounded effect and every read is a read")
    target = base / "effect.txt"
    target.write_text("real", encoding="utf-8")
    real = {"ok": True, "outputs": [C.observe(target)]}
    rows = E.checks_for(None, "neyvia.mod.wordcraft.run", {"outputs": [str(target)]})
    _require(rows and all(r["observer"] for r in rows), identity, "the effect is observed")
    previous = {"before": {str(target.resolve()): None}}
    _require(rows[0]["check"]({"outputs": [str(target)]}, real, previous), identity, "a real output passes the observer")
    forged = {"ok": True, "outputs": [{**real["outputs"][0], "sha256": "0" * 64}]}
    _require(not rows[0]["check"]({"outputs": [str(target)]}, forged, previous), identity, "a reported hash that is not the file fails the observer")
    unchanged = {"before": {str(target.resolve()): target.stat().st_mtime_ns}}
    _require(not rows[0]["check"]({"outputs": [str(target)]}, real, unchanged), identity, "a file the action did not write fails the observer")
    try:
        C.run_app("wordcraft", root=root, outputs=[]) if C.locate("wordcraft", root)[0] else None
        refused = False
    except C.CraftError:
        refused = True
    # manual.validate grounds every manual against the live tools; an invalid manual's procedures cannot run.
    from .native_tools import NativeToolRegistry
    from .neyvia_manuals import get_manual, validate
    registry = NativeToolRegistry(root)
    invalid = []
    for mid in (*CRAFT, "craft"):
        try:
            validate(get_manual(mid)[2], registry)
        except Exception as exc:  # noqa: BLE001 - every invalid manual is named, not just the first
            invalid.append(f"{mid}: {exc}")
    _require(not invalid, identity, f"every Craft manual validates against the live tools: {invalid}")
    return {"mutating": len(mutating), "reads": len(reads), "emptyOutputsRefused": refused, "manualsValid": len(CRAFT) + 1}


def check_film(root, base):
    """The film-cut-title starter runs through Neyvia's workflow engine (every step a neyvia.mod.filmcraft.* call on
    the workspace service, so the CL effect observer sees it); its export is then read again here with ffprobe."""
    from . import craft_apps as C
    from . import neyvia_workflows as wf
    from .neyvia_workspace_tools import workspace_for
    identity = "craft.filmcraft.cut-title-export"
    clips = C.footage()
    if not clips:
        return None
    workflow = json.loads((Path(__file__).resolve().parents[2] / "config/workflows/film-cut-title.json").read_text(encoding="utf-8"))
    problems = wf.validate_workflow(workflow)
    _require(not problems, identity, f"the FilmCraft workflow validates: {problems}")
    inputs = {"clips": [{"path": str(clips[0]), "in": 1, "out": 4}, {"path": str(clips[1]), "in": 1, "out": 4}],
              "title": "Neyvia x FilmCraft", "remove": [2.0, 2.5], "at": [0.5, 2.2, 4.5]}
    run = wf.call(workspace_for(root), "workflow.run", {"workflow": workflow, "inputs": inputs, "wait": True})["run"]
    _require(run["status"] == "completed", identity, f"the film-cut-title workflow completes: {run.get('error')}")
    made, video, sheet = run["results"]["cut"], run["results"]["video"], run["results"]["frames"]
    kinds = [n["kind"] for n in made["scene"]["nodes"]]
    _require(kinds.count("video-clip") == 4 and abs(made["expectedS"] - 5.5) < 1e-6, identity,
             f"two cut clips plus the remainder of the razor and a title on V2 ({kinds})")
    seen = C.probe_media(video["outputs"][0]["path"])
    stream = next((s for s in seen["streams"] if s["type"] == "video"), {})
    _require(abs(seen["durationS"] - 5.5) <= 0.1 and stream.get("frames") == made["frames"] and [stream.get("width"), stream.get("height")] == [1920, 1080], identity,
             f"ffprobe: {seen['durationS']}s, {stream.get('frames')} frames, {stream.get('width')}x{stream.get('height')}")
    laya = run["results"]["contracts"]
    _require(laya["passed"] and all(row["passed"] for row in laya["contracts"].values()), identity, f"LAYA's video contracts pass on the export: {laya['contracts']}")
    _require(isinstance(run["results"]["judge"]["verdict"]["findings"], list), identity, "LAYA's judge returns its findings for the cut")
    stills = [row for row in sheet["outputs"] if row["path"] != sheet["sheet"]]
    _require(len(stills) == 3 and all(s["exists"] and s.get("width") == 1920 for s in stills), identity, "frames extracted from the export")
    return {"runId": run["runId"], "receipts": run["folder"], "export": {"path": video["outputs"][0]["path"], "durationS": seen["durationS"], "streams": seen["streams"]},
            "sheet": sheet["sheet"]}


def check_mod_assets(root, base):
    """The mod-craft-assets starter runs through the workflow engine on Image Studio's current image and a real Luanti
    install; the engine's own log must say the mod loaded, and the packed init.lua must use all three Craft assets."""
    import zipfile
    from . import craft_apps as C
    from . import neyvia_workflows as wf
    from .neyvia_workspace_tools import workspace_for
    from .proofs_rea import luanti_install
    from .ui_command_bus import UICommandBus
    identity = "craft.mod-assets.luanti-loaded"
    engine = luanti_install()
    if engine is None or not C.footage():
        return None
    still = C._still(base, root)
    UICommandBus(Path(root)).put("image:requested", {"path": str(still), "id": "proof-mod", "sha256": C._sha(still)})
    workflow = json.loads((Path(__file__).resolve().parents[2] / "config/workflows/mod-craft-assets.json").read_text(encoding="utf-8"))
    problems = wf.validate_workflow(workflow)
    _require(not problems, identity, f"the mod workflow validates: {problems}")
    run = wf.call(workspace_for(root), "workflow.run", {"workflow": workflow, "inputs": {"gamePath": str(engine), "modId": "craft_proof", "name": "Craft Proof"}, "wait": True})["run"]
    _require(run["status"] == "completed", identity, f"the mod-craft-assets workflow completes: {run.get('error')}")
    texture, icon, sprite, played = (run["results"][key] for key in ("texture", "icon", "sprite", "run"))
    _require(texture["origin"].startswith("image-studio:") and texture["checks"]["size"] and C.image_size(texture["png"]).get("width") == 64, identity,
             "PhotoCraft made a 64 px texture from Image Studio's current image")
    _require(icon["checks"]["transparentCorner"] and icon["checks"]["opaqueCentre"], identity, "VectorCraft's icon is transparent around an opaque centre")
    _require(sprite["distinctFrames"] > 1 and C.image_size(sprite["sheet"]).get("height") == 64 * sprite["frames"], identity, "EffectCraft's sprite sheet holds frames that move")
    with zipfile.ZipFile(run["results"]["pack"]["path"]) as archive:
        names, init = set(archive.namelist()), archive.read("init.lua").decode("utf-8")
    _require({"textures/craft_proof_block.png", "textures/craft_proof_icon.png", "textures/craft_proof_anim.png"} <= names, identity, f"the package carries the three assets: {sorted(names)}")
    _require('inventory_image = "craft_proof_icon.png"' in init and 'type = "vertical_frames"' in init and '"craft_proof_block.png"' in init, identity,
             "init.lua uses the tile, the inventory image and the animated sheet")
    _require(played["modLoaded"] is True and played["window"] is False and played["realGameTouched"] is False, identity, f"Luanti reports the mod loaded headless: {played.get('excerpt', [])[:4]}")
    _require(any('Mod "craft_proof" loaded' in line for line in played["excerpt"]), identity, "the excerpt quotes the engine's Mod loaded line")
    return {"runId": run["runId"], "receipts": run["folder"], "seam": texture["seam"], "package": run["results"]["pack"]["path"],
            "excerpt": played["excerpt"][:4], "assets": {"texture": texture["png"], "icon": icon["png"], "sprite": sprite["sheet"]}}


def check_photo(root, base):
    from . import craft_apps as C
    from .ui_command_bus import UICommandBus
    identity = "craft.photocraft.image-studio-psd"
    clips = C.footage()
    if not clips:
        return None
    still = C._still(base, root)
    UICommandBus(Path(root)).put("image:requested", {"path": str(still), "id": "proof", "sha256": C._sha(still)})
    done = C.photo_layered_edit(Path(root) / "photo" / "edit.psd", root=root, title="Neyvia x PhotoCraft")
    psd = done["outputs"][0]
    _require(done["origin"].startswith("image-studio:") and [l["kind"] for l in psd["layers"]] == ["type", "adjustment", "pixel", "pixel"], identity,
             f"the Image Studio image comes back as a PSD with type, adjustment and two pixel layers ({psd['layers']})")
    _require(done["checks"]["sameLayers"], identity, "PhotoCraft re-opens the PSD with the same layer stack Neyvia reads")
    bus = UICommandBus(Path(root))
    current, history = bus.get("image:requested") or {}, bus.get("image:history") or {}
    _require((done["studio"] or {}).get("ok") and Path(current.get("path", "")).resolve() == Path(done["preview"]).resolve(), identity,
             f"the edit comes back to Image Studio as its current image ({current.get('path')})")
    _require((history.get("revisions") or [{}])[-1].get("operation") == "photocraft.layered_edit", identity, "Image Studio's history records the PhotoCraft edit (undo returns to the source)")
    if C.locate("lightcraft", root)[0]:
        from .craft_verbs import light_develop
        developed = light_develop(None, Path(root) / "photo" / "developed.jpg", root=root, look="warm")
        current = bus.get("image:requested") or {}
        _require(developed["origin"].startswith("image-studio:") and Path(current.get("path", "")).resolve() == Path(developed["path"]).resolve()
                 and bus.get("image:history")["revisions"][-1].get("operation") == "lightcraft.develop", identity,
                 "LightCraft develops Image Studio's current image (PhotoCraft's edit) and hands the develop back as the next revision")
    return {"psd": {k: psd[k] for k in ("path", "width", "height", "layers")}, "preview": done["outputs"][1]["path"], "studio": done["studio"],
            "revisions": [r.get("operation") for r in (bus.get("image:history") or {}).get("revisions", [])][-3:]}


# ---------------------------------------------------------------- one goal per app, judged by LAYA

GOAL_APPS = ("wordcraft", "deckcraft", "designcraft", "pdfcraft", "vectorcraft", "figcraft", "cadcraft", "gridcraft", "photocraft", "lightcraft",
             "effectcraft", "soundcraft", "filmcraft")
GOALS = {app: f"craft.{app}.goal-judged" for app in GOAL_APPS}
CONTRACTS = (*CONTRACTS, *GOALS.values())


def _bed(base):
    """A soft music bed for the mix (an A-minor pad made by ffmpeg, 8 s, stereo 48 kHz)."""
    import subprocess
    from .craft_apps import NO_WINDOW, media_tools
    target = base / "bed.wav"
    if not target.is_file():
        ffmpeg, _ = media_tools()
        chord = "+".join(f"0.18*sin(2*PI*{f}*t)" for f in (220.0, 261.63, 329.63))
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc={chord}|{chord}:s=48000:d=8", "-af", "afade=t=in:d=1,afade=t=out:st=7:d=1",
                        "-c:a", "pcm_s16le", str(target)], capture_output=True, timeout=120, creationflags=NO_WINDOW, check=True)
    return target


def _goal_jobs(base, root):
    """app -> (verb, args, judged result key, a brief the output must meet, a brief it must miss). Every input is real:
    the user's footage, a still from it handed over as Image Studio's current image, the WordCraft script narrated."""
    from . import craft_apps as C
    from .ui_command_bus import UICommandBus
    clips, still = C.footage(), C._still(base, root)
    UICommandBus(Path(root)).put("image:requested", {"path": str(still), "id": "proof-goals", "sha256": C._sha(still)})
    out = base / "goals"
    out.mkdir(exist_ok=True)
    script = [{"heading": "Launch script", "level": 1}, {"paragraph": "A short film about Neyvia and the Craft apps."},
              {"heading": "Scenes", "level": 2}, {"bullets": ["Open on the desktop", "The agent builds the deck", "Title card and cut"]},
              {"heading": "Timing", "level": 2}, {"table": [["Scene", "Seconds"], ["Open", "2"], ["Deck", "2"]]}]
    return {
        "wordcraft": ("compose", {"out": str(out / "script.docx"), "blocks": script, "author": "Neyvia"}, "path",
                      {"title": "Launch script", "headings": ["Scenes", "Timing"], "tables": 1, "contains": ["Craft apps"]}, {"title": "Release notes"}),
        "deckcraft": ("slides", {"out": str(out / "deck.pptx"), "slides": [{"title": "Neyvia x Craft", "body": "October 2026"},
                                                                          {"title": "What it does", "body": ["Writes the script", "Builds the slides", "Cuts the film"]},
                                                                          {"title": "Details", "layout": "section", "body": "How LAYA judges it"}]}, "path",
                      {"slides": 3, "titles": {"3": "Details"}, "layouts": {"1": "title"}}, {"titles": {"3": "Wrong title"}}),
        "designcraft": ("layout", {"out": str(out / "poster.pdf"), "headline": "Neyvia x Craft", "body": "Thirteen apps, one agent, judged by LAYA."}, "path",
                        {"pages": 1, "contains": ["Thirteen apps"]}, {"contains": ["Fourteen apps"]}),
        "pdfcraft": ("pack", {"inputs": [str(out / "script.pdf"), str(out / "poster.pdf")], "out": str(out / "pack.pdf"), "rotate": {"2": 90}, "watermark": "DRAFT",
                              "title": "Review pack"}, "path",
                     {"pages": 2, "rotations": {"2": 90}, "pageContains": {"1": "Page 1 of 2"}, "info": {"Title": "Review pack"}}, {"rotations": {"1": 90}}),
        "vectorcraft": ("draw", {"out": str(out / "logo.svg"), "shapes": [
            {"kind": "rect", "x": 16, "y": 16, "width": 480, "height": 480, "radius": 64, "fill": "#1f6f4a", "stroke": "none"},
            {"kind": "circle", "cx": 256, "cy": 180, "r": 100}, {"kind": "star", "cx": 256, "cy": 180, "radius1": 140, "radius2": 90, "points": 12},
            {"op": "unite", "of": [1, 2], "fill": "#ffd166", "stroke": "none"},
            {"kind": "path", "d": "M96 360 C160 330 352 330 416 360 L416 380 C352 350 160 350 96 380 Z", "fill": "#e76f51", "stroke": "none"}],
            "texts": [{"text": "NEYVIA", "x": 256, "y": 450, "size": 64, "color": "#ffffff"}]}, "path",
            {"minPaths": 3, "maxColours": 6, "contains": ["NEYVIA"]}, {"maxColours": 2}),
        "figcraft": ("components", {"out": str(out / "plans.figcraft"), "screen": {"title": "Choose a plan"}, "items": ["Starter", "Pro", "Team"]}, "path",
                     {"components": ["Button"], "instances": {"Button": 3}, "contains": ["Choose a plan"]}, {"instances": {"Button": 4}}),
        "cadcraft": ("part", {"out": str(out / "plate.dxf"), "width": 120, "height": 80, "fillet": 6, "title": "PLATE 120x80",
                              "holes": [{"x": 12, "y": 12, "d": 8}, {"x": 108, "y": 12, "d": 8}, {"x": 108, "y": 68, "d": 8}, {"x": 12, "y": 68, "d": 8},
                                        {"x": 60, "y": 40, "d": 25}]}, "path",
                     {"holes": 5, "holeDiameters": [8, 25], "size": [120, 80]}, {"size": [100, 80]}),
        "gridcraft": ("table", {"out": str(out / "sales.xlsx"), "sheet": "Sales", "rows": [["Region", "Q1", "Q2"], ["North", 1200, 1350.5], ["South", 980, 1100],
                                                                                       ["East", 1430.25, 1210]], "totals": ["sum"], "chart": {"title": "Sales by region"}}, "path",
                      {"cells": {"B5": 3610.25}, "sheets": ["Sales"], "charts": 1}, {"cells": {"B5": 3600}}),
        "photocraft": ("texture", {"out": str(out / "texture"), "name": "proof_block", "size": 64}, "path",
                       {"width": 64, "height": 64, "pow2": True}, {"width": 128}),
        "lightcraft": ("develop", {"input": str(still), "out": str(out / "warm.jpg"), "look": "warm"}, "path",
                       {"brighterThan": str(still), "warmerThan": str(still)}, {"warmerThan": str(out / "warm.jpg")}),
        "effectcraft": ("title", {"out": str(out / "title.mp4"), "text": "Neyvia x Craft", "seconds": 3}, "path", {"durationS": 3.0, "holds": True}, {"durationS": 5.0, "holds": True}),
        "soundcraft": ("master", {"out": str(out / "track.wav"), "script": str(out / "script.docx"), "bed": str(_bed(base)), "bedDb": -14, "length": 4.0, "lufs": -16}, "path",
                       {"lufs": -16, "truePeakMax": -1.0, "durationS": 4.0}, {"lufs": -23}),
        "filmcraft": ("cut", {"out": str(out / "cut.mp4"), "clips": [{"path": str(clips[0]), "in": 1, "out": 3}, {"path": str(clips[1]), "in": 1, "out": 3}],
                              "title": "Neyvia x Craft", "titleAt": 0, "titleSeconds": 1.6, "music": str(out / "track.wav")}, "path",
                      {"durationS": 4.0, "titleWindow": [0, 1.6], "cuts": [2.0], "hasAudio": True, "titleText": "Neyvia x Craft"}, {"cuts": [3.0]}),
    }


def check_goals(root, base, apps):
    """Each app makes a real thing through its mod action (the same call an agent or a Routine makes), and LAYA's
    judge (mod.<app>.judge) must find every goal of the brief true of the file; a brief the file does not meet must
    come back as goal false with the miss named, so a pass is never an exit code or an existence check."""
    from . import craft_apps as C
    needs = {"pdfcraft": {"wordcraft", "designcraft"}, "soundcraft": {"wordcraft"}, "filmcraft": {"soundcraft", "wordcraft"}}  # packs the script and poster; narrates the script; scores the cut
    apps = set(apps)
    for app in sorted(apps):
        apps |= needs.get(app, set())
    apps |= {dep for app in list(apps) for dep in needs.get(app, set())}
    jobs, cases = _goal_jobs(base, root), []
    for app in GOAL_APPS:
        if app not in apps:
            continue
        identity = GOALS[app]
        verb, args, key, brief, wrong = jobs[app]
        actions = C.mod_actions(app)
        made = actions[verb](args, root=root)
        target = made.get(key) or made["outputs"][0]["path"]
        judged = actions["judge"]({"file": target, "brief": brief}, root=root)
        _require(judged["goal"] is True, identity, f"LAYA finds the brief true of {Path(target).name}: misses {judged['goals']['misses']}, errors {judged['errors']}")
        missed = actions["judge"]({"file": target, "brief": wrong}, root=root)
        _require(missed["goal"] is False and missed["goals"]["misses"], identity, f"a brief the file does not meet ({wrong}) is a named miss, not a pass")
        cases.append({"id": identity, "contracts": [identity, "craft.output.observed"], "ok": True,
                      "observed": {"verb": f"mod.{app}.{verb}", "file": target, "brief": brief, "domain": judged["domain"],
                                   "metrics": judged["scene"].get("metrics"), "renders": judged.get("renders", [])[:3],
                                   "wrongBrief": wrong, "wrongMisses": missed["goals"]["misses"][:3]}})
    return cases


# ---------------------------------------------------------------- Neyvia around the Craft apps: Routine, parallel, chat

SUITE = ("craft.launch-film.routine", "craft.parallel.side-by-side", "craft.chat.outputs", "craft.nightshift.job", "craft.rsi.gap",
         "craft.gui.agent-desktop", "craft.artcraft.window",
         "craft.agent-turn.lessons")
CONTRACTS = (*CONTRACTS, *SUITE, "craft.texture.seam-vs-detail")


def check_seam(base):
    """LAYA's tile check on textures made here: a seamless detailed texture passes a tile brief with no maxSeam (its
    edges differ only as much as its own neighbouring pixels), a texture whose edges do not meet is held with the
    detail named, and an explicit maxSeam is still the limit."""
    import numpy as np
    from PIL import Image
    from .laya_craft import judge_file
    identity = "craft.texture.seam-vs-detail"
    rng = np.random.default_rng(7)
    folder = base / "seam"
    folder.mkdir(parents=True, exist_ok=True)
    soil = rng.integers(40, 150, (64, 64, 3), dtype=np.uint8)  # detailed like soil: big pixel-to-pixel steps, no edge
    ramp = np.clip(np.linspace(30, 220, 64)[None, :, None] + rng.integers(-6, 6, (64, 64, 3)), 0, 255).astype(np.uint8)
    paths = {}
    for name, pixels in (("soil", soil), ("ramp", ramp)):
        paths[name] = folder / f"{name}.png"
        Image.fromarray(pixels, "RGB").save(paths[name])
    brief = {"width": 64, "height": 64, "pow2": True, "tile": True}
    seamless = judge_file(paths["soil"], brief, render=False)
    detail = seamless["scene"]["nodes"][0]["measurements"]["tileDetail"]
    _require(seamless["goal"] is True and detail > 0.08, identity,
             f"a seamless detailed texture (detail {detail}) passes the tile brief: misses {seamless['goals']['misses']}")
    held = judge_file(paths["ramp"], brief, render=False)
    _require(held["goal"] is False and any("tiling seam" in m and "own detail" in m for m in held["goals"]["misses"]), identity,
             f"edges that do not meet are a named miss against the texture's detail: {held['goals']['misses']}")
    strict = judge_file(paths["soil"], {**brief, "maxSeam": 0.08}, render=False)
    _require(strict["goal"] is False and strict["goals"]["misses"] == [f"tiling seam {strict['scene']['nodes'][0]['measurements']['tileSeam']} is above 0.08"],
             identity, f"an explicit maxSeam stays the limit: {strict['goals']['misses']}")
    return {"detail": detail, "seamless": seamless["scene"]["nodes"][0]["measurements"]["tileSeam"], "held": held["goals"]["misses"], "strict": strict["goals"]["misses"]}


def check_launch_film(root, base):
    """The craft-launch-film Routine on the workflow engine: four apps, every step judged by LAYA, the film measured."""
    from . import craft_apps as C
    from . import neyvia_workflows as wf
    from .neyvia_workspace_tools import workspace_for
    identity = "craft.launch-film.routine"
    clips = C.footage()
    workflow = json.loads((Path(__file__).resolve().parents[2] / "config/workflows/craft-launch-film.json").read_text(encoding="utf-8"))
    problems = wf.validate_workflow(workflow)
    _require(not problems, identity, f"the Routine validates: {problems}")
    run = wf.call(workspace_for(root), "workflow.run", {"workflow": workflow, "inputs": {"footage": {"path": str(clips[0]), "in": 1.0, "out": 3.0}}, "wait": True})["run"]
    _require(run["status"] == "completed", identity, f"the Routine completes: {run.get('error')}")
    judged = {key: run["results"][key] for key in ("scriptJudged", "slidesJudged", "trackJudged", "filmJudged")}
    _require(all(row["goal"] is True for row in judged.values()), identity, f"LAYA finds every step's goals true: { {k: v['goals']['misses'] for k, v in judged.items()} }")
    film = judged["filmJudged"]["scene"]["nodes"][0]["attributes"]
    _require(film["cuts"] == [2.0, 4.0] and film["overlayFrames"] and film["overlayFrames"][0][0] in range(48, 53), identity,
             f"the film's cuts and title window are measured where the cut list says ({film})")
    _require(abs(run["results"]["track"]["lufs"] + 16) <= 0.5 and run["results"]["track"]["truePeakDbtp"] <= -1.0, identity, "the narration is mastered to -16 LUFS under -1 dBTP")
    return {"runId": run["runId"], "folder": run["folder"], "outputs": run.get("outputs"), "film": film, "sheet": run["results"]["frames"]["sheet"]}


def check_parallel(root, base):
    """A long FilmCraft cut started first must not block a DeckCraft deck started after it (mod dispatch lock)."""
    import threading
    import time
    from . import craft_apps as C
    from .module_plugins import dispatch
    from .neyvia_workspace_tools import workspace_for
    identity = "craft.parallel.side-by-side"
    service, clips, spans = workspace_for(root), C.footage(), {}

    def run(key, name, args):
        started = time.monotonic()
        result = dispatch(service, name, args)
        spans[key] = {"start": started, "end": time.monotonic(), "ok": result.get("ok"), "path": result.get("path")}

    film = threading.Thread(target=run, args=("film", "mod.filmcraft.cut", {"out": "parallel/cut.mp4", "title": "Film lane",
                                                                             "clips": [{"path": str(clips[0]), "in": 1, "out": 3}, {"path": str(clips[1]), "in": 1, "out": 3}]}))
    film.start()
    time.sleep(1.0)  # the film holds whatever it holds by now
    run("deck", "mod.deckcraft.slides", {"out": "parallel/deck.pptx", "slides": [{"title": "Deck lane", "layout": "title"}]})
    film.join()
    _require(spans["film"]["ok"] and spans["deck"]["ok"], identity, f"both lanes finish: {spans}")
    _require(spans["deck"]["end"] < spans["film"]["end"] - 2, identity,
             f"the deck finished while the film was still cutting (deck {spans['deck']['end'] - spans['film']['start']:.1f} s, film {spans['film']['end'] - spans['film']['start']:.1f} s)")
    return {lane: {"seconds": round(s["end"] - s["start"], 2), "startS": round(s["start"] - spans["film"]["start"], 2), "path": s["path"]} for lane, s in spans.items()}


def check_chat_outputs(root, base):
    """A verified Craft write in a chat publishes the file and its preview on that chat's Outputs card; none outside."""
    from types import SimpleNamespace
    from .cl.craft_effects import to_chat
    from .craft_verbs import sound_master
    from .neyvia_outputs import listing
    from .neyvia_workspace_tools import workspace_for
    identity = "craft.chat.outputs"
    made = sound_master(Path(root) / "chat" / "line.wav", root=root, script="Neyvia puts every Craft output on the chat's card.", lufs=-16)

    def everywhere():
        rows = listing(workspace_for(root), {})
        return len(rows.get("artifacts") or rows.get("items") or [])

    before = everywhere()
    to_chat(SimpleNamespace(gateway=SimpleNamespace(work_scope="", root=str(root))), "neyvia.mod.soundcraft.master", made)
    _require(everywhere() == before, identity, "outside a chat nothing is published")
    to_chat(SimpleNamespace(gateway=SimpleNamespace(work_scope="craft-proof-chat", root=str(root))), "neyvia.mod.soundcraft.master", made)
    rows = listing(workspace_for(root), {"sessionId": "craft-proof-chat"})
    rows = rows.get("artifacts") or rows.get("items") or []
    kinds = sorted((row["kind"], row["name"]) for row in rows)
    _require(kinds == [("file", "line.wav"), ("image", "line.preview.png")], identity, f"the track and its waveform are on the chat's Outputs card: {kinds}")
    _require(everywhere() == before + 2, identity, "the chat's two outputs are the only ones added")
    # The chat list names chats external:<app>:<device>:<id>: a Neyvia chat's card reads what its agent filed under <id>.
    listed = listing(workspace_for(root), {"sessionId": "external:neyvia:proof-device:craft-proof-chat"})
    _require(len(listed.get("artifacts") or []) == 2, identity, "a Neyvia chat's Outputs card finds them by the chat list's id")
    # A Claude Code chat calls through the owner's HTTP channel (work scope http-owner:...): the host names the chat.
    from .cl.craft_effects import CHAT
    token = CHAT.set("craft-proof-claude-chat")
    try:
        to_chat(SimpleNamespace(gateway=SimpleNamespace(work_scope="http-owner:proof", root=str(root))), "neyvia.mod.soundcraft.master", made)
    finally:
        CHAT.reset(token)
    claude = listing(workspace_for(root), {"sessionId": "external:claude-code:proof-device:craft-proof-claude-chat"})
    _require(len(claude.get("artifacts") or []) == 2 and not (listing(workspace_for(root), {"sessionId": "http-owner:proof"}).get("artifacts")), identity,
             "a Claude Code chat's Craft outputs land on that chat's card, not on the owner channel")
    return {"published": kinds, "preview": made["preview"]}


def check_agent_lessons(root, base):
    """What a real agent turn (Claude Code, 15 Oct) tripped on, held: image files given as clip paths are held stills whose
    cuts LAYA measures (a cut straight out of a still was missed), and a narrated master fades out although its length
    rounds a sample short of the clip end (SoundCraft refused the fade selection)."""
    import subprocess
    from . import craft_apps as C
    from . import laya_craft as L
    from .craft_verbs import film_cut, sound_master
    identity = "craft.agent-turn.lessons"
    folder = base / "lessons"
    folder.mkdir(parents=True, exist_ok=True)
    footage = C.footage()[0]
    ffmpeg, _ = C.media_tools()
    stills = []
    for name, at in (("opening.png", 0.5), ("closing.png", 3.5)):  # real frames of the footage, saved as pictures
        still = folder / name
        still.unlink(missing_ok=True)
        subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(at), "-i", str(footage), "-frames:v", "1", "-vf", "hflip,eq=brightness=0.15", str(still)],
                       capture_output=True, timeout=120, creationflags=C.NO_WINDOW)
        _require(still.is_file(), identity, f"a still made from the footage: {name}")
        stills.append(still)
    film = folder / "agent-cut.mp4"
    clips = [{"path": str(stills[0]), "in": 0, "out": 3}, {"path": str(footage), "in": 1.0, "out": 3.0}, {"path": str(stills[1]), "in": 0, "out": 2}]
    film_cut(film, root=root, clips=clips, title="Neyvia x Craft", title_at=3.0, title_seconds=2.0)
    cut = json.loads(film.with_name(film.stem + ".cut.json").read_text(encoding="utf-8"))
    _require([s["still"] for s in cut["shots"]] == [True, False, True], identity, f"image clip paths are held stills in the cut list: {[s['still'] for s in cut['shots']]}")
    judged = L.judge_file(str(film), {"cuts": [3.0, 5.0], "title": "Neyvia x Craft"})
    measured = judged["scene"]["nodes"][0]["attributes"]
    _require(judged["goal"] is True and measured["cuts"] == [3.0, 5.0], identity, f"LAYA measures the cut out of the still at 3 s and back into one at 5 s: {measured} {judged['goals']['misses']}")
    wrong = L.judge_file(str(film), {"cuts": [4.0, 5.0]})
    _require(wrong["goal"] is False, identity, "a planned cut the film does not have fails the judge")
    title_brief = {"titleText": "Neyvia x Craft"}
    _require(L.judge_file(str(film), title_brief)["goal"] is True, identity, "the original cut-list title passes")
    cut["title"]["text"] = "Wrong title"
    film.with_name(film.stem + ".cut.json").write_text(json.dumps(cut, indent=1), encoding="utf-8")
    stale = L.judge_file(str(film), title_brief)
    _require(stale["goal"] is False and stale["goals"]["misses"], identity,
             "changing only the cut list invalidates the judge cache instead of reusing a stale pass")
    cut["title"]["text"] = "Neyvia x Craft"
    film.with_name(film.stem + ".cut.json").write_text(json.dumps(cut, indent=1), encoding="utf-8")
    _require(L.judge_file(str(film), title_brief)["goal"] is True, identity, "restoring the cut-list title invalidates the stale failure")
    # A long title on a narrow frame (19 Oct: 32 characters at a fixed 96 px ran edge to edge) is sized to sit inside it.
    import numpy as np
    from PIL import Image
    long_film = folder / "long-title.mp4"
    film_cut(long_film, root=root, clips=[{"image": str(stills[1]), "seconds": 3.0}], title="Garden open day · Saturday at 10",
             title_at=1.0, title_seconds=1.5, width=640, height=360, fps=25)
    shots = []
    for at in (0.5, 1.8):  # before the title, and inside it
        shot = folder / f"long-title-{at}.png"
        shot.unlink(missing_ok=True)
        subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(at), "-i", str(long_film), "-frames:v", "1", str(shot)], capture_output=True, timeout=120,
                       creationflags=C.NO_WINDOW)
        _require(shot.is_file(), identity, f"a frame of the long-title cut at {at} s")
        shots.append(np.asarray(Image.open(shot).convert("L"), dtype=np.int16))
    changed = np.where((np.abs(shots[1] - shots[0]) > 40).any(axis=0))[0]
    _require(changed.size > 0 and changed.min() >= 0.03 * 640 and changed.max() <= 0.97 * 640, identity,
             f"a long title sits inside a 640 px frame with a margin: ink spans x {changed.min() if changed.size else None}-{changed.max() if changed.size else None}")
    # the agent's own line: its Windows speech runs 9.91333 s, which in seconds falls a sample short of the clip end at 48 kHz
    text = "Neyvia x Craft. Your own apps, one director. Write, present, score and cut, all checked by LAYA."
    track = sound_master(folder / "narration.wav", root=root, script=text, lufs=-16, ceiling=-1, fade_out=0.3)
    voice = C.probe_media(folder / "narration.voice.wav").get("durationS") or 0
    _require(voice > 0.5 and abs(track["lufs"] + 16) <= 0.5 and track["truePeakDbtp"] <= -1.0, identity,
             f"the narrated master fades out and holds -16 LUFS under -1 dBTP ({voice:.5f} s voice, {track['lufs']} LUFS, {track['truePeakDbtp']} dBTP)")
    # The preference the agent saved (cues app craft/soundcraft, task narration) is recalled from a situation told in words.
    from .memory_recall import matched_cues
    saved = {"cues": {"app": ["craft", "soundcraft"], "task": ["craft job", "narration"]}}
    told = matched_cues(saved, {"intent": "voice the narration in SoundCraft with my preferred narrator"})
    _require({row["cue"] for row in told} == {"soundcraft", "narration"} and not matched_cues(saved, {"intent": "SoundCraft", "app": "deckcraft", "task": "slides"}),
             identity, f"a Craft preference is recalled from the words of the job, and an explicit other app is not stretched to it: {told}")
    return {"film": str(film), "cuts": measured["cuts"], "overlayFrames": measured["overlayFrames"], "track": track["path"], "lufs": track["lufs"]}


def check_nightshift_job(root, base):
    """The launch-film Routine handed to Night Shift is a dormant task naming one exact run; Night Shift refuses the
    worker's 'done' until that run reads back completed, then verifies it (the worker's own call is made here)."""
    import re
    from . import neyvia_workflows as wf
    from .nightshift_evidence import check
    from .neyvia_workspace_tools import workspace_for
    from .proofs_workflows import _night_shift
    from . import craft_apps as C
    identity = "craft.nightshift.job"
    service = workspace_for(root)
    footage = {"path": str(C.footage()[0]), "in": 1.0, "out": 3.0}
    with _night_shift(service) as night:
        handed = wf.call(service, "workflow.nightshift", {"id": "craft-launch-film", "inputs": {"footage": footage}, "folder": str(root),
                                                          "title": "Craft: launch film overnight"})
        task = handed["task"]
        _require(handed["started"] is False and task["status"] == "waiting" and task["transport"] == "print", identity,
                 f"the Craft job waits on the board, headless: {task['status']} {task.get('transport')}")
        arguments = json.loads(re.search(r"these arguments: (\{.*\})", task["prompt"]).group(1))
        run_id = wf.hashlib.sha256(arguments["requestId"].encode()).hexdigest()[:32]
        report = {"type": "result", "text": f"Run {run_id} completed; every step passed its check."}
        try:
            check(night, task, report)
            raise ProofFailure(f"Contract {identity}: Night Shift accepted the job before its run existed")
        except ValueError:
            pass
        run = wf.call(service, "workflow.run", arguments)["run"]  # the worker's exact call
        _require(run["runId"] == run_id and run["status"] == "completed", identity, f"the named run completes: {run['status']} {run.get('error')}")
        accepted = check(night, task, report)
        _require(accepted["verified"] is True, identity, "Night Shift verifies the Craft job from the run itself")
    return {"taskId": task["id"], "runId": run_id, "film": run["outputs"].get("film"), "cuts": run["outputs"].get("cuts")}


def check_rsi_gap(root, base):
    """An engine refusal is a Craft gap: a suggestion (source craft) naming the refused command and the app's words,
    which the self-improvement loop's observe step lists as a weakness; an app crash or a good run adds none."""
    from . import craft_apps as C
    from . import rsi_loop
    from .neyvia_suggest import suggestions
    from .neyvia_workspace_tools import workspace_for
    from .proofs_workflows import _night_shift
    identity = "craft.rsi.gap"
    voice = base / "gap-voice.wav"
    from .craft_verbs import speak
    speak("A gap.", voice)
    steps = [{"id": "file.import_audio", "params": {"path": str(voice)}}, {"id": "mix.insert", "params": {"track": 2, "plugin": "maximizer", "params": {"lookahead": 5}}}]
    try:
        C.run_app("soundcraft", root=root, steps=steps, outputs=[str(Path(root) / "gap.wav")])
        raise ProofFailure(f"Contract {identity}: SoundCraft accepted a parameter its Maximizer does not have")
    except C.CraftError as exc:
        refusal = str(exc)
    C.run_app("soundcraft", root=root, steps=steps[:1], outputs=[str(Path(root) / "fine.wav")])
    rows = [r for r in suggestions(root, statuses=("open",), limit=50) if r.get("source") == "craft"]
    _require(len(rows) == 1 and rows[0]["title"] == "Craft gap: SoundCraft mix.insert" and "lookahead" in rows[0]["brief"], identity,
             f"one craft suggestion names the refused command and the app's words: {[(r['title'], r['brief'][:120]) for r in rows]}")
    with _night_shift(workspace_for(root)) as night:
        seen = rsi_loop.observe(night)
    weakness = next((w for w in seen["weaknesses"] if w.get("suggestionId") == rows[0]["id"]), None)
    _require(weakness is not None, identity, f"the self-improvement loop observes the gap: {[w['title'] for w in seen['weaknesses']]}")
    return {"suggestion": {k: rows[0][k] for k in ("id", "title", "brief")}, "weakness": {k: weakness[k] for k in ("id", "kind", "title")}, "refusal": refusal[-200:]}


def check_gui(root, base):
    """The agent's own deck opened in DeckCraft's window on the private agent desktop: LAYA reads slide 1 from the
    pixels, the agent clicks the second slide's thumbnail it read (background input, never Paul's cursor or focus) and
    LAYA reads "Slide 2 of 3"; the zero-disturbance guard sees nothing on the person's desktop."""
    from . import craft_apps as C
    identity = "craft.gui.agent-desktop"
    deck = C.mod_actions("deckcraft")["slides"]({"out": str(base / "gui" / "deck.pptx"), "pdf": False, "slides": [
        {"title": "Neyvia x Craft", "body": "October 2026", "layout": "title"}, {"title": "What it does", "body": ["Writes the script", "Cuts the film"]},
        {"title": "Judged by LAYA", "layout": "section"}]}, root=root)
    seen = C.mod_actions("deckcraft")["window"]({"file": deck["path"], "out": str(base / "gui"), "click": "What it does", "expect": "Slide 2 of 3"}, root=root)
    _require(seen["window"]["isolation"] == "agent-desktop" and seen["window"]["desktop"].split("\\")[-1].startswith("Neyvia-C11-"), identity,
             f"DeckCraft's window is on a private agent desktop: {seen['window']}")
    _require("Neyvia x Craft" in seen["read"] and "Slide 1 of 3" in seen["read"], identity, f"LAYA reads the deck's first slide in the window: {seen['read'][:40]}")
    _require(seen["expectSeen"] and seen["clicked"]["delivery"] == "background", identity,
             f"a background click on the thumbnail LAYA read moves DeckCraft to slide 2: {seen.get('readAfter', [])[:40]}")
    guard = seen["guard"]
    _require(guard["ok"] and not guard["violations"] and not guard["foregroundChanges"] and not guard["newVisibleWindows"]
             and not guard["injectedMouse"] and not guard["injectedKeyboard"], identity, f"nothing reached the person's desktop: {guard}")
    return {k: seen[k] for k in ("window", "openedS", "capture", "after", "clicked", "guard")}


def check_artcraft(root, base):
    """The person's own ArtCraft, linked from its unpacked or installed artcraft.exe (an installer is refused), opened
    read-only on the private agent desktop: LAYA reads its window, a click is refused, nothing reaches the person's screen."""
    from .craft_apps import CraftError
    from .craft_gui import artcraft_exe, artcraft_link, artcraft_status, window
    identity = "craft.artcraft.window"
    exe = artcraft_exe(root)[0]
    installer = base / "ArtCraft_0.41.0_x64-setup.exe"  # named like the real installer; linking must refuse it, never run it
    installer.write_bytes(b"MZ")
    try:
        artcraft_link(installer, root)
        raise ProofFailure(f"Contract {identity}: an ArtCraft installer was linked")
    except CraftError:
        pass
    linked = artcraft_link(exe.parent, root)
    _require(linked["version"] and artcraft_status(root)["exe"] == linked["exe"], identity, f"the own copy links with its version: {linked}")
    seen = window("artcraft", None, root=root, out=str(base / "artcraft"))
    _require(seen["window"]["isolation"] == "agent-desktop" and "ArtCraft" in seen["window"]["title"], identity, f"ArtCraft's window is on the agent desktop: {seen['window']}")
    _require(any("ArtCraft" in text for text in seen["read"]) and len(seen["read"]) >= 5, identity, f"LAYA reads ArtCraft's window: {seen['read'][:30]}")
    try:
        window("artcraft", None, root=root, click="Log in")
        raise ProofFailure(f"Contract {identity}: Neyvia clicked inside ArtCraft")
    except CraftError:
        pass
    guard = seen["guard"]
    _require(guard["ok"] and not guard["violations"] and not guard["foregroundChanges"] and not guard["newVisibleWindows"]
             and not guard["injectedMouse"] and not guard["injectedKeyboard"], identity, f"nothing reached the person's desktop: {guard}")
    return {"version": linked["version"], "window": seen["window"], "capture": seen["capture"], "read": seen["read"][:20], "guard": guard,
            "signedOut": any(t in " ".join(seen["read"]) for t in ("Sign up", "Log in", "Create your account"))}


def check_output(base):
    """A result counts only while every file it names is on disk with the same bytes."""
    from .craft_apps import observe
    identity, path = "craft.output.observed", Path(base) / "observed.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>', encoding="utf-8")
    result = {"ok": True, "outputs": [{**observe(path), "path": str(path)}]}
    check(identity, {}, result)
    refused = []
    for name, change in (("changed", lambda: path.write_text("<svg/>", encoding="utf-8")), ("gone", path.unlink)):
        change()
        try:
            check(identity, {}, result)
        except ProofFailure:
            refused.append(name)
    _require(refused == ["changed", "gone"], identity, f"a file changed or removed since is refused ({refused})")
    return {"refused": refused}


def self_check(scratch=None) -> dict:
    import tempfile
    from . import craft_apps as C
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-craft-")) / "craft").resolve()
    base.mkdir(parents=True, exist_ok=True)
    root = base / "state"
    root.mkdir(exist_ok=True)
    cases, skipped = [], []
    if wants("craft.install.own-copy"):
        cases.append({"id": "craft.install", "contracts": ["craft.install.own-copy"], "ok": True, "observed": check_install(root, base)})
    if wants(["craft.effects.grounded", "craft.output.observed"]):
        cases.append({"id": "craft.effects", "contracts": ["craft.effects.grounded"], "ok": True, "observed": check_effects(root, base)})
    if wants("craft.output.observed"):
        cases.append({"id": "craft.output", "contracts": ["craft.output.observed"], "ok": True, "observed": check_output(base)})
    if wants("craft.filmcraft.cut-title-export"):
        if not C.locate("filmcraft", root)[0]:
            skipped.append({"contract": "craft.filmcraft.cut-title-export", "reason": "FilmCraft is not linked (neyvia.mod.filmcraft.link)"})
        elif (observed := check_film(root, base)) is None:
            skipped.append({"contract": "craft.filmcraft.cut-title-export", "reason": "no real footage (NEYVIA_CRAFT_FOOTAGE)"})
        else:
            cases.append({"id": "craft.filmcraft", "contracts": ["craft.filmcraft.cut-title-export", "craft.output.observed"], "ok": True, "observed": observed})
    if wants("craft.photocraft.image-studio-psd"):
        if not C.locate("photocraft", root)[0]:
            skipped.append({"contract": "craft.photocraft.image-studio-psd", "reason": "PhotoCraft is not linked (neyvia.mod.photocraft.link)"})
        elif (observed := check_photo(root, base)) is None:
            skipped.append({"contract": "craft.photocraft.image-studio-psd", "reason": "no real image to edit"})
        else:
            cases.append({"id": "craft.photocraft", "contracts": ["craft.photocraft.image-studio-psd", "craft.output.observed"], "ok": True, "observed": observed})
    if wants("craft.mod-assets.luanti-loaded"):
        missing = [app for app in ("photocraft", "vectorcraft", "effectcraft") if not C.locate(app, root)[0]]
        if missing:
            skipped.append({"contract": "craft.mod-assets.luanti-loaded", "reason": "not linked: " + ", ".join(missing)})
        elif (observed := check_mod_assets(root, base)) is None:
            skipped.append({"contract": "craft.mod-assets.luanti-loaded", "reason": "no Luanti install (NEYVIA_REA_LUANTI) or no real image"})
        else:
            cases.append({"id": "craft.mod-assets", "contracts": ["craft.mod-assets.luanti-loaded", "craft.output.observed"], "ok": True, "observed": observed})
    for app, identity in ROUND_TRIPS.items():
        if not wants(identity):
            continue
        if not C.locate(app, root)[0]:
            skipped.append({"contract": identity, "reason": f"{app} is not linked (neyvia.mod.{app}.link)"})
            continue
        result = C.verify(app, root)
        if result.get("skipped"):
            skipped.append({"contract": identity, "reason": result["skipped"]})
            continue
        _require(result["passed"], identity, f"round trip checks {result['checks']}")
        cases.append({"id": identity, "contracts": [identity, "craft.output.observed"], "ok": True,
                      "observed": {"checks": result["checks"], "seconds": result["seconds"], "folder": result["folder"]}})
    for identity, needs, check_case in (("craft.launch-film.routine", ("wordcraft", "deckcraft", "soundcraft", "filmcraft"), check_launch_film),
                                        ("craft.parallel.side-by-side", ("deckcraft", "filmcraft"), check_parallel),
                                        ("craft.chat.outputs", ("soundcraft",), check_chat_outputs),
                                        ("craft.nightshift.job", ("wordcraft", "deckcraft", "soundcraft", "filmcraft"), check_nightshift_job),
                                        ("craft.rsi.gap", ("soundcraft",), check_rsi_gap),
                                        ("craft.gui.agent-desktop", ("deckcraft",), check_gui),
                                        ("craft.agent-turn.lessons", ("filmcraft", "soundcraft"), check_agent_lessons)):
        if not wants(identity):
            continue
        missing = [app for app in needs if not C.locate(app, root)[0]]
        if missing or not C.footage():
            skipped.append({"contract": identity, "reason": ("not linked: " + ", ".join(missing)) if missing else "no real footage (NEYVIA_CRAFT_FOOTAGE)"})
            continue
        cases.append({"id": identity, "contracts": [identity, "craft.output.observed"], "ok": True, "observed": check_case(root, base)})
    if wants("craft.texture.seam-vs-detail"):
        cases.append({"id": "craft.texture.seam", "contracts": ["craft.texture.seam-vs-detail"], "ok": True, "observed": check_seam(base)})
    if wants("craft.artcraft.window"):
        from .craft_gui import artcraft_exe
        if artcraft_exe(root)[0] is None:
            skipped.append({"contract": "craft.artcraft.window", "reason": "ArtCraft is not linked (neyvia.mod.craft.artcraft_link, or NEYVIA_ARTCRAFT_EXE)"})
        else:
            cases.append({"id": "craft.artcraft.window", "contracts": ["craft.artcraft.window", "craft.output.observed"], "ok": True, "observed": check_artcraft(root, base)})
    wanted = [app for app, identity in GOALS.items() if wants(identity)]
    unlinked = [app for app in wanted if not C.locate(app, root)[0]]
    skipped += [{"contract": GOALS[app], "reason": f"{app} is not linked (neyvia.mod.{app}.link)"} for app in unlinked]
    if wanted and not C.footage():
        skipped += [{"contract": GOALS[app], "reason": "no real footage for the still, the film and the title (NEYVIA_CRAFT_FOOTAGE)"} for app in wanted if app not in unlinked]
    elif wanted:
        cases += check_goals(root, base, {app for app in wanted if app not in unlinked})
    return {"ok": bool(cases), "cases": cases, "skipped": skipped, "contracts": sorted({c for case in cases for c in case["contracts"]})}


if __name__ == "__main__":
    print(json.dumps(self_check(os.environ.get("NEYVIA_PROOF_SCRATCH")), indent=1, default=str))
