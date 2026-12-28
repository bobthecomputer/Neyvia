"""Executable contracts for film sound next to the ears (grant_agent.ears_film and the film mode of sfx_review).

The self-check makes small media with numpy and ffmpeg, each with a known level, length, silence or tempo, then runs
the real tools through sfx_review.call (the route every Neyvia chat and the mods use): ears.master on a quiet MP4 with a
picture and on a hot WAV, ears.delivery on a clean master and on planted faults, ears.check / ears.sync in film mode,
and ears.bedfit on tracks whose quiet and loud passages are known. Nothing is downloaded; the scratch folder holds a few
megabytes and is the caller's to delete.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time
from pathlib import Path

import numpy as np

CONTRACTS = ("ears-film.master", "ears-film.delivery", "ears-film.film-mode", "ears-film.bedfit", "ears-film.manual")
SR = 48000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def _ffmpeg(*args):
    from .ears_film import _ffmpeg as tool
    done = subprocess.run([tool(), "-hide_banner", "-v", "error", "-y", *args], capture_output=True, text=True, timeout=300,
                          creationflags=NO_WINDOW)
    if done.returncode:
        raise RuntimeError("ffmpeg: " + done.stderr[-300:])


def _wav(path, samples, rate=SR):
    from scipy.io import wavfile
    data = np.asarray(samples, dtype=float)
    wavfile.write(path, rate, (np.clip(data, -1, 1) * 32767).astype(np.int16))
    return Path(path)


def _mix(seconds, *, level=0.05, seed=3, hole=None, fade=1.5):
    """A steady music-like mix: two tones and soft noise, faded out at the end so it rings out."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    x = level * (0.6 * np.sin(2 * np.pi * 220 * t) + 0.3 * np.sin(2 * np.pi * 331 * t) + 0.2 * rng.standard_normal(len(t)))
    x *= 1 + 0.3 * np.sin(2 * np.pi * 0.5 * t)
    if fade:
        x *= np.clip((seconds - 0.8 - t) / fade, 0, 1)
    if hole:
        x[int(hole[0] * SR):int(hole[1] * SR)] = 0
    return x


def _click(seconds=0.08, freq=1800):
    t = np.arange(int(seconds * SR)) / SR
    return 0.5 * np.sin(2 * np.pi * freq * t) * np.exp(-t * 60)


def _video(audio, out, seconds):
    _ffmpeg("-f", "lavfi", "-i", f"testsrc=size=160x90:rate=10:duration={seconds}", "-i", str(audio), "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(out))
    return Path(out)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _track(path, profile, seconds=60):
    """A 120 BPM track: a kick every 0.5 s over a pad, at the level profile(t) (1 loud, ~0.08 quiet)."""
    t = np.arange(int(seconds * SR)) / SR
    gain = np.array([profile(v) for v in np.arange(0, seconds, 0.05)])
    gain = np.interp(t, np.arange(len(gain)) * 0.05, gain)
    pad = 0.12 * (np.sin(2 * np.pi * 110 * t) + 0.5 * np.sin(2 * np.pi * 165 * t))
    kick = np.zeros_like(t)
    k = np.arange(int(0.12 * SR)) / SR
    hit = np.sin(2 * np.pi * (90 - 300 * k) * k) * np.exp(-k * 30)
    for start in np.arange(0, seconds, 0.5):
        i = int(start * SR)
        kick[i:i + len(hit)] += 0.6 * hit[:len(kick) - i]
    return _wav(path, (pad + kick) * gain * 0.8)


def self_check(root):
    from . import sfx_review as ears
    from .ears_film import loudness, tempo

    started = time.perf_counter()
    scratch = Path(root) / "ears-film"
    scratch.mkdir(parents=True, exist_ok=True)
    checks, frontier = [], []
    call = lambda name, args: ears.call(None, name, args)  # noqa: E731

    def ok(identity, **facts):
        checks.append({"contract": identity, "ok": True, **facts})

    # master: a quiet film with a picture and a hot track both reach -14 LUFS / -1 dBTP, measured on the encoded file
    quiet_wav = _wav(scratch / "quiet.wav", _mix(20, level=0.02))
    film = _video(quiet_wav, scratch / "quiet.mp4", 20)
    source_sha = _sha(film)
    mastered = call("ears.master", {"file": str(film), "out": str(scratch / "quiet-m14.mp4")})
    _require(mastered["ok"] and mastered["onTarget"] and abs(mastered["after"]["lufs"] + 14) <= 0.5
             and mastered["after"]["truePeakDbtp"] <= -1, "ears-film.master", f"the quiet film missed -14 LUFS / -1 dBTP: {mastered['after']}")
    _require(mastered["before"]["lufs"] < -25 and mastered["videoCopied"] and _sha(film) == source_sha, "ears-film.master",
             "the source changed, or the picture was not copied")
    again = loudness(mastered["path"])
    _require(abs(again["lufs"] - mastered["after"]["lufs"]) <= 0.05, "ears-film.master", f"the delivered file measures differently: {again}")
    _require(mastered["listened"] and mastered["ears"]["summary"], "ears-film.master", "the master was not listened to")
    rng = np.random.default_rng(11)
    hot = _mix(10, level=0.25)
    hot[rng.integers(0, len(hot) - 10, 40)] = 0.99  # peaks at full scale
    hot_wav = _wav(scratch / "hot.wav", hot)
    hot_master = call("ears.master", {"file": str(hot_wav), "out": str(scratch / "hot-m14.wav"), "listen": False})
    _require(hot_master["onTarget"] and hot_master["after"]["truePeakDbtp"] <= -1, "ears-film.master",
             f"the hot track's true peak was not held under -1 dBTP: {hot_master['after']}")
    silent = _wav(scratch / "silent.wav", np.zeros(SR * 2))
    try:
        call("ears.master", {"file": str(silent), "out": str(scratch / "silent-m.wav")})
    except ValueError as exc:
        refused = str(exc)
    else:
        refused = ""
    _require("silent" in refused, "ears-film.master", "a silent file was mastered instead of refused")
    ok("ears-film.master", quiet={"before": mastered["before"]["lufs"], "after": mastered["after"]["lufs"], "tp": mastered["after"]["truePeakDbtp"],
                                  "passes": len(mastered["passes"])},
       hot={"before": hot_master["before"]["truePeakDbtp"], "after": hot_master["after"]["truePeakDbtp"]})

    # delivery: the clean master passes; each planted fault is named; a planned silence passes
    clean = call("ears.delivery", {"file": mastered["path"]})
    _require(clean["ok"], "ears-film.delivery", f"a clean master did not pass: {clean['rows']}")
    failing = lambda report: {r["check"] for r in report["rows"] if not r["ok"]}  # noqa: E731
    unmastered = call("ears.delivery", {"file": str(film)})
    _require(failing(unmastered) == {"loudness"}, "ears-film.delivery", f"the unmastered film: {unmastered['rows']}")
    holed = _wav(scratch / "hole.wav", _mix(12, level=0.2, hole=(5, 6.5)))
    hole = call("ears.delivery", {"file": str(holed), "lufs": -14, "tolerance": 6})
    planned = call("ears.delivery", {"file": str(holed), "lufs": -14, "tolerance": 6, "allow_silence": [[5, 6.5]]})
    _require("silence" in failing(hole) and "silence" not in failing(planned), "ears-film.delivery",
             f"the silent hole was missed, or the planned one failed: {hole['rows']} / {planned['rows']}")
    short = _video(_wav(scratch / "short.wav", _mix(8, level=0.2)), scratch / "short.mp4", 10)
    shorter = call("ears.delivery", {"file": str(short), "tolerance": 6})
    abrupt = _wav(scratch / "abrupt.wav", _mix(8, level=0.2, fade=0))
    cut_off = call("ears.delivery", {"file": str(abrupt), "tolerance": 6})
    _require("av-length" in failing(shorter) and "ring-out" in failing(cut_off), "ears-film.delivery",
             f"sound shorter than picture or an abrupt end was missed: {shorter['rows']} / {cut_off['rows']}")
    ok("ears-film.delivery", clean=clean["summary"], planted={"hole": sorted(failing(hole)), "short": sorted(failing(shorter)),
                                                             "abrupt": sorted(failing(cut_off)), "unmastered": sorted(failing(unmastered))})

    # film mode: a quiet opener, the -14 target, effect length on its stem, speech stems and the bed under the voice
    opener = np.r_[np.zeros(SR), _mix(4, level=0.2)]
    opened = _wav(scratch / "opener.wav", opener)
    as_film = call("ears.check", {"files": str(opened), "use": "film"})
    as_ui = call("ears.check", {"files": str(opened), "use": "interface"})
    late = lambda report: [f for f in report["findings"] if f["check"] == "ears.leading-silence"]  # noqa: E731
    target = next(iter(as_film["measurements"].values()))["targetLufs"]
    _require(not late(as_film) and late(as_ui) and target == -14, "ears-film.film-mode",
             f"film opener: film {late(as_film)}, interface {late(as_ui)}, film target {target}")
    bed = _mix(10, level=0.1, seed=5)
    click = _click()
    mixed = bed.copy()
    mixed[3 * SR:3 * SR + len(click)] += click
    bed_file, click_file, mix_file = _wav(scratch / "bed.wav", bed), _wav(scratch / "click.wav", click), _wav(scratch / "mix.wav", mixed)
    event = [{"id": "tap", "name": "click", "at": 3.0, "needsSound": True, "duration": 0.1}]
    music_only = {"schema": "neyvia.sfx-events.v1", "recording": str(mix_file), "events": event,
                  "stems": [{"file": str(bed_file), "start": 0, "role": "music"}]}
    with_effect = {**music_only, "stems": [*music_only["stems"], {"file": str(click_file), "start": 3.0, "role": "effect", "event": "tap"}]}
    long_on_mix = [f for f in call("ears.sync", {"events": music_only})["findings"] if f["check"] == "ears.too-long"]
    on_stem = call("ears.sync", {"events": with_effect})
    long_on_stem = [f for f in on_stem["findings"] if f["check"] == "ears.too-long"]
    _require(long_on_mix and not long_on_stem, "ears-film.film-mode",
             f"effect length: on the mix {long_on_mix}, on its stem {long_on_stem}")
    t = np.arange(10 * SR) / SR
    words = 0.25 * np.sin(2 * np.pi * 300 * t) * ((t > 2) & (t < 6)) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t) ** 2)
    voice_file = _wav(scratch / "voice.wav", words)
    under = {}
    for name, level in (("close", 0.25), ("ducked", 0.03)):  # about 1 dB and 19 dB under the voice
        music = _wav(scratch / f"bed-{name}.wav", _mix(10, level=level, seed=7, fade=0))
        recording = _wav(scratch / f"voice-{name}.wav", words + _mix(10, level=level, seed=7, fade=0))
        report = call("ears.sync", {"events": {"schema": "neyvia.sfx-events.v1", "recording": str(recording), "events": [],
                                               "stems": [{"file": str(music), "start": 0, "role": "music"},
                                                         {"file": str(voice_file), "start": 0, "role": "speech"}]}})
        facts = next(iter(report["measurements"].values()))
        under[name] = (facts.get("bedUnderVoiceDb"), [f["check"] for f in report["findings"] if f["check"] == "ears.voice-masked"])
    _require(under["close"][0] is not None and under["close"][0] < 6 and under["close"][1] and under["ducked"][0] >= 8
             and not under["ducked"][1], "ears-film.film-mode", f"bed under the voice: {under}")
    ok("ears-film.film-mode", filmTarget=target, tooLongOnMix=len(long_on_mix), tooLongOnStem=len(long_on_stem),
       bedUnderVoiceDb={k: v[0] for k, v in under.items()})

    # bedfit: known quiet/loud passages; tempo; a single start; one edit on a cut; the rendered bed rings out unclicked
    quiet_mid = _track(scratch / "quiet-mid.wav", lambda v: 0.08 if 20 <= v < 30 else 1.0)
    measured = tempo(quiet_mid)
    _require(measured["bpm"] and abs(measured["bpm"] - 120) <= 0.5 and measured["steady"], "ears-film.bedfit", f"tempo {measured}")
    plan = {"lengthS": 30, "cuts": [8, 18],
            "music": [{"from": 0, "to": 8, "want": "full"}, {"from": 8, "to": 18, "want": "quiet"}, {"at": 18, "want": "lift"},
                      {"from": 18, "to": 27, "want": "full"}, {"from": 27, "to": 30, "want": "out"}]}
    placed = call("ears.bedfit", {"file": str(quiet_mid), "plan": plan, "splice": False})
    start = placed["pick"].get("startS")
    parts = {p["want"]: p for p in placed["pick"]["parts"]}
    _require(placed["pick"]["kind"] == "start" and abs(start - 12) <= 1 and parts["quiet"]["pen"] < 0.15 and parts["lift"]["pen"] == 0,
             "ears-film.bedfit", f"the quiet span did not land on the quiet passage: {placed['pick']}")
    quiet_first = _track(scratch / "quiet-first.wav", lambda v: 0.08 if v < 10 else 1.0)
    edit_plan = {"lengthS": 30, "cuts": [10, 20],
                 "music": [{"from": 0, "to": 10, "want": "full"}, {"from": 10, "to": 18, "want": "quiet"}, {"at": 18, "want": "lift"},
                           {"from": 18, "to": 28, "want": "full"}, {"from": 28, "to": 30, "want": "out"}]}
    plan_file = scratch / "edit-plan.json"
    plan_file.write_text(json.dumps(edit_plan), encoding="utf-8")
    loud_only = _track(scratch / "loud-only.wav", lambda v: 1.0, seconds=40)  # no quiet passage anywhere: ranks last
    fitted = call("ears.bedfit", {"file": [str(loud_only), str(quiet_first)], "plan": str(plan_file), "splice": True,
                                  "out": str(scratch / "bed-fit.wav")})
    pick = fitted["pick"]
    _require(fitted["best"] == str(quiet_first.resolve()) and pick["kind"] == "splice" and pick["cutS"] == 10 and abs(pick["jumpToS"] - 2) <= 2,
             "ears-film.bedfit", f"the edit on the cut was not found: best {fitted['best']}, {pick}")
    from .ears_film import probe, _tail_db
    written = probe(fitted["path"])["audio"]["durationS"]
    tail = _tail_db(fitted["path"])
    _require(abs(written - 30) <= 0.05 and tail < -40 and fitted["listened"] and fitted["editClicks"] == 0 and fitted["ok"],
             "ears-film.bedfit", f"rendered bed: {written:.3f} s, last 0.5 s {tail} dB, clicks {fitted.get('editClicks')}")
    _require(Path(fitted["plan"]).is_file() and json.loads(Path(fitted["plan"]).read_text(encoding="utf-8"))["kind"] == "splice",
             "ears-film.bedfit", "the bed's plan file is missing")
    ok("ears-film.bedfit", bpm=measured["bpm"], start=start, edit={"cutS": pick["cutS"], "playFromS": pick["playFromS"], "jumpToS": pick["jumpToS"]},
       renderedS=round(written, 3), lastHalfSecondDb=tail)

    # manual: the soundcraft manual's own checks hold on real results and fail on misses
    from .manual_check_proof import require
    inputs = {"file": str(film), "out": mastered["path"], "lufs": -14, "tp": -1}
    observed = call("ears.delivery", {"file": mastered["path"], "lufs": -14, "tp": -1})
    proven = [require("soundcraft", "overview", "ears-delivered", observed, inputs=inputs, results={"made": mastered},
                      tool="neyvia.ears.delivery", args={"file": mastered["path"], "lufs": -14, "tp": -1},
                      misses=[unmastered, {**observed, "ok": False}])]
    heard = call("ears.check", {"files": fitted["path"]})
    proven.append(require("soundcraft", "overview", "ears-made-listened", heard, results={"made": fitted}, tool="neyvia.ears.check",
                          args={"files": fitted["path"]}, misses=[{**heard, "listened": False}]))
    ok("ears-film.manual", checks=[row["check"] for row in proven])

    frontier.append("bedfit judges level and a bar grid only, never key, harmony or mood; the picks are auditioned by ear.")
    frontier.append("Mastering is static gain plus a true-peak limiter, with no EQ or multiband compression; a mix that needs "
                    "those goes back to the mix.")
    return {"ok": True, "contracts": sorted({c["contract"] for c in checks}), "checks": checks,
            "elapsedMs": round((time.perf_counter() - started) * 1000, 1), "frontier": frontier}


if __name__ == "__main__":
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        result = self_check(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(folder))
        print(json.dumps(result, indent=1))
        raise SystemExit(0 if result["ok"] and not math.isnan(result["elapsedMs"]) else 1)
