"""Forge transport bindings: make and test any kind of project (game, mod, decompile, site, app ...) from a chat.

Forge itself lives outside Neyvia (FORGE_ROOT, default ~/Projects/forge/skills/forge) and runs as one
process per call with no window. Every call answers in compact CL (one line per red check plus the kind manual's
recovery), so an agent reads tens of tokens, not the gate table. The kind manuals are CL (kinds/<kind>/<kind>.cl);
LAYA repairs tuning levers inside `forge.test` without a model call. Live steps on a real game install (a
mod switch) refuse unless the project's pack names who approved them and live is asked for.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import tempfile
import shutil
from pathlib import Path

from .chat_run_control import process_started_at, this_worker, worker_place
from .durability import atomic_write_json, file_transaction

TEXT = {"type": "string"}
PROJECT = {"project": TEXT}
DEFINITIONS = [
    ("forge.asset_review","Inspect an embedded GLB with Forma and LAYA. Optionally sample named clip times and joint contacts.", {"path":TEXT, "options":{"type":"object"}}, ["path"]),
    ("forge.clip_build","Review a rigged GLB, measure sampled poses and render each sample to a new folder.", {"path":TEXT, "options":{"type":"object"}, "out":TEXT}, ["path","out"]),
    ("forge.shape_eval", "Evaluate literal shape.* lines with Forma and LAYA. previous is the last accepted program. No render or file write.", {"program": TEXT, "asset": TEXT, "previous": TEXT}, ["program"]),
    ("forge.shape_build", "Export an evaluated multi-part GLB to a new folder. render=true also measures one full-scene camera view.", {"program": TEXT, "asset": TEXT, "previous": TEXT, "out": TEXT, "render": {"type":"boolean"}}, ["program","out"]),
    ("forge.kinds", "List what Forge can make: each kind with its starters, gate check count and time targets.", {}, []),
    ("forge.new", "Create a running project from a kind's starter (game: godot or unity; mod: overlay; "
     "asset3d: kit, where packs/asset.json is the design and the build does low poly, high poly and the bake, or hardsurface; ...).",
     {"kind": TEXT, "folder": TEXT, "starter": TEXT, "profile": TEXT}, ["kind", "folder"]),
    ("forge.test", "Test a project the one way every agent should: gate on the real artifact, LAYA fixes red tuning levers, "
     "answer in CL with the manual's recovery per red check. Mods: pins, switch on, observed play, switch off, pins again. "
     "switch=true runs the switch cycle alone; live=true is needed (with the pack's live.approved_by) for a real game install.",
     {**PROJECT, "switch": {"type": "boolean"}, "live": {"type": "boolean"}}, ["project"]),
    ("forge.gate", "Measure the real artifact and answer the red checks in CL (only: a comma list of check ids; "
     "res: asset3d quick build at 512/1024/2048 px maps; glb: asset3d measures a GLB made anywhere, no build).",
     {**PROJECT, "only": TEXT, "res": TEXT, "glb": TEXT}, ["project"]),
    ("forge.fix", "LAYA repairs a red gate from the kind's CL manual (tuning levers only); 0 Claude tokens in the loop.", PROJECT, ["project"]),
    ("forge.receipt", "Write MADE.json (neyvia.made/1) from the current gate: hashes, checks, the play/switch action.", PROJECT, ["project"]),
    ("forge.mod", "A mod project's switch: status (leftovers, running game), on or off. A guarded real install refuses without approval.",
     {**PROJECT, "action": {"enum": ["status", "on", "off"]}}, ["project", "action"]),
    ("forge.critic", "Blind critique: a fresh headless model that has not seen the work scores the gate's renders against the brief (1-10, five criteria) and gives three fixes, bound to this build's artifact hash (asset3d critic_overall). "
     "model: opus (default, headless Claude) or a cheap OpenCode vision model such as opencode-go/deepseek-v4.1-flash.",
     {**PROJECT, "model": TEXT}, ["project"]),
    ("forge.refine", "LAYA polish of an asset3d kit project with no model calls: the kit's 30-second preview is measured (glow, "
     "material separation, wear and grime cover, texture visibility, floating parts), and LAYA's shared core applies one reversible "
     "spec edit at a time, keeping it only when the findings strictly shrink. Run it after a cheap model writes the spec, before forge.gate. "
     "Receipt: out/forge/laya-refine.json.",
     {**PROJECT, "steps": TEXT, "seconds": TEXT, "preview":{"enum":["full","geometry"]}}, ["project"]),
    ("forge.model3d", "LAYA makes or improves a 3D model, no model calls in the loop and no image generation unless asked: "
     "give a prompt, an image (a turnaround sheet or one view; layout = its views in reading order, default side,front,top,back) "
     "or a model (a Forge asset3d kit project). A prompt becomes a shape program once (design: your own program JSON, else one "
     "text design call, else the local template); LAYA then fixes floating parts, slivers, absurd scale, dead cuts and doubled "
     "mirrors, keeping an edit only when the findings shrink, and Blender builds the GLB with four views. draw=true instead has "
     "Neyvia's image route draw a turnaround sheet first (provider image generation, only when asked). An image: LAYA splits the "
     "views and fits cameras; route loft (default) builds a stack of fitted cross-sections, route hull carves silhouettes. "
     "Returns out, model.glb, the views and receipt.json in out.",
     {"prompt": TEXT, "program": TEXT, "image": TEXT, "layout": TEXT, "model": TEXT, "name": TEXT, "out": TEXT, "seconds": TEXT, "route": TEXT,
      "design": TEXT, "draw": {"type": "boolean"}, "style": {"enum": ["smooth", "lowpoly"]}}, []),
    ("forge.result", "Read a project's last gate and receipt without running anything: kind, green, passed/total, red check ids, build id.",
     PROJECT, ["project"]),
    ("forge.manual", "Summarise a kind's CL manual (observers, actions, checks, procedures, judge, pitfalls, frontier).",
     {"kind": TEXT}, ["kind"]),
]
TIMEOUT = {"forge.test": 3600, "forge.gate": 3600, "forge.fix": 3600, "forge.critic": 1200, "forge.refine": 1800, "forge.model3d": 2400}


MISSING = ("Forge is a separate kit that does not come with Neyvia, and there is no download for it. Work without it: Unity "
           "(neyvia.gamedev.unity_change with create=\"empty\"), the neyvia.roblox tools, or a Godot project. neyvia.forge.model3d makes "
           "3D models without it. If you already have Forge, set FORGE_ROOT to the folder that holds scripts/forge.py.")


def root() -> Path:
    return Path(os.environ.get("FORGE_ROOT") or Path.home() / "Projects/forge/skills/forge")


def _argv(name: str, args: dict) -> list[str]:
    project = ["--project", str(Path(args["project"]).expanduser().resolve())] if args.get("project") else []
    if name == "forge.kinds":
        return ["kinds"]
    if name == "forge.new":
        return ["new", args["kind"], str(Path(args["folder"]).expanduser().resolve()), "--no-smoke",
                *(["--starter", args["starter"]] if args.get("starter") else []),
                *(["--profile", args["profile"]] if args.get("profile") else [])]
    if name == "forge.test":
        return [*project, "test", *(["--switch"] if args.get("switch") else []), *(["--live"] if args.get("live") else [])]
    if name == "forge.gate":
        return [*project, "gate", "--cl", "red", *(["--only", args["only"]] if args.get("only") else []),
                *(["--opt", f"res={args['res']}"] if args.get("res") else []), *(["--opt", f"glb={args['glb']}"] if args.get("glb") else [])]
    if name == "forge.fix":
        return [*project, "fix", "--cl"]
    if name == "forge.receipt":
        return [*project, "receipt", "--cl"]
    if name == "forge.critic":
        return [*project, "critic", "--run", *(["--model", args["model"]] if args.get("model") else [])]
    if name == "forge.mod":
        return [*project, "mod", args["action"]]
    if name == "forge.manual":
        return ["manual", "show", "--kind", args["kind"]]
    raise ValueError("Unknown Forge operation")


def result(project: Path) -> dict:
    """The observer the manual's checks read: forge.json, out/forge/gate.json and MADE.json, as they are on disk."""
    def read(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    info, gate, made = read(project / "forge.json"), read(project / "out" / "forge" / "gate.json"), read(project / "MADE.json")
    if info is None:
        # A forge.model3d out folder: its job.json (running, done, failed) or its receipt names it, so a CL goal can
        # read the very build a call started (kind "model3d"); it has no gate and no build id.
        job, receipt = _settled(project), read(project / "receipt.json")
        if (job or {}).get("schema") == "neyvia.forge-job/1" or (receipt or {}).get("schema") == "neyvia.laya3d-model/1":
            info = {"kind": "model3d"}
    return {"ok": info is not None, "project": str(project), "kind": (info or {}).get("kind"),
            "gated": gate is not None, "green": bool(gate and gate.get("green")),
            "passed": (gate or {}).get("passed"), "total": (gate or {}).get("total"), "measuredAt": (gate or {}).get("measuredAt"),
            "red": [c["id"] for c in (gate or {}).get("checks", []) if c.get("required") and not c.get("ok")],
            "sheet": (gate or {}).get("sheet"), "build": (made or {}).get("build")}


def refine(args: dict) -> dict:
    """forge.refine: LAYA's improve loop on the kit spec (scene_core/forge_kit.py), in its own hidden process."""
    project = Path(args["project"]).expanduser().resolve()
    if not (project / "packs" / "asset.json").is_file() or not (project / "build.py").is_file():
        return {"ok": False, "error": f"{project} is not an asset3d kit project (packs/asset.json and build.py)"}
    src = Path(__file__).resolve().parents[1]
    argv = [sys.executable, "-m", "grant_agent.scene_core.forge_kit", str(project),
            "--steps", str(int(args.get("steps") or 20)), "--seconds", str(float(args.get("seconds") or 600))]
    argv += ["--preview-mode", args.get("preview","full")]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run(argv, cwd=src, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          timeout=TIMEOUT["forge.refine"], env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **flags)
    receipt = project / "out" / "forge" / "laya-refine.json"
    answer = {"ok": done.returncode == 0, "exit": done.returncode, "output": (done.stdout or "").strip()[-6000:],
              "error": (done.stderr or "").strip()[-2000:] or None if done.returncode else None}
    if done.returncode == 0 and receipt.is_file():
        answer["receipt"] = json.loads(receipt.read_text(encoding="utf-8"))
    return answer


# forge.model3d answers within this many seconds; a longer build goes on in the background and <out>/job.json says
# running, done or failed (7 Dec: a build held the call, and the chat's CL lock, past every client timeout).
MODEL3D_WAIT_SECONDS = 60
_BUILDS: dict = {}


def _write_job(path: Path, record: dict) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(temp, path)


def _job(out: Path) -> dict:
    """The job.json of a build in its out folder; {} when there is none of ours."""
    try:
        job = json.loads((out / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return job if isinstance(job, dict) and job.get("schema") == "neyvia.forge-job/1" else {}


def _settled(out: Path) -> dict:
    """The job.json of a build, for somebody who looks at it. A stop of Neyvia ends the thread that would have settled it;
    the builder is a program of its own and may still work. Once both are gone, what it left says how it ended."""
    job = _job(out)
    if job.get("status") != "running" or worker_place(job.get("worker")) != "gone" or worker_place(job.get("builder")) != "gone":
        return job
    receipt = out / "receipt.json"
    try:  # the builder writes it last; an improved kit project ("kit") keeps its model in the project itself
        done = (receipt.stat().st_mtime >= float(job.get("startedAt") or 0) - 2 and (job.get("route") == "kit" or (out / "model.glb").is_file())
                and json.loads(receipt.read_text(encoding="utf-8")).get("schema") == "neyvia.laya3d-model/1")
    except (OSError, ValueError, AttributeError):
        done = False
    job.update(status="done" if done else "failed", finishedAt=time.time(), receipt=str(receipt) if done else None, answer={
        "ok": done, "route": job.get("route"), **({"output": "Neyvia stopped while this model was being built; the builder finished it."} if done else {
            "error": "Neyvia stopped while this model was being built, so it was not finished. Nothing starts again by itself: look at "
                     "what is in the folder, then ask for the model again."})})
    try:
        _write_job(out / "job.json", job)
    except OSError:  # the folder is read-only by now, or its disk is full: it is still over
        pass
    return job


def _noted(service, out: Path | None = None) -> list[str]:
    """The folders where a build may be at work, kept with Neyvia's own data: job.json lies wherever the person wanted the
    model, and the next start must find it. ``out``: one that begins now."""
    path = service.bus.root / ".neyvia" / "forge-builds.json"
    if out is None and not path.is_file():
        return []
    with file_transaction(path):
        try:
            rows = {str(row): float(at) for row, at in json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            rows = {}
        # One that began a moment ago may not have its job.json yet.
        kept = {row: at for row, at in rows.items() if time.time() - at < 120 or _job(Path(row)).get("status") == "running"}
        if out is not None:
            kept[str(out)] = time.time()
        if kept != rows:
            atomic_write_json(path, kept)
    return list(kept)


def settle_cut_off(service) -> int:
    """After a restart: every build that was at work when Neyvia stopped says how it ended. Answers how many are still at
    work without this program (the builder goes on by itself, or another program of this PC waits for it): look again later."""
    jobs = [_settled(Path(out)) for out in _noted(service)]
    return sum(job.get("status") == "running" and worker_place(job.get("worker")) != "here" for job in jobs)


def _out(args: dict) -> Path:
    return Path(args.get("out") or Path(args["model"]) / "out" / "laya3d").expanduser().resolve()


def _run(argv: list[str], out: Path, **options) -> subprocess.CompletedProcess:
    """A builder in its own hidden process, noted in the build's job.json: when Neyvia stops it may work on alone."""
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace", **options, **flags) as process:
        try:
            try:
                if job := _job(out):
                    _write_job(out / "job.json", {**job, "builder": {"pid": process.pid, "startedAt": process_started_at(process.pid)}})
            except OSError:
                pass  # the build itself goes on
            said, errors = process.communicate(timeout=TIMEOUT["forge.model3d"])
        except BaseException:
            process.kill()
            raise
    return subprocess.CompletedProcess(argv, process.returncode, said, errors)


def reason(errors: str | None) -> str:
    """What a builder says went wrong, the reason first: a chat is shown the start of an answer, and a traceback ends with it."""
    text = (errors or "").strip()
    _, trace, told = text.rpartition("Traceback (most recent call last):")
    lines = told.splitlines()
    last = max((number for number, line in enumerate(lines) if line.startswith(" ")), default=-1)
    said = "\n".join(lines[last + 1:]).strip()
    return (said + "\n" + text[len(said) - 2000:])[:2000] if trace and said else text[-2000:]


def model3d(args: dict, *, held: str = "") -> dict:
    """forge.model3d: the build below on its own thread; the answer comes when it ends or after MODEL3D_WAIT_SECONDS.

    A finished build answers exactly as before. A longer one answers ok with out, route and where to look, and keeps
    going: job.json in out moves from running to done or failed, and holds the build's answer when it settles.
    ``held``: why this chat may not reach the image and text models of a company (chat_sharing.last_look)."""
    import threading
    given = [k for k in ("prompt", "image", "model", "program") if args.get(k)]
    if len(given) != 1:
        return {"ok": False, "error": "Give exactly one of prompt, image, model or program"}
    if held and args.get("prompt") and args.get("draw"):
        return {"ok": False, "error": held, "hint": "leave out draw; then the model is made on this PC"}
    out = _out(args)
    if args.get("program"):
        # The shape-program route stages its build and renames it into a fresh out, so it runs here, not in a job.
        return _model3d_build(args, out)
    running = _BUILDS.get(str(out))
    left = _settled(out)
    if running is not None and running.is_alive() or left.get("status") == "running" and worker_place(left.get("worker")) != "here":
        return {"ok": False, "out": str(out), "error": "A build is already running in this out folder; read job.json there or pick another out"}
    out.mkdir(parents=True, exist_ok=True)
    job = out / "job.json"
    if job.exists():
        try:
            ours = json.loads(job.read_text(encoding="utf-8")).get("schema") == "neyvia.forge-job/1"
        except (OSError, ValueError, AttributeError):
            ours = False
        if not ours:
            return {"ok": False, "out": str(out), "error": "This folder has its own job.json, which a build would replace; choose another out folder"}
    route = ("program" if args.get("prompt") and not args.get("draw") else "sheet" if args.get("prompt")
             else "kit" if args.get("model") else str(args.get("route") or "loft"))
    record = {"schema": "neyvia.forge-job/1", "status": "running", "startedAt": time.time(), "out": str(out), "route": route, "worker": this_worker(),
              "args": {k: v for k, v in args.items() if k != "design"}}
    _write_job(job, record)
    box: dict = {}

    def build() -> None:
        try:
            from .kept_files import around
            answer = around([(out, "program-start.json", "program.json", "model.glb", "receipt.json", "sheet.png", "stages.png",
                              "retained.cl", "build/*", "run/**/*")], lambda: _model3d_build(args, out, held))
        except Exception as exc:  # noqa: BLE001 - a build always settles its job.json
            answer = {"ok": False, "out": str(out), "route": route, "error": (type(exc).__name__ + ": " + str(exc))[:2000]}
        box["answer"] = answer
        try:
            _write_job(job, {**record, "status": "done" if answer.get("ok") else "failed", "finishedAt": time.time(),
                             "answer": {k: answer.get(k) for k in ("ok", "exit", "route", "error", "output", "keptFiles", "keptNote") if k in answer},
                             "receipt": str(out / "receipt.json") if (out / "receipt.json").is_file() else None})
        except OSError:
            pass

    thread = threading.Thread(target=build, name="neyvia-forge-model3d", daemon=True)
    _BUILDS[str(out)] = thread
    thread.start()
    thread.join(MODEL3D_WAIT_SECONDS)
    if "answer" in box:
        return box["answer"]
    return {"ok": True, "out": str(out), "route": route,
            "output": f"Still building after {MODEL3D_WAIT_SECONDS} s; it goes on in the background.",
            "look": f"Read {job}: status is running until it says done or failed. model.glb, the four views and receipt.json "
                    f"land in {out}; open receipt.turntable before trusting the shape."}


def _model3d_build(args: dict, out: Path, held: str = "") -> dict:
    """scripts/laya3d_model.py or the shape program in its own hidden process (image route, LAYA 3D, stages)."""
    from .chat_sharing import kept_here_env
    repo = Path(__file__).resolve().parents[2]
    if args.get("program"):
        if any(args.get(k) for k in ("image","model","prompt","draw","design")):
            raise ValueError("Choose one model input")
        from .scene_core.forma_studio import build
        from .neyvia_image_studio import run_blender
        if out.exists():
            return {"ok":False,"error":"Choose a new output directory"}
        out.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as temp:
            stage = Path(temp)/"candidate"
            built = build({"cl":args["program"],"name":args.get("name","model"),"style":args.get("style","smooth")},stage/"build",run_blender)
            def relocated(data):
                if isinstance(data,dict):
                    return {k:relocated(v) for k,v in data.items()}
                if isinstance(data,list):
                    return [relocated(v) for v in data]
                if isinstance(data,str) and data.startswith(str(stage)+os.sep):
                    return str(out/Path(data).relative_to(stage))
                return data
            built = relocated(built)
            receipt = {**built,"schema":"neyvia.laya3d-model/1","model":built["glb"],"route":"shape-cl"}
            for file in stage.rglob("receipt.json"):
                file.write_text(json.dumps(relocated(json.loads(file.read_bytes())),indent=2),encoding="utf-8")
            (stage/"receipt.json").write_text(json.dumps(receipt,indent=2),encoding="utf-8")
            stage.rename(out)
        return {"ok":True,"route":built["provider"],"receipt":receipt,"out":str(out)}
    if args.get("prompt") and not args.get("draw"):
        # The LAYA route for words (Paul, 19 Nov): our own shape program improved by LAYA, then Blender; no image generation.
        argv = [sys.executable, "-m", "grant_agent.scene_core.shape_program", "--prompt", str(args["prompt"]), "--out", str(out),
                "--name", str(args.get("name") or "model"), "--style", str(args.get("style") or "smooth")]
        design = args.get("design")
        with tempfile.TemporaryDirectory() as temp:
            if design and str(design).lstrip().startswith("{"):
                # Handed over in a file: a whole shape program can be longer than a command line may be.
                given = Path(temp) / "design.json"
                given.write_text(str(design), encoding="utf-8")
                design = given
            argv += ["--design", str(design)] if design else []
            done = _run(argv, out, cwd=repo / "src", env={**kept_here_env(held), "PYTHONIOENCODING": "utf-8"})
        answer = {"ok": done.returncode == 0, "exit": done.returncode, "out": str(out), "route": "program",
                  "output": chr(10).join(l for l in (done.stdout or "").splitlines() if l.startswith(("  ", "LAYA 3D")))[-6000:],
                  "error": reason(done.stderr) or None if done.returncode else None}
        if done.returncode == 0 and (out / "receipt.json").is_file():
            answer["receipt"] = json.loads((out / "receipt.json").read_text(encoding="utf-8"))
            answer["provider"] = answer["receipt"].get("provider")
            answer["look"] = "Open receipt.turntable (four views) before trusting it; zero findings on the wrong shape is still wrong."
        return answer
    from .neyvia_image_studio import blender_missing
    if not args.get("model") and (missing := blender_missing(editor=True)):  # before a picture is drawn for it
        return {"ok": False, "out": str(out), "error": missing}
    argv = [sys.executable, str(repo / "scripts" / "laya3d_model.py"), "--out", str(out), "--name", str(args.get("name") or "model")]
    argv += ["--route", str(args.get("route") or "loft")]
    argv += ["--prompt", args["prompt"]] if args.get("prompt") else []
    argv += ["--image", str(Path(args["image"]).expanduser().resolve()), "--layout", str(args.get("layout") or "side,front,top,back")] if args.get("image") else []
    argv += ["--model", str(Path(args["model"]).expanduser().resolve()), "--seconds", str(float(args.get("seconds") or 900))] if args.get("model") else []
    done = _run(argv, out, cwd=repo / "scripts", env={**kept_here_env(held), "PYTHONIOENCODING": "utf-8"})
    lines = [l for l in (done.stdout or "").splitlines() if l.startswith(("  ", "LAYA 3D"))]
    answer = {"ok": done.returncode == 0, "exit": done.returncode, "out": str(out),
              "route": "sheet" if args.get("prompt") else "kit" if args.get("model") else str(args.get("route") or "loft"),
              "output": chr(10).join(lines)[-6000:], "error": reason(done.stderr) or None if done.returncode else None}
    if done.returncode == 0 and (out / "receipt.json").is_file():
        answer["receipt"] = json.loads((out / "receipt.json").read_text(encoding="utf-8"))
    return answer


def call(service, name: str, args: dict) -> dict:
    if name in {"forge.asset_review","forge.clip_build"}:
        from .scene_core.forma_asset import review
        try:
            return review(args["path"],args.get("options"),args["out"] if name=="forge.clip_build" else None)
        except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.TimeoutExpired) as exc:
            return {"ok":False,"route":"forma","error":str(exc)}
    if name in {"forge.shape_eval", "forge.shape_build"}:
        from .scene_core import forma
        try:
            if name == "forge.shape_build":
                return forma.build(args["program"], args["out"], render=args.get("render",False), previous=args.get("previous"),asset=args.get("asset"))
            return forma.evaluate(args["program"],args.get("previous"),asset=args.get("asset"))
        except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.TimeoutExpired) as exc:
            return {"ok":False,"route":"forma","error":str(exc)}
    if name == "forge.result":
        project = Path(args["project"]).expanduser().resolve()
        return result(project) if project.is_dir() else {"ok": False, "error": f"no project folder at {project}"}
    if name == "forge.refine":
        return refine(args)
    if name == "forge.model3d":
        if not args.get("out") and not args.get("model"):
            from .caller_paths import results_folder
            args = {**args, "out": str(results_folder(service.bus.root, "laya3d"))}
        from .chat_sharing import last_look
        if not args.get("program"):
            _noted(service, _out(args))
        return model3d(args, held=last_look(service.bus.root, "openai"))
    script = root() / "scripts" / "forge.py"
    if not script.is_file():
        return {"ok": False, "error": MISSING}
    if args.get("project") and not Path(args["project"]).expanduser().is_dir():
        return {"ok": False, "error": f"no project folder at {args['project']}"}
    argv = [sys.executable, str(script), *_argv(name, dict(args))]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          timeout=TIMEOUT.get(name, 900), env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **flags)
    out = (done.stdout or "").strip()
    answer = {"ok": done.returncode == 0, "exit": done.returncode, "cl": out if out.startswith("CL 1") else None,
              "output": None if out.startswith("CL 1") else out[-6000:], "error": (done.stderr or "").strip()[-2000:] or None}
    if name in ("forge.manual",) and out.startswith("{"):
        answer["manual"] = json.loads(out)
    if name in ("forge.test", "forge.gate", "forge.fix") and answer["cl"] and done.returncode in (0, 1):
        # A red gate is a measured answer, not a tool failure: the call worked (ok), the artifact is not green yet.
        answer.update(ok=True, green=done.returncode == 0, red=done.returncode == 1)
    return answer
