"""Invisible Windows WASAPI loopback, with a file route on every platform."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time


def capture(*, file=None, out=None, seconds=5.0, events=None, use='game', target=None,
            on_purpose=(), session_id=None):
    from .sfx_review import check, sync, VIDEO
    from .laya_video_audio import write_wav
    began = time.perf_counter()
    recording_started = None
    if file:
        path = Path(file).expanduser().resolve()
        source = 'supplied recording'
    else:
        if sys.platform != 'win32':
            return {'ok': False, 'listened': False, 'captured': False, 'status': 'unavailable',
                    'reason': 'Live Windows loopback cannot run here. Supply file=<recording> instead.'}
        if not out:
            raise ValueError('Supply out for the loopback WAV')
        if not .1 <= float(seconds) <= 300:
            raise ValueError('Capture seconds must be .1..300')
        try:
            import soundcard as sc
        except ImportError:
            return {'ok': False, 'listened': False, 'captured': False, 'status': 'unavailable',
                    'reason': 'Install SoundCard on Windows for WASAPI output loopback, or supply file.'}
        speaker = sc.default_speaker()
        if speaker is None:
            raise RuntimeError('No default Windows output device')
        loopback = sc.get_microphone(id=str(speaker.id), include_loopback=True)
        # This is the output device's monitor, never a physical microphone.
        if not loopback.isloopback:
            raise RuntimeError('The selected endpoint is not an output loopback')
        with loopback.recorder(samplerate=48000, channels=2) as recorder:
            recording_started = time.monotonic()
            samples = recorder.record(numframes=round(float(seconds) * 48000))
        path = Path(out).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        write_wav(path, samples)
        source = 'Windows WASAPI output loopback'
    options = dict(use=use, target=target, on_purpose=on_purpose, session_id=session_id)
    report = sync(path, events=events, **options) if events is not None or path.suffix.lower() in VIDEO else check(path, **options)
    return {**report, 'captured': not bool(file), 'captureSource': source, 'file': str(path),
            'recordingStartedMonotonic': recording_started,
            'captureSeconds': round(time.perf_counter() - began, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file')
    parser.add_argument('--out')
    parser.add_argument('--seconds', type=float, default=5)
    parser.add_argument('--events')
    args = parser.parse_args()
    result = capture(**vars(args))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
