"""Reads files nobody vouches for in a process of its own, with a limit on time and on memory.

A damaged or hostile file can keep a reader busy for ever or make it ask for gigabytes, and one search pattern can hold
the whole interpreter. In the service that stopped every chat. Here only the reader stops, and the caller gets one
sentence about it. A reader answers several questions one after another, so a folder of programs starts one process,
and what it keeps of the last file helps the next question. It ends by itself when nobody asks for a while, when an
answer takes too long, and with the service.
"""
from __future__ import annotations

import atexit
import builtins
import importlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

SECONDS = 120
MEMORY = 2 * 1024 ** 3
MAX_ANSWER = 64 * 1024 * 1024
START_SECONDS = 60  # a first start on a slow disk, with a virus scanner looking on
IDLE_SECONDS = 180


class ReadingStopped(ValueError):
    """The reader took too long, wanted too much memory or ended on its own, so the file was not read."""


# ---- in the service --------------------------------------------------------------------------------------------

_waiting: dict[str, "_Reader"] = {}
_waiting_lock = threading.Lock()


def read_apart(module: str, function: str, *args, seconds: float | None = None, memory: int | None = None, lane: str = "files"):
    """``grant_agent.<module>.<function>(*args)`` in a reader process. Arguments and answer are JSON.

    ``lane`` keeps readers apart that hold on to different things: one waits in each lane for the next question."""
    seconds, memory = seconds or SECONDS, memory or MEMORY
    request = json.dumps({"module": module, "function": function, "args": args, "seconds": seconds}, default=str).encode()
    with _waiting_lock:
        reader = _waiting.pop(lane, None)
    if reader is not None and not reader.ready():
        reader.stop()
        reader = None
    reader = reader or _Reader()
    try:
        answer = reader.ask(request, seconds, memory)
    except BaseException:
        reader.stop()
        raise
    reader.asked = time.monotonic()
    with _waiting_lock:
        reader, spare = (None, reader) if lane in _waiting else (reader, None)
        if reader:
            _waiting[lane] = reader
    if spare:
        spare.stop()
    if "error" in answer:
        raise _error(answer["error"], answer["message"])
    return answer["value"]


@atexit.register
def close_readers() -> None:
    with _waiting_lock:
        readers = list(_waiting.values())
        _waiting.clear()
    for reader in readers:
        reader.stop()


class _Reader:
    def __init__(self):
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        places = [str(Path(__file__).resolve().parents[1]), *(place for place in sys.path if place)]
        program = "import sys; sys.path[:] = sys.argv[1:]; from grant_agent.read_apart import serve; serve()"
        self.process = subprocess.Popen([sys.executable, "-c", program, *dict.fromkeys(places)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs())
        from .local_network_policy import register_idle_child
        register_idle_child(self.process, kind="Reading a file", busy=lambda: self not in _waiting.values(), stop=self._stop_if_idle)
        self.answers: queue.Queue = queue.Queue()
        self.asked = time.monotonic()
        self.pid = None
        threading.Thread(target=self._listen, name="neyvia-read-apart", daemon=True).start()

    def _stop_if_idle(self):
        """Local only is being turned on. False: somebody took this reader just now."""
        with _waiting_lock:
            lane = next((name for name, reader in _waiting.items() if reader is self), None)
            if lane is None:
                return False
            del _waiting[lane]
        self.stop()
        return True

    def _listen(self):
        try:
            for line in self.process.stdout:
                self.answers.put(line)
        except (OSError, ValueError):  # closed by stop()
            pass
        self.answers.put(None)

    def ready(self) -> bool:
        return self.process.poll() is None and time.monotonic() - self.asked < IDLE_SECONDS - 20

    def ask(self, request: bytes, seconds: float, memory: int) -> dict:
        if self.pid is None:  # in a Windows environment the process we start only starts the real one
            self.pid = self._answer(START_SECONDS, memory, "The part of Neyvia that reads files did not start in time. Try again.")["pid"]
        try:
            self.process.stdin.write(request + b"\n")
            self.process.stdin.flush()
        except OSError:
            raise ReadingStopped("The part of Neyvia that reads files ended before it could read this one. Try again.") from None
        return self._answer(seconds, memory, f"Reading this took longer than {round(seconds)} seconds, so it was stopped and there is no "
                            "result. The file may be damaged, made to keep a reader busy, or simply very large.")

    def _answer(self, seconds: float, memory: int, too_long: str) -> dict:
        end = time.monotonic() + seconds
        while True:
            try:
                line = self.answers.get(timeout=min(0.1, max(0.001, end - time.monotonic())))
            except queue.Empty:
                if self.pid and _memory(self.pid) > memory:
                    raise ReadingStopped(f"Reading this needed more than {memory / 1024 ** 3:.1f} GB of memory, so it was stopped and there is no "
                                         "result. The file may be damaged or made to do this.") from None
                if time.monotonic() >= end:
                    raise ReadingStopped(too_long) from None
                continue
            if line is None:
                raise ReadingStopped("The part of Neyvia that reads files ended while it read this, so there is no result. "
                                     "The file may be damaged or made to do this.")
            return json.loads(line)

    def stop(self) -> None:
        if self.process.poll() is None:
            if self.pid and self.pid != self.process.pid:
                import psutil
                try:
                    psutil.Process(self.pid).kill()
                except psutil.Error:
                    pass
            self.process.kill()
        self.process.wait()
        try:
            self.process.stdin.close()
        except OSError:
            pass


def _error(name: str, message: str) -> Exception:
    """The reader's exception, as far as callers tell them apart: a file that is not there, or one that cannot be read."""
    kind = getattr(builtins, name, None)
    if isinstance(kind, type) and issubclass(kind, OSError):
        return kind(message)
    if name in {"RecursionError", "MemoryError"}:
        return ValueError("This file is damaged or made to break its reader: its parts are nested or repeated without end.")
    if isinstance(kind, type) and not issubclass(kind, ValueError):
        return ValueError(f"This file does not have the form it claims ({name}: {message})")
    return ValueError(message)


def _memory(pid: int) -> int:
    """What the process holds for itself. Pages of the file it looks at do not count: the system can drop those."""
    if sys.platform == "darwin":
        return _mac_memory(pid)
    import psutil
    try:
        info = psutil.Process(pid).memory_info()
    except psutil.Error:
        return 0
    return info.private if os.name == "nt" else info.rss - getattr(info, "shared", 0)


def _mac_memory(pid: int) -> int:
    """The physical footprint, as Activity Monitor shows it; the resident size leaves out what macOS has compressed."""
    import ctypes
    usage = (ctypes.c_uint64 * 12)()  # rusage_info_v0: a 16-byte id, then ten numbers, of which this is the eighth
    try:
        failed = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(0), usage)
    except (AttributeError, OSError):
        return 0
    return 0 if failed else usage[9]


# ---- in the reader ---------------------------------------------------------------------------------------------

def serve() -> None:
    import faulthandler
    import logging
    questions, answers = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    nowhere = open(os.devnull, "w")
    os.dup2(nowhere.fileno(), sys.stdout.fileno())  # a library that prints does not break the conversation
    logging.disable(logging.CRITICAL)

    def reply(answer: dict):
        answers.write(json.dumps(answer).encode() + b"\n")
        answers.flush()

    def end_after(seconds: float):
        # Neyvia stops a reader that takes too long. This holds without it too, also while a search holds the interpreter.
        faulthandler.dump_traceback_later(seconds, exit=True, file=nowhere)

    end_after(IDLE_SECONDS)
    reply({"pid": os.getpid()})
    for line in iter(questions.readline, b""):
        question = json.loads(line)
        end_after(question["seconds"] + 10)
        try:
            value = getattr(importlib.import_module("grant_agent." + question["module"]), question["function"])(*question["args"])
            answer = json.dumps({"value": value}).encode()
            if len(answer) > MAX_ANSWER:
                raise ValueError("There is more in this file than one answer can hold. Ask for a smaller part of it.")
            answers.write(answer + b"\n")
            answers.flush()
            del value, answer
        except Exception as error:
            reply({"error": type(error).__name__, "message": str(error)[:4000]})
        end_after(IDLE_SECONDS)
