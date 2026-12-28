"""Functions preloaded into Neyvia's Python kernel (see kernel_repl.py).

Web design in the kernel: ``page()`` renders a URL, file or HTML string in headless Chromium, then ``.screenshot()``,
``.layout()``, ``.contrast()`` (WCAG ratios of every visible text run against its effective background) and
``.overflow()`` measure it; ``image_diff()`` compares two renders; ``show()`` attaches an image to the cell result.
Sub-agents as functions: ``agent(prompt)`` starts a Neyvia chat (Codex, Claude Code or the native runtime) through
the tool host and returns its reply; ``agents([...])`` runs several in parallel. ``bash()`` runs one command.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .subprocess_utils import POWERSHELL_UTF8

_browser = {"playwright": None, "browser": None, "kernel": None, "shots": 0}

CONTRAST_JS = r"""
(opts) => {
  const parse = c => { const m = String(c || '').match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(',').map(s => parseFloat(s)); return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1}; };
  const chan = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  const lum = c => 0.2126 * chan(c.r) + 0.7152 * chan(c.g) + 0.0722 * chan(c.b);
  const blend = (top, bottom) => ({r: top.r * top.a + bottom.r * (1 - top.a), g: top.g * top.a + bottom.g * (1 - top.a),
                                   b: top.b * top.a + bottom.b * (1 - top.a), a: 1});
  const white = {r: 255, g: 255, b: 255, a: 1};
  const bgOf = el => {
    let acc = null, node = el;
    while (node && node.nodeType === 1) {
      const cs = getComputedStyle(node);
      const c = parse(cs.backgroundColor);
      if (c && c.a > 0) { acc = acc ? blend(acc, c) : c; if (acc.a >= 0.999) return acc; }
      if (cs.backgroundImage && cs.backgroundImage !== 'none') return null;
      node = node.parentElement;
    }
    return acc ? blend(acc, white) : white;
  };
  const sel = el => {
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 3) {
      let part = node.tagName.toLowerCase();
      if (node.id) { parts.unshift(part + '#' + node.id); break; }
      const cls = (node.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean)[0];
      if (cls) part += '.' + cls;
      const siblings = node.parentElement ? Array.from(node.parentElement.children).filter(c => c.tagName === node.tagName) : [];
      if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(' > ');
  };
  const issues = [], seen = new Set();
  let checked = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const t = walker.currentNode;
    if (!t.textContent.trim()) continue;
    const el = t.parentElement;
    if (!el || seen.has(el)) continue;
    seen.add(el);
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || parseFloat(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const fg = parse(cs.color);
    if (!fg) continue;
    const bg = bgOf(el);
    if (!bg) continue;
    const fgc = fg.a < 1 ? blend(fg, bg) : fg;
    const l1 = lum(fgc), l2 = lum(bg);
    const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    const px = parseFloat(cs.fontSize);
    const bold = parseInt(cs.fontWeight) >= 700;
    const large = px >= 24 || (px >= 18.66 && bold);
    const required = large ? opts.large : opts.normal;
    checked++;
    if (ratio < required) issues.push({selector: sel(el), text: t.textContent.trim().slice(0, 60), fg: cs.color,
      bg: 'rgb(' + Math.round(bg.r) + ', ' + Math.round(bg.g) + ', ' + Math.round(bg.b) + ')', ratio: Math.round(ratio * 100) / 100,
      fontPx: px, bold, required, x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height)});
  }
  issues.sort((a, b) => a.ratio - b.ratio);
  return {checked, issues: issues.slice(0, opts.limit)};
}
"""

LAYOUT_JS = r"""
(opts) => {
  const out = [];
  const nodes = document.querySelectorAll(opts.selector);
  for (const el of nodes) {
    if (out.length >= opts.limit) break;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (opts.visibleOnly && (r.width === 0 || r.height === 0 || cs.visibility === 'hidden' || cs.display === 'none')) continue;
    out.push({tag: el.tagName.toLowerCase(), id: el.id || null, class: (el.getAttribute('class') || '').trim().slice(0, 80) || null,
      x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height),
      fontPx: parseFloat(cs.fontSize), color: cs.color, background: cs.backgroundColor,
      text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 60) || null});
  }
  return out;
}
"""

OVERFLOW_JS = r"""
() => {
  const doc = document.documentElement;
  const offenders = [];
  for (const el of document.body.querySelectorAll('*')) {
    const r = el.getBoundingClientRect();
    if (r.right > doc.clientWidth + 1 && r.width > 0) {
      offenders.push({tag: el.tagName.toLowerCase(), id: el.id || null, class: (el.getAttribute('class') || '').trim().slice(0, 60) || null,
                      right: Math.round(r.right), width: Math.round(r.width)});
      if (offenders.length >= 25) break;
    }
  }
  return {viewportWidth: doc.clientWidth, scrollWidth: doc.scrollWidth, horizontalScroll: doc.scrollWidth > doc.clientWidth + 1, offenders};
}
"""


def _kernel():
    return _browser["kernel"]


def _out_dir():
    kernel = _kernel()
    return Path(kernel.out_dir if kernel else os.getcwd())


def _register_image(path):
    kernel = _kernel()
    if kernel is not None:
        kernel.module.__dict__.setdefault("__neyvia_images__", []).append(str(path))
    return str(path)


def _shared_playwright():
    """The kernel's one sync Playwright. A second sync_playwright().start() on the same thread fails with "using
    Playwright Sync API inside the asyncio loop" (the first one's loop counts as running), which broke every browser
    cell once a helper or an earlier cell had started one (11 Nov, Cyberpunk mods chat). stop() keeps it for the next
    cell; the kernel stops it at shutdown."""
    if _browser["playwright"] is None:
        playwright = _REAL_SYNC_PLAYWRIGHT[0]().start()
        _browser["stop"] = playwright.stop
        playwright.stop = lambda *args: None
        _browser["playwright"] = playwright
    return _browser["playwright"]


class _SharedPlaywrightManager:
    """What sync_playwright() returns inside a kernel: start() and `with` both hand out the shared instance."""

    def start(self):
        return _shared_playwright()

    def __enter__(self):
        return _shared_playwright()

    def __exit__(self, *args):
        return False


_REAL_SYNC_PLAYWRIGHT = []


def _patch_sync_api(module):
    if getattr(module, "sync_playwright", None) is not None and not _REAL_SYNC_PLAYWRIGHT:
        _REAL_SYNC_PLAYWRIGHT.append(module.sync_playwright)
        module.sync_playwright = lambda: _SharedPlaywrightManager()


class _PlaywrightPatcher:
    """Patch playwright.sync_api when a cell first imports it (importing it up front costs half a second per kernel)."""

    def find_spec(self, name, path=None, target=None):
        if name != "playwright.sync_api":
            return None
        import importlib.util
        sys.meta_path.remove(self)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return spec
        loader = spec.loader
        original = loader.exec_module

        def exec_module(module):
            original(module)
            _patch_sync_api(module)

        loader.exec_module = exec_module
        return spec


def _install_playwright_patch():
    if "playwright.sync_api" in sys.modules:
        _patch_sync_api(sys.modules["playwright.sync_api"])
    elif not any(isinstance(finder, _PlaywrightPatcher) for finder in sys.meta_path):
        sys.meta_path.insert(0, _PlaywrightPatcher())


def _ensure_browser():
    if _browser["browser"] is not None and _browser["browser"].is_connected():
        return _browser["browser"]
    if _browser["playwright"] is None:
        try:
            import playwright.sync_api  # noqa: F401  (the import hook keeps one shared instance)
        except ImportError:  # an installed Neyvia brings none: the browser this computer has draws the page
            from grant_agent.installed_browser import installed_playwright
            _browser["browser"] = installed_playwright().chromium.launch()
            return _browser["browser"]
        _install_playwright_patch()
        _shared_playwright()
    try:
        _browser["browser"] = _browser["playwright"].chromium.launch(headless=True)
    except Exception as exc:
        # The Python package may expect a browser build that was never downloaded while another build of
        # Chromium is already present (Neyvia's browser tools, Node Playwright): reuse it instead of downloading.
        if "Executable doesn't exist" not in str(exc):
            raise
        executable = _installed_chromium()
        if executable is None:
            raise
        _browser["browser"] = _browser["playwright"].chromium.launch(headless=True, executable_path=str(executable))
    return _browser["browser"]


def _installed_chromium():
    env = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    if env and Path(env).is_file():
        return Path(env)
    named = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")  # unset names no folder: Path("") would be the project's
    roots = [*([Path(named)] if named else []), Path.home() / "AppData" / "Local" / "ms-playwright",
             Path.home() / ".cache" / "ms-playwright", Path.home() / "Library" / "Caches" / "ms-playwright"]
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in ("chromium_headless_shell-*/*/chrome-headless-shell*", "chromium-*/*/chrome.exe", "chromium-*/*/chrome",
                        "chromium-*/*/Chromium.app/Contents/MacOS/Chromium"):
            found.extend(path for path in root.glob(pattern) if path.is_file())
    return max(found, key=lambda path: path.stat().st_mtime) if found else None


class Page:
    """A rendered page in headless Chromium: screenshot, measure, interact, iterate."""

    def __init__(self, target, *, width=1280, height=800, device_scale=1, wait="load", timeout=30000, color_scheme=None):
        self.target = target
        self.context = _ensure_browser().new_context(viewport={"width": width, "height": height}, device_scale_factor=device_scale,
                                                     color_scheme=color_scheme)
        self.page = self.context.new_page()
        self.page.set_default_timeout(timeout)
        self.console = []
        self.page.on("console", lambda message: self.console.append({"type": message.type, "text": message.text[:500]}))
        self.page.on("pageerror", lambda error: self.console.append({"type": "pageerror", "text": str(error)[:500]}))
        self.goto(target, wait=wait)

    def goto(self, target, *, wait="load"):
        target = str(target)
        if re.search(r"<\s*(!doctype|html|body|div|main|section)", target, re.IGNORECASE) and "\n" in target or target.lstrip().startswith("<"):
            self.page.set_content(target, wait_until=wait)
        elif re.match(r"^[a-z]+://", target):
            self.page.goto(target, wait_until=wait)
        else:
            self.page.goto(Path(target).resolve().as_uri(), wait_until=wait)
        return self

    def resize(self, width, height):
        self.page.set_viewport_size({"width": width, "height": height})
        return self

    def screenshot(self, path=None, *, full_page=False, clip=None, label=None):
        _browser["shots"] += 1
        kernel = _kernel()
        cell = kernel.cells if kernel else 0
        path = Path(path) if path else _out_dir() / f"cell-{cell}-{label or 'page'}-{_browser['shots']}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=full_page, clip=clip)
        return _register_image(path)

    def layout(self, selector="body *", *, visible_only=True, limit=400):
        return self.page.evaluate(LAYOUT_JS, {"selector": selector, "visibleOnly": visible_only, "limit": limit})

    def contrast(self, *, normal=4.5, large=3.0, limit=60):
        return self.page.evaluate(CONTRAST_JS, {"normal": normal, "large": large, "limit": limit})

    def overflow(self):
        return self.page.evaluate(OVERFLOW_JS)

    def audit(self):
        """Contrast, overflow and console errors in one call."""
        contrast = self.contrast()
        overflow = self.overflow()
        errors = [row for row in self.console if row["type"] in {"error", "pageerror"}]
        return {"contrastIssues": len(contrast["issues"]), "contrastChecked": contrast["checked"], "worst": contrast["issues"][:5],
                "horizontalScroll": overflow["horizontalScroll"], "overflowOffenders": overflow["offenders"][:5], "consoleErrors": errors[:5]}

    def text(self):
        return self.page.evaluate("() => document.body.innerText")

    def evaluate(self, script, *args):
        return self.page.evaluate(script, *args)

    def click(self, selector):
        self.page.click(selector)
        return self

    def type(self, selector, text):
        self.page.fill(selector, text)
        return self

    def set_css(self, css):
        """Inject a style override to try a fix before editing the source."""
        self.page.add_style_tag(content=css)
        return self

    def reload(self):
        self.page.reload()
        return self

    def close(self):
        try:
            self.context.close()
        except Exception:
            pass

    def __repr__(self):
        return f"<Page {str(self.target)[:60]!r} {self.page.viewport_size}>"


def page(target, **options):
    return Page(target, **options)


def contrast_ratio(fg, bg):
    """WCAG contrast ratio of two colours ('#rrggbb', 'rgb(r, g, b)' or (r, g, b))."""
    def parse(value):
        if isinstance(value, (tuple, list)):
            return tuple(float(v) for v in value[:3])
        text = str(value).strip()
        if text.startswith("#"):
            text = text[1:]
            if len(text) == 3:
                text = "".join(ch * 2 for ch in text)
            return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
        match = re.match(r"rgba?\(([^)]+)\)", text)
        if not match:
            raise ValueError(f"Unknown colour {value!r}")
        return tuple(float(part) for part in match.group(1).split(",")[:3])

    def luminance(rgb):
        def channel(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = rgb
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
    l1, l2 = luminance(parse(fg)), luminance(parse(bg))
    return round((max(l1, l2) + 0.05) / (min(l1, l2) + 0.05), 2)


def show(path):
    """Attach an image file to this cell's result so the model can look at it."""
    return _register_image(Path(path).resolve())


def image_diff(a, b, out=None, *, threshold=16):
    """Pixel difference of two images of the same size; writes a highlight image when `out` is given."""
    from PIL import Image, ImageChops
    first, second = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if first.size != second.size:
        second = second.resize(first.size)
    diff = ImageChops.difference(first, second).convert("L").point(lambda v: 255 if v > threshold else 0)
    histogram = diff.histogram()
    different = sum(histogram[1:])
    total = first.size[0] * first.size[1]
    result = {"differentPixels": different, "fraction": round(different / max(1, total), 4), "size": first.size, "bbox": diff.getbbox()}
    if out:
        diff.save(out)
        result["path"] = _register_image(Path(out).resolve())
    return result


def bash(command, *, timeout=120, cwd=None, shell=None):
    """Run one command (PowerShell on Windows unless shell='bash') and return code/stdout/stderr."""
    if shell is None:
        shell = "powershell" if os.name == "nt" else "bash"
    argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_UTF8 + command] if shell == "powershell" else [shell, "-lc", command]
    started = time.perf_counter()
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="console", timeout=timeout, cwd=cwd or os.getcwd())
        return {"code": completed.returncode, "stdout": completed.stdout[-40000:], "stderr": completed.stderr[-10000:],
                "ms": round((time.perf_counter() - started) * 1000)}
    except subprocess.TimeoutExpired as exc:
        return {"code": None, "stdout": (exc.stdout or "")[-40000:] if isinstance(exc.stdout, str) else "", "stderr": f"timed out after {timeout} s",
                "ms": round((time.perf_counter() - started) * 1000)}


def agent(prompt, *, app="neyvia", folder=None, model=None, permission_mode="read-only", wait=True, timeout=900):
    """Spawn a Neyvia chat as a function. Returns {sessionId, runId, state, reply} (reply when wait=True)."""
    kernel = _kernel()
    if kernel is None:
        raise RuntimeError("agent() needs the Neyvia kernel host.")
    started = kernel.host_request("agent.spawn", {"prompt": str(prompt), "app": app, "folder": folder, "model": model,
                                                  "permissionMode": permission_mode, "parentSessionId": kernel.session}, timeout=120)
    if not wait or not started.get("ok", True):
        return started
    return kernel.host_request("agent.wait", {"runId": started.get("runId"), "sessionId": started.get("sessionId"), "timeout": timeout},
                               timeout=timeout + 30)


def agents(prompts, *, timeout=900, **options):
    """Spawn several chats at once and wait for all of them; returns their results in order."""
    handles = [agent(prompt, wait=False, **options) for prompt in prompts]
    kernel = _kernel()
    return [kernel.host_request("agent.wait", {"runId": h.get("runId"), "sessionId": h.get("sessionId"), "timeout": timeout}, timeout=timeout + 30)
            if h.get("ok", True) else h for h in handles]


def install(kernel):
    _browser["kernel"] = kernel
    _install_playwright_patch()
    kernel.module.__dict__.update({
        "page": page, "Page": Page, "contrast_ratio": contrast_ratio, "show": show, "image_diff": image_diff,
        "bash": bash, "agent": agent, "agents": agents, "json": json, "Path": Path, "os": os, "re": re, "time": time,
        "ROOT": Path(kernel.root), "OUT": Path(kernel.out_dir), "SESSION": kernel.session,
        "__neyvia_shutdown__": lambda: shutdown(kernel),  # run on the worker thread, which owns the browser
    })


def shutdown(kernel):
    try:
        if _browser["browser"] is not None:
            _browser["browser"].close()
        if _browser.get("stop") is not None:
            _browser["stop"]()
    except Exception:
        pass
    _browser.update(browser=None, playwright=None, stop=None)
