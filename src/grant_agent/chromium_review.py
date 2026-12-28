"""Small installed-desktop CDP renderer for observational Preview reviews.

The packaged runtime omits Playwright to keep the installer small. This uses an
existing Chrome or Edge binary and the already bundled websockets client. The
browser has a fresh temporary profile and is terminated after each review.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any


def mac_browsers() -> list[Path]:
    """Chrome, Edge, Brave and Chromium where a Mac keeps programs: in Applications, for everyone or for this person. None
    of them puts a command on the path there."""
    return [folder / f"{name}.app/Contents/MacOS/{name}" for name in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")
            for folder in (Path("/Applications"), Path.home() / "Applications")] if sys.platform == "darwin" else []


def windows_browsers() -> list[Path]:
    """Chrome, then Edge, Brave and Chromium, where Windows keeps programs: for everyone, or for this person only."""
    if os.name != "nt":
        return []
    folders = (os.environ.get("PROGRAMFILES") or "C:/Program Files", os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA"))
    return [Path(folder) / program for program in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe",
                                                         "BraveSoftware/Brave-Browser/Application/brave.exe", "Chromium/Application/chrome.exe")
            for folder in folders if folder]


class NoInstalledBrowser(RuntimeError):
    """This computer has no browser of the family Neyvia can use for looking at a page itself."""


def _browser_executable() -> Path:
    candidates = [
        os.environ.get("NEYVIA_REVIEW_CHROME", ""),
        shutil.which("chrome") or "",
        shutil.which("msedge") or "",
        *((shutil.which(name) or "") for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser") if os.name != "nt"),
    ]
    candidates.extend(map(str, (*windows_browsers(), *mac_browsers())))
    for value in candidates:
        if value and Path(value).is_file():
            return Path(value)
    raise NoInstalledBrowser("Neyvia looks at pages with Chrome, Edge, Brave or Chromium, and none of them is installed on this "
                             "computer. Install one of them, then try again.")


# The keys a journey presses: (key code, the character it types, if any).
KEYS = {"Enter": (13, "\r"), "Tab": (9, ""), "Escape": (27, ""), "Space": (32, " "), "Backspace": (8, ""), "Delete": (46, ""),
        "Home": (36, ""), "End": (35, ""), "PageUp": (33, ""), "PageDown": (34, ""),
        "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""), "ArrowDown": (40, "")}


class _Mouse:
    def __init__(self, page: "ChromiumReviewPage"):
        self.page = page

    def click(self, x: float, y: float) -> None:
        for kind, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
            self.page._send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "buttons": buttons,
                                                         **({"button": "left", "clickCount": 1} if kind != "mouseMoved" else {})})


class _Keyboard:
    def __init__(self, page: "ChromiumReviewPage"):
        self.page = page

    def press(self, key: str) -> None:
        if key not in KEYS and len(key) != 1:
            raise ValueError(f"Unknown key: {key}")
        if key == " ":
            key = "Space"
        # Only a letter or a digit has its own character as key code: 46 is Delete, not the full stop.
        code, text = KEYS.get(key) or (ord(key.upper()) if key.isascii() and key.isalnum() else 0, key)
        name = {"key": " " if key == "Space" else key, "windowsVirtualKeyCode": code, **({"code": key} if key in KEYS else {})}
        self.page._send("Input.dispatchKeyEvent", {"type": "keyDown", **name, **({"text": text} if text else {})})
        self.page._send("Input.dispatchKeyEvent", {"type": "keyUp", **name})


class ChromiumReviewPage:
    def __init__(self, websocket: Any, *, width: int, height: int):
        self.websocket = websocket
        self.next_id = 0
        self.session_id = ""
        self.document_status: int | None = None
        self.refusal: Any = None  # which addresses the page may not ask for; see keep_to
        self.mouse, self.keyboard = _Mouse(self), _Keyboard(self)
        target = self._send("Target.createTarget", {"url": "about:blank"})["targetId"]
        self.session_id = self._send("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        self._send("Page.enable")
        self._send("Runtime.enable")
        self._send("Network.enable")
        self._send("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 600,
        })

    def keep_to(self, refusal: Any) -> None:
        """From now on Chrome holds each request, also of a frame, a worker, a new window and a redirect, until ``refusal``
        has seen its address."""
        self.refusal = refusal
        page, self.session_id = self.session_id, ""  # said to the browser, so it holds for all of them
        try:
            self._send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
        finally:
            self.session_id = page

    def _answer(self, session: str | None, method: str, params: dict[str, Any]) -> None:
        """Send a command whose own answer nobody waits for."""
        self.next_id += 1
        self.websocket.send(json.dumps({"id": self.next_id, "method": method, "params": params, **({"sessionId": session} if session else {})}))

    def _notice(self, message: dict[str, Any]) -> None:
        """What Chrome tells by itself while something else is waited for."""
        event = message.get("params") or {}
        if message.get("method") == "Network.responseReceived" and event.get("type") == "Document":
            self.document_status = int((event.get("response") or {}).get("status") or 0)
        elif message.get("method") == "Page.javascriptDialogOpening":
            # A dialog stops the page until somebody answers. Nobody is here: it is closed unanswered.
            self._answer(self.session_id, "Page.handleJavaScriptDialog", {"accept": False})
        elif message.get("method") == "Fetch.requestPaused":
            from .local_browser_authority import answer_request
            answer_request(lambda method, params: self._answer(message.get("sessionId"), method, params), event, self.refusal)

    def _send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20) -> dict[str, Any]:
        self.next_id += 1
        request_id = self.next_id
        payload: dict[str, Any] = {"id": request_id, "method": method, "params": params or {}}
        if self.session_id:
            payload["sessionId"] = self.session_id
        self.websocket.send(json.dumps(payload))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Chrome did not answer {method}.")
            message = json.loads(self.websocket.recv(timeout=remaining))
            self._notice(message)
            if message.get("id") != request_id:
                continue
            if message.get("error"):
                raise RuntimeError(f"Chrome {method}: {message['error'].get('message', 'unknown error')}")
            return message.get("result") or {}

    def emulate_media(self, *, color_scheme: str) -> None:
        self._send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": color_scheme}]})

    def goto(self, url: str, *, wait_until: str = "domcontentloaded", timeout: int = 30000) -> int | None:
        self.document_status = None
        result = self._send("Page.navigate", {"url": url}, timeout=timeout / 1000)
        if result.get("errorText"):
            raise RuntimeError(f"Chrome navigation: {result['errorText']}")
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if self.evaluate("document.readyState") in {"interactive", "complete"}:
                from .local_browser_authority import own_screen
                if own_screen(self.evaluate("location.href")) and not own_screen(url):
                    self._send("Page.navigate", {"url": "about:blank"})
                    raise RuntimeError("The page forwarded to Neyvia itself, and a review does not follow it there.")
                return self.document_status
            time.sleep(0.08)
        raise TimeoutError("The review page did not become ready.")

    def evaluate(self, expression: str) -> Any:
        if expression.lstrip().startswith("() =>"):
            expression = f"({expression})()"
        result = self._send("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if result.get("exceptionDetails"):
            raise RuntimeError("The review page could not be measured.")
        return (result.get("result") or {}).get("value")

    def wait_for_selector(self, selector: str, *, state: str = "visible", timeout: int = 15000) -> None:
        deadline = time.monotonic() + timeout / 1000
        expression = "Boolean((e => e && e.getClientRects().length)(document.querySelector(" + json.dumps(selector) + ")))"
        while time.monotonic() < deadline:
            if self.evaluate(expression):
                return
            time.sleep(0.1)
        raise TimeoutError(f"Review target did not appear: {selector[:80]}")

    def wait_for_timeout(self, milliseconds: int) -> None:
        if self.refusal is None:
            time.sleep(milliseconds / 1000)
            return
        end = time.monotonic() + milliseconds / 1000
        while (left := end - time.monotonic()) > 0:  # what the page asks for meanwhile waits for an answer
            try:
                self._notice(json.loads(self.websocket.recv(timeout=left)))
            except TimeoutError:
                return

    def screenshot(self, *, path: str, full_page: bool = False) -> None:
        data = self._send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": full_page}, timeout=30).get("data")
        if not data:
            raise RuntimeError("Chrome returned no screenshot.")
        Path(path).write_bytes(base64.b64decode(data))


@contextmanager
def chromium_browser(*, executable: str | None = None, prefix: str = "neyvia-review-", arguments: tuple[str, ...] = (), message_size: int = 12_000_000,
                     environment: dict[str, str] | None = None):
    """The installed browser, hidden, with an empty profile of its own: its process, the connection to it and the profile."""
    from websockets.sync.client import connect

    executable = executable or _browser_executable()
    # A contract run inside the gate is held to its assigned loopback block; everywhere else Chrome picks a free port.
    devtools_port = int(os.environ.get("NEYVIA_REVIEW_DEVTOOLS_PORT") or 0)
    # Chrome helpers can hold cache files for a moment after exit; a failed cleanup must not discard the capture.
    with tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True) as profile:
        process = subprocess.Popen([
            str(executable), "--headless=new", f"--remote-debugging-port={devtools_port}",
            f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--disable-extensions",
            *arguments,
            *(["--use-mock-keychain"] if sys.platform == "darwin" else []),  # a throwaway profile needs no keychain question
            "about:blank",
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment,
            creationflags=0x08000000 if os.name == "nt" else 0)
        try:
            active_port = Path(profile) / "DevToolsActivePort"
            deadline = time.monotonic() + 10
            port_info = ""
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if devtools_port:
                        # A fixed port gets no DevToolsActivePort file; ask the port itself for the browser socket.
                        import urllib.request
                        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{devtools_port}/json/version", timeout=1) as reply:
                            browser_socket = json.loads(reply.read().decode("utf-8"))["webSocketDebuggerUrl"]
                        port_info = str(devtools_port) + "\n" + browser_socket.split(str(devtools_port), 1)[1]
                    else:
                        port_info = active_port.read_text(encoding="utf-8")
                    if len(port_info.splitlines()) >= 2:
                        break
                except (FileNotFoundError, PermissionError, OSError, ValueError, KeyError):
                    pass
                time.sleep(0.05)
            if len(port_info.splitlines()) < 2:
                raise RuntimeError("Chrome did not start its local review session.")
            port, socket_path = port_info.splitlines()[:2]
            # No pings: a kept browser is not listened to between two looks, so an answered ping would count as missed and
            # end the connection after 40 seconds. A browser that ends closes the connection by itself.
            with connect(f"ws://127.0.0.1:{port}{socket_path}", proxy=None, max_size=message_size, ping_interval=None) as socket:
                yield process, socket, profile
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)


@contextmanager
def chromium_review_page(*, width: int, height: int):
    from .local_browser_authority import current_page_rule

    with chromium_browser() as (_process, socket, _profile):
        page = ChromiumReviewPage(socket, width=width, height=height)
        if refusal := current_page_rule():
            page.keep_to(refusal)
        yield page
