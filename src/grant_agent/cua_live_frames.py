"""One shared live picture per watched computer-use window (the preview pane's view of an app an agent drives).

Before: every open preview ran its own loop that took a full driver observation of up to 8 windows every 0.5 s while
holding the action lock, wrote each PNG to disk and announced it over SSE; the pane then fetched the PNG in a second
request. About 2 frames a second, input queued behind captures, and a second viewer doubled the work.

Now ``LiveFrames.feed(session, window)`` keeps one ``WindowFeed`` per window, shared by every viewer:

* a capture thread bound to the window's own (hidden) desktop reads it with PrintWindow, the same route and geometry
  as the driver's own capture (whole window rect, full content unless the plain route paints identical pixels, WM_PRINT
  for classic apps that only answer that). It never takes the action lock or the driver's lock, so the agent's actions
  and the owner's input never wait behind a picture, and the agent's own observations keep their own path.
  Full-content PrintWindow waits about two display refreshes for DWM (~30 a second per thread), so while the picture
  keeps changing a second worker captures in between: about 60 pictures a second, still the driver's exact pixels.
* an unchanged picture is skipped (one byte compare); a changed one is resized like the driver's capture (at most
  1600 px), hashed (the exact-pixel digest the owner's click admission compares), JPEG-encoded on an encoder thread
  and handed to a ``live_view.Relay``, which gives every viewer the newest frame only.
* viewers read NXLF frames from GET /api/ui/cua/live (``neyvia_cua.serve_http``); nothing touches the disk.
* capture pauses when nobody watches (the relay counts viewers) and the feed stops after ``IDLE_STOP_S``.

Each frame is admitted for the owner's input (``CuaService.admit_live_frame``) under ``captureId`` ``live-<feed>-<seq>``,
so a click on what the owner sees is resolved against those exact pixels, as before.
"""

from __future__ import annotations

import collections
import ctypes as C
import hashlib
import io
import itertools
import os
import secrets
import threading
import time
from ctypes import wintypes as W

from . import live_view

FPS = 60                # capture attempts a second while watched; unchanged pictures cost one compare
MAX_SIDE = 1600         # the driver's own preview bound (cua_adaptation.snapshot)
QUALITY = 80
PAUSE_GRACE_S = 1.0     # keep capturing this long after the last viewer left (a tab switch, a remount)
IDLE_STOP_S = 30.0      # then stop the feed; the next viewer starts a new one
REPROBE_S = 10.0        # the capture route is checked again this often (an app may start drawing on the GPU)
TOUCH_S = 1.0           # an unchanged picture stays admitted for clicks: refresh its age this often
CAPTURE_WORKERS = 3     # full-content PrintWindow waits 2+ display refreshes (more under load): staggered workers reach 60 a second
ENCODERS = 2            # resize + digest + JPEG of a 1600 px picture can take longer than one 60 fps frame
BUSY_S = 1.0            # the helper worker keeps capturing this long after the picture last changed
CLIENT_ROUTE = "PrintWindow.client"  # plain PrintWindow for the client area + a full-content capture of the frame
FRAME_S = 0.5           # ...whose frame (title bar, borders) is captured again this often
INPUT_HZ = 30           # while the owner's click is resolved: plain PrintWindow repaints on the app's own UI thread,
INPUT_HOLD_S = 1.5      # ...the thread that answers UI Automation and takes the click, so capture eases off this long
BUSY_HZ = 90            # a fast route samples a changing window this often, so a 60 Hz app loses no picture to aliasing
CARET_SLACK = 64        # client pixels plain PrintWindow may miss next to full content (the text caret) on that route
CHECK_S = 0.5           # session and grant checks while capturing
UNCHANGED_S = 3.0       # an input whose result has not shown after this long is counted as changing nothing visible
IDLE_FPS = 15           # watched with no input (Paul's or the agent's) for IDLE_INPUT_S: an animating window is sampled
IDLE_INPUT_S = 3.0      # ...this often, without helpers; the next input wakes full rate at once (L9c: ~0.8 core less)
_SEQ = itertools.count(1)  # one sequence for every feed: a frame named by its seq is never another feed's


class _BITMAPINFOHEADER(C.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


_API = None


# One window capture at a time in this process (PrintWindow / WM_PRINT): the live frames' workers, Take control
# live's relay and cua_fast's capture all grabbed one Excel window at once while the agent typed, and the backend
# died twice with heap corruption (0xc0000374, 12 Dec takes 6 and 8) with only those threads in native code.
GRAB_LOCK = threading.RLock()


def _api():
    """Private ctypes instances: argtypes set here never clash with cua_fast's, cua_desktop's or live_app's."""
    global _API
    if _API is None:
        u, g = C.WinDLL("user32", use_last_error=True), C.WinDLL("gdi32", use_last_error=True)
        for lib, name, args, result in (
            (u, "IsWindow", [W.HWND], W.BOOL), (u, "IsIconic", [W.HWND], W.BOOL),
            (u, "GetWindowRect", [W.HWND, C.POINTER(W.RECT)], W.BOOL),
            (u, "GetClientRect", [W.HWND, C.POINTER(W.RECT)], W.BOOL),
            (u, "ClientToScreen", [W.HWND, C.POINTER(W.POINT)], W.BOOL),
            (u, "GetWindowThreadProcessId", [W.HWND, C.POINTER(W.DWORD)], W.DWORD),
            (u, "PrintWindow", [W.HWND, W.HDC, W.UINT], W.BOOL),
            (u, "SendMessageTimeoutW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t)], W.LPARAM),
            (g, "CreateCompatibleDC", [W.HDC], W.HDC), (g, "DeleteDC", [W.HDC], W.BOOL),
            (g, "CreateDIBSection", [W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD], W.HBITMAP),
            (g, "SelectObject", [W.HDC, W.HANDLE], W.HANDLE), (g, "DeleteObject", [W.HANDLE], W.BOOL),
            (g, "GdiFlush", [], W.BOOL),
            (u, "SetThreadDpiAwarenessContext", [C.c_void_p], C.c_void_p),
        ):
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
        _API = (u, g)
    return _API


def picture_digest(picture) -> str:
    """The exact-pixel identity of a preview picture: SHA-256 of its RGB pixels at preview size.

    The driver's PNG capture and a live frame of the same pixels share it, whatever their encoding."""
    if picture.mode != "RGB":
        picture = picture.convert("RGB")
    return hashlib.sha256(picture.tobytes()).hexdigest()


def to_logical(picture, width: int, height: int):
    """A window captured in real pixels, scaled to its logical size (the size the service, UI Automation frames and
    owner clicks use). PrintWindow draws the whole window in real pixels; a capture bitmap of the logical size kept
    only its top-left part on a scaled display (L9: a quarter of Word at 200 %). The driver capture uses this too, so
    both pictures keep sharing pixels."""
    if picture.size == (width, height) or width <= 0 or height <= 0:
        return picture
    from PIL import Image
    return picture.resize((width, height), Image.Resampling.BOX)


def fit(picture):
    """The one 1600 px resize of every computer-use picture: the live feed, the agent's own capture
    (cua_adaptation.snapshot) and the coordinate re-check use it, so they share coordinates and exact pixels.
    Area averaging (BOX): ~23 ms for a 1080p frame where Image.thumbnail's bicubic took ~51-84 ms of each ~115 ms
    live encode (L9c). Returns a new picture and the scale."""
    width, height = picture.size
    scale = min(1, MAX_SIDE / max(width, height))
    if scale < 1:
        from PIL import Image
        picture = picture.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.BOX)
    return picture, scale


class WindowFeed:
    """Captures one window while someone watches; every viewer reads the same relay."""

    def __init__(self, hub: "LiveFrames", session: dict, window: dict, binder):
        self.hub, self.session, self.binder = hub, session, binder
        self.service = hub.service
        self.hwnd, self.pid = int(window["windowId"]), int(window["pid"])
        self.window = {k: window.get(k) for k in ("windowId", "pid", "processStartTime", "processName", "title", "bounds")}
        self.key = (session["id"], str(self.hwnd))
        self.nonce = secrets.token_hex(4)
        title = " · ".join(p for p in (str(window.get("processName") or ""), str(window.get("title") or "")) if p)
        self.relay = live_view.Relay(f"cua:{session['id']}:{self.hwnd}", kind="cua-watch", title=title)
        self.stopped = threading.Event()
        self.unavailable = None
        self.stats = {"captured": 0, "skipped": 0, "published": 0, "dropped": 0, "method": None, "captureMs": 0.0, "encodeMs": 0.0, "errors": 0,
                      "inputToFrameMs": None, "inputsSeen": 0, "inputsUnchanged": 0}
        self._input_at = 0.0         # freshness: when the last input reached the app, until its result is published
        self._last_input = 0.0       # when any input last reached the app (full rate for IDLE_INPUT_S after it)
        self._recent: collections.deque = collections.deque(maxlen=64)  # (taken, published) of recent changed pictures
        self._raw: tuple | None = None   # (seq, w, h, bounds, payload, frame, taken): the newest changed picture
        self._raw_ready = threading.Event()
        self._lock = threading.Lock()          # captures from every worker meet here
        self._publish_lock = threading.Lock()  # encoders publish one at a time, newest only
        self._seq = 0
        self._captured_seq = 0       # the newest changed picture taken
        self._published_seq = 0      # the newest picture encoded, admitted and sent
        self._published_taken = 0.0  # monotonic time that picture's capture began
        self._latest_meta: dict | None = None
        self._latest_pixel: str | None = None
        self._last = b""             # the newest picture taken, to skip unchanged ones
        self._accepted_start = 0.0   # when the newest accepted capture started (perf_counter)
        self._touched_at = 0.0
        self._busy_until = 0.0       # the picture changed recently: the helper worker captures until then
        self._input_until = 0.0      # the owner's input is being resolved: capture at INPUT_HZ until then
        self._wake = threading.Event()  # release_input: capture at once to show the click's result
        self._checked_at = 0.0       # monotonic time of the last capture compared (changed or not)
        self._allowed_at = 0.0
        self._probed_at = 0.0
        self._generation = 0
        self._geometry: tuple | None = None  # (generation, w, h, route, bounds), set by the lead worker
        self._lead_started = 0.0     # when the lead's latest capture began (perf_counter): the helper starts after it
        self._lead_mark = 0          # counts the lead's captures; each helper waits for the next one
        self._frame: tuple | None = None  # CLIENT_ROUTE: (generation, client, full-content payload, version, strips)
        self._frame_picture: tuple | None = None  # (generation, version, RGB picture of that frame) for the encoders
        self._last_frame = 0         # the frame version the newest picture was taken with
        self._publish_after = 0.0    # perf_counter time of the next free publishing slot
        self._frame_at = 0.0
        self._lead_went = threading.Condition()
        self._watched_at = time.monotonic()
        for index in range(CAPTURE_WORKERS):
            threading.Thread(target=self._capture, args=(index,), name=f"cua-live-capture:{self.hwnd}:{index}", daemon=True).start()
        for index in range(ENCODERS):
            threading.Thread(target=self._encoder, name=f"cua-live-encode:{self.hwnd}:{index}", daemon=True).start()

    # --- state ------------------------------------------------------------------------------------------------------
    def viewers(self) -> int:
        return int(self.relay._viewers)

    def current_pixels(self, after: float, wait: float = 0.15) -> str | None:
        """The exact-pixel digest of the window as captured after ``after`` (monotonic), once it is encoded and
        admitted; None when the feed cannot say within ``wait`` (the caller then takes its own capture)."""
        deadline = time.monotonic() + wait
        while not self.stopped.is_set() and not self.unavailable:
            # Either a picture taken after ``after`` went out (a window that keeps changing never waits for the encoders
            # to catch up), or a capture after ``after`` found nothing new since the published picture.
            if self._latest_pixel and (self._published_taken > after
                                       or (self._checked_at > after and self._published_seq == self._captured_seq)):
                return self._latest_pixel
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.004)
        return None

    def hold_for_input(self, seconds: float = INPUT_HOLD_S) -> None:
        """The owner's input is being resolved and sent (neyvia_cua: ``prepare`` and ``input``). The plain routes repaint
        the window on the app's own UI thread, which also answers the observation and takes the click: capture at
        INPUT_HZ meanwhile (the full-content route is drawn by DWM and keeps its pace)."""
        self._input_until = time.monotonic() + seconds

    def release_input(self, reached: bool = True) -> None:
        """The input went out: capture at once and keep sampling fast, so its result shows as soon as it is drawn.
        A refused input (``reached=False``) never reached the app, so it is not timed as one."""
        self._input_until = 0.0
        if reached:
            self.mark_input()
        self._busy_until = max(self._busy_until, time.monotonic() + BUSY_S)
        self._wake.set()

    def mark_input(self, at: float | None = None) -> None:
        """Input (the owner's or the agent's) has just reached the app: the next changed picture taken after now is its
        result, and the time until that picture goes out is the pane's real staleness (status ``inputToFrameMs``).
        ``at`` is when the input was sent (monotonic), for a caller that learns it succeeded only afterwards."""
        if at is not None:
            # The result may already be out: the first picture taken after ``at`` that went out is its result.
            shown = next((published for taken, published in list(self._recent) if taken >= at), None)
            if shown is not None:
                self.stats["inputToFrameMs"] = round((shown - at) * 1000, 1)
                self.stats["inputsSeen"] += 1
                self._input_at = 0.0
                return
            if time.monotonic() - at > UNCHANGED_S:
                # Nothing visible changed while the action ran: a later change would be unrelated, not its result.
                self.stats["inputsUnchanged"] += 1
                self._input_at = 0.0
                return
        self._input_at = time.monotonic() if at is None else at
        self._last_input = max(self._last_input, self._input_at)
        self._busy_until = max(self._busy_until, self._input_at + BUSY_S)

    def latest_picture(self, after: float, wait: float = 0.25):
        """The newest published picture taken after ``after`` (monotonic) as (jpeg, scale, exact-pixel digest), waiting
        up to ``wait`` for one; None when there is none. An agent read of a watched window uses it instead of its own
        PrintWindow + PNG encode (L9c): the same pixels, already encoded and admitted."""
        deadline = time.monotonic() + wait
        while not self.stopped.is_set() and not self.unavailable:
            jpeg, meta, pixel = getattr(self, "_latest_jpeg", None), self._latest_meta, self._latest_pixel
            if jpeg and meta and pixel and self._published_taken > after:
                return jpeg, meta.get("scale", 1), pixel
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.005)
        return None

    def latest(self) -> dict | None:
        return dict(self._latest_meta) if self._latest_meta else None

    def status(self) -> dict:
        """Freshness in numbers: ``frameAgeMs`` is how long ago the window was last captured and compared (an unchanged
        window keeps this low: the picture shown is the window as it is now); ``inputToFrameMs`` is the last measured
        input-to-published-picture time; ``route`` names the capture route."""
        now = time.monotonic()
        if self._input_at and now - self._input_at > UNCHANGED_S:
            self._input_at = 0.0  # the input changed nothing visible (or not yet): not a staleness sample
            self.stats["inputsUnchanged"] += 1
        return {"sessionId": self.session["id"], "windowId": self.hwnd, "viewers": self.viewers(), "fps": self.relay.status().get("fps", 0),
                "unavailable": self.unavailable, "route": self.stats.get("method"),
                "frameAgeMs": round((now - self._checked_at) * 1000) if self._checked_at else None,
                "publishedAgeMs": round((now - self._published_taken) * 1000) if self._published_taken else None,
                "watched": not self.stopped.is_set() and self.viewers() > 0, **self.stats}

    def stop(self, reason: str = "") -> None:
        if not self.stopped.is_set():
            self.stopped.set()
            self._raw_ready.set()
            self.relay.close(reason)
            self.hub._forget(self)

    def _set_unavailable(self, reason: str | None, detail: str = "") -> None:
        if reason == self.unavailable:
            return
        self.unavailable = reason
        # The pane learns it over its event stream, as it did from the old capture loop.
        meta = {"seq": self.service.sequence + 1, "windowId": self.hwnd, "captureId": None, "width": 0, "height": 0,
                "scale": 1, "at": _now(), "unavailable": reason, "live": True, **({"reason": detail[:250]} if detail else {})}
        if reason is None and self._latest_meta:
            meta = {**self._latest_meta, "seq": self.service.sequence + 1}
        self.service.event("frame", self.session, meta)

    # --- capture ----------------------------------------------------------------------------------------------------
    def _grab(self, dc, method: str) -> bool:
        u, g = _api()
        with GRAB_LOCK:
            if method == "WM_PRINT":
                out = C.c_size_t()
                # PRF_NONCLIENT | PRF_CLIENT | PRF_ERASEBKGND | PRF_CHILDREN, as cua_fast's capture
                ok = u.SendMessageTimeoutW(self.hwnd, 0x317, dc, 0x1E, 0x22, 100, C.byref(out))
            else:
                ok = u.PrintWindow(self.hwnd, dc, 2 if method == "PrintWindow.full-content" else 0)
            g.GdiFlush()
        return bool(ok)

    def _probe(self, dc, bits, w: int, h: int, client) -> tuple[str | None, bytes | None]:
        """The driver's routes (full content, plain, WM_PRINT): the route to capture with, and the full-content picture.

        Plain PrintWindow takes a few ms where full content waits for DWM. It is used alone when it paints exactly the
        same pixels; when only the window frame differs (DWM draws title bar and borders) and the client area matches
        apart from what moved between two plain captures (and the caret), CLIENT_ROUTE takes the client area from plain
        captures and the frame from a full-content one. A window drawing on the GPU fails that check: full content."""
        size = w * h * 4

        def shot(method):
            C.memset(bits, 0, size)
            if not self._grab(dc, method):
                return None
            payload = C.string_at(bits, size)
            return None if _blank(payload) else payload

        before, full, after = shot("PrintWindow"), shot("PrintWindow.full-content"), shot("PrintWindow")
        if full is not None:
            if any(plain is not None and _same_pixels(full, plain) for plain in (before, after)):
                return "PrintWindow", full
            if before is not None and after is not None and client and _client_matches(before, full, after, w, h, client):
                return CLIENT_ROUTE, full
            return "PrintWindow.full-content", full
        if before is not None or after is not None:
            return "PrintWindow", None
        return ("WM_PRINT" if shot("WM_PRINT") is not None else None), None

    def _capture(self, index: int = 0) -> None:
        """One capture worker. Worker 0 leads: it paces at FPS, checks the session, the window and its size, and picks
        the capture route. A full-content capture waits about two display refreshes for DWM, so one worker tops out
        near 30 a second; while the picture keeps changing, the helper captures in between (with its own bitmap), and
        the pictures go out in the order they were taken (``_accept``)."""
        u, g = _api()
        lead = index == 0
        dc = bitmap = previous = None
        bits = C.c_void_p()
        size = None
        next_at = time.perf_counter()
        mark = 0
        bound = False
        try:
            self.binder.bind_thread()  # the window's own desktop, never the owner's
            # Real pixels for GetWindowRect and PrintWindow alike; the host's own context names the logical bounds.
            logical_context = u.SetThreadDpiAwarenessContext(C.c_void_p(-4))
            if lead:
                self._logical_context = logical_context
            bound = True
            dc = g.CreateCompatibleDC(None)
            if not dc:
                raise OSError("No memory DC for the live picture")
            while not self.stopped.is_set() and not self.relay.closed:
                now = time.monotonic()
                if lead:
                    if self.viewers() > 0:
                        self._watched_at = now
                    elif now - self._watched_at > IDLE_STOP_S:
                        self.stop()
                        break
                if now - self._watched_at > PAUSE_GRACE_S:
                    time.sleep(0.1)  # nobody watches: no capture at all
                    next_at = time.perf_counter()
                    continue
                geometry = self._geometry
                slow = bool(geometry) and geometry[3] == "PrintWindow.full-content"
                frame_duty = not lead and index == 1 and bool(geometry) and geometry[3] == CLIENT_ROUTE
                if frame_duty:
                    # CLIENT_ROUTE: this helper keeps the window frame current with a full-content capture.
                    if now - self._frame_at < FRAME_S:
                        time.sleep(0.02)
                        continue
                elif not lead and not (slow and now < self._busy_until and now - self._last_input <= IDLE_INPUT_S):
                    # Helpers only overlap the slow full-content route, and only while the picture changes.
                    time.sleep(0.02)
                    next_at = time.perf_counter() + 0.5 / FPS * CAPTURE_WORKERS
                    continue
                if lead:
                    # With helpers running (a slow route, a changing picture) the lead takes every CAPTURE_WORKERS-th
                    # refresh; alone it captures as often as the route allows, so a change is seen at once.
                    busy = now < self._busy_until
                    interval = (CAPTURE_WORKERS / FPS if slow and busy else 1 / INPUT_HZ if not slow and now < self._input_until
                                else 1 / BUSY_HZ if busy and not slow else 1 / FPS)
                    if now - self._last_input > IDLE_INPUT_S:
                        interval = max(interval, 1 / IDLE_FPS)  # nobody is acting: a watching pace, not a reacting one
                    wait = next_at - time.perf_counter()
                    if wait > 0 and self._wake.wait(wait):
                        next_at = time.perf_counter()  # the owner's input went out: look for its result now
                    self._wake.clear()
                    next_at = max(next_at + interval, time.perf_counter() - interval)
                elif not frame_duty:
                    # DWM hands a full-content capture its picture at a later display refresh: started `index` frames
                    # after the lead's, each helper's capture gets a refresh in between instead of the same one.
                    with self._lead_went:
                        if self._lead_mark == mark and not self._lead_went.wait(0.1):
                            continue
                        mark, began = self._lead_mark, self._lead_started
                    wait = began + index / FPS - time.perf_counter()
                    if wait > 0:
                        time.sleep(wait)
                if lead:
                    geometry = self._lead_checks(dc, bits, now)
                    if geometry is False:
                        break
                    if geometry is None:
                        continue
                if self._raw is not None and not frame_duty:
                    # Every encoder is busy and a newer picture already waits: a capture now would only replace it.
                    # Wait until an encoder takes it. L9b: a 1080p game captured 11,963 pictures for 4,161 published
                    # (three full-content workers ahead of two ~100 ms encoders), each a full PrintWindow and 8 MB copy.
                    end = time.monotonic() + 0.1
                    while self._raw is not None and time.monotonic() < end and not self.stopped.is_set():
                        time.sleep(0.004)
                    if self._raw is not None:
                        self.stats["waited"] = self.stats.get("waited", 0) + 1
                        continue
                generation, w, h, method, bounds, client = geometry
                if size != (generation, w, h):
                    if bitmap:
                        g.SelectObject(dc, previous)
                        g.DeleteObject(bitmap)
                        bitmap = None
                    header = _BITMAPINFOHEADER(C.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
                    info = (C.c_byte * (C.sizeof(header) + 16))()
                    C.memmove(info, C.byref(header), C.sizeof(header))
                    bitmap = g.CreateDIBSection(dc, info, 0, C.byref(bits), None, 0)
                    if not bitmap or not bits.value:
                        raise OSError("No DIB section for the live picture")
                    previous = g.SelectObject(dc, bitmap)
                    size = (generation, w, h)
                if lead and (method is None or now - self._probed_at > REPROBE_S):
                    method, full = self._probe(dc, bits, w, h, client)
                    self._probed_at = now
                    self.stats["method"] = method
                    if method is None:
                        self._set_unavailable("capture_unavailable", "The window paints nothing that can be captured yet.")
                        time.sleep(0.25)
                        continue
                    if method == CLIENT_ROUTE:
                        self._set_frame(generation, w, h, client, full, now)
                    self._geometry = (generation, w, h, method, bounds, client)
                if method is None:
                    continue
                frame = self._frame if method == CLIENT_ROUTE else None
                if frame is not None and (frame[0], frame[1]) != (generation, client):
                    frame = None
                grab = method
                if method == CLIENT_ROUTE:
                    grab = "PrintWindow.full-content" if frame_duty or frame is None else "PrintWindow"
                started, taken = time.perf_counter(), time.monotonic()
                if lead and slow:
                    with self._lead_went:
                        self._lead_started, self._lead_mark = started, self._lead_mark + 1
                        self._lead_went.notify_all()
                if not self._grab(dc, grab):
                    self.stats["errors"] += 1
                    continue
                payload = C.string_at(bits, w * h * 4)
                if grab == "PrintWindow.full-content" and method == CLIENT_ROUTE:
                    self._set_frame(generation, w, h, client, payload, now)
                    if frame_duty:
                        continue
                    frame = None  # the lead's own full-content picture is the whole window already
                if lead:
                    self.stats["captureMs"] = round((time.perf_counter() - started) * 1000, 2)
                self._accept(started, taken, generation, w, h, bounds, payload, frame)
        except Exception as exc:  # the stream says why instead of freezing
            self.stats["errors"] += 1
            self.stop(f"The live picture stopped: {exc}")
        finally:
            if bitmap:
                g.SelectObject(dc, previous)
                g.DeleteObject(bitmap)
            if dc:
                g.DeleteDC(dc)
            if bound:
                try:
                    self.binder.restore_thread()
                except Exception:
                    pass

    def _lead_checks(self, dc, bits, now: float):
        """The lead worker's checks before each capture. Returns the geometry to capture with (generation, w, h, route,
        bounds; route None until probed), None to skip this turn, or False when the feed stopped."""
        u, _ = _api()
        if now - self._allowed_at > CHECK_S:
            self._allowed_at = now
            reason = self._still_allowed()
            if reason:
                self._set_unavailable(reason)
                self.stop(_REASONS.get(reason, reason))
                return False
        if not u.IsWindow(self.hwnd):
            self._set_unavailable("closed")
            self.stop("The app window closed.")
            return False
        if u.IsIconic(self.hwnd):
            self._set_unavailable("minimized")
            time.sleep(0.2)
            return None
        r = W.RECT()
        if not u.GetWindowRect(self.hwnd, C.byref(r)):
            self._set_unavailable("closed")
            self.stop("The app window closed.")
            return False
        w, h = r.right - r.left, r.bottom - r.top
        if not (0 < w <= 16384 and 0 < h <= 16384 and w * h <= 40_000_000):
            time.sleep(0.1)
            return None
        bounds = {"x": r.left, "y": r.top, "width": w, "height": h}
        logical_context = getattr(self, "_logical_context", None)
        if logical_context:
            # The window as the service knows it (its logical rectangle): owner clicks compare these bounds.
            lr = W.RECT()
            u.SetThreadDpiAwarenessContext(C.c_void_p(logical_context))
            try:
                if u.GetWindowRect(self.hwnd, C.byref(lr)) and lr.right > lr.left and lr.bottom > lr.top:
                    bounds = {"x": lr.left, "y": lr.top, "width": lr.right - lr.left, "height": lr.bottom - lr.top}
            finally:
                u.SetThreadDpiAwarenessContext(C.c_void_p(-4))
        client = self._client_rect(r, w, h)
        geometry = self._geometry
        if geometry is None or (geometry[1], geometry[2]) != (w, h):
            # A new size: every worker makes a new bitmap and the lead probes the route again with it.
            with self._lock:
                self._generation += 1
                self._last = b""
                geometry = self._geometry = (self._generation, w, h, None, bounds, client)
        elif geometry[4] != bounds or geometry[5] != client:
            geometry = self._geometry = (*geometry[:4], bounds, client)
        return geometry

    def _client_rect(self, r, w: int, h: int):
        """The client area inside the window picture (left, top, right, bottom), or None when it can't be read."""
        u, _ = _api()
        rect, origin = W.RECT(), W.POINT(0, 0)
        if not u.GetClientRect(self.hwnd, C.byref(rect)) or not u.ClientToScreen(self.hwnd, C.byref(origin)):
            return None
        left, top = origin.x - r.left, origin.y - r.top
        box = (max(0, left), max(0, top), min(w, left + rect.right), min(h, top + rect.bottom))
        return box if box[2] - box[0] >= 16 and box[3] - box[1] >= 16 else None

    def _set_frame(self, generation: int, w: int, h: int, client, payload: bytes, now: float) -> None:
        """CLIENT_ROUTE: a new full-content capture for the window frame. A frame that looks different (a new title, the
        window turned active) gets a new version, so the next picture is sent even if the client area stayed still."""
        strips = _strips(payload, w, h, client)
        with self._lock:
            old = self._frame
            same = old is not None and (old[0], old[1], old[4]) == (generation, client, strips)
            version = old[3] if same else (old[3] + 1 if old else 1)
            self._frame, self._frame_at = (generation, client, payload, version, strips), now

    def _accept(self, started: float, taken: float, generation: int, w: int, h: int, bounds: dict, payload: bytes,
                frame: tuple | None = None) -> None:
        """A capture from any worker. One taken before a capture already accepted is dropped; an unchanged one only keeps
        the admitted frame's age fresh; a changed one becomes the encoders' newest picture. On CLIENT_ROUTE ``payload``
        is the plain capture and ``frame`` the full-content frame it goes with (composed by the encoder)."""
        now = time.monotonic()
        touch = False
        version = frame[3] if frame else 0
        with self._lock:
            if started < self._accepted_start or generation != self._generation:
                return
            self._accepted_start = started
            self.stats["captured"] += 1
            self._checked_at = taken  # current_pixels: the window as it was when this capture began
            if payload == self._last and version == self._last_frame:
                self.stats["skipped"] += 1
                if self._latest_meta and now - self._touched_at > TOUCH_S:
                    self._touched_at = touch = now
            else:
                self._last, self._last_frame, self._touched_at, self._busy_until = payload, version, now, now + BUSY_S
                self._seq = self._captured_seq = next(_SEQ) & 0xFFFFFFFF or 1
                self._raw = (self._seq, w, h, bounds, payload, frame, taken)
                self._raw_ready.set()
        if touch:
            self.service.touch_live_frame(self.key, self._latest_meta["captureId"])

    def _still_allowed(self) -> str | None:
        s = self.session
        if s.get("status") != "active":
            return "ended"
        identity = {"windowId": str(self.hwnd), "pid": self.pid, "processName": self.window.get("processName"),
                    "exe": None, "processStartTime": self.window.get("processStartTime")}
        pins = s.get("_windowPins")
        if pins is not None and int(self.hwnd) not in pins:
            return "not_allowed"
        if not any(_app(a["app"]) == _app(identity["processName"]) for a in s.get("allow", [])):
            return "not_allowed"
        u, _ = _api()
        pid = W.DWORD()
        u.GetWindowThreadProcessId(self.hwnd, C.byref(pid))
        if int(pid.value) != self.pid:
            return "closed"  # the HWND now belongs to another process
        return None

    # --- encode -----------------------------------------------------------------------------------------------------
    def _encoder(self) -> None:
        from PIL import Image
        while not self.stopped.is_set():
            if not self._raw_ready.wait(0.5):
                continue
            with self._lock:
                raw, self._raw = self._raw, None
                self._raw_ready.clear()
                if raw is not None:
                    # At most FPS pictures a second go out (a display shows no more); each encoder takes the next slot.
                    now = time.perf_counter()
                    slot = max(self._publish_after, now)
                    self._publish_after = slot + 0.95 / FPS
            if raw is None:
                continue
            if slot > now:
                time.sleep(slot - now)
                with self._lock:
                    if self._raw is not None:  # a newer picture came meanwhile: it goes in this slot instead
                        raw, self._raw = self._raw, None
                        self._raw_ready.clear()
            seq, w, h, bounds, payload, frame, taken = raw
            started = time.perf_counter()
            try:
                # BGRX -> RGB exactly as cua_fast reads the driver's capture, then the driver's resize.
                picture = Image.frombuffer("RGB", (w, h), payload, "raw", "BGRX", 0, 1)
                if frame is not None:
                    # CLIENT_ROUTE: the window frame (title bar, borders) from its full-content capture.
                    generation, client, full, version, _ = frame
                    cached = self._frame_picture
                    if cached is None or cached[:2] != (generation, version):
                        cached = self._frame_picture = (generation, version, Image.frombuffer("RGB", (w, h), full, "raw", "BGRX", 0, 1))
                    for box in _frame_boxes(w, h, client):
                        picture.paste(cached[2].crop(box), box[:2])
                picture = to_logical(picture, int(bounds["width"]), int(bounds["height"]))
                picture, scale = fit(picture)
                digest = picture_digest(picture)
                out = io.BytesIO()
                picture.save(out, "JPEG", quality=QUALITY, subsampling=2)
                jpeg = out.getvalue()
            except Exception as exc:  # one broken frame must not end the stream
                self.stats["errors"] += 1
                self.relay.error = f"A frame could not be encoded: {exc}"
                continue
            meta = {"seq": seq, "windowId": self.hwnd, "captureId": f"live-{self.nonce}-{seq}", "width": picture.width,
                    "height": picture.height, "scale": scale, "at": _now(), "unavailable": None, "live": True}
            window = {**self.window, "bounds": bounds}
            with self._publish_lock:
                # Two encoders: a picture finished after a newer one went out is dropped, never shown late.
                if self._published_seq and not _newer(seq, self._published_seq):
                    self.stats["dropped"] += 1
                    continue
                self.service.admit_live_frame(self.session, window, meta, hashlib.sha256(jpeg).hexdigest(), digest)
                self._latest_meta, self._latest_pixel = meta, digest
                self._latest_jpeg = jpeg
                self._published_seq, self._published_taken = seq, taken
                self._recent.append((taken, time.monotonic()))
                if self._input_at and taken >= self._input_at:
                    self.stats["inputToFrameMs"] = round((time.monotonic() - self._input_at) * 1000, 1)
                    self.stats["inputsSeen"] += 1
                    self._input_at = 0.0
                if self.unavailable:
                    self._set_unavailable(None)
                self.relay.publish(seq, picture.width, picture.height, live_view.JPEG, jpeg, int(time.monotonic() * 1000) & 0xFFFFFFFF)
            self.stats["published"] += 1
            self.stats["encodeMs"] = round((time.perf_counter() - started) * 1000, 2)


class LiveFrames:
    """The service's feeds: at most one per (session, window), whatever the number of viewers."""

    def __init__(self, service):
        self.service = service
        self.lock = threading.Lock()
        self.feeds: dict[tuple[str, str], WindowFeed] = {}

    def feed(self, session: dict, window: dict) -> WindowFeed:
        if os.name != "nt":
            raise RuntimeError("The live preview needs Windows")
        key = (session["id"], str(int(window["windowId"])))
        with self.lock:
            feed = self.feeds.get(key)
            if feed is not None and not feed.stopped.is_set() and feed.pid == int(window["pid"]):
                return feed
            if feed is not None:
                feed.stop()
            feed = WindowFeed(self, session, window, self._binder(int(window["windowId"])))
            self.feeds[key] = feed
            return feed

    def _binder(self, hwnd: int):
        desktop = self.service.native.isolation()
        parked = getattr(desktop, "parked", None)
        binder = parked if parked is not None and parked.owns(hwnd) else desktop
        if binder is desktop and not desktop.owns(hwnd):
            raise ValueError("isolated_desktop_required: the window is not on the agent desktop")
        return binder

    def get(self, session_id: str, window_id) -> WindowFeed | None:
        feed = self.feeds.get((str(session_id), str(int(window_id))))
        return feed if feed is not None and not feed.stopped.is_set() else None

    def stop_session(self, session_id: str) -> None:
        for key, feed in list(self.feeds.items()):
            if key[0] == session_id:
                feed.stop("The computer-use session ended.")

    def status(self) -> list[dict]:
        return [feed.status() for feed in list(self.feeds.values())]

    def close(self) -> None:
        for feed in list(self.feeds.values()):
            feed.stop()

    def _forget(self, feed: WindowFeed) -> None:
        with self.lock:
            if self.feeds.get(feed.key) is feed:
                self.feeds.pop(feed.key, None)


_REASONS = {"ended": "The computer-use session ended.", "not_allowed": "The app is no longer on the allowed list.",
            "closed": "The app window closed."}


def _app(value) -> str:
    # The session's own name rule, so a grant for "Microsoft Excel" keeps EXCEL's live frame (11 Dec: the preview
    # said "EXCEL isn't on the allowed list" right under the allowed app "excel").
    from .neyvia_cua import app_name
    return app_name(value)


def _blank(payload: bytes) -> bool:
    """Every pixel the same colour (an unpainted window). Checks a sample first so a real picture costs ~nothing."""
    first = payload[:3]
    step = max(4, (len(payload) // 4 // 4096) * 4)
    if any(payload[i:i + 3] != first for i in range(0, len(payload), step)):
        return False
    from PIL import Image
    picture = Image.frombuffer("RGB", (len(payload) // 4, 1), payload, "raw", "BGRX", 0, 1)
    return all(low == high for low, high in picture.getextrema())


def _same_pixels(a: bytes, b: bytes) -> bool:
    """Same colours, ignoring the unused fourth byte PrintWindow may fill differently."""
    if len(a) != len(b):
        return False
    if a == b:
        return True
    from PIL import Image
    n = len(a) // 4
    return (Image.frombuffer("RGB", (n, 1), a, "raw", "BGRX", 0, 1).tobytes()
            == Image.frombuffer("RGB", (n, 1), b, "raw", "BGRX", 0, 1).tobytes())


def _client_matches(before: bytes, full: bytes, after: bytes, w: int, h: int, client) -> bool:
    """Plain and full-content captures agree in the client area, apart from pixels that moved between the two plain
    captures (taken just before and after the full-content one) and a caret's worth of slack."""
    from PIL import Image, ImageChops

    def area(payload):
        return Image.frombuffer("RGB", (w, h), payload, "raw", "BGRX", 0, 1).crop(client)

    def changed(a, b):
        return ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v else 0)

    first, last = area(before), area(after)
    still = ImageChops.subtract(changed(first, area(full)), changed(first, last))
    return still.histogram()[255] <= CARET_SLACK


def _frame_boxes(w: int, h: int, client):
    """The window frame around the client area as boxes (left, top, right, bottom): top, bottom, left and right."""
    left, top, right, bottom = client
    boxes = ((0, 0, w, top), (0, bottom, w, h), (0, top, left, bottom), (right, top, w, bottom))
    return [box for box in boxes if box[2] > box[0] and box[3] > box[1]]


def _strips(payload: bytes, w: int, h: int, client) -> bytes:
    """The frame's pixels (outside the client area), to tell whether a new full-content capture changed the frame."""
    left, top, right, bottom = client
    stride = w * 4
    rows = [payload[:top * stride], payload[bottom * stride:]]
    for row in range(top * stride, bottom * stride, stride):
        rows.append(payload[row:row + left * 4])
        rows.append(payload[row + right * 4:row + stride])
    return b"".join(rows)


def _newer(seq: int, other: int) -> bool:
    """``seq`` was taken after ``other`` (frame numbers wrap at 32 bits)."""
    return seq != other and ((seq - other) & 0xFFFFFFFF) < 0x80000000


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
