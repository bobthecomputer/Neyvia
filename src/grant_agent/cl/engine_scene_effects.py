"""Read back the candidate's source, engine file and optional Forma render."""

import hashlib
import json
from pathlib import Path

SUPPORTED = {"neyvia.roblox.scene_build", "neyvia.unity.scene_build"}
READS = {"neyvia.roblox.scene_eval", "neyvia.unity.scene_eval"}


def readonly(name, args):
    if name in READS:
        return True
    if name in SUPPORTED:
        return False
    return None


def snapshot_for(protocol, name, args):
    return None


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        try:
            out = Path(arguments["out"]).expanduser()
            if not out.is_absolute():
                from ..neyvia_gamedev import project_path

                out = project_path(protocol.gateway.root, out, new=True)
            scene = out / (
                "place.rbxlx" if ".roblox." in name else "Assets/Scenes/Main.unity"
            )
            if not (
                value["ok"]
                and Path(value["scene"]).resolve() == scene.resolve()
                and (out / "scene.cl").read_text(encoding="utf-8")
                == arguments["program"].replace("\r\n", "\n")
                and hashlib.sha256(scene.read_bytes()).hexdigest() == value["sha256"]
            ):
                return False
            if arguments.get("render"):
                receipt = json.loads(
                    (out / "preview/receipt.json").read_text(encoding="utf-8")
                )
                return (
                    hashlib.sha256((out / "preview/view.png").read_bytes()).hexdigest()
                    == receipt["files"]["view.png"]
                )
            return True
        except (KeyError, OSError, TypeError, ValueError):
            return False

    return [
        {
            "name": "scene-files-match",
            "subjectKey": name + ":" + str(args.get("out", "")),
            "observer": True,
            "effect": True,
            "deferred": False,
            "subject": dict(args),
            "observerTool": name.replace("_build", "_eval"),
            "expectation": "Native scene and optional preview match the published hashes",
            "check": verify,
        }
    ]
