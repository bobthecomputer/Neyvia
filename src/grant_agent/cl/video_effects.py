"""Source-read-only film observations. Each run publishes its own evidence."""

import json
import time
from pathlib import Path
from uuid import uuid4

SUPPORTED = {
    "video.digest",
    *("neyvia.video." + action for action in ("review", "judge", "contracts", "transcribe", "contact_sheet")),
}


def readonly(name, args):
    return True if name in SUPPORTED else None


def observe(root, name, args):
    from .. import laya_video as video
    from ..video_hyperframes import confine
    from ..scene_core import judge, transcribe

    path = confine(args["path"] if name.endswith(".review") else args["video"], root)
    if not path.is_file():
        raise FileNotFoundError(path)
    started_ns = time.time_ns()
    initial = path.stat()
    output = confine(Path(root or path.parent) / ".neyvia/video-observations" / uuid4().hex, root)
    output.mkdir(parents=True, exist_ok=False)

    def publish(result):
        current = path.stat()
        if (initial.st_size, initial.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
            raise ValueError("Source changed during video observation")
        (output / "result.json").write_text(json.dumps(result), encoding="utf-8")
        manifest = output / "manifest.json"
        files = sorted(p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file())
        manifest.write_text(
            json.dumps({"tool": name, "source": str(path), "files": files, "startedNs": started_ns}),
            encoding="utf-8",
        )
        result = {**result, "manifestPath": str(manifest)}
        if not verified(root, "neyvia." + name, args, result):
            raise RuntimeError("Incomplete video observation")
        return result

    if name == "video.review":
        from ..video_review import preview, review
        with review(root or path.parent, path, output, reset=args.get("reset", False), motion=args.get("motion",False)) as result:
            return preview(publish(result))

    token = video.analysis_cache.set(output)
    try:
        source = {"video": str(path), "brief": args.get("brief"), "speech": args.get("speech", "auto")}
        if isinstance(source["brief"], str) and source["brief"]:
            source["brief"] = str(confine(source["brief"], root))
        if args.get("project"):
            source["project"] = str(confine(args["project"], root))
        if name == "video.contact_sheet":
            extension = Path(args["out"]).suffix.lower()
            if extension not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise ValueError("Choose a PNG, JPEG or WebP contact sheet")
            sheet = output / ("sheet" + extension)
            video.contact_sheet(path, sheet, count=args.get("count", 24))
            result = {"ok": True, "sheet": str(sheet)}
        elif name == "video.contracts":
            from ..video_contracts import outcome

            result = outcome(source)
        else:
            from ..laya_glance import load_calibration, REPO

            source["glanceUnavailable"] = load_calibration(REPO) is None
            if name == "video.transcribe":
                source["manifestPath"] = str(output / "manifest.json")
            scene = transcribe("video", source)
            result = (
                scene
                if name == "video.transcribe"
                else {
                    "verdict": judge(scene, record=False),
                    "sceneSha256": scene["sha256"],
                    "metrics": scene.get("metrics"),
                }
            )
            if name == "video.judge" and source["glanceUnavailable"]:
                result = {
                    **result,
                    "complete": False,
                    "unobserved": [
                        "UI glance predicates require current OCR calibration. The measured film findings are partial."
                    ],
                }
        return publish(result)
    finally:
        video.analysis_cache.reset(token)


def verified(root, name, args, result, started_ns=0):
    from ..video_hyperframes import confine

    manifest = Path(result["manifestPath"])
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data["startedNs"] < started_ns:
        return False
    if name == "video.digest":
        from ..video_tools import VIDEO_DIGEST_SCHEMA, _sha256

        folder = Path(result["outputDir"])
        source = (Path(root) / args["path"]).resolve()
        files = [*data["frames"], *data["sceneFrames"], data["storyboard"]]
        files.extend(
            {"path": r["selectedPath"], "sha256": r["selectedSha256"]} for r in data["selectedFrames"]
        )
        files.extend(row for row in (data["audio"], data["transcription"]) if row.get("path"))
        artifacts = {str(manifest), str(folder / "MODEL_README.md"), *(r["path"] for r in files)}
        return (
            manifest == folder / "video-digest.json"
            and folder.is_relative_to(Path(root).resolve())
            and data["schema"] == VIDEO_DIGEST_SCHEMA
            and Path(data["source"]["path"]) == source
            and data["source"]["sha256"] == _sha256(source)
            and set(result["artifacts"]) == artifacts
            and all(Path(p).resolve().parent == folder and Path(p).is_file() for p in artifacts)
            and all(_sha256(Path(r["path"])) == r["sha256"] for r in files if r.get("sha256"))
        )
    folder = manifest.parent
    source = confine(args["path"] if name.endswith(".review") else args["video"], root)
    if (
        folder.parent != confine(Path(root or source.parent) / ".neyvia/video-observations", root)
        or data["tool"] != name.removeprefix("neyvia.")
        or data["source"] != str(source)
    ):
        return False
    return (
        "result.json" in data["files"]
        and all(
            (folder / p).resolve().is_relative_to(folder) and (folder / p).is_file() for p in data["files"]
        )
        and (name != "neyvia.video.contact_sheet" or (
            Path(result["sheet"]).parent == folder and Path(result["sheet"]).name in data["files"]
        ))
    )


def snapshot_for(protocol, name, args):
    return {"startedNs": time.time_ns()}


def checks_for(protocol, name, args):
    started = snapshot_for(protocol, name, args)["startedNs"]

    def check(arguments, value, before):
        try:
            return verified(protocol.gateway.root, name, arguments, value, started)
        except (KeyError, OSError, TypeError, ValueError):
            return False

    return [{"name": "video-observation-files", "observer": True, "check": check}]
