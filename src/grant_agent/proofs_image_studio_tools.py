"""Exercise the Image Studio working tools on synthetic pixels: inpainting, hill climbing, asset sets, 3D, jobs.

The provider and the vision judge are replaced by deterministic local functions
(``neyvia_image_studio.PROVIDER_OVERRIDE`` / ``JUDGE_OVERRIDE`` / ``TEXT_OVERRIDE``)
so these cases prove the loop mechanics, the pixel guarantees and the receipts,
never remote generation quality. Blender runs for real, headless, on one small
silhouette, as the program or (without it) as the Python module ``bpy``; when
both are absent that case is reported blocked, not passed.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("image.studio.inpaint-protected", "image.hillclimb.ladder", "image.assets.manifest", "image.model3d.blender-asset", "image.studio.job-settled", "image.open.attachment-import",
             "image.history.locked-navigation", "image.studio.cancel-keeps-candidate", "image.hillclimb.budget-bounded",
             "image.assets.tileable-continuity", "image.checks.bound", "image.laya.check", "image.job-effects",
             "image.hillclimb.best-of", "image.hillclimb.unjudged-kept", "image.hillclimb.queue-budget", "image.hillclimb.finish",
             "image.gameart.toward-asset", "image.gameart.downscale-target", "image.cl.apostrophe", "image.procedures.options",
             "image.generate.project-approval", "image.generate.agent-request",
             "image.procedures.own-effects", "image.model3d.one-step")


class Witness:
    """Every observation is recorded under its contract; a failed one raises with the contract named."""

    def __init__(self):
        self.cases: list[dict] = []
        self.failures: list[str] = []

    def check(self, contract: str, condition: bool, detail: str, **observed) -> None:
        self.cases.append({"id": contract + ":" + detail[:60], "contracts": [contract], "ok": bool(condition), "detail": detail, **observed})
        if not condition:
            self.failures.append(f"Contract {contract}: {detail}")
            raise ValueError(f"Contract {contract}: {detail}")


def _service(root: Path):
    from .ui_command_bus import UICommandBus
    from .neyvia_workspace_tools import WorkspaceTools

    class FixtureService(SimpleNamespace):
        require_approval = WorkspaceTools.require_approval
        approve = WorkspaceTools.approve
        # require_approval and approve read the owner's store, raise the approval card and settle it through these.
        owner_bus = WorkspaceTools.owner_bus
        approval_notice = WorkspaceTools.approval_notice
        resolve_approval = WorkspaceTools.resolve_approval
        _approve = WorkspaceTools._approve

    bus = UICommandBus(root)
    if bus.root.resolve() != root.resolve():
        raise ValueError("the fixture bus must stay inside its owned root")
    return FixtureService(bus=bus, safe_path=WorkspaceTools.safe_path, image_lock=threading.RLock(), lock=threading.RLock(), image_generation=None, backend=None)


def _synthetic_provider(calls: list):
    from PIL import Image, ImageDraw

    def provider(prompt, size, out_path, input_image):
        calls.append({"prompt": prompt, "size": size, "input": str(input_image) if input_image else None})
        width, height = (int(v) for v in size.split("x"))
        seed = sum(map(ord, prompt)) % 200
        if "grid" in prompt:
            image = Image.new("RGBA", (width, height), (255, 0, 255, 255))
            draw = ImageDraw.Draw(image)
            for row in range(3):
                for column in range(3):
                    cx, cy = (column + 0.5) * width / 3, (row + 0.5) * height / 3
                    draw.ellipse((cx - width * 0.08, cy - height * 0.08, cx + width * 0.08, cy + height * 0.08), fill=(40 * row + 20, 60 * column + 20, 150, 255))
        elif "tileable" in prompt:
            image = Image.new("RGBA", (width, height), (240, 240, 230, 255))
            draw = ImageDraw.Draw(image)
            for x in range(0, width, 24):
                draw.line((x, 0, x + height, height), fill=(80, 140, 60, 255), width=5)
        else:
            # The "provider" answers at a different size than asked so the resize-to-region path is exercised.
            image = Image.new("RGBA", (width + 64, height + 32), (255, 0, 255, 255))
            draw = ImageDraw.Draw(image)
            draw.rectangle((16, 16, image.width - 16, image.height - 16), fill=(seed, 90, 220, 255))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(out_path, "PNG")
        return {"ok": True, "elapsedMs": 1, "threadId": "synthetic"}
    return provider


def _bound_checks(service, case_root: Path, witness: Witness) -> list[dict]:
    """Plan 37 B14: the manual's goal checks, LAYA's pixel check and the job effect family, each on real results.

    Every manual check must pass on the real result of its goal and fail on a result that misses it
    (manual_check_proof.require reads the check from image-studio.cl). The job effect adapter must accept the real
    call and refuse an older receipt, other arguments, changed output bytes and a stop that did not happen."""
    import hashlib
    from PIL import Image, ImageDraw
    from . import neyvia_image_studio as studio
    from .cl import image_job_effects as effects
    from .manual_check_proof import require
    from .neyvia_image_tools import call
    bound, laya, effect = CONTRACTS[10], CONTRACTS[11], CONTRACTS[12]
    proved: list[dict] = []

    def prove(contract, key, observed, **kwargs):
        try:
            proved.append(require("image-studio", "overview", key, observed, root=case_root, **kwargs))
        except (AssertionError, KeyError) as error:
            witness.check(contract, False, f"check {key}: {error}"[:220])

    folder = case_root / "b14"
    folder.mkdir()

    def picture(name, colour, square):
        path = folder / name
        with Image.new("RGBA", (120, 90), colour) as image:
            if square:
                ImageDraw.Draw(image).rectangle((20, 20, 70, 60), fill=square)
            image.save(path, "PNG")
        return path

    a, a_copy = picture("a.png", (30, 60, 90, 255), (200, 50, 50, 255)), picture("a-copy.png", (30, 60, 90, 255), (200, 50, 50, 255))
    b, blank = picture("b.png", (30, 60, 90, 255), (50, 200, 50, 255)), picture("blank.png", (255, 255, 255, 255), None)

    # --- resize, lineage, history ---
    call(service, "image.open", {"source": str(a)})
    before = call(service, "image.state", {})
    call(service, "image.resize", {"width": 60, "height": 45})
    resized = call(service, "image.state", {})
    prove(bound, "at-size", resized, inputs={"width": 60, "height": 45}, misses=[before], tool="neyvia.image.state")
    prove(bound, "derived-from", resized, results={"before": before}, misses=[before])
    history = call(service, "image.history", {})
    moved = call(service, "image.undo", {})
    back = call(service, "image.history", {})
    prove(bound, "at-index", back, inputs={"toIndex": history["index"] - 1}, misses=[history], tool="neyvia.image.history")
    prove(bound, "at-revision", back, inputs={"toIndex": history["index"] - 1}, results={"moved": moved},
          misses=[{**back, "revisions": list(reversed(back["revisions"]))}])
    call(service, "image.redo", {})

    # --- compare ---
    same, changed = call(service, "image.compare", {"reference": str(a), "candidate": str(a_copy)}), call(service, "image.compare", {"reference": str(a), "candidate": str(b)})
    prove(bound, "same-pixels", same, inputs={"reference": str(a), "candidate": str(a_copy)}, misses=[changed], tool="neyvia.image.compare")
    prove(bound, "pixels-changed", changed, inputs={"reference": str(a), "candidate": str(b)}, misses=[same])

    # --- export: the exported file has the current image's exact bytes and pixels ---
    call(service, "image.open", {"source": str(a)})
    current = call(service, "image.state", {})
    target = folder / "exports" / "a-export.png"
    approval = call(service, "image.export", {"path": str(target)})
    if approval.get("approvalId"):
        service.approve(approval["approvalId"])
    exported = call(service, "image.export", {"path": str(target)})
    witness.check(bound, exported.get("ok") is True and hashlib.sha256(target.read_bytes()).hexdigest() == exported["sha256"] == current["requested"]["sha256"],
                  "the approved export wrote the current image's exact bytes")
    prove(bound, "export-exact", current, results={"exported": exported}, misses=[resized])
    pixels = call(service, "image.compare", {"reference": current["requested"]["path"], "candidate": exported["path"]})
    prove(bound, "identical", pixels, results={"current": current, "exported": exported}, misses=[changed], tool="neyvia.image.compare",
          args={"reference": current["requested"]["path"], "candidate": exported["path"]})

    # --- jobs: done with a non-empty result, listed, in the library; the effect accepts only the real call ---
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=case_root))
    arguments = {"prompt": "make the red square blue", "wait": True}
    previous = effects.snapshot_for(protocol, "neyvia.image.edit", arguments)
    made = call(service, "image.edit", arguments)
    job = call(service, "image.job", {"id": made["id"]})
    failed = {**job, "job": {**job["job"], "status": "failed", "result": {}}}
    prove(bound, "job-done", job, results={"made": made}, misses=[failed, {"ok": True, "job": {**job["job"], "result": {}}}], tool="neyvia.image.job",
          args={"id": made["id"]})
    listed = call(service, "image.jobs", {"limit": 100})
    prove(bound, "job-in-list", listed, results={"made": made}, misses=[{**listed, "jobs": [row for row in listed["jobs"] if row["id"] != made["id"]]}])
    library = call(service, "image.library", {})
    prove(bound, "in-library", library, results={"made": made}, misses=[{**library, "images": [row for row in library["images"] if row.get("sha256") != made["result"]["asset"]["sha256"]]}])
    check = effects.checks_for(protocol, "neyvia.image.edit", arguments)[0]["check"]
    witness.check(effect, check(arguments, made, previous) is True, "the job effect accepts the real edit: a new receipt, its prompt, settled done with its files")
    witness.check(effect, check(arguments, made, {**previous, "jobs": previous["jobs"] + [made["id"]]}) is False, "an older receipt is not the requested job")
    witness.check(effect, check({**arguments, "prompt": "something else"}, made, previous) is False, "a receipt started with other arguments is refused")
    output = Path(made["result"]["asset"]["path"])
    kept = output.read_bytes()
    output.write_bytes(kept + b"\0")
    try:
        witness.check(effect, check(arguments, made, previous) is False, "a result whose file no longer has its recorded bytes is refused")
    finally:
        output.write_bytes(kept)

    # --- LAYA: passes on a job's real images, fails on blank pixels and on a brief the image misses ---
    looked = call(service, "image.check", {"job": made["id"]})
    witness.check(laya, looked["count"] == 1 and looked["images"][0]["sha256"] == made["result"]["asset"]["sha256"] and looked["judge"].startswith("LAYA"),
                  "LAYA looks at exactly the image the job made", count=looked["count"])
    flat = call(service, "image.check", {"path": str(blank)})
    witness.check(laya, flat["goal"] is False and bool(flat["images"][0]["misses"] or flat["images"][0]["errors"]),
                  "a blank image fails LAYA's pixel check", misses=flat["images"][0]["misses"], errors=flat["images"][0]["errors"])
    prove(laya, "laya-job", looked, results={"made": made}, misses=[flat, {**looked, "count": 0, "images": []}], tool="neyvia.image.check", args={"job": made["id"]})
    call(service, "image.resize", {"width": 64, "height": 48})
    sized = call(service, "image.check", {"width": 64, "height": 48})
    wrong = call(service, "image.check", {"width": 65, "height": 48})
    witness.check(laya, sized["goal"] is True and wrong["goal"] is False, "the requested size is part of LAYA's brief", wrongMisses=wrong["images"][0]["misses"])
    prove(laya, "laya-sized", sized, inputs={"width": 64, "height": 48}, misses=[wrong, flat])
    prove(laya, "laya-current", call(service, "image.check", {}), misses=[flat])
    try:
        call(service, "image.check", {"job": "img-edit-20000101-000000-000000"})
    except ValueError:
        witness.check(laya, True, "an unknown job is refused, never judged as empty")
    else:
        witness.check(laya, False, "LAYA judged a job that does not exist")

    # --- upscale effect: the old image is the parent and the size is exactly factor times ---
    upscale_args = {"factor": 2}
    previous = effects.snapshot_for(protocol, "neyvia.image.upscale", upscale_args)
    upscaled = call(service, "image.upscale", upscale_args)
    check = effects.checks_for(protocol, "neyvia.image.upscale", upscale_args)[0]["check"]
    witness.check(effect, check(upscale_args, upscaled, previous) is True and check({"factor": 4}, upscaled, previous) is False,
                  "the upscale effect accepts the real 2x result and refuses it as a 4x one")

    # --- a running job: started without waiting, stopped, then settled cancelled ---
    gate, real_provider = threading.Event(), studio.PROVIDER_OVERRIDE

    def held(**kwargs):
        gate.wait(20)
        return real_provider(**kwargs)
    studio.PROVIDER_OVERRIDE = held
    try:
        start_args = {"count": 1}
        previous = effects.snapshot_for(protocol, "neyvia.image.variations", start_args)
        started_job = call(service, "image.variations", start_args)
        check = effects.checks_for(protocol, "neyvia.image.variations", start_args)[0]["check"]
        witness.check(effect, check(start_args, started_job, previous) is True, "a job started without waiting is observed running under its new id")
        running = call(service, "image.job", {"id": started_job["jobId"]})
        stop_args = {"id": started_job["jobId"]}
        previous = effects.snapshot_for(protocol, "neyvia.image.job_cancel", stop_args)
        stopping = call(service, "image.job_cancel", stop_args)
        check = effects.checks_for(protocol, "neyvia.image.job_cancel", stop_args)[0]["check"]
        witness.check(effect, check(stop_args, stopping, previous) is True, "the stop is observed as the job's newest step while it finishes")
        recorded = call(service, "image.job", stop_args)
        prove(bound, "job-stopped", recorded, inputs=stop_args, misses=[running])
        prove(bound, "job-settled", {**recorded, "job": {**recorded["job"], "status": "cancelled"}}, inputs=stop_args, misses=[running])
    finally:
        gate.set()
        studio.PROVIDER_OVERRIDE = real_provider
    deadline = time.time() + 20
    while time.time() < deadline and call(service, "image.job", stop_args)["job"]["status"] == "running":
        time.sleep(0.1)
    settled = call(service, "image.job", stop_args)
    witness.check(effect, settled["job"]["status"] == "cancelled" and check(stop_args, stopping, previous) is True,
                  "the stopped job settles cancelled and the stop still checks", status=settled["job"]["status"])
    prove(bound, "job-settled", settled, inputs=stop_args, misses=[running])
    late = call(service, "image.job_cancel", stop_args)
    witness.check(effect, check(stop_args, late, effects.snapshot_for(protocol, "neyvia.image.job_cancel", stop_args)) is False,
                  "stopping a job that already settled is not observed as a stop")

    # --- readiness and the frontier generation receipt: the expressions on both answers ---
    prove(bound, "provider-ready", {"provider": {"ready": True}}, misses=[{"provider": {"ready": False}}])
    prove(bound, "blender-ready", {"blender": {"ready": True}}, misses=[{"blender": {"ready": False}}, {}])
    prove(bound, "generation-receipt", {"generation": {"r1": {"status": "running"}}}, inputs={"requestId": "r1"},
          misses=[{"generation": {"r1": {"status": "blocked"}}}, {"generation": {"r2": {"status": "running"}}}])
    witness.check(bound, len(proved) >= 20, "every bound Image Studio check passed on its goal and failed on its misses", checks=len(proved))
    return proved


def _harness_cases(service, case_root: Path, witness: Witness, calls: list) -> None:
    """The 22 Oct image A/B fixes: best-of draws, an unjudged draw kept, queue time off the budget, the game finish,
    and LAYA 2D's progress rule and downscale landing on the target."""
    from PIL import Image, ImageDraw
    from . import neyvia_image_studio as studio
    from .neyvia_image_tools import call
    judged = studio.JUDGE_OVERRIDE
    try:
        # best-of: the goal verbatim every draw; one targeted retry only because the judge named a fix, never twice
        verdicts = iter([{"score": 70, "fix": "the finger must sit inside the lid"}, {"score": 60, "fix": ""}, {"score": 75, "fix": ""}])
        studio.JUDGE_OVERRIDE = lambda goal, candidate, best, prompt, reference: {
            **next(verdicts), "verdict": "synthetic", "matches": [], "misses": ["detail"], "improvedPrompt": "REWRITTEN " + prompt, "betterThanBest": False}
        goal = "a sealed finger in a box"
        best_of = call(service, "image.hillclimb", {"goal": goal, "iterations": 3, "judge": "vision", "size": "128x96", "target": 95, "wait": True})
        ladder = best_of["result"]["ladder"]
        witness.check(CONTRACTS[13], best_of.get("status") == "done" and best_of["result"]["mode"] == "best-of",
                      "a climb with no mode runs best-of draws and settles done", error=best_of.get("error"))
        witness.check(CONTRACTS[13], [r["prompt"] for r in ladder] == [goal, goal + " Make sure of this: the finger must sit inside the lid", goal]
                      and [r["how"] for r in ladder] == ["draw", "fix", "draw"],
                      "every draw sends the goal verbatim; only the named fix adds one targeted retry, and the judge's rewritten prompt is never used",
                      prompts=[r["prompt"] for r in ladder])
        witness.check(CONTRACTS[13], best_of["result"]["best"]["step"] == 3 and best_of["result"]["best"]["score"] == 75 and [r["kept"] for r in ladder] == [True, False, True],
                      "the best draw wins and a worse retry never replaces it", kept=[r["kept"] for r in ladder])

        # a draw the judge could not score is still the job's image: done, unjudged, published
        def failing_judge(**kwargs):
            raise RuntimeError("judge offline")
        studio.JUDGE_OVERRIDE = failing_judge
        unjudged = call(service, "image.hillclimb", {"goal": "a talisman seal", "iterations": 1, "size": "96x96", "wait": True})
        best = (unjudged.get("result") or {}).get("best") or {}
        witness.check(CONTRACTS[14], unjudged.get("status") == "done" and unjudged["result"]["unjudged"] is True and best.get("score") is None
                      and Path(best.get("path", "")).is_file() and service.bus.get("image:requested")["sha256"] == best.get("sha256"),
                      "a climb whose judge failed reports done with the produced image (unjudged), never failed or no image", status=unjudged.get("status"), error=unjudged.get("error"))

        # a wait in the provider queue does not spend the job budget: a 30 s budget still runs both steps after a 40 s queue wait
        provider = studio.PROVIDER_OVERRIDE

        real_time = __import__("time")
        clock = {"skew": 0.0}

        class _Clock:
            """The studio's clock moved on by each provider call's queue wait, as a real 40 s wait would move it."""
            def __getattr__(self, name):
                return getattr(real_time, name)

            def time(self):
                return real_time.time() + clock["skew"]

        def queued_provider(**kwargs):
            clock["skew"] += 40.0
            return {**provider(**kwargs), "queuedSeconds": 40.0}
        scores = iter([50, 60])
        studio.JUDGE_OVERRIDE = lambda **kwargs: {"score": next(scores), "verdict": "synthetic", "matches": [], "misses": [], "improvedPrompt": "", "fix": "", "betterThanBest": False}
        studio.PROVIDER_OVERRIDE = queued_provider
        studio.time = _Clock()
        try:
            waited = call(service, "image.hillclimb", {"goal": "a lantern", "iterations": 2, "size": "96x96", "budgetSeconds": 30, "target": 99, "wait": True})
        finally:
            studio.time = real_time
            studio.PROVIDER_OVERRIDE = provider
        steps = [r for r in waited["result"]["ladder"] if r.get("score") is not None]
        witness.check(CONTRACTS[15], waited.get("status") == "done" and len(steps) == 2 and waited["result"]["stoppedBy"] == "iterations",
                      "80 s of provider queue waits inside a 30 s budget still run and judge both steps", steps=len(steps), stoppedBy=waited["result"]["stoppedBy"])

        # the game finish: the draw asks for a flat key colour and LAYA 2D cuts the best to a 24 px pixel icon, published
        scores = iter([80])
        studio.JUDGE_OVERRIDE = lambda **kwargs: {"score": next(scores), "verdict": "synthetic", "matches": [], "misses": [], "improvedPrompt": "", "fix": "", "betterThanBest": False}
        before = len(calls)
        icon = call(service, "image.hillclimb", {"goal": "a red staff icon, on a flat plain dark-grey background", "iterations": 1, "size": "256x256",
                                                 "finish": "pixel", "finishSize": 24, "wait": True})
        finished = (icon.get("result") or {}).get("finished") or {}
        sent = calls[before]["prompt"] if len(calls) > before else ""
        witness.check(CONTRACTS[16], "solid flat pure magenta background (#FF00FF)" in sent, "a finished climb asks the provider for a flat key-colour background", prompt=sent[-200:])
        witness.check(CONTRACTS[16], "dark-grey" not in sent and sent.startswith("a red staff icon"),
                      "the goal's own background clause gives way to the key colour (asked for both, the provider drew the goal's grey)", prompt=sent[:120])
        size, corner = (0, 0), 255
        if finished.get("path") and Path(finished["path"]).is_file():
            with Image.open(finished["path"]) as made:
                size, corner = made.size, made.convert("RGBA").getpixel((0, 0))[3]
        witness.check(CONTRACTS[16], icon.get("status") == "done" and finished.get("ok") is True and max(size) <= 26 and corner == 0
                      and service.bus.get("image:requested")["sha256"] == finished.get("sha256") and studio._job_images(icon) == [finished.get("path")],
                      "finish pixel at 24 px turns the best draw into a transparent icon at the target size, the current revision and the job's checked image",
                      size=list(size), end=finished.get("end"), error=finished.get("error"))
    finally:
        studio.JUDGE_OVERRIDE = judged

    # LAYA 2D: a bundle that clears errors for warnings, or clears the opaque background with the shape held, is progress
    from .scene_core.game_art import toward_asset
    err = lambda p, **e: {"predicate": p, "node": "image", "severity": "error", "evidence": e}
    warn = lambda p: {"predicate": p, "node": "image", "severity": "warning", "evidence": {}}
    v = lambda *f: {"findings": list(f)}
    witness.check(CONTRACTS[17], toward_asset(v(err("pixel-over-target-size"), warn("pixel-soft-alpha")),
                                              v(warn("pixel-soft-alpha"), warn("pixel-outline-gaps-above-15pct"))) is not None,
                  "a 24 px downscale that leaves outline gaps (warnings) counts as progress")
    witness.check(CONTRACTS[17], toward_asset(v(err("cutout-opaque-background"), err("cutout-silhouette-below-90pct", **{"measurements.silhouetteIoU": .3})),
                                              v(warn("cutout-halo-above-1pct"), warn("cutout-pinholes"))) is not None,
                  "a key that clears both errors but leaves a halo and pinholes (warnings) counts as progress")
    witness.check(CONTRACTS[17], toward_asset(v(err("cutout-opaque-background")), v(err("cutout-silhouette-below-90pct", **{"measurements.silhouetteIoU": .86}))) is not None,
                  "clearing the opaque background counts even when a silhouette error appears, while the shape holds 0.86")
    witness.check(CONTRACTS[17], toward_asset(v(err("cutout-opaque-background")), v(err("cutout-silhouette-below-90pct", **{"measurements.silhouetteIoU": .5}))) is None
                  and toward_asset(v(err("pixel-over-target-size")), v(err("pixel-lost-colour-above-6pct"))) is None
                  and toward_asset(v(warn("pixel-palette-over-target")), v(warn("pixel-strays-above-1pct"))) is None,
                  "a swap that eats half the shape, trades an error for another error, or only trades warnings is not progress")

    # LAYA 2D: the real ladder keeps a 24 px downscale of a painted icon and lands the subject on the target
    import subprocess
    import sys
    icon_in = case_root / "painted-icon.png"
    import random
    rng = random.Random(20261022)
    with Image.new("RGBA", (420, 400), (0, 0, 0, 0)) as art:
        # a painted blob (a potion-like icon): smooth shading plus seeded noise, nothing periodic a grid finder could take for fake pixels
        draw = ImageDraw.Draw(art)
        draw.ellipse((60, 90, 360, 380), fill=(170, 40, 50, 255))
        draw.polygon([(170, 20), (250, 20), (240, 110), (180, 110)], fill=(120, 90, 60, 255))
        pixels = art.load()
        for y in range(400):
            for x in range(420):
                r, g, b, a = pixels[x, y]
                if a:
                    shade = int(40 * (x - 210) / 210) + rng.randint(-18, 18)
                    pixels[x, y] = (max(0, min(255, r - shade)), max(0, min(255, g - shade // 2)), max(0, min(255, b + rng.randint(-10, 10))), 255)
        art.save(icon_in, "PNG")
    out = case_root / "icon-24"
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run([sys.executable, "-m", "grant_agent.scene_core.game_art", "pixel", "--image", str(icon_in), "--out", str(out), "--name", "icon", "--size", "24"],
                          cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          timeout=600, env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **flags)
    receipt = json.loads((out / "receipt.json").read_text(encoding="utf-8")) if (out / "receipt.json").is_file() else {}
    with Image.open(out / "icon.png") as made:
        box = made.convert("RGBA").getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
    long_side = max(box[2] - box[0], box[3] - box[1]) if box else 0
    witness.check(CONTRACTS[18], done.returncode == 0 and 20 <= long_side <= 24 and not any(f.startswith("pixel-over-target-size") for f in receipt.get("end", {}).get("findings", [])),
                  "a painted 400 px icon cleaned at size 24 ends with its subject at 24 px or under and no over-size finding (the downscale is kept)",
                  longSide=long_side, end=receipt.get("end", {}).get("findings"), stderr=(done.stderr or "")[-300:])


def _cl_and_approval_cases(service, case_root: Path, witness: Witness) -> None:
    """Prompts with apostrophes and the procedures' size/style/target/finish options through a real CL host (read-only
    gateway, so every call stops at the owner's approval), and the once-per-project generation approval."""
    from .cl.parser import parse_action
    from .cl.protocol import Protocol
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_image_approval import preflight
    escaped = "\\'"   # the Python-style escape agents write: backslash, apostrophe
    forms = {"'Sukuna's finger'": "Sukuna's finger", '"Sukuna' + escaped + 's finger"': "Sukuna's finger", "\"Sukuna's finger\"": "Sukuna's finger",
             "'Sukuna" + escaped + "s finger'": "Sukuna's finger", "'it'": "it"}
    parsed = {}
    for form, expected in forms.items():
        try:
            parsed[form] = parse_action(f"image.state(goal:{form} n:2) -- a gloss").arguments.get("goal")
        except Exception as exc:  # noqa: BLE001 - recorded as the observed value
            parsed[form] = "error: " + str(exc)
    witness.check(CONTRACTS[19], all(parsed[form] == expected for form, expected in forms.items()),
                  "an apostrophe inside a word, a JSON string or a Python-style \\' escape stays part of the prompt", parsed=parsed)
    cl_root = case_root / "cl-host"
    cl_root.mkdir(parents=True, exist_ok=True)
    protocol = Protocol(NeyviaToolGateway(cl_root, allow_mutations=False, permission_mode="read-only"), lazy_manuals=True)

    def bound(line):
        answer = protocol.run(line, action_id="image-proof-" + uuid.uuid4().hex)
        rows = [row for row in answer.get("results", []) if row.get("name") == "image.hillclimb"]
        return answer.get("status"), (rows[0].get("arguments") if rows else None), answer.get("text", "")[-300:]
    status, args, text = bound("run image-studio.make-game-art(goal:'Sukuna's finger in a sealed box' finish:\"pixel\" finishSize:24)")
    witness.check(CONTRACTS[19], status == "ask" and (args or {}).get("goal") == "Sukuna's finger in a sealed box",
                  "a real CL run with an apostrophe in a single-quoted prompt reaches the hill climb with the prompt intact", status=status, args=args, text=text)
    status, args, text = bound("run image-studio.improve-toward-goal(goal:\"Yuji's fist\" iterations:2 judge:\"vision\" target:80 size:\"512x512\" "
                               "styleReference:\"yuji.png\" finish:\"cutout\" finishSize:256)")
    witness.check(CONTRACTS[20], status == "ask" and args is not None and args.get("target") == 80 and args.get("size") == "512x512"
                  and args.get("styleReference") == "yuji.png" and args.get("finish") == "cutout" and args.get("finishSize") == 256,
                  "improve-toward-goal passes size, style reference, a numeric target and the finish to the hill climb", args=args, text=text)
    status, args, text = bound("run image-studio.improve-toward-goal(goal:\"a lantern\" iterations:1 judge:\"vision\")")
    witness.check(CONTRACTS[20], status == "ask" and args is not None and args.get("mode") == "best-of" and args.get("finish") == "none"
                  and args.get("target") == 92 and args.get("size") == "1024x1024",
                  "left out, the options default to best-of draws, no finish, target 92 and 1024x1024", args=args, text=text)
    status, args, text = bound("run image-studio.make-game-art(goal:\"a red staff icon\" finish:\"pixel\" finishSize:24 styleReference:\"yuji.png\")")
    witness.check(CONTRACTS[20], status == "ask" and args is not None and args.get("finish") == "pixel" and args.get("finishSize") == 24
                  and args.get("styleReference") == "yuji.png" and args.get("iterations") == 3 and args.get("judge") == "vision",
                  "make-game-art carries the mod's 24 px pixel icon spec and the style reference to the hill climb", args=args, text=text)

    icon = cl_root / "icon.png"
    from PIL import Image
    Image.new("RGBA", (64, 64), (200, 40, 30, 255)).save(icon)
    answer = protocol.run(f"run game-art.pixel-sprite(image:{json.dumps(icon.as_posix())} out:\"icon24\" size:24)", action_id="image-proof-" + uuid.uuid4().hex)
    made = [row.get("arguments") for row in answer.get("results", []) if row.get("name") == "gameart.pixel_art"]
    witness.check(CONTRACTS[20], answer.get("status") == "ask" and bool(made) and made[0].get("size") == 24 and made[0].get("colours") == 0,
                  "game-art.pixel-sprite passes the 24 px icon size to LAYA's pixel maker (colours 0 keeps its default)", args=made, text=answer.get("text", "")[-300:])

    # 3D in one step (7 Dec: four game chats got cl_goal_required with no recipe, the procedure they then ran waited on
    # Blender past the client timeout, and every helper hand-built meshes): the refusal's recipe is admitted by this
    # real host with the caller's arguments, image.model3d as a wait=false job and forge.model3d with a fixed out.
    from .neyvia_cl import RUN_RECIPE, model3d_recipe, mutation_recovery, procedure_recipe
    image_args = {"name": "Yuji's crate", "description": "oak crate 1.2 m, six planks", "style": "lowpoly", "wait": True}
    forge_args = {"prompt": "a kettle helm", "name": "kettle helm", "out": str(cl_root / "helm")}
    recipes = {name: mutation_recovery(name, args, protocol) for name, args in
               (("neyvia.image.model3d", image_args), ("neyvia.forge.model3d", forge_args))}
    admitted = {}
    for name, recovery in recipes.items():
        answer = protocol.run(recovery["recovery"]["arguments"]["lines"], action_id="image-proof-" + uuid.uuid4().hex)
        rows = [row for row in answer.get("results", []) if row.get("name") == name.removeprefix("neyvia.")]
        admitted[name] = (answer.get("status"), rows[0].get("arguments") if rows else None)
    witness.check(CONTRACTS[24], RUN_RECIPE == {"neyvia.image.model3d", "neyvia.forge.model3d"}
                  and admitted["neyvia.image.model3d"] == ("ask", {**image_args, "wait": False})
                  and admitted["neyvia.forge.model3d"][0] == "ask"
                  and (admitted["neyvia.forge.model3d"][1] or {}).get("out") == str((cl_root / "helm").resolve())
                  and all(recovery.get("next") for recovery in recipes.values()),
                  "both 3D recipes reach the owner's approval through a real CL host with the caller's arguments "
                  "(image.model3d as a wait=false job), not a refusal or a frontier", admitted=admitted)
    filled = procedure_recipe("neyvia.image.edit", {"prompt": "make it blue"})
    unfit = procedure_recipe("neyvia.image.edit", {"prompt": "make it blue", "size": "17x17", "unknown": 1})
    witness.check(CONTRACTS[24], (filled or {}).get("recovery", {}).get("arguments", {}).get("lines") == 'run image-studio.edit-image(prompt="make it blue")\ndone()'
                  and unfit is None and "out" in model3d_recipe("neyvia.forge.model3d", {"prompt": "a mug"}, cl_root)["recovery"]["arguments"]["lines"],
                  "a refused tool with a manual procedure gets that procedure with the caller's arguments filled in; "
                  "arguments no procedure takes give no recipe; forge gets a fixed out folder", filled=filled, unfit=unfit)
    from . import neyvia_forge
    saved_wait, saved_build = neyvia_forge.MODEL3D_WAIT_SECONDS, neyvia_forge._model3d_build
    release = threading.Event()
    neyvia_forge.MODEL3D_WAIT_SECONDS = 0.5
    neyvia_forge._model3d_build = lambda args, out, held="": (release.wait(30), {"ok": True, "out": str(out), "route": "program"})[1]
    try:
        slow_out = cl_root / "slow-helm"
        started = time.perf_counter()
        early = neyvia_forge.model3d({"prompt": "a kettle helm", "out": str(slow_out)})
        answered = time.perf_counter() - started
        running = json.loads((slow_out / "job.json").read_text(encoding="utf-8"))
        twice = neyvia_forge.model3d({"prompt": "a kettle helm", "out": str(slow_out)})
        release.set()
        neyvia_forge._BUILDS[str(slow_out.resolve())].join(10)
        settled = json.loads((slow_out / "job.json").read_text(encoding="utf-8"))
    finally:
        release.set()
        neyvia_forge.MODEL3D_WAIT_SECONDS, neyvia_forge._model3d_build = saved_wait, saved_build
    witness.check(CONTRACTS[24], early.get("ok") is True and answered < 5 and early.get("out") == str(slow_out.resolve())
                  and running.get("status") == "running" and twice.get("ok") is False and settled.get("status") == "done",
                  "a forge build past its wait answers at once with out, job.json goes running to done, and a second build "
                  "in the same out folder is refused while the first runs", answered=round(answered, 2), early=early, settled=settled.get("status"))

    # an agent's generate request: grounded in CL (observed through its image:generation receipt), its plain-text
    # prompt is the subject, and an empty brief is refused before any approval or provider call
    from .neyvia_ecosystem import build_image_generation_prompt
    from .neyvia_image_tools import call as image_call
    described = protocol.describe(level=2, name="neyvia.image.generate")
    status, _, text = bound("\n".join(['G: image.state()["generation"]["proof-gen"]["status"] == "running"',
                                       """image.generate(requestId:"proof-gen", request:{"prompt":"Sukuna's finger", "size":"1024x1024"})""",
                                       'done("started")']))
    witness.check(CONTRACTS[22], "no grounded observer" not in described and status == "ask",
                  "image.generate is grounded in CL: a call with a goal reaches the owner's approval instead of a refusal", status=status, text=text)
    brief = build_image_generation_prompt({"prompt": "Sukuna's finger in a talisman box", "size": "1024x1024"})["prompt"]
    try:
        empty = image_call(service, "image.generate", {"requestId": "proof-empty", "request": {"prompt": "", "size": "64x64"}})
    except ValueError as exc:
        empty = {"ok": False, "error": str(exc)}
    asked = [key for key in (service.bus.get("image:generation", {}) or {})]
    witness.check(CONTRACTS[22], "Sukuna's finger in a talisman box" in brief and empty.get("ok") is False and "Say what to draw" in str(empty.get("error"))
                  and "proof-empty" not in asked,
                  "a plain-text prompt becomes the subject of the provider brief; an empty one is refused before approval or a receipt", empty=empty)

    # project approval: offered beside the exact request; once granted, every later request in that project passes
    other = case_root / "other-project"
    other.mkdir(exist_ok=True)
    first = preflight(service, "image.generate", {"requestId": "proof-1", "request": {"prompt": "a lantern", "size": "64x64"}})
    witness.check(CONTRACTS[21], (first or {}).get("status") == "approval_required" and bool((first or {}).get("projectApprovalId"))
                  and first["projectApprovalId"] != first.get("approvalId"),
                  "an unapproved generation asks for the exact request and offers a separate project approval", refusal=first)
    again = preflight(service, "image.generate", {"requestId": "proof-2", "request": {"prompt": "a different lantern", "size": "64x64"}})
    witness.check(CONTRACTS[21], (again or {}).get("projectApprovalId") == first["projectApprovalId"],
                  "the project approval is offered once and the same id comes back with every later request", refusal=again)
    service.approve(first["projectApprovalId"])
    passed = [preflight(service, "image.generate", {"requestId": f"proof-{n}", "request": {"prompt": f"lantern {n}", "size": "64x64"}}) for n in (3, 4)]
    elsewhere = preflight(service, "image.generate", {"requestId": "proof-5", "request": {"prompt": "a lantern", "size": "64x64", "project": str(other)}})
    witness.check(CONTRACTS[21], passed == [None, None] and (elsewhere or {}).get("status") == "approval_required",
                  "after the owner approves the project once, new requests there need no approval; another project still asks", passed=passed, elsewhere=elsewhere)

    # a procedure's G judges its own steps' effects: what earlier calls left in a reused interpreter (a stopped job's
    # pending action, an older job's binding) no longer refuses it, while done() still judges everything
    host = protocol.host
    host.pending_actions["earlier-call"] = {"name": "neyvia.image.hillclimb"}
    host.effect_bindings["image-job:earlier"] = {"name": "neyvia.image.hillclimb", "args": {"goal": "a lantern", "wait": True},
                                                 "value": {"id": "img-gone", "status": "done"}, "before": {"jobs": []},
                                                 "subjectKey": "image-job:earlier", "action": "earlier-call"}
    try:
        own, everything = host.evaluate_effects("proof-procedure:step:"), host.evaluate_effects()
    finally:
        host.pending_actions.pop("earlier-call", None)
        host.effect_bindings.pop("image-job:earlier", None)
    witness.check(CONTRACTS[23], own == [] and len(everything) >= 2 and not any(row["passed"] for row in everything[-2:]),
                  "a procedure's effects are its own steps'; the earlier pending action and failing binding still block done()",
                  own=own, everything=[{k: row.get(k) for k in ("name", "passed", "reason")} for row in everything])


def _blender_routes(service, case_root: Path, witness: Witness, silhouette: Path) -> None:
    """Blender as the program or, without it, as the Python module: which route is chosen and named, what the child
    process hands the script, and one real build on the module route (stated as not exercised where bpy is absent)."""
    import importlib.util
    import subprocess
    import sys
    from PIL import Image
    from . import blender_module_runner as runner
    from . import neyvia_image_studio as studio
    from .neyvia_image_tools import call
    contract = CONTRACTS[3]
    real_exe, real_find = studio.blender_exe, importlib.util.find_spec
    try:
        studio.blender_exe = lambda: None
        importlib.util.find_spec = lambda name, *rest, **more: object() if name == "bpy" else real_find(name, *rest, **more)
        by_module, ready_module = studio.blender_route(), call(service, "image.readiness", {})["blender"]
        studio.blender_exe = lambda: "C:/fixture/blender.exe"
        by_program, ready_program = studio.blender_route(), call(service, "image.readiness", {})["blender"]
        studio.blender_exe = lambda: None
        importlib.util.find_spec = lambda name, *rest, **more: None if name == "bpy" else real_find(name, *rest, **more)
        neither, ready_neither = studio.blender_route(), call(service, "image.readiness", {})["blender"]
        try:
            call(service, "image.model3d", {"name": "nothing", "description": "a crate", "wait": True})
            refused = ""
        except ValueError as error:
            refused = str(error)
    finally:
        studio.blender_exe, importlib.util.find_spec = real_exe, real_find
    witness.check(contract, by_module == {"route": "module", "label": "Blender Python module", "path": sys.executable}
                  and (ready_module["ready"], ready_module["route"], ready_module["label"], ready_module["message"]) == (True, "module", "Blender Python module", ""),
                  "without the Blender program, an importable bpy makes the Python module the route and readiness says so", route=by_module)
    witness.check(contract, by_program == {"route": "program", "label": "Blender program", "path": "C:/fixture/blender.exe"}
                  and (ready_program["ready"], ready_program["route"], ready_program["label"]) == (True, "program", "Blender program"),
                  "the Blender program is preferred over the module when both exist", route=by_program)
    witness.check(contract, neither is None and ready_neither["ready"] is False and ready_neither["route"] == "" and "pip install bpy" in ready_neither["message"]
                  and "NEYVIA_BLENDER_EXE" in refused and "pip install bpy" in refused,
                  "with neither, readiness is not ready and a build is refused before any job, naming both ways to add Blender", refused=refused)
    witness.check(contract, "bpy" not in sys.modules, "looking for the module does not import bpy into this process")
    witness.check(contract, runner.split_command(["build.py", "--", "program.json", "--", "out dir"]) == ("build.py", ["program.json", "--", "out dir"])
                  and runner.blender_argv("build.py", ["program.json", "out dir"]) == ["blender", "-b", "--factory-startup", "-noaudio", "--python", "build.py", "--", "program.json", "out dir"],
                  "the runner gives a script the argument list it has under blender --python: its own arguments follow the first --")
    if studio.blender_module() is None:
        reason = "bpy is not installed in this Python (pip install bpy); the Blender Python module was not started"
        for case in ("module-child", "module-build"):
            witness.cases.append({"id": contract + ":" + case, "contracts": [contract], "ok": None, "skipped": True, "detail": "not exercised: " + reason})
        return
    # --- the child process: the script runs as __main__ with Blender ready and reads its arguments after "--" ---
    probe, seen = case_root / "argv_probe.py", case_root / "argv seen.json"
    probe.write_text("import json, sys\nfrom pathlib import Path\nimport bpy\nrest = sys.argv[sys.argv.index('--') + 1:]\n"
                     "Path(rest[0]).write_text(json.dumps({'argv': sys.argv, 'rest': rest, 'name': __name__, 'file': __file__, 'path': sys.path,\n"
                     "    'background': bpy.app.background, 'objects': sorted(o.name for o in bpy.data.objects)}), encoding='utf-8')\n", encoding="utf-8")
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run([sys.executable, str(Path(runner.__file__)), str(probe), "--", str(seen), "two words", "--flag", "--"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180, **hidden_windows_subprocess_kwargs(new_process_group=True))
    told = json.loads(seen.read_text(encoding="utf-8")) if seen.is_file() else {}
    witness.check(contract, done.returncode == 0 and told.get("rest") == [str(seen), "two words", "--flag", "--"] and told.get("name") == "__main__"
                  and told.get("file") == str(probe) and told["argv"][:7] == ["blender", "-b", "--factory-startup", "-noaudio", "--python", str(probe), "--"],
                  "the child process passes the arguments after -- to the script unchanged, spaces and dashes included", returncode=done.returncode, error=(done.stderr or "")[-300:])
    witness.check(contract, told.get("background") is True and told.get("objects") == ["Camera", "Cube", "Light"]
                  and str(Path(runner.__file__).parent) not in [str(Path(entry or ".").resolve()) for entry in told.get("path", [])],
                  "the script starts in Blender's factory scene, in the background, without Neyvia's sources on its import path", objects=told.get("objects"))
    broken = case_root / "broken.py"
    broken.write_text("raise RuntimeError('the script failed')\n", encoding="utf-8")
    failed = subprocess.run([sys.executable, str(Path(runner.__file__)), str(broken), "--"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=180, **hidden_windows_subprocess_kwargs(new_process_group=True))
    witness.check(contract, failed.returncode != 0 and "the script failed" in (failed.stderr or ""), "a script that raises ends the child with a failing exit code and its error", returncode=failed.returncode)
    # --- one real job on the module route (forced where the program exists too) ---
    studio.blender_exe = lambda: None
    try:
        built = call(service, "image.model3d", {"name": "tri-module", "source": str(silhouette), "depth": 0.1, "style": "lowpoly", "wait": True})
    finally:
        studio.blender_exe = real_exe
    witness.check(contract, built.get("status") == "done", "the silhouette builds with Blender as a Python module", error=built.get("error"))
    result = built["result"]
    stats, used = result["stats"], result["blender"]
    preview = Path(result["preview"]["path"])
    with Image.open(preview) as picture:
        opaque = picture.convert("RGBA").getchannel("A").getextrema()[1]
        colours = len(picture.convert("RGB").getcolors(1 << 24) or [])
    looked = call(service, "image.check", {"job": built["id"]})
    witness.check(contract, used["route"] == "module" and used["label"] == "Blender Python module" and used["exe"] == sys.executable
                  and any("Blender Python module" in str(step.get("text")) for step in call(service, "image.job", {"id": built["id"]})["job"]["steps"]),
                  "the job's receipt and its steps name the Blender Python module as the route", blender=used)
    witness.check(contract, Path(result["glb"]).stat().st_size > 1000 and Path(result["glb"]).read_bytes()[:4] == b"glTF" and Path(result["obj"]).stat().st_size > 100
                  and stats["faces"] >= 5 and stats["vertices"] >= 6 and stats["nonManifoldEdges"] == 0,
                  "the module route exports a non-empty GLB and OBJ of a closed mesh with its statistics", stats=stats, glbBytes=Path(result["glb"]).stat().st_size)
    witness.check(contract, preview.is_file() and opaque == 255 and colours > 8 and looked["passed"] is True and looked["count"] == 1,
                  "the module route renders a preview with the asset in it (not blank, not one colour), and LAYA's job check passes on it",
                  render=used.get("render"), colours=colours, misses=looked["images"][0]["misses"] if looked.get("images") else None)
    witness.check(contract, used.get("render") is None or (used["render"].get("used") == "CYCLES" and used["render"].get("device") == "CPU" and used["render"].get("asked") in runner.GPU_ENGINES),
                  "when the script's GPU engine cannot render here, the receipt says the preview was rendered by Cycles on the CPU", render=used.get("render"))
    witness.check(contract, "bpy" not in sys.modules, "bpy stayed in the child process")


def self_check(root=None, selected=None) -> dict:
    from .contract_gate import wants
    from . import neyvia_image_studio as studio

    started = time.perf_counter()
    if selected is not None and not set(selected).intersection(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    if not wants(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    case_root = (Path(root) if root else Path(tempfile.gettempdir()) / "neyvia-image-studio-tools") / uuid.uuid4().hex
    case_root.mkdir(parents=True, exist_ok=False)
    witness = Witness()
    previous_state = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(case_root)
    saved = (studio.PROVIDER_OVERRIDE, studio.JUDGE_OVERRIDE, studio.TEXT_OVERRIDE)
    calls: list[dict] = []
    try:
        from PIL import Image, ImageDraw
        from .neyvia_image_tools import call
        service = _service(case_root)
        studio.PROVIDER_OVERRIDE = _synthetic_provider(calls)
        scores = iter([40, 65, 55, 90, 90])
        studio.JUDGE_OVERRIDE = lambda goal, candidate, best, prompt, reference: {
            "score": next(scores), "verdict": "synthetic", "matches": [], "misses": ["detail"], "improvedPrompt": prompt + " +more", "betterThanBest": False}
        studio.TEXT_OVERRIDE = lambda prompt, schema: studio._template_program("a wooden barrel", "barrel", "smooth")

        source = case_root / "source.png"
        with Image.new("RGBA", (320, 240), (30, 60, 90, 255)) as base:
            ImageDraw.Draw(base).rectangle((40, 40, 160, 160), fill=(200, 50, 50, 255))
            base.save(source, "PNG")
        opened = call(service, "image.open", {"source": str(source)})
        source_sha = opened["asset"]["sha256"]

        # --- inpaint: only the rectangle changes, feathered, provider answer resized to the region ---
        region = {"x": 60, "y": 60, "width": 80, "height": 60}
        job = call(service, "image.inpaint", {"prompt": "a blue patch", "region": region, "feather": 6, "wait": True})
        witness.check(CONTRACTS[0], job.get("status") == "done", "an inpaint job with a valid region settles done", error=job.get("error"))
        result = job["result"]
        witness.check(CONTRACTS[0], result["outsideProtectedPixelsUnchanged"] is True and result["asset"]["parentSha256"] == source_sha,
                      "the published revision proves outside pixels unchanged and keeps the source lineage")
        with Image.open(source) as before, Image.open(result["asset"]["path"]) as after:
            same_size = before.size == after.size
            centre = after.getpixel((100, 90))[:3]
            corner = after.getpixel((5, 5))[:3] == before.getpixel((5, 5))[:3]
            edge_inside = after.getpixel((61, 90))[:3]
        witness.check(CONTRACTS[0], same_size and corner, "the result keeps the source size and untouched corners")
        witness.check(CONTRACTS[0], centre[2] > 180 and centre[0] < 120, "the centre of the region carries the provider's pixels", centre=list(centre))
        witness.check(CONTRACTS[0], edge_inside != centre, "the feathered edge blends toward the original inside the region", edge=list(edge_inside))
        witness.check(CONTRACTS[0], calls[-1]["input"] and calls[-1]["size"] != "320x240", "the provider receives the context crop with its outline, not the whole image", size=calls[-1]["size"])
        try:
            call(service, "image.inpaint", {"prompt": "x", "region": {"x": 300, "y": 200, "width": 80, "height": 60}})
        except ValueError as error:
            witness.check(CONTRACTS[0], "exceeds" in str(error), "a rectangle outside the image is refused before any job starts")
        else:
            witness.check(CONTRACTS[0], False, "an out-of-bounds inpaint rectangle was accepted")

        # --- hill climb: ladder, kept-best rule, stop reasons, publication ---
        climb = call(service, "image.hillclimb", {"goal": "a red square", "iterations": 4, "judge": "vision", "size": "128x96", "target": 95, "mode": "refine", "wait": True})
        witness.check(CONTRACTS[1], climb.get("status") == "done", "a vision climb settles done", error=climb.get("error"))
        ladder = climb["result"]["ladder"]
        witness.check(CONTRACTS[1], [row["score"] for row in ladder] == [40, 65, 55, 90] and [row["kept"] for row in ladder] == [True, True, False, True],
                      "every attempt is on the ladder with its score and only improvements are kept", ladder=[(r["step"], r["score"], r["kept"]) for r in ladder])
        witness.check(CONTRACTS[1], climb["result"]["best"]["score"] == 90 and climb["result"]["stoppedBy"] == "iterations",
                      "the best attempt wins and the stop reason is recorded", stoppedBy=climb["result"]["stoppedBy"])
        witness.check(CONTRACTS[1], ladder[1]["prompt"].endswith("+more") and ladder[0]["prompt"] == "a red square", "in refine mode the judge's improved prompt drives the next attempt")
        witness.check(CONTRACTS[1], service.bus.get("image:requested")["sha256"] == climb["result"]["best"]["sha256"], "the best image becomes the current revision")
        witness.check(CONTRACTS[1], (Path(climb["dir"]) / "ladder.json").is_file(), "the ladder is saved beside the attempts")
        call(service, "image.open", {"source": str(source)})
        metric = call(service, "image.hillclimb", {"goal": "match", "iterations": 2, "judge": "metric", "reference": str(source), "size": "320x240", "target": 100, "wait": True})
        witness.check(CONTRACTS[1], metric.get("status") == "done" and all(isinstance(row["score"], int) and 0 <= row["score"] <= 100 for row in metric["result"]["ladder"])
                      and all(row.get("judge", {}).get("kind") == "metric" or "metric" in str(row.get("verdict", "")) for row in metric["result"]["ladder"]),
                      "the metric judge scores pixel agreement deterministically without a model", scores=[r["score"] for r in metric["result"]["ladder"]])
        try:
            call(service, "image.hillclimb", {"goal": "x", "judge": "metric"})
        except ValueError as error:
            witness.check(CONTRACTS[1], "reference" in str(error), "a metric climb without a reference is refused")
        else:
            witness.check(CONTRACTS[1], False, "a metric climb without a reference started")

        _harness_cases(service, case_root, witness, calls)
        _cl_and_approval_cases(service, case_root, witness)

        # --- asset sets: keyed background, uniform frames, icons at sizes, tileable seams, manifest ---
        sprites = call(service, "image.assets", {"kind": "sprite-sheet", "name": "hero", "subject": "a hero running", "count": 9, "rows": 3, "columns": 3, "size": "300x300", "wait": True})
        witness.check(CONTRACTS[2], sprites.get("status") == "done" and sprites["result"]["items"] == 9, "a 3×3 sprite sheet yields nine frames", error=sprites.get("error"))
        folder = Path(sprites["result"]["folder"])
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        witness.check(CONTRACTS[2], manifest["sheet"]["cell"] == {"width": 100, "height": 100} and all((folder / item["file"]).is_file() for item in manifest["items"]),
                      "the manifest names every frame file with one uniform cell size")
        with Image.open(folder / manifest["sheet"]["file"]) as sheet:
            keyed = sheet.getpixel((2, 2))[3] == 0 and sheet.getpixel((50, 50))[3] == 255
        witness.check(CONTRACTS[2], keyed, "the magenta background is transparent and the subject stays opaque")
        icons = call(service, "image.assets", {"kind": "icons", "name": "icons", "subject": "potions", "count": 9, "rows": 3, "columns": 3, "size": "300x300", "sizes": [16, 64], "wait": True})
        icon_manifest = json.loads((Path(icons["result"]["folder"]) / "manifest.json").read_text(encoding="utf-8"))
        with Image.open(Path(icons["result"]["folder"]) / icon_manifest["items"][0]["sizes"][0]["file"]) as small:
            sixteen = small.size == (16, 16)
        witness.check(CONTRACTS[2], icons.get("status") == "done" and len(icon_manifest["items"]) == 9 and sixteen and all(len(i["sizes"]) == 2 for i in icon_manifest["items"]),
                      "icons are trimmed, squared and written at every requested size")
        tile = call(service, "image.assets", {"kind": "tileable", "name": "grass", "subject": "grass", "size": "128x128", "wait": True})
        tile_manifest = json.loads((Path(tile["result"]["folder"]) / "manifest.json").read_text(encoding="utf-8"))
        seams = tile_manifest["items"][0]["seamError"]
        witness.check(CONTRACTS[2], tile.get("status") == "done" and seams["after"]["mean"] < seams["before"]["mean"], "the tileable texture's seam error drops and both numbers are in the manifest", seams=seams)
        # --- the cross-fade removes the wrap seam without creating new ones at the band centre or edges ---
        import numpy as np
        gradient = np.repeat(np.linspace(0, 255, 128, dtype=np.float32)[None, :, None], 128, axis=0)
        gradient = np.concatenate([gradient, gradient * 0.5, gradient * 0.25, np.full((128, 128, 1), 255, np.float32)], axis=2)
        with Image.fromarray(gradient.astype(np.uint8), "RGBA") as ramp_image:
            smooth = studio.make_tileable(ramp_image)
        probe = studio.tile_continuity(smooth)
        witness.check(CONTRACTS[9], probe["wrapColumnStep"] < 4 and probe["maxColumnStep"] < 16 and probe["maxRowStep"] < 4,
                      "a wrap-discontinuous gradient becomes continuous everywhere: no step at the seam centre, the band edges or the wrap", **probe)
        cut = call(service, "image.assets", {"kind": "single", "name": "cut", "sources": [str(folder / manifest["sheet"]["file"])], "wait": True})
        witness.check(CONTRACTS[2], cut.get("status") == "done" and cut["result"]["items"] == 1, "a given source image can be cut without any provider call")

        # --- jobs settle, cancel stops after the current step, receipts on disk ---
        jobs = call(service, "image.jobs", {})["jobs"]
        witness.check(CONTRACTS[4], jobs and all(job["status"] in {"done", "failed", "cancelled"} for job in jobs) and all(Path(job["dir"], "job.json").is_file() for job in jobs),
                      "every finished job is done, failed or cancelled with a job.json receipt", count=len(jobs))
        slow_calls = {"n": 0}
        real_provider = studio.PROVIDER_OVERRIDE

        def slow_provider(**kwargs):
            slow_calls["n"] += 1
            time.sleep(0.4)
            return real_provider(**kwargs)
        studio.PROVIDER_OVERRIDE = slow_provider
        started_job = call(service, "image.variations", {"count": 4})
        time.sleep(0.1)
        cancel = call(service, "image.job_cancel", {"id": started_job["jobId"]})
        deadline = time.time() + 20
        while time.time() < deadline and call(service, "image.job", {"id": started_job["jobId"]})["job"]["status"] == "running":
            time.sleep(0.1)
        cancelled = call(service, "image.job", {"id": started_job["jobId"]})["job"]
        witness.check(CONTRACTS[4], cancel.get("status") == "stopping" and cancelled["status"] == "cancelled" and slow_calls["n"] < 4,
                      "a cancelled job stops after its current step and is recorded cancelled", calls=slow_calls["n"], status=cancelled["status"])
        studio.PROVIDER_OVERRIDE = real_provider
        failed = call(service, "image.job", {"id": started_job["jobId"]})
        witness.check(CONTRACTS[4], failed["ok"] is True and "steps" in failed["job"], "a job can be read back in full with its steps")

        # --- 3D: shape programs are schema-valid; one silhouette builds for real in headless Blender ---
        import jsonschema
        program = studio._template_program("a wooden barrel", "barrel", "smooth")
        jsonschema.Draft202012Validator(studio.PROGRAM_SCHEMA).validate(program)
        witness.check(CONTRACTS[3], len(program["parts"]) >= 3, "a description becomes a schema-valid shape program (template route)")
        silhouette = case_root / "silhouette.png"
        with Image.new("RGBA", (120, 100), (0, 0, 0, 0)) as shape:
            draw = ImageDraw.Draw(shape)
            draw.polygon([(60, 5), (115, 95), (5, 95)], fill=(200, 120, 40, 255))
            draw.ellipse((45, 45, 75, 75), fill=(0, 0, 0, 0))
            shape.save(silhouette, "PNG")
        image_program = studio._program_from_image(service, silhouette, "tri", 0.1, "lowpoly")
        loops = image_program["parts"][0]["loops"]
        witness.check(CONTRACTS[3], len(loops) == 2 and len(loops[0]) >= 3 and len(loops[1]) >= 3, "the outline tracer finds the outer loop and the hole", loops=[len(l) for l in loops])
        _blender_routes(service, case_root, witness, silhouette)
        if studio.blender_exe():
            built = call(service, "image.model3d", {"name": "tri", "source": str(silhouette), "depth": 0.1, "style": "lowpoly", "wait": True})
            witness.check(CONTRACTS[3], built.get("status") == "done", "the silhouette builds in headless Blender", error=built.get("error"))
            stats = built["result"]["stats"]
            witness.check(CONTRACTS[3], Path(built["result"]["glb"]).stat().st_size > 1000 and Path(built["result"]["preview"]["path"]).is_file() and stats["faces"] >= 5 and stats["nonManifoldEdges"] == 0,
                          "the asset is a closed mesh exported as GLB with a rendered preview", stats=stats)
        elif not studio.blender_module():
            witness.cases.append({"id": CONTRACTS[3] + ":blender", "contracts": [CONTRACTS[3]], "ok": False, "blocked": True, "detail": "Blender is not installed on this PC; the headless build was not exercised"})
            witness.failures.append("Contract " + CONTRACTS[3] + ": Blender missing (blocked)")
        # --- undo/redo hold the image lock for the whole navigation (a concurrent publication cannot be lost) ---
        import threading
        witness.check(CONTRACTS[6], bool(root) is False or str(case_root).startswith(str(Path(root))), "the supplied scratch root is honoured", stateRoot=str(case_root))
        history_before = call(service, "image.history", {})
        witness.check(CONTRACTS[6], history_before["index"] >= 1, "the fixture has a revision to undo", index=history_before["index"])
        outcome: dict = {}

        def navigate():
            try:
                outcome["undo"] = call(service, "image.undo", {})
            except Exception as error:  # noqa: BLE001 - recorded below
                outcome["error"] = str(error)
        service.image_lock.acquire()
        try:
            mover = threading.Thread(target=navigate, daemon=True)
            mover.start()
            mover.join(0.4)
            blocked = mover.is_alive() and not outcome
        finally:
            service.image_lock.release()
        mover.join(10)
        witness.check(CONTRACTS[6], blocked and outcome.get("undo", {}).get("ok") is True and outcome["undo"]["index"] == history_before["index"] - 1,
                      "undo waits for the image lock and then moves the index back", outcome={k: v for k, v in outcome.items() if k == "error"})
        redone = call(service, "image.redo", {})
        witness.check(CONTRACTS[6], redone["ok"] and redone["index"] == history_before["index"] and len(call(service, "image.history", {})["revisions"]) == len(history_before["revisions"]),
                      "redo restores the index and the revision list is intact")

        # --- a Stop that lands while the provider works never replaces the current image; the output stays a candidate ---
        current_before = dict(service.bus.get("image:requested"))
        real_provider = studio.PROVIDER_OVERRIDE

        def cancelling_provider(**kwargs):
            running = [job for job in call(service, "image.jobs", {})["jobs"] if job["status"] == "running"]
            for job in running:
                call(service, "image.job_cancel", {"id": job["id"]})
            return real_provider(**kwargs)
        studio.PROVIDER_OVERRIDE = cancelling_provider
        try:
            stopped = call(service, "image.edit", {"prompt": "make it blue", "wait": True})
        finally:
            studio.PROVIDER_OVERRIDE = real_provider
        library = service.bus.get("image:library", [])
        kept_aside = [row for row in library if row.get("jobId") == stopped.get("id") and row.get("operation") == "edit"]
        witness.check(CONTRACTS[7], stopped.get("status") == "cancelled" and service.bus.get("image:requested")["sha256"] == current_before["sha256"],
                      "an edit stopped after the provider answered settles cancelled and the current image is unchanged", status=stopped.get("status"), error=stopped.get("error"))
        witness.check(CONTRACTS[7], len(kept_aside) == 1 and kept_aside[0].get("superseded") is True and kept_aside[0].get("cancelled") is True
                      and "stopped" in str(kept_aside[0].get("label", "")) and Path(kept_aside[0]["path"]).is_file(),
                      "the produced image is kept in the library as a labelled candidate", rows=len(kept_aside))
        jsx = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "NxImageStudio.jsx").read_text(encoding="utf-8")
        others = next((line for line in jsx.splitlines() if "const others = (state?.library || [])" in line), "")
        witness.check(CONTRACTS[7], others and not re.search(r"\.(?:operation|superseded|cancelled)\b", others) and "others.map(row => <Shot" in jsx,
                      "the library strip shows every picture outside the history, candidates kept aside included, not only variations and climb steps")

        # --- the hill-climb budget bounds every provider and judge call ---
        witness.check(CONTRACTS[8], studio._provider_timeout(None) == 300 and studio._provider_timeout(time.time() + 40) in {39, 40}
                      and studio._provider_timeout(time.time() + 10_000) == 300 and studio._provider_timeout(time.time() + 1) is None,
                      "the provider deadline is the remaining budget, capped at the generation timeout, none when spent")
        witness.check(CONTRACTS[8], studio._judge_timeout(None) == 150 and 39 <= studio._judge_timeout(time.time() + 40) <= 40
                      and studio._judge_timeout(time.time() + 10_000) == 150 and studio._judge_timeout(time.time() + 1) is None,
                      "the judge deadline is the remaining budget, capped at the judge timeout, none when spent")
        try:
            studio._judge(service, "goal", source, None, "p", "metric", source, budget_end=time.time() - 1)
        except RuntimeError as error:
            witness.check(CONTRACTS[8], "budget" in str(error), "a judge call past the budget is refused before any work")
        else:
            witness.check(CONTRACTS[8], False, "a judge call past the budget ran")

        # --- chat attachments: image.open copies a staged attachment into the studio before the turn erases it ---
        import shutil
        staged_dir = case_root / ".neyvia-chat-attachments-night"
        staged_dir.mkdir()
        staged = staged_dir / "01-photo.png"
        with Image.new("RGB", (40, 30), (10, 200, 90)) as photo:
            photo.save(staged, "PNG")
        opened = call(service, "image.open", {"source": str(staged)})
        shutil.rmtree(staged_dir)
        kept = Path(opened["asset"]["path"])
        witness.check(CONTRACTS[5], kept.is_file() and "imports" in kept.parts and kept.name.endswith("-photo.png") and str(staged_dir) not in str(kept),
                      "a chat attachment opened by an agent survives the end of the turn as a studio import", path=str(kept))
        plain = case_root / "plain.png"
        shutil.copyfile(kept, plain)
        in_place = call(service, "image.open", {"source": str(plain)})
        witness.check(CONTRACTS[5], Path(in_place["asset"]["path"]) == plain.resolve(), "an ordinary workspace file opens in place")
        bound_checks = _bound_checks(service, case_root, witness)
        return {"ok": not witness.failures, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case_root), "providerCalls": len(calls),
                "manualChecks": bound_checks,
                "frontier": "Proves the Image Studio loop mechanics, pixel guarantees, receipts and the headless Blender build on synthetic pixels with a local provider and judge; remote generation quality, the vision judge's taste and the rendered screen are not claimed."}
    except Exception as error:  # noqa: BLE001 - report, never hide
        if not witness.failures:
            witness.failures.append(str(error))
            witness.cases.append({"id": "image-studio-tools", "contracts": list(CONTRACTS), "ok": False, "error": str(error)})
        return {"ok": False, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case_root)}
    finally:
        studio.PROVIDER_OVERRIDE, studio.JUDGE_OVERRIDE, studio.TEXT_OVERRIDE = saved
        if previous_state is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous_state
