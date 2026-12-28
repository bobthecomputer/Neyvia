"""CL observers reopen the published score, strip or MP4 inside its project."""

import json
from pathlib import Path

from ..motion_tools import NAMES

SUPPORTED = {"neyvia." + k for k in NAMES}


def readonly(name, args):
    if name in SUPPORTED:
        return name == "neyvia.motion.inspect"


def snapshot_for(protocol, name, args):
    return {}


def checks_for(protocol, name, args):
    from ..motion_edit import digest, project

    def check(arguments, value, previous):
        folder = project(protocol.gateway.root, arguments["project"])
        if name.endswith(".edit"):
            return digest(
                json.loads((folder / "motion.json").read_bytes())
            ) == value.get("revision")
        if name.endswith(".preview"):
            from PIL import Image

            path = Path(value["image"]).resolve(strict=True)
            scene = json.loads((folder / "motion.json").read_bytes())["scene"]
            with Image.open(path) as im:
                im.verify()
                return path.parent == folder / ".motion-cache" and im.size == (
                    scene["width"] * len(value["frames"]),
                    scene["height"],
                )
        if name.endswith(".export"):
            import subprocess
            from ..subprocess_utils import hidden_windows_subprocess_kwargs

            path = Path(value["video"]).resolve(strict=True)
            if path.parent != folder:
                return False
            output = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=nb_frames",
                    "-of",
                    "csv=p=0",
                    str(path),
                ],
                timeout=15,
                **hidden_windows_subprocess_kwargs(),
            )
            return int(output.strip()) == value["frames"]
        return False

    return [
        dict(
            name="motion-artifact",
            observer=True,
            effect=True,
            subjectKey=name + ":" + args["project"],
            expectation="Reopened score revision, full-size PNG, or encoded frame count matches the receipt.",
            check=check,
        )
    ]
