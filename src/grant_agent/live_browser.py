"""Live view of an agent's Obscura tab: the owner watches the page at the engine's frame rate and steers it himself.

One source serves both: the pane that shows an agent's tab starts it (``watch``, from the pane's viewport op) and Take
over reuses it (``open_live``), so taking over shows the same picture at once and only adds the owner's input.

Obscura gives every CDP connection its own pages (one V8 world per connection), so the agent's tab is reachable only
through the connection that opened it: the profile worker's Playwright connection. Playwright's sync API runs that
connection's event loop only while its thread is inside a call, so a short "pump" keeps the worker thread waiting inside
Playwright while a live view is open. The pump steps aside the moment any other operation is queued for the worker, so
agent and pane calls are never starved; it resumes right after.

Everything else happens on that event loop, without waiting for the pump: the owner's input is handed to the loop the
moment it arrives (``call_soon_threadsafe``) and sent by one ordered consumer task; frames are acknowledged from their
own event. Each Playwright call is a 4-5 ms round trip (Python -> Node driver -> engine) and the pump's wait is a
Windows timer tick (~16 ms), so input that waited for the pump and queued behind acknowledgements arrived 15-30 ms late.

Frames are JPEG straight from the engine (quality ``live_view.QUALITY``, capped at ``live_view.MAX_SIDE``) and reach
viewers untouched: the engine's JPEG costs ~1.5 ms more than its PNG but is a third of the bytes, and the relay no longer
spends 8-10 ms decoding PNG and re-encoding JPEG per frame. The C2i engine paints a frame right after each input command
and otherwise when the page changes, at most every 16 ms.

Input (``live_view.clean_event`` shapes) maps onto CDP: pointer fractions of the picture -> CSS pixels of the viewport,
``Input.dispatchMouseEvent`` for move/down/up/wheel, ``Input.dispatchKeyEvent`` for keys (with text for printable
keys), ``Input.insertText`` for text. Keys and text are refused while focus is in a password, card or one-time-code
field (``browser_obscura.SECRET_FOCUS``), exactly as for streamed agent-view input. Presses go straight to the engine's
hit-test: the C2i patch tests wrapped inline links by their line fragments (before it, a press on one link word could
open its neighbour: Suginami opened Ranma 1/2 on en.wikipedia.org).
"""

from __future__ import annotations

import asyncio
import base64
import struct
import threading
import time

from . import live_view
from .browser_obscura import SECRET_FOCUS

SLICE_MS = 8            # one pump wait inside Playwright (a Windows timer tick, ~16 ms, in practice)
SETUP_TIMEOUT_S = 20.0
WATCH_IDLE_S = 5.0      # a pane's picture with nobody watching it (hidden, closed) stops after this long
SECRET_CACHE_S = 0.2
DOUBLE_CLICK_S = 0.5
BUTTONS = {0: "left", 1: "middle", 2: "right", 3: "back", 4: "forward"}
VK = {"Backspace": 8, "Tab": 9, "Enter": 13, "Shift": 16, "Control": 17, "Alt": 18, "Pause": 19, "CapsLock": 20,
      "Escape": 27, " ": 32, "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36, "ArrowLeft": 37, "ArrowUp": 38,
      "ArrowRight": 39, "ArrowDown": 40, "Insert": 45, "Delete": 46, "Meta": 91, "ContextMenu": 93}
# Keys that never type into a field: allowed even while a secret field has focus, so the owner can still leave it.
SAFE_IN_SECRET = {"Tab", "Escape", "Shift", "Control", "Alt", "Meta", "CapsLock"}
REFUSED = "Typing into password, card and one-time-code fields is refused here; the owner types those in a visible tab."
_lock = threading.Lock()
_starting: dict[str, threading.Event] = {}   # relay key -> set once its source has started (or failed)
_pumps: dict[int, "_Pump"] = {}              # one pump per profile worker, whatever number of its tabs are live


def key_for(tab_id: str) -> str:
    return f"browser:{tab_id}"


def _jpeg_size(payload: bytes) -> tuple[int, int]:
    """Width and height from a JPEG's start-of-frame marker; (0, 0) when it is not a whole JPEG header."""
    if payload[:2] != b"\xff\xd8":
        return 0, 0
    at = 2
    while at + 9 <= len(payload):
        if payload[at] != 0xFF:
            return 0, 0
        marker = payload[at + 1]
        if marker == 0xFF:  # fill byte
            at += 1
            continue
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", payload[at + 5:at + 9])
            return w, h
        at += 2 + struct.unpack(">H", payload[at + 2:at + 4])[0]
    return 0, 0


def _engine(engine_or_service):
    engine = getattr(engine_or_service, "headless", None) if not hasattr(engine_or_service, "profiles") else engine_or_service
    if engine is None or not hasattr(engine, "profiles"):
        raise live_view.LiveError("runtime_unavailable", "The agent's browser engine is not running.")
    return engine


class _PageSource:
    """Feeds one relay from one Playwright page; input and acknowledgements run on that connection's event loop."""

    def __init__(self, relay: live_view.Relay, worker, tab_id: str):
        self.relay, self.worker, self.tab_id = relay, worker, tab_id
        self.page = self.session = self.loop = self.inputs = None
        self.async_page = self.async_session = None
        self.stopped = threading.Event()
        self.seq = 0
        self.css = (0, 0)               # the page's CSS viewport, from the newest frame's metadata
        self.mods = 0                   # Alt 1, Ctrl 2, Meta 4, Shift 8 (CDP)
        self.secret = (0.0, False)
        self.press = (0.0, 0.0, 0.0, "", 0)   # last mousePressed: time, x, y, button, clickCount
        self.closing = ""
        self.note = ""                  # the last input refused or lost, in plain words (the viewer shows it once)
        self.titled = 0.0               # when the title was last read
        self.tasks: set = set()
        relay.on_close = self._stop

    # --- worker thread ----------------------------------------------------------------------------------------------
    def start(self) -> None:
        row = self.worker.pages.get(self.tab_id)
        if not row:
            raise live_view.LiveError("tab_closed", "That page is no longer open in the agent's browser.")
        page = self.page = row["page"]
        size = page.viewport_size or {}
        self.css = (int(size.get("width") or 0), int(size.get("height") or 0))
        session = self.session = self.worker.context.new_cdp_session(page)
        # The sync wrappers' async objects and their loop: input goes out from there without waiting for the pump.
        self.loop, self.async_session, self.async_page = session._impl_obj._loop, session._impl_obj, page._impl_obj
        self.inputs = asyncio.Queue()
        self._spawn(self._consume())
        session.on("Page.screencastFrame", self._frame)
        page.on("close", lambda *_: self._end("The page was closed, so the live view ended."))
        page.on("framenavigated", lambda frame: self._spawn(self._title()) if frame == page.main_frame else None)
        session.send("Page.startScreencast", {"format": "jpeg", "quality": live_view.QUALITY, "maxWidth": live_view.MAX_SIDE,
                                              "maxHeight": live_view.MAX_SIDE, "everyNthFrame": 1})
        if self.stopped.is_set():  # the caller gave up while this was starting
            self._cleanup()
            return
        self.relay.connected_at = time.monotonic()
        self.relay.on_input = self._input

    def _end(self, why: str) -> None:
        self.closing = self.closing or why
        self._stop()

    def _stop(self) -> None:
        self.stopped.set()
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.inputs.put_nowait, None)

    def _cleanup(self) -> None:
        if self.closing:
            self.relay.close(self.closing)
        try:
            if self.session is not None and self.page is not None and not self.page.is_closed():
                self.session.send("Page.stopScreencast")
        except Exception:  # noqa: BLE001 - the page may be gone already
            pass
        try:
            if self.session is not None:
                self.session.detach()
        except Exception:  # noqa: BLE001
            pass
        self.session = None

    # --- event loop -------------------------------------------------------------------------------------------------
    def _spawn(self, coro) -> None:
        task = self.loop.create_task(coro)
        self.tasks.add(task)  # held until done: the loop keeps only weak references to tasks
        task.add_done_callback(self.tasks.discard)
        task.add_done_callback(lambda done: done.cancelled() or done.exception())  # retrieved: no "never retrieved" noise

    def _input(self, event: dict) -> None:
        """Relay thread: hand the event to the loop at once (the loop runs while the pump or any agent call waits)."""
        if not self.stopped.is_set():
            self.loop.call_soon_threadsafe(self.inputs.put_nowait, event)

    def _frame(self, params: dict) -> None:
        if self.stopped.is_set():
            return
        self._spawn(self.async_session.send("Page.screencastFrameAck", {"sessionId": int(params.get("sessionId") or 0)}))
        meta = params.get("metadata") or {}
        if meta.get("deviceWidth") and meta.get("deviceHeight"):
            self.css = (int(meta["deviceWidth"]), int(meta["deviceHeight"]))
        payload = base64.b64decode(params.get("data") or "")
        w, h = _jpeg_size(payload)
        if not (w and h):
            return
        self.seq += 1
        try:
            self.relay.publish(self.seq, w, h, live_view.JPEG, payload, int(time.monotonic() * 1000) & 0xFFFFFFFF)
        except live_view.LiveError as exc:
            self.note = self.relay.note = exc.message
        if time.monotonic() - self.titled > 1.0:  # a page just navigated has no parsed title yet: read it each second too
            self._spawn(self._title())

    async def _title(self) -> None:
        self.titled = time.monotonic()
        try:
            self.relay.title = ((await self.async_page.title()) or self.page.url)[:200]
        except Exception:  # noqa: BLE001 - mid-navigation; the next read sets it
            pass

    async def _consume(self) -> None:
        """Sends the owner's input in order; of a run of queued moves only the newest is sent."""
        while True:
            event = await self.inputs.get()
            while event is not None and (event.get("pointer") or {}).get("type") == "move" and not self.inputs.empty():
                later = self.inputs.get_nowait()
                if later is not None and (later.get("pointer") or {}).get("type") != "move":
                    await self._send(event)
                event = later
            if event is None or self.stopped.is_set():
                return
            await self._send(event)

    async def _send(self, event: dict) -> None:
        try:
            await self._apply(event)
        except Exception as exc:  # noqa: BLE001 - a navigation can swallow one event; a closed page ends the view
            if not self.page.is_closed():
                self.note = self.relay.note = f"One input did not reach the page: {str(exc).splitlines()[0][:200]}"

    # --- input ------------------------------------------------------------------------------------------------------
    async def _secret_focus(self) -> bool:
        at, value = self.secret
        now = time.monotonic()
        if now - at < SECRET_CACHE_S:
            return value
        try:
            result = await self.async_session.send("Runtime.evaluate", {"expression": f"({SECRET_FOCUS})()", "returnByValue": True})
            value = bool((result.get("result") or {}).get("value"))
        except Exception:  # noqa: BLE001 - unknown focus is treated as secret
            value = True
        self.secret = (now, value)
        return value

    async def _apply(self, event: dict) -> None:
        send = self.async_session.send
        if "pointer" in event:
            p = event["pointer"]
            width, height = self.css
            x, y = round(p["x"] * width, 2), round(p["y"] * height, 2)
            buttons = int(p.get("buttons") or 0)
            if p["type"] == "wheel":
                await send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": p.get("dx", 0),
                                                        "deltaY": p.get("dy", 0), "modifiers": self.mods, "buttons": buttons})
                return
            if p["type"] == "move":
                held = "left" if buttons & 1 else "right" if buttons & 2 else "middle" if buttons & 4 else "none"
                await send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": held,
                                                        "buttons": buttons, "modifiers": self.mods})
                return
            button = BUTTONS.get(int(p.get("button") or 0), "left")
            now = time.monotonic()
            if p["type"] == "down":
                at, px, py, last, count = self.press
                count = count + 1 if last == button and now - at < DOUBLE_CLICK_S and abs(px - x) < 5 and abs(py - y) < 5 else 1
                self.press = (now, x, y, button, count)
            count = self.press[4] if self.press[3] == button else 1
            self.secret = (0.0, False)  # a click can move focus
            await send("Input.dispatchMouseEvent", {"type": "mousePressed" if p["type"] == "down" else "mouseReleased",
                                                    "x": x, "y": y, "button": button, "buttons": buttons,
                                                    "clickCount": count, "modifiers": self.mods})
            return
        if "key" in event:
            k = event["key"]
            name, code = k.get("key") or "", k.get("code") or ""
            self.mods = (1 if k.get("alt") else 0) | (2 if k.get("ctrl") else 0) | (4 if k.get("meta") else 0) | (8 if k.get("shift") else 0)
            if name not in SAFE_IN_SECRET and await self._secret_focus():
                self.note = self.relay.note = REFUSED
                return
            vk = VK.get(name) or (ord(name.upper()) if len(name) == 1 and name.isascii() and name.isalnum() else 0)
            params = {"type": "keyDown" if k["type"] == "down" else "keyUp", "key": name, "code": code,
                      "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": self.mods}
            if k["type"] == "down":
                if len(name) == 1 and not (k.get("ctrl") or k.get("meta")):
                    params["text"] = params["unmodifiedText"] = name
                elif name == "Enter":
                    params["text"] = "\r"
            await send("Input.dispatchKeyEvent", params)
            if name == "Tab":
                self.secret = (0.0, False)
            return
        if "text" in event:
            if await self._secret_focus():
                self.note = self.relay.note = REFUSED
                return
            await send("Input.insertText", {"text": event["text"]})


class _Pump:
    """Keeps one profile worker's Playwright event loop turning while any of its tabs has a live picture.

    Playwright's sync API runs the connection's event loop only while the worker thread is inside a call, so between
    the agent's calls the pump waits inside Playwright in short slices. It steps aside the moment any other work is
    queued for the worker (the agent's own calls keep the loop, and so the frames, going) and comes back right after.
    One pump serves every live tab of the worker: two pumps would only hand the thread to each other.
    """

    def __init__(self, worker):
        self.worker = worker
        self.sources: set[_PageSource] = set()
        self.queued = False

    def add(self, source: _PageSource) -> None:
        """Under ``_lock``."""
        self.sources.add(source)
        self._submit()

    def _submit(self) -> None:
        """Under ``_lock``."""
        if self.queued:
            return
        self.queued = True
        try:
            self.worker.executor.submit(self.run)
        except RuntimeError:  # the engine shut its worker down
            self.queued = False
            for source in list(self.sources):
                source._end("The agent's browser engine stopped, so the live view ended.")
                source.relay.close(source.closing)
            self.sources.clear()
            _pumps.pop(id(self.worker), None)

    def _others_waiting(self) -> bool:
        return self.worker.pending > 0 or self.worker.executor._work_queue.qsize() > 0

    def run(self) -> None:
        with _lock:
            self.queued = False
        checked = 0.0
        while True:
            with _lock:
                done = {source for source in self.sources if source.stopped.is_set()}
                self.sources -= done
                alive = list(self.sources)
                if not alive:
                    _pumps.pop(id(self.worker), None)
            for source in done:
                source._cleanup()
            if not alive:
                return
            now = time.monotonic()
            if now - checked > 0.5:
                # A pane's picture nobody watches (the pane is hidden or gone) stops; Take over keeps its viewer.
                checked = now
                idle = [source for source in alive if source.relay.idle()]
                for source in idle:
                    if live_view.get(source.relay.key) is source.relay:
                        live_view.close(source.relay.key)
                    else:
                        source.relay.close()
                if idle:
                    continue
            if self._others_waiting():
                break
            try:
                alive[0].page.wait_for_timeout(SLICE_MS)
            except Exception as exc:  # noqa: BLE001 - whatever ended the page ends its live view, in plain words
                gone = [source for source in alive if source.page is None or source.page.is_closed() or source.tab_id not in self.worker.pages]
                for source in gone:
                    source._end("The page was closed, so the live view ended.")
                if not gone:
                    for source in alive:
                        source._end(f"The agent's browser stopped answering ({str(exc).splitlines()[0][:200]}).")
        with _lock:
            self._submit()


def _start(worker, tab_id: str, title: str, *, here: bool, idle_s: float | None = None) -> str:
    """Start (or reuse) a tab's live source. ``here``: the caller is the worker's own thread (the pane's viewport op)."""
    key = key_for(tab_id)
    while True:
        with _lock:
            if live_view.get(key) is not None:
                return key
            started = _starting.get(key)
            if started is None:
                started = _starting[key] = threading.Event()
                break
        if here:
            # Another caller is starting it and waits for this very thread: never wait back. The viewer retries.
            return key
        started.wait(SETUP_TIMEOUT_S)
    relay = live_view.Relay(key, kind="site", title=title)  # the page's own title replaces it at the first frame
    if idle_s is not None:
        relay.idle_s = idle_s
    source = _PageSource(relay, worker, tab_id)
    try:
        if here:
            source.start()
        else:
            worker.executor.submit(source.start).result(timeout=SETUP_TIMEOUT_S)
        live_view.adopt(relay)
        with _lock:
            pump = _pumps.get(id(worker))
            if pump is None:
                pump = _pumps[id(worker)] = _Pump(worker)
            pump.add(source)
    except live_view.LiveError:
        relay.close()
        raise
    except Exception as exc:  # noqa: BLE001
        relay.close()
        raise live_view.LiveError("live_failed", f"The live view could not start: {str(exc).splitlines()[0][:300]}") from exc
    finally:
        with _lock:
            _starting.pop(key, None)
        started.set()
    return key


def open_live(engine_or_service, profile_id: str, tab_id: str, *, title: str = "") -> str:
    """Start (or reuse) the live view of one agent tab and return its relay key, ``browser:<tabId>``.

    Take over reuses the pane's own picture (``watch``) when it runs: same relay, same screencast, input added."""
    if live_view.get(key_for(tab_id)) is not None:
        return key_for(tab_id)
    engine = _engine(engine_or_service)
    with engine.lock:
        worker = engine.profiles.get(profile_id)
    if worker is None or engine.process.poll() is not None:
        raise live_view.LiveError("runtime_unavailable", "The agent's browser engine is not running this page.")
    return _start(worker, tab_id, title, here=False)


def watch(worker, tab_id: str) -> str:
    """The owner's pane shows this tab: start its live picture (Page.startScreencast JPEG, see the module notes).

    Runs on the profile worker's own thread, from the pane's viewport op, so the pane needs no extra round trip. The
    picture runs while a viewer streams it and stops ``WATCH_IDLE_S`` after the last one leaves. The agent keeps its
    tab: input sent through the relay is the owner's own (a click in the pane), as for Take over."""
    return _start(worker, tab_id, "", here=True, idle_s=WATCH_IDLE_S)


def close_live(tab_id: str, why: str = "") -> bool:
    """End a tab's live view (hand-back, tab closed, engine stopped); ``why`` reaches the viewer in plain words."""
    relay = live_view.get(key_for(tab_id))
    if relay is not None and why:
        relay.close(why)
    return live_view.close(key_for(tab_id))
