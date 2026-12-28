"""Compact headless editor registered on the shared native tool gateway."""

import copy
import hashlib
import json
import time
from pathlib import Path

from .durability import atomic_write_json
from .manual_state import changes
from .motion_frames import Compositor
from .motion_score import DEFAULT, apply, compile_score, timeline
from .resource_admission import host_lock


def project(root, name):
    root = Path(root).resolve()
    folder = (root / name).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("Motion project must be inside the workspace")
    for child in ("motion.json", ".motion.guard", ".motion-cache"):
        if (folder / child).resolve().parent != folder or (folder / child).is_symlink():
            raise ValueError("Unexpected project file link")
    return folder


def digest(score):
    return hashlib.sha256(json.dumps(score, sort_keys=True).encode()).hexdigest()


def touched_ranges(before, after, canvas_changed):
    """Local overrides dirty their own interval; timing or media changes dirty both spans."""
    from .motion_score import interval

    dirty = set()
    for k in before.keys() | after.keys():
        old, new = before.get(k), after.get(k)
        if old == new and not canvas_changed:
            continue
        if old and new and not canvas_changed:
            fields = {f for f in old.keys() | new.keys() if old.get(f) != new.get(f)}
            if fields <= {"freeze", "plant"}:
                for row in (old, new):
                    for field in fields:
                        if row.get(field, "off") != "off":
                            a, b = interval(row[field])
                            dirty.add((row["start"] + a, row["start"] + b))
                continue
            if fields == {"keys"}:
                for axis in old["keys"].keys() | new["keys"].keys():
                    left, right = old["keys"].get(axis, {}), new["keys"].get(axis, {})
                    marks = sorted({int(n) for n in left.keys() | right.keys()})
                    for i, n in enumerate(marks):
                        if left.get(str(n)) != right.get(str(n)):
                            a = marks[i - 1] if i else 0
                            b = (
                                marks[i + 1] + 1
                                if i + 1 < len(marks)
                                else new["end"] - new["start"]
                            )
                            dirty.add((new["start"] + a, new["start"] + b))
                continue
        dirty.update((r["start"], r["end"]) for r in (old, new) if r)
    return [list(span) for span in sorted(dirty)]


def call(root, name, args):
    if name != "motion.export":
        return _call(root, name, args)
    from .kept_files import around

    folder = project(root, args["project"])
    dest = (folder / args.get("output", "motion.mp4")).resolve()
    if dest.parent != folder:
        return _call(root, name, args)  # it refuses this place itself
    return around([dest, dest.with_suffix(".motion-export.json")], lambda: _call(root, name, args))


def _call(root, name, args):
    started = time.perf_counter()
    folder = project(root, args["project"])
    path = folder / "motion.json"
    if name != "motion.edit" and not path.is_file():
        raise FileNotFoundError(path)
    folder.mkdir(exist_ok=True, parents=True)
    with host_lock(folder / ".motion.guard"):
        old = (
            json.loads(path.read_bytes())
            if path.exists()
            else dict(scene=DEFAULT.copy(), items={})
        )
        if name == "motion.edit":
            score = copy.deepcopy(old)
            apply(score, args["lines"])
            resolved = compile_score(score, folder)
            found = timeline(score["scene"], resolved)
            old_rows = old.get("timeline", {})
            patch = (
                changes(old_rows, resolved, "/timeline")
                + changes(old.get("findings", {}), found, "/findings")
                + changes(old["scene"], score["scene"], "/scene")
            )
            dirty = touched_ranges(old_rows, resolved, old["scene"] != score["scene"])
            score.update(timeline=resolved, findings=found, touched=dirty)
            atomic_write_json(path, score)
            return dict(
                ok=True,
                patch=patch,
                touched=dirty,
                revision=digest(score),
                ms=round(1000 * (time.perf_counter() - started), 2),
            )
        rows = compile_score(old, folder)
        scene = old["scene"]
        length = max((r["end"] for r in rows.values()), default=0)
        if name == "motion.inspect":
            if args.get("handle"):
                k = args["handle"]
                return dict(
                    handle=k,
                    item=rows[k],
                    findings=[f for f in old["findings"].values() if f["handle"] == k],
                )
            return dict(
                scene=scene,
                frames=length,
                timeline={
                    k: [r["kind"], r["start"], r["end"]] for k, r in rows.items()
                },
                findings=old["findings"],
                revision=digest(old),
            )
        if not length:
            raise ValueError("Empty composition")
        comp = Compositor(folder, scene, rows)
        try:
            if name == "motion.preview":
                spans = old["touched"]
                frames = args.get(
                    "frames", sorted({min(length - 1, a) for a, b in spans})[:8] or [0]
                )
                if not 1 <= len(frames) <= 8 or any(
                    type(n) != int or not 0 <= n < length for n in frames
                ):
                    raise ValueError(
                        f"Choose one to eight frame numbers in 0..{length-1}"
                    )
                receipt = comp.preview(frames)
                from PIL import Image

                with Image.open(receipt["image"]) as sheet:
                    observations = []
                    cells = []
                    for i, n in enumerate(frames):
                        w, h = comp.size
                        cell = sheet.crop((i * w, 0, (i + 1) * w, h))
                        maximum = max(v for _, v in cell.getextrema())
                        if maximum < 12:
                            observations.append(
                                dict(
                                    rule="black", frames=[n, n + 1], maxChannel=maximum
                                )
                            )
                        cells.append(cell)
                    if len(frames) >= 3 and frames == list(
                        range(frames[0], frames[-1] + 1)
                    ):
                        import numpy as np
                        from .motion_review import review_frames

                        fps = scene["fps"]
                        verdict = review_frames(
                            dict(
                                frames=np.stack(cells),
                                times=np.array(frames) / fps,
                                width=w,
                                height=h,
                                duration=len(frames) / fps,
                            )
                        )
                        observations.extend(verdict["findings"])
                return dict(
                    ok=True,
                    **receipt,
                    pixelFindings=observations,
                    timelineFindings=[
                        f
                        for f in old["findings"].values()
                        if any(f["frames"][0] <= n < f["frames"][1] for n in frames)
                    ],
                )
            if name == "motion.export":
                dest = (folder / args.get("output", "motion.mp4")).resolve()
                if (
                    dest.parent != folder
                    or dest.suffix.lower() != ".mp4"
                    or any(
                        r.get("src") and (folder / r["src"]).resolve() == dest
                        for r in rows.values()
                    )
                ):
                    raise ValueError("Choose a project MP4 distinct from all inputs")
                from .video_tools import _sha256

                result = comp.export(dest, length)
                companion = dest.with_suffix(".motion-export.json")
                atomic_write_json(
                    companion,
                    dict(
                        schema="neyvia.motion-export.v1",
                        sha256=_sha256(dest),
                        scene=scene,
                        items=rows,
                        findings=timeline(scene, rows),
                    ),
                )
                return dict(ok=True, **result, score=str(companion))
            raise ValueError(name)
        finally:
            comp.close()


def main():
    """Keep codecs and fonts warm across JSONL calls on standard input."""
    import argparse
    import sys
    from .motion_tools import NAMES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    root = parser.parse_args().root.resolve(strict=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            name = request["tool"].removeprefix("neyvia.")
            if name not in NAMES:
                raise ValueError("Unknown motion tool")
            result = call(root, name, request["arguments"])
        except (ValueError, KeyError, OSError, RuntimeError, TypeError) as error:
            result = dict(ok=False, error=str(error))
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
