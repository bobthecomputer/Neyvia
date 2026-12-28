"""Film sound next to the ears: master a film to a loudness target, and fit a music bed to the film's plan.

Two tools (sfx_review routes these ``ears.*`` names here):

- ``ears.master``: one static gain to the target (a quiet opener stays quiet), an oversampled true-peak limiter, then the
  ENCODED file is measured again and the gain and ceiling corrected until both targets hold (AAC overshoots, so the
  check is on the delivered file, never on an intermediate wav). Video is copied, never re-encoded. The result also
  says whether the file is fit to deliver: sound as long as picture, sound and picture starting together, no silent hole
  inside the film, and an ending that rings out. No SoundCraft, no model: ffmpeg only.
- ``ears.delivery``: the same measures on any file, read only: loudness within tolerance of the target, true peak at
  or under the ceiling, and the delivery lines above. It is the observer the manual's mastering check calls.
- ``ears.bedfit``: ranks where to start a music file (or which of several files) against the film's plan of low, mid,
  quiet, full, lift, cut and out moments, on the track's own bar grid; with ``splice`` it also tries ONE bar-aligned
  music edit hidden on a film cut, so a lift and a quiet stretch can both land where the picture needs them. ``out``
  renders the chosen bed at the film's length, ringing out before the last frame, and listens to it (ears.check with
  the edit point, so a click at the edit is caught).

Ported from the measured project scripts of the v3 trailers (film/scripts/master.mjs and music-plan.mjs, 8 Dec 2026).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NAMES = ("ears.master", "ears.delivery", "ears.bedfit")
READ = {"ears.delivery"}
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
FLOOR_DB = -120.0  # digital silence, reported as a number
# What each word in a plan asks of the track's energy (0 = silent, 1 = its loudest, on the track's own scale).
WANT = {"quiet": (0.0, 0.32), "low": (0.08, 0.55), "mid": (0.35, 0.85), "full": (0.62, 1.01)}
WORDS = (*WANT, "lift", "cut", "out")

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
DEFINITIONS = [
    ("ears.master", "Master a film or track to a loudness target without SoundCraft: static gain, an oversampled "
                    "true-peak limiter, then the encoded file is re-measured until integrated loudness and true peak "
                    "both hold; reports before/after and whether it is fit to deliver (A/V length and start, silent "
                    "holes, ring-out). Web films default to -14 LUFS, -1 dBTP; video is copied, not re-encoded.",
     {"file": TEXT, "out": TEXT, "lufs": {"type": "number", "minimum": -40, "maximum": -5},
      "tp": {"type": "number", "minimum": -9, "maximum": 0}, "tolerance": {"type": "number", "minimum": 0.1, "maximum": 3},
      "allow_silence": {"type": "array", "items": {"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2}},
      "listen": {"type": "boolean"}}, ["file", "out"]),
    ("ears.delivery", "Is a film or track fit to deliver: integrated loudness within tolerance of the target (web films "
                      "-14 LUFS), true peak at or under the ceiling (-1 dBTP), an audio stream, sound as long as picture "
                      "and starting with it, no unplanned silence over 0.7 s, and a last half second under -40 dB. Read only.",
     {"file": TEXT, "lufs": {"type": "number", "minimum": -40, "maximum": -5}, "tp": {"type": "number", "minimum": -9, "maximum": 0},
      "tolerance": {"type": "number", "minimum": 0.1, "maximum": 6},
      "allow_silence": {"type": "array", "items": {"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2}}}, ["file"]),
    ("ears.bedfit", "Place a music bed against a film's plan (seconds on the film clock: low/mid/quiet/full spans, "
                    "lift and cut moments, the ring-out): ranks bar-aligned starts, or one music edit hidden on a film "
                    "cut with splice, for one file or several; out renders the chosen bed at the film's length and "
                    "listens to it, edit point included.",
     {"file": {"oneOf": [TEXT, {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 12}]},
      "plan": {"oneOf": [TEXT, {"type": "object"}]}, "out": TEXT, "splice": {"type": "boolean"},
      "top": {"type": "integer", "minimum": 1, "maximum": 20}}, ["file", "plan"]),
]


def _ffmpeg():
    tool = os.environ.get("NEYVIA_FFMPEG") or shutil.which("ffmpeg")
    if not tool:
        raise RuntimeError("Install ffmpeg or set NEYVIA_FFMPEG to master or fit sound")
    return tool


def _ffprobe():
    return shutil.which("ffprobe") or str(Path(_ffmpeg()).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))


def _run(args, timeout=600, check=True):
    done = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    if check and done.returncode:
        raise ValueError("ffmpeg failed: " + done.stderr.decode(errors="replace")[-600:])
    return done


def probe(path):
    """Streams of a file: picture and sound start and length, codec, rate."""
    done = _run([_ffprobe(), "-v", "error", "-show_entries",
                 "stream=codec_type,codec_name,start_time,duration,sample_rate,channels,r_frame_rate",
                 "-show_entries", "format=duration", "-of", "json", str(path)])
    data = json.loads(done.stdout or b"{}")
    streams = data.get("streams", [])
    total = float(data.get("format", {}).get("duration") or 0)
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    sound = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def rate(text):
        a, _, b = str(text or "0/1").partition("/")
        return float(a) / float(b or 1) if float(b or 1) else None

    return {"durationS": total,
            "video": {"startS": float(video.get("start_time") or 0), "durationS": float(video.get("duration") or total),
                      "fps": rate(video.get("r_frame_rate"))} if video else None,
            "audio": {"startS": float(sound.get("start_time") or 0), "durationS": float(sound.get("duration") or total),
                      "codec": sound.get("codec_name"), "sampleRate": int(sound.get("sample_rate") or 0),
                      "channels": int(sound.get("channels") or 0)} if sound else None}


def loudness(path):
    """EBU R128 from ffmpeg's ebur128 filter: integrated loudness (LUFS), loudness range (LU), true peak (dBTP)."""
    done = _run([_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=peak=true:framelog=quiet",
                 "-f", "null", "-"], check=False)
    text = done.stderr.decode(errors="replace")
    if "Summary:" not in text:
        raise ValueError("Loudness could not be measured: " + text[-300:])
    summary = text[text.rindex("Summary:"):]

    def number(pattern):
        found = re.search(pattern, summary)
        if not found:
            return None
        return FLOOR_DB if found.group(1) == "-inf" else max(FLOOR_DB, float(found.group(1)))  # JSON has no -inf

    return {"lufs": number(r"I:\s+(-?[\d.]+|-inf) LUFS"), "lra": number(r"LRA:\s+(-?[\d.]+) LU"),
            "truePeakDbtp": number(r"Peak:\s+(-?[\d.]+|-inf) dBFS")}


def _silences(path, db=-50, minimum=0.5):
    done = _run([_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", f"silencedetect=noise={db}dB:d={minimum}",
                 "-f", "null", "-"], check=False)
    rows, start = [], None
    for line in done.stderr.decode(errors="replace").splitlines():
        a = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        b = re.search(r"silence_end:\s*([\d.]+)", line)
        if a:
            start = max(0.0, float(a.group(1)))
        if b and start is not None:
            rows.append([round(start, 3), round(float(b.group(1)), 3)])
            start = None
    if start is not None:
        rows.append([round(start, 3), None])
    return rows


def _tail_db(path, seconds=0.5):
    """Mean level of the sound's own last half second (a picture that runs on is the av-length check's business)."""
    sound = probe(path)["audio"]
    if not sound:
        return None
    start = max(0.0, sound["startS"] + sound["durationS"] - seconds)
    done = _run([_ffmpeg(), "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-i", str(path), "-vn", "-t", str(seconds),
                 "-af", "volumedetect", "-f", "null", "-"], check=False)
    found = re.search(r"mean_volume:\s*(-?[\d.]+|-inf)", done.stderr.decode(errors="replace"))
    return None if not found else (FLOOR_DB if found.group(1) == "-inf" else max(FLOOR_DB, float(found.group(1))))


def delivery(path, *, lufs=None, tp=None, tolerance=1.0, allow_silence=()):
    """Is a file fit to hand over: lines a person can read, and the facts behind them. With lufs/tp the loudness and
    true peak are judged too (ears.delivery always passes them; ears.master already measured them)."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise ValueError("Supply an existing audio or video file")
    info = probe(path)
    rows = []
    add = lambda ok, check, text: rows.append({"ok": bool(ok), "check": check, "text": text})  # noqa: E731
    sound = info["audio"]
    add(sound, "audio", "an audio stream exists" if sound else "no audio stream: render the sound first")
    if not sound:
        return {"ok": False, "file": str(path), "summary": "no audio stream", "rows": rows, "probe": info}
    measured = None
    if lufs is not None or tp is not None:
        measured = loudness(path)
        if lufs is not None:
            off = measured["lufs"] - float(lufs)
            add(abs(off) <= float(tolerance), "loudness", f"{measured['lufs']:.1f} LUFS against {float(lufs):g} +/- {float(tolerance):g} LU")
        if tp is not None:
            add(measured["truePeakDbtp"] <= float(tp) + 0.05, "true-peak",
                f"true peak {measured['truePeakDbtp']:.2f} dBTP against a {float(tp):g} dBTP ceiling")
    length = sound["durationS"]
    allowed = [tuple(map(float, span)) for span in allow_silence or ()]
    holes = [s for s in _silences(path) if s[1] is not None and s[1] - s[0] > 0.7 and s[0] > 0.05 and s[1] < length - 1.5
             and not any(s[0] >= a - 0.25 and s[1] <= b + 0.25 for a, b in allowed)]
    add(not holes, "silence", "no unplanned silence over 0.7 s inside the film" if not holes else
        "unplanned silence at " + ", ".join(f"{a:.1f}-{b:.1f} s" for a, b in holes))
    picture = info["video"]
    if picture:
        add(length >= picture["durationS"] - 0.05, "av-length",
            f"sound runs {length:.2f} s against picture {picture['durationS']:.2f} s")
        frame = 1 / (picture["fps"] or 30)
        add(abs(sound["startS"] - picture["startS"]) <= frame, "av-start",
            f"sound and picture start {1000 * (sound['startS'] - picture['startS']):.0f} ms apart")
    tail = _tail_db(path)
    rings_out = tail is not None and tail < -40
    add(rings_out, "ring-out", ("the last 0.5 s could not be measured" if tail is None else f"the last 0.5 s sits at {tail:.1f} dB")
        + ("" if rings_out else "; let the music ring out before the last frame"))
    failed = [r for r in rows if not r["ok"]]
    return {"ok": not failed, "file": str(path), "summary": "fit to deliver" if not failed else "; ".join(r["text"] for r in failed),
            "rows": rows, "loudness": measured, "probe": info, "silences": holes, "lastHalfSecondDb": tail}


def _encoder(out, is_video):
    suffix = Path(out).suffix.lower()
    if suffix == ".webm":
        return ["-c:a", "libopus", "-b:a", "256k"]
    if is_video or suffix in {".m4a", ".aac", ".mp4", ".mov", ".m4v", ".mkv"}:
        return ["-c:a", "aac", "-b:a", "320k"]
    if suffix == ".mp3":
        return ["-c:a", "libmp3lame", "-b:a", "320k"]
    if suffix == ".flac":
        return ["-c:a", "flac"]
    if suffix in {".ogg", ".oga"}:
        return ["-c:a", "libvorbis", "-q:a", "8"]
    return ["-c:a", "pcm_s24le"]


def master(file, out, *, lufs=-14.0, tp=-1.0, tolerance=0.5, allow_silence=(), listen=True, passes=5):
    """Loudness-normalise to lufs with true peak at or under tp, measured on the encoded result."""
    began = time.perf_counter()
    source, target = Path(file).expanduser().resolve(), Path(out).expanduser().resolve()
    if not source.is_file():
        raise ValueError("Supply an existing audio or video file")
    if source == target:
        raise ValueError("Write the master to a new file; the source is kept")
    lufs, tp, tolerance = float(lufs), float(tp), float(tolerance)
    info = probe(source)
    if not info["audio"]:
        raise ValueError("The file has no audio stream: render the sound first")
    before = loudness(source)
    if before["lufs"] is None or not math.isfinite(before["lufs"]) or before["lufs"] < -69:
        raise ValueError("The sound is silent; there is nothing to master")
    is_video = bool(info["video"]) and target.suffix.lower() in VIDEO
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.stem + ".mastering" + target.suffix)
    gain, ceiling = lufs - before["lufs"], 10 ** ((tp - 0.5) / 20)  # 0.5 dB headroom for the encoder to start with
    tries, after = [], None
    try:
        for attempt in range(1, passes + 1):
            chain = (f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={ceiling:.4f}:attack=1:release=80:level=false,"
                     "aresample=48000")
            io = ["-i", str(source), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy"] if is_video else ["-i", str(source), "-vn"]
            extra = ["-movflags", "+faststart"] if target.suffix.lower() in {".mp4", ".mov", ".m4a", ".m4v"} else []
            _run([_ffmpeg(), "-v", "error", "-y", *io, "-af", chain, *_encoder(target, is_video), *extra, str(temporary)])
            after = loudness(temporary)
            tries.append({"pass": attempt, "gainDb": round(gain, 2), "ceilingDbfs": round(20 * math.log10(ceiling), 2),
                          "lufs": after["lufs"], "truePeakDbtp": after["truePeakDbtp"]})
            loud_ok, peak_ok = abs(after["lufs"] - lufs) <= min(0.3, tolerance), after["truePeakDbtp"] <= tp
            if loud_ok and peak_ok:
                break
            if not peak_ok:
                ceiling *= 10 ** ((tp - after["truePeakDbtp"] - 0.1) / 20)
            if not loud_ok:
                gain += lufs - after["lufs"]
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    on_target = abs(after["lufs"] - lufs) <= tolerance and after["truePeakDbtp"] <= tp + 0.05
    fit = delivery(target, allow_silence=allow_silence)
    result = {"ok": on_target, "onTarget": on_target, "path": str(target), "source": str(source),
              "target": {"lufs": lufs, "truePeakDbtp": tp, "toleranceLu": tolerance},
              "before": before, "after": after, "passes": tries, "videoCopied": is_video, "delivery": fit,
              "measuredOn": "the encoded file", "seconds": None}
    if not on_target:
        result["advice"] = ("Targets not reached in five passes: the mix is too peaky for this loudness. Lower the loudest "
                            "cue or the bed's peaks, then master again.")
    if after["lra"] is not None and after["lra"] > 15:
        result["note"] = (f"Loudness range {after['lra']:.1f} LU: quiet parts may vanish on phone speakers (web films sit "
                          "near 6-12 LU); fine when the quiet is the point.")
    if listen:
        from .sfx_review import ASKED_MINUTES, _too_long, check
        unheard = _too_long(target, ASKED_MINUTES)  # the file is made and measured either way
        if unheard:
            result.update(listened=False, ears={"ok": None, "summary": "Not listened to. " + unheard})
        else:
            heard = check(str(target), use="film", target=lufs)
            result.update(listened=heard["listened"], ears={k: heard[k] for k in ("ok", "summary", "cl")})
    else:
        result["listened"] = False
    result["seconds"] = round(time.perf_counter() - began, 2)
    return result


# ---- bed fitting ----------------------------------------------------------------------------------------------------

def _decode(path, rate, filters=None):
    import numpy as np
    args = [_ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate)]
    if filters:
        args += ["-af", filters]
    done = _run([*args, "-f", "f32le", "-"])
    samples = np.frombuffer(done.stdout, "<f4")
    if not len(samples):
        raise ValueError("No sound could be decoded from " + str(path))
    return samples


def _envelope_db(x, rate, hop_s):
    import numpy as np
    hop = max(1, int(round(rate * hop_s)))
    count = len(x) // hop
    frames = x[:count * hop].astype(np.float64).reshape(count, hop)
    return 10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-12)


def tempo(path):
    """Tempo and beat phase from the file itself: autocorrelation of the onset envelope finds the tempo, then a comb over
    the whole track refines it (a grid 1 % off drifts half a beat in 25 s). The same measure as cinetic's sfx.mjs."""
    import numpy as np
    x = _decode(path, 4000).astype(np.float64)
    hop = 40  # 10 ms
    n = len(x) // hop
    if n < 400:
        return {"bpm": None, "firstBeatS": 0.0, "steady": False}
    energy = np.sqrt(np.mean(x[:n * hop].reshape(n, hop) ** 2, axis=1))
    level = np.log1p(energy * 50)
    onset = np.r_[0.0, np.maximum(0, np.diff(level))]

    def score(lag):
        lag = int(lag)
        return float(onset[:-lag] @ onset[lag:]) if 0 < lag < n else 0.0

    cache = {}

    def scored(lag):
        if lag not in cache:
            cache[lag] = score(lag)
        return cache[lag]

    best, best_bpm = -1.0, None
    for bpm in np.arange(70, 180.0001, 0.1):
        lag = 6000 / bpm
        low, fraction = int(lag), lag - int(lag)
        value = scored(low) * (1 - fraction) + scored(low + 1) * fraction + 0.5 * (scored(round(lag * 2)) + scored(round(lag * 4)))
        if value > best:
            best, best_bpm = value, float(bpm)
    if not best_bpm or best <= 0:
        return {"bpm": None, "firstBeatS": 0.0, "steady": False}
    while best_bpm < 85:
        best_bpm *= 2
    while best_bpm > 170:
        best_bpm /= 2
    wide = onset.copy()
    wide[1:-1] = onset[:-2] + onset[1:-1] + onset[2:]
    top, fine, phase = -1.0, best_bpm, 0.0
    for b in np.arange(best_bpm * 0.985, best_bpm * 1.015, 0.01):
        hops = 6000 / b
        phases = np.arange(0, hops, 1.0)
        steps = np.arange(0, n / hops + 1)
        grid = np.rint(phases[:, None] + steps[None, :] * hops).astype(int)
        valid = grid < n
        sums = np.where(valid, wide[np.minimum(grid, n - 1)], 0).sum(axis=1)
        k = int(np.argmax(sums))
        if sums[k] > top:
            top, fine, phase = float(sums[k]), float(b), float(phases[k])
    bpm = round(fine * 100) / 100
    return {"bpm": bpm, "firstBeatS": round(phase / 100, 3), "steady": abs(bpm - round(bpm)) <= 0.07}


def _ref(value, beats):
    """Seconds, or a beat reference into plan.beats: b3, b3+1.2, b3.end, b3.end-0.5."""
    if isinstance(value, (int, float)):
        return float(value)
    found = re.fullmatch(r"b(\d+)(\.end)?([+-][\d.]+)?", str(value).strip())
    if not found:
        raise ValueError(f'Time "{value}" is not seconds or a beat reference like b3, b3+1.2, b3.end')
    beat = next((b for b in beats if int(b["n"]) == int(found.group(1))), None)
    if beat is None:
        raise ValueError(f"Beat {found.group(1)} is not in plan.beats")
    return round(float(beat["end"] if found.group(2) else beat["start"]) + float(found.group(3) or 0), 3)


def load_plan(plan, base=None):
    """A plan in seconds on the film clock (or beat references into plan.beats):
    {lengthS, cuts:[s], music:[{from,to,want}|{at,want:"lift"}], bpm?, firstBeat?, fadeS?, ringOutS?}."""
    if isinstance(plan, (str, Path)):
        path = Path(plan).expanduser()
        path = (Path(base) / path) if base and not path.is_absolute() else path
        plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not isinstance(plan.get("music"), list) or not plan["music"]:
        raise ValueError("A plan needs music: a list of {from,to,want} spans and {at,want:'lift'} moments")
    beats = plan.get("beats") or []
    length = float(plan.get("lengthS") or (beats[-1]["end"] if beats else 0))
    if not length > 0:
        raise ValueError("A plan needs lengthS (the film's length in seconds) or beats")
    parts = []
    for row in plan["music"]:
        want = row.get("want")
        if want not in WORDS:
            raise ValueError(f"want must be one of {', '.join(WORDS)}; got {want!r}")
        a = _ref(row["at"] if row.get("at") is not None else row["from"], beats)
        b = _ref(row["to"], beats) if row.get("to") is not None else None
        if want not in ("lift",) and b is None:
            raise ValueError(f"A {want} span needs from and to")
        if b is not None and not 0 <= a < b <= length + 0.01:
            raise ValueError(f"A {want} span must lie inside the film (0-{length:g} s): {a}-{b}")
        parts.append({**row, "a": a, "b": b})
    cuts = sorted(float(_ref(c, beats)) for c in plan.get("cuts", [])) or [float(b["start"]) for b in beats[1:]]
    return {"plan": plan, "length": length, "music": parts, "cuts": [c for c in cuts if 0 < c < length]}


def _times(a, b):
    import numpy as np
    return np.arange(a, b, 0.5)


def _sample(energy, step, t):
    """Linear interpolation of the 0.5 s energy curve at track times t (beyond the end the track is silent)."""
    import numpy as np
    t = np.asarray(t, dtype=float)
    values = np.interp(t / step, np.arange(len(energy)), energy)
    return np.where(t > len(energy) * step, 0.0, values)


def _part_terms(part, plan_has_mix):
    """The sums a part's penalty needs, each as (film times, per-sample function, divisor)."""
    import numpy as np
    want = part["want"]
    if want == "lift":
        before, after = _times(part["a"] - 6, part["a"] - 1), _times(part["a"], part["a"] + 4)
        return [(before, None, max(1, len(before))), (after, None, max(1, len(after)))]
    if want == "out":
        start, end = _times(part["a"], part["a"] + 1.5), _times(part["b"] - 1, part["b"])
        return [(start, None, max(1, len(start))), (end, None, max(1, len(end)))]
    low, high = WANT[want]
    shift = (part.get("mixDb") or 0) / 24 if plan_has_mix else 0.0

    def deviation(v):
        v = np.maximum(0, v + shift)
        return np.where(v < low, (low - v) ** 2, np.where(v > high, (v - high) ** 2, 0.0))

    def level(v):
        return np.maximum(0, v + shift)

    times = _times(part["a"], part["b"])
    return [(times, deviation, max(1, len(times))), (times, level, max(1, len(times)))]


def _penalty(part, stats):
    import numpy as np
    want = part["want"]
    if want == "lift":
        rise = stats[1] - stats[0]
        return np.maximum(0, 0.18 - rise) * 6, rise
    if want == "out":
        return np.maximum(0, stats[1] - stats[0] * 0.8) * 3, stats[1]
    return stats[0] * 8 * float(part.get("weight", 1)), stats[1]


def _note(part, value):
    clock = lambda t: f"{int(t // 60)}:{t % 60:04.1f}"  # noqa: E731
    want = part["want"]
    if want == "lift":
        return f"lift {value:+.2f} at {clock(part['a'])}"
    if want == "out":
        return f"end {value:.2f} at {clock(part['b'])}"
    mix = f" (bed {part['mixDb']} dB in the mix)" if part.get("mixDb") else ""
    return f"{want} {value:.2f} over {clock(part['a'])}-{clock(part['b'])}{mix}"


def search(energy, step, duration, first, bar, P, splice=True):
    """Every bar-aligned start scored against the plan; with splice, the best single jump hidden on a film cut.
    Scores add per part (lower is better); a part's sums split at the edit, so all start pairs are scored at once."""
    import numpy as np
    starts = np.arange(first, max(first, duration - 10), bar)
    if not len(starts):
        starts = np.array([0.0])
    parts = [p for p in P["music"] if p["want"] != "cut"]
    has_mix = any(p.get("mixDb") for p in parts)
    length = P["length"]

    def stats_for(origin, offset, part, mask=None):
        """Per part, each needed mean over film times, for track = origin + film time - offset (origin is a vector)."""
        out = []
        for times, fn, divisor in _part_terms(part, has_mix):
            keep = times if mask is None else times[mask(times)]
            if not len(keep):
                out.append(np.zeros(len(origin)))
                continue
            values = _sample(energy, step, origin[:, None] + keep[None, :] - offset)
            values = fn(values) if fn else values
            out.append(values.sum(axis=1) / divisor)
        return out

    def cover(start_end):
        short = np.maximum(0, length - start_end)
        return np.where(short > 0, 2 + short * 0.2, 0.0)

    single_total = cover(duration - starts)
    single_values = []
    for part in parts:
        pen, value = _penalty(part, stats_for(starts, 0.0, part))
        single_total = single_total + pen
        single_values.append((pen, value))
    order = np.argsort(single_total, kind="stable")
    singles = [{"kind": "start", "startS": round(float(starts[i]), 3), "score": round(float(single_total[i]), 3),
                "parts": [{"want": p["want"], "pen": round(float(single_values[k][0][i]), 3), "note": _note(p, float(single_values[k][1][i]))}
                          for k, p in enumerate(parts)]} for i in order[:5]]
    best = None
    if splice:
        for T in P["cuts"]:
            phase = ((T / bar) % 1 + 1) % 1
            s1 = starts[starts + T <= duration - 1]
            if not len(s1):
                continue
            s2 = starts + phase * bar
            total = cover(np.where(s2 + (length - T) <= duration, length, duration - s2 + T))[None, :] + np.zeros((len(s1), 1))
            values = []
            for part in parts:
                first_half = stats_for(s1, 0.0, part, lambda t: t < T)
                second_half = stats_for(s2, T, part, lambda t: t >= T)
                stats = [a[:, None] + b[None, :] for a, b in zip(first_half, second_half)]
                pen, value = _penalty(part, stats)
                total = total + pen
                values.append((pen, value))
            total = np.where(np.abs(s2[None, :] - (s1[:, None] + T)) < bar * 2, np.inf, total)
            i, j = np.unravel_index(int(np.argmin(total)), total.shape)
            if math.isfinite(total[i, j]) and (best is None or total[i, j] < best["score"]):
                best = {"kind": "splice", "cutS": round(float(T), 3), "playFromS": round(float(s1[i]), 3),
                        "jumpToS": round(float(s2[j]), 3), "score": round(float(total[i, j]), 3),
                        "parts": [{"want": p["want"], "pen": round(float(values[k][0][i, j]), 3), "note": _note(p, float(values[k][1][i, j]))}
                                  for k, p in enumerate(parts)]}
    return singles, best


def _track(path, P, splice):
    import numpy as np
    rate, step = 8000, 0.5
    full = _envelope_db(_decode(path, rate), rate, step)
    audible = full[full > -90]
    ref = float(np.percentile(audible, 95, method="lower")) if len(audible) else -90.0
    raw = np.clip(1 + (full - ref) / 24, 0, 1)
    padded = np.pad(raw, 2, constant_values=np.nan)
    windows = np.lib.stride_tricks.sliding_window_view(padded, 5)
    energy = np.nanmean(windows, axis=1)
    duration = len(full) * step
    plan = P["plan"]
    beat = {"bpm": float(plan["bpm"]), "firstBeatS": float(plan.get("firstBeat", 0)), "steady": True} if plan.get("bpm") else tempo(path)
    grid = beat["bpm"] and beat["steady"]
    bar = 240 / beat["bpm"] if grid else 2.0
    first = beat["firstBeatS"] if grid else 0.0
    singles, best = search(energy, step, duration, first, bar, P, splice)
    pick = best if best and best["score"] < singles[0]["score"] - 0.1 else singles[0]
    result = {"file": str(path), "durationS": round(duration, 2), "bpm": beat["bpm"], "steadyGrid": bool(grid),
              "barS": round(bar, 4), "firstBeatS": first, "score": pick["score"], "pick": pick, "starts": singles,
              "splice": best}
    if grid:
        s0 = pick["playFromS"] if pick["kind"] == "splice" else pick["startS"]
        beat_s = bar / 4
        q = (first - s0) / beat_s
        fraction = q - math.floor(q)
        result["beatGrid"] = {"bpm": beat["bpm"], "firstBeatFilmS": round((0 if fraction > 0.999 else fraction) * beat_s, 3),
                              "note": "beat 0 lands at this film time; the edit keeps the grid" if pick["kind"] == "splice" else "beat 0 lands at this film time"}
    else:
        result["note"] = "No steady beat grid in this file: starts were tried every 2 s; place cuts on its sections and lifts, not beats."
    return result


def render_bed(path, pick, P, out, bar):
    """Write the chosen bed at the film's length: the edit crossfades on the downbeat, then the music rings out to
    silence ringOutS before the last frame."""
    length = P["length"]
    fade, ring = float(P["plan"].get("fadeS", 2.5)), float(P["plan"].get("ringOutS", 0.7))
    fade_at = max(0.0, length - fade - ring)
    if pick["kind"] == "splice":
        xf = min(0.06, bar / 8)
        s1, s2, T = pick["playFromS"], pick["jumpToS"], pick["cutS"]
        graph = (f"[0:a]atrim={s1}:{s1 + T + xf},asetpts=PTS-STARTPTS[a];[0:a]atrim={max(0.0, s2 - xf)}:{s2 + (length - T)},"
                 f"asetpts=PTS-STARTPTS[b];[a][b]acrossfade=d={xf}:c1=tri:c2=tri,atrim=0:{length},apad=whole_dur={length},"
                 f"afade=t=out:st={fade_at}:d={fade}[o]")
    else:
        s = pick["startS"]
        graph = f"[0:a]atrim={s}:{s + length},asetpts=PTS-STARTPTS,apad=whole_dur={length},afade=t=out:st={fade_at}:d={fade}[o]"
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run([_ffmpeg(), "-v", "error", "-y", "-i", str(path), "-filter_complex", graph, "-map", "[o]", "-ar", "48000",
          "-c:a", "pcm_s16le", str(out)])
    return out


def bedfit(file, plan, *, out=None, splice=True, top=5, base=None):
    began = time.perf_counter()
    P = load_plan(plan, base)
    files = [file] if isinstance(file, (str, Path)) else list(file)
    if not files:
        raise ValueError("Name at least one music file")
    rows = []
    for name in files:
        path = Path(name).expanduser().resolve()
        if not path.is_file():
            raise ValueError("No such music file: " + str(path))
        rows.append(_track(path, P, bool(splice)))
    rows.sort(key=lambda r: r["score"])
    best = rows[0]
    result = {"ok": True, "lengthS": P["length"], "cuts": P["cuts"], "best": best["file"], "pick": best["pick"],
              "ranked": [{"file": r["file"], "score": r["score"], "kind": r["pick"]["kind"], "bpm": r["bpm"], "steadyGrid": r["steadyGrid"]}
                         for r in rows], "tracks": rows[:int(top or 5)],
              "scoring": "lower is closer to the plan; energy is the track's own level on a 0-1 scale (24 dB under its loud "
                         "level is silence), so a quiet span asks for a quiet passage, not a turned-down loud one"}
    if out:
        written = render_bed(best["file"], best["pick"], P, out, best["barS"])
        sidecar = written.with_suffix(".json")
        sidecar.write_text(json.dumps({"source": best["file"], "lengthS": P["length"], **best["pick"], "bpm": best["bpm"],
                                       "firstBeatS": best["firstBeatS"], "beatGrid": best.get("beatGrid")}, indent=1),
                           encoding="utf-8")
        from .sfx_review import check
        edits = [best["pick"]["cutS"]] if best["pick"]["kind"] == "splice" else []
        heard = check(str(written), use="film", edit_points=edits)
        clicks = [f for f in heard["findings"] if f["check"] == "ears.click" and any(abs(f["at"] - e) <= 0.08 for e in edits)]
        result.update(path=str(written), plan=str(sidecar), listened=heard["listened"], editClicks=len(clicks),
                      ears={k: heard[k] for k in ("ok", "summary", "cl")})
        result["ok"] = not clicks
    result["seconds"] = round(time.perf_counter() - began, 2)
    return result


def call(service, name, args):
    import numpy  # noqa: F401 - require the media dependency before any work
    args = dict(args)
    base = Path(service.bus.root) if service is not None and hasattr(service, "bus") else Path.cwd()
    guard = None
    if service is not None and hasattr(service, "bus"):
        from .neyvia_files_tools import guard

    def local(value):
        path = Path(value).expanduser()
        return str((base / path).resolve() if not path.is_absolute() else path.resolve())

    if args.get("out"):
        args["out"] = str(guard(base, args["out"])) if guard else local(args["out"])
    from .kept_files import around
    kept = [args["out"], Path(args["out"]).with_suffix(".json")] if args.get("out") else []
    if name == "ears.master":
        return around(kept[:1], lambda: master(local(args.pop("file")), args.pop("out"), **args))
    if name == "ears.delivery":
        return delivery(local(args.pop("file")), lufs=args.pop("lufs", -14.0), tp=args.pop("tp", -1.0), **args)
    if name == "ears.bedfit":
        files = args.pop("file")
        files = local(files) if isinstance(files, str) else [local(f) for f in files]
        plan = args.pop("plan")
        return around(kept, lambda: bedfit(files, plan, base=base, **args))
    raise ValueError("Unknown film sound tool: " + name)
