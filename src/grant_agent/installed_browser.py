"""A hidden browser for Neyvia's own looks at a page: the Chrome, Edge, Brave or Chromium this computer already has.

An installed Neyvia brings no Playwright. This speaks to the installed browser over the connection chromium_review.py
uses (the DevTools protocol and the bundled websockets client) and offers the part of Playwright's names that Neyvia's
own page checks, captures and clips use, so one piece of code serves both. Nothing is downloaded. The browser has an
empty profile of its own, is never the person's, may not save files, and ends with its owner.

Like Playwright's, these objects do their work while one of their methods runs: between two calls nothing is answered.
Every request of a page with a ``route`` is held until the route has answered, also of a frame, a worker, a new window
and each step of a redirect.
"""
from __future__ import annotations

import atexit
import base64
import collections
import importlib.util
import json
import math
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import weakref
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .chromium_review import KEYS, NoInstalledBrowser, chromium_browser

__all__ = ["BrowserError", "NoInstalledBrowser", "PageTimeout", "installed_playwright", "sync_playwright"]

STATES = {"load": "load", "domcontentloaded": "DOMContentLoaded", "networkidle": "networkIdle", "commit": "commit"}
MODIFIERS = {"Alt": 1, "Control": 2, "Meta": 4, "Shift": 8, "ControlOrMeta": 4 if sys.platform == "darwin" else 2}
# Said here and not asked of the system: Windows keeps these in the registry, where any program may have changed them.
KINDS = {".html": "text/html", ".htm": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif", ".ico": "image/x-icon", ".woff": "font/woff",
         ".woff2": "font/woff2", ".ttf": "font/ttf", ".wasm": "application/wasm", ".txt": "text/plain", ".mp4": "video/mp4",
         ".webm": "video/webm"}


class BrowserError(RuntimeError):
    pass


class PageTimeout(BrowserError, TimeoutError):
    pass


# ---- the connection --------------------------------------------------------------------------------------------

class _Link:
    """One websocket to the browser. While an answer is awaited, what the browser tells by itself goes to its listeners,
    and these may ask the browser something in turn."""

    DEEP = 20  # how many listeners may wait for an answer inside one another

    def __init__(self, socket: Any):
        self.socket, self.last = socket, 0
        self.depth, self.later = 0, collections.deque()  # what came while that many were waiting, in order
        self.waiting: dict[int, str] = {}     # request -> its session
        self.answers: dict[int, dict] = {}
        self.listeners: dict[tuple[str, str], list] = {}
        self.open = True
        self.on("", "Target.detachedFromTarget", self._gone)

    def alive(self) -> bool:
        """Whether the browser still listens. Nothing is asked: the connection itself knows when it ended."""
        return self.open and self.socket.state.name == "OPEN"

    def on(self, session: str, event: str, listener) -> None:
        self.listeners.setdefault((session, event), []).append(listener)

    def forget(self, session: str) -> None:
        for key in [key for key in self.listeners if key[0] == session]:
            del self.listeners[key]

    def _gone(self, event: dict) -> None:
        for number, session in self.waiting.items():
            if session and session == event.get("sessionId"):
                self.answers.setdefault(number, {"error": {"message": "The page closed."}})

    def post(self, method: str, params: dict | None = None, session: str = "") -> int:
        """Say something without waiting for the answer."""
        self.last += 1
        try:
            self.socket.send(json.dumps({"id": self.last, "method": method, "params": params or {},
                                         **({"sessionId": session} if session else {})}))
        except Exception as error:  # noqa: BLE001 - whatever ended the connection, the browser is gone
            self.open = False
            raise BrowserError("The hidden browser closed.") from error
        return self.last

    def send(self, method: str, params: dict | None = None, session: str = "", timeout: float = 30) -> dict:
        number = self.post(method, params, session)
        self.waiting[number] = session
        deadline = time.monotonic() + timeout
        try:
            while number not in self.answers:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise PageTimeout(f"The page did not answer within {timeout:g} seconds ({method}).")
                self.read(left)
            answer = self.answers[number]
        finally:
            self.waiting.pop(number, None)
            self.answers.pop(number, None)
        if answer.get("error"):
            raise BrowserError(str(answer["error"].get("message") or "The browser refused.")[:400])
        return answer.get("result") or {}

    def read(self, seconds: float) -> None:
        if self.later and self.depth < self.DEEP:
            self._hand_on(self.later.popleft())
            return
        try:
            message = json.loads(self.socket.recv(timeout=max(0.0, seconds)))
        except TimeoutError:
            return
        except Exception as error:  # noqa: BLE001 - see post
            self.open = False
            raise BrowserError("The hidden browser closed.") from error
        if "id" in message:
            if message["id"] in self.waiting:
                self.answers[message["id"]] = message
        elif self.depth < self.DEEP or message.get("method") == "Target.detachedFromTarget":  # that one ends a wait
            self._hand_on(message)
        else:
            self.later.append(message)

    def _hand_on(self, message: dict) -> None:
        self.depth += 1
        try:
            for listener in list(self.listeners.get((message.get("sessionId") or "", message.get("method") or ""), ())):
                listener(message.get("params") or {})
        finally:
            self.depth -= 1

    def rest(self, seconds: float) -> None:
        """Let time pass; what a page asks for meanwhile is answered."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.read(left)


class CDPSession:
    def __init__(self, link: _Link, session: str):
        self._link, self._id = link, session

    def on(self, event: str, listener) -> None:
        self._link.on(self._id, event, listener)

    def send(self, method: str, params: dict | None = None) -> dict:
        return self._link.send(method, params, self._id)

    def detach(self) -> None:
        self._link.forget(self._id)
        self._link.send("Target.detachFromTarget", {"sessionId": self._id})


# ---- requests --------------------------------------------------------------------------------------------------

class Frame:
    """A place in a page that shows a document. Two of these are the same when they name the same place."""

    def __init__(self, identity: str, page: Any, parent: "Frame | None"):
        self.id, self.page, self.parent_frame = identity, page, parent

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Frame) and other.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)

    @property
    def url(self) -> str:
        return self.page.url if self.parent_frame is None else ""


class Request:
    def __init__(self, url: str, *, method: str = "GET", kind: str = "", headers: dict | None = None, frame: Frame | None = None,
                 redirected: bool = False):
        self.url, self.method, self.resource_type, self.headers = url, method, kind.lower(), headers or {}
        self._frame, self.redirected = frame, redirected

    def is_navigation_request(self) -> bool:
        return self.resource_type == "document"

    @property
    def frame(self) -> Frame:
        if self._frame is None:
            raise BrowserError("Which page asks for this is not known.")
        return self._frame


class Response:
    def __init__(self, status: int, url: str, request: Request, frame: Frame | None):
        self.status, self.url, self.request, self.frame = status, url, request, frame

    @property
    def ok(self) -> bool:
        return self.status == 0 or 200 <= self.status < 300


class Route:
    """One request the browser holds. The handler says what happens to it; saying nothing lets the next one decide."""

    def __init__(self, request: Request):
        self.request = request
        self.verdict: tuple[str, dict] | None = None

    def continue_(self) -> None:
        self.verdict = ("Fetch.continueRequest", {})

    def fallback(self) -> None:
        self.verdict = None

    def abort(self, reason: str = "failed") -> None:
        self.verdict = ("Fetch.failRequest", {"errorReason": "BlockedByClient" if reason == "blockedbyclient" else "Failed"})

    def fulfill(self, *, status: int = 200, headers: dict | None = None, body: str | bytes = b"", path: str | Path | None = None,
                content_type: str = "") -> None:
        if path is not None:
            body = Path(path).read_bytes()
            content_type = content_type or KINDS.get(Path(path).suffix.lower(), "application/octet-stream")
        data = body.encode("utf-8") if isinstance(body, str) else body
        said = {**({"content-type": content_type} if content_type else {}), **(headers or {})}
        self.verdict = ("Fetch.fulfillRequest", {"responseCode": status, "body": base64.b64encode(data).decode(),
                                                 "responseHeaders": [{"name": name, "value": str(value)} for name, value in said.items()]})


def _address_pattern(pattern: str) -> re.Pattern:
    if pattern == "**/*":
        return re.compile("", re.S)
    return re.compile("".join(".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
                              for part in re.split(r"(\*\*|\*)", pattern)) + r"\Z", re.S)


# ---- what is on the page ---------------------------------------------------------------------------------------

# The elements a selector, words or a role name, in page order. Open shadow roots are looked into too.
FIND = r"""(how) => {
  const tidy = text => String(text || '').replace(/\s+/g, ' ').trim();
  const roots = [document];
  for (let at = 0; at < roots.length; at++) for (const node of roots[at].querySelectorAll('*')) if (node.shadowRoot) roots.push(node.shadowRoot);
  const all = selector => roots.flatMap(root => [...root.querySelectorAll(selector)]);
  const matches = (text, wanted, exact) => exact ? text === tidy(wanted) : text.toLowerCase().includes(tidy(wanted).toLowerCase());
  if (how.css !== undefined) return all(how.css);
  if (how.text !== undefined) {
    const words = node => /^(INPUT)$/.test(node.tagName) ? (/^(button|submit|reset)$/.test(node.type) ? tidy(node.value) : '') : tidy(node.textContent);
    const hit = all('body, body *').filter(node => !/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(node.tagName) && matches(words(node), how.text, how.exact));
    const outer = new Set(hit.flatMap(node => { const above = []; for (let up = node.parentElement; up; up = up.parentElement) above.push(up); return above; }));
    return hit.filter(node => !outer.has(node));
  }
  const own = {button: 'button, summary, input[type=button], input[type=submit], input[type=reset], input[type=image]', link: 'a[href], area[href]',
    textbox: 'textarea, input:not([type]), input[type=text], input[type=email], input[type=tel], input[type=url], input[type=password]',
    searchbox: 'input[type=search]', checkbox: 'input[type=checkbox]', radio: 'input[type=radio]', combobox: 'select:not([multiple])', listbox: 'select[multiple]',
    option: 'option', heading: 'h1, h2, h3, h4, h5, h6', img: 'img', navigation: 'nav', main: 'main', form: 'form', list: 'ul, ol', listitem: 'li',
    table: 'table', row: 'tr', cell: 'td', dialog: 'dialog', slider: 'input[type=range]', spinbutton: 'input[type=number]', status: 'output', progressbar: 'progress'};
  const role = node => tidy((node.getAttribute('role') || '').split(' ')[0]).toLowerCase();
  const name = node => {
    const by = (node.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean).map(id => document.getElementById(id)).filter(Boolean);
    if (by.length) return tidy(by.map(row => row.textContent).join(' '));
    if (tidy(node.getAttribute('aria-label'))) return tidy(node.getAttribute('aria-label'));
    if (node.labels && node.labels.length) return tidy([...node.labels].map(row => row.innerText).join(' '));
    if (node.tagName === 'IMG' || node.type === 'image') return tidy(node.alt || node.title);
    if (node.tagName === 'INPUT') return tidy(/^(button|submit|reset)$/.test(node.type) ? node.value || node.type : node.title || node.placeholder);
    if (/^(TEXTAREA|SELECT)$/.test(node.tagName)) return tidy(node.title || node.placeholder);
    return tidy(node.innerText) || tidy([...node.querySelectorAll('img[alt], [aria-label]')].map(row => row.getAttribute('aria-label') || row.alt).join(' ')) || tidy(node.title);
  };
  const seen = node => node.checkVisibility ? node.checkVisibility({checkVisibilityCSS: true}) : node.getClientRects().length > 0;
  const kind = String(how.role).toLowerCase();
  return all('*').filter(node => (role(node) ? role(node) === kind : own[kind] && node.matches(own[kind])) && !node.closest('[aria-hidden=true]') && seen(node)
    && (how.name === null || matches(name(node), how.name, how.exact)));
}"""

# Whether a press at this element would really reach it, and where to press.
READY = r"""async function (press) {
  if (!this.isConnected) return {why: 'it has left the page'};
  const seen = () => { const style = getComputedStyle(this), box = this.getBoundingClientRect(); return box.width > 0 && box.height > 0 && style.visibility === 'visible'; };
  if (!seen()) return {why: 'it is not visible'};
  if (this.matches(':disabled') || this.closest('[aria-disabled=true]')) return {why: 'it is switched off'};
  const view = () => { const box = this.getBoundingClientRect(); return [box.x, box.y, box.width, box.height].map(Math.round).join(); };
  const box = this.getBoundingClientRect();
  if (box.top < 0 || box.left < 0 || box.bottom > innerHeight || box.right > innerWidth) this.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const before = view();
  await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
  if (view() !== before) return {why: 'it is still moving'};
  if (!press) return {};
  const part = [...this.getClientRects()].find(row => row.width > 0 && row.height > 0) || this.getBoundingClientRect();
  const between = (low, high, end) => (Math.max(0, low) + Math.min(end, high)) / 2;
  const x = between(part.left, part.right, innerWidth), y = between(part.top, part.bottom, innerHeight);
  let hit = document.elementFromPoint(x, y);
  while (hit && hit.shadowRoot) { const inner = hit.shadowRoot.elementFromPoint(x, y); if (!inner || inner === hit) break; hit = inner; }
  const label = this.closest('label') || (this.labels && this.labels[0]);
  for (let node = hit; node; node = node.assignedSlot || node.parentNode || node.host) if (node === this || label && node === label) return {x, y};
  return {why: 'something else lies over it'};
}"""

# Gives a field its new value; says "type" when the browser should write the words itself, as a person would.
FILL = r"""function (value) {
  const field = this.tagName === 'LABEL' && this.control ? this.control : this;
  if (field.isContentEditable) {
    field.focus(); const range = document.createRange(); range.selectNodeContents(field);
    const chosen = getSelection(); chosen.removeAllRanges(); chosen.addRange(range); return 'type';
  }
  if (!/^(INPUT|TEXTAREA)$/.test(field.tagName) || /^(checkbox|radio|file|button|submit|reset|image|hidden)$/.test(field.type)) return 'no';
  if (field.readOnly) return 'no';
  field.focus();
  if (/^(color|date|time|datetime-local|month|range|week)$/.test(field.type)) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, value);
    if (field.value !== value) return 'no';
    field.dispatchEvent(new Event('input', {bubbles: true, composed: true})); field.dispatchEvent(new Event('change', {bubbles: true})); return 'done';
  }
  field.select(); return 'type';
}"""


class JSHandle:
    def __init__(self, page: "Page", identity: str, *, element: bool):
        self.page, self.id, self.element = page, identity, element

    def as_element(self) -> "JSHandle | None":
        return self if self.element else None

    def dispose(self) -> None:
        try:
            self.page._send("Runtime.releaseObject", {"objectId": self.id})
        except BrowserError:
            pass  # the page went on, and the element with it

    def evaluate(self, script: str, arg: Any = None) -> Any:
        """``script`` is a function of this element (and of ``arg``)."""
        return self.page._call(f"function (arg) {{ return ({script}\n)(this, arg); }}", self.id, [arg])

    def _ready(self, timeout: float, *, press: bool) -> dict:
        end, why = time.monotonic() + timeout / 1000, "the page did not answer"
        while True:
            state = self.page._call(READY, self.id, [press], timeout=max(1.0, end - time.monotonic()))
            if not state.get("why"):
                return state
            why = state["why"]
            if time.monotonic() >= end:
                raise PageTimeout(f"The element could not be used: {why}.")
            self.page.context.browser._link.rest(0.1)

    def click(self, *, timeout: float = 30000) -> None:
        at = self._ready(timeout, press=True)
        self.page.mouse.click(at["x"], at["y"])

    def hover(self, *, timeout: float = 30000) -> None:
        at = self._ready(timeout, press=True)
        self.page.mouse.move(at["x"], at["y"])

    def fill(self, value: str, *, timeout: float = 30000) -> None:
        self._ready(timeout, press=False)
        how = self.page._call(FILL, self.id, [value])
        if how == "no":
            raise BrowserError("The element is not a field that takes text.")
        if how == "type":
            if value:
                self.page._send("Input.insertText", {"text": value})
            else:
                self.page.keyboard.press("Delete")

    def press(self, key: str, *, timeout: float = 30000) -> None:
        self._ready(timeout, press=False)
        self.page._call("function () { this.focus(); }", self.id, [])
        self.page.keyboard.press(key)

    def screenshot(self, *, type: str = "png", timeout: float = 30000, path: str | None = None) -> bytes:
        self._ready(timeout, press=False)
        box = self.page._call("function () { const box = this.getBoundingClientRect(); return {x: box.x + scrollX, y: box.y + scrollY, width: box.width, height: box.height}; }",
                              self.id, [])
        return self.page._picture(path, timeout, {**box, "scale": 1})


class Locator:
    """Elements named by a selector, words or a role, looked up again at every use."""

    def __init__(self, page: "Page", how: dict, index: int | None = None):
        self.page, self.how, self.index = page, how, index

    @property
    def first(self) -> "Locator":
        return Locator(self.page, self.how, 0)

    @property
    def last(self) -> "Locator":
        return Locator(self.page, self.how, -1)

    def nth(self, index: int) -> "Locator":
        return Locator(self.page, self.how, index)

    def count(self) -> int:
        found = self.page.evaluate(f"how => ({FIND})(how).length", self.how)
        return found if self.index is None else int(-found <= self.index < found)

    def _now(self) -> JSHandle | None:
        handle = self.page.evaluate_handle(f"([how, index]) => ({FIND})(how).at(index)", [self.how, self.index or 0])
        return handle.as_element()

    def _name(self) -> str:
        return str(self.how.get("css") or self.how.get("text") or f"{self.how.get('role')} {self.how.get('name') or ''}").strip()[:120]

    def _do(self, action, timeout: float) -> Any:
        """Do it with the element as soon as it is there. One that a page replaces meanwhile is looked up again."""
        end = time.monotonic() + timeout / 1000
        while True:
            left = max(0.0, end - time.monotonic())
            try:
                if element := self._now():
                    return action(element, left * 1000)
                problem: Exception = PageTimeout(f"Nothing on the page matches: {self._name()}")
            except BrowserError as error:
                problem = error
                if not left or isinstance(error, (PageTimeout, ScriptError)) or "not a field" in str(error):
                    raise
            if not left:
                raise problem
            self.page.wait_for_timeout(100)

    def click(self, *, timeout: float = 30000) -> None:
        self._do(lambda element, left: element.click(timeout=left), timeout)

    def hover(self, *, timeout: float = 30000) -> None:
        self._do(lambda element, left: element.hover(timeout=left), timeout)

    def fill(self, value: str, *, timeout: float = 30000) -> None:
        self._do(lambda element, left: element.fill(value, timeout=left), timeout)

    def press(self, key: str, *, timeout: float = 30000) -> None:
        self._do(lambda element, left: element.press(key, timeout=left), timeout)

    def scroll_into_view_if_needed(self, *, timeout: float = 30000) -> None:
        self._do(lambda element, left: element._ready(left, press=False), timeout)

    def evaluate(self, script: str, arg: Any = None, *, timeout: float = 30000) -> Any:
        return self._do(lambda element, left: element.evaluate(script, arg), timeout)

    def inner_text(self, *, timeout: float = 30000) -> str:
        return self.evaluate("node => node.innerText || ''", timeout=timeout)

    def get_attribute(self, name: str, *, timeout: float = 30000) -> str | None:
        return self.evaluate("(node, name) => node.getAttribute(name)", name, timeout=timeout)

    def bounding_box(self, *, timeout: float = 30000) -> dict | None:
        return self.evaluate("node => { const box = node.getBoundingClientRect(); return box.width || box.height ? {x: box.x, y: box.y, width: box.width, height: box.height} : null; }",
                             timeout=timeout)

    def is_visible(self) -> bool:
        element = self._now()
        return bool(element and element.evaluate("node => { const box = node.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle(node).visibility === 'visible'; }"))

    def is_enabled(self, *, timeout: float = 30000) -> bool:
        return self.evaluate("node => !node.matches(':disabled') && !node.closest('[aria-disabled=true]')", timeout=timeout)

    def check(self, *, timeout: float = 30000) -> None:
        self._set_checked(True, timeout)

    def uncheck(self, *, timeout: float = 30000) -> None:
        self._set_checked(False, timeout)

    def _set_checked(self, wanted: bool, timeout: float) -> None:
        state = "node => node.checked !== undefined ? node.checked : node.getAttribute('aria-checked') === 'true'"
        if self.evaluate(state, timeout=timeout) != wanted:
            self.click(timeout=timeout)
            if self.evaluate(state, timeout=timeout) != wanted:
                raise BrowserError("The page did not take the change of this checkbox.")

    def select_option(self, option: Any, *, timeout: float = 30000) -> list[str]:
        wanted = option if isinstance(option, (list, tuple)) else [option]
        wanted = [row if isinstance(row, dict) else {"either": str(row)} for row in wanted]
        chosen = self.evaluate("""(node, wanted) => {
          const hit = (row, at) => wanted.some(want => want.either !== undefined ? row.value === want.either || row.label === want.either
            : (want.value === undefined || row.value === want.value) && (want.label === undefined || row.label === want.label) && (want.index === undefined || want.index === at));
          const rows = [...(node.options || [])].filter(hit);
          if (!rows.length) return [];
          for (const row of node.options) row.selected = node.multiple ? rows.includes(row) : row === rows[0];
          node.dispatchEvent(new Event('input', {bubbles: true, composed: true})); node.dispatchEvent(new Event('change', {bubbles: true}));
          return [...node.selectedOptions].map(row => row.value); }""", wanted, timeout=timeout)
        if not chosen:
            raise BrowserError("The list has no such choice.")
        return chosen

    def set_input_files(self, files: Any, *, timeout: float = 30000) -> None:
        paths = [str(Path(row).resolve()) for row in (files if isinstance(files, (list, tuple)) else [files])]
        self._do(lambda element, left: self.page._send("DOM.setFileInputFiles", {"files": paths, "objectId": element.id}), timeout)

    def wait_for(self, *, state: str = "visible", timeout: float = 30000) -> None:
        there = {"visible": self.is_visible, "hidden": lambda: not self.is_visible(),
                 "attached": lambda: self.count() > 0, "detached": lambda: not self.count()}[state]
        end = time.monotonic() + timeout / 1000
        while True:
            try:
                if there():
                    return
            except (PageTimeout, ScriptError):
                raise
            except BrowserError:
                if not self.page.context.browser._link.open:
                    raise  # otherwise the page is on its way to the next one
            if time.monotonic() >= end:
                raise PageTimeout(f"The page did not reach this state within {timeout / 1000:g} seconds: {self._name()} {state}")
            self.page.wait_for_timeout(100)


# ---- hands -----------------------------------------------------------------------------------------------------

class Mouse:
    def __init__(self, page: "Page"):
        self.page, self.x, self.y = page, 0.0, 0.0

    def _event(self, kind: str, **more: Any) -> None:
        self.page._send("Input.dispatchMouseEvent", {"type": kind, "x": self.x, "y": self.y, **more})

    def move(self, x: float, y: float) -> None:
        self.x, self.y = x, y
        self._event("mouseMoved")

    def click(self, x: float, y: float) -> None:
        self.move(x, y)
        self._event("mousePressed", button="left", buttons=1, clickCount=1)
        self._event("mouseReleased", button="left", buttons=0, clickCount=1)

    def wheel(self, delta_x: float, delta_y: float) -> None:
        self._event("mouseWheel", deltaX=delta_x, deltaY=delta_y)


class Keyboard:
    def __init__(self, page: "Page"):
        self.page = page

    def press(self, key: str) -> None:
        *held, name = [key] if len(key) == 1 else key.split("+") if not key.endswith("++") else [*key[:-2].split("+"), "+"]
        if any(row not in MODIFIERS for row in held):
            raise ValueError(f"Unknown key: {key}")
        bits = sum({MODIFIERS[row] for row in held})
        name = "Space" if name == " " else name
        function = re.fullmatch(r"F([1-9]|1[0-2])", name)
        if name not in KEYS and len(name) != 1 and not function:
            raise ValueError(f"Unknown key: {key}")
        code, text = (111 + int(function.group(1)), "") if function else KEYS.get(name) or (
            ord(name.upper()) if name.isascii() and name.isalnum() else 0, name)
        event = {"key": " " if name == "Space" else name, "windowsVirtualKeyCode": code, "modifiers": bits,
                 "code": name if len(name) > 1 else f"Key{name.upper()}" if name.isascii() and name.isalpha() else f"Digit{name}" if name.isdecimal() else ""}
        said = "" if bits & ~MODIFIERS["Shift"] else text
        # The editing keys mean something to a page only when the browser is told so.
        edit = {"a": ["selectAll"], "c": ["copy"], "v": ["paste"], "x": ["cut"], "z": ["undo"]}.get(name.lower(), []) if bits == MODIFIERS["ControlOrMeta"] else []
        self.page._send("Input.dispatchKeyEvent", {"type": "keyDown" if said else "rawKeyDown", **event, **({"text": said} if said else {}),
                                                   **({"commands": edit} if edit else {})})
        self.page._send("Input.dispatchKeyEvent", {"type": "keyUp", **event})

    def type(self, text: str, *, delay: float = 0) -> None:
        for letter in text:
            if letter == "\n":
                self.press("Enter")
            elif letter.isascii() and letter.isprintable():
                self.press(letter)
            else:
                self.page._send("Input.insertText", {"text": letter})
            if delay:
                self.page.wait_for_timeout(delay)


# ---- a page ----------------------------------------------------------------------------------------------------

class Page:
    def __init__(self, context: "Context"):
        self.context = context
        link = self._link = context.browser._link
        self._target = link.send("Target.createTarget", {"url": "about:blank", "browserContextId": context.id})["targetId"]
        self._session = link.send("Target.attachToTarget", {"targetId": self._target, "flatten": True})["sessionId"]
        self.main_frame = Frame(self._target, self, None)
        self.mouse, self.keyboard = Mouse(self), Keyboard(self)
        self.video: Video | None = None
        self._handlers: dict[str, list] = {}
        self._loader, self._reached = "", {}          # the document shown now; what each document has reached
        self._shown: set[str] = set()                 # every document this page has shown
        self._responses: dict[str, Response] = {}     # the answer each document came with
        self._asked: dict[str, str] = {}              # request -> its address
        self._closed, self._patience = False, 30000.0
        for event, listener in {"Page.lifecycleEvent": self._lifecycle, "Page.frameNavigated": self._navigated,
                                "Page.frameAttached": self._attached, "Page.javascriptDialogOpening": self._dialog,
                                "Runtime.exceptionThrown": self._thrown, "Runtime.consoleAPICalled": self._console,
                                "Network.requestWillBeSent": self._asking, "Network.responseReceived": self._answered,
                                "Network.loadingFailed": self._failed}.items():
            link.on(self._session, event, listener)
        self._send("Page.enable")
        tree = self._send("Page.getFrameTree")["frameTree"]["frame"]
        self.main_frame.id, self._loader = tree["id"], tree.get("loaderId") or ""
        self._shown.add(self._loader)
        self._send("Page.setLifecycleEventsEnabled", {"enabled": True})
        self._send("Runtime.enable")
        self._send("Network.enable")
        self._send("Emulation.setFocusEmulationEnabled", {"enabled": True})  # a hidden page draws and types like one in front
        options = context.options
        self.viewport_size = dict(options.get("viewport") or {"width": 1280, "height": 720})
        self.set_viewport_size(self.viewport_size)
        if options.get("has_touch"):
            self._send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1})
        if options.get("color_scheme"):
            self.emulate_media(color_scheme=options["color_scheme"])
        if options.get("service_workers") == "block":
            self._send("Network.setBypassServiceWorker", {"bypass": True})
            context.add_init_script("if (navigator.serviceWorker) navigator.serviceWorker.register = async () => { throw new Error('Service workers are switched off here'); };", self)
        for script in context.scripts:
            context.add_init_script(script, self)
        if options.get("record_video_dir"):
            self.video = Video(self, Path(options["record_video_dir"]), options.get("record_video_size") or self.viewport_size)

    # what the browser tells

    def on(self, event: str, handler) -> None:
        self._handlers.setdefault(event, []).append(handler)

    def _tell(self, event: str, value: Any) -> None:
        for handler in self._handlers.get(event, ()):
            handler(value)

    def _lifecycle(self, event: dict) -> None:
        if event.get("frameId") == self.main_frame.id:
            if event["name"] in {"init", "commit"}:
                self._loader = event["loaderId"]
                self._shown.add(self._loader)
                self._reached = {self._loader: self._reached.get(self._loader, set())}
            self._reached.setdefault(event["loaderId"], set()).add(event["name"])

    def _navigated(self, event: dict) -> None:
        frame = event["frame"]
        if frame["id"] == self.main_frame.id:
            self._loader = frame.get("loaderId") or self._loader
            self._shown.add(self._loader)

    def _attached(self, event: dict) -> None:
        self.context.browser._frames[event["frameId"]] = Frame(event["frameId"], self, Frame(event["parentFrameId"], self, None))

    def _dialog(self, event: dict) -> None:
        # A dialog stops the page until somebody answers. Nobody is here: it is closed unanswered. Only "Leave this page?" gets
        # a yes, as with Playwright: it comes when the caller itself leaves or opens the page again.
        self._link.post("Page.handleJavaScriptDialog", {"accept": event.get("type") == "beforeunload"}, self._session)

    def _thrown(self, event: dict) -> None:
        self._tell("pageerror", _script_error(event.get("exceptionDetails") or {}))

    def _console(self, event: dict) -> None:
        words = " ".join(str(row.get("value", row.get("description", ""))) for row in event.get("args") or [])
        self._tell("console", type("ConsoleMessage", (), {"type": event.get("type"), "text": words})())

    def _asking(self, event: dict) -> None:
        self._asked[event["requestId"]] = event["request"]["url"]

    def _answered(self, event: dict) -> None:
        said, document = event.get("response") or {}, event.get("type") == "Document"
        frame = self.main_frame if event.get("frameId") == self.main_frame.id else self.context.browser._frames.get(event.get("frameId"))
        response = Response(int(said.get("status") or 0), said.get("url") or "", Request(said.get("url") or "", kind=event.get("type") or "", frame=frame), frame)
        if document and frame == self.main_frame:
            self._responses = {**dict(list(self._responses.items())[-4:]), event.get("loaderId"): response}
        self._tell("response", response)

    def _failed(self, event: dict) -> None:
        self._tell("requestfailed", Request(self._asked.get(event["requestId"], ""), kind=event.get("type") or ""))

    # going somewhere

    def _send(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        return self._link.send(method, params, self._session, timeout)

    def set_default_timeout(self, timeout: float) -> None:
        self._patience = timeout

    def _patient(self, timeout: float | None) -> float:
        return self._patience if timeout is None else timeout

    @property
    def url(self) -> str:
        """Where the page is, as the browser says it: the page itself has no say in it."""
        frame = self._send("Page.getFrameTree")["frameTree"]["frame"]
        return frame["url"] + frame.get("urlFragment", "")

    def is_closed(self) -> bool:
        return self._closed or not self._link.open

    def _until(self, loader: str, state: str, end: float) -> None:
        """Wait for this document, or for the one it forwarded to. The browser says where it goes before it says that the
        document is there; until then the page shown is still the one before."""
        wanted = STATES[state]
        while not (loader in self._shown and (wanted == "commit" or wanted in self._reached.get(self._loader, ()))):
            left = end - time.monotonic()
            if left <= 0:
                raise PageTimeout("The page did not finish loading in time.")
            self._link.read(min(left, 0.5))

    def goto(self, url: str, *, wait_until: str = "load", timeout: float | None = None) -> Response | None:
        end = time.monotonic() + self._patient(timeout) / 1000
        answer = self._send("Page.navigate", {"url": url}, self._patient(timeout) / 1000)
        if answer.get("errorText"):
            raise BrowserError(f"{answer['errorText']} at {url}")
        loader = answer.get("loaderId")
        if not loader:
            return None  # another place in the same document
        self._until(loader, wait_until, end)
        return self._responses.get(loader)

    def reload(self, *, wait_until: str = "load", timeout: float | None = None) -> Response | None:
        end, before = time.monotonic() + self._patient(timeout) / 1000, self._loader
        self._send("Page.reload", {}, self._patient(timeout) / 1000)
        while self._loader == before:
            if time.monotonic() >= end:
                raise PageTimeout("The page did not load again in time.")
            self._link.read(0.2)
        loader = self._loader
        self._until(loader, wait_until, end)
        return self._responses.get(loader)

    def set_content(self, html: str, *, wait_until: str = "load", timeout: float | None = None) -> None:
        end = time.monotonic() + self._patient(timeout) / 1000
        self._reached = {}
        self.evaluate("html => { document.open(); document.write(html); document.close(); }", html)
        self._until(self._loader, wait_until, end)

    def add_style_tag(self, *, content: str) -> None:
        self.evaluate("css => { document.head.append(Object.assign(document.createElement('style'), {textContent: css})); }", content)

    def wait_for_load_state(self, state: str = "load", *, timeout: float | None = None) -> None:
        self._until(self._loader, state, time.monotonic() + self._patient(timeout) / 1000)

    def wait_for_timeout(self, milliseconds: float) -> None:
        self._link.rest(milliseconds / 1000)

    def wait_for_selector(self, selector: str, *, state: str = "visible", timeout: float | None = None) -> None:
        self.locator(selector).wait_for(state=state, timeout=self._patient(timeout))

    def wait_for_function(self, script: str, arg: Any = None, *, timeout: float | None = None, **_: Any) -> Any:
        end = time.monotonic() + self._patient(timeout) / 1000
        while True:
            try:
                if found := self.evaluate(script, arg):
                    return found
            except (PageTimeout, ScriptError):
                raise
            except BrowserError:
                if not self._link.open:
                    raise  # otherwise the page is on its way to the next one
            if time.monotonic() >= end:
                raise PageTimeout("The page did not become ready in time.")
            self.wait_for_timeout(80)

    # asking the page

    def _object(self, script: str, arg: Any, timeout: float) -> dict:
        """What ``script`` (an expression, or a function of ``arg``) gives, as the browser's own reference."""
        asked = {"returnByValue": False, "awaitPromise": True, "userGesture": True}
        answer = self._send("Runtime.evaluate", {"expression": f"({script}\n)", **asked}, timeout)
        if ((answer.get("exceptionDetails") or {}).get("exception") or {}).get("className") == "SyntaxError":
            answer = self._send("Runtime.evaluate", {"expression": script, **asked}, timeout)
        found = _result(answer)
        if found.get("type") == "function":
            found = _result(self._send("Runtime.callFunctionOn", {"functionDeclaration": "function (arg) { return this(arg); }", "objectId": found["objectId"],
                                                                  "arguments": [{"value": arg}], **asked}, timeout))
        return found

    def _call(self, function: str, identity: str, arguments: list, timeout: float = 60) -> Any:
        return _value(_result(self._send("Runtime.callFunctionOn", {"functionDeclaration": function, "objectId": identity, "awaitPromise": True,
                                                                    "arguments": [{"value": row} for row in arguments], "returnByValue": True}, timeout)))

    def evaluate(self, script: str, arg: Any = None, *, timeout: float = 60) -> Any:
        found = self._object(script, arg, timeout)
        if not found.get("objectId"):
            return _value(found)
        try:
            return self._call("function () { return this; }", found["objectId"], [], timeout)
        finally:
            self._link.post("Runtime.releaseObject", {"objectId": found["objectId"]}, self._session)

    def evaluate_handle(self, script: str, arg: Any = None) -> JSHandle:
        found = self._object(script, arg, 60)
        return JSHandle(self, found.get("objectId") or "", element=found.get("subtype") == "node")

    def title(self) -> str:
        return str(self.evaluate("document.title") or "")

    # using it

    def locator(self, selector: str) -> Locator:
        return Locator(self, {"text": selector[5:], "exact": False} if selector.startswith("text=") else {"css": selector})

    def get_by_text(self, text: str, *, exact: bool = False) -> Locator:
        return Locator(self, {"text": text, "exact": exact})

    def get_by_role(self, role: str, *, name: str | None = None, exact: bool = False) -> Locator:
        return Locator(self, {"role": role, "name": name, "exact": exact})

    def click(self, selector: str, *, timeout: float | None = None) -> None:
        self.locator(selector).click(timeout=self._patient(timeout))

    def fill(self, selector: str, value: str, *, timeout: float | None = None) -> None:
        self.locator(selector).fill(value, timeout=self._patient(timeout))

    def add_init_script(self, script: str) -> None:
        self.context.add_init_script(script, self)

    def route(self, pattern: str, handler) -> None:
        self.context.route(pattern, handler)

    def unroute(self, pattern: str, handler) -> None:
        self.context.unroute(pattern, handler)

    def set_viewport_size(self, size: dict) -> None:
        self.viewport_size = {"width": int(size["width"]), "height": int(size["height"])}
        self._send("Emulation.setDeviceMetricsOverride", {**self.viewport_size, "deviceScaleFactor": self.context.options.get("device_scale_factor") or 1,
                                                          "mobile": bool(self.context.options.get("is_mobile"))})

    def emulate_media(self, *, color_scheme: str) -> None:
        self._send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": color_scheme}]})

    def _picture(self, path: str | None, timeout: float | None, clip: dict | None) -> bytes:
        data = self._send("Page.captureScreenshot", {"format": "png", **({"clip": clip, "captureBeyondViewport": True} if clip else {})},
                          max(self._patient(timeout) / 1000, 0.1)).get("data")
        if not data:
            raise BrowserError("The browser made no picture of the page.")
        pixels = base64.b64decode(data)
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(pixels)
        return pixels

    def screenshot(self, *, path: str | None = None, type: str = "png", full_page: bool = False, clip: dict | None = None,
                   timeout: float | None = None) -> bytes:
        if clip:
            clip = {**clip, "scale": 1, **self.evaluate("([x, y]) => ({x: x + scrollX, y: y + scrollY})", [clip["x"], clip["y"]])}
        elif full_page:
            size = self._send("Page.getLayoutMetrics")["cssContentSize"]
            clip = {"x": 0, "y": 0, "width": math.ceil(size["width"]), "height": min(math.ceil(size["height"]), 16384), "scale": 1}
        return self._picture(path, timeout, clip)

    def close(self) -> None:
        if self._closed:
            return
        try:
            if self.video:
                self.video._finish()
        finally:
            self._closed = True
            self._link.forget(self._session)
            if self in self.context.pages:
                self.context.pages.remove(self)
            try:
                self._link.send("Target.closeTarget", {"targetId": self._target})
            except BrowserError:
                pass  # already gone


class ScriptError(BrowserError):
    """The page's own code failed."""


def _script_error(details: dict) -> ScriptError:
    said = str((details.get("exception") or {}).get("description") or (details.get("exception") or {}).get("value") or details.get("text") or "")
    return ScriptError(re.sub(r"^(?:Uncaught )?Error: ", "", said.split("\n    at ")[0])[:600] or "The page's code failed.")


def _result(answer: dict) -> dict:
    if answer.get("exceptionDetails"):
        raise _script_error(answer["exceptionDetails"])
    return answer.get("result") or {}


def _value(found: dict) -> Any:
    odd = found.get("unserializableValue")
    if odd is not None:
        return {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0": -0.0}.get(odd, odd)
    return found.get("value")


class Popup:
    """A window that a page opened."""

    def __init__(self, link: _Link, identity: str):
        self._link, self._target = link, identity
        self.main_frame = Frame(identity, self, None)

    @property
    def url(self) -> str:
        return self._link.send("Target.getTargetInfo", {"targetId": self._target})["targetInfo"]["url"]

    def close(self) -> None:
        self._link.post("Target.closeTarget", {"targetId": self._target})


# ---- a film of a page ------------------------------------------------------------------------------------------

# The same browser makes the film: a page of its own draws each picture as it arrives and records what it draws.
FILM = r"""async ([width, height, bits]) => {
  const canvas = document.body.appendChild(Object.assign(document.createElement('canvas'), {width, height}));
  const pen = canvas.getContext('2d'); pen.fillStyle = '#fff'; pen.fillRect(0, 0, width, height);
  const kind = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'].find(row => MediaRecorder.isTypeSupported(row));
  const recorder = new MediaRecorder(canvas.captureStream(30), {mimeType: kind, videoBitsPerSecond: bits});
  const parts = []; let shown = null;
  recorder.ondataavailable = event => event.data.size && parts.push(event.data);
  const draw = () => { if (shown) pen.drawImage(shown, 0, 0, width, height); };
  const steady = setInterval(draw, 100);  // a page that stands still still takes time in the film
  window.film = {
    async show(data) { const next = await createImageBitmap(await (await fetch('data:image/jpeg;base64,' + data)).blob()); const old = shown; shown = next; draw(); if (old) old.close(); },
    async end() { clearInterval(steady); draw(); await new Promise(done => setTimeout(done, 80));
      await new Promise(done => { recorder.onstop = done; recorder.stop(); }); this.data = new Blob(parts); return this.data.size; },
    read(from, to) { return new Promise((done, fail) => { const reader = new FileReader(); reader.onload = () => done(reader.result.split(',')[1] || ''); reader.onerror = () => fail(reader.error);
      reader.readAsDataURL(this.data.slice(from, to)); }); },
  };
  await new Promise(done => { recorder.onstart = done; recorder.start(1000); });
}"""


class Video:
    def __init__(self, page: Page, folder: Path, size: dict):
        folder.mkdir(parents=True, exist_ok=True)
        self._page, self._path, self.last_picture = page, folder / f"{secrets.token_hex(12)}.webm", ""
        # A film has even sides, and pictures arrive no larger than it is.
        width, height = (max(2, int(size[side]) // 2 * 2) for side in ("width", "height"))
        self._film = page.context.browser.new_context(viewport={"width": width, "height": height}).new_page()
        self._film.evaluate(FILM, [width, height, max(2_500_000, width * height * 4)])
        page._link.on(page._session, "Page.screencastFrame", self._picture)
        page._send("Page.startScreencast", {"format": "jpeg", "quality": 85, "maxWidth": width, "maxHeight": height, "everyNthFrame": 1})

    def _picture(self, event: dict) -> None:
        self.last_picture = event["data"]
        self._page._link.post("Page.screencastFrameAck", {"sessionId": event["sessionId"]}, self._page._session)
        self._page._link.post("Runtime.evaluate", {"expression": f"film.show('{event['data']}')"}, self._film._session)

    def _finish(self) -> None:
        try:
            self._page._send("Page.stopScreencast")
            size = self._film.evaluate("film.end()")
            with self._path.open("wb") as out:
                for start in range(0, int(size or 0), 1 << 20):
                    out.write(base64.b64decode(self._film.evaluate("([from, to]) => film.read(from, to)", [start, start + (1 << 20)])))
            if not size:
                raise BrowserError("The browser made no film of the page.")
        finally:
            self._film.context.close()

    def last_frame(self, path: Path) -> None:
        """What the film ends on, as a picture."""
        from io import BytesIO
        from PIL import Image
        if self.last_picture:
            with Image.open(BytesIO(base64.b64decode(self.last_picture))) as image:
                image.save(path)

    def path(self) -> str:
        if not self._page._closed:
            raise BrowserError("The film is ready once its page is closed.")
        return str(self._path)


# ---- a private window ------------------------------------------------------------------------------------------

class _Requests:
    """A request made for a context by Neyvia itself. What the answer sets as a cookie, the context's pages have."""

    def __init__(self, context: "Context"):
        self.context = context

    def post(self, url: str, *, data: Any = None, headers: dict | None = None, timeout: float = 30000) -> Response:
        from http.cookies import SimpleCookie
        from .local_caller import open_local
        body = data if isinstance(data, bytes) else data.encode() if isinstance(data, str) else json.dumps(data if data is not None else {}).encode()
        asked = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
        try:
            with open_local(asked, timeout=timeout / 1000) as answer:
                status, said = answer.status, answer.headers.get_all("Set-Cookie") or []
                answer.read(1 << 20)
        except urllib.error.HTTPError as error:
            status, said = error.code, []
            error.close()
        cookies = [{"name": name, "value": row.value, "url": url, "path": row["path"] or "/", "httpOnly": bool(row["httponly"]),
                    **({"sameSite": row["samesite"].capitalize()} if row["samesite"] else {})}
                   for line in said for name, row in SimpleCookie(line).items()]
        if cookies:
            self.context.add_cookies(cookies)
        return Response(status, url, Request(url, method="POST"), None)


class Context:
    def __init__(self, browser: "Browser", options: dict):
        self.browser, self.options = browser, options
        self.pages: list[Page] = []
        self.routes: list[tuple[re.Pattern, Any, str]] = []
        self.scripts: list[str] = []
        self.request = _Requests(self)
        # "web_sockets": False shuts them for every page, frame, worker and new window of this context: no request handler
        # sees them, so they are sent to a proxy that is not there, and only they.
        shut = {} if options.get("web_sockets", True) else {"proxyServer": "http://127.0.0.1:1", "proxyBypassList": "<-loopback>;http://*;https://*"}
        self.id = browser._link.send("Target.createBrowserContext", {"disposeOnDetach": True, **shut})["browserContextId"]
        browser._link.send("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": self.id})
        browser.contexts.append(self)

    def new_page(self) -> Page:
        page = Page(self)
        self.pages.append(page)
        return page

    def route(self, pattern: str, handler) -> None:
        self.browser._hold_requests()
        self.routes.append((_address_pattern(pattern), handler, pattern))

    def unroute(self, pattern: str, handler) -> None:
        self.routes = [row for row in self.routes if not (row[2] == pattern and row[1] == handler)]

    def add_init_script(self, script: str, page: Page | None = None) -> None:
        if page is None:
            self.scripts.append(script)
        for row in [page] if page else self.pages:
            row._send("Page.addScriptToEvaluateOnNewDocument", {"source": script})

    def add_cookies(self, cookies: list[dict]) -> None:
        self.browser._link.send("Storage.setCookies", {"cookies": cookies, "browserContextId": self.id})

    def new_cdp_session(self, page: Page) -> CDPSession:
        link = self.browser._link
        return CDPSession(link, link.send("Target.attachToTarget", {"targetId": page._target, "flatten": True})["sessionId"])

    def close(self) -> None:
        if self not in self.browser.contexts:
            return
        try:
            for page in list(self.pages):
                page.close()
        finally:
            if self in self.browser.contexts:
                self.browser.contexts.remove(self)
            try:
                self.browser._link.send("Target.disposeBrowserContext", {"browserContextId": self.id})
            except BrowserError:
                pass  # already gone


# ---- the browser -----------------------------------------------------------------------------------------------

PROFILE = "neyvia-pages-"
_LIVE: "weakref.WeakSet[Browser]" = weakref.WeakSet()


@atexit.register
def _end_all() -> None:
    for browser in list(_LIVE):
        browser.kill()


def _end_left_behind() -> None:
    """End the hidden browsers of a Neyvia that was itself ended from outside, and remove their empty profiles."""
    import psutil
    for folder in Path(tempfile.gettempdir()).glob(PROFILE + "*"):
        try:
            owner, born, browser = json.loads((folder / "owner.json").read_text(encoding="utf-8"))
            if psutil.pid_exists(owner) and abs(psutil.Process(owner).create_time() - born) < 2:
                continue
            if psutil.pid_exists(browser) and any(str(folder) in part for part in psutil.Process(browser).cmdline()):
                psutil.Process(browser).kill()
                time.sleep(0.2)
        except (OSError, ValueError, TypeError, psutil.Error):
            continue
        shutil.rmtree(folder, ignore_errors=True)


class Browser:
    engine = "installed-browser"

    def __init__(self, executable: str | None = None, arguments: tuple[str, ...] = (), environment: dict[str, str] | None = None):
        import psutil
        from .chrome_environment import _PRIVATE_ENV
        _end_left_behind()
        environment = {name: value for name, value in (environment or os.environ).items() if not _PRIVATE_ENV.search(name)}
        self._held = chromium_browser(executable=executable, prefix=PROFILE, message_size=256 << 20, environment=environment, arguments=(
            "--mute-audio", "--hide-scrollbars", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows", *arguments))
        self.process, socket, profile = self._held.__enter__()
        _LIVE.add(self)
        try:
            (Path(profile) / "owner.json").write_text(json.dumps([os.getpid(), psutil.Process().create_time(), self.process.pid]), encoding="utf-8")
            self._link = _Link(socket)
            self.contexts: list[Context] = []
            self._frames: dict[str, Frame] = {}
            self._holding = False
            self._trace: list[str] = []
            self._traced = ""
            self._link.on("", "Target.targetCreated", self._opened)
            self._link.send("Target.setDiscoverTargets", {"discover": True})
        except BaseException:
            self.close()
            raise

    def is_connected(self) -> bool:
        return self._link.alive() and self.process.poll() is None

    def new_context(self, **options: Any) -> Context:
        return Context(self, options)

    def new_page(self, **options: Any) -> Page:
        context = self.new_context(**options)
        page = context.new_page()
        end = page.close
        page.close = lambda: (end(), context.close())[0]
        return page

    def new_browser_cdp_session(self) -> CDPSession:
        return CDPSession(self._link, self._link.send("Target.attachToBrowserTarget")["sessionId"])

    # requests

    def _hold_requests(self) -> None:
        if not self._holding:
            self._holding = True
            self._link.on("", "Fetch.requestPaused", self._paused)
            self._link.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})  # said to the browser, so it holds for every page

    def _opened(self, event: dict) -> None:
        """A window that a page opened itself."""
        info = event["targetInfo"]
        if info.get("type") != "page" or not info.get("openerId"):
            return
        opener = next((page for context in self.contexts for page in context.pages if page._target == info["openerId"]), None)
        if opener:
            popup = Popup(self._link, info["targetId"])
            popup.context = opener.context
            self._frames[info["targetId"]] = popup.main_frame
            opener._tell("popup", popup)

    def _whose(self, identity: str) -> tuple[list[Context], Frame | None]:
        """The context a frame belongs to, and the frame. Of one nobody knows every context is asked."""
        for context in self.contexts:
            for page in context.pages:
                if identity == page.main_frame.id:
                    return [context], page.main_frame
        if frame := self._frames.get(identity):
            return [frame.page.context], frame
        try:
            info = self._link.send("Target.getTargetInfo", {"targetId": identity}, timeout=5)["targetInfo"]
        except (BrowserError, KeyError):
            return list(self.contexts), None
        return [row for row in self.contexts if row.id == info.get("browserContextId")] or list(self.contexts), None

    def _paused(self, event: dict) -> None:
        asked = event.get("request") or {}
        contexts, frame = self._whose(str(event.get("frameId") or ""))
        request = Request(str(asked.get("url") or ""), method=asked.get("method") or "GET", kind=event.get("resourceType") or "",
                          headers=asked.get("headers"), frame=frame, redirected=bool(event.get("redirectedRequestId")))
        verdicts = []
        for context in contexts:
            for pattern, handler, _ in reversed(context.routes):
                if not pattern.match(request.url):
                    continue
                route = Route(request)
                try:
                    handler(route)
                except Exception:  # noqa: BLE001 - a rule that cannot answer lets nothing through
                    route.abort()
                if route.verdict:
                    verdicts.append(route.verdict)
                    break
        method, params = min(verdicts, key=lambda row: ("Fetch.failRequest", "Fetch.fulfillRequest", "Fetch.continueRequest").index(row[0]),
                             default=("Fetch.continueRequest", {}))
        self._link.post(method, {"requestId": event["requestId"], **params})

    # the browser's own record of what it drew and when

    def start_tracing(self, *, page: Page | None = None, screenshots: bool = False, categories: list[str] | None = None) -> None:
        wanted = [*(categories or ["devtools.timeline"]), *(["disabled-by-default-devtools.screenshot"] if screenshots else [])]
        self._traced = page._session if page else ""  # the pictures of a page come only when the page is asked
        self._trace.clear()
        self._link.on(self._traced, "Tracing.tracingComplete", lambda event: self._trace.append(event.get("stream") or ""))
        self._link.send("Tracing.start", {"transferMode": "ReturnAsStream", "traceConfig": {"excludedCategories": ["*"], "includedCategories": sorted(set(wanted))}}, self._traced)

    def stop_tracing(self) -> bytes:
        self._link.send("Tracing.end", {}, self._traced)
        end = time.monotonic() + 60
        while not self._trace:
            if time.monotonic() >= end:
                raise PageTimeout("The browser did not hand over its recording in time.")
            self._link.read(0.5)
        parts, stream = [], self._trace.pop()
        while True:
            part = self._link.send("IO.read", {"handle": stream, "size": 1 << 20}, self._traced, 60)
            parts.append(base64.b64decode(part["data"]) if part.get("base64Encoded") else part["data"].encode())
            if part.get("eof"):
                break
        self._link.send("IO.close", {"handle": stream}, self._traced)
        return b"".join(parts)

    # the end

    def kill(self) -> None:
        """End it from wherever: its owner's thread may be gone."""
        if self.process.poll() is None:
            self.process.kill()
        held, self._held = self._held, None
        if held:
            try:
                held.__exit__(None, None, None)
            except Exception:  # noqa: BLE001 - the browser is gone either way
                pass

    def close(self) -> None:
        _LIVE.discard(self)
        held, self._held = self._held, None
        if held:
            held.__exit__(None, None, None)


class _Chromium:
    executable_path = ""
    makes_profile = True  # an empty one outside every project, gone when the browser closes

    def launch(self, *, executable_path: str | None = None, args: Any = (), env: dict[str, str] | None = None, **_: Any) -> Browser:
        # Which browser is the finder's choice: a "channel" names one product, and this computer may have another.
        return Browser(executable_path, tuple(args or ()), env)

    def launch_persistent_context(self, _profile: str, **options: Any) -> Context:
        """A window that ends its browser when it closes. The profile is always a new empty one."""
        browser = self.launch(**options)
        context = browser.new_context()
        context.close = browser.close
        return context

    def connect_over_cdp(self, *_: Any, **__: Any) -> Browser:
        raise BrowserError("This Neyvia has no Playwright, so it cannot steer that browser. Use browser.open instead.")


class _Installed:
    """What sync_playwright() gives, without Playwright."""

    def __init__(self) -> None:
        self.chromium = _Chromium()

    def __enter__(self) -> "_Installed":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def start(self) -> "_Installed":
        return self

    def stop(self) -> None:
        pass


def installed_playwright() -> _Installed:
    """The browser this computer has, whether Playwright is there or not."""
    return _Installed()


def sync_playwright() -> Any:
    """Playwright where a developer has it, else the browser this computer has."""
    try:
        if importlib.util.find_spec("playwright") is None:
            return _Installed()
    except ValueError:  # loaded in an unusual way, but there
        pass
    try:
        from playwright.sync_api import sync_playwright as playwright
    except ImportError:
        return _Installed()
    return playwright()
