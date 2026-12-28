"""Sound timeline navigation, picture alignment and local CL judgement."""

from bisect import bisect_left
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import uuid

import numpy as np
from PIL import Image

from . import scene_core
from .laya_video import tools

MANUAL = Path(__file__).resolve().parents[2] / "manuals/cl/ears.cl"


def cuts(changes, blacks):
    return [
        i
        for i in range(1, len(changes))
        if blacks[i] != blacks[i - 1] or changes[i] > max(8, 4 * np.median(changes[max(1, i - 8) : i + 9]))
    ]


def picture_joins(path, deadline):
    from .perception_video import stream

    status = {}
    stamps, changes, blacks = [], [], []
    previous = None
    for window in stream(path, status=status, seconds=max(0.01, deadline - time.monotonic()), max_width=160):
        for frame, stamp in zip(window["frames"], window["times"]):
            gray = np.asarray(
                Image.fromarray(frame).resize((160, 90), Image.Resampling.BOX).convert("L"), dtype=np.int16
            )
            stamps.append(float(stamp))
            changes.append(float(np.abs(gray - previous).mean()) if previous is not None else 0)
            blacks.append(gray.max() < 12)
            previous = gray
    if not status["complete"]:
        raise RuntimeError(status["unobserved"] or "Incomplete picture decode")
    return stamps, cuts(changes, blacks)


def align(stamps, joins, hits, add):
    def nearest(values, t):
        i = bisect_left(values, t)
        return min(values[max(0, i - 1) : i + 1], key=lambda v: abs(v - t))

    join_times = [stamps[i] for i in joins]
    for t in hits:
        detail = f"nearestJoin={nearest(join_times, t):.3f}" if joins else ""
        add("hit", t, detail=detail)
    for i in joins:
        at = stamps[i]
        if not hits:
            add("join", at)
            continue
        hit = nearest(hits, at)
        frame = nearest(stamps, hit)
        frames = i - bisect_left(stamps, frame)
        add("join", at, detail=f"nearestHit={hit:.3f} offsetFrames={frames:+d}")
        # A nearby accent is a candidate edit point. A distant sound has no implied sync.
        if abs(at - hit) <= 0.125 and abs(frames) >= 2:
            add("off-beat", at, detail=f"join by {frames:+d} frames hit={hit:.3f} candidate")


def span(line):
    match = re.match(r"\S+ (-?\d+\.\d+)(?:-(-?\d+\.\d+))?", line)
    a = float(match[1])
    return a, float(match[2]) if match[2] else a


def judge(timeline):
    rules = [
        json.loads(line[14:])
        for line in MANUAL.read_text(encoding="utf-8").splitlines()
        if line.startswith("-- @predicate ")
    ]
    nodes = []
    for key, line in timeline.items():
        kind = line.split()[0]
        if kind == "clip":
            facts = {"railSamples": int(re.search(r"railSamples=(\d+)", line)[1])}
        elif kind == "mask":
            facts = {"overDb": float(re.search(r"by ([\d.]+)dB", line)[1])}
        elif kind == "off-beat":
            facts = {"framesApart": abs(int(re.search(r"by ([+-]\d+) frames", line)[1]))}
        elif kind == "dropout":
            begin, end = span(line)
            facts = {"seconds": round(end - begin, 3)}
        else:
            continue
        nodes.append({"id": key, "kind": kind, "measurements": facts, "attributes": {"line": line}})
    findings = {}
    for start in range(0, len(nodes), 2000):
        scene = scene_core.normalize("ears", {"nodes": nodes[start : start + 2000]})
        for row in scene_core.judge(scene, rules, record=False)["findings"]:
            findings[row["node"]] = row
    return findings


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def detail(path, observation, event, view, folder, seek=None):
    state = observation["state"]
    line = state["timeline"].get(event)
    if not line or view not in {"words", "clip", "spectrogram"}:
        raise ValueError("Choose an event from this observation and words, clip or spectrogram")
    a, b = span(line)
    coverage = state["coverage"]
    first = coverage["start"]
    if seek is not None and not a <= seek <= b:
        raise ValueError("Select a time inside the event")
    at = a if seek is None else seek
    start = max(first, at - 0.25)
    end = min(first + coverage["duration"], start + 8, max(at + 0.5, b + 0.25))
    result = {"event": event, "line": line, "view": view, "start": start, "end": end}
    if view == "words":
        result["words"] = [
            s
            for s in state["timeline"].values()
            if s.startswith("word ") and span(s)[0] < end and span(s)[1] > start
        ]
        result["engine"] = coverage["speech"]
        return result
    if digest(path) != coverage["sha256"]:
        raise ValueError("Audio changed since this observation; observe the edit first")
    folder.mkdir(parents=True, exist_ok=True)
    suffix = ".wav" if view == "clip" else ".png"
    target = folder / (uuid.uuid4().hex + suffix)
    cmd = [tools()["ffmpeg"], "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", str(path)]
    trim = f"asetpts=PTS-STARTPTS,atrim=start={start-first}:end={end-first},asetpts=PTS-STARTPTS"
    if view == "clip":
        cmd += ["-map", "0:a:0", "-af", trim, "-c:a", "pcm_f32le"]
    else:
        cmd += [
            "-filter_complex",
            f"[0:a:0]{trim},showspectrumpic=s=768x256:legend=0:scale=log[v]",
            "-map",
            "[v]",
            "-frames:v",
            "1",
        ]
    try:
        subprocess.run(
            cmd + [str(target)],
            check=True,
            timeout=40,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if digest(path) != coverage["sha256"]:
            raise ValueError("Audio changed while reading detail")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {**result, "path": str(target), "bytes": target.stat().st_size}


def stem_levels(path, stream, deadline):
    """Mean-square level per 100 ms of the delivered channels, including mono."""
    channels = int(stream["channels"])
    import threading

    command = [
        tools()["ffmpeg"],
        "-v",
        "error",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(path),
        "-map",
        f"0:{int(stream['index'])}",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "pipe:1",
    ]
    levels = []
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        timer = threading.Timer(max(0.01, deadline - time.monotonic()), process.kill)
        timer.start()
        try:
            while block := process.stdout.read(1600 * channels * 4):
                levels.append(float(np.mean(np.frombuffer(block, "<f4") ** 2)))
            if process.wait():
                raise RuntimeError("Stem level decode failed")
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
    return np.asarray(levels)


def mix(path, streams, primary, deadline, offset, add, stereo, words, labels):
    from scipy.ndimage import binary_closing, find_objects, label

    titles = {"music": "music", "score": "music", "speech": "speech", "dialogue": "speech", "voice": "speech"}
    stems = {}
    for stream in streams:
        tags = stream.get("tags", {})
        name = titles.get((tags.get("title") or tags.get("handler_name", "")).strip().lower())
        if stream is not primary and stream["codec_type"] == "audio" and name:
            stems[name] = stream
    if stems.keys() != {"speech", "music"}:
        return stereo_mix(stereo, words, labels, offset, add)
    levels = {}
    for role, stream in stems.items():
        power = stem_levels(path, stream, deadline)
        delta = float(stream.get("start_time", 0)) - float(primary.get("start_time", 0))
        start = round(delta * 10)
        levels[role] = np.pad(power[max(0, -start) :], (max(0, start), 0))
    n = min(map(len, levels.values()))
    voice, bed = levels["speech"][:n], levels["music"][:n]
    active = voice > 1e-6
    runs = binary_closing(np.pad(active, 3), structure=np.ones(3))[3:-3]
    for (part,) in find_objects(label(runs)[0]):
        a, b = part.start, part.stop
        if b - a < 3 or not np.any(bed[part] > 1e-6):
            continue
        ratio = 10 * np.log10(max(1e-14, np.mean(bed[part])) / np.mean(voice[part]))
        if ratio >= 3:
            add("mask", offset + a / 10, offset + b / 10, f"music over speech by {ratio:.1f}dB (stem RMS)")
        before = bed[max(0, a - 10) : a]
        if len(before) and np.mean(before) > 1e-6:
            change = 10 * np.log10(max(1e-14, np.mean(bed[part])) / np.mean(before))
            add(
                "duck",
                offset + a / 10,
                offset + b / 10,
                ("present" if change <= -3 else "missing") + f" bedChange={change:+.1f}dB",
            )
    return "embedded speech and music stems; 100 ms RMS, duck compared with preceding second"


def stereo_mix(stereo, words, labels, offset, add):
    """Estimate a centered voice only when flanking music has a stable mid/side ratio."""
    if not stereo or not words:
        return "unknown: no isolated stems or measurable stereo speech interval"
    power = np.asarray(stereo)
    phrases = []
    for a, b, _ in words:
        if phrases and a <= phrases[-1][1] + 0.45:
            phrases[-1][1] = max(b, phrases[-1][1])
        else:
            phrases.append([a, b])
    measured = 0
    for start, end in phrases:
        a, b = max(0, int(start * 10)), min(len(power), int(np.ceil(end * 10)))
        if b - a < 5 or a < 8 or b + 8 > len(power):
            continue
        if any(v != "music" for v in labels[a - 8 : b + 8]):
            continue
        before, during, after = [np.mean(x, axis=0) for x in (power[a - 8 : a], power[a:b], power[b : b + 8])]
        if min(before[1], during[1], after[1]) < 1e-6:
            continue
        left, right = before[0] / before[1], after[0] / after[1]
        if min(left, right) < 0.02 or abs(10 * np.log10(left / right)) > 1:
            continue
        ratio = (left + right) / 2
        voice = during[0] - ratio * during[1]
        bed = (1 + ratio) * during[1]
        if voice < max(1e-6, bed * 0.1, 2 * abs(left - right) * during[1]):
            continue
        measured += 1
        db = 10 * np.log10(bed / voice)
        if db >= 3:
            add(
                "mask",
                offset + start,
                offset + end,
                f"music over speech by {db:.1f}dB estimated centered voice",
            )
        change = 10 * np.log10(during[1] / before[1])
        add(
            "duck",
            offset + start,
            offset + end,
            ("present" if change <= -3 else "missing") + f" estimated side-bed change={change:+.1f}dB",
        )
    return f"stereo mid/side estimate over {measured} speech intervals; other balances unknown"


def reference_mix(folder, path, sha, samples, eligible, phrases, coverage, add):
    """Estimate an added centered voice against previously observed music at this path.

    Require matching neighboring PCM, the same sample clock, an unvoiced rhythmic
    reference in the interval, and almost entirely centered change. Keep the bed
    while reviewing overdubs. Independent revisions that fail these comparisons
    provide no level estimate. The bounded reference contains sampled PCM only.
    """
    import os
    from tempfile import NamedTemporaryFile

    if not samples or coverage["mix"].startswith("embedded"):
        return
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(str(path.resolve()).encode()).hexdigest() + ".npz"
    destination = folder / name
    current = np.asarray(samples, dtype="<f4")
    clock = [coverage["start"], coverage["sampleRate"], coverage["measuredChannels"]]
    measured = []
    if destination.exists():
        with np.load(destination, allow_pickle=False) as saved:
            if str(saved["sha"]) == sha:
                return
            if np.array_equal(saved["clock"], clock) and saved["samples"].shape == current.shape:
                reference = saved["samples"]
                music = saved["music"]
                for start, end in phrases:
                    a = max(0, int((start - coverage["start"]) * 10) - 2)
                    b = min(len(current), int(np.ceil((end - coverage["start"]) * 10)) + 2)
                    if b - a < 6 or b - a > 120 or a < 4 or b + 4 > len(current) or not np.all(music[a:b]):
                        continue
                    delta = current[a - 4 : b + 4] - reference[a - 4 : b + 4]
                    if np.max(np.abs(delta[:4])) > 0.0001 or np.max(np.abs(delta[-4:])) > 0.0001:
                        continue
                    delta = delta[4:-4]
                    active = np.flatnonzero(np.max(np.abs(delta), axis=(1, 2)) > 0.0001)
                    if len(active) < 3:
                        continue
                    first, last = int(active[0]), int(active[-1]) + 1
                    residual = delta[first:last]
                    voice = np.mean(residual**2)
                    side = (residual[:, :, 0] - residual[:, :, 1]) * 0.5
                    if voice < 1e-6 or np.mean(side**2) > 0.01 * voice:
                        continue
                    bed = np.mean(reference[a + first : a + last] ** 2)
                    if bed < 1e-6:
                        continue
                    t0, t1 = coverage["start"] + (a + first) / 10, coverage["start"] + (a + last) / 10
                    db = 10 * np.log10(bed / voice)
                    if db >= 3:
                        add(
                            "mask",
                            t0,
                            t1,
                            f"music over speech by {db:.1f}dB estimated from prior backing track",
                        )
                    add("duck", t0, t1, "missing estimated; original backing plus centered overdub")
                    measured.append((t0, t1))
        if measured:
            coverage["mix"] = (
                f"prior backing matched around {len(measured)} centered overdub intervals; estimated from sampled PCM"
            )
            return measured
    # Keep one reference per path. Atomic replacement also protects concurrent readers.
    with NamedTemporaryFile(dir=folder, suffix=".npz", delete=False) as file:
        temporary = Path(file.name)
        try:
            np.savez(file, sha=sha, clock=clock, samples=current, music=np.asarray(eligible, dtype=bool))
        except BaseException:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
