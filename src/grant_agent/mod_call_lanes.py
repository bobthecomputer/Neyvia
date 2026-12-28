"""Admission for tool calls that arrive over HTTP (the Claude Code mod route, lanes' ntool.py).

22 Oct: twenty art lanes shared one owner CL protocol, whose lock a CL run holds for the whole call, and Image
Studio's provider was single-flight with back-off retries. A read-only check sat behind other lanes' image jobs past
the 600 s client timeout, a killed client's call still ran later, and nothing new started for 37 minutes.

The rules here:
- A light call (reads, checks, describe, starting a job without waiting) never waits behind a heavy one: every web
  session has a few interpreter slots (``neyvia_cl.owner_slot``) and heavy calls can hold at most HEAVY_SLOTS of them.
- A heavy call (a wait=true Image Studio job, a LAYA 2D maker) takes a place in one FIFO pool of HEAVY_SLOTS across
  every session, so N lanes generate N-at-a-time up to the bound instead of one at a time.
- A slot is released in ``finally`` the moment the call returns, before the response is written.
- A caller that hangs up drops out of every queue it waits in, and a wait=true job it was waiting on is stopped.
- A caller that says how long it will wait (``answerWithin``) is answered inside that time: the call's own answer, or
  "still running" with the line that fetches it later (``within``). 10 Dec: an archive outlived the bridge's 90 s wait
  on every try, and the chat could not tell whether it had run.
"""
from __future__ import annotations

import contextvars
import os
import re
import select
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable

POLL_SECONDS = 0.25


class _Call:
    """One call that may outlive the HTTP request that started it."""

    def __init__(self, who: str, what: str) -> None:
        self.id, self.who, self.what, self.at = "call-" + os.urandom(4).hex(), who, what, time.monotonic()
        self.done, self.detached, self.queued = threading.Event(), False, False
        self.value: Any = None
        self.error: BaseException | None = None


_SERVING: contextvars.ContextVar[_Call | None] = contextvars.ContextVar("neyvia_call", default=None)
_CALLS: dict[str, _Call] = {}
_CALLS_LOCK = threading.Lock()
KEEP_SECONDS, KEEP_CALLS = 1800, 64
_STILL = re.compile(r"""\s*(?:do\s+)?still\(\s*["']?(call-[0-9a-f]{8})["']?\s*\)\s*""")


def waiting_turn(waiting: bool) -> None:
    """The call this thread serves entered or left a queue: a call that has not started can be told so."""
    call = _SERVING.get()
    if call is not None:
        call.queued = waiting


def _running(call: _Call) -> dict[str, Any]:
    seconds = round(time.monotonic() - call.at)
    line = 'still("' + call.id + '")'
    state = ("has not started: it waits for its turn behind other calls" if call.queued
             else "is still running")
    return {"ok": True, "status": "queued" if call.queued else "running", "call": call.id, "seconds": seconds,
            "text": f"R {call.what} {'queued' if call.queued else 'running'} {seconds} s\nQ it {state}. Do not send it again: "
                    f"{line} in neyvia.cl waits for its answer, which is kept for {KEEP_SECONDS // 60} minutes.\n",
            "next": {"tool": "neyvia.cl", "arguments": {"lines": line}}}


def _answer(call: _Call, seconds: float, shape: Callable[[dict], Any]) -> Any:
    if not call.done.wait(seconds):
        call.detached = True  # from here nobody listens on the socket, and the call finishes anyway
        with _CALLS_LOCK:
            now = time.monotonic()
            for old in [key for key, row in _CALLS.items() if row.done.is_set() and now - row.at > KEEP_SECONDS]:
                del _CALLS[old]
            _CALLS[call.id] = call
            while len(_CALLS) > KEEP_CALLS:
                _CALLS.pop(next(iter(_CALLS)))
        if not call.done.is_set():
            return shape(_running(call))
    if call.error is not None:
        raise call.error
    return call.value


def within(body: dict[str, Any], run: Callable[[], Any], *, who: str,
           shape: Callable[[dict], Any] = lambda value: {"ok": True, "result": value}) -> Any:
    """``run()``'s own answer, or within ``body["answerWithin"]`` seconds a "still running" answer naming the call.

    ``still("call-...")`` as the lines of neyvia.cl waits for that call again, answered here before any interpreter is
    needed, and only for the session that made it. A caller that sends no limit waits as long as the call takes."""
    limit = body.get("answerWithin")
    if not isinstance(limit, (int, float)) or isinstance(limit, bool):
        return run()
    limit = max(1.0, min(7200.0, float(limit)))
    args = body.get("args") if isinstance(body.get("args"), dict) else body.get("arguments")
    args = args if isinstance(args, dict) else {}
    tool = str(body.get("tool") or "").removeprefix("neyvia.")
    if tool == "native.call":  # the private envelope: name the action inside it
        tool = str(args.get("toolId") or tool).removeprefix("neyvia.")
    asked = _STILL.fullmatch(str(args.get("lines") or "")) if tool == "cl" else None
    if asked:
        call = _CALLS.get(asked.group(1))
        if call is None or call.who != who:
            return shape({"ok": False, "status": "unknown_call", "ran": None, "text":
                          "X still -> no call " + asked.group(1) + " is kept for this chat: Neyvia restarted since, or its "
                          f"{KEEP_SECONDS // 60} minutes are over. Read what it was to change before you send it again.\n"})
        return _answer(call, limit, shape)
    first = next((line.strip() for line in str(args.get("lines") or "").splitlines() if line.strip()[:1] not in {"", "G", "-"}), "")
    call = _Call(who, re.split(r"[(\s]", re.sub(r"^(?:do|run)\s+", "", first))[0][:80] if tool == "cl" and first else tool)
    gone = CLIENT_GONE.get()

    def work() -> None:
        _SERVING.set(call)
        if gone is not None:
            CLIENT_GONE.set(lambda: not call.detached and gone())
        try:
            call.value = run()
        except BaseException as exc:  # noqa: BLE001 - raised again in the thread that answers
            call.error = exc
        finally:
            call.done.set()

    threading.Thread(target=contextvars.copy_context().run, args=(work,), name="neyvia-" + call.id, daemon=True).start()
    return _answer(call, limit, shape)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name) or default)))
    except ValueError:
        return default


HEAVY_SLOTS = _env_int("NEYVIA_MOD_HEAVY_SLOTS", 3, 1, 8)
# One more interpreter slot per session than heavy calls can hold: a light call always finds a free one.
SESSION_SLOTS = HEAVY_SLOTS + 1

# The caller's "has it hung up?" probe for the call this thread serves (None outside an HTTP call).
CLIENT_GONE: contextvars.ContextVar[Callable[[], bool] | None] = contextvars.ContextVar("neyvia_client_gone", default=None)


class CallerLeft(Exception):
    """The HTTP caller closed its connection while the call was still waiting for a slot."""


def socket_gone(sock: socket.socket) -> Callable[[], bool]:
    """True once the peer closed or reset the connection. The request body is already read, so a readable socket
    means EOF or RST, never another request."""
    def gone() -> bool:
        try:
            readable, _, _ = select.select([sock], [], [], 0)
            if not readable:
                return False
            return sock.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True
    return gone


def caller_left() -> bool:
    probe = CLIENT_GONE.get()
    try:
        return bool(probe and probe())
    except Exception:  # noqa: BLE001 - a broken probe never cancels work
        return False


class FifoPool:
    """At most ``size`` holders; waiters are served strictly in arrival order. ``acquire`` gives up when ``gone()``
    turns true (the caller left) or ``timeout`` passes, and leaves the queue either way."""

    def __init__(self, size: int, name: str, admit: Callable[[int], bool] | None = None) -> None:
        self.size = size
        self.name = name
        self.admit = admit  # extra admission rule given the running count (the provider pool's memory floor)
        self._cond = threading.Condition()
        self._queue: deque = deque()
        self.running = 0
        self.peak = 0
        self.served = 0

    def acquire(self, *, gone: Callable[[], bool] | None = None, timeout: float | None = None, label: str = "") -> bool:
        ticket = (label, time.time())
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            self._queue.append(ticket)
            try:
                while True:
                    if (self._queue[0] is ticket and self.running < self.size
                            and (self.running == 0 or self.admit is None or self.admit(self.running))):
                        self._queue.popleft()
                        self.running += 1
                        self.peak = max(self.peak, self.running)
                        self.served += 1
                        self._cond.notify_all()
                        return True
                    if gone is not None and gone():
                        raise CallerLeft(f"left the {self.name} queue")
                    if deadline is not None and time.monotonic() >= deadline:
                        return False
                    self._cond.wait(POLL_SECONDS)
            finally:
                if ticket in self._queue:
                    self._queue.remove(ticket)
                    self._cond.notify_all()

    def release(self) -> None:
        with self._cond:
            self.running = max(0, self.running - 1)
            self._cond.notify_all()

    def state(self) -> dict[str, Any]:
        with self._cond:
            now = time.time()
            return {"slots": self.size, "running": self.running, "waiting": len(self._queue), "peak": self.peak,
                    "served": self.served, "oldestWaitSeconds": round(now - self._queue[0][1], 1) if self._queue else 0}


HEAVY = FifoPool(HEAVY_SLOTS, "heavy tool")


@contextmanager
def heavy_slot(heavy: bool, label: str = ""):
    """A place in the heavy pool for the duration of the block; a light call passes straight through."""
    if not heavy:
        yield
        return
    waiting_turn(True)
    HEAVY.acquire(gone=CLIENT_GONE.get(), label=label)
    waiting_turn(False)
    try:
        yield
    finally:
        HEAVY.release()


# ------------------------------------------------------------------------- what counts as heavy

# Image Studio jobs: heavy only when the caller waits for the result (wait=false starts the job and returns).
JOB_TOOLS = {"image.assets", "image.edit", "image.inpaint", "image.variations", "image.hillclimb", "image.model3d", "image.directions",
             "image.make"}
# Synchronous makers: a hidden LAYA 2D process for up to 15 minutes.
MAKER_TOOLS = {"gameart.pixel_art", "gameart.sprites", "gameart.animate", "gameart.cutout", "gameart.scan"}
# Manual procedures that wait for one of the above (manuals/cl/image-studio.cl, game-art.cl).
HEAVY_PROCEDURES = {"edit-image", "inpaint-region", "make-variations", "improve-toward-goal", "make-asset-set",
                    "cut-out-assets", "build-3d-model", "pixel-sprite", "sprite-sheet", "cut-out", "clean-scan",
                    "from-prompt", "animate-character", "idle-without-model"}
_CALL = re.compile(r"(?<![\w.-])(?:[.-]|[^\WA-Za-z_]\w*)*+([A-Za-z_][\w.-]*)\s*\(")
_WAIT = re.compile(r"\bwait\s*[=:]\s*(true|True)\b")
_QUOTED = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')


def is_heavy(name: str, args: dict[str, Any]) -> bool:
    short = str(name).removeprefix("neyvia.")
    if short in MAKER_TOOLS:
        return True
    if short in JOB_TOOLS:
        return bool(args.get("wait"))
    if short not in {"cl", "manual.script.run", "manual.run"}:
        return False
    lines = str(args.get("lines") or args.get("script") or "")
    for line in lines.splitlines():
        bare = _QUOTED.sub('""', line)
        for called in _CALL.findall(bare):
            called = called.removeprefix("neyvia.")
            if called in MAKER_TOOLS or called.rsplit(".", 1)[-1] in HEAVY_PROCEDURES:
                return True
            if called in JOB_TOOLS and _WAIT.search(bare):
                return True
    return False


def state() -> dict[str, Any]:
    from .neyvia_image_generate import provider_state
    return {"heavy": HEAVY.state(), "sessionSlots": SESSION_SLOTS, "provider": provider_state()}
