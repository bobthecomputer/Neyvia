"""Rebuildable sound-effects fault corpus and measured recall (no stored media).

Run: python -m grant_agent.sfx_review planted /tmp/ears --count 100
Every case calls the public checker on real PCM/files, never on a fault label.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import shutil
from pathlib import Path
import time

import numpy as np
from scipy import signal

from . import laya_video_audio as audio
from . import sfx_review as ears


def effect(rng, kind=None, seconds=None):
    """Clean bursts, swept ticks, filtered noise and layered impacts, with fades."""
    seconds = float(seconds or rng.uniform(.30, .55))
    n = int(seconds * audio.SR)
    t = np.arange(n) / audio.SR
    style = kind or rng.choice(['burst', 'sweep', 'noise', 'hit'])
    freq = float(rng.uniform(450, 1900))
    if style == 'sweep':
        wave = signal.chirp(t, freq, seconds, freq * rng.uniform(1.3, 2.2))
    elif style == 'noise':
        wave = signal.sosfilt(signal.butter(3, [450, 3500], 'bandpass', fs=audio.SR, output='sos'), rng.normal(size=n))
    elif style == 'hit':
        wave = np.sin(2 * np.pi * (freq * t + 100 * t ** 2)) + .3 * rng.normal(size=n)
        wave = signal.sosfilt(signal.butter(2, 4500, fs=audio.SR, output='sos'), wave)
    else:
        wave = np.sin(2 * np.pi * freq * t) + .25 * np.sin(2 * np.pi * freq * 1.73 * t)
    envelope = (1 - np.exp(-t / .003)) * np.exp(-t / rng.uniform(.035, .07))
    fade = min(int(.025 * audio.SR), n // 3)
    envelope[-fade:] *= np.linspace(1, 0, fade) ** 2
    wave *= envelope
    wave -= wave.mean()
    wave *= np.minimum(t / .003, 1) * np.minimum((seconds - t) / .015, 1)
    x = np.column_stack([wave, wave])
    loud, _ = ears._loudness(x)
    x *= 10 ** ((-18 - loud) / 20)
    x *= min(1, .65 / max(np.max(np.abs(x)), 1e-12))
    x[0] = x[-1] = 0
    return x


def _write(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    audio.write_wav(path, x)
    return str(path)


def _place(mix, x, at):
    a = int(round(at * audio.SR))
    b = min(len(mix), a + len(x))
    if b > a:
        mix[a:b] += x[:b - a]


def video(path, wav, seconds=3.0, times=(.8, 1.8)):
    """A small playable film with measurable appearances, exact PTS and AAC audio."""
    filters = ','.join(f"drawbox=x={12 + i * 30}:y=12:w=20:h=20:color=white:t=fill:enable='gte(t,{at})'" for i, at in enumerate(times))
    done = ears._run([ears._ffmpeg(), '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                      f'color=c=black:s=96x54:r=30:d={seconds}', '-i', str(wav), '-vf', filters,
                      '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', str(path)])
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors='replace'))
    return str(path)


def generate(folder, *, count=100, seed=6281):
    folder = Path(folder).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    cases = []

    def case(kind, i, action, args, clean=False):
        path = folder / kind / f'{i:03d}.case.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'action': action, 'args': args}, indent=2) + '\n')
        cases.append({'path': str(path.relative_to(folder)), 'kind': 'ears.' + kind,
                      'fault': 'ears.' + kind, 'planted': not clean, 'clean': clean})

    def single(kind, i, x, **kwargs):
        wav = _write(folder / kind / f'{i:03d}.wav', x)
        case(kind, i, 'check', {'files': wav, **kwargs})

    for i in range(count):
        if i % 10 == 0:
            print(f'Generating {i}/{count} per kind', flush=True)
        x = effect(rng)
        single('clean', i, x)
        cases[-1].update(kind='clean', fault=None, clean=True, planted=False)
        single('clipping', i, np.clip(x * rng.uniform(12, 18), -1, 1))
        for location in ['start', 'middle', 'end']:
            if ['start', 'middle', 'end'][i % 3] == location:
                click = x.copy()
                at = {'start': 0, 'middle': len(x) // 2, 'end': len(x) - 1}[location]
                click[at:at + 1] += rng.uniform(.55, .8)
                single('click', i, click)
        cut = int(rng.uniform(.03, .06) * audio.SR)
        # Cut at a zero crossing too: tail detection must not depend on a pop.
        near = np.argmin(np.abs(x[cut:cut + 200, 0]))
        single('tail-cut', i, x[:cut + near])
        single('leading-silence', i, np.concatenate([np.zeros((int(rng.uniform(.09, .2) * audio.SR), 2)), x]))
        single('dc-offset', i, x + rng.uniform(.035, .08))
        single('loudness', i, x * rng.uniform(.025, .05))
        high = x / max(np.max(np.abs(x)), 1e-9) * rng.uniform(.94, .98)
        single('peak', i, high)
        for name, freq in [('low-mud', rng.uniform(32, 60)), ('harsh-highs', rng.uniform(10000, 13000))]:
            t = np.arange(len(x)) / audio.SR
            env = np.sin(np.linspace(0, np.pi, len(x))) ** 2
            wave = .3 * np.sin(2 * np.pi * freq * t) * env
            single(name, i, np.column_stack([wave, wave]))
        single('mono-cancellation', i, x * [1, -1])
        bad_loop = x.copy()
        # Smooth ramp at the end creates ONLY a discontinuity at the wrap.
        bad_loop[-1000:] += np.linspace(0, rng.uniform(.25, .4), 1000)[:, None]
        single('loop-click', i, bad_loop, loop=True)
        one = _write(folder / 'set' / f'{i:03d}-a.wav', x)
        quiet = _write(folder / 'set' / f'{i:03d}-quiet.wav', effect(rng) * .08)
        twin = _write(folder / 'set' / f'{i:03d}-twin.wav', x * .9)
        case('set-levels', i, 'check', {'files': [one, quiet]})
        case('indistinguishable', i, 'check', {'files': [{'file': one, 'event': 'success'}, {'file': twin, 'event': 'error'}]})
        case('no-variation', i, 'check', {'files': [{'file': one, 'event': 'footstep', 'repeats': int(rng.integers(12, 80))}]})
        case('too-long', i, 'check', {'files': [{'file': one, 'actionDuration': .015}]})

        hit = effect(rng, seconds=.2)
        time_a = .8
        time_b = 1.8
        cleanmix = np.zeros((3 * audio.SR, 2))
        _place(cleanmix, hit, time_a)
        _place(cleanmix, hit, time_b)
        cleanwav = _write(folder / 'clean-sync' / f'{i:03d}.wav', cleanmix)
        case('clean-sync', i, 'sync', {'recording': cleanwav, 'use': 'game', 'events': {'schema': 'neyvia.sfx-events.v1', 'events': [{'name': 'hit', 'at': time_a}, {'name': 'notification', 'at': time_b}]}}, clean=True)
        case('clean-set', i, 'check', {'files': [one, _write(folder / 'clean-set' / f'{i:03d}-b.wav', effect(rng))]}, clean=True)
        cleanvideo = video(folder / 'clean-sync' / f'{i:03d}.mp4', cleanwav)
        case('clean-video', i, 'sync', {'recording': cleanvideo, 'use': 'game'}, clean=True)
        for kind in ['missing', 'orphan', 'late', 'early', 'pileup', 'masked']:
            mix = np.zeros((3 * audio.SR, 2))
            expected = [{'name': 'hit', 'at': time_a, 'needsSound': True}, {'name': 'notification', 'at': time_b, 'needsSound': True}]
            log = {'schema': 'neyvia.sfx-events.v1', 'events': expected}
            if kind == 'missing':
                _place(mix, hit, time_a)
            elif kind == 'orphan':
                _place(mix, hit, time_a)
                _place(mix, hit, time_b)
                _place(mix, hit, 2.65)
            elif kind == 'late':
                _place(mix, hit, time_a + rng.uniform(.15, .32))
                _place(mix, hit, time_b)
            elif kind == 'early':
                _place(mix, hit, time_a - rng.uniform(.12, .25))
                _place(mix, hit, time_b)
            elif kind == 'pileup':
                log['events'] = [expected[0]]
                log['stems'] = []
                for j in range(3):
                    part = hit * rng.uniform(1.1, 1.3)
                    part_path = _write(folder / 'stems' / f'{i:03d}-pile{j}.wav', part)
                    log['stems'].append({'file': part_path, 'start': time_a, 'role': 'effect'})
                    _place(mix, part, time_a)
            else:
                log['events'] = [expected[0]]
                part = hit * .15
                mask = hit * 2.5
                _place(mix, part, time_a)
                _place(mix, mask, time_a)
                effect_path = _write(folder / 'stems' / f'{i:03d}-effect.wav', part)
                mask_path = _write(folder / 'stems' / f'{i:03d}-mask.wav', mask)
                log['stems'] = [{'file': effect_path, 'start': time_a, 'role': 'effect'},
                                {'file': mask_path, 'start': time_a, 'role': 'music' if i % 2 else 'effect'}]
            wav = _write(folder / kind / f'{i:03d}.wav', mix)
            # A hundred real picture-backed late cases, each also has a missing
            # second effect, to exercise the exact requested combined journey.
            if kind == 'late':
                mix[int(time_b * audio.SR):] = 0
                _write(Path(wav), mix)
                wav = video(folder / kind / f'{i:03d}.mp4', wav)
            log_path = folder / kind / f'{i:03d}.events.json'
            log_path.write_text(json.dumps(log) + '\n')
            case(kind, i, 'sync', {'recording': wav, 'events': str(log_path), 'use': 'game'})
        # An explicit rhythmic request; assess cut timing, not music composition.
        beatmix = np.zeros((4 * audio.SR, 2))
        for at in np.arange(.1, 4, .5):
            _place(beatmix, hit, float(at))
        wav = _write(folder / 'cut-off-beat' / f'{i:03d}.wav', beatmix)
        case('cut-off-beat', i, 'sync', {'recording': wav, 'use': 'game', 'events': {'schema': 'neyvia.sfx-events.v1', 'syncCuts': True, 'events': [{'name': 'cut', 'at': 1.35, 'needsSound': False}]}})
    manifest = {'schema': 'neyvia.sfx-planted.v1', 'seed': seed, 'countPerKind': count, 'samples': cases}
    paths = [row['path'] for row in cases]
    if len(paths) != len(set(paths)):
        raise ValueError('Corpus descriptors must be unique; repeated clean cases cannot count as independent samples')
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def _shared_layout(folder, manifest):
    """T1's run_planted wants one file per sample in clean/ and planted/<finding check>/. Ears samples are
    case descriptors next to their media (and clean-set/clean-sync groups), so give it a view of descriptors only."""
    view = folder / '.shared-runner'
    shutil.rmtree(view, ignore_errors=True)
    for index, row in enumerate(manifest['samples']):
        target = view / ('clean' if row['clean'] else 'planted/' + row['fault']) / f"{index:05d}.case.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / row['path'], target)
    return view


def check_case(path):
    if isinstance(path, dict):
        path = path['path']
    path = Path(path)
    if path.suffix.lower() in ears.MEDIA:
        descriptor = path.with_suffix('.case.json')
        if not descriptor.is_file():
            return ears.check(path)
        path = descriptor
    data = json.loads(path.read_text())
    return getattr(ears, data['action'])(**data['args'])


def run(folder, *, count=100, seed=6281, rows=None):
    if count < 1:
        raise ValueError('count must be positive')
    folder = Path(folder).expanduser().resolve()
    started = time.perf_counter()
    manifest = generate(folder, count=count, seed=seed)
    kinds = {name: {'planted': 0, 'caught': 0, 'missed': 0, 'falseAlarms': 0, 'seconds': 0.0, 'failures': []} for name in ears.policy()['checks']}
    clean, false_alarms = 0, 0
    clean_routes, clean_failures = {}, []
    # Prefer T1's shared runner once it is merged. The local fallback below has
    # the fixed SPEC output, plus per-kind clean alarms and check durations.
    try:
        from .scoreboard import run_planted
    except ImportError:
        run_planted = None
    shared = run_planted(check_case, _shared_layout(folder, manifest)) if run_planted else None
    for row in manifest['samples']:
        before = time.perf_counter()
        error = None
        try:
            report = check_case(folder / row['path'])
            found = {f['check'].removeprefix('ears.') for f in report['findings'] if not f.get('silenced')}
        except Exception as exc:
            found = set()
            error = f'{type(exc).__name__}: {exc}'
        elapsed = time.perf_counter() - before
        if row['clean']:
            clean += 1
            false_alarms += bool(found) or error is not None
            route = Path(row['path']).parts[0]
            route_stat = clean_routes.setdefault(route, {'clean': 0, 'falseAlarms': 0})
            route_stat['clean'] += 1
            route_stat['falseAlarms'] += bool(found) or error is not None
            if found or error:
                clean_failures.append({'sample': row['path'], 'clean': True, 'error': error, 'found': sorted(found)})
            for name in found:
                kinds[name]['falseAlarms'] += 1
                kinds[name]['failures'].append({'sample': row['path'], 'clean': True, 'found': sorted(found)})
        else:
            name = row['kind'].removeprefix('ears.')
            stat = kinds[name]
            caught = name in found
            stat['planted'] += 1
            stat['caught'] += caught
            stat['missed'] += not caught
            stat['seconds'] += elapsed
            if not caught:
                stat['failures'].append({'sample': row['path'], 'error': error, 'found': sorted(found)})
    result = {'kinds': kinds, 'clean': clean, 'falseAlarms': false_alarms,
              'seconds': round(time.perf_counter() - started, 3), 'seed': seed, 'sharedRunner': shared,
              'cleanRoutes': clean_routes, 'cleanFailures': clean_failures}
    for name, stat in kinds.items():
        stat['secondsPerCheck'] = round(stat['seconds'] / max(stat['planted'], 1), 6)
        print(f"{name}: caught {stat['caught']}/{stat['planted']}, missed {stat['missed']}, false alarms {stat['falseAlarms']}/{clean}, {stat['secondsPerCheck']:.4f} seconds/check", flush=True)
    print(f'clean false alarms: {false_alarms}/{clean}; total {result["seconds"]:.2f} seconds', flush=True)
    if rows:
        path = Path(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc)
        with path.open('a', encoding='utf-8') as stream:
            for name, stat in kinds.items():
                row = {'schema': 'neyvia.efficiency-result.v1', 'id': f'ears-planted-recall-{stamp:%Y%m%d}-t6-{name}-{seed}-unique',
                       'metric_id': 'ears-planted-recall', 'fault_kind': name, 'at': stamp.isoformat(), 'study': f'T6 ears: {name}',
                       'evidence_status': 'synthetic-development-measured', 'method': f'Seed {seed}; generated PCM bursts/sweeps/filtered noise/layered hits, one planted fault family per case, public check/sync on retained files. Late cases are real encoded picture with late and missing effects. Shared runner={bool(run_planted)}; otherwise SPEC-compatible local loop.',
                       'models': [], 'tasks': {'description': name, 'sample_size': stat['planted'], 'clean': clean, 'clean_routes': clean_routes,
                                              'independent_unit': 'synthesis seed/example; clean routes share underlying audio'},
                       'metrics': [{'name': 'ears-planted-recall', 'unit': 'fraction', 'value': stat['caught'] / stat['planted']},
                                   {'name': 'caught', 'unit': 'count', 'value': stat['caught']}, {'name': 'missed', 'unit': 'count', 'value': stat['missed']},
                                   {'name': 'false_alarms', 'unit': 'count per 100 clean', 'value': stat['falseAlarms'] * 100 / clean},
                                   {'name': 'seconds_per_check', 'unit': 'seconds', 'value': stat['secondsPerCheck']}],
                       'cost': {'seconds': round(stat['seconds'], 6), 'model_calls': 0, 'usd': 0}, 'failures': stat['failures'],
                       'limitations': ['Synthetic development corpus, not a held-out human listening study.', 'Masking uses aligned stems, not separation of an arbitrary mixed recording.', 'Windows live capture is not measured in cloud.']}
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            planted = sum(s['planted'] for s in kinds.values())
            caught = sum(s['caught'] for s in kinds.values())
            check_seconds = sum(s['seconds'] for s in kinds.values())
            overall = {'schema': 'neyvia.efficiency-result.v1', 'id': f'ears-planted-recall-{stamp:%Y%m%d}-t6-overall-{seed}-unique',
                       'metric_id': 'ears-planted-recall', 'at': stamp.isoformat(), 'study': 'T6 ears: all fault families',
                       'evidence_status': 'synthetic-development-measured', 'method': 'Unique manifest descriptors, public file/set/sync checkers; each fault family is also recorded separately. Clean alarm count is by case, so simultaneous findings count once.',
                       'models': [], 'tasks': {'sample_size': planted, 'clean': clean, 'clean_routes': clean_routes,
                                              'independent_unit': 'synthesis seed/example; routes and fault families share source audio'},
                       'metrics': [{'name': 'ears-planted-recall', 'unit': 'fraction', 'value': caught / planted},
                                   {'name': 'caught', 'unit': 'count', 'value': caught}, {'name': 'missed', 'unit': 'count', 'value': planted - caught},
                                   {'name': 'false_alarms', 'unit': 'count per 100 clean', 'value': false_alarms * 100 / clean},
                                   {'name': 'seconds_per_check', 'unit': 'seconds', 'value': check_seconds / planted}],
                       'cost': {'seconds': result['seconds'], 'model_calls': 0, 'usd': 0}, 'failures': clean_failures,
                       'limitations': ['Synthetic development measurements, not held-out human listening.', 'Masking requires aligned stems; semantic sound identity and Windows capture remain unproven.']}
            stream.write(json.dumps(overall, ensure_ascii=False, allow_nan=False) + '\n')
    return result
