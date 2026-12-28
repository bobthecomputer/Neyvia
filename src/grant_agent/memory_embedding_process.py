"""Bounded CPU-only embedding child; private text travels only over pipes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

MAX_FRAME = 2_000_000


def encode_bounded(texts, *, timeout_seconds=20):
    request = json.dumps(texts, ensure_ascii=True).encode("ascii")
    if len(texts) > 129 or len(request) > MAX_FRAME:
        raise ValueError("Memory embedding request exceeds its bound")
    from .nightshift_resources import memory_reading
    reading = memory_reading()
    if not reading or reading["commitFreeGb"] < 8 or reading["freeRamGb"] < 4:
        raise RuntimeError("Memory embedding headroom unavailable")
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               CUDA_VISIBLE_DEVICES="-1", TOKENIZERS_PARALLELISM="false",
               OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
    process = subprocess.Popen([sys.executable, "-P", "-m", "grant_agent.memory_embedding_process"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    from .local_network_policy import register_idle_child, stop_child
    register_idle_child(process, kind="Searching what Neyvia learned", busy=lambda: False, stop=lambda: stop_child(process))
    job = None
    try:
        if os.name == "nt":
            from .program_tools import _windows_job
            job = _windows_job(process, 4096)
        # The child waits for stdin before importing a model. Limits are installed first.
        deadline, first = time.monotonic() + timeout_seconds, True
        while True:
            reading = memory_reading()
            if not reading or reading["commitFreeGb"] < 4 or time.monotonic() >= deadline:
                raise TimeoutError("Memory embedding resource/time budget exceeded")
            try:
                output, _ = process.communicate(request if first else None, timeout=.2)
                break
            except subprocess.TimeoutExpired:
                first = False
        if process.returncode or len(output) > MAX_FRAME:
            raise RuntimeError("Memory embedding worker unavailable")
        value = json.loads(output)
        return value["vectors"], value["identity"]
    finally:
        if process.poll() is None:
            process.kill()  # Only this Popen's exact child; its job forbids descendants.
            process.wait(timeout=5)
        if job is not None:
            job.Close()


def main():
    request = sys.stdin.buffer.read(MAX_FRAME + 1)
    if len(request) > MAX_FRAME:
        raise ValueError("Memory embedding request too large")
    texts = json.loads(request)
    if (not isinstance(texts, list) or len(texts) > 129
            or any(not isinstance(text, str) or len(text) > 4000 for text in texts)):
        raise ValueError("Invalid memory embedding batch")
    if os.name != "nt":
        import resource
        limit = 4 * 1024**3
        if sys.platform == "darwin":
            # macOS counts what every program maps at its start (hundreds of GB) and refuses a limit below that.
            from .program_worker import _mac_memory
            limit += _mac_memory()[0]
        limit = min([limit, *(value for value in resource.getrlimit(resource.RLIMIT_AS) if value != resource.RLIM_INFINITY)])
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    # Existing pinned local assets only; encode() may otherwise download on a cold machine.
    from .sidebar_model_assets import model_path
    if not (model_path() / "receipt.json").is_file():
        raise FileNotFoundError("Local embedding assets are not installed")
    from .neyvia_sidebar_semantics import encode
    vectors, identity = encode(None, texts)
    response = json.dumps({"vectors": vectors, "identity": identity}, ensure_ascii=True)
    if len(response) > MAX_FRAME:
        raise ValueError("Memory embedding response too large")
    sys.stdout.write(response)


if __name__ == "__main__":
    main()
