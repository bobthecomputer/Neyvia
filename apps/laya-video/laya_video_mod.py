"""LAYA video mod: brief -> first draft -> judge -> guarded improve -> master, plus A/B taste votes.

Thin wrappers over grant_agent.laya_video and the shared Scene core; no second judge.
Projects stay inside the workspace (or the video runs folder), like every other video tool.
"""
import json
import tempfile
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parent / "briefs/example.cl"


def _folder(path, root):
    from grant_agent.video_hyperframes import confine
    return confine(path, root)


def _brief(path, root):
    """The person's brief, or the included one for the word "example"."""
    from grant_agent import laya_video as V
    if path == "example":
        return V.read_brief(EXAMPLE)
    return V.read_brief(path if Path(path).expanduser().is_absolute() else _folder(path, root))


def draft(args, *, root):
    from grant_agent import laya_video as V
    out, brief = _folder(args["out"], root), _brief(args["brief"], root)
    edl = V.assemble(brief, V.capture_index(brief["spec"]["sources"]), out_dir=out, replace=args.get("replace") is True)
    kept = next((str(out / note["previous"]) for note in edl.get("notes", []) if note.get("previous")), None)
    return {"ok": True, "project": str(out), "shots": len(edl["shots"]), "captions": len(edl["captions"]),
            "seconds": V.total_seconds(edl), **({"previousCut": kept} if kept else {})}


def inspect(args, *, root):
    """`complete` is true only when every predicate was decided; `unobserved` says what was not looked at."""
    from grant_agent import scene_core
    source = {"project": str(_folder(args["project"], root)), "quality": args.get("quality", "preview"), "root": root}
    scene = scene_core.transcribe("video", source)
    verdict = scene_core.judge(scene, record=False)
    return {"ok": True, "render": source["_latest"]["mp4"], "findings": verdict["findings"], "complete": verdict["complete"],
            "unknown": verdict["unknown"], "unobserved": scene["unobserved"],
            "admitted": verdict["admitted"], "video": next(n for n in scene["nodes"] if n["id"] == "video")["measurements"],
            "sceneSha256": scene["sha256"]}


def improve(args, *, root):
    """One or more guarded rounds; each keeps a fix only on a strict finding reduction. A shot that got another
    picture (swapped) or was taken out of the film (dropped) is named in its round."""
    from grant_agent import laya_video as V
    done = V.improve_cut(_folder(args["project"], root), root, {}, max_rounds=int(args.get("rounds", 8)), max_seconds=float(args.get("maxSeconds", 300)),
                         only=args.get("allowedFixes"), log=lambda *_: None)
    if done["failures"] and not done["rounds"]:
        raise RuntimeError(done["failures"][-1]["error"])
    rounds = [{"action": row["action"], "status": row["status"], "receipt": row["receipt"], "findings": row["findingsAfter"],
               **{key: row[key] for key in ("swapped", "dropped") if key in row}} for row in done["rounds"]]
    return {"ok": True, "rounds": rounds, "unobserved": done["unobserved"], **({"failures": done["failures"]} if done["failures"] else {})}


def vote(args, *, root):
    """The person's A/B vote between two judged cuts becomes two personal episodes."""
    from grant_agent import laya_video as V, scene_core
    if not args.get("user"):
        raise ValueError("A taste vote needs the voting user")
    scenes = [scene_core.transcribe("video", {"project": str(_folder(args[k], root)), "root": root}) for k in ("a", "b")]
    rows = V.vote(root, scenes[0], scenes[1], args["winner"], user=args["user"], reason=args.get("reason") or "A/B taste vote",
                  source="vote:" + args.get("voteId", scenes[0]["sha256"][:12] + "-" + scenes[1]["sha256"][:12]))
    return {"ok": True, "episodes": rows}


def verify(args, *, root):
    """Draft the included example in a temporary folder and check the cut against its brief. The page is checked too
    when its two parts are here; rendering is not tried, and the tools it still needs are named."""
    from grant_agent import laya_video as V
    brief = V.read_brief(EXAMPLE)
    story, length = brief["spec"]["story"], brief["spec"]["length"]
    found = V.tools()
    with tempfile.TemporaryDirectory(prefix="laya-video-") as folder:
        edl = V.assemble(brief, V.capture_index(brief["spec"]["sources"]), out_dir=folder)
        shots = [s for s in edl["shots"] if s["kind"] == "capture"]
        checks = {"every beat has its picture": [s["surface"] for s in shots] == [b["surface"] for b in story] and all(Path(s["capture"]).is_file() for s in shots),
                  "every line is a caption": [c["text"] for c in edl["captions"]] == [b["caption"] for b in story],
                  "every required picture is in": set(brief["spec"]["must"]) <= {s["surface"] for s in shots},
                  "the length fits the brief": length["min"] <= V.total_seconds(edl) <= length["max"],
                  "the cut is on disk": json.loads((Path(folder) / "edl.json").read_text(encoding="utf-8")) == edl}
        if found["gsap"] and found["font"]:
            V.compile_project(edl, Path(folder) / "page", scale=1 / 3, fps=12)
            page = (Path(folder) / "page/index.html").read_text(encoding="utf-8")
            checks["the page holds every caption"] = all(b["caption"] in page for b in story)
    missing = [V.HOW_TO_ADD[name][0] for name, path in found.items() if not path]
    return {"passed": all(checks.values()), "checks": [{"name": name, "passed": ok} for name, ok in checks.items()],
            "canRender": not missing, "missing": missing}
