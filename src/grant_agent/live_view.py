"""Live view: the owner watches and steers something that runs hidden on the agent desktop, at 60 frames a second.

The agent desktop is never composed by Windows, so nothing there can be screen-captured from outside. Each target hands
Neyvia its own picture instead and takes the owner's input back:

* a game or app with a hook speaks NEYVIA LIVE PROTOCOL v1 over one local socket (``SocketSource``);
* Neyvia's own adapters (a browser page, an app window) push frames in-process with ``Relay.publish`` and receive input
  through ``Relay.on_input``.

NEYVIA LIVE PROTOCOL v1 (the target's side):
  1. ``<live>/enabled`` appears holding a run token -> the target listens on 127.0.0.1 port 0 and writes
     ``<live>/port.json`` {"port", "token", "pid"} by atomic replace, retrying the replace for up to 1 s (on Windows it
     fails while a reader has the file open). ``enabled`` removed -> close, delete port.json, release all input.
  2. Neyvia connects and sends ``NEYVIA-LIVE 1 <token>\\n``.
  3. Frames, target -> Neyvia, every rendered frame: a 24-byte little-endian header (magic ``NXLF``, u32 seq, u16 w,
     u16 h, u8 fmt, 3 zero bytes, u32 target ms, u32 payload length) then the payload. fmt 1 = JPEG, 2 = BGRA8,
     3 = RGBA8 (rows top-down, no padding), 4 = PNG. The target never blocks on the socket; it drops a frame instead.
  4. Input, Neyvia -> target, newline-delimited JSON on the same socket on every change plus a 200 ms keepalive:
     {"seq": n, "pad": {...}} for games, {"seq": n, "pointer": {...}} / {"seq": n, "key": {...}} / {"seq": n,
     "text": "..."} for apps and pages. The target releases everything when no line came for 0.5 s or on disconnect.

Viewers get the newest frame only (``Relay.wait``); a slow viewer skips frames instead of falling behind.

A relay given ``record_to`` keeps the last few seconds (``RECORD_S`` at ``RECORD_FPS``) and writes them there when it
closes, so the owner's screen can play the most recent run back once the target has stopped (play_recent.py).
"""

from __future__ import annotations

import collections
import copy
import io
import json
import os
import shutil
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable

HEAD = struct.Struct("<4sIHHB3xII")
MAGIC = b"NXLF"
JPEG, BGRA, RGBA, PNG = 1, 2, 3, 4
MAX_PAYLOAD = 16 * 1024 * 1024
MAX_SIDE = 1920
QUALITY = 82
IDLE_CLOSE_S = 20.0       # a relay nobody watches or steers closes itself
FRAME_GAP_S = 10.0        # once frames flow, this long without one closes the channel (the target hung)
CONNECT_WAIT_S = 30.0     # how long a target may take to open its socket after ``enabled`` appears
OFFER_WAIT_S = 600.0      # an agent's offer stays ready this long for the owner to take control
HANDBACK_GRACE_S = 1.5     # a view handing back closes the source unless another view takes over by then
PORT_POLL_S = 0.015       # port.json is checked this often while a target starts (a stat; nothing is held open)
RECORD_FPS = 12           # the last-run recording: this many frames a second ...
RECORD_S = 8.0            # ... over the last this many seconds
RECORD_KEEP = 3           # recordings kept per target
UNWATCHED_PULL_S = 2.0    # a socket target's frames are still pulled this long after the last viewer left

_relays: dict[str, "Relay"] = {}
_lock = threading.Lock()


class LiveError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _encode(fmt: int, w: int, h: int, payload: bytes) -> bytes:
    if fmt == JPEG:
        return payload
    from PIL import Image  # Pillow's wheels carry libjpeg-turbo: ~4-6 ms for 960x540
    if fmt == PNG:  # viewers get JPEG either way (the Obscura live view sends JPEG, which passes through above)
        image = Image.open(io.BytesIO(payload)).convert("RGB")
        if image.width > MAX_SIDE or image.height > MAX_SIDE:
            image.thumbnail((MAX_SIDE, MAX_SIDE))
    else:
        image = Image.frombuffer("RGBA", (w, h), payload, "raw", "BGRA" if fmt == BGRA else "RGBA", 0, 1).convert("RGB")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=QUALITY, subsampling=2)
    return out.getvalue()


class Relay:
    """One live target: the newest encoded frame for viewers, and the input path back."""

    def __init__(self, key: str, *, kind: str, title: str = ""):
        self.key, self.kind, self.title = key, kind, title
        self.on_input: Callable[[dict], None] | None = None
        self.on_close: Callable[[], None] | None = None
        self.connected_at: float | None = None
        self.idle_s = IDLE_CLOSE_S  # an offer to the owner waits longer (OFFER_WAIT_S)
        self.viewer = ""  # the view that took control last; an older view's hand-back is ignored
        self.note = ""  # a source's plain-words notice (an input it refused); the next input reply carries it once
        self.error = ""
        self.closed = False
        self._cond = threading.Condition()
        self._frame: tuple[int, int, int, int, bytes] | None = None   # seq, w, h, target ms, jpeg
        self._raw: tuple[int, int, int, int, int, bytes] | None = None  # seq, w, h, fmt, target ms, payload
        self._raw_ready = threading.Event()
        self._input_seq = 0
        self._touched = time.monotonic()
        self._viewers = 0
        self._shown: list[float] = []
        # When each startup step happened (monotonic): opened -> port seen -> connected -> first frame shown.
        self.timeline: dict[str, float] = {"opened": time.monotonic()}
        self.record_to: Path | None = None
        self.record_build = ""  # the build the recording shows, written with it
        self._recorded: collections.deque = collections.deque(maxlen=int(RECORD_FPS * RECORD_S))
        self._recorded_at = 0.0
        self._encode_ms: collections.deque = collections.deque(maxlen=120)
        self._want = threading.Event()
        self._unwatched_at = time.monotonic()
        threading.Thread(target=self._encoder, name=f"live-encode:{key}", daemon=True).start()

    # --- frames in -------------------------------------------------------------------------------------------------
    def publish(self, seq: int, w: int, h: int, fmt: int, payload: bytes, target_ms: int = 0) -> None:
        """Hand over a frame. Raw frames are encoded off this thread; a newer frame replaces one not yet encoded."""
        if not (0 < w <= MAX_SIDE * 2 and 0 < h <= MAX_SIDE * 2) or fmt not in (JPEG, BGRA, RGBA, PNG):
            raise LiveError("bad_frame", f"Frame {w}x{h} fmt {fmt} is not something the live view can show.")
        if fmt in (BGRA, RGBA) and len(payload) != w * h * 4:
            raise LiveError("bad_frame", f"A {w}x{h} raw frame needs {w * h * 4} bytes, got {len(payload)}.")
        self._raw = (seq, w, h, fmt, target_ms, payload)
        self._raw_ready.set()

    def _encoder(self) -> None:
        while not self.closed:
            if not self._raw_ready.wait(0.5):
                continue
            self._raw_ready.clear()
            raw, self._raw = self._raw, None
            if raw is None:
                continue
            seq, w, h, fmt, target_ms, payload = raw
            started = time.perf_counter()
            try:
                jpeg = _encode(fmt, w, h, payload)
            except Exception as exc:  # a broken frame must not end the stream
                self.error = f"A frame could not be encoded: {exc}"
                continue
            self._encode_ms.append((time.perf_counter() - started) * 1000)
            now = time.monotonic()
            self.timeline.setdefault("firstFrame", now)
            if self.record_to is not None and now - self._recorded_at >= 1.0 / RECORD_FPS:
                self._recorded_at = now
                self._recorded.append((time.time(), w, h, jpeg))
            with self._cond:
                self._frame = (seq, w, h, target_ms, jpeg)
                self._frame_at = time.monotonic()
                self._shown = [t for t in self._shown if now - t < 1.0] + [now]
                self._cond.notify_all()

    # --- frames out ------------------------------------------------------------------------------------------------
    def wait(self, after: int | None, timeout: float = 1.0) -> tuple[int, int, int, int, bytes] | None:
        """The newest frame whose seq differs from ``after``; None when none came within ``timeout``."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while not self.closed:
                frame = self._frame
                if frame is not None and frame[0] != after:
                    return frame
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
        return None

    def watching(self, delta: int) -> None:
        with self._cond:
            self._viewers += delta
            self._touched = time.monotonic()
            if self._viewers > 0:
                self._want.set()
            elif delta < 0:
                self._unwatched_at = time.monotonic()

    def wanted(self, timeout: float = 0.0) -> bool:
        """Whether a socket target's frames should be pulled now: while someone watches, for a moment after the last
        viewer left, and until the first frame came. Unpulled, the target's send buffer stays full, so it skips the
        frame readback it would otherwise pay on every rendered frame (about 13 ms a frame in one game)."""
        if self._viewers > 0 or self._frame is None or self.closed or time.monotonic() - self._unwatched_at < UNWATCHED_PULL_S:
            return True
        self._want.clear()
        return self._want.wait(timeout) if timeout else False

    # --- input -----------------------------------------------------------------------------------------------------
    def send(self, event: dict) -> int:
        """Forward one input event ({"pad"} | {"pointer"} | {"key"} | {"text"}) to the target."""
        if self.closed:
            raise LiveError("live_closed", self.error or "The live view has closed.")
        if self.on_input is None:
            return 0  # the target is still starting; the next keepalive carries the state
        self._input_seq += 1
        self._touched = time.monotonic()
        self.on_input({**event, "seq": self._input_seq})
        return self._input_seq

    # --- state -----------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        frame = self._frame
        opened = self.timeline["opened"]
        encode = sorted(self._encode_ms)
        return {
            "key": self.key, "kind": self.kind, "title": self.title, "closed": self.closed, "error": self.error,
            "connected": self.on_input is not None, "viewers": self._viewers, "starting": self.on_input is None and not self.closed,
            "fps": len([t for t in self._shown if time.monotonic() - t < 1.0]),
            "frame": {"seq": frame[0], "w": frame[1], "h": frame[2]} if frame else None,
            # How long ago the newest frame arrived. A screencast sends frames only when the page changes, so a still
            # page ages; the frame is still the page as it is (a recording is never sent through a relay).
            "frameAgeMs": round((time.monotonic() - getattr(self, "_frame_at", 0.0)) * 1000) if frame and getattr(self, "_frame_at", 0.0) else None,
            # Startup in ms from the moment the view asked: when port.json named a live port, the socket connected and
            # the first frame was ready. Plus Neyvia's own cost per frame (encoding the target's raw pixels to JPEG).
            "startup": {name: round((at - opened) * 1000) for name, at in self.timeline.items() if name != "opened"},
            "encodeMs": round(encode[len(encode) // 2], 2) if encode else None,
            "pulling": self.wanted(),  # false: nobody watches, so the target is not asked for frames
        }

    def idle(self) -> bool:
        return self._viewers <= 0 and time.monotonic() - self._touched > self.idle_s

    def close(self, error: str = "") -> None:
        if self.closed:
            return
        self.error = error or self.error
        self.closed = True
        self._raw_ready.set()
        with self._cond:
            self._cond.notify_all()
        if self.record_to is not None and self._recorded:
            frames, self._recorded = list(self._recorded), collections.deque()
            threading.Thread(target=save_recording, args=(self.record_to, frames, self.title, self.record_build), daemon=True).start()
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass


class SocketSource:
    """Connects a Relay to a target that speaks NEYVIA LIVE PROTOCOL v1 through ``<live>/port.json``."""

    def __init__(self, relay: Relay, live_dir: Path, token: str, wait_s: float = CONNECT_WAIT_S):
        self.relay, self.live_dir, self.token, self.wait_s = relay, live_dir, token, max(5.0, min(600.0, wait_s))
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._port_stamp: int | None = None
        self._port_value: int | None = None
        self._port_pid: int | None = None
        self.deadline = time.monotonic() + self.wait_s
        relay.on_close = self._shutdown
        threading.Thread(target=self._run, name=f"live-socket:{relay.key}", daemon=True).start()

    def _port(self) -> int | None:
        # Read only when the file changed: on Windows an open handle makes the target's atomic replace fail.
        path = self.live_dir / "port.json"
        try:
            stamp = path.stat().st_mtime_ns
            if stamp == self._port_stamp:
                return self._port_value
            info = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, ValueError):
            return None
        self._port_stamp = stamp
        self._port_value = int(info["port"]) if str(info.get("token") or "") == self.token and info.get("port") else None
        try:
            self._port_pid = int(info.get("pid") or 0) or None
        except (TypeError, ValueError):
            self._port_pid = None
        return self._port_value

    def _read_exact(self, sock: socket.socket, size: int) -> bytes:
        data = bytearray(size)  # filled in place: a 2 MB raw frame is never copied chunk by chunk
        view, got = memoryview(data), 0
        while got < size:
            count = sock.recv_into(view[got:], size - got)
            if not count:
                raise ConnectionError("the target closed the live channel")
            got += count
        return bytes(data) if size <= HEAD.size else data

    def _connect(self) -> socket.socket | None:
        """Wait for the target's socket: it may still be starting (a game can take a minute to boot).

        port.json is stat-ed every 15 ms (read only when it changed), so a target that is already up connects at once and
        a booting one within a frame of writing it. Nothing is held open on the folder: the target's launcher may rename
        it while it starts. A port.json whose pid is gone is skipped: on Windows a loopback connect to a closed port
        retries for about 2 s, which was the slowest part of taking control of a stale folder."""
        relay, last_error = self.relay, ""
        deadline = self.deadline = time.monotonic() + self.wait_s
        failed: tuple[int | None, float] = (None, 0.0)  # the port.json stamp that refused, and when to try it again
        while not relay.closed:
            port = self._port()
            now = time.monotonic()
            if port is not None and (self._port_stamp != failed[0] or now >= failed[1]) and self._pid_alive():
                relay.timeline.setdefault("port", now)
                try:
                    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.sendall(f"NEYVIA-LIVE 1 {self.token}\n".encode("ascii"))
                    relay.timeline["connected"] = time.monotonic()
                    return sock
                except OSError as exc:  # not listening yet: try again when port.json changes, or in 0.5 s
                    last_error = str(exc)
                    failed = (self._port_stamp, time.monotonic() + 0.5)
            if time.monotonic() > deadline:
                relay.close(f"The target did not open its live channel within {int(self.wait_s)} s"
                            f"{f' ({last_error})' if last_error else ''}. Is it running with its live hook?")
                return None
            time.sleep(PORT_POLL_S)
        return None

    def _pid_alive(self) -> bool:
        pid = self._port_pid
        if not pid or os.name != "nt":
            return True
        import ctypes  # os.kill(pid, 0) on Windows sends CTRL_C; ask for the exit code instead
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        try:
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)

    def _run(self) -> None:
        relay = self.relay
        sock = self._connect()
        if sock is None:
            return
        try:
            # A booting game opens its socket before its first frame is drawn (loading screens), so the first
            # frame may take until the start deadline; after that a 10 s silence means the target hung.
            sock.settimeout(max(FRAME_GAP_S, self.deadline - time.monotonic()))
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
            self._sock = sock
            relay.on_input = self._send
            relay.connected_at = time.monotonic()
            seq_first = True
            while not relay.closed:
                if not relay.wanted(0.25):  # nobody watches: leave frames unread, so the target stops capturing them
                    continue
                magic, seq, w, h, fmt, target_ms, size = HEAD.unpack(self._read_exact(sock, HEAD.size))
                if magic != MAGIC or size > MAX_PAYLOAD:
                    raise ConnectionError("the target sent something that is not a live frame")
                relay.publish(seq, w, h, fmt, self._read_exact(sock, size), target_ms)
                if seq_first:
                    sock.settimeout(FRAME_GAP_S)
                    seq_first = False
        except LiveError as exc:
            relay.close(exc.message)
        except (OSError, ConnectionError) as exc:
            relay.close("" if relay.closed else f"The live channel closed: {exc}")

    def _send(self, event: dict) -> None:
        sock = self._sock
        if sock is None:
            raise LiveError("live_not_ready", "The target has not connected yet.")
        line = (json.dumps(event, separators=(",", ":")) + "\n").encode("utf-8")
        with self._send_lock:
            try:
                sock.sendall(line)
            except OSError as exc:
                self.relay.close(f"Input could not reach the target: {exc}")
                raise LiveError("live_closed", "The target stopped taking input.") from exc

    def _shutdown(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _reap() -> None:
    for key, relay in list(_relays.items()):
        if relay.closed or relay.idle():
            relay.close()
            _relays.pop(key, None)


def open_socket(key: str, live_dir: Path, token: str, *, kind: str, title: str = "", wait_s: float = CONNECT_WAIT_S) -> Relay:
    """The relay for ``key``, connected to a protocol target in ``live_dir``; reused while it stays open."""
    with _lock:
        _reap()
        relay = _relays.get(key)
        if relay is not None and not relay.closed:
            return relay
        relay = Relay(key, kind=kind, title=title)
        SocketSource(relay, Path(live_dir), token, wait_s)
        _relays[key] = relay
        return relay


def adopt(relay: Relay) -> Relay:
    """Register a relay fed in-process (a browser page or window adapter)."""
    with _lock:
        _reap()
        old = _relays.get(relay.key)
        if old is not None and old is not relay:
            old.close()
        _relays[relay.key] = relay
        return relay


def get(key: str) -> Relay | None:
    with _lock:
        relay = _relays.get(key)
        return relay if relay is not None and not relay.closed else None


def open_keys(prefix: str) -> list[str]:
    """Keys of the open relays whose key starts with ``prefix`` (for status views)."""
    with _lock:
        return [key for key, relay in _relays.items() if key.startswith(prefix) and not relay.closed]


def close(key: str) -> bool:
    with _lock:
        relay = _relays.pop(key, None)
    if relay is None:
        return False
    relay.close()
    return True


def stream(relay: Relay, write: Callable[[bytes], None], gone: Callable[[], bool]) -> None:
    """Write NXLF frames (always JPEG) to a viewer until it leaves or the relay closes. Only the newest frame is sent."""
    relay.watching(+1)
    try:
        last = None
        checked = time.monotonic()
        while not relay.closed:
            frame = relay.wait(last, 0.5)
            if frame is not None:
                seq, w, h, target_ms, jpeg = frame
                write(HEAD.pack(MAGIC, seq, w, h, JPEG, target_ms, len(jpeg)) + jpeg)
                last = seq
            now = time.monotonic()
            if frame is None or now - checked > 0.5:
                checked = now
                if gone():
                    return
        if relay.error:  # tell the viewer why: an empty JPEG-less frame whose payload is the reason
            reason = relay.error.encode("utf-8")[:2000]
            write(HEAD.pack(MAGIC, 0, 0, 0, 0, 0, len(reason)) + reason)
    finally:
        relay.watching(-1)


def token() -> str:
    # 32 lowercase hex: hooks check the marker's shape (a game bridge and launcher accept 32..64 only).
    return os.urandom(16).hex()


def save_recording(where: Path, frames: list[tuple[float, int, int, bytes]], title: str = "", build: str = "") -> Path | None:
    """Write a relay's last seconds as <where>/run-<ms>/{NNNN.jpg, recent.json}; keep the newest RECORD_KEEP runs.

    The folder appears complete or not at all (written under a dot name, then renamed)."""
    if not frames:
        return None
    where = Path(where)
    name = f"run-{int(frames[-1][0] * 1000)}"
    temp = where / f".{name}.{os.getpid()}.tmp"
    try:
        temp.mkdir(parents=True, exist_ok=True)
        rows = []
        for index, (at, w, h, jpeg) in enumerate(frames):
            (temp / f"{index:04d}.jpg").write_bytes(jpeg)
            rows.append({"file": f"{index:04d}.jpg", "at": round(at, 3), "w": w, "h": h})
        span = frames[-1][0] - frames[0][0]
        (temp / "recent.json").write_text(json.dumps({
            "schema": "neyvia.live.recent/1", "title": title, "build": build, "startedAt": frames[0][0], "endedAt": frames[-1][0],
            "seconds": round(span, 2), "fps": round((len(frames) - 1) / span, 2) if span > 0 else 0, "frames": rows,
        }), encoding="utf-8")
        os.replace(temp, where / name)
    except OSError:
        shutil.rmtree(temp, ignore_errors=True)
        return None
    runs = sorted((entry for entry in where.iterdir() if entry.is_dir() and entry.name.startswith("run-")), key=lambda entry: entry.name)
    for old in runs[:-RECORD_KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return where / name


# ---- input and control from the owner's view (connected_live_command) -----------------------------------------------

POINTER_TYPES = {"move", "down", "up", "wheel"}
KEY_TYPES = {"down", "up"}
PAD_BUTTONS = ("left", "right", "up", "down", "a", "b", "x", "y", "lb", "rb", "lt", "rt", "start", "back", "ls", "rs")
PAD_AXES = ("lx", "ly", "rx", "ry")


def _unit(value: Any) -> float:
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError("outside the picture")
    return round(number, 5)


def clean_event(event: Any) -> dict | None:
    """One owner input event, checked: pointer positions are fractions of the picture (0..1), keys are DOM codes."""
    if not isinstance(event, dict):
        return None
    try:
        if isinstance(event.get("pad"), dict):
            raw = event["pad"]
            pad = {name: 1 if raw.get(name) else 0 for name in PAD_BUTTONS}
            for name in PAD_AXES:
                pad[name] = max(-1.0, min(1.0, round(float(raw.get(name) or 0), 3)))
            return {"pad": pad}
        if isinstance(event.get("pointer"), dict):
            raw = event["pointer"]
            if raw.get("type") not in POINTER_TYPES:
                return None
            out = {"type": raw["type"], "x": _unit(raw.get("x")), "y": _unit(raw.get("y")),
                   "button": max(0, min(4, int(raw.get("button") or 0))), "buttons": max(0, min(31, int(raw.get("buttons") or 0)))}
            if raw["type"] == "wheel":
                out["dx"] = max(-5000, min(5000, int(raw.get("dx") or 0)))
                out["dy"] = max(-5000, min(5000, int(raw.get("dy") or 0)))
            return {"pointer": out}
        if isinstance(event.get("key"), dict):
            raw = event["key"]
            code, key = str(raw.get("code") or "")[:32], str(raw.get("key") or "")[:32]
            if raw.get("type") not in KEY_TYPES or not (code or key):
                return None
            return {"key": {"type": raw["type"], "code": code, "key": key,
                            **{mod: bool(raw.get(mod)) for mod in ("ctrl", "shift", "alt", "meta")}}}
        if isinstance(event.get("text"), str) and 0 < len(event["text"]) <= 2000:
            return {"text": event["text"]}
    except (TypeError, ValueError):
        return None
    return None


def command(body: dict) -> dict:
    """connected_live_command {id, action: status | input (+ events[] or pad) | close (+ viewer)}.

    ``id`` is the relay key the source registered (a chat id for a build, ``browser:<tab>``, ``app:<window>``)."""
    try:
        return _command(body)
    except LiveError as exc:
        from .connected_sessions.broker import ConnectedError
        raise ConnectedError(exc.code, exc.message, exc.status) from exc


def _command(body: dict) -> dict:
    key = str(body.get("id") or "")
    action = str(body.get("action") or "status")
    relay = get(key)
    # The view's own words: its source opened the relay already (a browser tab's or app window's live op), so taking
    # control only names the viewer, and handing back closes.
    if action == "live_on":
        if relay is None:
            raise LiveError("live_off", "This live view has closed. Open it again from its pane.", 409)
        relay.viewer = str(body.get("viewer") or "")[:64]
        return relay.status()
    if action == "live_off":
        action = "close"
    if action == "status":
        return relay.status() if relay else {"key": key, "closed": True}
    if relay is None:
        raise LiveError("live_off", "Take control first.", 409)
    if action == "input":
        events = body.get("events") if isinstance(body.get("events"), list) else []
        if isinstance(body.get("pad"), dict):
            events = [{"pad": body["pad"]}]
        sent = 0
        for raw in events[:64]:
            event = clean_event(raw)
            if event is not None:
                relay.send(event)
                sent += 1
        if not events:
            relay.watching(0)  # a keepalive: the owner is still here
        note, relay.note = relay.note, ""
        return {"ok": True, "sent": sent, "note": note, "title": relay.title}
    if action == "close":
        viewer = str(body.get("viewer") or "")
        if viewer and relay.viewer not in ("", viewer):
            return relay.status()
        if viewer:
            # A view handing back: close unless another view takes control within the grace (a reopened view, or a
            # remount, must not find the source gone).
            relay.viewer = ""
            threading.Timer(HANDBACK_GRACE_S, _close_if_unclaimed, args=(key, relay)).start()
            return {"key": key, "closed": True}
        close(key)
        return {"key": key, "closed": True}
    raise LiveError("invalid_request", "action is status, input or close.", 400)


def _close_if_unclaimed(key: str, relay: Relay) -> None:
    if not relay.viewer and get(key) is relay:
        close(key)


def offer(root: Path, relay: Relay, *, note: str = "", by: str = "", command: str = "connected_live_command") -> dict:
    """An agent hands the owner a live view: the source is already running, the screen shows "Take control"."""
    relay.idle_s = OFFER_WAIT_S
    relay.watching(0)
    payload = {"key": relay.key, "kind": relay.kind, "title": relay.title, "note": str(note or "")[:300],
               "by": str(by or "")[:80], "command": command, "offeredAt": time.time()}
    from .ui_command_bus import bus_for
    bus_for(Path(root)).emit("live.offer", payload)
    # When the source goes (the session ended, the window closed, the offer timed out), the card goes with it:
    # a Take control card for a window that no longer exists only confused Paul.
    previous = relay.on_close

    def withdrawn() -> None:
        if previous:
            previous()
        bus_for(Path(root)).emit("live.withdrawn", {"key": relay.key})
    relay.on_close = withdrawn
    return payload


OFFER_TOOL = ("live.offer", "Hand the person something to try live, hidden on the agent desktop: they see a 'Take control' card and play or "
              "use it inside Neyvia at up to 60 fps with their controller, keyboard or mouse; nothing opens on their screen. target is a chat "
              "id (its PLAYABLE.json build with a live channel), browser:<tabId> (your Obscura tab) or app:<sessionId>:<windowId> "
              "(your agent-desktop app window). You pause on that tab or window until they hand it back. Use it when they ask to try it, "
              "or when a build, page or app is ready for them; then end your turn and wait for their comments.",
              {"target": {"type": "string"}, "note": {"type": "string"}}, ["target"])


# Who drives a tab. A hand-back puts exactly these back.
GRANT = ("agentGranted", "siteGrant", "autoGranted", "handedOver", "pausedByOwner")


def _lend_page(service, tab_id: str) -> Callable[[], None]:
    """Pause the agent on its hidden page and open the page's live source; returns the hand-back.

    An offer never widens what agents may do: a tab the person stopped, has now, or never let an agent into is refused,
    and the hand-back restores the grant the tab had, unless the person changed anything about it meanwhile."""
    from .neyvia_browser import fail
    with service.lock:
        tab = service.tab({"tabId": tab_id})
        kept = service.kept_from_agents(tab)
        if kept:
            fail("tab_not_granted", kept)
        if tab.get("pausedByOwner") or (tab.get("ownerTask") or {}).get("status") == "needs_owner":
            fail("tab_not_granted", "The person has this page now. Wait until they let you act there again.")
        if not (tab.get("agentGranted") or tab.get("agentOpened")):
            fail("tab_not_granted", "Only a page an agent opened or was allowed to drive can be offered to the person")
        if tab.get("engine", "webview2") != "obscura" or not tab.get("live") or not service.headless:
            fail("runtime_unavailable", "Live control needs the agent's page open in its headless browser")
        before = {key: tab[key] for key in GRANT if key in tab}

        def holder() -> dict:
            return copy.deepcopy({key: tab.get(key) for key in ("grantEpoch", "engine", "stoppedByOwner", "handedToUser", "ownerTask")})
        service.request("tab.grant", {"tabId": tab_id, "enabled": False, "pause": True}, owner=True)
        lent = holder()

    def back() -> None:
        with service.lock:
            if tab not in service.state["tabs"] or holder() != lent:
                return  # closed, or the person decided about this page meanwhile
            for key in GRANT:
                tab.pop(key, None)
            tab.update(before, grantEpoch=int(tab.get("grantEpoch", 0)) + 1)
            service.save()
    try:
        service.request("live", {"tabId": tab_id}, owner=True)
    except Exception:
        back()
        raise
    return back


def _lend_window(service, session_id: str, window_id: str, *, own: bool) -> Callable[[], None]:
    """The same for an app window of the calling chat's own session (``own``: the caller checked whose it is)."""
    session = service.session({"sessionId": session_id})
    if not own:
        from .browser_site_policy import acting_agent, current_chat
        from .neyvia_cua import NATIVE_CLIENT, canonical_client
        mine = {canonical_client({"chatId": chat})["chatId"] for chat in (current_chat(), (NATIVE_CLIENT.get() or {}).get("chatId")) if chat}
        if acting_agent() and canonical_client(session.get("owner") or {}).get("chatId") not in mine:
            raise ValueError("This app belongs to another chat. Offer a window of your own computer-use session.")
    if session["status"] == "active" and session["control"] != "agent":
        raise ValueError(service.paused_hint(session))
    offered = session.get("_handovers", 0) + 1
    service.request("live", {"sessionId": session_id, "windowId": window_id}, owner=True)

    def back() -> None:
        with service.lock:
            if session.get("_handovers") == offered:  # else the person took over or gave back control themselves
                service.request("control", {"sessionId": session["id"], "mode": "agent"}, owner=True)
    return back


def _open_offered(root: Path, target: str, *, own: bool = False) -> Callable[[], None]:
    """Pause the agent on an offered browser tab or app window and open its live source; returns the hand-back."""
    try:
        if target.startswith("browser:"):
            from .neyvia_browser import service_for as browser_service
            return _lend_page(browser_service(root), target.removeprefix("browser:"))
        _, session_id, window_id = (target.split(":", 2) + ["", ""])[:3]
        from .neyvia_cua import service_for as cua_service
        return _lend_window(cua_service(root), session_id, window_id, own=own)
    except LiveError:
        raise
    except Exception as exc:  # noqa: BLE001 - the service's own refusal, in its own words
        raise LiveError("live_off", f"{target}: {exc}", 409) from exc


def _quiet(call: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    try:
        call(*args, **kwargs)
    except Exception:  # noqa: BLE001 - the tab or session may be gone by the time Paul hands back
        pass


def offer_target(root: Path, backend: Any, args: dict, *, by: str = "", own: bool = False) -> dict:
    """live.offer: open the target's live source and show the owner the offer card."""
    target = str(args.get("target") or "").strip()
    note = str(args.get("note") or "")[:300]
    if target.startswith("external:"):
        from .connected_sessions.broker import broker_for
        from .playable_build import command as playable
        return playable(broker_for(Path(root), backend), {"id": target, "action": "offer", "note": note, "by": by})
    if target.startswith("browser:") or target.startswith("app:"):
        # The agent hands its page or window over: it pauses now, the live source opens hidden, and when Paul returns
        # (or says Not now) the agent gets control back.
        resume = _open_offered(Path(root), target, own=own)
        relay = get(target)
        if relay is None:
            threading.Thread(target=_quiet, args=(resume,), daemon=True).start()
            raise LiveError("live_off", f"{target} could not open its live view.", 409)
        previous = relay.on_close

        def closed() -> None:
            if previous:
                previous()
            threading.Thread(target=_quiet, args=(resume,), daemon=True).start()  # never inside the closer's own locks
        relay.on_close = closed
        return offer(Path(root), relay, note=note, by=by)
    raise LiveError("invalid_request", "target is a chat id (external:...), browser:<tabId> or app:<sessionId>:<windowId>.", 400)
