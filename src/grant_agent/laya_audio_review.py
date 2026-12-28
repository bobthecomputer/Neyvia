"""Local Earshot evidence for LAYA video review, in an isolated process.

It runs on an NVIDIA GPU where there is one and on the processor elsewhere; the receipt names the device that
really ran, and a device that was asked for is never silently replaced. No taste approval, upload, service
restart or ASR interruption.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
MODES = ('describe', 'timeline', 'critique')


def sha_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def review_effects(path, **options):
    """Measured sound-effect review; independent of the optional semantic worker."""
    from .sfx_review import check
    return check(path, **options)


def usual_device():
    """The GPU when this computer has an NVIDIA driver, else the processor."""
    return 'cuda' if sys.platform != 'darwin' and shutil.which('nvidia-smi') else 'cpu'


def _missing_text(root):
    from .earshot_home import homes, missing_text
    if sys.platform == 'win32':
        return missing_text(root)
    return ('Listening for meaning needs Earshot, which is not installed here and has an installer for Windows only so far. '
            'The measured sound checks (loudness, clipping, silence) work without it. If you have Earshot yourself, set '
            f"NEYVIA_EARSHOT_HOME to the folder that holds venv-1.0/bin/python (looked in {'; '.join(str(h) for h in homes(root))}).")


def review(path, *, device=None, mode='describe', start=None, end=None, output=None, root=None):
    """Callable from LAYA's normal interpreter; the worker owns and releases its models.

    root is the service's workspace root: a sealed release does not hold the Earshot install (earshot_home).
    """
    from .earshot_home import environment, find
    device = device or usual_device()
    if device == 'cuda' and sys.platform == 'darwin':
        raise ValueError('A Mac has no NVIDIA GPU, so the sound review cannot run on cuda here. Leave the device out, or ask for cpu.')
    install = find(root)
    if install is None:
        raise RuntimeError(_missing_text(root))
    command = [install['python'], '-m', __name__, str(Path(path).resolve()), '--device', device, '--mode', mode]
    for flag, value in (('--start', start), ('--end', end), ('--out', output)):
        if value is not None:
            command.extend([flag, str(value)])
    env = {**environment(install), 'PYTHONPATH': str(ROOT / 'src'), 'PYTHONSAFEPATH': '1', 'NEYVIA_EARSHOT_HOME': install['home'],
           'NEYVIA_EARSHOT_VERSION': install['version'], 'NEYVIA_EARSHOT_PATCH': install['patch']}
    # Follow the same configured local speech-engine origins as Neyvia, never start them.
    from . import neyvia_dictation as dictation
    settings = dictation.read_settings(root or ROOT)
    env['EARSHOT_ASR_URLS'] = ','.join((dictation._engine_url(settings), dictation._qwen_url(settings)))
    result = subprocess.run(command, env=env, capture_output=True, text=True, encoding='utf-8',
                            timeout=1800, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    if not result.stdout.strip():
        raise RuntimeError(f'Earshot worker returned no receipt (exit {result.returncode}); {result.stderr[-800:]}')
    receipt = json.loads(result.stdout)
    if result.returncode != (0 if receipt.get('status') == 'completed' else 1):
        raise RuntimeError('Earshot receipt disagrees with worker exit state')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default=usual_device())
    parser.add_argument('--mode', choices=MODES, default='describe')
    parser.add_argument('--start', type=float)
    parser.add_argument('--end', type=float)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    began = time.perf_counter()
    receipt = {'schema': 'neyvia.laya-audio-review.v1', 'status': 'blocked', 'mode': args.mode,
               'requestedDevice': args.device, 'input': str(args.media.resolve()), 'models': [],
               'start': args.start, 'end': args.end, 'uploaded': False, 'cpuFallback': False,
               'scope': 'Decoded audio evidence; not universal aesthetic or emotional judgment.'}
    try:
        if not args.media.is_file():
            raise ValueError('Media file not found')
        if args.mode != 'describe' and (args.start is not None or args.end is not None):
            raise ValueError('Segment bounds are supported only for describe')
        if (args.start is not None and args.start < 0) or (args.end is not None and args.end <= (args.start or 0)):
            raise ValueError('Segment bounds must be nonnegative and increasing')
        os.environ['EARSHOT_DEVICE'] = args.device
        os.environ['EARSHOT_PRECISION'] = 'fp32'
        home = Path(os.environ.get('NEYVIA_EARSHOT_HOME') or ROOT / '.agent_control/earshot')
        os.environ['EARSHOT_HOME'] = str(home / 'cache')
        os.environ['EARSHOT_OFFLINE'] = '1'  # setup, never a review, downloads models
        receipt['inputSha256'] = sha_file(args.media)
        patch = Path(os.environ.get('NEYVIA_EARSHOT_PATCH') or ROOT / 'tools/earshot/cuda.patch')
        receipt['patchSha256'] = sha_file(patch) if patch.is_file() else None
        import earshot
        receipt['earshotVersion'] = getattr(earshot, '__version__', None)
        from earshot.models.device import priority
        priority(args.device)  # before importing torch or loading weights
        from earshot import api
        from earshot.models import clap, ast
        if args.mode == 'describe':
            evidence = api.describe(str(args.media), start=args.start, end=args.end)
        else:
            evidence = getattr(api, args.mode)(str(args.media))
        import torch
        for instance in (clap._inst, ast._inst):
            if instance is not None:
                actual = str(next(instance.model.parameters()).device)
                if not actual.startswith(args.device):
                    raise RuntimeError(f'Requested {args.device}, model actually on {actual}')
                receipt['models'].append({'id': instance.model_id, 'device': actual, 'precision': instance.precision,
                                          'revision': getattr(instance, 'revision', None) or getattr(instance.model.config, '_commit_hash', None),
                                          'forwardCalls': instance.forward_calls})
        if not receipt['models']:
            raise RuntimeError('No semantic model ran (input may be silent or too short)')
        if sha_file(args.media) != receipt['inputSha256']:
            raise RuntimeError('Input changed during review')
        receipt.update(status='completed', evidence=evidence, torch=torch.__version__)
        if args.device == 'cuda':
            receipt.update(gpu=torch.cuda.get_device_name(0), peakAllocatedBytes=torch.cuda.max_memory_allocated())
    except Exception as exc:
        receipt['error'] = f'{type(exc).__name__}: {exc}'
    receipt['elapsedSeconds'] = round(time.perf_counter() - began, 3)
    text = json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        temp = args.out.with_name(args.out.name + f'.{os.getpid()}.tmp')
        temp.write_text(text + '\n', encoding='utf-8')
        os.replace(temp, args.out)
    print(text)
    return 0 if receipt['status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
