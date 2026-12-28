"""Keep the browser on one owner thread across HTTP requests and SDK tool calls."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Timer
from pathlib import Path
from urllib.parse import urlparse
import hashlib
import json
import time
import uuid

from .situation_browser import SETTLE_MS
from .taste_lens import _SEEN_SCRIPT

# In the app's page, before its own scripts: what the preview's rules refused. The page itself is told, and nobody else.
_NOT_ALLOWED = """(() => {
  const rows = []; Object.defineProperty(window, "__neyviaNotAllowed", { value: rows });
  addEventListener("securitypolicyviolation", event => {
    const inside = ["inline", "eval", "wasm-eval", ""].includes(event.blockedURI);
    if (rows.length < 12) rows.push({ inside, what: (inside ? event.effectiveDirective + " " + ((event.sourceFile || location.href).split(/[?#]/)[0].split("/").pop() || "index.html") + " line " + event.lineNumber
      : String(event.blockedURI)).slice(0, 200) });
  });
})();"""
_SHOWS_SOMETHING = """() => Boolean(document.body) && (document.body.innerText.trim() !== ""
  || [...document.querySelectorAll("canvas, svg, img, video, input, button, select, textarea")].some(el => {
    const box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== "hidden"; }))"""
# Outcomes that only repeat what the check typed: the text of a field, and nothing the app did with it.
_ONLY_TYPED = """(rows, typed) => rows.map(row => {
  let found = []; try { found = [...document.querySelectorAll(row.selector || "")]; } catch {}
  return row.kind === "selector_text" && typed.some(text => text.includes(row.value)) && found.length > 0
    && found.every(el => ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)); })"""
_TEST_SECONDS = 150  # twelve steps of five seconds, opening twice, and some air


def _outcome(row):
    return " ".join(str(row[name]) for name in ("selector", "value") if row.get(name))


class SituationService:
    def __init__(self, root):
        self.root = root
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="neyvia-situation")
        self.server = None
        self.gate = Lock()

    def _call(self, verb, work_id, arguments, may_change):
        if self.server is None:
            from .neyvia_mcp import NeyviaMCPServer
            from .ui_tools import UiToolSurface
            self.server = NeyviaMCPServer(self.root)
            # This adapter owns its attachment; HTTP worker threads never touch it.
            self.server.ui_tools = UiToolSurface(workspace_root=self.root)
        return self.server.situations.call(verb, work_id, arguments, may_change=may_change)

    def call(self, verb, work_id, arguments, *, may_change=False):
        if not self.gate.acquire(blocking=False):
            raise RuntimeError("Browser observation is busy; wait for the active request")
        try:
            # Do not timeout an effect then report that it never ran. The existing
            # browser calls bound navigation and actions; their receipt survives.
            return self.executor.submit(self._call,verb,work_id,arguments,may_change).result()
        finally:
            self.gate.release()

    def run_app_factory_journey(self, *, job_id, url, source_digest, template):
        """Run the local starter's saved journey in an isolated page, at the preview's own address: no sign-in is involved."""
        return self._in_the_preview(url, lambda: self._drive_app_factory_journey(job_id, url, source_digest, template))

    def run_app_factory_check(self, *, job_id, url, source_digest, check=None, check_sha256=""):
        """Open an app that is no longer the starter, in the same place, and do its own check. Without a check this says only
        whether the app opens."""
        return self._in_the_preview(url, lambda: self._drive_app_factory_check(job_id, url, source_digest, check, check_sha256))

    def _in_the_preview(self, url, drive):
        if not self.gate.acquire(blocking=False):
            raise RuntimeError("Browser observation is busy; wait for the active request")
        try:
            return self.executor.submit(self._drive_the_preview, url, drive).result()
        finally:
            self.gate.release()

    def _drive_the_preview(self, url, drive):
        if self.server is None:
            from .neyvia_mcp import NeyviaMCPServer
            from .ui_tools import UiToolSurface
            self.server = NeyviaMCPServer(self.root)
            self.server.ui_tools = UiToolSurface(workspace_root=self.root)
        self.server.preview_port = urlparse(url).port  # the service's own address, built by the service itself
        browser, ended = self.server.ui_tools.observer.browser_runtime, []

        def end():
            ended.append(True)
            browser._abandon()
        # A script that runs without an end also stops every question to the page. Only ending the browser ends that.
        watch = Timer(_TEST_SECONDS, end)
        watch.daemon = True
        watch.start()
        try:
            return drive()
        except Exception as exc:
            if ended or type(exc).__name__ in {"TimeoutError", "PageTimeout"}:
                raise RuntimeError("The app did not finish opening or stopped answering, so the test was ended. Something in it may run "
                                   "without an end. Use Change it to have an agent repair it, then press Test it again.") from exc
            raise
        finally:
            watch.cancel()
            self.server.preview_port = None

    def _drive_app_factory_check(self, job_id, url, source_digest, check, check_sha256):
        from .local_browser_authority import guard_browser_page
        from .taste_lens import laya_journey_manifest, run_journey
        self.server._approved_browser_url(url)
        run_id = uuid.uuid4().hex
        proof_dir = Path(self.root) / ".agent_control" / "app_factory_tests" / job_id
        proof_dir.mkdir(parents=True, exist_ok=True)
        screenshot = proof_dir / (run_id + ".png")
        problems = []

        def problem(words):
            if words not in problems and len(problems) < 12:
                problems.append(words[:300])

        def told(message):
            words = str(message.text)
            # What could not be loaded, and what the preview does not allow, are named below in plain words.
            if message.type == "error" and not words.startswith("Failed to load resource") and "Content Security Policy" not in words:
                problem("The app reports an error: " + words)

        def file_named(address):
            return address.split("?")[0].removeprefix(url) or "its first page"

        def answered(response):
            if response.status >= 400 and urlparse(response.url).path != "/favicon.ico":
                problem("The app asks for a file it does not have: " + file_named(response.url))

        def failed(request):
            # A module that is not there is told only this way. What the page drops because it is opened again is no failure.
            if not leaving and request.url.startswith(url) and "/__neyvia/" not in request.url:
                problem("The app asks for a file it does not have: " + file_named(request.url))

        leaving = []
        browser = self.server.ui_tools.observer.browser_runtime
        with browser.page(width=1280, height=900) as page:
            guard_browser_page(self.root, page, url, legacy_ports=set(), app_factory=True, preview_port=self.server.preview_port)
            page.on("pageerror", lambda error: problem("The app stops with an error: " + (str(error).splitlines() or ["unknown"])[0]))
            page.on("console", told)
            page.on("response", answered)
            page.on("requestfailed", failed)
            page.add_init_script(_NOT_ALLOWED)
            page.goto(url, wait_until="load", timeout=30000)
            until = time.monotonic() + 5
            while not (shown := page.evaluate(_SHOWS_SOMETHING)) and time.monotonic() < until:
                page.wait_for_timeout(100)
            page.wait_for_timeout(500)  # an error in what the app does first comes a moment after the page is there

            def refused():
                for row in page.evaluate("() => window.__neyviaNotAllowed || []"):
                    problem("The preview runs scripts and styles from files only. This app has one inside its page or makes one there: " + row["what"]
                            if row["inside"] else "The app asks for something outside itself, which the preview does not load: " + row["what"])
            refused()
            steps, unmet, status, detail = [], [], "", ""
            if shown and not problems and check:
                goal = str(check["goal"]).strip()
                manifest = laya_journey_manifest(url, goal, {"actions": check["actions"], "expect": check["expect"]})
                everything = [row for step in manifest["required_actions"] for row in step["expectations"]] + check["expect"]
                there = page.evaluate(f"({_SEEN_SCRIPT.strip()})({json.dumps(everything + check['reload'])})")["met"]
                done = run_journey(page, manifest, opened=url)
                steps, unmet = done["steps"], done["unmet"]
                refused()
                typed = [step["value"] for step in check["actions"] if step["kind"] in {"fill", "select"}]
                echo = page.evaluate(f"({_ONLY_TYPED})({json.dumps(everything)}, {json.dumps(typed)})") if done["passed"] else []
                if not done["passed"]:
                    last = next((step["label"] for step in steps if not step["passed"]), "")
                    status = f'the step "{last}"' if last else "what must be there at the end"
                    detail = done["error"] or "After it this was not there: " + "; ".join(_outcome(row) for row in unmet)
                elif all(before or same for before, same in zip(there, echo + [False] * len(check["reload"]))):
                    status = "a check that sees no change"
                    detail = ("Everything the app's own check looks for was there before its steps, or is only what the check typed itself, "
                              "so it does not show that the app works.")
                elif check["reload"]:
                    page.wait_for_timeout(SETTLE_MS)
                    leaving.append(True)
                    page.goto(url, wait_until="load", timeout=30000)  # where the app starts, also when a step led to another page of it
                    leaving.clear()
                    again = run_journey(page, {**manifest, "required_actions": [], "expectations": [], "ready_expectations": check["reload"],
                                               "ready_timeout_ms": 5000}, opened=url)
                    refused()
                    if not again["passed"]:
                        unmet, status = again["unmet"], "opening the app again"
                        detail = again["error"] or "This was gone: " + "; ".join(_outcome(row) for row in unmet)
            if not shown:
                status, detail = "an empty page", "The app opened and showed nothing."
            if problems:
                status, detail = "an error in the app", " ".join(problems[:4])
            opened = bool(shown) and not problems
            accepted = bool(check) and opened and not status
            if accepted:
                status, detail = "verified", "Its own check passed: " + goal
            elif not status:
                status = "a missing check of what the app should do"
                detail = "The app opens, shows something and has no errors. What it should do was not tested, because it has no check of its own."
            pixels = page.screenshot(path=str(screenshot), full_page=True)
        run = {"journeyId": "own-check-v1" if check else "opens-v1", "runId": run_id, "sourceDigest": source_digest, "checkSha256": check_sha256,
               "status": status, "detail": detail, "opened": opened, "accepted": accepted, "taskComplete": accepted,
               "problems": problems, "steps": steps, "unmet": unmet}
        (proof_dir / (run_id + ".json")).write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"run": run, "cleanupRun": {}, "sourceSha256": source_digest, "screenshotPath": str(screenshot),
                "screenshotSha256": hashlib.sha256(pixels).hexdigest(), "cleanupScreenshotPath": "", "cleanupScreenshotSha256": ""}

    def _drive_app_factory_journey(self, job_id, url, source_digest, template):
        from .situation_interface import SituationStore
        self.server._approved_browser_url(url)
        if template not in {"checklist", "notes"}:
            raise ValueError("The built-in browser journey supports checklist and notes starters only")
        work_id = "app-factory:" + job_id
        store = SituationStore(self.root, work_id)
        run_id = uuid.uuid4().hex
        test_value = "Neyvia journey " + run_id[:12]
        noun = "Note" if template == "notes" else "Item"
        verb = "Save note" if template == "notes" else "Add item"
        steps = [
            {"target": {"role": "textbox", "name": noun}, "action": "fill",
             "args": {"value": test_value},
             "assertions": [{"kind": "text_contains", "text": test_value, "contains": True}]},
            {"target": {"role": "button", "name": verb}, "action": "click",
             "args": {}, "assertions": [{"kind": "added", "role": "checkbox",
                                         "name": "Mark " + test_value + " complete", "equals": 1}]},
        ]
        acceptance = [{"kind": "text_contains", "text": test_value, "contains": True}]
        browser = self.server.ui_tools.observer.browser_runtime
        with browser.page(width=1280, height=900) as page:
            self.server.ui_tools.attached_page = page
            self.server.situations.page_identity = None
            try:
                state = store._read()
                store.define(
                    "Add an item, verify persistence, remove it, and verify removal after reload.",
                    ["Only the selected local App Factory preview may be changed."],
                    ["A new list item appears.", "Its text remains after reload.",
                     "Removal persists after a second reload."],
                    expected_revision=state["revision"], source="operator:app-factory-test",
                )
                self.server.situations.call("observe", work_id, {"url": url}, may_change=True)
                self.server.situations.call("journey", work_id, {
                    "operation": "save", "journeyId": "starter-add-and-reload-v1",
                    "steps": steps, "acceptance": acceptance,
                    "sourceDigest": source_digest,
                }, may_change=True)
                run = self.server.situations.call("journey", work_id, {
                    "operation": "replay", "journeyId": "starter-add-and-reload-v1",
                    "runId": run_id, "sourceDigest": source_digest,
                    "reload": True, "reloadAssertions": acceptance,
                }, may_change=True)
                proof_dir = Path(self.root) / ".agent_control" / "app_factory_tests" / job_id
                proof_dir.mkdir(parents=True, exist_ok=True)
                screenshot = proof_dir / (run_id + ".png")
                pixels = page.screenshot(path=str(screenshot), full_page=True)
                cleanup = {}
                cleanup_screenshot = None
                cleanup_hash = ""
                if run.get("accepted") is True:
                    absent = [
                        {"kind": "count", "role": "checkbox",
                         "name": "Mark " + test_value + " complete", "equals": 0},
                        {"kind": "text_contains", "text": test_value, "contains": False},
                    ]
                    self.server.situations.call("journey", work_id, {
                        "operation": "save", "journeyId": "starter-remove-and-reload-v1",
                        "steps": [{"target": {"role": "button", "name": "Remove"},
                                   "action": "click", "args": {},
                                   "assertions": [{"kind": "removed", "role": "checkbox",
                                                   "name": "Mark " + test_value + " complete", "equals": 1}]}],
                        "acceptance": absent, "sourceDigest": source_digest,
                    }, may_change=True)
                    cleanup = self.server.situations.call("journey", work_id, {
                        "operation": "replay", "journeyId": "starter-remove-and-reload-v1",
                        "runId": run_id + "-remove", "sourceDigest": source_digest,
                        "reload": True, "reloadAssertions": absent,
                    }, may_change=True)
                    cleanup_screenshot = proof_dir / (run_id + "-removed.png")
                    cleanup_pixels = page.screenshot(path=str(cleanup_screenshot), full_page=True)
                    cleanup_hash = hashlib.sha256(cleanup_pixels).hexdigest()
                return {"run": run, "cleanupRun": cleanup, "sourceSha256": source_digest,
                        "screenshotPath": str(screenshot),
                        "screenshotSha256": hashlib.sha256(pixels).hexdigest(),
                        "cleanupScreenshotPath": str(cleanup_screenshot) if cleanup_screenshot else "",
                        "cleanupScreenshotSha256": cleanup_hash}
            finally:
                self.server.ui_tools.attached_page = None
                self.server.situations.page_identity = None

    def close(self):
        with self.gate:
            if self.server is not None:
                self.executor.submit(self.server.ui_tools.close).result()
            self.executor.shutdown(wait=True)
