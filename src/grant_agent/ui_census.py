"""Count what a screen asks of the person looking at it: controls, unlabeled icons, small targets, text styles, fonts.

    python -m grant_agent.ui_census page.html|URL [more pages or URLs] [--out DIR] [--json]

Renders each page headless at desktop (1440x900) and phone (390x844), saves a screenshot of each, and prints one
line per screen. A URL on this PC's Neyvia service signs in through the loopback local session first, so the live
app can be measured the same way as a prototype. The numbers are a clutter census for comparing two versions of a
screen (the design coach quotes them back to the agent); they are targets to argue with, not laws.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

from .opencode_page_check import _browser

SIZES = {"desktop": (1440, 900), "phone": (390, 844)}
# What a calm screen keeps to. The coach names any it passes. Icons are fine when they have a name (aria-label or
# title, as design.cl's accessibility chapter asks); only nameless ones count. Fonts are not budgeted: Neyvia's own
# direction pairs a serif greeting with a sans (design.cl, direction), and in the 22 Oct A/B a one-font rule pushed
# the work away from it.
BUDGET = {"controls": 40, "unnamedIcons": 0, "textStyles": 10, "phoneSmallTargets": 0}

CENSUS = r"""() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 2 && r.height > 2 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth &&
      s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const all = [...document.querySelectorAll('body *')].filter(vis);
  const controls = all.filter(e => e.matches('button, a[href], input:not([type=hidden]), select, textarea, [role=button], [role=tab], [role=menuitem], [role=switch]'));
  const label = e => ((e.innerText || '') + (e.value || '')).trim();
  const iconOnly = controls.filter(e => !label(e));
  const named = e => (e.getAttribute('aria-label') || e.getAttribute('title') || e.getAttribute('aria-labelledby') || '').trim();
  const unnamed = iconOnly.filter(e => !named(e));
  const small = controls.filter(e => { const r = e.getBoundingClientRect(); return r.width < 28 || r.height < 28; });
  const styles = new Set(), colors = new Set(), fonts = new Set();
  for (const e of all) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const s = getComputedStyle(e);
    styles.add(s.fontSize + '/' + s.fontWeight); colors.add(s.color); fonts.add(s.fontFamily.split(',')[0].replace(/["']/g, '').trim());
  }
  const words = (document.body.innerText || '').split(/\s+/).filter(Boolean).length;
  return { controls: controls.length, iconOnly: iconOnly.length, unnamedIcons: unnamed.length, smallTargets: small.length, visibleWords: words,
           textStyles: styles.size, textColors: colors.size, fontFamilies: [...fonts],
           iconOnlyNames: iconOnly.slice(0, 12).map(e => e.getAttribute('aria-label') || e.getAttribute('title') || e.className.toString().slice(0, 40)) };
}"""


def _target(page: str) -> str:
    if re.match(r"(https?|file)://", page):
        return page
    path, _, route = page.partition("#")  # page.html#chat measures one screen of a hash-routed prototype
    return Path(path).resolve().as_uri() + (f"#{route}" if route else "")


def measure(pages: list[str], out: str | Path | None = None) -> dict:
    """Census and screenshots for each page at each size: {page: {size: {..., "screenshot": path}}}."""
    from .installed_browser import sync_playwright
    folder = Path(out or tempfile.mkdtemp(prefix="ui-census-"))
    folder.mkdir(parents=True, exist_ok=True)
    report: dict = {}
    with sync_playwright() as play:
        browser = _browser(play)
        try:
            for index, page in enumerate(pages):
                url = _target(page)
                report[page] = {}
                for size, (width, height) in SIZES.items():
                    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme="dark",
                                                  is_mobile=size == "phone", has_touch=size == "phone")
                    if re.match(r"https?://(127\.0\.0\.1|localhost):\d+", url):
                        origin = re.match(r"https?://[^/]+", url).group(0)
                        try:
                            context.request.post(origin + "/api/auth/local-session", data="{}", headers={"Content-Type": "application/json"})
                        except Exception:  # noqa: BLE001 - a plain dev server has no sign-in
                            pass
                    tab = context.new_page()
                    tab.goto(url, wait_until="load", timeout=45000)
                    try:
                        tab.wait_for_load_state("networkidle", timeout=6000)
                    except Exception:  # noqa: BLE001 - live apps keep a stream open
                        pass
                    tab.wait_for_timeout(1500)
                    shot = folder / f"{index + 1:02d}-{size}.png"
                    tab.screenshot(path=str(shot))
                    census = tab.evaluate(CENSUS)
                    census["screenshot"] = str(shot)
                    report[page][size] = census
                    context.close()
        finally:
            browser.close()
    return report


# The screens a prototype can reach from its own navigation: hash links, nav/sidebar/tab controls, and items in the
# page that open a chat, a preview or settings. The design coach shows these to its critic, so a redesign is judged on
# its working chat and settings too, not only on the screen it opens with (in the 22 Oct A/B the critic saw only the
# home screen, and every review said so).
TARGETS = r"""(want) => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 2 && r.height > 2 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth &&
      s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const name = e => (((e.innerText || '').trim().split('\n')[0]) || e.getAttribute('aria-label') || e.getAttribute('title') || '').trim().slice(0, 60);
  const skip = /^(close|cancel|delete|remove|send|stop|start chat|sign out|log out|reset|clear|attach|dictate|copy)$/i;
  const rx = new RegExp(want, 'i');
  const seen = new Set(), out = [];
  const pick = (e, zone) => {
    const label = name(e);
    if (!label || skip.test(label) || seen.has(label.toLowerCase())) return;
    const href = e.getAttribute('href') || '';
    if (/^(https?:|mailto:|javascript:)/i.test(href) || e.hasAttribute('download')) return;
    seen.add(label.toLowerCase());
    // A row under a 'Recent' / 'In progress' heading opens a chat, whatever its title says.
    let section = e.closest('section, [role=region], ul, ol, div'), heading = '';
    for (let up = 0; section && up < 4 && !heading; up++, section = section.parentElement && section.parentElement.closest('section, [role=region], ul, ol, div'))
      heading = ((section.querySelector('h1, h2, h3, h4, [role=heading]') || {}).innerText || '').trim();
    const recent = /recent|continue|ongoing|in progress|pick up|working|running/i.test(heading);
    out.push({ label, hash: href.startsWith('#') && href.length > 1 ? href : '', zone, wanted: rx.test(label) || recent, recent });
  };
  const controls = 'a[href], button, [role=tab], [role=link], [role=menuitem], [role=button]';
  const within = zones => zones.flatMap(z => controls.split(', ').map(c => z + ' ' + c)).join(', ');
  const navs = within(['nav', 'aside', 'header', '[role=navigation]', '[role=tablist]']) +
    ', a[href^="#"], [data-screen], [data-view], [data-route], [data-nav]';
  for (const e of document.querySelectorAll(navs)) if (vis(e)) pick(e, 'nav');
  for (const e of document.querySelectorAll(controls + ', [data-action]')) if (vis(e)) pick(e, 'page');
  out.forEach((t, i) => t.index = i);
  return out;
}"""
WANTED = r"chat|conversation|preview|working|setting|orchestr|night|project|running|agent|app"
# Which screens to open first: the ones a redesign brief usually requires (settings, an agent at work with its preview,
# a chat), then the other main destinations.
PRIORITY = (r"setting", r"preview|working|running", r"chat|conversation", r"orchestr|agent", r"night|project|app")


def _rank(target: dict) -> tuple:
    label = target["label"].lower()
    tier = next((i for i, rx in enumerate(PRIORITY) if re.search(rx, label)), len(PRIORITY))
    if target.get("recent"):
        tier = min(tier, 1)  # a chat from the recent list is where an agent is seen at work
    return (tier, target["index"])


def _worth_opening(target: dict) -> bool:
    """Navigation is always worth a look; elsewhere on the page only settings, a working chat or a chat are."""
    return target["zone"] == "nav" or _rank(target)[0] <= 2


def journey(page: str, out: str | Path, *, limit: int = 6, phone_limit: int = 2, want: str = WANTED) -> list[dict]:
    """Screens reachable from the page's own navigation: [{label, size, screenshot, census}], the opening screen
    first at each size, then up to `limit` (desktop) / `phone_limit` (phone) more. Each screen opens in a fresh
    browser context, so state saved by one click never leaks into the next; a screen whose text matches one already
    taken is dropped."""
    import hashlib
    from .installed_browser import sync_playwright
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    base = _target(page)
    taken: list[dict] = []
    with sync_playwright() as play:
        browser = _browser(play)

        def open_tab(size: str, url: str):
            width, height = SIZES[size]
            context = browser.new_context(viewport={"width": width, "height": height}, color_scheme="dark",
                                          is_mobile=size == "phone", has_touch=size == "phone")
            tab = context.new_page()
            tab.goto(url, wait_until="load", timeout=30000)
            tab.wait_for_timeout(600)
            return context, tab

        try:
            for size, cap in (("desktop", limit), ("phone", phone_limit)):
                context, tab = open_tab(size, base)
                targets = tab.evaluate(TARGETS, want)
                context.close()
                targets = sorted((t for t in targets if _worth_opening(t)), key=_rank)
                seen: set[str] = set()
                count = 0
                for target in [None] + targets:
                    if count > cap:
                        break
                    context = None
                    try:
                        if target is None:
                            context, tab = open_tab(size, base)
                            label = "opening screen"
                        elif target["hash"]:
                            context, tab = open_tab(size, base.split("#")[0] + target["hash"])
                            label = target["label"]
                        else:
                            context, tab = open_tab(size, base)
                            label = target["label"]
                            handle = tab.get_by_text(label, exact=True).first
                            if not handle.count() or not handle.is_visible():
                                handle = tab.locator(f'[aria-label="{label}"], [title="{label}"]').first
                            handle.click(timeout=3000)
                            tab.wait_for_timeout(700)
                        text = tab.evaluate("() => (document.body.innerText || '').replace(/\\s+/g, ' ').trim()")
                        key = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
                        if key not in seen:
                            seen.add(key)
                            shot = folder / f"{size}-{count + 1:02d}.png"
                            tab.screenshot(path=str(shot))
                            taken.append({"label": label, "size": size, "screenshot": str(shot), "census": tab.evaluate(CENSUS)})
                            count += 1
                    except Exception:  # noqa: BLE001 - a control that cannot be opened is simply not a screen
                        pass
                    finally:
                        if context is not None:
                            try:
                                context.close()
                            except Exception:  # noqa: BLE001
                                pass
        finally:
            browser.close()
    return taken


def over_budget(census: dict, size: str) -> list[str]:
    """What one screen spends beyond the calm-screen budget, in plain words."""
    notes = []
    if size == "desktop" and census["controls"] > BUDGET["controls"]:
        notes.append(f"{census['controls']} controls on one screen (aim for {BUDGET['controls']} or fewer: hide the rest until needed)")
    if census.get("unnamedIcons", 0) > BUDGET["unnamedIcons"]:
        notes.append(f"{census['unnamedIcons']} icon controls have no name (give each an aria-label; keep the icon)")
    if census["textStyles"] > BUDGET["textStyles"]:
        notes.append(f"{census['textStyles']} different text sizes/weights (aim for {BUDGET['textStyles']} or fewer)")
    if size == "phone" and census["smallTargets"] > BUDGET["phoneSmallTargets"]:
        notes.append(f"{census['smallTargets']} tap targets under 28 px on the phone")
    return notes


def text(report: dict) -> str:
    lines = []
    for page, sizes in report.items():
        for size, census in sizes.items():
            lines.append(f"{page} [{size}]: {census['controls']} controls ({census['iconOnly']} icon-only, {census.get('unnamedIcons', 0)} unnamed, {census['smallTargets']} under 28 px), "
                         f"{census['textStyles']} text styles, fonts {', '.join(census['fontFamilies']) or 'none'}, "
                         f"{census['visibleWords']} words visible; screenshot {census['screenshot']}")
            lines.extend("  - " + note for note in over_budget(census, size))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pages", nargs="+")
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = measure(args.pages, args.out)
    except Exception as exc:  # noqa: BLE001 - say why the page could not be measured
        print(f"Could not measure: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1) if args.json else text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
