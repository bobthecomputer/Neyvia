"""Run one memory-heavy function (video decoding, frame arrays, OCR) in a short-lived child Python process.

The service process is long-lived: decoded frames, numpy temporaries and in-process OCR objects that run inside it
leave its memory high long after the check ends (the live backend grew from about 6 GB to almost 10 GB in steps
while a director ran media reviews on 22-23 Nov). A child process gives every byte back to the PC when it exits.

    result = call("grant_agent.motion_review", "review_video", {"path": "film.mp4"}, timeout=420)

The function must take JSON-able keyword arguments and return a JSON-able value. An exception in the child is
raised again here as ChildError with the child's own type and message; a child that runs past its timeout is
stopped with what it started, such as a video decoder (only that child: we started it and hold its handle).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
OFF = "NEYVIA_CHILD_RUN"  # "0" runs in this process (for a debugger); never set by Neyvia itself

CHILD = r"""
import importlib, json, sys, traceback
args_path, out_path, module, name = sys.argv[1:5]
with open(args_path, encoding='utf-8') as f:
    kwargs = json.load(f)
try:
    value = getattr(importlib.import_module(module), name)(**kwargs)
    payload = {'ok': True, 'value': value}
except BaseException as exc:
    payload = {'ok': False, 'type': type(exc).__name__, 'message': str(exc)[:2000], 'trace': traceback.format_exc()[-3000:]}
with open(out_path, 'w', encoding='utf-8') as f:
    json.dump(payload, f, default=str)
"""


class ChildError(RuntimeError):
    def __init__(self, kind, message, trace=""):
        super().__init__(f"{kind}: {message}")
        self.kind, self.message, self.trace = kind, message, trace


def call(module: str, name: str, kwargs: dict, *, timeout: float):
    if os.environ.get(OFF) == "0":
        import importlib
        return getattr(importlib.import_module(module), name)(**kwargs)
    with tempfile.TemporaryDirectory(prefix="neyvia-child-") as folder:
        args_path, out_path = Path(folder) / "args.json", Path(folder) / "out.json"
        args_path.write_text(json.dumps(kwargs, default=str), encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(SRC), *([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])])
        env["PYTHONUTF8"] = "1"
        process = subprocess.Popen([sys.executable, "-c", CHILD, str(args_path), str(out_path), module, name],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env,
                                   creationflags=NO_WINDOW, cwd=folder)
        try:
            _, said = process.communicate(timeout=timeout)
        except BaseException:
            from .subprocess_utils import stop_owned_process
            stop_owned_process(process)
            process.stderr.close()
            raise
        if not out_path.is_file():
            tail = (said or b"").decode("utf-8", "replace").strip().splitlines()
            raise ChildError("ChildStopped", f"exit {process.returncode}: " + (tail[-1] if tail else "no output"))
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    if not payload["ok"]:
        raise ChildError(payload["type"], payload["message"], payload.get("trace", ""))
    return payload["value"]
