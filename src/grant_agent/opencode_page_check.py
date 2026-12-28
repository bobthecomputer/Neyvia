"""Look at a web page the way a careful designer would, for agents that cannot (or should not) build their own renderer.

    python -m grant_agent.opencode_page_check index.html [--out DIR]

Renders the page headless at desktop (1280x900) and phone (390x844) width and prints what is wrong as plain text:
horizontal overflow, text boxes that overlap, elements cut off at the right edge, tap targets under 40 px on the phone,
console errors and failed loads, images without alt text, and text that stays invisible after scrolling through
(a reveal animation that never fires). Screenshots are saved for models that can see them. Exit code 0
when nothing is wrong, 1 when something is, 2 when the page could not be rendered.

The OpenCode coach names this command in its rules for design work: in Paul's runs DeepSeek V4.1 Flash spent most of a
design task installing Playwright and Chromium and writing its own screenshot scripts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

SIZES = {"desktop": (1280, 900), "phone": (390, 844)}
# Runs in the page: boxes of visible text blocks and interactive elements, and anything cut off at the right edge.
PROBE = r"""() => {
  const W = document.documentElement.clientWidth;
  // Measure painted boxes, not offscreen rows that a scroll pane clips away.
  const box = el => {
    let {left, right, top, bottom} = el.getBoundingClientRect();
    left = Math.max(0, left); right = Math.min(W, right);
    // Ordinary document content below the fold must still be checked. Only
    // fixed chrome and clipping ancestors limit vertical paint to this view.
    if (getComputedStyle(el).position === 'fixed') { top = Math.max(0, top); bottom = Math.min(innerHeight, bottom); }
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p), r = p.getBoundingClientRect();
      if (/(auto|scroll|hidden|clip)/.test(s.overflowX)) { left = Math.max(left, r.left); right = Math.min(right, r.right); }
      if (/(auto|scroll|hidden|clip)/.test(s.overflowY)) { top = Math.max(top, r.top); bottom = Math.min(bottom, r.bottom); }
    }
    return {left, right, top, bottom, width: Math.max(0, right-left), height: Math.max(0, bottom-top)};
  };
  const modal = [...document.querySelectorAll('[aria-modal=true]')].filter(el => { const r = el.getBoundingClientRect(); return r.right > 0 && r.left < W && r.bottom > 0 && r.top < innerHeight && el.checkVisibility?.({checkOpacity: true, checkVisibilityCSS: true}); }).at(-1);
  const visible = el => { const s = getComputedStyle(el), r = box(el);
    return !el.closest('[inert],[hidden]') && (!modal || modal.contains(el)) &&
      (!el.checkVisibility || el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) &&
      s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05 && r.width > 1 && r.height > 1; };
  // A fully opaque foreground surface is not two pieces of overlapping text.
  // Transparent text-on-text collisions in the same surface still count.
  const paint = document.createElement('canvas').getContext('2d'), alpha = new Map();
  const opaque = color => { if (!alpha.has(color)) { paint.clearRect(0,0,1,1); paint.fillStyle = color; paint.fillRect(0,0,1,1); alpha.set(color, paint.getImageData(0,0,1,1).data[3] >= 250); } return alpha.get(color); };
  const covered = (behind, front, r) => {
    const hit = document.elementFromPoint((r.left+r.right)/2, (r.top+r.bottom)/2);
    for (let p = front; p && !p.contains(behind); p = p.parentElement) {
      const s = getComputedStyle(p), b = box(p);
      if (p.contains(hit) && +s.opacity >= .98 && opaque(s.backgroundColor) && b.left <= r.left && b.right >= r.right && b.top <= r.top && b.bottom >= r.bottom) return true;
    }
    return false;
  };
  const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    (el.classList.length ? '.' + [...el.classList].slice(0, 2).join('.') : '');
  const texts = [...document.querySelectorAll('h1,h2,h3,h4,p,li,a,button,label,span,dt,dd,figcaption,blockquote')]
    .filter(el => visible(el) && el.innerText && el.innerText.trim().length > 1 && ![...el.children].some(c => c.innerText && c.innerText.trim() === el.innerText.trim()))
    .slice(0, 400).map(el => ({ el, r: box(el), name: name(el), text: el.innerText.trim().slice(0, 40) }));
  const overlaps = [];
  for (let i = 0; i < texts.length && overlaps.length < 12; i++) for (let j = i + 1; j < texts.length && overlaps.length < 12; j++) {
    const a = texts[i], b = texts[j];
    if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
    const x = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
    const y = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
    const shared = {left: Math.max(a.r.left,b.r.left), right: Math.min(a.r.right,b.r.right), top: Math.max(a.r.top,b.r.top), bottom: Math.min(a.r.bottom,b.r.bottom)};
    if (x > 4 && y > 4 && x * y > 0.15 * Math.min(a.r.width * a.r.height, b.r.width * b.r.height) && !covered(a.el,b.el,shared) && !covered(b.el,a.el,shared))
      overlaps.push(`${a.name} "${a.text}" overlaps ${b.name} "${b.text}"`);
  }
  // An element inside an ancestor that clips it (a marquee track, an SVG's parts) is not cut off by the page.
  const clipped = el => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const s = getComputedStyle(p); if (/(hidden|clip)/.test(s.overflowX + s.overflow) && p.getBoundingClientRect().right <= W + 2) return true; } return false; };
  const cut = [...document.querySelectorAll('body *')].filter(el => visible(el) && getComputedStyle(el).position !== 'fixed')
    .filter(el => !(el instanceof SVGElement && el.tagName.toLowerCase() !== 'svg'))
    .filter(el => el.getBoundingClientRect().right > W + 2 && el.getBoundingClientRect().left < W && !clipped(el))
    .slice(0, 8).map(el => `${name(el)} reaches ${Math.round(el.getBoundingClientRect().right)}px (page is ${W}px wide)`);
  // Links inside a sentence are exempt (WCAG 2.5.8); a skip link only shows on focus.
  const inline = el => el.tagName === 'A' && getComputedStyle(el).display === 'inline' && el.parentElement &&
    (el.parentElement.innerText || '').trim().length > (el.innerText || '').trim().length + 20;
  const small = [...document.querySelectorAll('a,button,input,select,textarea,[role=button]')].filter(visible)
    .filter(el => !inline(el) && !/skip/i.test(el.className + ' ' + (el.getAttribute('href') || '').replace('#', '')))
    .filter(el => { const r = el.getBoundingClientRect(); return r.height < 40 && r.width < 40 * 4 && el.type !== 'hidden'; })
    .slice(0, 8).map(el => `${name(el)} "${(el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 30)}" is ${Math.round(el.getBoundingClientRect().height)}px tall`);
  // Text that is laid out but never shows: a reveal animation that did not fire, or a fade that never ended.
  const faded = el => { let o = 1; for (let p = el; p && p !== document.documentElement; p = p.parentElement) o *= +getComputedStyle(p).opacity; return o < 0.05; };
  const unseen = [...document.querySelectorAll('h1,h2,h3,p,li,a,button,figcaption,blockquote')]
    .filter(el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1 && (el.innerText || el.textContent || '').trim().length > 1 &&
      !el.closest('[aria-hidden=true],dialog:not([open]),details:not([open])') && (faded(el) || getComputedStyle(el).visibility === 'hidden'); })
    .slice(0, 8).map(el => `${name(el)} "${(el.textContent || '').trim().slice(0, 40)}"`);
  const noAlt = [...document.images].filter(img => !img.hasAttribute('alt')).slice(0, 8).map(img => img.src.slice(-60));
  const broken = [...document.images].filter(img => img.complete && img.naturalWidth === 0).map(img => img.src.slice(-60));
  return { overflow: Math.max(0, document.documentElement.scrollWidth - W), overlaps, cut, small, unseen, noAlt, broken,
           height: document.documentElement.scrollHeight };
}"""

# Jumps (a page's smooth scrolling would never reach the bottom), then waits for the fades it started, at most 3 s.
SCROLL_THROUGH = r"""async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const step = Math.max(200, Math.floor(innerHeight * 0.6));
  for (let y = 0; y < document.documentElement.scrollHeight; y += step) { scrollTo({ top: y, behavior: 'instant' }); await wait(150); }
  scrollTo({ top: 0, behavior: 'instant' });
  const running = document.getAnimations().filter(a => a.effect && a.effect.getComputedTiming().iterations !== Infinity);
  await Promise.race([Promise.all(running.map(a => a.finished.catch(() => null))), wait(3000)]);
}"""


def _browser(play):
    try:
        return play.chromium.launch(headless=True)
    except Exception:  # noqa: BLE001 - the pinned build is missing; use the newest installed headless shell
        store = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "ms-playwright")
        shells = sorted(store.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"))
        if not shells:
            raise
        return play.chromium.launch(headless=True, executable_path=str(shells[-1]))


def check(page_path: str | Path, out: str | Path | None = None) -> dict:
    from .installed_browser import sync_playwright
    from .local_browser_authority import hold_requests

    page_path = Path(page_path).resolve()
    out = Path(out) if out else Path(tempfile.gettempdir()) / "neyvia-page-check" / page_path.parent.name
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"page": str(page_path), "views": {}}
    with sync_playwright() as play:
        browser = _browser(play)
        try:
            held = None
            for view, (width, height) in SIZES.items():
                tab = browser.new_page(viewport={"width": width, "height": height}, is_mobile=view == "phone", has_touch=view == "phone")
                held = held or hold_requests(tab)  # it holds the whole browser, so also the second size
                errors: list[str] = []
                tab.on("console", lambda message: errors.append(message.text[:200]) if message.type == "error" else None)
                tab.on("pageerror", lambda error: errors.append(str(error)[:200]))
                tab.on("requestfailed", lambda request: errors.append(f"failed to load {request.url[-80:]}"))
                tab.goto(page_path.as_uri(), wait_until="load", timeout=20000)
                tab.wait_for_timeout(500)
                # Scroll through once like a reader, so scroll-triggered reveals fire before anything is measured.
                tab.evaluate(SCROLL_THROUGH)
                tab.wait_for_timeout(200)
                found = tab.evaluate(PROBE)
                shot = out / f"{view}.png"
                tab.screenshot(path=str(shot), full_page=True)
                found["errors"] = errors[:10]
                found["screenshot"] = str(shot)
                if view == "desktop":
                    found["small"] = []  # tap targets matter on the phone
                report["views"][view] = found
                tab.close()
        finally:
            browser.close()
    report["problems"] = sum(len(v["overlaps"]) + len(v["cut"]) + len(v["small"]) + len(v["unseen"]) + len(v["errors"]) + len(v["broken"])
                             + (1 if v["overflow"] else 0) for v in report["views"].values())
    return report


def text(report: dict) -> str:
    lines = [f"Page check of {report['page']}"]
    for view, found in report["views"].items():
        items = []
        if found["overflow"]:
            items.append(f"scrolls sideways by {found['overflow']}px")
        items += [f"overlap: {row}" for row in found["overlaps"]] + [f"cut off: {row}" for row in found["cut"]]
        items += [f"small tap target: {row}" for row in found["small"]] + [f"error: {row}" for row in found["errors"]]
        items += [f"never becomes visible, even after scrolling through: {row}" for row in found["unseen"]]
        items += [f"broken image: {row}" for row in found["broken"]] + [f"image without alt: {row}" for row in found["noAlt"]]
        lines.append(f"{view} ({SIZES[view][0]}px, page {found['height']}px tall): " + ("looks clean" if not items else f"{len(items)} to fix"))
        lines += [f"  - {item}" for item in items]
        lines.append(f"  screenshot: {found['screenshot']}")
    lines.append("Nothing to fix." if not report["problems"] else "Fix these, then run the check again.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("page")
    parser.add_argument("--out", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # page text (arrows, accents) must not crash a cp1252 console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        report = check(args.page, args.out or None)
    except Exception as error:  # noqa: BLE001 - say why in one line; the agent can still read the HTML
        print(f"Page check could not render {args.page}: {str(error).splitlines()[0][:300]}")
        return 2
    print(json.dumps(report, indent=1) if args.json else text(report))
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
