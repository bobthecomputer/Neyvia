"""File and film audio on a common time axis. Raw samples are kept one window at a time."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import subprocess
import threading
import time

import numpy as np
from scipy import signal

from . import laya_video_audio as audio
from .audio_word_times import timed_words
from .laya_video import tools


def _db(power):
    return 10 * np.log10(np.maximum(power, 1e-14))


def _ranges(labels):
    start = 0
    for end in range(1, len(labels) + 1):
        if end == len(labels) or labels[end] != labels[start]:
            yield start, end, labels[start]
            start = end


def _events(levels, labels, clipped, offset, duration, add, fine=None):
    # All bins are half-open 100 ms spans, including the final partial bin.
    def at(i):
        return offset + min(i / 10, duration)

    for a, b, label in _ranges(labels):
        add("segment", at(a), at(b), label)
        if label == "silence":
            if fine is None:
                add("silence", at(a), at(b))
                continue
            # Edges to 10 ms: a 100 ms bin can hide a quiet tail or the first keystroke.
            first, last = a * 10, min(len(fine), b * 10)
            while first < last and fine[first] >= -50:
                first += 1
            while last > first and fine[last - 1] >= -50:
                last -= 1
            while first > max(0, a * 10 - 10) and fine[first - 1] < -50:
                first -= 1
            while last < min(len(fine), b * 10 + 10) and fine[last] < -50:
                last += 1
            if last > first:
                add("silence", offset + min(first / 100, duration), offset + min(last / 100, duration))
    for a, b, flag in _ranges([n > 0 for n in clipped]):
        if flag:
            add("clip", at(a), at(b), f"railSamples={sum(clipped[a:b])}")
    # Locate persistent steps by contrasting medians on either side. Suppress
    # sub-beat transients. Boundaries are the nearest measured energy edge.
    db = np.asarray(levels)
    jumps = []
    for i in range(5, len(db) - 4):
        before, after = np.median(db[i-5:i]), np.median(db[i:i+5])
        change = after - before
        if max(before, after) >= -50 and abs(change) >= 9 and (db[i] - db[i-1]) * np.sign(change) >= 4:
            if not jumps or i - jumps[-1][0] >= 4:
                jumps.append((i, change))
            elif abs(change) > abs(jumps[-1][1]):
                jumps[-1] = (i, change)
    for i, change in jumps:
        add("level-jump", at(i), detail=f"delta={change:+.1f}dB")
    for (a, down), (b, up) in zip(jumps, jumps[1:]):
        if down < -12 and up > 12 and 0.4 <= (b-a)/10 <= 10:
            add("dropout", at(a), at(b), f"depth={-down:.1f}dB")
    # Fit the ending envelope in half-second bins, stopping at trailing silence.
    audible = np.flatnonzero(db > -60)
    if len(audible):
        end = int(audible[-1]) + 1
        tail = [float(_db(np.mean(10 ** (db[i-5:i] / 10)))) for i in range(end, max(4, end-60), -5)][::-1]
        for j in range(len(tail) - 3):
            part = tail[j:]
            if part[0] - part[-1] >= 10 and np.corrcoef(range(len(part)), part)[0, 1] < -.85:
                # The fit takes the longest window; the fade starts where the level leaves the plateau.
                k = next((m for m in range(1, len(part)) if part[m] < max(part[:2]) - 3), 0)
                add("fade", at(end - 5 * (len(part) - k)), at(end), f"end delta={part[-1]-part[k]:.1f}dB")
                break


def _channel_weights(ffmpeg, track, deadline):
    channels = int(track["channels"])
    if channels <= 2:
        return np.ones(channels), "mono/stereo"
    # FFmpeg owns the mapping from a container layout name to PCM channel order.
    result = subprocess.run([ffmpeg, "-v", "quiet", "-layouts"], capture_output=True,
                            timeout=max(.01, deadline-time.monotonic()), check=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    layout = track.get("channel_layout")
    for line in result.stdout.decode().splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == layout:
            names = fields[1].split("+")
            if len(names) == channels:
                surround = {"BL", "BR", "BC", "SL", "SR"}
                return np.array([0 if n in {"LFE", "LFE2"} else 1.41 if n in surround else 1
                                 for n in names]), layout
    return np.ones(channels), "unspecified layout; equal-weight loudness estimate"


def observe_track(path, deadline, add, *, film=False, ears=False, sketch=None):
    bins = tools()
    common = ["-v", "error", "-protocol_whitelist", "file,pipe"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def remaining():
        if time.monotonic() >= deadline:
            raise TimeoutError("Audio timeline exceeded its wall-time limit")
        return deadline - time.monotonic()

    probe = subprocess.run([bins["ffprobe"], *common, "-show_entries",
                            "stream=index,codec_type,start_time,sample_rate,channels,channel_layout:stream_tags=title,handler_name", "-of", "json", str(path)],
                           capture_output=True, check=True, timeout=remaining(), creationflags=flags)
    streams = json.loads(probe.stdout)["streams"]
    track = next((s for s in streams if s["codec_type"] == "audio"), None)
    if track is None:
        if film:
            return "no audio stream"
        raise ValueError("Source has no audio stream")
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    offset = float(track.get("start_time", 0)) - float(video.get("start_time", 0)) if video else 0
    rate = int(track["sample_rate"])
    weights, layout = _channel_weights(bins["ffmpeg"], track, deadline)
    channels = len(weights)
    command = [bins["ffmpeg"], "-nostdin", *common, "-i", str(path), "-map", "0:a:0", "-ac", str(channels),
               "-f", "f32le", "pipe:1"]
    levels, labels, clipped, fine = [], [], [], []
    stereo = []
    sketch_positions = (np.arange(96) + np.random.default_rng(48).random(96))/96
    # Digital zero (every channel under -90 dBFS) is tracked per sample across reads.
    zero_floor, zero_start, zeros = 10 ** (-90 / 20), None, []
    previous_power = np.empty(0, dtype=np.float64)
    words = []
    speech_status = "no non-silent speech window"
    frames = 0
    # Carry enough signal for the K-filter settling time at a block boundary.
    prefix = np.empty((0, channels), np.float32)
    previous_voice = np.empty(0, np.float32)
    pending_voice = None

    def speech(voice, start, left, right):
        nonlocal speech_status
        if speech_status.startswith("unavailable") or not voice.size or np.max(np.abs(voice)) < .001:
            return
        try:
            decoded = timed_words(voice, deadline)
            speech_status = "Phonon-2 English, token-emission times"
            for a, b, text in decoded:
                if left <= a < right and any(c.isalnum() for c in text):
                    words.append((start+a, start+b, text))
        except (RuntimeError, ValueError, OSError) as exc:
            speech_status = "unavailable: " + str(exc)

    pending_asr = None
    with ThreadPoolExecutor(max_workers=1) as decoder, subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags) as proc:
        timer = threading.Timer(remaining(), proc.kill)
        timer.start()
        try:
            while raw := proc.stdout.read(8 * rate * channels * 4):
                remaining()
                pcm = np.frombuffer(raw, "<f4").reshape(-1, channels)
                start = frames / rate
                quiet = np.abs(pcm).max(axis=1) < zero_floor
                edges = np.flatnonzero(np.diff(np.concatenate(([zero_start is not None], quiet)).astype(np.int8)))
                for e in edges:
                    if quiet[e]:
                        zero_start = frames + e
                    else:
                        if frames + e - zero_start >= rate // 4:
                            zeros.append((zero_start, frames + e))
                        zero_start = None
                hop = rate // 100
                for i in range(0, len(pcm), hop):
                    fine.append(float(_db(np.mean(pcm[i:i + hop] ** 2))))
                frames += len(pcm)
                span = len(pcm) / rate
                gcd = math.gcd(rate, audio.SR)
                x = signal.resample_poly(pcm, audio.SR//gcd, rate//gcd, axis=0) if rate != audio.SR else pcm
                weighted = audio.k_weight(np.concatenate((prefix, x)))[len(prefix):]
                prefix = x[-4800:]
                powers_48k = np.concatenate((previous_power, (weighted * weighted) @ weights))
                integral = np.concatenate(([0.0], np.cumsum(powers_48k)))
                block_offset = len(previous_power)
                previous_power = powers_48k[-3 * audio.SR:].copy()
                # Preserve the loudest channel if a mono sum would cancel the signal.
                mono = x[:, weights > 0].mean(axis=1)
                powers = np.mean(x*x, axis=0)
                if np.mean(mono*mono) < .01 * powers.max():
                    mono = x[:, powers.argmax()]
                rhythm = audio.beats(mono) if span >= 2 else {}
                beats = rhythm.get("beatTimes", [])
                music = len(beats) >= 3 and rhythm.get("strength", 0) > 1.4
                if music:
                    add("tempo", offset+start, offset+start+span, f"bpm={rhythm['tempoBpm']}")
                    for t in beats:
                        add("beat", offset+start+t)
                if len(x) >= 2048:
                    flux, step = audio.onset_envelope(mono)
                    peaks, _ = signal.find_peaks(flux, distance=8, prominence=max(.04, float(flux.max())*.12))
                    for p in peaks:
                        add("onset", offset+start+p*step)
                        if ears and flux[p] >= max(.5,flux.max()*.45):
                            add("accent", offset+start+p*step)
                for i in range(math.ceil(len(pcm)*10/rate)):
                    a, b = i*rate//10, min(len(pcm), (i+1)*rate//10)
                    part = pcm[a:b]
                    db = float(_db(np.mean(part ** 2)))
                    levels.append(db)
                    if sketch is not None and channels <= 2 and len(sketch) < 36000:
                        # Irregular stratified samples avoid phase-locking to a musical pitch.
                        positions = np.minimum(len(part)-1,(sketch_positions*len(part)).astype(int))
                        points = part[positions]
                        sketch.append(points if channels == 2 else np.repeat(points,2,axis=1))
                    if ears and channels == 2:
                        mid = (part[:,0]+part[:,1])*.5
                        side = (part[:,0]-part[:,1])*.5
                        stereo.append((np.mean(mid*mid),np.mean(side*side)))
                    labels.append("silence" if db < -50 else "music" if music else "effects")
                    # Adjacent full-scale samples of the same sign indicate a flattened waveform.
                    rail = np.abs(part) >= 32767/32768
                    adjacent = rail[1:] & rail[:-1] & (np.signbit(part[1:]) == np.signbit(part[:-1]))
                    clipped.append(int(np.count_nonzero(np.pad(adjacent, ((1,0),(0,0))) |
                                                       np.pad(adjacent, ((0,1),(0,0))) | (np.abs(part) > 1))))
                    if (i+1)%10 == 0 or b == len(pcm):
                        end_sample = block_offset + min(len(x), round(b * audio.SR / rate))
                        begin_sample = max(0, end_sample - 3 * audio.SR)
                        samples = end_sample - begin_sample
                        power = (integral[end_sample] - integral[begin_sample]) / max(1, samples)
                        loudness = -.691 + _db(power)
                        second = (i//10)*rate
                        peak = audio.true_peak_db(pcm[second:b])
                        add("sound", offset+start+second/rate, offset+start+b/rate,
                            f"lufs={loudness:.1f} window={samples/audio.SR:.2f}s peak={peak:.1f}dBTP")
                voice = signal.resample_poly(mono, 1, 3)
                # Decode with a second of context on each side of an internal seam.
                if pending_voice is not None:
                    buf, t, left, right = pending_voice
                    if pending_asr is not None:
                        pending_asr.result()
                    pending_asr = decoder.submit(speech,np.concatenate((buf, voice[:16000])), t, left, right)
                left = len(previous_voice)/16000
                pending_voice = (np.concatenate((previous_voice, voice)), start-left, left, left+span)
                previous_voice = voice[-16000:]
            if proc.wait(timeout=remaining()):
                raise ValueError("Audio decode failed")
            if pending_asr is not None:
                pending_asr.result()
            if pending_voice is not None:
                speech(*pending_voice)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    remaining()
    if not frames:
        raise ValueError("Audio stream contained no samples")
    if zero_start is not None:
        zeros.append((zero_start, frames))
    for a, b in zeros:
        if b - a >= rate // 4:  # gaps between keystrokes or notes are not a silence
            add("zero", offset + a / rate, offset + b / rate, f"digital silence {((b - a) / rate):.3f}s, every sample under -90 dBFS")
    if ears:
        # The decoder can emit a word after a click or tone has already ended.
        # Keep the raw hypothesis navigable, but do not label digital silence as speech.
        supported = []
        for a,b,text in words:
            bins = fine[max(0,int(a*100)):max(1,math.ceil(b*100))]
            if bins and max(bins) > -85:
                supported.append((a,b,text))
            else:
                add("asr-candidate",offset+a,offset+b,json.dumps(text,ensure_ascii=False)+" no acoustic support")
        words = supported
    extra = {}
    if ears:
        from .ears import mix
        extra = {"picture": bool(video), "mix": mix(path, streams, track, deadline, offset, add, stereo, words, labels)}
        for a,b in zeros:
            if a > rate//10 and b < frames-rate//10 and .25 <= (b-a)/rate <= .5:
                left = fine[max(0,int(a/rate*100)-5):int(a/rate*100)]
                right = fine[math.ceil(b/rate*100):math.ceil(b/rate*100)+5]
                if left and right and min(np.median(left),np.median(right)) > -45:
                    add("dropout",offset+a/rate,offset+b/rate,"abrupt digital gap")
        for a,b,label in _ranges(labels):
            if label != "silence":
                add("music" if label == "music" else "fx",offset+a/10,offset+min(b/10,frames/rate),"estimated")
        # Describe musical form only in sustained rhythmic material, from its energy contour.
        music_bins = [i for i in range(0,len(levels),40) if labels[i:i+40].count("music") >= 20]
        for j,i in enumerate(music_bins):
            end = min(i+40,len(levels))
            prev = np.median(levels[max(0,i-40):i]) if i else levels[i]
            change = np.median(levels[i:end])-prev
            kind = ("intro" if j == 0 else "outro" if j == len(music_bins)-1 else
                    "build" if levels[end-1]-levels[i] > 4 else "drop" if change > 4 else "verse")
            add("section",offset+i/10,offset+min(end/10,frames/rate),f"kind={kind} estimated")
        phrase = []
        for word in words:
            if phrase and (word[0] - phrase[-1][1] > .45 or word[1]-phrase[0][0] > 7):
                add("speech",offset+phrase[0][0],offset+phrase[-1][1],json.dumps(" ".join(w[2] for w in phrase),ensure_ascii=False))
                phrase = []
            phrase.append(word)
        if phrase:
            add("speech",offset+phrase[0][0],offset+phrase[-1][1],json.dumps(" ".join(w[2] for w in phrase),ensure_ascii=False))
    for a, b, text in words:
        add("word", offset+a, offset+b, json.dumps(text, ensure_ascii=False))
        for i in range(max(0, int(a*10)-1), min(len(labels), math.ceil(b*10)+1)):
            if labels[i] != "silence":
                labels[i] = "speech"
    _events(levels, labels, clipped, offset, frames/rate, add, fine)
    return {**extra, "duration": round(frames/rate, 6), "start": offset, "sampleRate": rate, "measuredChannels": channels,
            "layout": layout, "speech": speech_status,
            "method": "Trailing 3 s ungated K-weighted LUFS (partial at start), 4x true peak; "
                      "silence below -50 dBFS RMS with edges to 10 ms; zero = digital silence from the samples (under -90 dBFS); "
                      "estimated rhythm, segments and level changes. LUFS rows are a trailing 3 s window: they lag a change by up to 3 s."}
