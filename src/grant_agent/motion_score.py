"""Frame-addressed motion score. Parse the entire transaction before publishing it."""

import json
import math
import re
import shlex
from functools import lru_cache

from PIL import Image, ImageColor, ImageFont

from .video_review import judge_row

FIELDS = {
    "clip": {"src", "color", "offset"},
    "text": {"words", "size", "ink"},
    "sprite": {"src", "cells", "step", "plant", "layout"},
    "audio": {"src", "gain", "offset"},
}
COMMON = {"at", "dur", "layer", "x", "y", "freeze"}
DEFAULT = {"width": 640, "height": 360, "fps": 24, "bpm": 120, "bg": "#111b1b"}
EASE = {"linear", "smooth", "hold", "back"}
STILL_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@lru_cache(maxsize=128)
def source_length(path, stamp, kind):
    """Probe each source revision once, without decoding the timeline on edits."""
    import subprocess
    from .laya_video import tools
    from .subprocess_utils import hidden_windows_subprocess_kwargs

    if kind == "clip" and path.suffix.lower() in STILL_SUFFIXES:
        with Image.open(path) as image:
            image.verify()
        return None
    if path.suffix.lower() not in {
        ".mp4",
        ".mov",
        ".m4v",
        ".mkv",
        ".webm",
        ".avi",
        ".wav",
        ".aif",
        ".aiff",
        ".mp3",
        ".ogg",
        ".flac",
        ".m4a",
        ".aac",
        ".opus",
    }:
        raise ValueError(f"Unsupported motion media file: {path.name}")
    stream = "a:0" if kind == "audio" else "v:0"
    command = [
        tools()["ffprobe"],
        "-v",
        "error",
        "-select_streams",
        stream,
        "-show_entries",
        "stream=duration:format=duration",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(
        command, capture_output=True, timeout=12, **hidden_windows_subprocess_kwargs()
    )
    if result.returncode:
        raise ValueError(f"Unreadable source media: {path.name}")
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise ValueError(f"Missing {stream} stream in {path.name}")
    length = info["streams"][0].get("duration", info.get("format", {}).get("duration"))
    return float(length) if length not in (None, "N/A") else None


def asset(folder, name):
    path = (folder / name).resolve(strict=True)
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError("Media must be a file inside the project")
    return path


@lru_cache(maxsize=64)
def font(size):
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def interval(raw):
    a, b = map(int, raw.split(":"))
    if not 0 <= a < b:
        raise ValueError("Expected half-open frame range start:end")
    return a, b


def options(tokens, allowed):
    values = {}
    for token in tokens:
        k, sep, v = token.partition("=")
        if not sep or k not in allowed or k in values:
            raise ValueError(f"Unknown, missing or repeated field {token}")
        values[k] = v
    return values


def apply(score, script):
    rows = score["items"]
    for i, line in enumerate(script.splitlines(), 1):
        try:
            words = shlex.split(line)
            if not words or words[0].startswith("#"):
                continue
            op, *args = words
            if op == "scene":
                for k, v in options(args, DEFAULT).items():
                    score["scene"][k] = v if k == "bg" else int(v)
                continue
            handle, *args = args
            if not re.fullmatch(r"[a-zA-Z][\w-]{0,62}", handle):
                raise ValueError("Invalid handle")
            if op in FIELDS:
                if handle in rows:
                    raise ValueError("Handle already exists")
                rows[handle] = dict(kind=op, at="0", dur="1", keys={})
                rows[handle].update(options(args, COMMON | FIELDS[op]))
            elif op == "set":
                rows[handle].update(
                    options(args, COMMON | FIELDS[rows[handle]["kind"]])
                )
            elif op == "drop" and not args:
                del rows[handle]
            elif op == "key":
                axis, frame, value, ease = args
                if axis not in ("x", "y") or ease not in EASE or int(frame) < 0:
                    raise ValueError(
                        "Expected key HANDLE x|y FRAME PIXELS linear|smooth|hold|back"
                    )
                rows[handle]["keys"].setdefault(axis, {})[str(int(frame))] = [
                    int(value),
                    ease,
                ]
            elif op == "unkey":
                axis, frame = args
                del rows[handle]["keys"][axis][frame]
            elif op == "cut":
                (end,) = args
                rows[handle]["dur"] = str(int(end))  # length from item start
            else:
                raise ValueError("Unknown instruction or wrong argument count")
        except (ValueError, KeyError) as exc:
            raise ValueError(f"Line {i}: {exc}") from exc


def compile_score(score, folder):
    scene = score["scene"]
    w, h, fps, bpm = (scene[k] for k in ("width", "height", "fps", "bpm"))
    if (
        any(n % 2 or not 16 <= n <= 4096 for n in (w, h))
        or not 1 <= fps <= 120
        or not 1 <= bpm <= 400
    ):
        raise ValueError("Invalid even canvas size, fps or bpm")
    ImageColor.getrgb(scene["bg"])
    resolved = {}

    def resolve(handle, visiting):
        if handle in resolved:
            return resolved[handle]
        if handle in visiting:
            raise ValueError("Timing cycle at " + handle)
        r = score["items"][handle].copy()
        at, dur = r["at"], r["dur"]
        if at.startswith("after:"):
            parent = resolve(at[6:], visiting | {handle})
            start = parent["end"]
        elif at.startswith("beat:"):
            beat = float(at[5:])
            if not 0 <= beat <= 10 * bpm:
                raise ValueError(
                    f"Beat is outside the ten-minute timeline for {handle}"
                )
            start = round(beat * 60 * fps / bpm)
        else:
            start = int(at)
        kind = r["kind"]
        if kind == "audio" and (
            r["keys"] or any(field in r for field in ("x", "y", "freeze"))
        ):
            raise ValueError(
                "Audio items accept gain and offset; pose and freeze belong to visual items"
            )
        length = (
            math.ceil((0.5 + len(r.get("words", "").split()) / 3) * fps)
            if dur == "read" and kind == "text"
            else int(dur)
        )
        if start < 0 or length < 1 or start + length > fps * 600:
            raise ValueError(f"Invalid frame span for {handle}")
        r.update(start=start, end=start + length)
        for k, default in (("x", 0), ("y", 0), ("layer", 0), ("offset", 0)):
            r[k] = int(r.get(k, default))
        if r["offset"] < 0:
            raise ValueError("Negative source offset")
        if "freeze" in r and r["freeze"] != "off":
            if interval(r["freeze"])[1] > length:
                raise ValueError("Freeze exceeds clip")
        if kind == "text":
            if not r.get("words") or not 1 <= int(r.get("size", 32)) <= 512:
                raise ValueError("Text needs words and size 1..512")
            r["size"] = int(r.get("size", 32))
            ImageColor.getrgb(r.get("ink", "white"))
        if kind == "clip" and ("color" in r) == ("src" in r):
            raise ValueError("Clip needs one of src or color")
        if "color" in r:
            ImageColor.getrgb(r["color"])
        if kind in ("audio", "sprite") or "src" in r:
            p = asset(folder, r["src"])
            stat = p.stat()
            r["assetStamp"] = [stat.st_size, stat.st_mtime_ns]
            if kind in ("audio", "clip"):
                seconds = source_length(p, tuple(r["assetStamp"]), kind)
                if seconds is not None and r["offset"] + length > math.ceil(
                    seconds * fps
                ):
                    raise ValueError(f"{handle} exceeds the source duration")
        if kind == "sprite":
            r["cells"], r["step"] = int(r.get("cells", 1)), int(r.get("step", 1))
            layout = r.get("layout", "horizontal")
            if layout not in ("horizontal", "vertical"):
                raise ValueError("Sprite layout must be horizontal or vertical")
            with Image.open(p) as im:
                side = im.width if layout == "horizontal" else im.height
                if r["cells"] < 1 or side % r["cells"] or r["step"] < 1:
                    raise ValueError("Sprite needs equal cells and positive step")
            if r.get("plant", "off") != "off" and interval(r["plant"])[1] > length:
                raise ValueError("Foot contact exceeds sprite duration")
        if kind == "audio":
            r["gain"] = float(r.get("gain", 0))
            if not -96 <= r["gain"] <= 24:
                raise ValueError("Gain outside -96..24 dB")
        for keys in r["keys"].values():
            if any(int(k) >= length for k in keys):
                raise ValueError("Key exceeds item duration")
        resolved[handle] = r
        return r

    for handle in score["items"]:
        resolve(handle, set())
    return resolved


def local_frame(r, frame):
    n = frame - r["start"]
    if r.get("freeze", "off") != "off":
        a, b = interval(r["freeze"])
        if a <= n < b:
            return a
    return n


def position(r, axis, n):
    keys = sorted((int(k), *v) for k, v in r["keys"].get(axis, {}).items())
    a, left = 0, r[axis]
    for b, right, ease in keys:
        if n < b:
            t = (n - a) / (b - a)
            if ease == "smooth":
                t = t * t * (3 - 2 * t)
            elif ease == "hold":
                t = 0
            elif ease == "back":
                t = 1 + (t - 1) ** 2 * (2.70158 * t - 1)
            return round(left + t * (right - left))
        a, left = b, right
    return left


def timeline(scene, rows):
    """Design-time facts only. Decoded media observations belong to video.review."""
    fps, w, h = scene["fps"], scene["width"], scene["height"]
    findings = {}

    def flag(handle, rule, a, b, detail, fix):
        findings[f"{handle}/{rule}/{a}"] = dict(
            handle=handle, rule=rule, frames=[a, b], evidence=detail, fix=fix
        )

    clips = sorted((r["start"], k, r) for k, r in rows.items() if r["kind"] == "clip")
    for a, k, r in clips:
        beat = a * scene["bpm"] / (fps * 60)
        if abs(a - round(round(beat) * fps * 60 / scene["bpm"])) > 1:
            flag(
                k,
                "off-beat",
                a,
                a + 1,
                f"beat {beat:.3f}",
                f"set {k} at=beat:{round(beat)}",
            )
    boundaries = sorted({0} | {r[f] for r in rows.values() for f in ("start", "end")})
    for a, b in zip(boundaries, boundaries[1:]):
        visible = sorted(
            (r["layer"], k)
            for k, r in rows.items()
            if r["kind"] != "audio" and r["start"] <= a < r["end"]
        )
        if not visible and max(ImageColor.getrgb(scene["bg"])) < 12:
            flag("scene", "black", a, b, "empty canvas", "scene bg=#142b29")
        if visible:
            k = visible[-1][1]
            r = rows[k]
            if (
                "color" in r
                and max(ImageColor.getrgb(r["color"])) < 12
                and not (r["x"] or r["y"] or r["keys"])
            ):
                flag(
                    k, "black", a, b, "full-frame black fill", f"set {k} color=#142b29"
                )
    for k, r in rows.items():
        a, b = r["start"], r["end"]
        if r.get("freeze", "off") != "off":
            left, right = interval(r["freeze"])
            flag(
                k,
                "frozen-hold",
                a + left,
                a + right,
                f"{right-left} held source frames",
                f"set {k} freeze=off",
            )
        if r["kind"] == "text":
            x0, y0, x1, y1 = font(r["size"]).getbbox(r["words"], anchor="lt")

            def edges(n):
                x, y = (position(r, d, local_frame(r, n)) for d in ("x", "y"))
                return (
                    ",".join(
                        d
                        for d, hit in zip(
                            ("left", "top", "right", "bottom"),
                            (x + x0 < 0, y + y0 < 0, x + x1 > w, y + y1 > h),
                        )
                        if hit
                    )
                    or "none"
                )

            import itertools

            groups = (
                itertools.groupby(range(a, b), edges)
                if any(r["keys"].values())
                else [(edges(a), range(a, b))]
            )
            for edge, frames in groups:
                frames = list(frames)
                lo, hi = frames[0], frames[-1] + 1
                line = f'text {lo/fps:.5f}-{hi/fps:.5f} {json.dumps(r["words"])} cut={edge}'
                for f in judge_row(line, (a / fps, b / fps, r["words"])):
                    if f["rule"] == "cut-text":
                        pad = max(1, min(w, h) // 20)
                        size = min(
                            r["size"],
                            max(
                                1,
                                int(
                                    r["size"]
                                    * min(
                                        (w - 2 * pad) / max(1, x1 - x0),
                                        (h - 2 * pad) / max(1, y1 - y0),
                                    )
                                ),
                            ),
                        )
                        bounds = font(size).getbbox(r["words"], anchor="lt")
                        limits = {
                            "x": (pad - bounds[0], w - pad - bounds[2]),
                            "y": (pad - bounds[1], h - pad - bounds[3]),
                        }

                        def inside(axis, value):
                            low, high = limits[axis]
                            return max(low, min(high, value))

                        fix = [
                            f"set {k} x={inside('x',r['x'])} y={inside('y',r['y'])} size={size}"
                        ]
                        for axis, track in r["keys"].items():
                            for mark, (v, ease) in track.items():
                                if v != inside(axis, v) or ease == "back":
                                    fix.append(
                                        f"key {k} {axis} {mark} {inside(axis,v)} {('smooth' if ease=='back' else ease)}"
                                    )
                        flag(
                            k,
                            f["rule"],
                            lo,
                            hi,
                            f["evidence"],
                            "\n".join(fix),
                        )
                    else:
                        flag(k, f["rule"], a, b, f["evidence"], f"set {k} dur=read")
        if r["kind"] == "sprite" and r.get("plant", "off") != "off":
            lo, hi = interval(r["plant"])
            # Authored contact is a fixed point on one cel; changing cels needs a tracked landmark.
            for n in range(lo + 1, hi):
                prev, cur = (local_frame(r, a + i) for i in (n - 1, n))
                if prev // r["step"] % r["cells"] == cur // r["step"] % r[
                    "cells"
                ] and any(
                    position(r, d, cur) != position(r, d, prev) for d in ("x", "y")
                ):
                    corrections = []
                    for d in ("x", "y"):
                        track = r["keys"].get(d, {})
                        for mark in track:
                            if lo < int(mark) < hi - 1:
                                corrections.append(f"unkey {k} {d} {mark}")
                        ease = track.get(str(lo), [None, "linear"])[1]
                        corrections.extend(
                            [
                                f"key {k} {d} {lo} {position(r,d,lo)} {ease}",
                                f"key {k} {d} {hi-1} {position(r,d,lo)} hold",
                            ]
                        )
                    fix = "\n".join(corrections)
                    flag(
                        k,
                        "foot-slide",
                        a + n - 1,
                        a + hi,
                        "same planted cel moves in world coordinates",
                        fix,
                    )
                    break
        for axis, keys in r["keys"].items():
            prev_frame, prev_val, prev_speed = 0, r[axis], None
            for n, (val, ease) in sorted(keys.items(), key=lambda kv: int(kv[0])):
                n = int(n)
                if ease == "back" and abs(val - prev_val) > 10:
                    flag(
                        k,
                        "overshoot",
                        a + prev_frame,
                        a + n,
                        "back easing exceeds destination",
                        f"key {k} {axis} {n} {val} smooth",
                    )
                if n > prev_frame:
                    speed = (val - prev_val) / (n - prev_frame)
                    if prev_speed is not None and abs(prev_speed - speed) > 4:
                        rule = (
                            "jitter"
                            if speed * prev_speed < 0 and n - prev_frame <= 3
                            else "timing-spacing"
                        )
                        flag(
                            k,
                            rule,
                            a + prev_frame,
                            a + n,
                            f"{prev_speed:.2f} to {speed:.2f} px/frame",
                            (
                                f"unkey {k} {axis} {prev_frame}"
                                if str(prev_frame) in keys
                                else f"key {k} {axis} {n} {val} smooth"
                            ),
                        )
                    prev_speed = speed
                prev_frame, prev_val = n, val
    for kind in ("clip", "audio", "text"):
        ordered = sorted(
            (r["start"], k, r) for k, r in rows.items() if r["kind"] == kind
        )
        for i, (a, k, r) in enumerate(ordered):
            for _, pk, p in ordered[:i]:
                if p["layer"] != r["layer"] and kind != "text":
                    continue
                if p["end"] > a:
                    end = min(p["end"], r["end"])
                    if kind == "text":

                        def ink(row, frame):
                            x, y = (
                                position(row, axis, local_frame(row, frame))
                                for axis in ("x", "y")
                            )
                            l, t, right, bottom = font(row["size"]).getbbox(
                                row["words"], anchor="lt"
                            )
                            return (x + l, y + t, x + right, y + bottom)

                        def intersects(frame):
                            l, t, right, bottom = ink(p, frame)
                            x, y, x2, y2 = ink(r, frame)
                            return max(l, x) < min(right, x2) and max(t, y) < min(
                                bottom, y2
                            )

                        import itertools

                        groups = (
                            itertools.groupby(range(a, end), intersects)
                            if p["keys"] or r["keys"]
                            else [(intersects(a), range(a, end))]
                        )
                        for overlap, frames in groups:
                            if overlap:
                                frames = list(frames)
                                flag(
                                    k,
                                    "overlap",
                                    frames[0],
                                    frames[-1] + 1,
                                    f"text intersects {pk}",
                                    f"set {k} at=after:{pk}",
                                )
                        continue
                    flag(
                        k,
                        "overlap",
                        a,
                        end,
                        f"same {kind} layer as {pk}",
                        f"set {k} at=after:{pk}",
                    )
                if (
                    kind == "audio"
                    and p["end"] == a
                    and abs(r["gain"] - p["gain"]) >= 6
                ):
                    flag(
                        k,
                        "level-jump",
                        a,
                        a + 1,
                        f"gain {p['gain']} to {r['gain']} dB",
                        f"set {k} gain={p['gain']}",
                    )
    return findings
