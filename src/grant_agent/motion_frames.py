"""One CPU compositor for requested stills and the delivery stream."""

import hashlib
import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from .motion_score import STILL_SUFFIXES, asset, font, local_frame, position
from .subprocess_utils import hidden_windows_subprocess_kwargs


def executable():
    from .motion_review import ffmpeg

    path = ffmpeg()
    if not path:
        raise RuntimeError("FFmpeg is required for video sources and export")
    return path


def active(rows, frame):
    return sorted(
        (
            (k, r)
            for k, r in rows.items()
            if r["start"] <= frame < r["end"] and r["kind"] != "audio"
        ),
        key=lambda item: (item[1]["layer"], item[0]),
    )


@lru_cache(maxsize=12)
def bitmap(path, stamp):
    with Image.open(path) as image:
        return image.convert("RGBA")


@lru_cache(maxsize=6)
def scaled_bitmap(path, stamp, size):
    return bitmap(path, stamp).resize(size, Image.Resampling.LANCZOS)


class Compositor:
    def __init__(self, folder, scene, rows):
        self.folder, self.scene, self.rows = folder, scene, rows
        self.size = scene["width"], scene["height"]
        self.streams = {}
        self.paths = {
            r["src"]: asset(folder, r["src"]) for r in rows.values() if "src" in r
        }

    def close(self):
        for proc, _ in self.streams.values():
            proc.kill()
            proc.stdout.close()
            proc.wait(timeout=5)
        self.streams.clear()

    def video(self, k, path, index):
        size = self.size
        proc, last = self.streams.get(k, (None, -1))
        if not proc or index != last + 1:
            if proc:
                proc.kill()
                proc.stdout.close()
                proc.wait(timeout=5)
            fps = self.scene["fps"]
            cmd = [
                executable(),
                "-v",
                "error",
                "-nostdin",
                "-threads",
                "1",
                "-ss",
                str(index / fps),
                "-i",
                str(path),
                "-an",
                "-threads",
                "1",
                "-vf",
                f"fps={fps},scale={size[0]}:{size[1]}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ]
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, **hidden_windows_subprocess_kwargs()
            )
        self.streams[k] = proc, index
        data = proc.stdout.read(size[0] * size[1] * 3)
        if len(data) != size[0] * size[1] * 3:
            raise ValueError(f"{k}: no decoded picture at source frame {index}")
        return Image.frombytes("RGB", size, data)

    def paint(self, frame):
        im = Image.new("RGB", self.size, self.scene["bg"])
        for k, r in active(self.rows, frame):
            n = local_frame(r, frame)
            xy = tuple(position(r, d, n) for d in ("x", "y"))
            if r["kind"] == "text":
                ImageDraw.Draw(im).text(
                    xy,
                    r["words"],
                    font=font(r["size"]),
                    fill=r.get("ink", "white"),
                    anchor="lt",
                )
            elif "color" in r:
                im.paste(r["color"], (*xy, xy[0] + im.width, xy[1] + im.height))
            else:
                path = self.paths[r["src"]]
                if r["kind"] == "sprite" or path.suffix.lower() in STILL_SUFFIXES:
                    img = bitmap(path, tuple(r["assetStamp"]))
                    if r["kind"] == "sprite":
                        cell = n // r["step"] % r["cells"]
                        if r.get("layout") == "vertical":
                            h = img.height // r["cells"]
                            img = img.crop((0, cell * h, img.width, (cell + 1) * h))
                        else:
                            w = img.width // r["cells"]
                            img = img.crop((cell * w, 0, (cell + 1) * w, img.height))
                    else:
                        img = scaled_bitmap(path, tuple(r["assetStamp"]), self.size)
                    im.paste(img, xy, img)
                else:
                    im.paste(self.video(k, path, n + r["offset"]), xy)
        return im

    def preview(self, frames):
        # Key the painted values. Moving a later key leaves earlier stills reusable.
        state = []
        for f in frames:
            layers = []
            for _, r in active(self.rows, f):
                n = local_frame(r, f)
                xy = [position(r, axis, n) for axis in ("x", "y")]
                sample = None
                if r["kind"] == "sprite":
                    sample = n // r["step"] % r["cells"]
                elif (
                    r.get("src") and Path(r["src"]).suffix.lower() not in STILL_SUFFIXES
                ):
                    sample = n + r["offset"]
                fields = {
                    k: r[k]
                    for k in (
                        "kind",
                        "src",
                        "assetStamp",
                        "words",
                        "size",
                        "ink",
                        "cells",
                        "layout",
                        "color",
                    )
                    if k in r
                }
                layers.append([xy, sample, fields])
            state.append(layers)
        key = hashlib.sha256(
            json.dumps(
                [3, self.size, self.scene["bg"], self.scene["fps"], state],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        folder = self.folder / ".motion-cache"
        folder.mkdir(exist_ok=True)
        path = folder / (key + ".png")
        hit = path.exists()
        if not hit:
            sheet = Image.new("RGB", (self.size[0] * len(frames), self.size[1]))
            for i, f in enumerate(frames):
                sheet.paste(self.paint(f), (i * self.size[0], 0))
            with tempfile.NamedTemporaryFile(
                dir=folder, suffix=".png", delete=False
            ) as tmp:
                temporary = Path(tmp.name)
            try:
                sheet.save(temporary)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return dict(image=str(path), frames=frames, cached=hit)

    def export(self, output, length):
        fps = self.scene["fps"]
        cmd = [
            executable(),
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{self.size[0]}x{self.size[1]}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
        ]
        filters, labels = [], []
        for r in self.rows.values():
            if r["kind"] != "audio":
                continue
            idx = len(labels) + 1
            cmd += [
                "-ss",
                str(r["offset"] / fps),
                "-t",
                str((r["end"] - r["start"]) / fps),
                "-i",
                str(asset(self.folder, r["src"])),
            ]
            filters.append(
                f"[{idx}:a]aresample=48000,volume={r['gain']}dB,adelay={round(r['start']*48000/fps)}S:all=1[a{idx}]"
            )
            labels.append(f"[a{idx}]")
        if labels:
            filters.append(
                "".join(labels) + f"amix=inputs={len(labels)}:normalize=0[a]"
            )
            cmd += ["-filter_complex", ";".join(filters), "-map", "[a]", "-c:a", "aac"]
        cmd += [
            "-map",
            "0:v",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-t",
            str(length / fps),
        ]
        with tempfile.NamedTemporaryFile(
            dir=output.parent, suffix=".mp4", delete=False
        ) as tmp:
            temporary = Path(tmp.name)
        try:
            with subprocess.Popen(
                cmd + [str(temporary)],
                stdin=subprocess.PIPE,
                **hidden_windows_subprocess_kwargs(),
            ) as proc:
                try:
                    for n in range(length):
                        proc.stdin.write(self.paint(n).tobytes())
                    proc.stdin.close()
                    if proc.wait(timeout=60):
                        raise RuntimeError("FFmpeg failed to export")
                finally:
                    if proc.poll() is None:
                        proc.kill()
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        return dict(video=str(output), frames=length, fps=fps)
