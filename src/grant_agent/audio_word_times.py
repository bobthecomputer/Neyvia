"""Timed words from the installed local Phonon-2 dictation decoder.

The HTTP dictation API only exports text. Its TDT decoder also emits frame
advances. Read those in a private CPU worker so dictation retains its GPU.
"""
import atexit
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time


def _words(runner, pcm):
    import numpy as np

    wave = np.frombuffer(pcm, np.float32)
    length = len(wave) / 16000
    with runner.torch.inference_mode():
        features, mask = runner.features(np.pad(wave, (0, max(0, 512 - len(wave)))))
        output = runner._greedy(features.to(runner.dtype), mask)
    special = set(runner.tokenizer.all_special_ids)
    frame = 0
    groups = []
    for token, advance in zip(output.sequences[0].tolist(), output.durations[0].tolist()):
        start = frame * runner.frame_s
        frame += advance
        if token in special or token >= runner.blank_id or start >= length:
            continue
        piece = runner.tokenizer.convert_ids_to_tokens(token)
        if not groups or piece.startswith("▁"):
            groups.append([start, start, []])
        groups[-1][1] = min(length, max(frame * runner.frame_s, start + runner.frame_s))
        groups[-1][2].append(token)
    return [[start, min(end, groups[i + 1][0]) if i + 1 < len(groups) else end, text]
            for i, (start, end, ids) in enumerate(groups)
            if (text := runner.tokenizer.decode(ids, skip_special_tokens=True).strip())]


def _cpu_decoder():
    """Reuse the local engine's dense fp16 weights when installed, doing math in fp32.

    The regular CPU constructor unpacks the quantized container on every cold
    launch. The GPU runner already saves its expansion on this PC. Map that
    existing file read-only; never create a second dense model on disk.
    """
    import phonon2_runner as engine
    if not hasattr(engine, "resolve_phonon2_model_dir") or not hasattr(engine, "PHONON2_CONTAINER_SHA256"):
        return engine.PhononRunner(device="cpu")
    model_dir = engine.resolve_phonon2_model_dir(None)
    cache = model_dir/"cache"/f"dense-{engine.PHONON2_CONTAINER_SHA256[:16]}-float16.safetensors"
    if not cache.is_file() or not (Path(engine.__file__).parent/"phonon2_lean.py").is_file():
        return engine.PhononRunner(device="cpu")

    import numpy as np
    import torch
    from phonon2_lean import LeanParakeet, LeanTokenizer
    from safetensors.torch import load_file

    class DenseCPU(engine.PhononRunner):
        def __init__(self):
            self.torch = torch
            self.device = torch.device("cpu")
            self.dtype = torch.float32
            self.use_graphs = False
            base = model_dir/"base"
            config = json.loads((base/"config.json").read_text(encoding="utf-8"))
            processor = json.loads((base/"processor_config.json").read_text(encoding="utf-8"))
            state = load_file(str(cache), device="cpu")
            self.model, missing, unexpected = LeanParakeet.from_state(config,state,self.device,self.dtype)
            if missing or unexpected:
                raise ValueError("Installed dense Phonon weights do not match the decoder")
            self.model.to(dtype=self.dtype).eval()
            self.features = engine.ParakeetFeatures(processor.get("feature_extractor",{}),torch,np,self.device)
            self.tokenizer = LeanTokenizer(base)
            cfg = self.model.config
            self.blank_id = int(getattr(cfg,"blank_token_id",None) or cfg.vocab_size-1)
            self.frame_s = self.features.hop * cfg.encoder_config.subsampling_factor / engine.SAMPLE_RATE

    return DenseCPU()


def _serve(engine_dir):
    import contextlib

    channel = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        sys.path.insert(0, engine_dir)
        runner = _cpu_decoder()
        while header := sys.stdin.buffer.read(4):
            size, = struct.unpack("<I", header)
            if not 0 < size <= 16000 * 4 * 32:
                raise ValueError("Invalid speech window size")
            data = sys.stdin.buffer.read(size)
            if len(data) != size:
                return
            print(json.dumps(_words(runner, data)), file=channel, flush=True)


_lock = threading.Lock()
_process = None
_idle = None


def _stop(process):
    if process and process.poll() is None:
        process.kill()
        process.wait()
    if process:
        process.stdin.close()
        process.stdout.close()


def _expire(process):
    with _lock:
        if _process is process and _idle is threading.current_thread():
            _stop(process)


def timed_words(wave, deadline):
    from .neyvia_dictation import _engine_dir, _engine_python
    from .addon_runtime import active, venv_python

    global _process, _idle
    with _lock:
        if _idle:
            _idle.cancel()
        if _process is None or _process.poll() is not None:
            # Resolve installed code independently of the observed workspace.
            addon = active("dictation")
            target = Path(addon["target"]) if addon else None
            engine = target / "engine" if target else _engine_dir({})
            if not engine or not (engine / "phonon2_runner.py").is_file():
                raise RuntimeError("Local Phonon-2 decoder is unavailable")
            python = venv_python(target) if target else _engine_python({}, engine) or sys.executable
            env = dict(os.environ, OMP_NUM_THREADS="4", MKL_NUM_THREADS="4", PHONON2_REPAIR="0")
            _process = subprocess.Popen([str(python), "-I", "-B", __file__, str(engine)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        process = _process
        timer = threading.Timer(max(.001, deadline - time.monotonic()), process.kill)
        timer.start()
        try:
            data = wave.astype("<f4", copy=False).tobytes()
            process.stdin.write(struct.pack("<I", len(data)) + data)
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise RuntimeError("Local Phonon-2 worker exited before returning word times")
            return json.loads(line)
        except (OSError, ValueError, RuntimeError):
            _stop(process)
            raise
        finally:
            timer.cancel()
            _idle = threading.Timer(90, _expire, (process,))
            _idle.daemon = True
            _idle.start()


if __name__ == "__main__":
    _serve(sys.argv[1])
else:
    atexit.register(lambda: _stop(_process))
