"""Deterministic listening for sound effects. No speech, music judgement or models.

Public entry points: check(file_or_set), sync(recording, events=...), and call().
Policy, finding kinds and the language sent to agents come from soundcraft.cl.
"""
from __future__ import annotations

import argparse
from functools import lru_cache, wraps
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

# The chat catalog reads DEFINITIONS in every fresh agent process. Load
# signal processing and the loudness observer only for actual audio work.
ROOT = Path(__file__).resolve().parents[2]
MEDIA = {'.wav', '.flac', '.aiff', '.aif', '.ogg', '.mp3', '.m4a', '.mp4', '.m4v', '.mov', '.webm', '.mkv'}
VIDEO = {'.mp4', '.m4v', '.mov', '.webm', '.mkv'}


@lru_cache(maxsize=1)
def policy():
    """The executable manual owns limits and whether a check may block."""
    lines = (ROOT / 'manuals/cl/soundcraft.cl').read_text(encoding='utf-8').splitlines()
    return json.loads(next(s[len('-- @ears '):] for s in lines if s.startswith('-- @ears ')))


# Listening holds the whole recording in memory, about 350 MB for each minute.
PUBLISH_MINUTES = 5  # on publishing, where nobody asked for it
ASKED_MINUTES = 10


class NoFfmpeg(RuntimeError):
    def __init__(self):
        super().__init__('Listening to this file needs ffmpeg, which is not on this computer. Install ffmpeg, or set NEYVIA_FFMPEG to where it lies')


def _run(args, **kw):
    try:
        return subprocess.run(args, capture_output=True, timeout=kw.pop('timeout', 180),
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **kw)
    except FileNotFoundError:
        raise NoFfmpeg() from None


def _ffmpeg():
    tool = os.environ.get('NEYVIA_FFMPEG') or shutil.which('ffmpeg')
    if not tool:
        raise NoFfmpeg()
    return tool


def _ffprobe():
    return shutil.which('ffprobe') or str(Path(_ffmpeg()).with_name('ffprobe.exe' if os.name == 'nt' else 'ffprobe'))


def _minutes(path):
    """How long a file plays, read without loading its sound. None when nothing says it."""
    if Path(path).suffix.lower() == '.wav':
        import wave
        from scipy.io import wavfile
        try:
            with wave.open(str(path), 'rb') as sound:
                # A recording that was cut off names more than it holds.
                frames = min(sound.getnframes(), Path(path).stat().st_size // (sound.getsampwidth() * sound.getnchannels()))
                return frames / sound.getframerate() / 60
        except (wave.Error, EOFError, ZeroDivisionError):
            pass  # float samples, for one
        try:
            rate, samples = wavfile.read(path, mmap=True)
            return len(samples) / rate / 60
        except (ValueError, NotImplementedError):
            pass
    # A recording straight from a browser names no length in its header; its last packet does.
    for wanted in (['-show_entries', 'format=duration'], ['-select_streams', 'a:0', '-show_entries', 'packet=pts_time']):
        done = _run([_ffprobe(), '-v', 'error', *wanted, '-of', 'csv=p=0', str(path)])
        for line in reversed(done.stdout.decode(errors='replace').splitlines()):
            try:
                return float(line.strip().strip(',')) / 60
            except ValueError:
                continue
    return None


def _too_long(path, most):
    """Why this file is not listened to as a whole, or None."""
    minutes = _minutes(path)
    if minutes is None or minutes <= most:
        return None
    return f'It plays {minutes:.0f} minutes, and listening works on up to {most}. Cut out the part that matters and listen to that'


def _short_enough(path):
    path = Path(path).expanduser().resolve()
    reason = path.is_file() and path.suffix.lower() in MEDIA and _too_long(path, ASKED_MINUTES)
    if reason:
        raise ValueError(reason)


def decode(path):
    """Decode at the existing BS.1770 observer's 48 kHz; keep L/R for mono checks."""
    import numpy as np
    from scipy import signal
    from . import laya_video_audio as audio
    path = Path(path).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() not in MEDIA:
        raise ValueError('Supply an existing audio or video file')
    if path.suffix.lower() == '.wav':
        from scipy.io import wavfile
        try:
            rate, raw = wavfile.read(path)
        except (ValueError, NotImplementedError):
            raw = None  # e.g. ADPCM WAV: let the installed ffmpeg decode it
        if raw is not None:
            if np.issubdtype(raw.dtype, np.integer):
                info = np.iinfo(raw.dtype)
                center = (info.max + 1) / 2 if info.min == 0 else 0
                x = (raw.astype(float) - center) / (center or -info.min)
            else:
                x = raw.astype(float)
            if x.ndim == 1:
                x = np.column_stack([x, x])
            if x.ndim == 2 and x.shape[1] == 2:
                if rate != audio.SR:
                    divisor = math.gcd(rate, audio.SR)
                    x = signal.resample_poly(x, audio.SR // divisor, rate // divisor, axis=0)
                if not len(x) or not np.isfinite(x).all():
                    raise ValueError('Audio is empty or has non-finite samples')
                return x
    done = _run([_ffmpeg(), '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                 '-i', str(path), '-map', '0:a:0', '-vn', '-ac', '2', '-ar', str(audio.SR),
                 '-af', 'aresample=async=1:first_pts=0', '-f', 'f32le', '-'])
    if done.returncode:
        raise ValueError('Audio could not be decoded: ' + done.stderr.decode(errors='replace')[-300:])
    x = np.frombuffer(done.stdout, '<f4').reshape(-1, 2).astype(float)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError('Audio is empty or has non-finite samples')
    return x


def _db(value):
    import numpy as np
    return float(20 * np.log10(max(float(value), 1e-9)))


def _rms(x):
    import numpy as np
    return float(np.sqrt(np.mean(np.square(x)))) if np.size(x) else 0.0


def _loudness(x):
    import numpy as np
    from . import laya_video_audio as audio
    # BS.1770's 400 ms gate is undefined for many UI effects. Report the short
    # K-weighted energy explicitly rather than calling every short effect -70 LUFS.
    if len(x) >= int(.4 * audio.SR):
        return float(audio.integrated_lufs(x)), 'BS.1770 gated LUFS'
    power = np.mean(audio.k_weight(x) ** 2, axis=0).sum()
    return float(-.691 + 10 * np.log10(max(power, 1e-12))), 'short K-weighted LUFS estimate'


def _true_peak(x):
    """audio.true_peak_db ten seconds at a time: four times the samples of a whole recording need gigabytes. The blocks
    overlap by more than the filter reaches, so the figure is the same."""
    import numpy as np
    from . import laya_video_audio as audio
    from scipy import signal
    block, reach, peak = 10 * audio.SR, 64, 0.0
    for start in range(0, len(x), block):
        first = max(0, start - reach)
        up = signal.resample_poly(x[first:start + block + reach], 4, 1, axis=0)
        peak = max(peak, float(np.max(np.abs(up[(start - first) * 4:(start - first + block) * 4]))))
    return float(20 * np.log10(peak + 1e-12))


def _spectrum(x):
    """signal.welch over the whole recording, some 45 seconds at a time: the same average for a fraction of the memory."""
    from scipy import signal
    from . import laya_video_audio as audio
    size = min(4096, len(x))
    step = size - size // 2
    count = (len(x) - size // 2) // step
    total = 0.0
    for first in range(0, count, 1000):
        some = min(1000, count - first)
        frequencies, power = signal.welch(x[first * step:(first + some - 1) * step + size], audio.SR, nperseg=size, axis=0)
        total = total + power * some
    return frequencies, total / count


def _finding(name, where, value, limit, at=0.0, *, uncertain=False, **extra):
    rule = policy()['checks'][name]
    return {'check': 'ears.' + name, 'kind': 'unusual' if uncertain else rule['kind'],
            'where': str(where), 'value': value, 'limit': limit, 'medium': 'sound',
            'at': round(float(at), 6), 'message': rule['text'], **extra}


def _finish(findings, paths, measurements=None, on_purpose=(), *, notes=()):
    silent = set(on_purpose or ())
    for f in findings:
        if f['check'] in silent or f['check'].removeprefix('ears.') in silent:  # a brief may name 'clipping' or 'ears.clipping'
            f['silenced'] = True
    active = [f for f in findings if not f.get('silenced')]
    broken = sum(f['kind'] == 'broken' for f in active)
    unusual = sum(f['kind'] == 'unusual' for f in active)
    loud = 'loudness off target' if any(f['check'] == 'ears.loudness' for f in active) else (
        'loudness on target' if measurements and any('loudnessLufs' in m for m in measurements.values()) else 'loudness not measured')
    summary = f'{broken} broken, {unusual} unusual, {loud}'
    lines = []
    for f in findings:
        value = json.dumps(f['value'], ensure_ascii=False, separators=(',', ':'))
        lines.append(f"F {f['check']} kind:{f['kind']} medium:sound at:{f['at']:g} where:{json.dumps(f['where'])} value:{value} limit:{json.dumps(f['limit'])}" + (' silenced:true' if f.get('silenced') else ''))
    blocks = [{'type': 'audio', 'src': _playback(p), 'label': Path(p).name,
               'marks': [{'at': f['at'], 'label': policy()['checks'][f['check'].removeprefix('ears.')].get('label', f['message']) + (' (on purpose)' if f.get('silenced') else '')}
                         for f in findings if f.get('source', f['where'].split(' | ')[0]) == str(p)]} for p in paths]
    from .laya_audio_review import sha_file
    identity = hashlib.sha256(json.dumps([[(str(p), sha_file(p)) for p in paths], findings], sort_keys=True).encode()).hexdigest()[:20]
    card = {'title': 'Listening report', 'report': 'comparison', 'id': 'ears-' + identity,
            'dismissible': True, 'ui': [{'type': 'text', 'text': summary}, *blocks]}
    return {'ok': broken == 0, 'listened': True, 'summary': summary, 'findings': findings,
            'measurements': measurements or {}, 'notes': list(notes),
            'cl': summary + ('\n' + '\n'.join(sorted(lines, key=lambda s: (len(s), s))) if lines else ''),
            'card': card, 'display': '```neyvia-ui\n' + json.dumps(card, ensure_ascii=False) + '\n```'}


def _playback(path):
    """Retain a seekable PCM listening copy for browser-unsupported containers."""
    import numpy as np
    if Path(path).suffix.lower() in {'.wav', '.mp3', '.m4a', '.mp4', '.ogg', '.webm', '.flac'}:
        return str(path)
    from .runtimes.base import neyvia_managed_runtime_root
    from .laya_audio_review import sha_file
    folder = neyvia_managed_runtime_root() / 'ears' / 'playback'
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / (sha_file(path) + '.wav')
    if not output.is_file():
        from scipy.io import wavfile
        samples = decode(path)
        # Playback is PCM16 for browser support; findings always use original PCM.
        fd, name = tempfile.mkstemp(dir=folder, suffix='.tmp.wav')
        os.close(fd)
        temporary = Path(name)
        from . import laya_video_audio as audio
        wavfile.write(temporary, audio.SR, (np.clip(samples, -1, 1) * 32767).astype(np.int16))
        os.replace(temporary, output)
    return str(output)


def _brief_silences(session_id, on_purpose):
    names = list(on_purpose or ())
    if session_id:
        try:
            from .intent_brief import load
        except ImportError:
            pass
        else:
            brief = load(session_id)
            names.extend((brief or {}).get('onPurpose', []))
    return names


def inspect_samples(x, where, *, use='game', effect_type='generic', loop=False, target=None,
                    edit_points=(), recording=False):
    """Measured facts and single-file findings; sample arrays are always 48 kHz."""
    import numpy as np
    from scipy import signal
    from . import laya_video_audio as audio
    p = policy()
    profile = p['profiles'][use]
    limits = {**p['limits'], **p['types'].get(effect_type, p['types']['generic'])}
    findings = []
    add = lambda name, value, limit, at=0.0: findings.append(_finding(name, where, value, limit, at))
    power = np.sqrt(np.mean(x ** 2, axis=1))  # anti-phase stereo is not silence
    peak = float(np.max(np.abs(x)))
    loud, method = _loudness(x)
    true_peak = _true_peak(x)
    desired = float(target if target is not None else profile['lufs'])
    active = np.flatnonzero(power > max(10 ** (limits['silenceDb'] / 20), power.max() * .015))
    begin, end = (int(active[0]), int(active[-1])) if len(active) else (0, 0)
    facts = {'durationS': len(x) / audio.SR, 'activeDurationS': (end - begin) / audio.SR,
             'loudnessLufs': round(loud, 3), 'loudnessMethod': method, 'targetLufs': desired,
             'peakDbfs': round(_db(peak), 3), 'truePeakDbtp': round(true_peak, 3),
             'leadingSilenceS': begin / audio.SR, 'dcOffset': np.mean(x, axis=0).tolist()}
    clipped = np.flatnonzero(np.any(np.abs(x) >= .999, axis=1))
    if not len(active) and not recording:
        add('missing', 'silent effect file', 'audible effect')
    if len(clipped):
        add('clipping', len(clipped), 0, clipped[0] / audio.SR)
    if abs(loud - desired) > profile['toleranceLu']:
        add('loudness', round(loud, 2), f"{desired:g} +/- {profile['toleranceLu']} LU")
    if true_peak > profile['peakDbtp']:
        add('peak', round(true_peak, 2), profile['peakDbtp'], np.argmax(power) / audio.SR)
    if np.max(np.abs(np.mean(x, axis=0))) > limits['dc']:
        add('dc-offset', round(float(np.max(np.abs(np.mean(x, axis=0)))), 5), limits['dc'])
    # Compare a step with its local derivative floor, so smooth oscillation is
    # not called a click merely because the effect has a high frequency.
    diff = np.max(np.abs(np.diff(x, axis=0)), axis=1)
    candidates = np.flatnonzero(diff > limits['clickJump'])
    if candidates.size:
        local = signal.medfilt(diff, 31) if len(diff) >= 31 else np.zeros_like(diff)
        candidates = candidates[diff[candidates] > limits['clickRatio'] * (local[candidates] + .0001)]
    positions = list(candidates + 1)
    if power[0] > limits['clickJump']:
        positions.insert(0, 0)
    if power[-1] > limits['clickJump']:
        positions.append(len(x) - 1)
    for t in edit_points:
        i = int(float(t) * audio.SR)
        if 0 < i < len(x) and np.max(np.abs(x[i] - x[i - 1])) > limits['editJump']:
            positions.append(i)
    last = -audio.SR
    for i in sorted(set(positions)):
        if i - last > int(.01 * audio.SR):
            jump = float(diff[i - 1]) if i > 0 else float(power[0])
            if i == len(x) - 1:
                jump = max(jump, float(power[-1]))
            add('click', round(jump, 4), limits['clickJump'], i / audio.SR)
            last = i
    tail_end = len(x)
    # Encoder padding must not hide an abrupt tail. A genuinely decayed effect
    # reaches this small floor with energy already well below the tail limit.
    if not recording and not loop:
        audible = np.flatnonzero(power > max(.002, power.max() * .005))
        if len(audible):
            tail_end = int(audible[-1]) + 1
    tail = _rms(x[max(0, tail_end - int(.01 * audio.SR)):tail_end])
    prev = _rms(x[max(0, tail_end - int(.02 * audio.SR)):max(0, tail_end - int(.01 * audio.SR))])
    if tail > limits['tailRms'] and tail > prev * limits['tailRatio'] and not loop:
        add('tail-cut', round(_db(tail), 2), _db(limits['tailRms']), (tail_end - 1) / audio.SR)
    # An interface sound must answer at once; a film may open quietly on purpose, so its profile sets its own limit.
    leading = profile.get('leadingS', limits['leadingS'])
    if not recording and begin / audio.SR > leading:
        add('leading-silence', round(begin / audio.SR, 4), leading)
    # Spectrum is energy averaged across channels, so cancellation cannot hide mud.
    frequencies, spectrum = _spectrum(x)
    energy = spectrum.sum(axis=1)
    total = max(float(energy.sum()), 1e-15)
    low = float(energy[frequencies < limits['lowHz']].sum() / total)
    high = float(energy[frequencies > limits['highHz']].sum() / total)
    facts.update(lowFraction=round(low, 4), highFraction=round(high, 4))
    if low > limits['lowFraction']:
        add('low-mud', round(low, 4), limits['lowFraction'])
    if high > limits['highFraction']:
        add('harsh-highs', round(high, 4), limits['highFraction'])
    mono_loss = _db(_rms(x.mean(axis=1)) / max(_rms(x), 1e-12))
    facts['monoLossDb'] = round(mono_loss, 3)
    if peak > .001 and mono_loss < limits['monoLossDb']:
        add('mono-cancellation', round(mono_loss, 2), limits['monoLossDb'])
    if loop:
        jump = float(np.max(np.abs(x[-1] - x[0])))
        facts['loopJump'] = jump
        if jump > limits['editJump']:
            add('loop-click', round(jump, 4), limits['editJump'], len(x) / audio.SR)
    return facts, findings


def _signature(x):
    import numpy as np
    from scipy import signal
    mono = x.mean(axis=1)
    # Compare the audible region, independently of padding and gain.
    active = np.flatnonzero(np.abs(mono) > max(np.max(np.abs(mono)) * .02, 1e-5))
    if not len(active):
        return np.zeros(512)
    return signal.resample(mono[active[0]:active[-1] + 1], 512)


def check(files, *, use='game', effect_type='generic', loop=False, target=None, edit_points=(),
          on_purpose=(), session_id=None):
    """A path, directory, or list of paths / {file,event,repeats,actionDuration,...}."""
    import numpy as np
    if isinstance(files, (str, Path)):
        path = Path(files)
        files = sorted(str(p) for p in path.iterdir() if p.suffix.lower() in MEDIA) if path.is_dir() else [str(path)]
    if not files:
        raise ValueError('Name at least one sound')
    rows = [dict(r) if isinstance(r, dict) else {'file': str(r)} for r in files]
    findings, measurements, signatures = [], {}, []
    for row in rows:
        path = str(Path(row['file']).expanduser().resolve())
        _short_enough(path)
        x = decode(path)
        facts, found = inspect_samples(x, path, use=row.get('use', use), effect_type=row.get('type', effect_type),
                                       loop=row.get('loop', loop), target=row.get('target', target), edit_points=row.get('editPoints', edit_points))
        row['file'] = path
        measurements[path] = facts
        findings.extend(found)
        if len(rows) > 1 or row.get('event'):
            signatures.append(_signature(x))
        if row.get('actionDuration') is not None and facts['activeDurationS'] > max(float(row['actionDuration']) * policy()['limits']['lengthRatio'], float(row['actionDuration']) + policy()['limits']['lengthSlackS']):
            findings.append(_finding('too-long', path, round(facts['activeDurationS'], 3), row['actionDuration']))
    if len(rows) > 1:
        levels = np.array([measurements[r['file']]['loudnessLufs'] for r in rows])
        if np.ptp(levels) > policy()['limits']['setSpreadLu']:
            i = int(np.argmax(np.abs(levels - np.median(levels))))
            findings.append(_finding('set-levels', rows[i]['file'], round(float(np.ptp(levels)), 3), policy()['limits']['setSpreadLu']))
        for i, sa in enumerate(signatures):
            for j in range(i):
                sb = signatures[j]
                similarity = float(abs(sa @ sb) / max(np.linalg.norm(sa) * np.linalg.norm(sb), 1e-12))
                if similarity > policy()['limits']['similarity'] and rows[i].get('event') != rows[j].get('event'):
                    findings.append(_finding('indistinguishable', rows[i]['file'] + ' | ' + rows[j]['file'], round(similarity, 4), policy()['limits']['similarity'], source=rows[i]['file']))
                elif similarity > policy()['limits']['similarity'] and not rows[i].get('event'):
                    findings.append(_finding('indistinguishable', rows[i]['file'] + ' | ' + rows[j]['file'], round(similarity, 4), policy()['limits']['similarity'], source=rows[i]['file']))
    for event in {r.get('event') for r in rows if r.get('event')}:
        group = [i for i, r in enumerate(rows) if r.get('event') == event]
        repeats = max(int(rows[i].get('repeats', 1)) for i in group)
        if repeats < policy()['limits']['repeatCount']:
            continue
        variants = set()
        for i in group:
            signature = signatures[i]
            variants.add((signature / max(np.linalg.norm(signature), 1e-12)).round(3).tobytes())
        if len(variants) == 1:
            findings.append(_finding('no-variation', rows[group[0]]['file'], f'{event}: {repeats} repeats, one variant', 'multiple variants'))
    return _finish(findings, [r['file'] for r in rows], measurements, _brief_silences(session_id, on_purpose))


def onsets(x):
    """Broadband amplitude novelty, refined to the attack's first audible sample.

    Unlike the existing low-band beat observer this finds high UI ticks too. A
    steady bed is subtracted in the envelope; no claim of source separation.
    """
    import numpy as np
    from scipy import signal
    from . import laya_video_audio as audio
    hop = 240
    power = np.sqrt(np.mean(x ** 2, axis=1))
    count = len(power) // hop
    if count < 3:
        return []
    env = np.sqrt(np.mean(power[:count * hop].reshape(count, hop) ** 2, axis=1))
    baseline = signal.medfilt(env, 21)
    novelty = np.maximum(env - baseline, 0)
    threshold = max(.003, float(novelty.max()) * .12)
    peaks, _ = signal.find_peaks(novelty, height=threshold, prominence=threshold, distance=12)
    # Include a sound that begins at time zero.
    if env[0] > .003:
        peaks = np.r_[0, peaks]
    found = []
    for k in peaks:
        i = int(k) * hop
        floor = max(.002, env[k] * .08)
        left = max(0, i - int(.12 * audio.SR))
        audible = np.flatnonzero(power[left:i + hop] < floor)
        start = left + int(audible[-1]) + 1 if len(audible) else left
        if not found or (start / audio.SR - found[-1]['at']) > .05:
            found.append({'at': round(start / audio.SR, 6), 'peak': round(_db(env[k]), 3)})
    return found


def _events(data, base):
    if not isinstance(data, dict) or data.get('schema') != 'neyvia.sfx-events.v1':
        raise ValueError('Event logs must use schema neyvia.sfx-events.v1')
    if not isinstance(data.get('events', []), list) or not isinstance(data.get('stems', []), list):
        raise ValueError('events and stems must be arrays')
    events = []
    for row in data.get('events', []):
        at = float(row['at'])
        if not math.isfinite(at) or at < 0 or not isinstance(row.get('name'), str):
            raise ValueError('Events need a name and finite nonnegative at in recording seconds')
        if 'needsSound' in row and type(row['needsSound']) is not bool:
            raise ValueError('needsSound must be true or false')
        if 'duration' in row and (not math.isfinite(float(row['duration'])) or float(row['duration']) <= 0):
            raise ValueError('Event duration must be finite and positive')
        events.append({**row, 'at': at, 'needsSound': bool(row.get('needsSound', row['name'] in policy()['requiredEvents'])), 'explicit': True})
    stems = []
    for row in data.get('stems', []):
        path = Path(row['file']).expanduser()
        start = float(row.get('start', 0))
        if not math.isfinite(start) or start < 0 or row.get('role', 'effect') not in ('effect', 'music', 'speech'):
            raise ValueError('Stems need nonnegative start seconds and role effect, music or speech')
        stems.append({**row, 'file': str((base / path).resolve() if not path.is_absolute() else path), 'start': start})
    return events, stems


def visible_events(path):
    """Measured local picture changes, plus T5's effect envelopes when available.

    T5 envelopes compare every frame with the first one, so things that appear
    and stay on screen merge into one span whose peak is the last appearance.
    Used alone, every earlier appearance lost its cause and its sound became an
    orphan (13 Nov PC run: 103 of 400 clean cases). The frame-to-frame detector
    keeps each onset; T5 peaks add causes it did not measure.
    """
    rows, notes = _picture_changes(path)
    try:
        from .vfx_review import events
    except ImportError:
        events = None
    if events:
        try:
            spans = events(str(path))
        except ValueError:
            spans = []  # incomplete decode: the measured local changes still stand
        except subprocess.TimeoutExpired:
            spans = []
            notes = [*notes, 'This computer was too busy for the second look at the picture, so a sound may be listed without its cause. Listen again later.']
        rows += [{'name': r['name'], 'at': float(r['peak']), 'where': r['where'],
                  'needsSound': r['name'] in policy()['requiredEvents'], 'explicit': False}
                 for r in spans if all(abs(float(r['peak']) - o['at']) > .05 for o in rows)]
    rows.sort(key=lambda r: r['at'])
    return rows, notes


def _picture_changes(path):
    """Appearances, cuts and motion from small decoded frames with measured PTS."""
    import numpy as np
    from .motion_review import every_frame, visible_changes
    from scipy import signal
    from .perception_video import extract_frame
    # Decode small frames with PTS from showinfo, not an assumed frame rate.
    done = every_frame(_run, [_ffmpeg(), '-nostdin', '-v', 'info', '-i', str(path), '-an', '-vf',
                              'scale=160:90,format=gray,showinfo', '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
    import re
    pts = [float(v) for v in re.findall(r'pts_time:([\d.e+-]+)', done.stderr.decode(errors='replace'))]
    frames = np.frombuffer(done.stdout, np.uint8)
    if done.returncode or not pts or frames.size != len(pts) * 160 * 90:
        raise ValueError('Picture could not be decoded with presentation times')
    frames = frames.reshape(-1, 90, 160)
    # Some frames at a time: a minute of picture as floating point numbers takes 200 MB, and the differences as much again.
    difference = np.r_[0, *(np.mean(np.abs(np.diff(frames[i:i + 257].astype(np.int16), axis=0)), axis=(1, 2)) for i in range(0, len(frames) - 1, 256))]
    peaks, _ = signal.find_peaks(difference, height=policy()['limits']['motionChange'], distance=3)
    with tempfile.TemporaryDirectory(prefix='neyvia-ears-frames-') as tmp:
        from PIL import Image
        rows = []
        for i in peaks:
            pair = []
            # The selected-frame observer enforces its existing observation limit.
            if Path(path).stat().st_size <= 20_000_000:
                png, _ = extract_frame(Path(path), Path(tmp), int(i))
            else:
                png = Path(tmp) / f'{i}.png'
                Image.fromarray(frames[i]).save(png)
            before = Path(tmp) / f'{i}-before.png'
            Image.fromarray(frames[i - 1]).save(before)
            pair.extend([{'t': pts[i - 1] * 1000, 'file': str(before)}, {'t': pts[i] * 1000, 'file': str(png)}])
            changes = visible_changes(pair)
            if len(changes) > 1:
                fraction = float(np.mean(np.abs(frames[i].astype(float) - frames[i - 1]) > 30))
                added = float(np.mean((frames[i] > 60) & (frames[i - 1] < 30)))
                appearing = .005 < fraction < .35 and added > fraction * .65
                cut = difference[i] >= policy()['limits']['cutChange'] and not appearing
                rows.append({'name': 'appear' if appearing else ('cut' if cut else 'motion'), 'at': pts[i], 'needsSound': appearing,
                             'explicit': False, 'where': 'picture'})
    return rows, ['Inferred appearances suggest sound; missing effects are advisory until a log or brief requires one. Cuts and motion alone do not require sound.']


def _voice_over_bed(tracks, length):
    """How far the music sits under the voice while the voice speaks, from aligned speech and music stems.

    Words are the 50 ms windows of the speech stem within 30 dB of its loudest; the bed is measured in exactly those
    windows, so the quiet before and after the voice does not flatter the duck."""
    import numpy as np
    from . import laya_video_audio as audio
    speech = [(s, a) for s, a in tracks if s.get('role') == 'speech']
    music = [(s, a) for s, a in tracks if s.get('role') == 'music']
    if not speech or not music:
        return None

    def placed(rows):
        out = np.zeros((length, 2))
        for stem, samples in rows:
            a = int(stem['start'] * audio.SR)
            b = min(length, a + len(samples))
            if b > a:
                out[a:b] += samples[:b - a]
        return out

    hop = int(.05 * audio.SR)
    count = length // hop
    if count < 2:
        return None
    power = lambda y: np.mean(y[:count * hop].reshape(count, hop, 2) ** 2, axis=(1, 2))  # noqa: E731
    voice, bed = power(placed(speech)), power(placed(music))
    words = voice > max(voice.max() * 10 ** (-30 / 10), 1e-10)
    if not words.any():
        return None
    under = 10 * np.log10(max(float(voice[words].mean()), 1e-15) / max(float(bed[words].mean()), 1e-15))
    return {'bedUnderVoiceDb': round(float(under), 2), 'voiceStartS': round(float(np.flatnonzero(words)[0] * hop / audio.SR), 3),
            'voiceSeconds': round(float(words.sum() * hop / audio.SR), 2)}


def sync(recording=None, *, events=None, use='film', target=None, on_purpose=(), session_id=None):
    """Listen against visible events or a portable event log. All clocks are seconds."""
    import numpy as np
    from scipy import signal
    from scipy.optimize import linear_sum_assignment
    from . import laya_video_audio as audio
    data, base = None, Path.cwd()
    if isinstance(events, (str, Path)):
        log = Path(events).expanduser().resolve()
        base = log.parent
        data = json.loads(log.read_text(encoding='utf-8'))
    elif isinstance(events, dict):
        data = events
    if recording is None and data:
        recording = base / data['recording']
    if recording is None:
        raise ValueError('Name a recording or an event log with recording')
    path = str(Path(recording).expanduser().resolve())
    _short_enough(path)
    try:
        x = decode(path)
    except ValueError:
        if Path(path).suffix.lower() not in VIDEO:
            raise
        # A silent video may still contain events which explicitly require sound.
        done = _run([_ffprobe(), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', path])
        info = json.loads(done.stdout) if done.returncode == 0 else {}
        if any(s.get('codec_type') == 'audio' for s in info.get('streams', [])) or not info.get('format', {}).get('duration'):
            raise
        x = np.zeros((int(float(info['format']['duration']) * audio.SR), 2))
    facts, findings = inspect_samples(x, path, use=use, target=target, recording=True)
    notes = []
    if data is not None:
        expected, stems = _events(data, base)
    else:
        if Path(path).suffix.lower() not in VIDEO:
            raise ValueError('For an audio recording, supply an event log')
        expected, notes = visible_events(path)
        stems = []
    duration = len(x) / audio.SR
    if any(e['at'] > duration + .02 for e in expected):
        raise ValueError('An event falls outside the recording; align the log clock first')
    sounds = onsets(x)
    # With stems, each effect's measured onset is identifiable even when simultaneous
    # effects or a music bed collapse into one transient in the final mix.
    tracks = []
    for stem in stems:
        _short_enough(stem['file'])
        samples = decode(stem['file'])
        tracks.append((stem, samples))
    effect_tracks = [(s, a) for s, a in tracks if s.get('role', 'effect') == 'effect']
    stem_samples = {s['file']: (s, a) for s, a in effect_tracks}
    voice = _voice_over_bed(tracks, len(x))
    if voice:
        facts.update(voice)
        if voice['bedUnderVoiceDb'] < policy()['limits']['voiceBedDb']:
            findings.append(_finding('voice-masked', path, voice['bedUnderVoiceDb'], policy()['limits']['voiceBedDb'],
                                     voice['voiceStartS'], source=path))
    if effect_tracks:
        sounds = []
        for stem, samples in effect_tracks:
            starts = onsets(samples)
            if not starts:
                active = np.flatnonzero(np.max(np.abs(samples), axis=1) > .003)
                starts = [{'at': active[0] / audio.SR, 'peak': _db(_rms(samples))}] if len(active) else []
            sounds.extend([{**r, 'at': r['at'] + stem['start'], 'stem': stem['file'], 'event': stem.get('event')} for r in starts])
    elif tracks:
        # Known, aligned music is a masker, not an uncaused effect. Subtract its
        # supplied playback-level reference before looking for effect attacks.
        residual = x.copy()
        for stem, samples in tracks:
            start = int(stem['start'] * audio.SR)
            end = min(len(residual), start + len(samples))
            if end > start:
                residual[start:end] -= samples[:end - start]
        sounds = onsets(residual)
    sounds.sort(key=lambda s: s['at'])
    tolerance = policy()['limits']
    # A clearly quieter re-attack shortly after a louder onset is that effect's
    # own decaying noise: it neither answers an event nor needs a cause.
    decay = {j for j, sound in enumerate(sounds) if not sound.get('stem') and any(
        0 < sound['at'] - s['at'] <= tolerance['orphanTailS'] and s['peak'] - sound['peak'] >= tolerance['orphanTailDb']
        for s in sounds[:j])}
    matching = {}
    if expected and sounds:
        cost = np.abs(np.subtract.outer([e['at'] for e in expected], [s['at'] for s in sounds]))
        cost[:, sorted(decay)] = 1e6
        # Dummy slots allow missing/orphan events. Prefer globally feasible pairings
        # over greedy nearest-neighbour assignment when events are close together.
        padded = np.full((len(expected) + len(sounds), len(sounds) + len(expected)), tolerance['pairS'])
        padded[:len(expected), :len(sounds)] = np.where(cost <= tolerance['pairS'], cost, 1e6)
        padded[len(expected):, len(sounds):] = 0
        ei, si = linear_sum_assignment(padded)
        matching = {int(i): int(j) for i, j in zip(ei, si) if i < len(expected) and j < len(sounds) and cost[i, j] <= tolerance['pairS']}
    # An app can name a source event on a stem. Identity then establishes the
    # cause even outside the ambiguous nearest-event window (e.g. a 1 s delay).
    named = {}
    for i, event in enumerate(expected):
        candidates = [j for j, sound in enumerate(sounds) if j not in named.values() and sound.get('event') == event.get('id', event['name'])]
        if candidates:
            named[i] = min(candidates, key=lambda j: abs(sounds[j]['at'] - event['at']))
    if named:
        matching = {i: j for i, j in matching.items() if i not in named and j not in named.values()}
        matching.update(named)
    for i, event in enumerate(expected):
        at = event['at']
        where = path + ' | ' + str(event.get('where', event['name']))
        if i not in matching:
            if event['needsSound']:
                findings.append(_finding('missing', where, event['name'], 'audible onset', at, source=path, uncertain=not event.get('explicit')))
            continue
        sound = sounds[matching[i]]
        offset = (sound['at'] - at) * 1000
        if event['needsSound'] and offset > tolerance['lateMs']:
            findings.append(_finding('late', where, round(offset, 2), tolerance['lateMs'], at, source=path, offsetMs=round(offset, 2)))
        elif event['needsSound'] and offset < -tolerance['earlyMs']:
            findings.append(_finding('early', where, round(offset, 2), -tolerance['earlyMs'], at, source=path, offsetMs=round(offset, 2)))
        if event.get('duration') is not None:
            action = float(event['duration'])
            if action <= 0 or not math.isfinite(action):
                raise ValueError('Event duration must be finite and positive')
            if sound.get('stem') in stem_samples:
                # Measure the effect on its own stem: in the mix a music bed keeps every effect "sounding"
                # until the next onset (8 Dec trailers: 10-27 s for clicks of a tenth of a second).
                stem, source = stem_samples[sound['stem']]
                start = max(0, int((sound['at'] - stem['start']) * audio.SR))
                later = [s['at'] for s in sounds if s.get('stem') == sound['stem'] and s['at'] > sound['at'] + .01]
                end = min(len(source), int((min(later, default=stem['start'] + len(source) / audio.SR) - stem['start']) * audio.SR))
            else:
                source = x
                start = int(sound['at'] * audio.SR)
                later = [s['at'] for s in sounds if s['at'] > sound['at'] + .01]
                end = min(len(x), int(min(later, default=duration) * audio.SR))
            segment = np.max(np.abs(source[start:end]), axis=1)
            audible = np.flatnonzero(segment > max(.003, float(segment.max()) * .015)) if len(segment) else []
            effect_duration = (audible[-1] + 1) / audio.SR if len(audible) else 0
            if effect_duration > max(action * tolerance['lengthRatio'], action + tolerance['lengthSlackS']):
                findings.append(_finding('too-long', where, round(effect_duration, 3), action, at, source=path))
    if expected or data is not None:
        for j, sound in enumerate(sounds):
            same_moment = sound.get('event') and any(sound['event'] == e.get('id', e['name']) for e in expected)
            if j not in matching.values() and not same_moment and j not in decay:
                findings.append(_finding('orphan', path, sound['at'], 'causing event', sound['at'], uncertain=not all(e.get('explicit') for e in expected)))
    for j, sound in enumerate(sounds):
        group = [s for s in sounds[j:] if s['at'] - sound['at'] <= tolerance['pileS'] and s['peak'] > tolerance['loudDb']]
        if len(group) >= tolerance['pileCount'] and (j == 0 or sound['at'] - sounds[j - 1]['at'] > tolerance['pileS']):
            findings.append(_finding('pileup', path, len(group), tolerance['pileCount'] - 1, sound['at']))
    for stem, samples in effect_tracks:
        a = int(stem['start'] * audio.SR)
        b = min(len(x), a + len(samples))
        if a >= b:
            raise ValueError('An effect stem falls outside the recording')
        # Compare within audible effect samples, not silence around its tail.
        active = np.max(np.abs(samples[:b - a]), axis=1) > max(.003, np.max(np.abs(samples)) * .1)
        if not active.any():
            continue
        other = np.zeros((b - a, 2))
        for rival, rival_samples in tracks:
            if rival is stem:
                continue
            if stem.get('event') and rival.get('event') == stem['event'] and rival.get('role', 'effect') == 'effect':
                continue  # several layers of one cue are one causal effect
            ra = int(rival['start'] * audio.SR)
            lo, hi = max(a, ra), min(b, ra + len(rival_samples))
            if hi > lo:
                other[lo - a:hi - a] += rival_samples[lo - ra:hi - ra]
        # Frequency overlap matters: a low rumble need not cover a bright UI tick.
        _, ps = signal.welch(samples[:b - a][active], audio.SR, nperseg=min(1024, int(active.sum())), axis=0)
        _, pn = signal.welch(other[active], audio.SR, nperseg=min(1024, int(active.sum())), axis=0)
        occupied = ps.sum(axis=1) > max(ps.sum(axis=1).max() * .05, 1e-15)
        ratio_db = 10 * np.log10(max(float(ps[occupied].sum()), 1e-15) / max(float(pn[occupied].sum()), 1e-15))
        if ratio_db < tolerance['maskDb']:
            findings.append(_finding('masked', path + ' | ' + Path(stem['file']).name, round(float(ratio_db), 2), tolerance['maskDb'], stem['start'], source=path))
    if not effect_tracks:
        notes.append('Music/effect masking and simultaneous source counts need aligned stems; a mixed track cannot prove source identity.')
    # Beat placement is only assessed when explicitly requested. It is never a
    # composition check and never blocks the work.
    if data and data.get('syncCuts'):
        grid = audio.beats(x)['beatTimes'] if len(x) >= audio.SR else []
        for event in expected:
            if event['name'] == 'cut' and grid:
                offset = min(abs(event['at'] - beat) for beat in grid) * 1000
                if offset > tolerance['cutBeatMs']:
                    findings.append(_finding('cut-off-beat', path, round(offset, 2), tolerance['cutBeatMs'], event['at']))
    result = _finish(findings, [path], {path: facts}, _brief_silences(session_id, [*(on_purpose or ()), *((data or {}).get('onPurpose', []))]), notes=notes)
    result.update(events=expected, onsets=sounds)
    return result


def listen_video(function):
    """One hot-file decorator: also review cache hits before LAYA calls a cut done."""
    @wraps(function)
    def wrapped(mp4, edl, brief, *args, **kwargs):
        facts = function(mp4, edl, brief, *args, **kwargs)
        log = edl.get('sfxEvents') or brief.get('spec', {}).get('sfxEvents')
        report = sync(mp4, events=log, on_purpose=[*brief.get('onPurpose', []), *brief.get('spec', {}).get('onPurpose', [])]) if facts['meta']['hasAudio'] or log else None
        facts['ears'] = report
        facts['video']['sfxReport'] = report
        facts['video']['sfxBroken'] = sum(f['kind'] == 'broken' and not f.get('silenced') for f in (report or {}).get('findings', []))
        facts['video']['sfxUnusual'] = sum(f['kind'] == 'unusual' and not f.get('silenced') for f in (report or {}).get('findings', []))
        return facts
    return wrapped


def finish_media(path, rule, meta, receipt, findings):
    """One hot-file call; deterministic listening supersedes legacy Earshot facts."""
    unheard = _too_long(path, PUBLISH_MINUTES) if meta.get('audio') else None
    if unheard:
        receipt['ears'] = {'listened': False, 'summary': 'Not listened to. ' + unheard}
    elif meta.get('audio'):
        report = sync(path, events=rule.get('sfxEvents'), on_purpose=rule.get('onPurpose', [])) if meta.get('video') else check(path, use=rule.get('use', 'film'), on_purpose=rule.get('onPurpose', []))
        receipt['ears'] = report
        superseded = {'audio measure', 'audio critique', 'clipping', 'loudness'}
        findings[:] = [f for f in findings if f['check'] not in superseded]
        findings.extend({**f, 'level': 'error' if f['kind'] == 'broken' and not f.get('silenced') else 'info'} for f in report['findings'])
    # Existing visual checks get the same interface; unusual never becomes blocking
    # via the watcher's warningsFail setting.
    for f in findings:
        f.setdefault('kind', 'broken' if f.get('level') == 'error' else 'unusual')
        f.setdefault('where', str(path))
        f.setdefault('value', f.get('message', ''))
        f.setdefault('limit', None)
        f.setdefault('medium', 'video' if meta.get('video') else 'sound')
        f.setdefault('at', 0.0)
        if f['kind'] == 'unusual' or f.get('silenced'):
            f['level'] = 'info'


EARS_METADATA_BYTES = 6144


def bounded_ears(report, budget=EARS_METADATA_BYTES):
    """The ears verdict an output row carries, within budget bytes: ok, listened and summary always; then as many CL
    finding lines and card marks as fit, in time order, and how many were left out (ears.check / ears.sync on the file
    return all of them). A long trailer with many findings used to push publication metadata past its limit."""
    ears = {k: report[k] for k in ('ok', 'listened', 'summary', 'cl', 'card')}
    size = lambda value: len(json.dumps(value, ensure_ascii=False, sort_keys=True).encode())  # noqa: E731
    if size(ears) <= budget:
        return ears
    lines = report['cl'].splitlines()
    head, rows = lines[:1], lines[1:]
    card = json.loads(json.dumps(report['card']))
    marks = [m for block in card['ui'] if block.get('type') == 'audio' for m in block.get('marks', [])]
    keep_rows, keep_marks = len(rows), len(marks)
    while keep_rows or keep_marks:
        keep_rows, keep_marks = keep_rows * 3 // 4, keep_marks * 3 // 4
        left = len(rows) - keep_rows
        cl = '\n'.join(head + rows[:keep_rows] + ([f'F ... {left} more findings: run neyvia.ears.check or neyvia.ears.sync on this file for all'] if left else []))
        budgeted = dict(card)
        budgeted['ui'], room = [], keep_marks
        for block in card['ui']:
            if block.get('type') == 'audio':
                block = {**block, 'marks': block.get('marks', [])[:room]}
                room -= len(block['marks'])
            budgeted['ui'].append(block)
        trial = {**ears, 'cl': cl, 'card': budgeted, 'findings': len(report.get('findings', [])), 'trimmed': True}
        if size(trial) <= budget:
            return trial
    return {k: report[k] for k in ('ok', 'listened', 'summary')} | {'findings': len(report.get('findings', [])), 'trimmed': True}


def listen_output(path, args):
    """Publishing media is a completion boundary shared by apps and agent routes."""
    if Path(path).suffix.lower() not in MEDIA:
        return args
    # A video with no audio is a valid silent artifact; an event log can still
    # explicitly require sounds through ears.sync.
    metadata = dict(args.get('metadata') or {})

    def unheard(reason):
        # The file is published all the same, and its row says that nobody listened and why.
        return {**args, 'metadata': {**metadata, 'soundState': 'not listened', 'soundNote': reason}}
    try:
        return _listen_output(path, args, metadata, unheard)
    except NoFfmpeg as missing:
        return unheard(str(missing))
    except subprocess.TimeoutExpired:
        return unheard('Reading its sound took too long')


def _listen_output(path, args, metadata, unheard):
    if Path(path).suffix.lower() in VIDEO:
        done = _run([_ffprobe(), '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index', '-of', 'csv=p=0', str(path)])
        if done.returncode:
            raise ValueError('Video streams could not be read')
        if not done.stdout.strip() and not metadata.get('sfxEvents'):
            return args
    too_long = _too_long(path, PUBLISH_MINUTES)
    if too_long:
        return unheard(too_long)
    report = sync(path, events=metadata.get('sfxEvents'), on_purpose=metadata.get('onPurpose', [])) if Path(path).suffix.lower() in VIDEO else check(path, use=metadata.get('soundUse', 'game'), on_purpose=metadata.get('onPurpose', []))
    # The output row keeps a bounded verdict (bounded_ears); the ears tools return the complete measured report.
    metadata.update(ears=bounded_ears(report),
                    soundState='listened' if report['ok'] else 'needs repair')
    return {**args, 'metadata': metadata}


TEXT = {'type': 'string'}
COMMON = {'use': {'type': 'string', 'enum': ['interface', 'game', 'film']}, 'target': {'type': 'number'},
          'on_purpose': {'type': 'array', 'items': TEXT}, 'session_id': TEXT}
DEFINITIONS = [
    ('ears.check', 'Listen to a sound file or product sound set before calling it done; returns typed findings, CL and a marked listening card.',
     {'files': {'oneOf': [TEXT, {'type': 'array', 'items': {'oneOf': [TEXT, {'type': 'object', 'properties': {'file': TEXT}, 'required': ['file'], 'additionalProperties': True}]}}]}, 'effect_type': TEXT, 'loop': {'type': 'boolean'}, 'edit_points': {'type': 'array', 'items': {'type': 'number', 'minimum': 0}}, **COMMON}, ['files']),
    ('ears.sync', 'Listen against picture or timed app/game events; reports missing, early/late (milliseconds), orphan, piled and masked effects. Supply stems for masking.',
     {'recording': TEXT, 'events': {'oneOf': [TEXT, {'type': 'object'}]}, **COMMON}, []),
    ('ears.capture', 'Record Windows output loopback invisibly, or accept a recording file on any platform, then listen. No microphone or per-action prompt.',
     {'file': TEXT, 'out': TEXT, 'seconds': {'type': 'number', 'minimum': .1, 'maximum': 300}, 'events': {'oneOf': [TEXT, {'type': 'object'}]}, **COMMON}, []),
]
# Earshot 1.0 makes sounds too (earshot_sounds): ears.make, ears.build, ears.designs, ears.recipes.
from .earshot_sounds import DEFINITIONS as _MAKE_DEFINITIONS, NAMES as _MAKE_NAMES, READ as _MAKE_READ  # noqa: E402
DEFINITIONS += _MAKE_DEFINITIONS
# Film sound without SoundCraft (ears_film): ears.master (loudness and true peak on the encoded file), ears.bedfit.
from .ears_film import DEFINITIONS as _FILM_DEFINITIONS, NAMES as _FILM_NAMES, READ as _FILM_READ  # noqa: E402
DEFINITIONS += _FILM_DEFINITIONS
READ = {'ears.check', 'ears.sync'} | _MAKE_READ | _FILM_READ


def call(service, name, args):
    import numpy  # noqa: F401 - require the media dependency before any work
    if name in _MAKE_NAMES:
        from .earshot_sounds import call as make_call
        return make_call(service, name, dict(args))
    if name in _FILM_NAMES:
        from .ears_film import call as film_call
        return film_call(service, name, dict(args))
    args = dict(args)
    base = Path(service.bus.root) if service is not None and hasattr(service, 'bus') else Path.cwd()

    def local(value):
        path = Path(value).expanduser()
        return str((base / path).resolve() if not path.is_absolute() else path.resolve())

    for key in ('file', 'recording', 'out'):
        if args.get(key):
            args[key] = local(args[key])
    if isinstance(args.get('events'), str):
        args['events'] = local(args['events'])
    elif isinstance(args.get('events'), dict):
        event_data = dict(args['events'])
        if event_data.get('recording'):
            event_data['recording'] = local(event_data['recording'])
        event_data['stems'] = [{**s, 'file': local(s['file'])} for s in event_data.get('stems', [])]
        args['events'] = event_data
    if isinstance(args.get('files'), str):
        args['files'] = local(args['files'])
    elif isinstance(args.get('files'), list):
        args['files'] = [{**s, 'file': local(s['file'])} if isinstance(s, dict) else local(s) for s in args['files']]
    if name == 'ears.check':
        return check(**args)
    if name == 'ears.sync':
        return sync(**args)
    if name == 'ears.capture':
        from .sound_capture import capture
        if args.get('out') and service is not None and hasattr(service, 'bus'):
            from .neyvia_files_tools import guard
            args['out'] = str(guard(base, args['out']))
        from .kept_files import around
        return around([Path(args['out']).expanduser()] if args.get('out') else [], lambda: capture(**args))
    raise ValueError('Unknown ears tool: ' + name)


def main():
    import numpy  # noqa: F401 - require the media dependency before any work
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'sync', 'planted'])
    parser.add_argument('path', nargs='?')
    parser.add_argument('--events')
    parser.add_argument('--use', choices=['interface', 'game', 'film'], default='game')
    parser.add_argument('--loop', action='store_true')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--count', type=int, default=100)
    parser.add_argument('--seed', type=int, default=6281)
    parser.add_argument('--rows', type=Path)
    args = parser.parse_args()
    if args.action == 'planted':
        from .sfx_planted import run
        run(Path(args.path or tempfile.mkdtemp(prefix='neyvia-ears-planted-')), count=args.count, seed=args.seed, rows=args.rows)
        return 0
    result = sync(args.path, events=args.events, use=args.use) if args.action == 'sync' else check(args.path, use=args.use, loop=args.loop)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) if args.json else result['cl'] + '\n' + result['display'])
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
