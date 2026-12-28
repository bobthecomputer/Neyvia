"""Checks that run by themselves when a change lands: the fast ones first, the slow ones only where it touched.

A change is a set of changed files (a commit, a range, or what Apply is about to switch to). From them:

* fast checks, always: the changed files parse, the module map is current, the manuals compile (only when a
  manual changed), and the outcome contracts that name a changed file;
* slow checks, only for touched areas: the user journey of each touched area (walked in a hidden browser on a
  scratch service) and a visual check of each touched screen (before and after, desktop and phone, judged by the
  CL ``@bug`` vocabularies of manuals/cl/laya-glance.cl and manuals/cl/design.cl).

Every report ends in one plain line, such as "Ran 5 fast checks and 1 journey (chat); skipped 29 journeys
(untouched)", which Apply shows among its steps.

Off switches (each one environment variable): NEYVIA_CHANGE_CHECKS=0 (the whole runner inside Apply),
NEYVIA_VISUAL_CHECK=0, NEYVIA_JOURNEY_CHECK=0.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORK = Path(os.environ.get("NEYVIA_CHANGE_CHECK_ROOT") or REPO / ".neyvia" / "change-checks")
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
VIEWPORTS = {"desktop": {"width": 1440, "height": 900}, "phone": {"width": 390, "height": 844}}


def enabled(name: str) -> bool:
    """One environment variable per automatic check; all default on."""
    return os.environ.get(name, "1") != "0"


def git(*args: str, cwd: Path = REPO) -> str:
    from .git_look import run
    return run(cwd, *args, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout


def changed_files(since: str, until: str | None = None) -> list[str]:
    """Files a change touched: a commit range, or since a commit up to the working tree (tracked files only)."""
    rows = git("diff", "--name-only", "--no-renames", since, *([until] if until else [])).splitlines()
    return sorted({row.strip() for row in rows if row.strip()})


# ---------------------------------------------------------------- what a change touches

# Screens of the app, how to open each, and which source files draw it. A web file no screen claims falls back to
# home and chat (the two screens every session sees); a shared style or the shell itself touches every screen.
SCREENS = {
    "home": {"label": "Home and sidebar", "open": {"path": "/control"},
             "files": r"NxSidebar|nxSidebar|NxHome|nxHome|NxLauncher|nxLauncher|NxNotifications|nxNotifications|NxPhoneOverview|NxTidy"},
    "chat": {"label": "A chat with a finished turn", "open": {"path": "/control?chat={chat}"},
             "files": r"NxThread|nxThread|NxMessage|nxMessage|nxTurn|NxTurn|NxComposer|nxComposer|NxStory|nxStory|nxSummary|NxSummary|"
                      r"NxTool|nxTool|NxCommand|nxCommand|NxMarkdown|nxMarkdown|NxFinish|nxFinish|NxPlan|nxPlan|NxChecklist|nxChat|NxChat"},
    "runtime": {"label": "Runtimes and the app check", "open": {"path": "/control", "pane": "runtime"},
                "files": r"NxRuntime|nxRuntime|NxConnections|nxConnections"},
}
SHARED_WEB = r"nxShell\.css|NxShell\.jsx|nxTokens|tokens\.css|theme|nxStore\.js|index\.css|main\.jsx|App\.jsx|NxPanes\.jsx"


def touched_screens(files: list[str]) -> list[str]:
    web = [name for name in files if name.startswith("web/src/") or name in {"web/index.html", "vite.config.mjs"}]
    if not web:
        return []
    if any(re.search(SHARED_WEB, name) for name in web):
        return list(SCREENS)
    chosen = {screen for name in web for screen, row in SCREENS.items() if re.search(row["files"], Path(name).name)}
    if any(not any(re.search(row["files"], Path(name).name) for row in SCREENS.values()) for name in web):
        chosen |= {"home", "chat"}
    return [screen for screen in SCREENS if screen in chosen]


# ---------------------------------------------------------------- building the interface of any commit

def _unlink_junction(path: Path) -> None:
    """Remove a junction itself, never what it points at (1 Nov lesson: a recursive delete emptied node_modules)."""
    if path.is_junction() or path.is_symlink():
        os.rmdir(path) if path.is_junction() else path.unlink()


def remove_export(folder: Path) -> None:
    """Delete one export folder safely: unlink its node_modules junction first, then refuse if any link remains."""
    if not folder.exists():
        return
    _unlink_junction(folder / "node_modules")
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            item = Path(root) / name
            if item.is_junction() or item.is_symlink():
                raise RuntimeError(f"Refusing to delete {folder}: it still holds a link at {item}")
    shutil.rmtree(folder)


BUILD_PARTS = ("web", "src", "config", "packages", "manuals", "apps", "modules", "templates",
               "vite.config.mjs", "package.json", "scripts/release-contracts.mjs")


def _parts_key(sha: str) -> str:
    """One name for the exact inputs of an interface build: the git object ids of every part it reads. Two commits
    whose parts are the same (only other files changed in between) share one build instead of building twice."""
    import hashlib
    # Python files under src/ are left out of the key: the bundler never reads them (web/src imports JSON from there,
    # such as summary_rules.json, and those stay in the key).
    rows = git("ls-tree", sha, *[part for part in BUILD_PARTS if part != "src"])
    rows += "".join(line + "\n" for line in git("ls-tree", "-r", sha, "src").splitlines() if not line.endswith(".py"))
    return "parts-" + hashlib.sha256(rows.encode("utf-8")).hexdigest()[:12]


def build_interface_at(rev: str, *, timeout: float = 900) -> Path:
    """The production interface of one commit, built once and kept under WORK/builds/<sha> (or the build of another
    commit with the very same inputs, WORK/builds/parts-<key>)."""
    sha = git("rev-parse", rev + "^{commit}").strip()
    out = WORK / "builds" / sha[:12]
    if (out / "index.html").is_file():
        return out
    shared = WORK / "builds" / _parts_key(sha)
    if (shared / "index.html").is_file():
        return shared
    out = shared
    export = WORK / "exports" / sha[:12]
    remove_export(export)
    export.mkdir(parents=True)
    parts = [part for part in BUILD_PARTS if git("ls-tree", "--name-only", sha, part).strip()]
    from .git_look import run
    archive = run(REPO, "archive", sha, *parts, capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(export)], input=archive.stdout, check=True, **HIDDEN)
    # The config resolves <root>/node_modules; point it at this tree's shared one (a junction, removed after).
    modules = (REPO / "node_modules").resolve()
    from .rsi_loop import _junction
    _junction(export / "node_modules", modules)
    try:
        result = subprocess.run(["node", str(REPO / "node_modules/vite/bin/vite.js"), "build", "--config",
                                 str(export / "vite.config.mjs"), "--outDir", str(out), "--emptyOutDir"],
                                cwd=export, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, **HIDDEN)
        if result.returncode or not (out / "index.html").is_file():
            raise RuntimeError(f"The interface of {sha[:9]} does not build: {(result.stderr or result.stdout)[-1500:]}")
    finally:
        remove_export(export)
    return out


# ---------------------------------------------------------------- the visual check

def _bug_lines(path: Path) -> list[dict]:
    return [json.loads(line[len("-- @bug "):]) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("-- @bug ")]


def vocabulary() -> list[dict]:
    """LAYA glance's broken-UI rules plus the design manual's visual rules, all read from CL @bug lines."""
    from .laya_glance import _vocabulary
    rules = list(_vocabulary())

    def condition(value):
        if "field" in value:
            field = value["field"]
            return {**value, "field": field.replace("facts.", "measurements.", 1) if field.startswith("facts.") else "attributes." + field}
        return {key: [condition(item) for item in items] for key, items in value.items()}
    for row in _bug_lines(REPO / "manuals/cl/design.cl"):
        rules.append({"id": row["type"], "condition": condition(row["predicate"]), "severity": "error", "means": row.get("means", ""),
                      "evidence": ["attributes.text", "attributes.bounds", "measurements"],
                      "fix": {"action": "ui.review-fix", "arguments": {"pattern": row["type"], "instruction": row["fix"]}},
                      "source": "manuals/cl/design.cl"})
    return rules


def judge_raw(raw: dict, rules: list[dict]) -> list[dict]:
    """One screen's perception graph -> its findings, each naming the CL rule, the text and what to do."""
    from .scene_core import judge, transcribe
    scene = transcribe("ui", raw)
    verdict = judge(scene, rules=rules, record=False)
    nodes = {node["id"]: node for node in scene["nodes"]}
    means = {rule["id"]: rule.get("means", "") for rule in rules}
    seen, findings = set(), []
    for row in verdict["findings"]:
        node = nodes.get(row["node"], {})
        text = " ".join(str((node.get("attributes") or {}).get("text") or "").split())
        key = (row["predicate"], text[:160])
        # A defect inside a block is matched by the block and each of its children: report it once.
        if key in seen or any(k[0] == row["predicate"] and text and text in k[1] for k in seen):
            continue
        seen.add(key)
        findings.append({"rule": row["predicate"], "text": text[:240], "means": means.get(row["predicate"], "")[:300],
                         "fix": ((row.get("fix") or {}).get("arguments") or {}).get("instruction", ""),
                         "bounds": (node.get("attributes") or {}).get("bounds")})
    return findings


def _browser_path() -> str | None:
    home = Path.home() / "AppData/Local/ms-playwright"
    for candidate in sorted(home.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"), reverse=True):
        return str(candidate)
    from .chromium_review import windows_browsers
    for candidate in windows_browsers():
        if candidate.is_file():
            return str(candidate)
    return None


def session_cookies(port: int) -> list[dict]:
    """A local sign-in on the scratch service, the way Apply's own page check gets one (never port 47881)."""
    if port == 47881:
        raise ValueError("Change checks never run against the live service on 47881; use a scratch port.")
    from .neyvia_apply import Service
    service = Service(port)
    service.call("onboarding_state_command", {})
    return [{"name": c.name, "value": c.value, "url": service.origin, "httpOnly": True, "sameSite": "Strict"} for c in service.cookies]


# How many views of a chat are judged, from its top. 14 cut long chats off at different turns in the before and after
# builds when their heights differed (2 Nov, e01200f7d run 2); both builds now walk the same whole chat up to this.
WALK_LIMIT = 40

# The tallest scrolling area on screen (a chat's thread): "count" gives how many views it holds; a number scrolls to
# that view (0 is the top).
SCROLLER = """arg => {
  const boxes = [...document.querySelectorAll('*')].filter(e => {
    const s = getComputedStyle(e); return /(auto|scroll)/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 40 && e.clientHeight > 200;
  }).sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth);
  const box = boxes[0];
  if (!box) return arg === 'count' ? 1 : 0;
  const step = Math.max(200, box.clientHeight * 0.8);
  if (arg === 'count') return Math.ceil((box.scrollHeight - box.clientHeight) / step) + 1;
  box.scrollTop = Math.min(arg * step, box.scrollHeight);
  return box.scrollTop;
}"""


def _settle(page, limit: float = 20.0) -> None:
    """Wait until the shell has drawn and its text stopped changing for about a second."""
    page.wait_for_function("() => (document.querySelector('.nx-root')?.innerText || '').trim().length > 15", timeout=int(limit * 1000))
    deadline, last, stable = time.monotonic() + limit, -1, 0
    while time.monotonic() < deadline and stable < 3:
        # A chat shows a skeleton under a "Loading…" title until its turns arrive: that is not a settled screen.
        size = page.evaluate("() => /Loading\\u2026|Loading\\.\\.\\./.test(document.body.innerText) ? -2 : document.body.innerText.length")
        stable = stable + 1 if size == last and size != -2 else 0
        last = size
        page.wait_for_timeout(400)


class Recording:
    """The service's answers, recorded during the first shots of a visual check and replayed to every later shot.

    Before and after must draw the same chats, counts and times, or data that moved between the shots reads as a new
    problem (2 Nov: "6 working" became "0 working" between shots of a phone-only CSS change; a "Context 94% full" line
    changed a chat's height, so the walk saw other rows). Each screen at each viewport is one scope; inside it a request
    is keyed by method, address and body, and its n-th repeat gets the n-th answer recorded (the last once they run
    out). Event streams are closed in every shot alike, and every shot runs at the clock time of the first one.
    A request no recording answers goes to the service and is counted in ``unreplayed``: a shot with any such request
    is not on frozen data. Off: NEYVIA_VISUAL_FROZEN_DATA=0."""

    DROP = {"content-encoding", "content-length", "transfer-encoding", "connection"}

    def __init__(self):
        self.answers: dict = {}
        self.recording = True
        self.clock: float | None = None
        self.used: dict = {}
        self.unreplayed: dict = {}

    def begin(self, scope: str) -> None:
        """A new page of one scope: replay starts again from the first answer of every request."""
        self.used = {key: count for key, count in self.used.items() if key[0] != scope}
        if not self.recording:
            self.unreplayed[scope] = set()

    def replayed(self, scope: str) -> bool:
        """True when the last shot of ``scope`` was drawn from recorded answers only."""
        return not self.recording and not self.unreplayed.get(scope)

    def answer(self, route, request, scope: str):
        if "text/event-stream" in str(request.headers.get("accept") or ""):
            return route.abort()
        address = request.url.split("://", 1)[-1].split("/", 1)[-1]
        key = (scope, request.method, address, request.post_data or "")
        if self.recording:
            try:
                response = route.fetch(timeout=60000)
            except Exception:  # noqa: BLE001 - a request the service never answered is recorded as not answered
                self.answers.setdefault(key, []).append(None)
                return route.abort()
            headers = {name: value for name, value in response.headers.items() if name.lower() not in self.DROP}
            self.answers.setdefault(key, []).append((response.status, headers, response.body()))
            return route.fulfill(status=response.status, headers=headers, body=response.body())
        seen = self.answers.get(key)
        if not seen:
            self.unreplayed.setdefault(scope, set()).add(f"{request.method} {address.split('?', 1)[0]}")
            return route.continue_()
        index = self.used.get(key, 0)
        self.used[key] = index + 1
        found = seen[min(index, len(seen) - 1)]
        if found is None:
            return route.abort()
        status, headers, body = found
        return route.fulfill(status=status, headers=headers, body=body)


def capture(port: int, build: Path | None, screens: list[str], out: Path, *, chat: str = "", cookies=None,
            viewports: dict | None = None, label: str = "after", data: Recording | None = None) -> dict:
    """Open each screen at each viewport in a hidden browser against the scratch service, serving the interface
    from ``build`` when given. Returns {screen/viewport: {shot, findings, seconds}}. With ``data`` the service's
    answers are recorded (its first use) or replayed (every later use), see Recording."""
    from playwright.sync_api import sync_playwright
    rules = vocabulary()
    observer = (REPO / "src/grant_agent/perception_scene.js").read_text(encoding="utf-8")
    origin = f"http://127.0.0.1:{port}"
    cookies = cookies if cookies is not None else session_cookies(port)
    out.mkdir(parents=True, exist_ok=True)
    rows = {}
    if data is not None and data.clock is None:
        data.clock = time.time()
    with sync_playwright() as play:
        browser = play.chromium.launch(headless=True, executable_path=_browser_path())
        try:
            for view, size in (viewports or VIEWPORTS).items():
                context = browser.new_context(viewport=size, service_workers="block", device_scale_factor=1)
                context.add_cookies(cookies)
                if data is not None:
                    context.clock.set_fixed_time(data.clock)
                scope = {"name": ""}
                root = Path(build).resolve() if build else None

                def serve(route, request, root=root, scope=scope):
                    path = request.url.split(origin, 1)[-1].split("?", 1)[0].lstrip("/")
                    if path.startswith("api/") or request.method != "GET":
                        return data.answer(route, request, scope["name"]) if data is not None else route.continue_()
                    if root is None:
                        return route.continue_()
                    file = (root / ("index.html" if path in {"", "control"} else path)).resolve()
                    if root not in file.parents and file != root / "index.html":
                        return route.abort()
                    return route.fulfill(path=str(file)) if file.is_file() else route.fulfill(status=404, body="")
                if root is not None or data is not None:
                    context.route(origin + "/**", serve)
                for screen in screens:
                    started = time.perf_counter()
                    scope["name"] = f"{screen}/{view}"
                    if data is not None:
                        data.begin(scope["name"])
                    page = context.new_page()
                    row = {"screen": screen, "viewport": view, "findings": [], "errors": []}
                    page.on("pageerror", lambda error, row=row: row["errors"].append(str(error)[:300]))
                    try:
                        page.goto(origin + SCREENS[screen]["open"]["path"].format(chat=chat), wait_until="domcontentloaded", timeout=30000)
                        _settle(page)
                        pane = SCREENS[screen]["open"].get("pane")
                        if pane:
                            page.evaluate("kind => window.dispatchEvent(new CustomEvent('neyvia:show-pane', {detail: {kind}}))", pane)
                            page.evaluate("""kind => fetch('/api/ui/tools/call', {method: 'POST', credentials: 'include',
                                headers: {'Content-Type': 'application/json'},
                                body: JSON.stringify({tool: 'neyvia.pane.show', arguments: {kind}})}).catch(() => null)""", pane)
                            page.wait_for_timeout(2500)
                            _settle(page)
                        overflow = page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - innerWidth)")
                        # The scene sees only what is in view: walk the main scrolling area from its top to its end and
                        # judge each view (a raw block sits at the top of a turn while a chat opens at its end).
                        steps = page.evaluate(SCROLLER, "count") if screen == "chat" else 1
                        found, keys, extra = [], set(), []
                        for index in range(max(1, min(int(steps or 1), WALK_LIMIT))):
                            if screen == "chat":
                                page.evaluate(SCROLLER, index)
                                page.wait_for_timeout(500)
                            raw = page.evaluate(observer, {})
                            if index == 0:
                                raw.setdefault("nodes", []).append({"id": "page-width", "role": "document", "text": "",
                                                                    "facts": {"source": "dom", "horizontalOverflowPx": overflow}})
                            fresh = [f for f in judge_raw(raw, rules) if _key(f) not in keys]
                            keys |= {_key(f) for f in fresh}
                            if index == 0:
                                shot = out / f"{label}-{screen}-{view}.png"
                                page.screenshot(path=str(shot))
                            elif fresh:
                                part = out / f"{label}-{screen}-{view}-{index}.png"
                                page.screenshot(path=str(part))
                                extra.append(str(part))
                                for finding in fresh:
                                    finding["shot"] = str(part)
                            found += fresh
                        row.update(shot=str(shot), shots=extra, findings=found, views=index + 1)
                    except Exception as exc:  # noqa: BLE001 - one screen that fails to open is a finding, not a crash
                        row["errors"].append(f"{type(exc).__name__}: {str(exc)[:300]}")
                    finally:
                        page.close()
                    row["seconds"] = round(time.perf_counter() - started, 2)
                    if data is not None:
                        row["frozen"] = data.replayed(scope["name"])
                        row["unreplayed"] = sorted(data.unreplayed.get(scope["name"]) or [])[:20]
                    rows[f"{screen}/{view}"] = row
                context.close()
        finally:
            browser.close()
    return rows


UNPROVEN_CAUSE = "cause not proven, the data or the change's service code may have put it there"
FROZEN_OLD = "the old interface shows it too, on the same recorded data, so the change did not put it there"
FROZEN_FLAKY = "the after interface did not show it again on the same recorded data: timing, not the change"


def _key(finding: dict) -> tuple:
    return finding["rule"], re.sub(r"\d+", "#", finding["text"])[:120]


def visual_check(port: int, files: list[str], out: Path, *, before: str | None = None, after: str | None = None,
                 before_build: Path | None = None, after_build: Path | None = None, chat: str = "") -> dict:
    """Before and after shots of the screens a change touches, desktop and phone, judged by the CL vocabularies.

    A finding present only after the change is new (the change put it there); one present in both is already on
    screen (reported, but it does not flag the change)."""
    started = time.perf_counter()
    screens = touched_screens(files)
    report = {"check": "visual", "screens": screens, "skipped": [s for s in SCREENS if s not in screens], "out": str(out)}
    if not enabled("NEYVIA_VISUAL_CHECK"):
        return report | {"verdict": "off", "line": "Visual check is switched off (NEYVIA_VISUAL_CHECK=0)."}
    if not screens:
        return report | {"verdict": "not needed", "line": "No screen changed, so no visual check.", "seconds": 0}
    builds = {}
    build_started = time.perf_counter()
    builds["before"] = before_build or (build_interface_at(before) if before else None)
    builds["after"] = after_build or (build_interface_at(after) if after else None)
    report["buildSeconds"] = round(time.perf_counter() - build_started, 1)
    cookies = session_cookies(port)
    # Frozen data: the first shots record the service's answers and every later shot replays them (Recording).
    # Default off until its real-browser proof is in (verify3, 2 Nov): NEYVIA_VISUAL_FROZEN_DATA=1 turns it on.
    data = Recording() if os.environ.get("NEYVIA_VISUAL_FROZEN_DATA", "0") == "1" else None
    shots = {}
    for label, build in builds.items():
        if build is not None or label == "after":
            shots[label] = capture(port, build, screens, out, chat=chat, cookies=cookies, label=label,
                                   **({"data": data} if data is not None else {}))
            if data is not None:
                data.recording = False
    rows = []
    for key, now in shots["after"].items():
        then = (shots.get("before") or {}).get(key, {"findings": []})
        # A before build was made but this screen has no before shot (it did not open): nothing can be called new,
        # so its findings are reported as not compared instead of flagging the change (cff500506, home desktop).
        uncompared = "before" in shots and not then.get("shot")
        old = {_key(f) for f in then["findings"]}
        new = [] if uncompared else [f for f in now["findings"] if _key(f) not in old]
        kept = [f for f in now["findings"] if _key(f) in old]
        gone = [f for f in then["findings"] if _key(f) not in {_key(g) for g in now["findings"]}]
        rows.append({"screen": now["screen"], "viewport": now["viewport"], "before": then.get("shot"), "after": now.get("shot"),
                     "new": new, "alreadyThere": kept, "gone": gone, "errors": now["errors"],
                     "notCompared": [f for f in now["findings"] if _key(f) not in old] if uncompared else [],
                     "seconds": round(now["seconds"] + then.get("seconds", 0), 2)})
    # The service's data can change between the before and after shots (other agents finish, a sidebar regroups):
    # 2 Nov, e01200f7d (a phone-only CSS change) was flagged for two sidebar findings after "6 working" became
    # "0 working" in between. A flagged screen is shot again with the before build right away. That shot runs on the
    # current service and data, so a finding seen there too is NOT proven to come from the data: the change's own
    # service code, or what the after build wrote, shows with either interface. It stays new and still flags the change;
    # it is only marked, with the fresh shot kept as its receipt. Off: NEYVIA_VISUAL_RECHECK=0.
    #
    # With frozen data (Recording) the recheck runs on the very answers both shots drew, and it shoots the after build
    # again too. Only then can a cause be named: a finding the old interface also shows on the same recorded data did
    # not come from the change (it moves to "alreadyThere", marked), and one the after build does not show again came
    # from timing, not from the change ("flaky", listed, not flagged). A row whose shots were not all drawn from
    # recorded answers (a request the recording did not hold, or the switch off) keeps the rule above.
    if builds.get("before") is not None and enabled("NEYVIA_VISUAL_RECHECK"):
        for row in [row for row in rows if row["new"]]:
            viewport = {row["viewport"]: VIEWPORTS[row["viewport"]]}
            extra = {"data": data} if data is not None else {}
            again = capture(port, builds["before"], [row["screen"]], out, chat=chat, cookies=cookies,
                            viewports=viewport, label="recheck-before", **extra)
            fresh = next(iter(again.values()), {"findings": []})
            if not fresh.get("shot"):
                continue
            seen = {_key(f) for f in fresh["findings"]}
            row["recheckBefore"] = fresh["shot"]
            row["seconds"] = round(row["seconds"] + fresh["seconds"], 2)
            now = shots["after"].get(f"{row['screen']}/{row['viewport']}", {})
            frozen = bool(data is not None and fresh.get("frozen") and now.get("frozen"))
            if frozen:
                repeat = capture(port, builds["after"], [row["screen"]], out, chat=chat, cookies=cookies,
                                 viewports=viewport, label="recheck-after", data=data)
                second = next(iter(repeat.values()), {"findings": []})
                row["seconds"] = round(row["seconds"] + second.get("seconds", 0), 2)
                if second.get("shot") and second.get("frozen"):
                    row["recheckAfter"] = second["shot"]
                    shown = {_key(f) for f in second["findings"]}
                    old_too = [dict(f, cause=FROZEN_OLD) for f in row["new"] if _key(f) in seen]
                    flaky = [dict(f, cause=FROZEN_FLAKY) for f in row["new"] if _key(f) not in seen and _key(f) not in shown]
                    row["alreadyThere"] += old_too
                    row["flaky"] = flaky
                    row["new"] = [f for f in row["new"] if _key(f) not in seen and _key(f) in shown]
                    row["frozenData"] = True
                    continue
            for finding in row["new"]:
                if _key(finding) in seen:
                    finding["cause"] = UNPROVEN_CAUSE
            row["alsoInFreshBefore"] = [f for f in row["new"] if _key(f) in seen]
    flagged = [row for row in rows if row["new"] or row["errors"]]
    report.update(rows=rows, verdict="flagged" if flagged else "clean", seconds=round(time.perf_counter() - started, 1))
    count_new = sum(len(row["new"]) for row in rows)
    count_old = len({_key(f) for row in rows for f in row["alreadyThere"]})
    missing = [f"{row['screen']} {row['viewport']}" for row in rows if row["notCompared"] or ("before" in shots and not row["before"])]
    also = sum(len(row.get("alsoInFreshBefore", [])) for row in rows)
    flaky = sum(len(row.get("flaky", [])) for row in rows)
    report["frozenData"] = bool(data is not None and rows and all(row.get("frozen") for row in shots["after"].values()))
    report["line"] = (f"Visual check of {len(screens)} screen{'s' if len(screens) != 1 else ''} ({', '.join(screens)}) on desktop and phone: "
                      + (f"{count_new} new problem{'s' if count_new != 1 else ''}" if count_new else "nothing new")
                      + (f" ({also} of them also with the old interface on the current service: {UNPROVEN_CAUSE})" if also else "")
                      + (f"; {flaky} seen once and not again on the same data (timing, not the change)" if flaky else "")
                      + (f", {count_old} already there" if count_old else "")
                      + (f"; not compared (no before shot): {', '.join(dict.fromkeys(missing))}" if missing else "")
                      + f" ({report['seconds']:g} s).")
    (out / "visual.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


# ---------------------------------------------------------------- the user journey

# The chat journey starts its chat in a folder outside the repo, so no AGENTS.md or CLAUDE.md above it changes the reply.
JOURNEY_FOLDER = Path(os.environ.get("TEMP") or os.environ.get("TMP") or str(REPO)) / "neyvia-change-check-journey"
ENDED = {"completed", "failed", "interrupted", "cancelled", "waiting_input", "waiting_approval"}


def _wait_run(service, session_id: str, timeout: float) -> dict:
    """Until the chat's newest run has ended; returns the chat page."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        page = service.call("connected_session_read_command", {"id": session_id, "limit": 40}, timeout=60) or {}
        if (page.get("run") or {}).get("state") in ENDED:
            return page
        time.sleep(1.5)
    raise AssertionError(f"first reply: the chat did not finish within {int(timeout)} s")


def chat_journey(port: int, out: Path, *, build: Path | None = None, app: str = "claude-code", model: str = "haiku",
                 timeout: float = 180) -> dict:
    """The shortest real chat journey, in a hidden browser on a scratch service: open a chat, send a message, see the
    reply and its finish card, go home, and open the chat again from the sidebar. Every step is timed; a failure names
    the step and says why in plain words."""
    import random
    from playwright.sync_api import sync_playwright
    from .neyvia_apply import Service
    if not enabled("NEYVIA_JOURNEY_CHECK"):
        return {"check": "journey", "journey": "chat", "verdict": "off",
                "line": "The chat journey is switched off (NEYVIA_JOURNEY_CHECK=0)."}
    if port == 47881:
        raise ValueError("The journey never runs against the live service on 47881; use a scratch port.")
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    steps: list[dict] = []
    word = "".join(random.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(6))
    report = {"check": "journey", "journey": "chat", "port": port, "app": app, "model": model, "steps": steps,
              "build": str(build) if build else None, "out": str(out)}

    def step(name: str, ok: bool, detail: str, at: float) -> None:
        steps.append({"step": name, "ok": bool(ok), "detail": detail, "seconds": round(time.perf_counter() - at, 2)})
        if not ok:
            raise AssertionError(f"{name}: {detail}")

    service = Service(port)
    origin = service.origin
    try:
        at = time.perf_counter()
        JOURNEY_FOLDER.mkdir(parents=True, exist_ok=True)
        title = f"Journey check {word}"
        def ours() -> set[str]:
            # Chats in the temp folder are Neyvia's own test chats: hidden from the sidebar, listed on request.
            listing = service.call("connected_sessions_list_command", {"limit": 60, "includeHarness": True, "query": "Journey check"}, timeout=60)
            return {row["id"] for row in listing.get("sessions") or []
                    if os.path.normcase(str(row.get("cwd") or "")) == os.path.normcase(str(JOURNEY_FOLDER))}
        known = ours()
        made = service.call("connected_session_new_command", {
            "app": app, "cwd": str(JOURNEY_FOLDER), "requestId": "journey-" + word.lower(),
            "message": f"{title}: reply with the single word READY and nothing else.", "options": {"model": model}}, timeout=120)
        session_id = made.get("sessionId")
        deadline = time.monotonic() + 90
        while not session_id and time.monotonic() < deadline:  # a new chat is named by its first event
            time.sleep(2)
            fresh = ours() - known
            session_id = next(iter(fresh), None) if len(fresh) == 1 else None
        step("start a chat", bool(session_id), f"{app} chat on {model} started" if session_id else "the chat got no id", at)
        report["chat"] = session_id
        at = time.perf_counter()
        first = _wait_run(service, session_id, timeout)
        state = (first.get("run") or {}).get("state")
        step("first reply", state == "completed", "the chat answered its first message" if state == "completed"
             else f"the first run ended {state}: {(first.get('run') or {}).get('error') or 'no reason given'}", at)
        cookies = [{"name": c.name, "value": c.value, "url": origin, "httpOnly": True, "sameSite": "Strict"} for c in service.cookies]
        with sync_playwright() as play:
            browser = play.chromium.launch(headless=True, executable_path=_browser_path())
            try:
                context = browser.new_context(viewport=VIEWPORTS["desktop"], service_workers="block", device_scale_factor=1)
                context.add_cookies(cookies)
                if build:
                    root = Path(build).resolve()

                    def serve(route, request):
                        path = request.url[len(origin):].split("?", 1)[0].lstrip("/")
                        if path.startswith(("api/", "health", "ws")) or request.method != "GET":
                            return route.continue_()
                        file = (root / path).resolve() if path else root / "index.html"
                        if not file.is_file() or root not in file.parents and file != root / "index.html":
                            file = root / "index.html"
                        return route.fulfill(path=str(file))
                    context.route(origin + "/**", serve)
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error: errors.append(str(error)[:300]))
                at = time.perf_counter()
                page.goto(f"{origin}/control?chat={session_id}", wait_until="domcontentloaded", timeout=30000)
                composer = page.locator("textarea").last
                composer.wait_for(timeout=30000)
                page.get_by_text("READY", exact=False).first.wait_for(timeout=30000)
                page.wait_for_timeout(800)
                cards_before = page.locator("[data-turn-finish]").count()
                step("open the chat", True, f"the chat shows its first reply and the message box ({cards_before} finish card)", at)
                at = time.perf_counter()
                composer.click()
                composer.fill(f"Reply with only this word written backwards, nothing else: {word}")
                composer.press("Enter")
                page.wait_for_timeout(600)
                page.screenshot(path=str(out / "journey-1-sent.png"))
                step("send a message", True, "typed in the message box and sent with Enter", at)
                at = time.perf_counter()
                try:
                    page.get_by_text(word[::-1], exact=False).first.wait_for(timeout=int(timeout * 1000))
                    ok = True
                except Exception:  # noqa: BLE001 - reported as the step's plain reason
                    ok = False
                page.screenshot(path=str(out / "journey-2-reply.png"))
                step("see the reply", ok, f"the reply {word[::-1]} appeared" if ok else f"no reply showing {word[::-1]} within {int(timeout)} s", at)
                at = time.perf_counter()
                deadline = time.monotonic() + 60
                while page.locator("[data-turn-finish]").count() <= cards_before and time.monotonic() < deadline:
                    page.wait_for_timeout(500)
                cards = page.locator("[data-turn-finish]").count()
                card = " ".join(page.locator("[data-turn-finish]").last.inner_text().split())[:160] if cards else ""
                page.screenshot(path=str(out / "journey-3-finish.png"))
                step("see the finish card", cards > cards_before,
                     f'the finish card reads "{card}"' if cards > cards_before else "the reply has no finish card under it after 60 s", at)
                at = time.perf_counter()
                page.goto(f"{origin}/control", wait_until="domcontentloaded", timeout=30000)
                _settle(page)
                # Test chats live in the temp folder, which the sidebar hides on purpose, so the chat is reopened by
                # its link (the address a sidebar row opens) after a fresh load of the home screen.
                try:
                    row = page.get_by_text(title, exact=False)
                    if row.count():
                        row.first.click()
                        how = "from its row on the home screen"
                    else:
                        page.goto(f"{origin}/control?chat={session_id}", wait_until="domcontentloaded", timeout=30000)
                        how = "by its link from the home screen"
                    page.get_by_text(word[::-1], exact=False).first.wait_for(timeout=30000)
                    page.locator("[data-turn-finish]").nth(cards_before).wait_for(timeout=30000)
                    ok, why = True, f"the chat reopened {how} with the reply and its finish card"
                except Exception as exc:  # noqa: BLE001
                    ok, why = False, f"the chat did not reopen with its reply and finish card ({type(exc).__name__})"
                page.screenshot(path=str(out / "journey-4-reopened.png"))
                step("open the chat again", ok, why, at)
                if errors:
                    report["pageErrors"] = errors[:5]
            finally:
                browser.close()
        report["verdict"] = "passed"
    except AssertionError as exc:
        report.update(verdict="failed", reason=str(exc))
    except Exception as exc:  # noqa: BLE001 - a crash in the journey is a failure with its cause
        where = f"after '{steps[-1]['step']}'" if steps else "before the first step"
        report.update(verdict="failed", reason=f"{where}: {type(exc).__name__}: {str(exc)[:300]}")
    report["seconds"] = round(time.perf_counter() - started, 1)
    report["line"] = (f"Chat journey passed: sent a message, saw the reply and the finish card, reopened the chat ({report['seconds']:g} s)."
                      if report["verdict"] == "passed" else f"Chat journey failed at {report['reason']} ({report['seconds']:g} s).")
    (out / "journey.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


# ---------------------------------------------------------------- the runner: fast checks first, slow ones where touched

# Files whose change can break the chat journey (send, reply, finish card, reopen).
CHAT_PATHS = re.compile(r"^web/src/neyvia/next/(?:Nx|nx)(?:Thread|Message|Turn|Composer|Store|Shell|Sidebar|Summary|Finish|Chat)|"
                        r"^web/src/neyvia/next/nxStore\.js$|^src/grant_agent/connected_sessions/|"
                        r"^src/grant_agent/(?:web_backend|web_backend_chat|chat_run_control|neyvia_ui_api)\.py$")
CODE = (".py", ".js", ".jsx", ".mjs", ".css", ".json")


def journey_catalog() -> list[str]:
    """Every user journey the runner could walk: the chat journey here, plus the existing journey runners and
    journey adapters of the proof verifier."""
    from .proof_verifier import ADAPTERS, RUNNERS
    return ["chat", *sorted(name for name in {**ADAPTERS, **RUNNERS} if "journey" in name)]


def _syntax(files: list[str], base: Path = REPO) -> dict:
    """The changed files still parse: Python compiles, JSON loads, scripts and styles transform with esbuild."""
    started, problems, checked = time.perf_counter(), [], 0
    scripts = []
    for name in files:
        path = base / name
        if not path.is_file():
            continue
        if name.endswith(".py"):
            checked += 1
            try:
                compile(path.read_text(encoding="utf-8"), name, "exec")
            except (SyntaxError, ValueError) as exc:
                problems.append(f"{name}: {exc}")
        elif name.endswith(".json"):
            checked += 1
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                problems.append(f"{name}: {exc}")
        elif name.endswith((".js", ".jsx", ".mjs", ".css")) and name.startswith(("web/", "scripts/", "src/")):
            scripts.append(name)
    esbuild = REPO / "node_modules/esbuild/bin/esbuild"
    if scripts and esbuild.exists():
        checked += len(scripts)
        out = WORK / "syntax"
        # NxTurnSummary.jsx and nxTurnSummary.js would both write nxTurnSummary.js on Windows; the hash keeps them apart.
        result = subprocess.run(["node", str(esbuild), *scripts, "--log-level=error", "--loader:.js=jsx", "--outdir=" + str(out),
                                 "--entry-names=[dir]/[name]-[hash]"],
                                cwd=base, capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDDEN)
        if result.returncode:
            problems.append(" ".join(result.stderr.split())[:600])
        shutil.rmtree(out, ignore_errors=True)
    return {"check": "files parse", "ok": not problems, "files": checked, "problems": problems,
            "seconds": round(time.perf_counter() - started, 2),
            "fix": "Fix the syntax error named above." if problems else None}


def _module_map() -> dict:
    started = time.perf_counter()
    try:
        from .module_map import check
        result, ok, problem = check(), True, None
    except Exception as exc:  # noqa: BLE001 - the check's own words are the reason
        result, ok, problem = {}, False, str(exc)
    return {"check": "module map", "ok": ok, "problems": [problem] if problem else [], "files": result.get("files"),
            "seconds": round(time.perf_counter() - started, 2),
            "fix": "Run python scripts/generate_module_map.py, review the change and commit it." if not ok else None}


def _manuals() -> dict:
    started = time.perf_counter()
    result = subprocess.run([sys.executable, "scripts/cl_compile_manuals.py", "--check"], cwd=REPO, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=600, **HIDDEN)
    tail = " ".join((result.stdout + result.stderr).split())[-500:]
    return {"check": "manuals compile", "ok": result.returncode == 0, "problems": [] if result.returncode == 0 else [tail],
            "seconds": round(time.perf_counter() - started, 2),
            "fix": "Run python scripts/cl_compile_manuals.py, then build_fixcl_manual_cache.py, and commit." if result.returncode else None}


AREA_WORKER = """import json, os, sys
sys.path.insert(0, sys.argv[3])
from grant_agent.proof_verifier import _run_area
try:
    # Fixture and journey ports as the gate's worker assigns them, on its second admitted block (48871-48879), so a
    # change check never shares listeners with a self-check, which uses 49081-49089.
    from grant_agent.contract_gate import proof_manifest_rows
    from grant_agent.proof_ports import configure_asyncio, configure_ports
    admitted = list(range(48871, 48880))
    os.environ["NEYVIA_GATE_ASSIGNED_PORTS"] = os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = "48871-48879"
    manifest = {row["area"]: row for row in proof_manifest_rows()}.get(sys.argv[1], {})
    if "portRoles" in manifest:
        admitted = [48877, 48878]
        configure_ports(admitted, roles=manifest["portRoles"], phases=manifest.get("portPhases"))
        os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = ",".join(map(str, admitted))
    else:
        configure_ports(admitted[:6])
    if manifest.get("portRoles") or "portRoles" not in manifest:
        configure_asyncio(admitted[:6], pairs=manifest.get("asyncioLoops", 1))
    report = _run_area(sys.argv[1], sys.argv[2])
except Exception as exc:  # the area's own failure, reported as its result
    report = {"area": sys.argv[1], "ok": False, "error": type(exc).__name__ + ": " + str(exc)[:400]}
ok = report.get("ok") is True
# A self-check area fails through its cases; name them so the one line says which check broke and why.
cases = "; ".join(f"{row.get('id')}: {str(row.get('error') or 'failed')[:160]}" for row in report.get("cases") or [] if not row.get("ok"))
print(json.dumps({"area": sys.argv[1], "ok": ok, "error": None if ok else report.get("error") or cases or report.get("status"),
                  "contracts": report.get("contracts") or []}))
"""


def _area(area: str, timeout: float = 600) -> dict:
    """One proof area in its own interpreter, on disposable state with an isolated home, the way the self-check runs
    it (proof_verifier._run_area), so no area can reach the live install or the person's sign-ins."""
    import tempfile
    import uuid
    from .subprocess_utils import stop_owned_process
    from .worker_wall import strip_live
    # Outside the source tree, like the gate's D:/NeyviaRuns roots: the store refuses to install from inside Neyvia's source.
    root = Path(os.environ.get("NEYVIA_CHANGE_CHECK_AREA_ROOT") or Path(tempfile.gettempdir()) / "neyvia-change-check-areas") / f"{area}-{uuid.uuid4().hex[:8]}"
    env = strip_live(site="change-check:area", credentials=True)
    for key in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL", "FLUXIO_WORKSPACE_ROOT"):
        env.pop(key, None)
    # Like the self-check's gate: installed tooling (a browser needs the real user folders) finds the real home here.
    env.setdefault("NEYVIA_GATE_RESOURCE_HOME", str(Path.home()))
    from .runs_root import kept_for_child
    env.update(kept_for_child())
    for key in ("HOME", "USERPROFILE", "CODEX_HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        (root / "home" / key.lower()).mkdir(parents=True, exist_ok=True)
        env[key] = str(root / "home" / key.lower())
    (root / "home/userprofile/AppData/Local").mkdir(parents=True, exist_ok=True)  # Chrome refuses to start in a profile without it
    browsers = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    if browsers.is_dir():
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browsers))
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and Path(p).is_dir() and Path(p).name.lower() == "site-packages")
    env.update(NEYVIA_TOOL_AUTO_UPDATE="0", FLUXIO_WATCHDOG_AUTOSTART="0", NEYVIA_COORDINATOR_AUTOSTART="0", NEYVIA_PROOF_LOW_PRIORITY="1")
    started = time.perf_counter()
    process = subprocess.Popen([sys.executable, "-c", AREA_WORKER, area, str(root / "state"), str(REPO / "src")], cwd=REPO, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **HIDDEN)
    try:
        said, wrong = process.communicate(timeout=timeout)
        line = next((row for row in reversed(said.splitlines()) if row.startswith("{")), "")
        result = json.loads(line) if line else {"area": area, "ok": False, "error": " ".join(wrong.split())[-300:] or "no result"}
    except subprocess.TimeoutExpired:
        stop_owned_process(process)  # with what it started: a checker left behind held the pipe, and the update waited for it
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass  # something it started still holds the pipe; the answer is known already
        result = {"area": area, "ok": False, "error": f"ran out of time after {int(timeout)} s"}
    result["seconds"] = round(time.perf_counter() - started, 1)
    shutil.rmtree(root, ignore_errors=True)
    return result


def _contracts(areas: list[str], jobs: dict) -> dict:
    """The outcome contracts that name a changed file, area by area."""
    started = time.perf_counter()
    rows = [_area(area) for area in areas]
    failed = [f"{row['area']}: {str(row.get('error') or 'failed')[:200]}" for row in rows if not row["ok"]]
    return {"check": "contracts", "ok": not failed and bool(rows), "areas": areas, "byArea": rows,
            "contracts": sum(len(jobs.get(area, [])) for area in areas), "problems": failed,
            "seconds": round(time.perf_counter() - started, 2),
            "fix": "Open the failing area's report and fix the change, or the contract if the outcome changed on purpose." if failed else None}


def plan(files: list[str]) -> dict:
    """What to run for these changed files, cheapest first, and what is skipped and why."""
    from .contract_gate import select
    from .proof_verifier import ADAPTERS, RUNNERS
    code = [name for name in files if name.endswith(CODE)]
    chosen = select(files) if code else {"jobs": {}, "uncovered": [], "contracts": {}}
    jobs = chosen["jobs"]
    fast_areas = sorted(area for area in jobs if area in ADAPTERS and "journey" not in area)
    slow_areas = sorted(area for area in jobs if area not in fast_areas)
    journeys = (["chat"] if any(CHAT_PATHS.search(name) for name in files) else []) + [a for a in slow_areas if "journey" in a]
    browser_areas = [area for area in slow_areas if "journey" not in area and area in RUNNERS]
    fast = ["files parse", "module map"] + (["manuals compile"] if any(name.startswith("manuals/") for name in files) else []) \
        + (["contracts"] if fast_areas else [])
    return {"files": files, "fast": fast, "fastAreas": fast_areas, "journeys": journeys, "browserAreas": browser_areas,
            "screens": touched_screens(files) if enabled("NEYVIA_VISUAL_CHECK") else [],
            "skippedJourneys": [name for name in journey_catalog() if name not in journeys],
            "uncovered": chosen.get("uncovered", []), "jobs": jobs}


def _line(report: dict) -> str:
    def n(count, word):
        return f"{count} {word}{'' if count == 1 else 's'}"
    ran = [n(len(report["fast"]), "fast check")]
    if report["journeysRun"]:
        ran.append(f"{n(len(report['journeysRun']), 'journey')} ({', '.join(report['journeysRun'])})")
    if report["browserRun"]:
        ran.append(f"{n(len(report['browserRun']), 'browser check')} ({', '.join(report['browserRun'])})")
    if report["visualRun"]:
        ran.append(f"the visual check ({', '.join(report['visualRun'])})")
    text = "Ran " + (", ".join(ran[:-1]) + " and " + ran[-1] if len(ran) > 1 else ran[0])
    skipped = [f"{n(len(report['skippedJourneys']), 'journey')} (untouched)"] if report["skippedJourneys"] else []
    if report.get("slowSkippedWhy"):
        skipped.append(report["slowSkippedWhy"])
    text += ("; skipped " + "; ".join(skipped)) if skipped else ""
    failed = [row for row in report["results"] if row.get("ok") is False]
    verdict = f" {n(len(failed), 'check')} failed: {failed[0]['check']}." if failed else " All passed."
    return f"{text}.{verdict} ({report['seconds']:g} s)"


def run(files: list[str], *, port: int | None = None, before: str | None = None, after: str | None = None,
        chat: str = "", out: Path | None = None, stop_on_fast_failure: bool = True) -> dict:
    """Fast checks first, then the slow ones only for the touched areas (when a scratch port is given)."""
    started = time.perf_counter()
    out = out or WORK / time.strftime("run-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if not enabled("NEYVIA_CHANGE_CHECKS"):
        return {"verdict": "off", "line": "Change checks are switched off (NEYVIA_CHANGE_CHECKS=0)."}
    chosen = plan(files)
    report = {**chosen, "results": [], "journeysRun": [], "browserRun": [], "visualRun": [], "out": str(out)}
    for name in chosen["fast"]:
        row = {"files parse": lambda: _syntax(files), "module map": _module_map, "manuals compile": _manuals,
               "contracts": lambda: _contracts(chosen["fastAreas"], chosen["jobs"])}[name]()
        row["cost"] = "fast"
        report["results"].append(row)
    fast_failed = any(row["ok"] is False for row in report["results"])
    if fast_failed and stop_on_fast_failure:
        report["slowSkippedWhy"] = "the slow checks (a fast check failed first)"
    elif port is None:
        report["slowSkippedWhy"] = "the slow checks (no scratch service given)" if chosen["journeys"] or chosen["screens"] else ""
    elif port == 47881:
        raise ValueError("Change checks never run against the live service on 47881; use a scratch port.")
    else:
        for name in chosen["journeys"]:
            if name == "chat" and enabled("NEYVIA_JOURNEY_CHECK"):
                result = chat_journey(port, out / "journey-chat")
                report["results"].append({"check": "chat journey", "ok": result["verdict"] == "passed", "cost": "slow",
                                          "seconds": result["seconds"], "problems": [] if result["verdict"] == "passed" else [result.get("reason")],
                                          "line": result["line"]})
                report["journeysRun"].append("chat")
        existing = [name for name in chosen["journeys"] if name != "chat"] + chosen["browserAreas"]
        if existing and enabled("NEYVIA_JOURNEY_CHECK"):
            row = _contracts(existing, chosen["jobs"])
            row.update(check="journey and browser runners", cost="slow")
            report["results"].append(row)
            report["journeysRun"] += [name for name in existing if "journey" in name]
            report["browserRun"] += [name for name in existing if "journey" not in name]
        if chosen["screens"]:
            result = visual_check(port, files, out / "visual", before=before, after=after, chat=chat)
            report["results"].append({"check": "visual check", "ok": result.get("verdict") != "flagged", "cost": "slow",
                                      "seconds": result.get("seconds"), "problems": [result.get("line")] if result.get("verdict") == "flagged" else [],
                                      "line": result.get("line")})
            report["visualRun"] = chosen["screens"]
    report["seconds"] = round(time.perf_counter() - started, 1)
    report["verdict"] = "failed" if any(row.get("ok") is False for row in report["results"]) else "passed"
    report["line"] = _line(report)
    (out / "change-check.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report
