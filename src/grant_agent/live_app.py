"""Live view of an app window on the hidden agent desktop: its own picture up to 60 a second, the owner's input back.

``open_live(service, session_id, window_id)`` registers a ``live_view.Relay`` under ``app:<sessionId>:<windowId>``.
Two threads serve it, both bound to the desktop the window lives on (like cua_fast's capture lane), never the owner's:

* capture: PrintWindow (full content, then plain, then WM_PRINT; the first that is not blank is kept) into one top-down
  32-bit DIB section, read straight from its memory, scaled to at most 1280 px wide, published as BGRA. An unchanged
  picture is skipped but republished every 500 ms.
* input: the owner's pointer, wheel, keys and text (live_view.clean_event shapes) become posted window messages on the
  child under the pointer or the focused control. Nothing calls SetForegroundWindow, SendInput or SetCursorPos, so the
  owner's foreground, cursor and keyboard stay his. Modifier and button state is mirrored into the target thread's key
  state (AttachThreadInput + SetKeyboardState on that hidden desktop) so Ctrl+S or a drag reads as held.

Closing the relay (Return, idle, window gone) stops both threads and releases anything still held.
"""

from __future__ import annotations

import ctypes as C
import os
import queue
import threading
import re
import time
from ctypes import wintypes as W

from . import live_view

FPS = 60
MAX_WIDTH = 1280
MAX_HEIGHT = 1600
REPUBLISH_S = 0.5   # an unchanged picture still goes out this often
REPROBE_S = 10.0    # the capture route is checked again this often (an app may start drawing on the GPU)
RELEASE_S = 0.6     # nobody steering or watching for this long: release held keys and buttons
WHEEL_DELTA = 120
WHEEL_PIXELS = 100  # a browser wheel notch is ~100 px of deltaY

WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x200, 0x20A, 0x20E
DOWN = {0: 0x201, 1: 0x207, 2: 0x204, 3: 0x20B, 4: 0x20B}
UP = {0: 0x202, 1: 0x208, 2: 0x205, 3: 0x20C, 4: 0x20C}
DBLCLK = {0: 0x203, 1: 0x209, 2: 0x206, 3: 0x20D, 4: 0x20D}
MK_BUTTON = {0: 0x1, 1: 0x10, 2: 0x2, 3: 0x20, 4: 0x40}       # DOM button -> MK_ flag
DOM_BIT = {0: 1, 1: 4, 2: 2, 3: 8, 4: 16}                      # DOM button -> its bit in `buttons`
VK_BUTTON = {0: 0x01, 1: 0x04, 2: 0x02, 3: 0x05, 4: 0x06}
WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_SYSCHAR = 0x100, 0x101, 0x102, 0x104, 0x105, 0x106

# DOM `code` (a physical key) -> set-1 scan code; 0xE000 marks the extended (E0) keys.
SCAN = {"Escape": 0x01, "Minus": 0x0C, "Equal": 0x0D, "Backspace": 0x0E, "Tab": 0x0F, "BracketLeft": 0x1A,
        "BracketRight": 0x1B, "Enter": 0x1C, "ControlLeft": 0x1D, "Semicolon": 0x27, "Quote": 0x28, "Backquote": 0x29,
        "ShiftLeft": 0x2A, "Backslash": 0x2B, "Comma": 0x33, "Period": 0x34, "Slash": 0x35, "ShiftRight": 0x36,
        "NumpadMultiply": 0x37, "AltLeft": 0x38, "Space": 0x39, "CapsLock": 0x3A, "NumLock": 0x45, "ScrollLock": 0x46,
        "Numpad7": 0x47, "Numpad8": 0x48, "Numpad9": 0x49, "NumpadSubtract": 0x4A, "Numpad4": 0x4B, "Numpad5": 0x4C,
        "Numpad6": 0x4D, "NumpadAdd": 0x4E, "Numpad1": 0x4F, "Numpad2": 0x50, "Numpad3": 0x51, "Numpad0": 0x52,
        "NumpadDecimal": 0x53, "IntlBackslash": 0x56, "F11": 0x57, "F12": 0x58, "IntlRo": 0x73, "IntlYen": 0x7D,
        "NumpadEnter": 0xE01C, "ControlRight": 0xE01D, "NumpadDivide": 0xE035, "PrintScreen": 0xE037,
        "AltRight": 0xE038, "Pause": 0x45, "Home": 0xE047, "ArrowUp": 0xE048, "PageUp": 0xE049, "ArrowLeft": 0xE04B,
        "ArrowRight": 0xE04D, "End": 0xE04F, "ArrowDown": 0xE050, "PageDown": 0xE051, "Insert": 0xE052,
        "Delete": 0xE053, "MetaLeft": 0xE05B, "MetaRight": 0xE05C, "ContextMenu": 0xE05D}
SCAN.update({f"Digit{n}": 0x02 + (n - 1) % 10 for n in range(10)})
SCAN.update({"Key" + c: s for row, start in (("QWERTYUIOP", 0x10), ("ASDFGHJKL", 0x1E), ("ZXCVBNM", 0x2C))
             for c, s in zip(row, range(start, start + len(row)))})
SCAN.update({f"F{n}": 0x3A + n for n in range(1, 11)})
SCAN.update({f"F{n}": 0x64 + n - 13 for n in range(13, 24)})
SCAN["F24"] = 0x76
# Keys whose virtual-key code is the same on every layout; the rest (letters, digits, punctuation) come from the
# target thread's own keyboard layout, so an AZERTY app gets what the physical key means there.
FIXED_VK = {"Escape": 0x1B, "Backspace": 0x08, "Tab": 0x09, "Enter": 0x0D, "NumpadEnter": 0x0D, "Space": 0x20,
            "ShiftLeft": 0x10, "ShiftRight": 0x10, "ControlLeft": 0x11, "ControlRight": 0x11, "AltLeft": 0x12,
            "AltRight": 0x12, "MetaLeft": 0x5B, "MetaRight": 0x5C, "ContextMenu": 0x5D, "CapsLock": 0x14,
            "NumLock": 0x90, "ScrollLock": 0x91, "Pause": 0x13, "PrintScreen": 0x2C, "PageUp": 0x21, "PageDown": 0x22,
            "End": 0x23, "Home": 0x24, "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27, "ArrowDown": 0x28,
            "Insert": 0x2D, "Delete": 0x2E, "NumpadMultiply": 0x6A, "NumpadAdd": 0x6B, "NumpadSubtract": 0x6D,
            "NumpadDecimal": 0x6E, "NumpadDivide": 0x6F}
FIXED_VK.update({f"Numpad{n}": 0x60 + n for n in range(10)})
FIXED_VK.update({f"F{n}": 0x6F + n for n in range(1, 25)})
US_VK = {"Minus": 0xBD, "Equal": 0xBB, "BracketLeft": 0xDB, "BracketRight": 0xDD, "Backslash": 0xDC,
         "Semicolon": 0xBA, "Quote": 0xDE, "Backquote": 0xC0, "Comma": 0xBC, "Period": 0xBE, "Slash": 0xBF,
         "IntlBackslash": 0xE2}
US_VK.update({f"Digit{n}": 0x30 + n for n in range(10)})
US_VK.update({"Key" + chr(c): c for c in range(0x41, 0x5B)})
SIDE_VK = {"ShiftLeft": 0xA0, "ShiftRight": 0xA1, "ControlLeft": 0xA2, "ControlRight": 0xA3, "AltLeft": 0xA4, "AltRight": 0xA5}
MANAGED_VKS = frozenset({0x10, 0x11, 0x12, 0x5B, 0x5C, *SIDE_VK.values(), *VK_BUTTON.values()})


class _BITMAPINFOHEADER(C.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


class _GUITHREADINFO(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


_API = None


def _api():
    """Private ctypes instances: argtypes set here never clash with cua_fast's or cua_desktop's."""
    global _API
    if _API is None:
        u, g = C.WinDLL("user32", use_last_error=True), C.WinDLL("gdi32", use_last_error=True)
        k = C.WinDLL("kernel32", use_last_error=True)
        for lib, name, args, result in (
            (u, "IsWindow", [W.HWND], W.BOOL), (u, "IsIconic", [W.HWND], W.BOOL), (u, "IsChild", [W.HWND, W.HWND], W.BOOL),
            (u, "GetClientRect", [W.HWND, C.POINTER(W.RECT)], W.BOOL),
            (u, "ClientToScreen", [W.HWND, C.POINTER(W.POINT)], W.BOOL),
            (u, "ScreenToClient", [W.HWND, C.POINTER(W.POINT)], W.BOOL),
            (u, "ChildWindowFromPointEx", [W.HWND, W.POINT, W.UINT], W.HWND),
            (u, "PostMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
            (u, "SendMessageTimeoutW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t)], W.LPARAM),
            (u, "PrintWindow", [W.HWND, W.HDC, W.UINT], W.BOOL),
            (u, "GetWindowThreadProcessId", [W.HWND, C.POINTER(W.DWORD)], W.DWORD),
            (u, "GetGUIThreadInfo", [W.DWORD, C.POINTER(_GUITHREADINFO)], W.BOOL),
            (u, "GetKeyboardLayout", [W.DWORD], C.c_void_p),
            (u, "MapVirtualKeyExW", [W.UINT, W.UINT, C.c_void_p], W.UINT),
            (u, "VkKeyScanExW", [W.WCHAR, C.c_void_p], C.c_short),
            (u, "AttachThreadInput", [W.DWORD, W.DWORD, W.BOOL], W.BOOL),
            (u, "GetKeyboardState", [C.c_void_p], W.BOOL), (u, "SetKeyboardState", [C.c_void_p], W.BOOL),
            (u, "GetDoubleClickTime", [], W.UINT), (u, "GetSystemMetrics", [C.c_int], C.c_int),
            (u, "GetClassLongW", [W.HWND, C.c_int], W.DWORD),
            (u, "PeekMessageW", [C.c_void_p, W.HWND, W.UINT, W.UINT, W.UINT], W.BOOL),
            (g, "CreateCompatibleDC", [W.HDC], W.HDC), (g, "DeleteDC", [W.HDC], W.BOOL),
            (g, "CreateDIBSection", [W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD], W.HBITMAP),
            (g, "SelectObject", [W.HDC, W.HANDLE], W.HANDLE), (g, "DeleteObject", [W.HANDLE], W.BOOL),
            (g, "GdiFlush", [], W.BOOL), (k, "GetCurrentThreadId", [], W.DWORD),
        ):
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
        try:
            u.SetThreadDpiAwarenessContext.argtypes, u.SetThreadDpiAwarenessContext.restype = [C.c_void_p], C.c_void_p
        except AttributeError:
            pass
        _API = (u, g, k)
    return _API


def _pack(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


class AppLive:
    """Feeds one Relay from one window and steers that window with the relay's input."""

    def __init__(self, relay: live_view.Relay, desktop, hwnd: int, *, watch=None):
        if os.name != "nt":
            raise RuntimeError("Live app view needs Windows")
        self.relay, self.desktop, self.hwnd = relay, desktop, int(hwnd)
        self.watch = watch
        self.u, self.g, self.k = _api()
        pid = W.DWORD()
        self.thread_id = int(self.u.GetWindowThreadProcessId(self.hwnd, C.byref(pid)))
        self.pid = int(pid.value)
        if not self.thread_id:
            raise ValueError("window_target_not_found")
        self.events: queue.Queue = queue.Queue(maxsize=2048)
        self.stopped = threading.Event()
        self.stats = {"published": 0, "captured": 0, "skipped": 0, "method": None, "inputs": 0, "posted": 0, "errors": 0,
                      "inputToFrameMs": None, "frameAgeMs": None}
        self.input_at = 0.0   # freshness: the owner's last input reached the app at this time, until its result is published
        # input state (input thread only)
        self.held_buttons: dict[int, int] = {}   # DOM button -> target hwnd that got the press
        self.held_keys: dict[int, tuple[int, int, bool]] = {}  # vk -> (scan, ext, sys) as sent
        self.mods = {"ctrl": False, "shift": False, "alt": False, "meta": False}
        self.last_point = (0, 0)
        self.drag_target = 0
        self.click_target = 0
        self.last_down = (0.0, -1, 0, 0, 0)  # time, button, x, y, hwnd
        self.wheel = {"dx": 0.0, "dy": 0.0}
        self.sides: set[int] = set()   # left/right modifier VKs held
        self.buttons = 0                # DOM buttons mirrored into the key state
        self.applied: dict[int, bool] = {}
        self.pending = 0                # messages posted since the app last caught up
        self.attached = False
        relay.on_close = self.stop
        relay.on_input = self.on_input
        threading.Thread(target=self._capture, name=f"live-app-capture:{relay.key}", daemon=True).start()
        self.input_thread = threading.Thread(target=self._inputs, name=f"live-app-input:{relay.key}", daemon=True)
        if not watch:
            self.input_thread.start()

    # --- lifecycle ------------------------------------------------------------------------------------------------
    def on_input(self, event: dict) -> None:
        if self.watch and self.input_thread.ident is None:
            self.input_thread.start()
        try:
            self.events.put_nowait(event)
        except queue.Full:
            pointer = event.get("pointer") or {}
            if pointer.get("type") != "move":  # a lost move is harmless; a lost press or key is not
                raise live_view.LiveError("live_busy", "The app is not taking input fast enough; try again.", 503)

    def freshness(self) -> dict:
        """How current the picture is: ms since the window was last captured, and the last input-to-picture time."""
        checked = getattr(self, "checked_at", 0.0)
        return {"route": self.stats.get("method"), "frameAgeMs": round((time.monotonic() - checked) * 1000) if checked else None,
                "inputToFrameMs": self.stats.get("inputToFrameMs")}

    def stop(self) -> None:
        if not self.stopped.is_set():
            self.stopped.set()
            try:
                self.events.put_nowait(None)
            except queue.Full:
                pass

    def _bind(self) -> None:
        self.desktop.bind_thread()  # the window's own desktop: never the owner's
        try:
            self.u.SetThreadDpiAwarenessContext(C.c_void_p(-4))  # per-monitor v2: window rects in real pixels
        except (AttributeError, OSError):
            pass

    def _unbind(self) -> None:
        try:
            self.desktop.restore_thread()
        except Exception:
            pass

    # --- capture --------------------------------------------------------------------------------------------------
    def _rect(self) -> tuple[int, int, int, int]:
        """The client area in screen pixels: the picture is the app's content, without its (unusable) title bar."""
        r, origin = W.RECT(), W.POINT(0, 0)
        if not self.u.GetClientRect(self.hwnd, C.byref(r)) or not self.u.ClientToScreen(self.hwnd, C.byref(origin)):
            raise ValueError("window_target_not_found")
        return origin.x, origin.y, r.right - r.left, r.bottom - r.top

    def _grab(self, dc, method: str) -> bool:
        from .cua_live_frames import GRAB_LOCK  # one window capture at a time in the process (see there)
        with GRAB_LOCK:
            if method == "WM_PRINT":
                out = C.c_size_t()
                # PRF_CLIENT | PRF_CHILDREN | PRF_ERASEBKGND (no PRF_CHECKVISIBLE: the window is on a hidden desktop)
                ok = self.u.SendMessageTimeoutW(self.hwnd, 0x317, dc, 0x1C, 0x22, 100, C.byref(out))
            else:
                # PW_CLIENTONLY, plus PW_RENDERFULLCONTENT for the full-content route
                ok = self.u.PrintWindow(self.hwnd, dc, 3 if method == "PrintWindow.full-content" else 1)
            self.g.GdiFlush()
        return bool(ok)

    @staticmethod
    def _picture(payload: bytes, w: int, h: int):
        from PIL import Image
        return Image.frombuffer("RGBA", (w, h), payload, "raw", "BGRA", 0, 1).convert("RGB")

    @staticmethod
    def _blank(picture) -> bool:
        return all(low == high for low, high in picture.getextrema())

    def _probe(self, dc, bits, w: int, h: int) -> str | None:
        """Pick the capture route. Full content (DWM's own rendering) shows GPU-drawn apps but waits ~33 ms; a plain
        PrintWindow takes a few ms and is used whenever it paints the same picture. Classic apps that paint only
        WM_PRINT on a desktop Windows does not compose fall back to that."""
        from PIL import ImageChops
        shots = {}
        for candidate in ("PrintWindow.full-content", "PrintWindow", "WM_PRINT"):
            C.memset(bits, 0, w * h * 4)
            if self._grab(dc, candidate):
                picture = self._picture(C.string_at(bits, w * h * 4), w, h)
                if not self._blank(picture):
                    shots[candidate] = picture.reduce(max(1, w // 160))
        full, plain = shots.get("PrintWindow.full-content"), shots.get("PrintWindow")
        if plain is not None and (full is None or plain.size != full.size or
                                  sum(ImageChops.difference(full, plain).convert("L").point(lambda v: 255 if v > 32 else 0).histogram()[255:])
                                  <= 0.03 * plain.size[0] * plain.size[1]):
            return "PrintWindow"
        if full is not None:
            return "PrintWindow.full-content"
        return "WM_PRINT" if "WM_PRINT" in shots else None

    def _capture(self) -> None:
        relay, u, g = self.relay, self.u, self.g
        dc = bitmap = previous = None
        size = None
        bits = C.c_void_p()
        method = None
        probed_at = 0.0
        last = b""
        last_at = 0.0
        previous_payload = b""
        seq = 0
        interval = 1.0 / (self.watch.hz if self.watch else FPS)
        next_at = time.perf_counter()
        try:
            self._bind()
            dc = g.CreateCompatibleDC(None)
            if not dc:
                raise OSError("No memory DC for the live picture")
            while not self.stopped.is_set() and not relay.closed:
                wait = next_at - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                next_at = max(next_at + interval, time.perf_counter() - interval)
                if not u.IsWindow(self.hwnd):
                    relay.close("The app window closed.")
                    break
                if self.watch:
                    self.watch.guard()
                    pid = W.DWORD()
                    tid = self.u.GetWindowThreadProcessId(self.hwnd, C.byref(pid))
                    if tid != self.thread_id or pid.value != self.watch.pid:
                        raise ValueError("Window identity changed")
                elif not relay.wanted(0.25):
                    # Nobody watches (the agent pressing keys needs the input thread, not pictures): no capture at all.
                    # L9b: this loop copied and scaled a 1080p game at up to 60 fps for a relay with no viewer.
                    if relay.idle():
                        # Idle relays were reaped only when another relay opened: this one kept its threads for good.
                        relay.close("Nobody watched or steered this window for a while.")
                        break
                    continue
                if u.IsIconic(self.hwnd):
                    time.sleep(0.1)
                    continue
                _, _, w, h = self._rect()
                if not (0 < w <= 7680 and 0 < h <= 4320):
                    time.sleep(0.1)
                    continue
                if size != (w, h):
                    if bitmap:
                        g.SelectObject(dc, previous)
                        g.DeleteObject(bitmap)
                        bitmap = None
                    header = _BITMAPINFOHEADER(C.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
                    info = (C.c_byte * (C.sizeof(header) + 16))()  # BITMAPINFO: header + one unused RGBQUAD
                    C.memmove(info, C.byref(header), C.sizeof(header))
                    bitmap = g.CreateDIBSection(dc, info, 0, C.byref(bits), None, 0)
                    if not bitmap or not bits.value:
                        raise OSError("No DIB section for the live picture")
                    previous = g.SelectObject(dc, bitmap)
                    size, method = (w, h), None
                probe_due = method is None or time.monotonic() - probed_at > REPROBE_S
                if probe_due:
                    method, probed_at = self._probe(dc, bits, w, h), time.monotonic()
                    if method is None:
                        relay.error = "The app window paints nothing that can be captured yet."
                        time.sleep(0.25)
                        continue
                    relay.error = ""
                    self.stats["method"] = method
                started = time.monotonic()
                if (self.watch or not probe_due) and not self._grab(dc, method):
                    self.stats["errors"] += 1
                    continue
                taken = time.monotonic()
                payload = C.string_at(bits, w * h * 4)
                self.stats["captured"] += 1
                if self.watch:
                    self.watch.frame(w, h, payload, started, taken, self)
                    continue
                now = time.monotonic()
                self.checked_at = taken
                if payload == last and now - last_at < REPUBLISH_S:
                    self.stats["skipped"] += 1
                    continue
                last, last_at = payload, now
                pw, ph, out = w, h, payload
                scale = min(1.0, MAX_WIDTH / w, MAX_HEIGHT / h)
                if scale < 1.0:
                    from PIL import Image
                    pw, ph = max(1, round(w * scale)), max(1, round(h * scale))
                    picture = Image.frombuffer("RGBA", (w, h), payload, "raw", "BGRA", 0, 1)
                    out = picture.resize((pw, ph), Image.BILINEAR, reducing_gap=2.0).tobytes("raw", "BGRA")
                seq = (seq + 1) & 0xFFFFFFFF
                relay.publish(seq, pw, ph, live_view.BGRA, out, int(now * 1000) & 0xFFFFFFFF)
                self.stats["published"] += 1
                if self.input_at and payload != previous_payload and taken > self.input_at:
                    self.stats["inputToFrameMs"] = round((time.monotonic() - self.input_at) * 1000, 1)
                    self.input_at = 0.0
                previous_payload = payload
        except live_view.LiveError as exc:
            relay.close(exc.message)
        except Exception as exc:  # the stream says why instead of freezing
            relay.close(f"The live picture stopped: {exc}")
        finally:
            if bitmap:
                g.SelectObject(dc, previous)
                g.DeleteObject(bitmap)
            if dc:
                g.DeleteDC(dc)
            self._unbind()

    # --- input ----------------------------------------------------------------------------------------------------
    def _inputs(self) -> None:
        try:
            self._bind()
            msg = (C.c_byte * 64)()
            self.u.PeekMessageW(msg, None, 0, 0, 0)  # a message queue, so key state can be shared
            me = int(self.k.GetCurrentThreadId())
            self.attached = bool(self.u.AttachThreadInput(me, self.thread_id, True))
            while True:
                try:
                    event = self.events.get(timeout=0.25)
                except queue.Empty:
                    event = False
                if event is None or self.stopped.is_set():
                    break
                if event:
                    self.stats["inputs"] += 1
                    try:
                        if self.watch:
                            self.watch.deliver(event, self)
                        else:
                            self._handle(event)
                    except Exception as exc:  # one bad event must not end steering
                        self.stats["errors"] += 1
                        self.relay.note = f"An input could not reach the app: {exc}"  # the next input reply carries it
                if (self.held_buttons or self.held_keys) and time.monotonic() - getattr(self.relay, "_touched", time.monotonic()) > RELEASE_S:
                    self._release_all()
        finally:
            try:
                self._release_all()
            except Exception:
                pass
            if self.attached:
                self.u.AttachThreadInput(int(self.k.GetCurrentThreadId()), self.thread_id, False)
            self._unbind()

    def _post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        if not self.u.PostMessageW(hwnd, msg, wparam, lparam):
            raise OSError(f"PostMessage 0x{msg:X} failed ({C.get_last_error()})")
        self.stats["posted"] += 1
        self.pending += 1

    def _handle(self, event: dict) -> None:
        pointer = event.get("pointer") or {}
        if pointer.get("type") != "move":  # a press, wheel, key or text: its result is the freshness sample
            self.input_at = time.monotonic()
        if "pointer" in event:
            self._pointer(event["pointer"])
        elif "key" in event:
            self._key(event["key"])
        elif "text" in event:
            target = self._key_target()
            for unit in self._units(str(event["text"]).replace("\r\n", "\r").replace("\n", "\r")):
                self._post(target, WM_CHAR, unit, 1)

    # pointer -------------------------------------------------------------------------------------------------------
    def _screen(self, p: dict) -> tuple[int, int]:
        left, top, w, h = self._rect()
        return left + min(w - 1, int(float(p["x"]) * w)), top + min(h - 1, int(float(p["y"]) * h))

    def _hit(self, sx: int, sy: int) -> int:
        current = self.hwnd
        for _ in range(32):
            point = W.POINT(sx, sy)
            self.u.ScreenToClient(current, C.byref(point))
            child = self.u.ChildWindowFromPointEx(current, point, 0x1 | 0x2 | 0x4)  # skip invisible, disabled, transparent
            if not child or int(child) == current:
                break
            current = int(child)
        return current

    def _ours(self, hwnd) -> bool:
        return bool(hwnd) and (int(hwnd) == self.hwnd or bool(self.u.IsChild(self.hwnd, hwnd)))

    def _thread_info(self) -> _GUITHREADINFO | None:
        info = _GUITHREADINFO()
        info.cbSize = C.sizeof(info)
        return info if self.u.GetGUIThreadInfo(self.thread_id, C.byref(info)) else None

    def _pointer_target(self, sx: int, sy: int) -> int:
        info = self._thread_info()
        if info and self._ours(info.hwndCapture):
            return int(info.hwndCapture)
        if self.held_buttons and self.drag_target and self.u.IsWindow(self.drag_target):
            return self.drag_target  # the press owns the drag, as real capture would
        return self._hit(sx, sy)

    def _client(self, hwnd: int, sx: int, sy: int) -> int:
        point = W.POINT(sx, sy)
        self.u.ScreenToClient(hwnd, C.byref(point))
        return _pack(point.x, point.y)

    def _mk(self, buttons: int) -> int:
        flags = sum(MK_BUTTON[b] for b, bit in DOM_BIT.items() if buttons & bit)
        return flags | (0x4 if self.mods["shift"] else 0) | (0x8 if self.mods["ctrl"] else 0)

    def _pointer(self, p: dict) -> None:
        kind, buttons, button = p["type"], int(p.get("buttons") or 0), int(p.get("button") or 0)
        sx, sy = self._screen(p)
        self.last_point = (sx, sy)
        if kind == "wheel":
            target = self._hit(sx, sy)
            for axis, value, msg in (("dy", -int(p.get("dy") or 0), WM_MOUSEWHEEL), ("dx", int(p.get("dx") or 0), WM_MOUSEHWHEEL)):
                if not value:
                    continue
                self.wheel[axis] += value * WHEEL_DELTA / WHEEL_PIXELS
                delta = max(-32000, min(32000, int(self.wheel[axis])))
                if delta:
                    self.wheel[axis] -= delta
                    self._post(target, msg, ((delta & 0xFFFF) << 16) | self._mk(buttons), _pack(sx, sy))
            return
        # A release the view never saw (the pointer left the picture): let go of it now.
        for held in [b for b in self.held_buttons if not buttons & DOM_BIT[b] and not (kind == "up" and b == button)]:
            self._button_up(held, buttons, sx, sy)
        target = self._pointer_target(sx, sy)
        where = self._client(target, sx, sy)
        if kind == "move":
            self._post(target, WM_MOUSEMOVE, self._mk(buttons), where)
        elif kind == "down":
            if button in self.held_buttons:
                return
            self._sync_state(buttons)
            self._post(target, WM_MOUSEMOVE, self._mk(buttons & ~DOM_BIT[button]), where)  # winit/egui press where the pointer is
            xbutton = (1 if button == 3 else 2) << 16 if button in (3, 4) else 0
            msg = DOWN[button]
            last_at, last_button, lx, ly, last_hwnd = self.last_down
            near = abs(sx - lx) <= self.u.GetSystemMetrics(36) // 2 + 1 and abs(sy - ly) <= self.u.GetSystemMetrics(37) // 2 + 1
            if (button == last_button and last_hwnd == target and near and time.monotonic() - last_at <= self.u.GetDoubleClickTime() / 1000
                    and self.u.GetClassLongW(target, -26) & 0x8):  # CS_DBLCLKS: Windows would send a double-click here
                msg = DBLCLK[button]
                self.last_down = (0.0, -1, 0, 0, 0)
            else:
                self.last_down = (time.monotonic(), button, sx, sy, target)
            self._post(target, msg, self._mk(buttons) | xbutton, where)
            self.held_buttons[button] = target
            self.drag_target = target
            self.click_target = target
        elif kind == "up":
            if button in self.held_buttons:
                self._button_up(button, buttons, sx, sy, target)

    def _button_up(self, button: int, buttons: int, sx: int, sy: int, target: int = 0) -> None:
        pressed = self.held_buttons.pop(button, 0)
        target = target or self._pointer_target(sx, sy) or pressed
        self._sync_state(buttons)
        xbutton = (1 if button == 3 else 2) << 16 if button in (3, 4) else 0
        self._post(target, UP[button], self._mk(buttons) | xbutton, self._client(target, sx, sy))
        if not self.held_buttons:
            self.drag_target = 0

    # keys ----------------------------------------------------------------------------------------------------------
    def _key_target(self) -> int:
        info = self._thread_info()
        if info and self._ours(info.hwndFocus):
            return int(info.hwndFocus)
        if self.click_target and self.u.IsWindow(self.click_target):
            return self.click_target
        return self.hwnd

    def _vk(self, code: str, key: str) -> tuple[int, int, int]:
        scan = SCAN.get(code, 0)
        vk = FIXED_VK.get(code, 0)
        if not vk and scan:
            layout = self.u.GetKeyboardLayout(self.thread_id)
            vk = int(self.u.MapVirtualKeyExW(scan, 3, layout)) & 0xFF  # MAPVK_VSC_TO_VK_EX in the app's own layout
        if not vk:
            vk = US_VK.get(code, 0)
        if not vk and len(key) == 1 and key.isascii() and key.isalnum():
            vk = ord(key.upper())
        return vk, scan & 0xFF, 1 if scan & 0xE000 else 0

    @staticmethod
    def _units(text: str) -> list[int]:
        raw = text.encode("utf-16-le")
        return [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]

    def _drain(self) -> None:
        """Let the app take every message posted so far before its key state changes.

        GetMessage handles sent messages first and then returns one posted message; a message loop may also peek once
        per turn (WinForms does), so 2n + 2 WM_NULL round trips complete only after the app took the n messages posted
        before them. A Ctrl+S or a held-button drag then reads Ctrl or the button as down, and a later release cannot
        overtake it (WinForms even drops a press whose button state changed while it was being handled). An idle app
        answers a round trip in well under a millisecond; a busy one is waited for at most 250 ms."""
        if not self.pending:
            return
        out = C.c_size_t()
        deadline = time.monotonic() + 0.25
        for _ in range(2 * min(self.pending, 63) + 2):
            if time.monotonic() > deadline or not self.u.SendMessageTimeoutW(self.hwnd, 0, 0, 0, 0x2, 150, C.byref(out)):
                break  # busy or hung: go on rather than stall the owner's input
        self.pending = 0

    def _sync_state(self, buttons: int | None = None) -> None:
        """Mirror held keys, modifiers and buttons into the app thread's key state (GetKeyState reads them as down)."""
        if not self.attached:
            return
        if buttons is not None:
            self.buttons = buttons
        down = set(self.held_keys) | set(self.sides)
        for name, vk, side in (("shift", 0x10, 0xA0), ("ctrl", 0x11, 0xA2), ("alt", 0x12, 0xA4)):
            if self.mods[name]:
                down.add(vk)
                if not any(s in self.sides for s in (side, side + 1)):
                    down.add(side)
        down |= {VK_BUTTON[b] for b, bit in DOM_BIT.items() if self.buttons & bit}
        managed = down | set(self.applied) | MANAGED_VKS
        wanted = {vk: vk in down for vk in managed}
        if wanted == self.applied:
            return
        self._drain()
        state = (C.c_ubyte * 256)()
        if not self.u.GetKeyboardState(state):
            return
        for vk, is_down in wanted.items():
            state[vk] = (state[vk] & 0x01) | (0x80 if is_down else 0)  # keep the toggle bit (Caps Lock and the like)
        if self.u.SetKeyboardState(state):
            self.applied = wanted

    def _key(self, k: dict) -> None:
        """WM_KEYDOWN / WM_KEYUP (WM_SYSKEY* while Alt is held) with real scan codes. The app's own TranslateMessage
        turns them into characters in its own layout, dead keys and AltGr included, exactly as for a physical key."""
        code, down = str(k.get("code") or ""), k["type"] == "down"
        vk, scan, ext = self._vk(code, str(k.get("key") or ""))
        self.mods = {name: bool(k.get(name)) for name in ("ctrl", "shift", "alt", "meta")}
        if not vk:
            return
        side = SIDE_VK.get(code)
        target = self._key_target()
        if down:
            repeat = vk in self.held_keys
            sysmsg = (self.mods["alt"] and not self.mods["ctrl"]) or (vk == 0x79 and not self.mods["ctrl"])  # Alt or F10: menu keys
            self.held_keys[vk] = (scan, ext, sysmsg)
            if side:
                self.sides.add(side)
            self._sync_state()
            lp = 1 | (scan << 16) | (ext << 24) | (0x20000000 if self.mods["alt"] and sysmsg else 0) | (0x40000000 if repeat else 0)
            self._post(target, WM_SYSKEYDOWN if sysmsg else WM_KEYDOWN, vk, lp)
        else:
            scan_sent, ext_sent, sysmsg = self.held_keys.pop(vk, (scan, ext, self.mods["alt"] and not self.mods["ctrl"]))
            self.sides.discard(side)
            self._sync_state()
            lp = 1 | (scan_sent << 16) | (ext_sent << 24) | (0x20000000 if self.mods["alt"] else 0) | 0xC0000000
            self._post(target, WM_SYSKEYUP if sysmsg else WM_KEYUP, vk, lp)

    def _release_all(self) -> None:
        sx, sy = self.last_point
        for button in list(self.held_buttons):
            self._button_up(button, 0, sx, sy)
        target = self._key_target() if self.held_keys else 0
        self.mods = {name: False for name in self.mods}
        for vk, (scan, ext, sysmsg) in list(self.held_keys.items()):
            self.held_keys.pop(vk, None)
            self.sides.clear()
            self._sync_state(0)
            self._post(target, WM_SYSKEYUP if sysmsg else WM_KEYUP, vk, 1 | (scan << 16) | (ext << 24) | 0xC0000000)
        self.sides.clear()
        self._sync_state(0)


def start_live(key: str, desktop, hwnd: int, *, title: str = "") -> live_view.Relay:
    """A relay for ``hwnd`` fed and steered on ``desktop`` (an object with bind_thread/restore_thread)."""
    relay = live_view.Relay(key, kind="app", title=title)
    try:
        relay.source = AppLive(relay, desktop, hwnd)  # kept for status and receipts
    except Exception:
        relay.close()
        raise
    return live_view.adopt(relay)


def open_live(service, session_id: str, window_id) -> str:
    """Open (or reuse) the live view of an allowed window on the agent desktop; returns the relay key."""
    s = service.session({"sessionId": session_id})
    if s["status"] != "active":
        raise ValueError("This computer-use session is not active; start it again to take control live.")
    w = service.target(s, {"window_id": int(window_id)})
    hwnd = int(w["windowId"])
    key = f"app:{s['id']}:{hwnd}"
    if live_view.get(key) is not None:
        return key
    desktop = service.native.isolation()
    parked = getattr(desktop, "parked", None)
    binder = parked if parked is not None and parked.owns(hwnd) else desktop
    if binder is desktop and not desktop.owns(hwnd):
        raise ValueError("isolated_desktop_required: the window is not on the agent desktop")
    title = " · ".join(part for part in (str(w.get("processName") or ""), str(w.get("title") or "")) if part)
    start_live(key, binder, hwnd, title=title)
    return key


AGENT_KEYS = {"space": ("Space", " "), "enter": ("Enter", "Enter"), "return": ("Enter", "Enter"), "escape": ("Escape", "Escape"),
              "esc": ("Escape", "Escape"), "tab": ("Tab", "Tab"), "backspace": ("Backspace", "Backspace"),
              "up": ("ArrowUp", "ArrowUp"), "down": ("ArrowDown", "ArrowDown"), "left": ("ArrowLeft", "ArrowLeft"),
              "right": ("ArrowRight", "ArrowRight"), "home": ("Home", "Home"), "end": ("End", "End"),
              "pageup": ("PageUp", "PageUp"), "pagedown": ("PageDown", "PageDown"), "shift": ("ShiftLeft", "Shift"),
              "ctrl": ("ControlLeft", "Control"), "control": ("ControlLeft", "Control")}


def agent_key(name: str) -> tuple[str, str] | None:
    """The DOM code and key for an agent's key name ("space", "Down", "x", "7", "F5"), as a keyboard would send it."""
    raw = str(name or "").strip()
    low = raw.casefold().replace("arrow", "")
    if low in AGENT_KEYS:
        return AGENT_KEYS[low]
    if len(raw) == 1 and raw.isascii() and raw.isalpha():
        return "Key" + raw.upper(), raw.lower()
    if len(raw) == 1 and raw.isdigit():
        return "Digit" + raw, raw
    if low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 12:
        return low.upper(), low.upper()
    return None


def typed_key(hwnd, ch: str) -> tuple[str, str, bool] | None:
    """The physical key (DOM code) and Shift that type the character ch in the window's own keyboard layout.

    An agent pressing "a" means the letter a. agent_key names key positions as on a US keyboard, so on this PC's AZERTY
    layout "lamb" arrived in Excel as "lq,b" and "2" as "\u00e9" (11 Dec, L5a). Named keys (Enter, arrows, Space, F-keys)
    stay positional, as games expect. A character that needs Ctrl or AltGr is left to agent_key."""
    if len(ch) != 1 or ch.isspace() or not ch.isprintable():
        return None
    u, _, _ = _api()
    pid = W.DWORD()
    layout = u.GetKeyboardLayout(u.GetWindowThreadProcessId(int(hwnd or 0), C.byref(pid)))
    found = int(u.VkKeyScanExW(ch, layout))
    if found == -1:
        return None
    vk, state = found & 0xFF, (found >> 8) & 0xFF
    if state & 6:
        return None
    scan = int(u.MapVirtualKeyExW(vk, 0, layout))  # MAPVK_VK_TO_VSC in the app's own layout
    code = next((c for c, s in SCAN.items() if s == scan and not c.startswith(("Numpad", "F"))), None)
    return (code, ch, bool(state & 1)) if code else None


def type_text(service, session_id: str, window_id, text: str) -> dict:
    """The agent's typed text on a window with no text field to target (a spreadsheet grid, a canvas): the characters
    themselves, as Take control live delivers typed text, with Tab and Enter as real keys between them. Keys by
    position typed "lq,b" and "\u00e9 kg" for "lamb", "2 kg" in hidden Excel on this AZERTY PC (11 Dec, L5a)."""
    relay = live_view.get(open_live(service, session_id, window_id))
    started = time.monotonic()
    while relay is not None and relay.on_input is None and time.monotonic() - started < 3:
        time.sleep(0.05)
    if relay is None or relay.on_input is None:
        raise RuntimeError("The window's input path did not start")
    for part in re.split(r"(\t|\r\n|\n|\r)", text):
        if part in ("\t", "\r\n", "\n", "\r"):
            code = "Tab" if part == "\t" else "Enter"
            relay.send({"key": {"type": "down", "code": code, "key": code}})
            relay.send({"key": {"type": "up", "code": code, "key": code}})
            # Excel moves to the next cell on the key; a character that arrives before it has moved is lost ("2 kg"
            # came out " kg", "carrots" "arrots" in the 12 Dec take). The pause counts from when the input thread has
            # posted the key, not from when it was queued: a backed-up queue delivered key and text back to back and
            # take 6 lost the first letter of every cell after the first.
            app = getattr(relay.on_input, "__self__", None)
            queued = getattr(app, "events", None)
            until = time.monotonic() + 3
            while queued is not None and not queued.empty() and time.monotonic() < until:
                time.sleep(0.01)
            time.sleep(0.3)
        elif part:
            relay.send({"text": part})
    return {"effect": "unverifiable", "mechanism": "live_app.text", "chars": len(text)}


def press_key(service, session_id: str, window_id, name: str, hold_s: float = 0.0) -> dict:
    """The agent's key press on a window with no controls to target (a game, a canvas), through the same input path as
    Paul's Take control live: attached to the app's input thread, key state set while it is down, real scan codes.
    Posted key messages alone did not move a game's menu that reads key state (L9b). A key held longer repeats
    like a physical key, which also keeps the relay awake; nobody watching closes it again after IDLE_CLOSE_S."""
    typed = typed_key(window_id, str(name or "").strip()) if len(str(name or "").strip()) == 1 else None
    mapped = typed[:2] if typed else agent_key(name)
    if mapped is None:
        raise ValueError(f"Unsupported key for a game window: {name}")
    code, key = mapped
    shift = bool(typed and typed[2])
    relay = live_view.get(open_live(service, session_id, window_id))
    started = time.monotonic()
    while relay is not None and relay.on_input is None and time.monotonic() - started < 3:
        time.sleep(0.05)  # the input thread attaches first
    if relay is None or relay.on_input is None:
        raise RuntimeError("The window's input path did not start")
    if shift:
        # A character that needs Shift goes as the character itself (WM_CHAR, as typed text does in Take control live):
        # Shift as key state needs the input thread attached to the app's, which a hidden-desktop window may refuse,
        # and "2" then arrived as "\u00e9" on AZERTY (11 Dec, L5a).
        relay.send({"text": key})
        return {"effect": "unverifiable", "mechanism": "live_app.text", "heldMs": 0}
    relay.send({"key": {"type": "down", "code": code, "key": key, "shift": shift}})
    end = time.monotonic() + max(0.06, min(2.0, hold_s))  # a tap is held one frame or more: games read key state per frame
    while time.monotonic() < end:
        time.sleep(min(0.25, max(0.0, end - time.monotonic())))
        if time.monotonic() < end:
            relay.send({"key": {"type": "down", "code": code, "key": key, "shift": shift}})
    relay.send({"key": {"type": "up", "code": code, "key": key, "shift": shift}})
    return {"effect": "unverifiable", "mechanism": "live_app.key", "heldMs": round(max(0.06, min(2.0, hold_s)) * 1000)}
