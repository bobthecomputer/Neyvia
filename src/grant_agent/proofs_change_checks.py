"""Self-check for "every change checks itself, and updates switch safely" (plan 41, verify2 lane).

Contracts checks.*, switch.*, apply.*, selfcheck.*, release.* and modulemap.* in manuals/cl/updates.cl. Offline: no
service, browser or model is started; every case works on text, temporary folders and the functions' own refusals.
The real journeys, shots and switches these functions drive are proven by receipts named in the lane's HANDOFF.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SWITCHES = ("NEYVIA_CHANGE_CHECKS", "NEYVIA_VISUAL_CHECK", "NEYVIA_JOURNEY_CHECK", "NEYVIA_AFTER_SWITCH_CHECK",
            "NEYVIA_APPLY_PREVIEW", "NEYVIA_APPLY_PREVIEW_PORT", "NEYVIA_RELEASE_WEB_SOURCE", "NEYVIA_MODULE_MAP_TRACKED",
            "NEYVIA_MODULE_MAP_RELEASE_PARTS", "NEYVIA_VISUAL_RECHECK", "NEYVIA_VISUAL_FROZEN_DATA",
            "NEYVIA_APPLY_PARALLEL_CHECKS", "NEYVIA_AFTER_SWITCH_FOLLOW", "NEYVIA_ROLLOUT_INDEX", "CODEX_HOME",
            "NEYVIA_PROOF_FIX_LONGER", "NEYVIA_PROOF_STARTUP_TIMEOUT_SECONDS", "NEYVIA_PROOF_FIX_TIMEOUT_SECONDS",
            "NEYVIA_PROMOTE_HELPERS_ARE_TURNS", "NEYVIA_APPLY_CACHE_CHECK")


def _no_route_check(apply_module):
    """prove_frozen starts with the route-parity check in a real child process (its own contract covers it); the
    ordering checks here hand in stand-in processes and have no frozen release for it to read (4 Dec)."""
    from unittest import mock
    return mock.patch.object(apply_module, "check_frozen_routes", lambda backend: {"ok": True})


@contextmanager
def _switches(**values):
    saved = {key: os.environ.get(key) for key in SWITCHES}
    for key in SWITCHES:
        os.environ.pop(key, None)
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def fast_first():
    from . import change_checks as c
    files = ["web/src/neyvia/next/NxThread.jsx", "web/src/neyvia/next/nxNotifications.css"]
    chosen = c.plan(files)
    order = chosen["fast"][:2] == ["files parse", "module map"] and "manuals compile" not in chosen["fast"]
    chat = "chat" in chosen["journeys"] and "chat" in chosen["screens"] and "chat" not in chosen["skippedJourneys"]
    quiet = c.plan(["src/grant_agent/after_switch.py"])
    untouched = not quiet["journeys"] and not quiet["screens"] and "chat" in quiet["skippedJourneys"]
    report = {"fast": ["files parse", "module map"], "journeysRun": ["chat"], "browserRun": [], "visualRun": [],
              "skippedJourneys": ["a"] * 28, "results": [{"check": "files parse", "ok": True}], "seconds": 3.0}
    line = c._line(report) == "Ran 2 fast checks and 1 journey (chat); skipped 28 journeys (untouched). All passed. (3 s)"
    with _switches(NEYVIA_CHANGE_CHECKS="0"):
        off = c.run(files)["verdict"] == "off"
    ports = "configure_ports" in c.AREA_WORKER and "48871-48879" in c.AREA_WORKER and "49081" not in c.AREA_WORKER.replace("49081-49089", "")
    area = inspect.getsource(c._area)
    # Area state outside the source tree (the store refuses installs from inside it); a failed area names its failed cases.
    outside = "gettempdir()" in area and not re.search(r"\bWORK\b", area) and "cases" in c.AREA_WORKER
    return order and chat and untouched and line and off and ports and outside


def syntax():
    from .change_checks import _syntax
    with tempfile.TemporaryDirectory(prefix="change-check-") as folder:
        base = Path(folder)
        (base / "src").mkdir()
        (base / "src/good.py").write_text("x = 1\n", encoding="utf-8")
        (base / "src/bad.py").write_text("def broken(:\n", encoding="utf-8")
        (base / "src/bad.json").write_text("{\"a\": }", encoding="utf-8")
        bad = _syntax(["src/good.py", "src/bad.py", "src/bad.json"], base)
        good = _syntax(["src/good.py"], base)
    return bad["ok"] is False and len(bad["problems"]) == 2 and bad["fix"] and good["ok"] is True


def visual_vocabulary():
    from .change_checks import judge_raw, vocabulary
    rules = vocabulary()
    ids = {rule["id"] for rule in rules}
    design = {"raw-data", "missing-value", "tiny-text", "sideways-scroll"}
    plan_block = '[{\\"step\\": \\"Read the brief\\", \\"status\\": \\"completed\\"}, {\\"step\\": \\"Fix\\", \\"status\\": \\"pending\\"}]'
    raw = {"title": "chat", "viewport": {"width": 1440, "height": 900}, "nodes": [
        {"id": "plan", "role": "text", "text": plan_block, "bounds": [10, 10, 600, 40], "facts": {"fontSize": 14, "userContent": False}},
        {"id": "row", "role": "text", "text": "Exit not reported · Duration not reported", "bounds": [10, 60, 300, 18],
         "facts": {"fontSize": 13, "userContent": False}},
        {"id": "clean", "role": "text", "text": "Turn finished · 23 s · 2 files edited", "bounds": [10, 90, 300, 18],
         "facts": {"fontSize": 13, "userContent": False}}]}
    found = judge_raw(raw, rules)
    by_rule = {finding["rule"]: finding["text"] for finding in found}
    clean = not any(finding["text"].startswith("Turn finished") and finding["rule"] in design for finding in found)
    return design <= ids and "raw-data" in by_rule and "missing-value" in by_rule and clean


def after_switch_words():
    from . import after_switch as a
    output = ("PASS  health: the service answers and says it is fine\n"
              "FAIL  voice ready: voice is not ready (state error): no engine\n"
              "SKIP  self-check: the self-check is still running; look again in a minute\n")
    red = a.summarize(output, 1, 48418, 2.0)
    green = a.summarize("PASS  health: fine\nPASS  a chat opens: 3 chats listed\n", 0, 48418, 1.0)
    gone = a.summarize("", 2, 48418, 1.0)
    unknown = "PASS  health: fine\nFAIL  self-check: the self-check state is 'unknown': it has not run on this install.\n"
    real = a.summarize(unknown, 1, 48418, 1.0)
    skipped = a.summarize(unknown, 1, 48418, 1.0, no_self_check=True)
    with _switches(NEYVIA_AFTER_SWITCH_CHECK="0"):
        off = a.check(48418, None)["verdict"] == "off"
    # A service started with --skip-proof-self-check says so; a real install with no self-check stays red.
    honest = real["verdict"] == "failed" and skipped["verdict"] == "passed" and "--skip-proof-self-check" in skipped["line"]
    # A chat list that answered too late is slow, not gone: wait first, roll back only if chats never list (2 Nov).
    slow = a.summarize("FAIL  a chat opens: the service stopped answering this request (timed out)\n", 1, 48418, 1.0)
    empty = a.summarize("FAIL  a chat opens: the chat list answered with status 500 but no list of chats\n", 1, 48418, 1.0)
    honest = (honest and "give it a few minutes" in slow["line"] and slow["line"].index("give it a few minutes") < slow["line"].index("roll back")
              and empty["rows"][0]["whatToDo"] == a.WHAT_TO_DO["a chat opens"])
    return (red["verdict"] == "failed" and "What to do: Open Settings, Speech" in red["line"]
            and red["rows"][1]["whatToDo"] and green["verdict"] == "passed" and "2 checks passed" in green["line"]
            and gone["verdict"] == "unreachable" and "Roll back" in gone["line"] and off and honest)


def switch_runs_after_check():
    import importlib.util
    from . import neyvia_apply
    spec = importlib.util.spec_from_file_location("nx_promote_contract", REPO / "scripts/nx_promote.py")
    text = (REPO / "scripts/nx_promote.py").read_text(encoding="utf-8")
    serve_cli = ("after_check=True)" in text and "from grant_agent.after_switch import check" in text
                 and 'print(f"Also failed: {row' in text)  # every failure, not only the first (2 Nov red case)
    apply_source = inspect.getsource(neyvia_apply.run)
    # The check after the switch runs once the update reports done, so it never holds the Apply button (9 Nov).
    apply_end = apply_source.index('progress("done", ("Rolled back"') < apply_source.index("after_switch_check(port, data_root") \
        and '"afterSwitch": after' in apply_source
    return spec is not None and serve_cli and apply_end


def preview_first():
    from . import neyvia_apply as n
    source = inspect.getsource(n.run)
    # The whole update is tried on its preview copy before anything of it switches; an interface served ahead of the
    # service is first checked against the running service inside switch_interface (9 Nov: its own preview copy was
    # a second 40 s preview of the same interface).
    ordered = source.index("preview_check(source, folder") < source.index("switch_interface(folder, target)") \
        and "_check_ui(source, port" in inspect.getsource(n.run).split("def switch_interface", 1)[1].split("progress(\"switching\"", 1)[0]
    refused = []
    for port, preview in ((48418, "48418"), (48418, str(n.PORT))):
        with _switches(NEYVIA_APPLY_PREVIEW_PORT=preview):
            try:
                n.preview_check(REPO, REPO / "none", {}, port, [], lambda *a, **k: None)
            except RuntimeError as exc:
                refused.append("preview port" in str(exc))
    with _switches(NEYVIA_APPLY_PREVIEW="0"):
        off = n.preview_check(REPO, REPO / "none", {}, 48418, [], lambda *a, **k: None) == {"state": "off", "stamp": "none"}
    return ordered and refused == [True, True] and off and _preview_signed_in(n) and _preview_asks_no_account()


def _preview_asks_no_account() -> bool:
    """With the preview's switch the plan limits service starts no CLI (15 Dec: a preview opened a Claude session every
    few minutes on the owner's account)."""
    from unittest import mock
    from .connected_sessions import live_limits
    with tempfile.TemporaryDirectory(prefix="limits-") as folder, _switches(NEYVIA_PLAN_LIMITS="0"), \
            mock.patch.object(live_limits, "read_claude", side_effect=AssertionError), mock.patch.object(live_limits, "read_codex", side_effect=AssertionError):
        service = live_limits.LiveLimits(folder)
        service.collect()
        return {row["status"] for row in service.providers.values()} == {"unavailable"} and not (Path(folder) / ".agent_control").exists()


def gives_up_early():
    """A candidate that stops at every start ends the wait at once; one that is only slow keeps it."""
    import importlib.util
    from unittest import mock
    spec = importlib.util.spec_from_file_location("nx_promote_contract", REPO / "scripts/nx_promote.py")
    promote = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(promote)
    manifest = {"stamp": "20260101-000000", "entry": "none", "staticRoot": "none"}
    with tempfile.TemporaryDirectory(prefix="starts-") as folder, mock.patch.object(promote, "_port_owner", lambda port: None):
        logs = Path(folder)
        (logs / "backend-20250101-000000.err.log").write_text("an older start")
        (logs / "backend-99990101-000000.err.log").write_text("the one start of a slow service")
        slow = promote._wait_for_release(48418, manifest, 1.5, logs=logs) is None
        for number in range(1, 5):
            (logs / f"backend-99990101-00000{number}.err.log").write_text("stopped")
        started = time.monotonic()
        try:
            promote._wait_for_release(48418, manifest, 60, logs=logs)
        except RuntimeError as exc:
            return slow and "stopped by itself" in str(exc) and time.monotonic() - started < 10
    return False


def _preview_signed_in(n) -> bool:
    """The page check on the preview copy gets a signed-in session (2 Nov: it got an empty one, every real Apply stopped
    with "The automatic check needs the update's signed in session")."""
    from types import SimpleNamespace
    from . import after_switch

    session = object()

    class Service:
        def __init__(self, port):
            self.origin, self.cookies, self.signed_in = f"http://127.0.0.1:{port}", [], False

        def sign_in(self):
            self.signed_in = True
            self.cookies.append(SimpleNamespace(name="grand_agent_session", value=session))

    class Promote:
        _port_owner = staticmethod(lambda port: None)
        _healthy = staticmethod(lambda port: True)
        _stop = staticmethod(lambda pid, check=True: None)

    class Process:
        pid = 0
        stdin = None
        poll = staticmethod(lambda: None)

    seen = []
    saved = n.Service, n._promote, n._check_ui, n.subprocess.Popen, n.save, after_switch.check
    started = []
    n.Service, n._promote, n.save = Service, (lambda source: Promote), (lambda *a, **k: None)
    n.subprocess.Popen = lambda *a, env=None, **k: started.append(env["NEYVIA_PLAN_LIMITS"]) or Process
    n._check_ui = lambda *a, service=None, **k: seen.append(bool(service and service.signed_in)) or {"ok": True}
    def check_service(*args, session_token=None, **kwargs):
        assert session_token is session
        return {"rows": []}
    after_switch.check = check_service
    try:
        with tempfile.TemporaryDirectory(prefix="preview-") as folder, _switches(NEYVIA_APPLY_PREVIEW_PORT="48412"):
            n.state_dir, real_state = (lambda source, port: Path(folder)), n.state_dir
            try:
                n.preview_check(REPO, Path(folder) / "candidate", {"entry": str(Path(folder) / "backend/scripts/run_web_backend.py"), "staticRoot": folder}, 48418, [], lambda *a, **k: None)
            finally:
                n.state_dir = real_state
    finally:
        n.Service, n._promote, n._check_ui, n.subprocess.Popen, n.save, after_switch.check = saved
    return seen == [True] and started == ["0"]


def fix_button():
    from unittest import mock
    from . import proof_readiness as r
    with mock.patch.object(r, "_in_release", lambda: False):
        drift = r._fix_for("cl-compile: Module map drifted; run scripts/generate_module_map.py, review and commit")
        red = r.plain({"state": "failed", "failures": [{"claim": "cl-compile", "error": "Module map drifted; run it"}]})
    # A sealed release shares files with other releases by hard link: no map rebuild in place, Apply again (2 Nov).
    with mock.patch.object(r, "_in_release", lambda: True):
        sealed = r._fix_for("Module map drifted; run scripts/generate_module_map.py, review and commit")
        with tempfile.TemporaryDirectory(prefix="fix-button-") as folder:
            refused = r.fix(folder, "module-map")
    again = r._fix_for("Something else broke")
    with tempfile.TemporaryDirectory(prefix="fix-button-") as folder:
        unknown = r.fix(folder, "format-the-disk")
    jsx = (REPO / "web/src/neyvia/next/NxRuntime.jsx").read_text(encoding="utf-8")
    return (drift["action"] == "module-map" and again["action"] == "rerun"
            and red["fix"]["action"] == "module-map" and unknown["ok"] is False
            and sealed["action"] is None and sealed["who"] == "you" and "Apply the update again" in sealed["label"]
            and refused["ok"] is False and "never changed in place" in refused["error"]
            and 'action: "self-check-fix"' in jsx and "<SelfCheckFix" in jsx)


@contextmanager
def _fake_groups(folder, outcomes, seconds=60.0):
    """The real self-check over made-up groups: ``outcomes`` says what each group's worker did (a report, how it ended, or
    an exception). Yields run(**kw) and the order the groups were started in."""
    from unittest import mock
    from . import resource_admission, self_check as s
    started, contracts = [], {f"{name}.claim": {"areas": [name], "checkedAt": [], "claim": name} for name in outcomes}
    started_with = outcomes.pop("asks", [])  # every (group, MB, seconds it was ready to wait), when the caller wants them
    contracts.pop("asks.claim", None)
    found = {name: [f"{name}.claim"] for name in outcomes}

    class Lease:
        row, release = {"id": "fake"}, staticmethod(lambda: None)

        def acquire(self, timeout=None):
            started_with.append((self.name.removeprefix("self-check: "), self.memory, timeout))
            if self.name.endswith("no-room"):
                raise TimeoutError("no room")

    def lease(self, label="", **kwargs):
        made = Lease()
        made.name, made.memory = label, kwargs["memory_mb"]
        return made

    def worker(name, ids, work, env, **kwargs):
        started.append(name)
        outcome = outcomes[name]
        if isinstance(outcome, list):  # one after the other
            outcome = outcome.pop(0) if len(outcome) > 1 else outcome[0]
        if isinstance(outcome, Exception):
            raise outcome
        report, ended = outcome
        return report, {"timedOut": False, "memoryExceeded": False, "returncode": 0, "stdout": "", "stderr": "", "peakPrivateBytes": 2**20,
                        "limit": 300.0, "memoryMb": 1024, **ended}
    with mock.patch.object(s, "groups", lambda: (found, contracts, {}, ["nobody.runs-me"])), mock.patch.object(s, "run_group", worker), \
            mock.patch.object(s, "_uses_ports", lambda name, manifests: False), mock.patch.object(s, "_environment", lambda work: {}), \
            mock.patch.object(resource_admission.ResourceAdmission, "lease", lease), \
            mock.patch("grant_agent.runs_root.p22", lambda: Path(folder) / "P22"):
        yield (lambda **kwargs: s.run(Path(folder), seconds=seconds, **kwargs)), started


def _passing(name):
    return {"ok": True, "contracts": [f"{name}.claim"], "cases": [{"id": f"{name}.claim", "contracts": [f"{name}.claim"], "ok": True}]}, {}


def every_group_answers():
    """One failing group, one that crashes the checker's own code, one that never ends and one the PC has no room for:
    every other group still runs, and each says what happened, how long it took and whether it counts."""
    from . import proof_readiness as r
    broken = {"ok": False, "contracts": ["a.claim"], "cases": [{"id": "a.claim", "contracts": ["a.claim"], "ok": False,
                                                                "error": "ValueError: Contract a.claim: the window was blank\n  at x.js:3"}]}
    outcomes = {"a": (broken, {}), "b": RuntimeError("the worker could not start"), "c": (None, {"timedOut": True}),
                "d-no-room": _passing("d-no-room"), "e": _passing("e"), "f": _passing("f"),
                "g": (None, {"returncode": 1, "stderr": "ValueError: \u2554\u2550\u2550\u2557\n\u2551 Executable doesn't exist at C:/x/ms-playwright/chromium-1/chrome.exe \u2551"}),
                "h": (None, {"returncode": 125, "reason": "memorywatch-unavailable"})}
    with tempfile.TemporaryDirectory(prefix="self-check-") as folder:
        with _fake_groups(folder, outcomes) as (run, started):
            published = []
            first = run(publish=published.append, lanes=1)
        # Next time: what failed goes first, then what had no turn, then the rest.
        outcomes.update(a=_passing("a"), b=_passing("b"), c=_passing("c"), g=_passing("g"), h=_passing("h"))
        with _fake_groups(folder, outcomes) as (run, again):
            second = run(lanes=1)
        rows = {row["group"]: row for row in first["groups"]}
        plain = r.plain(first)
    return bool(
        first["state"] == "failed" and first["counts"] == {"groups": 8, "passed": 2, "failed": 2, "notRun": 4, "cannot": 0, "unchanged": 0}
        and {name: row["verdict"] for name, row in rows.items()} == {"a": "failed", "b": "failed", "c": "not run", "d-no-room": "not run",
                                                                     "e": "passed", "f": "passed", "g": "not run", "h": "not run"}
        and rows["a"]["reason"] == "a.claim: the window was blank" and rows["b"]["reason"] == "RuntimeError: the worker could not start"
        and rows["c"]["reason"] == "It did not finish in 300 s." and "no room" in rows["d-no-room"]["reason"]
        and rows["g"]["reason"] == "The test browser (Playwright) is not installed on this PC."
        and "could not be followed" in rows["h"]["reason"] and started.count("h") == 2  # tried again before it counts as not run
        and all(isinstance(row["seconds"], (int, float)) for name, row in rows.items() if name in "aef")
        and first["unwatched"] == 1 and published and all(step["state"] == "running" for step in published)
        and plain["verdict"] == "red" and plain["headline"].startswith("Self-check found 2 problems. 4 of 8 groups did not run.")
        and plain["fix"]["label"].startswith("a / a.claim failed: the window was blank") and len(plain["notRun"]) == 4
        and again == ["a", "b", "c", "e", "f", "g", "h"] and second["counts"]["passed"] == 7 and second["state"] == "partial")


def a_group_without_room_steps_aside():
    """A group the PC has no room for lets the others go first and is asked again at the end; one that needed more memory
    gets twice as much, not all there is."""
    asks, hungry = [], (None, {"memoryExceeded": True})
    with tempfile.TemporaryDirectory(prefix="self-check-") as folder:
        with _fake_groups(folder, {"asks": asks, "a-no-room": _passing("a-no-room"), "b": [hungry, _passing("b")], "c": _passing("c")}, seconds=600.0) as (run, started):
            result = run(lanes=1)
    waits = [(name, memory) for name, memory, _ in asks]
    return bool(waits == [("a-no-room", 1024), ("b", 1024), ("b", 2048), ("c", 1024), ("a-no-room", 1024)] and started == ["b", "b", "c"]
                and asks[0][2] <= 60 and asks[-1][2] > 500 and result["counts"]["passed"] == 2 and result["counts"]["notRun"] == 1)


def unfinished_is_partial():
    """A run where nothing failed but something did not run is neither passed nor failed, and says what is missing."""
    from . import proof_readiness as r
    with tempfile.TemporaryDirectory(prefix="self-check-") as folder:
        with _fake_groups(folder, {"a": _passing("a"), "b": (None, {"timedOut": True})}) as (run, _):
            some = run()
        with _fake_groups(folder, {"a": _passing("a")}) as (run, _):
            every = run()
        report, ended = _passing("a")
        report["skipped"] = [{"contract": "a.other", "reason": "needs a second PC"}]
        with _fake_groups(folder, {"a": (report, ended)}) as (run, _):
            single = run()
        with _fake_groups(folder, {"a": _passing("a")}, seconds=0.0) as (run, started):
            late = run()
    plain, one = r.plain(some), r.plain(single)
    return bool(some["state"] == "partial" and some["complete"] is False and plain["verdict"] == "partial"
                and plain["headline"] == "No problem found: 1 of 2 groups passed. 1 did not run." and plain["fix"]["action"] == "rerun"
                and every["state"] == "passed" and every["complete"] is True and r.plain(every)["headline"] == "Self-check passed: all 1 groups."
                and single["state"] == "partial" and one["fix"] is None and "1 single checks cannot run on this PC." in one["headline"]
                and late["state"] == "partial" and started == [] and "no time left" in late["notRun"][0]["error"])


def plain_reason():
    """The reason is the line that names the error, never a banner's border, a stack frame or a runtime's warning."""
    from .browser_obscura import ENGINE_MISSING
    from .self_check import could_not_run, what_matters
    box = ("ValueError: Contract control.desktop-never-blank: \u2554\u2550\u2550\u2550\u2557\n\u2551 Looks like Playwright Test or Playwright was just installed or updated. \u2551\n"
           "\u2551 Please run the following command to download new browsers: \u2551\n\u2551     npx playwright install     \u2551\n\u255a\u2550\u255d")
    node = ("(node:1) [DEP0169] DeprecationWarning: url.parse()\n(Use `node --trace-deprecation ...` to show where)\n"
            "file:///x.mjs:4\nthrow new Error('no');\n\nTypeError: Cannot read properties of undefined (reading 'id')\n    at x (file:///x.mjs:4:7)\n\nNode.js v22.1.0")
    python = "Traceback (most recent call last):\n  File \"x.py\", line 3, in <module>\n    boom()\n    ~~~~^^\nKeyError: 'id'\n"
    logged = "Procedure failed: Story summary unavailable: ModelError (PermissionError)\n" + python  # a warning logged on the way
    lines = [what_matters(text) for text in (box, node, python, logged)]
    return bool(not any(0x2500 <= ord(char) <= 0x259f for line in lines for char in line)
                and lines[0].startswith("ValueError: Contract control.desktop-never-blank:") and lines[1].startswith("TypeError: Cannot read")
                and lines[2] == lines[3] == "KeyError: 'id'" and what_matters("") == ""
                and could_not_run("OSError: [WinError 112] There is not enough space on the disk") == "the disk is full"
                and "not on this PC" in could_not_run("BrowserError: " + ENGINE_MISSING)
                and could_not_run("AssertionError: the list was empty") == "")


def unchanged_pass_kept():
    """A pass is kept only while everything it rested on is the same: the claim, the functions that ran, each file it read
    and each folder it listed (seen by a hook in the group's own process)."""
    import subprocess
    import sys
    from unittest import mock
    from . import self_check as s
    from .contract_measurements import digest
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    with tempfile.TemporaryDirectory(prefix="self-check-") as folder:
        repo = Path(folder).resolve()
        (repo / "config").mkdir()
        (repo / "config/a.json").write_text("{}", encoding="utf-8")
        (repo / "code.py").write_text("def used():\n    return 1\n\n\ndef unused():\n    return 2\n", encoding="utf-8")
        seen = subprocess.run([sys.executable, "-c", "import json, os, sys\nfrom grant_agent.self_check import Inputs\nwatch = Inputs(sys.argv[1])\n"
                               "open(os.path.join(sys.argv[1], 'config', 'a.json')).close()\nos.listdir(os.path.join(sys.argv[1], 'config'))\n"
                               "open(os.path.join(sys.argv[1], 'made.txt'), 'w').close()\nprint(json.dumps(watch.rows()))", str(repo)],
                              capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=repo,
                              env={**os.environ, "PYTHONPATH": str(REPO / "src")}, **hidden_windows_subprocess_kwargs())
        inputs = json.loads(seen.stdout)
        (repo / "made.txt").unlink()
        contracts = {"x": {"claim": "x", "source": "config/a.json", "checkedAt": []}}
        trace = {"reach": {"code.py": {"sha256": digest(repo / "code.py"), "units": ["used"]}}}
        changes = {}
        with mock.patch.object(s, "REPO", repo):
            record = s.pass_record(contracts, ["x"], trace, inputs)

            def holds(claims=contracts):
                return s.still_holds(record, ["x"], claims, {})

            def after(name, path, text):
                before = path.read_bytes() if path.exists() else None
                path.write_text(text, encoding="utf-8")
                changes[name] = holds()
                path.unlink() if before is None else path.write_bytes(before)
            same = holds()
            after("read", repo / "config/a.json", "{ }")
            after("listed", repo / "config/b.json", "{}")
            after("ran", repo / "code.py", "def used():\n    return 3\n\n\ndef unused():\n    return 2\n")
            after("never ran", repo / "code.py", "def used():\n    return 1\n\n\ndef unused():\n    return 4\n")
            claim = holds({"x": {**contracts["x"], "claim": "y"}})
            back = holds()
            # A run with no time to look keeps what the pass rested on, so the next one counts it without running it again.
            state = repo / "state"
            s._folder(state).mkdir(parents=True)
            (s._folder(state) / "x.json").write_text(json.dumps({"verdict": "passed", "seconds": 1, "record": record}), encoding="utf-8")
            with mock.patch.object(s, "groups", lambda: ({"x": ["x"]}, contracts, {}, [])), mock.patch.object(s, "run_group", None), \
                    mock.patch.object(s, "_environment", lambda work: {}), mock.patch.object(s, "_uses_ports", lambda name, manifests: False), \
                    mock.patch.dict(os.environ, {"NEYVIA_RUNS_ROOT": str(repo / "runs")}):
                hurried, calm = s.run(state, seconds=-1), s.run(state, seconds=60)
                (s._folder(state) / "x.json").write_text(json.dumps({"verdict": "failed", "seconds": 1, "failed": [{"contract": "x", "why": "It broke."}]}), encoding="utf-8")
                unseen = s.run(state, seconds=-1)
    if hurried["state"] != "partial" or calm["state"] != "passed" or calm["counts"]["unchanged"] != 1 or "It broke." not in unseen["notRun"][0]["error"]:
        return False
    return bool(inputs == {"read": ["config/a.json"], "listed": ["config"], "started": []} and same and back and not claim
                and changes == {"read": False, "listed": False, "ran": False, "never ran": True})


def page_check_boot_reads():
    text = (REPO / "scripts/check_live_ui.mjs").read_text(encoding="utf-8")
    # The check follows the real Settings layout: when Updates sits under "More settings", the check opens it.
    navigation = (REPO / "web/src/neyvia/next/NxSettingsNavigation.jsx").read_text(encoding="utf-8")
    follows = "More settings" not in navigation or "name: 'More settings'" in text
    return all(name in text for name in ("sidebar_state_command", "nightshift_summary_command", "memory_list_command")) \
        and "stuck at:" in text and follows


def release_web_source():
    from . import neyvia_apply
    promote = (REPO / "scripts/nx_promote.py").read_text(encoding="utf-8")
    service = inspect.getsource(neyvia_apply.build_service)
    return 'NEYVIA_RELEASE_WEB_SOURCE", "1") != "0" else ()' in promote and '_freeze_part(source, "web/src"' in service


def release_proof_sources():
    from unittest import mock
    from . import neyvia_apply as a, proof_contracts as p, module_map as m
    with tempfile.TemporaryDirectory(prefix='release-proof-inputs-') as folder:
        root = Path(folder).resolve()
        backend = root / '20261102-010203' / 'backend'
        hashes, counts = {}, {'copied':0}
        a._freeze_proof_support(REPO, backend, hashes, counts)
        # The chat store imports package.json through nxDeviceContinuity, including in frozen builds.
        same = "package.json" in hashes and all((backend/name).read_bytes() == (REPO/name).read_bytes()
                                                 for name in a.RELEASE_PROOF_SUPPORT)
        (backend.parent/'release.json').write_text(json.dumps({'stamp':backend.parent.name}),encoding='utf8')
        with mock.patch.object(m,'REPO',backend), mock.patch.object(m,'_tracked_files',lambda:None), mock.patch.object(p,'REPO',backend):
            omitted = m._parts_not_carried()
            carried = all(p._declared_source(name,omitted).is_file() for name in a.RELEASE_PROOF_SUPPORT)
            desktop = p._declared_source('src-tauri/src/browser_runtime.rs',omitted) is None
            missing = backend/a.RELEASE_PROOF_SUPPORT[0]
            moved = missing.with_suffix('.kept')
            assert missing.resolve().is_relative_to(root) and moved.resolve().is_relative_to(root)
            missing.rename(moved)  # preserve bytes; never delete a source fixture
            refused = []
            for name in (a.RELEASE_PROOF_SUPPORT[0],'templates/required.html','web/src/required.js','src/grant_agent/required.py'):
                try:p._declared_source(name,omitted);refused.append(False)
                except p.ContractViolation:refused.append(True)
            try:p._declared_source('src-tauri/src/browser_runtime.rs',frozenset());strict=False
            except p.ContractViolation:strict=True
            try:a._freeze_proof_support(backend,root/'another-candidate',{}, {'copied':0});build_refused=False
            except RuntimeError:build_refused=True
        return same and carried and desktop and all(refused) and strict and build_refused \
            and counts['copied']==len(a.RELEASE_PROOF_SUPPORT) and len(hashes)==len(a.RELEASE_PROOF_SUPPORT)


def visual_recheck():
    """A flagged screen is shot again with the before build; a finding that shows there too is marked (cause not
    proven) and keeps flagging the change. The fresh shot runs on the current service and data, so it cannot tell data
    that changed between shots (2 Nov, e01200f7d) from the change's own service code: a service regression shows with
    both interfaces and must stay flagged."""
    from unittest import mock
    from . import change_checks as c
    finding = lambda text: {"rule": "clipped-text", "text": text}  # noqa: E731
    shots = {"before": [finding("old")], "after": [finding("old"), finding("data"), finding("change")],
             "recheck-before": [finding("old"), finding("data")]}
    calls = []

    def capture(port, build, screens, out, *, chat="", cookies=None, viewports=None, label="after", data=None):
        views = viewports or c.VIEWPORTS
        calls.append(label)
        return {f"{screen}/{view}": {"screen": screen, "viewport": view, "shot": f"{label}.png", "errors": [], "seconds": 1,
                                     "findings": [dict(f) for f in shots[label]] if view == "desktop" else []}
                for screen in screens for view in views}

    def run(files=("web/src/neyvia/next/NxThread.jsx",), **switches):
        calls.clear()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(c, "capture", capture), \
                mock.patch.object(c, "session_cookies", lambda port: []), _switches(**switches):
            report = c.visual_check(48412, list(files), Path(folder), before_build=Path(folder), after_build=Path(folder))
        return report, list(calls)
    desk = lambda report: next(row for row in report["rows"] if row["viewport"] == "desktop")  # noqa: E731
    texts = lambda items: [f["text"] for f in items]  # noqa: E731
    (on, on_calls), (off, off_calls) = run(), run(NEYVIA_VISUAL_RECHECK="0")
    marked = desk(on)["new"]
    ok_on = (texts(marked) == ["data", "change"] and on["verdict"] == "flagged"
             and texts(desk(on)["alsoInFreshBefore"]) == ["data"] and desk(on)["recheckBefore"] == "recheck-before.png"
             and [f.get("cause") for f in marked] == [c.UNPROVEN_CAUSE, None] and on_calls.count("recheck-before") == 1
             and "2 new problems (1 of them also with the old interface on the current service: cause not proven" in on["line"]
             and "from data" not in on["line"])
    ok_off = (texts(desk(off)["new"]) == ["data", "change"] and "alsoInFreshBefore" not in desk(off)
              and "recheck-before" not in off_calls)
    # Negative: the change's service code regresses a screen; the fresh before shot shows it too, and it stays flagged.
    shots.update(after=[finding("old"), finding("service regression")],
                 **{"recheck-before": [finding("old"), finding("service regression")]})
    regression, _ = run(("src/grant_agent/connected_run_view.py", "web/src/neyvia/next/NxThread.jsx"))
    ok_regression = (regression["verdict"] == "flagged" and texts(desk(regression)["new"]) == ["service regression"]
                     and desk(regression)["new"][0]["cause"] == c.UNPROVEN_CAUSE)
    # Data alone that changed between shots is not written off either: the person sees it, marked.
    shots.update(after=[finding("old"), finding("data")], **{"recheck-before": [finding("old"), finding("data")]})
    drift, _ = run()
    return ok_on and ok_off and ok_regression and drift["verdict"] == "flagged"


def visual_frozen_data():
    """Before and after draw the same recorded answers, so data that moved between shots is not a new problem
    (verify3, 2 Nov): the recording replays each request's n-th answer, closes event streams and counts what it could
    not answer; a flagged screen on fully replayed data is shot again with both builds, and only a finding the after
    build shows twice and the before build never shows flags the change. A screen with any request the recording did
    not hold keeps the unproven-cause rule. Off: NEYVIA_VISUAL_FROZEN_DATA=0."""
    from unittest import mock
    from . import change_checks as c

    class Request:
        def __init__(self, url, method="GET", body=None, accept="*/*"):
            self.url, self.method, self.post_data, self.headers = url, method, body, {"accept": accept}

    class Response:
        def __init__(self, body):
            self.status, self.headers, self._body = 200, {"content-type": "application/json", "content-length": "9"}, body

        def body(self):
            return self._body

    class Route:
        def __init__(self, live):
            self.live, self.did = live, None

        def fetch(self, timeout=None):
            return Response(self.live.pop(0))

        def fulfill(self, status=200, headers=None, body=b""):
            self.did = ("fulfill", body, dict(headers or {}))

        def abort(self):
            self.did = ("abort",)

        def continue_(self):
            self.did = ("continue",)
    record = c.Recording()
    live = [b'{"working":6}', b'{"working":5}']
    sidebar = "http://127.0.0.1:48423/api/ui/sidebar?limit=20"
    first, second = Route(live), Route(live)
    record.begin("home/desktop")
    record.answer(first, Request(sidebar), "home/desktop")
    record.answer(second, Request(sidebar), "home/desktop")
    stream = Route([])
    record.answer(stream, Request("http://127.0.0.1:48423/api/ui/events?cursor=0", accept="text/event-stream"), "home/desktop")
    recorded = first.did[1] == b'{"working":6}' and "content-length" not in first.did[2] and stream.did == ("abort",)
    record.recording = False
    replays = []
    for _ in range(2):  # the same page opened twice replays from its first answer each time
        record.begin("home/desktop")
        again = [Route([]) for _ in range(3)]
        for route in again:
            record.answer(route, Request(sidebar), "home/desktop")
        replays.append([route.did[1] for route in again])
    replayed = replays == [[b'{"working":6}', b'{"working":5}', b'{"working":5}']] * 2 and record.replayed("home/desktop")
    record.begin("home/desktop")
    unknown = Route([])
    record.answer(unknown, Request("http://127.0.0.1:48423/api/ui/attention?limit=500"), "home/desktop")
    counted = unknown.did == ("continue",) and not record.replayed("home/desktop") \
        and record.unreplayed["home/desktop"] == {"GET api/ui/attention"}

    finding = lambda text: {"rule": "clipped-text", "text": text}  # noqa: E731
    shots = {"before": ["old"], "after": ["old", "data", "change", "flake"], "recheck-before": ["old", "data"],
             "recheck-after": ["old", "data", "change"]}
    frozen_rows = {"value": True}

    def capture(port, build, screens, out, *, chat="", cookies=None, viewports=None, label="after", data=None):
        return {f"{screen}/{view}": {"screen": screen, "viewport": view, "shot": f"{label}.png", "errors": [], "seconds": 1,
                                     "frozen": frozen_rows["value"] and data is not None,
                                     "findings": [finding(text) for text in shots[label]] if view == "desktop" else []}
                for screen in screens for view in (viewports or c.VIEWPORTS)}

    def run(**switches):
        switches = {"NEYVIA_VISUAL_FROZEN_DATA": "1", **switches}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(c, "capture", capture), \
                mock.patch.object(c, "session_cookies", lambda port: []), _switches(**switches):
            return c.visual_check(48423, ["web/src/neyvia/next/NxThread.jsx"], Path(folder), before_build=Path(folder),
                                  after_build=Path(folder))
    desk = lambda report: next(row for row in report["rows"] if row["viewport"] == "desktop")  # noqa: E731
    texts = lambda items: sorted(f["text"] for f in items)  # noqa: E731
    on = run()
    ok_on = (on["verdict"] == "flagged" and texts(desk(on)["new"]) == ["change"] and texts(desk(on)["flaky"]) == ["flake"]
             and [f["cause"] for f in desk(on)["alreadyThere"] if f["text"] == "data"] == [c.FROZEN_OLD]
             and desk(on)["recheckAfter"] == "recheck-after.png" and "1 seen once and not again" in on["line"])
    shots["recheck-after"] = ["old", "data"]  # nothing the change put there: a clean verdict
    clean = run()["verdict"] == "clean"
    shots["recheck-after"] = ["old", "data", "change"]
    frozen_rows["value"] = False  # one request the recording did not hold: the unproven-cause rule, still flagged
    partial = run()
    ok_partial = partial["verdict"] == "flagged" and texts(desk(partial)["new"]) == ["change", "data", "flake"] \
        and "recheckAfter" not in desk(partial)
    off = run(NEYVIA_VISUAL_FROZEN_DATA="0")
    ok_off = off["verdict"] == "flagged" and "flaky" not in desk(off) and off["frozenData"] is False
    return recorded and replayed and counted and ok_on and clean and ok_partial and ok_off


def apply_parallel_checks():
    """Apply's proof of a frozen service runs the release's own manual check beside the compile-and-import check, not
    after it, and both still decide (verify3, 2 Nov): a failing manual check refuses the release, a service that does
    not load is reported first and stops the manual check (its own child, by its handle); the checkout's byte hashes are
    read on threads and equal the one-at-a-time result. NEYVIA_APPLY_PARALLEL_CHECKS=0 runs both one after the other."""
    import subprocess
    from . import neyvia_apply as a

    class Done:
        def __init__(self, code, out="", err=""):
            self.returncode, self.stdout, self.stderr = code, out, err

    class Child:
        def __init__(self, code):
            self.returncode, self.code, self.killed = None, code, False

        def communicate(self, timeout=None):
            self.returncode = self.code if not self.killed else -9
            return ("manual check output", "")

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True

    def attempt(service_code, manual_code, **switches):
        order, children = [], []

        def run(command, **_):
            order.append("manual-run" if "--manuals-only" in command else "service")
            return Done(manual_code if order[-1] == "manual-run" else service_code, err="Stale compiled manuals: x")

        def start(command, **_):
            order.append("manual-start")
            children.append(Child(manual_code))
            return children[-1]
        with _switches(**switches), _no_route_check(a):
            try:
                a.prove_frozen(Path("backend"), run=run, start=start)
                error = None
            except RuntimeError as exc:
                error = str(exc)
        return order, error, children
    order, error, _ = attempt(0, 0)
    together = order == ["manual-start", "service"] and error is None
    order, error, _ = attempt(0, 1)
    manual_refuses = error is not None and "fails its own manual check" in error
    order, error, children = attempt(3, 0)
    service_first = error is not None and "does not load" in error and children and children[0].killed
    order, error, _ = attempt(4, 0)
    stale_named = error == "Stale compiled manuals: x"
    order, error, _ = attempt(0, 0, NEYVIA_APPLY_PARALLEL_CHECKS="0")
    sequential = order == ["service", "manual-run"] and error is None
    order, error, _ = attempt(0, 1, NEYVIA_APPLY_PARALLEL_CHECKS="0")
    sequential_refuses = error is not None and "fails its own manual check" in error
    with tempfile.TemporaryDirectory() as folder:
        tree = Path(folder)
        (tree / "src/pkg").mkdir(parents=True)
        for index in range(70):
            (tree / f"src/pkg/m{index}.py").write_text(f"x = {index}\n", encoding="utf-8")
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        subprocess.run(["git", "init", "-q"], cwd=tree, check=True, **hidden)
        subprocess.run(["git", "add", "-A"], cwd=tree, check=True, **hidden)
        threaded = a._fresh_source_hashes(tree)
        with _switches(NEYVIA_APPLY_PARALLEL_CHECKS="0"):
            serial = a._fresh_source_hashes(tree)
        hashes = len(threaded) == 70 and threaded == serial
        release = tree / "release"
        for index in range(40):
            (release / "backend/src" / f"p{index % 4}").mkdir(parents=True, exist_ok=True)
            (release / "backend/src" / f"p{index % 4}" / f"f{index}.py").write_text(str(index), encoding="utf-8")
        (release / "backend/scripts").mkdir(parents=True)
        (release / "backend/scripts/run_web_backend.py").write_text("", encoding="utf-8")
        (release / "backend/.agent_control").mkdir()
        (release / "backend/.agent_control/state.json").write_text("{}", encoding="utf-8")
        (release / "web-release").mkdir()
        (release / "web-release/index.html").write_text("<html>", encoding="utf-8")
        manifest = {"entry": str(release / "backend/scripts/run_web_backend.py"), "staticRoot": str(release / "web-release")}
        payload = a._payload_hashes(manifest)
        with _switches(NEYVIA_APPLY_PARALLEL_CHECKS="0"):
            payload_serial = a._payload_hashes(manifest)
        hashes = hashes and payload == payload_serial and len(payload["backend"]) == 41 and len(payload["interface"]) == 1 \
            and not any(name.startswith(".agent_control") for name in payload["backend"])
    return together and manual_refuses and service_first and stale_named and sequential and sequential_refuses and hashes


def module_map_tracked():
    from . import module_map
    with _switches(NEYVIA_MODULE_MAP_TRACKED="0"):
        off = module_map._tracked_files() is None
    tracked = module_map._tracked_files()
    return off and (tracked is None or "src/grant_agent/module_map.py" in tracked)


def module_map_incremental():
    """The map opens only files whose bytes it has not seen: an edit that keeps size and time, a rename and a deletion
    are noticed, a file saved a moment ago or while it is read is not trusted, and a damaged cache costs time only."""
    from unittest import mock
    from . import module_facts
    opened = []

    def describe(name, text):
        return {"first": text.split("\n")[0], "carriage": "\r" in text}

    with tempfile.TemporaryDirectory() as folder:
        root, cache = Path(folder) / "tree", Path(folder) / "cache"
        root.mkdir()
        plain = module_facts.Reader._bytes

        def counted(self, name):
            opened.append(name)
            return plain(self, name)

        def look(*names, **options):
            opened.clear()
            module_facts._memory.clear()
            reader = module_facts.Reader(root, describe, "v" * 16, **options)
            reader.read(names)
            result = {name: (reader.digest(name), reader.facts(name)["first"]) for name in reader.look(names)}
            reader.save()
            return result, sorted(opened)

        def put(name, data, age=60):
            (root / name).unlink(missing_ok=True)
            (root / name).write_bytes(data)
            then = time.time_ns() - age * 1_000_000_000
            os.utime(root / name, ns=(then, then))

        with mock.patch.object(module_facts, "_folder", lambda: cache), mock.patch.object(module_facts.Reader, "_bytes", counted):
            put("a.py", b"one\r\ntwo\r\n")
            put("b.py", b"one\ntwo\n")
            put("c.py", b"three\n")
            full, first = look("a.py", "b.py", "c.py")
            again, second = look("a.py", "b.py", "c.py")
            line_endings = full["a.py"] == full["b.py"]
            stamp = (root / "c.py").stat()
            (root / "new").write_bytes(b"THREE\n")
            os.utime(root / "new", ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            os.replace(root / "new", root / "c.py")  # other bytes, same size and time
            edited, third = look("a.py", "b.py", "c.py")
            (root / "b.py").rename(root / "d.py")
            (root / "a.py").unlink()
            moved, fourth = look("a.py", "b.py", "c.py", "d.py")
            put("d.py", b"fresh\n", age=0)
            look("d.py")
            saved_now, fifth = look("d.py")
            next(cache.glob("*.json")).write_text("{damaged", encoding="utf-8")
            recovered, sixth = look("c.py", "d.py")
            reread, _ = look("c.py", "d.py", fresh=True)
            # Someone else saves the file while it is being read.
            put("e.py", b"before\n")
            reader = module_facts.Reader(root, describe, "w" * 16)
            read_bytes, halves = Path.read_bytes, []

            def torn(path):
                data = read_bytes(path)
                if path.name == "e.py" and not halves:
                    halves.append(1)
                    put("e.py", b"after!!\n", age=30)
                return data

            with mock.patch.object(Path, "read_bytes", torn):
                settled = reader.facts("e.py")["first"]
    return (first == ["a.py", "b.py", "c.py"] and second == [] and again == full and line_endings
            and third == ["c.py"] and edited["c.py"][1] == "THREE" and edited["a.py"] == full["a.py"]
            and sorted(moved) == ["c.py", "d.py"] and moved["d.py"] == full["b.py"] and fourth == ["d.py"]
            and saved_now["d.py"][1] == "fresh" and fifth == ["d.py"]
            and sixth == ["c.py", "d.py"] and recovered == reread and settled == "after!!")


def module_map_names_drift():
    """A stale map says which files changed, came or went. The manual check goes through every manual, names each wrong
    one, and speaks of the map on its own line."""
    from unittest import mock
    from . import module_facts, module_map as m
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ("kept.py", "edited.py", "added.py"):
            (root / name).write_text(f"NAME = {name!r}\n", encoding="utf-8")
        reader = lambda: module_facts.Reader(root, m.describe, "drift-proof", fresh=True)  # noqa: E731
        digest = {name: reader().digest(name) for name in ("kept.py", "edited.py")}
        actual = {"ownedFiles": ["deleted.py", "edited.py", "kept.py"], "scopes": m.SCOPES, "modules": [], "generatorSources": {}, "configurationHashes": {},
                  "sourceHashes": {"deleted.py": "0", "edited.py": "an older version", "kept.py": digest["kept.py"]}}
        with mock.patch.object(m, "inventory", lambda reader: reader.look(["added.py", "edited.py", "kept.py"])), \
                mock.patch.object(m, "_parts_not_carried", frozenset), mock.patch.object(m, "source_hashes", lambda files: {}), \
                mock.patch.object(m, "configuration_hashes", dict):
            named = m.drift(actual, reader())
            current = m.drift(actual | {"ownedFiles": ["added.py", "edited.py", "kept.py"],
                                        "sourceHashes": {name: reader().digest(name) for name in ("added.py", "edited.py", "kept.py")}}, reader())
        sources, artifacts = root / "cl", root / "json"
        sources.mkdir()
        artifacts.mkdir()
        for name in ("updates", "modules", "voice"):
            shutil.copy2(REPO / f"manuals/cl/{name}.cl", sources)
            shutil.copy2(REPO / f"manuals/{name}.manual.json", artifacts)
        for name in ("updates", "voice"):
            (artifacts / f"{name}.manual.json").write_text("{}", encoding="utf-8")
        done = subprocess.run([sys.executable, str(REPO / "scripts/cl_compile_manuals.py"), "--check", "--source-dir", str(sources), "--artifact-dir",
                               str(artifacts)], capture_output=True, text=True, encoding="utf-8", timeout=300, **hidden_windows_subprocess_kwargs())
    wrong = done.stderr.splitlines()
    return (named == ["changed: edited.py", "new: added.py", "gone: deleted.py"] and current == [] and done.returncode
            and wrong[0] == "2 manuals are wrong:" and wrong[1].startswith("  updates.cl: ") and wrong[2].startswith("  voice.cl: ") and len(wrong) == 3)


def module_map_release_parts():
    """Inside a validated release the map excuses only the packaging omissions (RELEASE_OMITS: the desktop window's
    source and MODULES.md; 2 Nov every release lacked them, so its self-check read "module map drifted"). A release
    missing a required scope or one carried file still drifts, a checkout or an unvalidated release excuses nothing,
    and the omissions and the packaging (neyvia_apply BACKEND_PARTS, scripts, web/src) cover every scope once."""
    from unittest import mock
    from . import module_map as m
    from .neyvia_apply import BACKEND_PARTS
    owned = ["rust/a.rs", "src-tauri/b.rs", "src/grant_agent/c.py", "web/src/d.js"]
    actual = {"ownedFiles": owned, "sourceHashes": {name: str(i) for i, name in enumerate(owned)},
              "modules": [{"id": "x", "files": ["src-tauri/b.rs", "src/grant_agent/c.py"]},
                          {"id": "desk", "files": ["rust/a.rs"]}, {"id": "web", "files": ["web/src/d.js"]}]}
    carried_files = ["src/grant_agent/c.py", "web/src/d.js"]
    hashes = {name: actual["sourceHashes"][name] for name in carried_files}

    def absent_in(folders, *, manifest=True, stamp=None, tracked=None, own=False):
        with tempfile.TemporaryDirectory() as folder:
            release = Path(folder) / "20261102-000000"
            backend = release / "backend"
            for name in folders:
                (backend / name).mkdir(parents=True)
            if manifest:
                (release / "release.json").write_text(json.dumps({"stamp": stamp or release.name}), encoding="utf-8")
            with mock.patch.object(m, "REPO", backend), mock.patch.object(m, "_tracked_files", lambda: tracked), \
                    mock.patch.object(m, "_own_checkout", lambda: own):
                return m._parts_not_carried()

    release = absent_in(["src/grant_agent", "web/src"])
    # Since 7 Nov a release carries .git-tracked-files; it is still a release (16 Nov, 20261115-233900 read red).
    release_with_list = absent_in(["src/grant_agent", "web/src"], tracked=set(owned))
    no_web = absent_in(["src/grant_agent"])  # a required scope missing: not excused
    with _switches(NEYVIA_MODULE_MAP_RELEASE_PARTS="0"):
        off = absent_in(["src/grant_agent", "web/src"])
    checkout = absent_in(["src/grant_agent", "web/src"], tracked=set(owned), own=True)
    unvalidated = absent_in(["src/grant_agent", "web/src"], stamp="another-release")
    no_manifest = absent_in(["src/grant_agent", "web/src"], manifest=False)
    passes = not m._owned_drift(actual, carried_files, hashes, release)
    required_scope = m._owned_drift(actual, ["src/grant_agent/c.py"], {"src/grant_agent/c.py": hashes["src/grant_agent/c.py"]}, no_web)
    carried_file = m._owned_drift(actual, ["web/src/d.js"], {"web/src/d.js": hashes["web/src/d.js"]}, release)
    edited_file = m._owned_drift(actual, carried_files, {**hashes, "web/src/d.js": "edited"}, release)
    in_checkout = m._owned_drift(actual, carried_files, hashes, checkout)
    modules = [(row["id"], row["files"]) for row in m._carried(actual, release)["modules"]]
    # Packaging and omissions: each scope is carried by build_service or listed as omitted, never both, never neither.
    packed = (*BACKEND_PARTS, "scripts", "web/src")
    carried_by = {scope: any(scope == part or scope.startswith(part + "/") for part in packed) for scope in m.SCOPES}
    disjoint_complete = all(carried_by[scope] != (scope in m.RELEASE_OMITS) for scope in m.SCOPES)
    listed = m.RELEASE_OMITS - {"MODULES.md"} <= set(m.SCOPES)
    from . import proofs_generator_outcomes as g
    generator = inspect.getsource(g._assert_generated_registry)
    return (release == release_with_list == {"src-tauri", "rust", "desktop-ui", "connectors", "MODULES.md"} and "web/src" not in no_web
            and off == checkout == unvalidated == no_manifest == frozenset()
            and passes and required_scope and carried_file and edited_file and in_checkout
            and modules == [("x", ["src/grant_agent/c.py"]), ("web", ["web/src/d.js"])]
            and disjoint_complete and listed and "_carried(committed, absent)" in generator)


def journey_guarded():
    from . import change_checks as c
    with _switches(NEYVIA_JOURNEY_CHECK="0"):
        off = c.chat_journey(48412, Path(tempfile.gettempdir()) / "journey-off")["verdict"] == "off"
    try:
        c.chat_journey(47881, Path(tempfile.gettempdir()) / "journey-live")
        live = False
    except ValueError:
        live = True
    with _switches(NEYVIA_VISUAL_CHECK="0"):
        visual_off = c.visual_check(48412, ["web/src/neyvia/next/NxThread.jsx"], Path(tempfile.gettempdir()) / "v-off")["verdict"] == "off"
    return off and live and visual_off


def splash_paints_mark():
    """The first paint of a new interface already shows the splash mark: it is inline SVG, not an image to fetch
    (2 Nov, scratch 48418: the switch reload showed one flat frame; 5 cold reloads 33 flat frames as an <img>, 0 inline),
    and its gradient ids cannot shadow another inline SVG's."""
    source = REPO / "web/index.html"
    if not source.is_file():  # inside a release (releases/<stamp>/backend): the page it serves
        served = json.loads((REPO.parent / "release.json").read_text(encoding="utf-8"))["staticRoot"]
        source = Path(served) / "index.html"
    page = source.read_text(encoding="utf-8")
    splash = page[page.index('<div id="neyvia-startup"'):page.index("</div>", page.index('class="nb-mark"'))]
    mark = splash[splash.index('class="nb-mark"'):]
    ids = re.findall(r'\bid="([^"]+)"', mark)
    return "<svg" in mark and "<img" not in mark and ids and all(name.startswith("nb-") for name in ids) \
        and ".nb-mark svg" in page and ".nb-mark img" not in page


def after_switch_follow():
    """The after-switch check does not wait for a running self-check; the follow helper writes its verdict into that
    same job later, leaves a newer job alone, says so when it times out, and really runs as its own process (2 Nov)."""
    import subprocess
    import time
    from unittest import mock
    from . import after_switch as a, neyvia_apply
    still = a.summarize("PASS  health: fine\nSKIP  self-check: the self-check is still running; look again in a minute\n",
                        0, 48423, 1.0)
    first = still["line"] + a.STILL_RUNNING
    red = {"verdict": "failed", "line": "After the switch, 1 of 2 checks failed. Self-check: red.", "rows": []}
    states = iter(["running", "running", "failed"])
    with tempfile.TemporaryDirectory() as folder:
        job = Path(folder) / "apply.json"
        job.write_text(json.dumps({"startedAt": 1.5, "message": "Applied in 5 s: service restarted. " + first,
                                   "afterSwitch": {**still, "line": first, "following": True}}), encoding="utf-8")
        with mock.patch.object(a, "_health", lambda port: {"selfCheck": next(states)}), \
                mock.patch.object(a, "check", lambda *x, **k: red):
            wrote = a.follow(48423, None, job, 1.5, wait=60, poll=0)
        after = json.loads(job.read_text(encoding="utf-8"))
        updated = (wrote["written"] and after["afterSwitch"]["verdict"] == "failed" and after["afterSwitch"]["followed"]
                   and after["message"] == "Applied in 5 s: service restarted. " + red["line"])
        newer = a.follow(48423, None, job, 9.9, wait=0)["written"] is False and json.loads(job.read_text(encoding="utf-8")) == after
        with mock.patch.object(a, "_health", lambda port: {"selfCheck": "running"}):
            job.write_text(json.dumps({"startedAt": 2.0, "message": "Applied. " + first, "afterSwitch": {"line": first}}),
                           encoding="utf-8")
            a.follow(48423, None, job, 2.0, wait=0.01, poll=0.01)
            late = "Runtimes shows its result" in json.loads(job.read_text(encoding="utf-8"))["message"]
        # The real helper process: nothing listens on port 1, so it reports the app as unreachable into the job.
        job.write_text(json.dumps({"startedAt": 3.0, "message": "Applied. " + first, "afterSwitch": {"line": first}}),
                       encoding="utf-8")
        pid = a.start_follow(1, None, job, 3.0)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not (json.loads(job.read_text(encoding="utf-8")).get("afterSwitch") or {}).get("followed"):
            time.sleep(0.5)
        real = json.loads(job.read_text(encoding="utf-8"))
        ran = (bool(pid) and real["afterSwitch"].get("followed") and real["afterSwitch"]["verdict"] == "unreachable"
               and "did not answer" in real["message"])
        if not ran and pid:
            from .subprocess_utils import hidden_windows_subprocess_kwargs
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           **hidden_windows_subprocess_kwargs())  # the helper this case started
    with _switches(NEYVIA_AFTER_SWITCH_FOLLOW="0"):
        off = not a.follow_wanted()
    source = inspect.getsource(neyvia_apply.run)
    wired = ("wait_for_self_check=0 if following else None" in source and "self_check_running(after)" in source
             and source.index('progress("done", ("Rolled back"') < source.index("start_follow(port, data_root, path"))
    return bool(updated and newer and late and ran and off and wired)


def chat_list_one_scan():
    """The chat list finds every Codex chat's rollout with one scan of the Codex folders, not one per chat, and finds
    the same files the old per-chat glob found; a chat started later or a moved file is found on a rescan (2 Nov)."""
    from unittest import mock
    from . import connected_run_view as v
    ids = [f"0199{n:04x}-aaaa-7bbb-8ccc-{n:012x}" for n in range(30)]
    with tempfile.TemporaryDirectory() as home:
        for n, thread in enumerate(ids):
            day = Path(home) / ("archived_sessions" if n == 0 else "sessions") / "2026" / "11" / f"{1 + n % 3:02d}"
            day.mkdir(parents=True, exist_ok=True)
            (day / f"rollout-2026-11-0{1 + n % 3}T10-00-{n:02d}-{thread}.jsonl").write_text("{}\n", encoding="utf-8")
        (Path(home) / "sessions" / f"rollout-2026-11-01T09-00-00-{ids[1]}.jsonl").write_text("{}\n", encoding="utf-8")
        calls = []
        real_glob = Path.glob

        def counted(self, pattern, *a, **k):
            calls.append(pattern)
            return real_glob(self, pattern, *a, **k)
        with _switches(CODEX_HOME=home), mock.patch.object(Path, "glob", counted):
            v._rollout_index.clear()
            v._rollout_index_at = 0.0
            fast = [v._rollout_of(t) for t in ids]
            one_scan = len(calls)
            same = fast == [v._rollout_glob(Path(home), t) for t in ids]
            calls.clear()
            late = "0199ffff-aaaa-7bbb-8ccc-000000000fff"
            (Path(home) / "sessions" / "2026" / "11" / "01" / f"rollout-2026-11-01T11-00-00-{late}.jsonl").write_text("{}\n", encoding="utf-8")
            v._rollout_index_at = 0.0
            found_late = v._rollout_of(late) is not None
            moved = fast[5]
            target = Path(home) / "archived_sessions" / moved.name
            moved.replace(target)
            v._rollout_index_at = 0.0
            found_moved = v._rollout_of(ids[5]) == target
            with _switches(NEYVIA_ROLLOUT_INDEX="0", CODEX_HOME=home):
                calls.clear()
                [v._rollout_of(t) for t in ids[:10]]
                off = len(calls) >= 10
        v._rollout_index.clear()
    return bool(all(fast) and one_scan <= 4 and same and found_late and found_moved and off)


def apply_cache_check():
    """Apply refuses a frozen release whose CL manual cache does not match its manuals, before any switch, with the
    command that fixes it; the cache check runs beside the other two and stops with them (2 Nov: the 15:30 release
    shipped a stale cache and its self-check went red on start). NEYVIA_APPLY_CACHE_CHECK=0 skips it."""
    from . import neyvia_apply as a

    class Done:
        def __init__(self, code):
            self.returncode, self.stdout, self.stderr = code, "", "CL manual cache manifest is stale"

    class Child(Done):
        def __init__(self, code):
            super().__init__(code)
            self.code, self.returncode, self.killed = code, None, False

        def communicate(self, timeout=None):
            self.returncode = self.code if not self.killed else -9
            return ("", "CL manual cache manifest is stale" if self.code else "")

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True

    def attempt(cache_code, **switches):
        started = []

        def start(command, **_):
            started.append(command)
            return Child(cache_code if "build_fixcl_manual_cache.py" in " ".join(command) else 0)
        with tempfile.TemporaryDirectory() as folder, _switches(**switches), _no_route_check(a):
            (Path(folder) / "scripts").mkdir()
            (Path(folder) / "scripts" / "build_fixcl_manual_cache.py").write_text("", encoding="utf-8")
            try:
                a.prove_frozen(Path(folder), start=start, run=lambda command, **_: Done(
                    cache_code if str(command[-2]).endswith("build_fixcl_manual_cache.py") else 0))
                return None, started
            except RuntimeError as exc:
                return str(exc), started
    stale, started = attempt(1)
    fine, _ = attempt(0)
    off, off_started = attempt(1, NEYVIA_APPLY_CACHE_CHECK="0")
    one_by_one, none_started = attempt(1, NEYVIA_APPLY_PARALLEL_CHECKS="0")
    return bool(stale and "manual cache does not match" in stale and "build_fixcl_manual_cache.py" in stale
                and any("--check" in c for c in started if "build_fixcl_manual_cache.py" in " ".join(c))
                and fine is None and off is None and not any("build_fixcl" in " ".join(c) for c in off_started)
                and one_by_one and "manual cache" in one_by_one and none_started == [])


def promote_helpers_not_turns():
    """A one-shot provider helper that keeps no session (the turn loop's warm checker) is not an active chat turn to
    nx_promote, so a restart neither waits for it nor stops and resumes a chat for it; a real CLI turn still is."""
    from unittest import mock
    import psutil
    from . import neyvia_apply
    promote = neyvia_apply._promote(REPO)
    checker = ["claude.exe", "-p", "--model", "haiku", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
               "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    table = {1: ("python.exe", ["python.exe", "run_web_backend.py", "--port", "48990"]), 2: ("claude.exe", checker),
             3: ("claude.exe", ["claude.exe", "-p", "--resume", "abc", "--output-format", "stream-json"]),
             4: ("codex.exe", ["codex.exe", "app-server", "proxy"])}

    class Fake:  # the service (1) with the warm checker (2), a real CLI turn (3) and the app-server (4) as children
        def __init__(self, pid):
            self.pid = pid

        def name(self):
            return table[self.pid][0]

        def cmdline(self):
            return table[self.pid][1]

        def children(self, recursive=False):
            return [Fake(2), Fake(3), Fake(4)] if self.pid == 1 else []

        def parent(self):
            return None
    with mock.patch.object(psutil, "Process", Fake):
        active = promote._active_turn_children(1)
        with _switches(NEYVIA_PROMOTE_HELPERS_ARE_TURNS="1"):
            old = promote._active_turn_children(1)
    return active == [3] and old == [2, 3]


def fix_longer():
    """After a self-check that could not get through every group, its "Check again" button gives the new run more time
    (twice the limit, at least 30 minutes); any other result runs again with the usual limit."""
    from unittest import mock
    from . import proof_readiness as r
    timed_out = {"state": "partial", "waiting": 3, "timeoutSeconds": 30}
    red = {"state": "failed", "failures": [{"claim": "x", "error": "boom"}], "timeoutSeconds": 600}
    with _switches(NEYVIA_PROOF_STARTUP_TIMEOUT_SECONDS="30"):
        longer = r._fix_timeout(timed_out) == 1800 and r._fix_timeout({**timed_out, "timeoutSeconds": 2400}) == 4800
        usual = r._fix_timeout(red) == 30
        with _switches(NEYVIA_PROOF_FIX_LONGER="0", NEYVIA_PROOF_STARTUP_TIMEOUT_SECONDS="30"):
            off = r._fix_timeout(timed_out) == 30
        started = []
        with tempfile.TemporaryDirectory(prefix="fix-longer-") as folder:
            r._write(folder, timed_out)
            with mock.patch.object(r, "start_background", lambda root, **k: started.append(k)):
                pressed = r.fix(folder, "rerun")
    return bool(longer and usual and off and pressed["ok"] and started == [{"timeout_seconds": 1800.0}]
                and "1800 s" in pressed["done"])


CASES = {"checks.fast-first": fast_first, "checks.syntax": syntax, "checks.visual-vocabulary": visual_vocabulary,
         "checks.journey-guarded": journey_guarded, "switch.after-check-words": after_switch_words,
         "switch.after-check-wired": switch_runs_after_check, "apply.preview-first": preview_first, "switch.gives-up-early": gives_up_early,
         "apply.page-check-boot-reads": page_check_boot_reads, "selfcheck.fix-button": fix_button,
         "selfcheck.every-group-answers": every_group_answers,
         "selfcheck.one-never-holds-the-rest": a_group_without_room_steps_aside, "selfcheck.unfinished-is-partial": unfinished_is_partial,
         "selfcheck.plain-reason": plain_reason, "selfcheck.unchanged-pass-kept": unchanged_pass_kept,
         "release.web-source": release_web_source, "release.proof-sources": release_proof_sources,
         "modulemap.tracked-only": module_map_tracked,
         "modulemap.incremental": module_map_incremental, "modulemap.names-drift": module_map_names_drift,
         "modulemap.release-parts": module_map_release_parts, "checks.visual-recheck": visual_recheck,
         "checks.visual-frozen-data": visual_frozen_data, "apply.parallel-checks": apply_parallel_checks,
         "switch.splash-paints-mark": splash_paints_mark, "switch.after-check-follow": after_switch_follow,
         "switch.chat-list-one-scan": chat_list_one_scan, "selfcheck.fix-longer": fix_longer,
         "switch.helpers-not-turns": promote_helpers_not_turns,
         "apply.cache-check": apply_cache_check}


def self_check(root=None):
    cases = []
    for identity, case in CASES.items():
        try:
            ok, error = bool(case()), None
        except Exception as exc:  # noqa: BLE001 - a raised case is a failed contract with its reason
            ok, error = False, f"{type(exc).__name__}: {str(exc)[:200]}"
        cases.append({"id": identity, "contracts": [identity], "ok": ok, **({"error": error} if error else {})})
    return {"ok": all(case["ok"] for case in cases), "contracts": [case["id"] for case in cases], "cases": cases}


if __name__ == "__main__":
    import json
    print(json.dumps(self_check(), indent=1))
