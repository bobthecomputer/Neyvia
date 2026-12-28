"""Contracts for the perception group's manual checks (awareness, perception, computer-use, browser, rea): every rewritten
check is read from its CL source and evaluated by the manual runner's own expect() on the real tool result of its goal,
produced on a scratch state root, and must fail on results that miss the goal (the old echo or bare-flag shapes, an
unloaded page, a guard violation, an empty ledger, a refused package).

Nothing appears on screen: the browser is the headless Obscura engine on assigned proof ports, computer use reads the
agent desktop's own state, the mod run is the windowless Luanti server. Two inputs are produced without live services and
say so in the observed record: the model transcription behind the image and video layers (the Codex CLI process is
replaced by a schema-valid answer, so no model call is spent) and the native window list and UIA tree behind the os and
window layers (a captured driver result shape is fed to the real projection, since a real one needs an app window)."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

CONTRACTS = ("awareness.manual.checks-observe-goal", "perception.manual.checks-observe-goal", "computer-use.manual.checks-observe-goal",
             "browser.manual.checks-observe-goal", "rea.manual.checks-observe-goal", "rea.security.read-only-observed",
             "browser.action.receipt-verified", "agent-view.frames.real-run")


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def checked(cases: list, identity: str, contract: str, case, *args):
    """Run one contract case and record what it observed; a case that raises leaves its failure on the record and re-raises.
    One that cannot look here (a program that is not on this computer) says so on its row, and the others go on."""
    started = time.perf_counter()
    row = {"id": identity, "contracts": [contract], "ok": False, "observed": None}
    cases.append(row)
    try:
        row["observed"] = case(*args)
        row["ok"] = True
    except Exception as error:  # noqa: BLE001 - the record names the failure before the self-check fails
        row["error"] = str(error)[:600]
        from .self_check import could_not_run
        if not could_not_run(row["error"]):
            raise
    finally:
        row["durationMs"] = round((time.perf_counter() - started) * 1000)
    return row["observed"]


class _Host:
    """The registry and dispatch the manual runner uses, on one scratch state root."""

    def __init__(self, root: Path):
        from .native_tools import NativeToolRegistry
        from .neyvia_workspace_tools import workspace_for
        self.root = root
        self.service = workspace_for(root)
        self.registry = NativeToolRegistry(root)

    def call(self, tool, args):
        """Exactly what a procedure step or check sees: the dispatched result, receipt-resolved and unwrapped."""
        from .neyvia_manuals import checked_action_output, unwrap
        return unwrap(checked_action_output(self.registry, tool, self.registry.call(tool, args)))


def _service(root: Path) -> _Host:
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return _Host(root)


# ---------------------------------------------------------------- awareness

def check_awareness(host: _Host) -> dict:
    from .manual_check_proof import require
    proven = []
    text = "Rename the export button to Save copy. Then check that the settings page still opens."
    prepared = host.call("neyvia.prompt.amplify", {"text": text, "requestId": "manual-checks-awareness-1"})
    record = host.call("neyvia.prompt.get", {"id": prepared["amplification"]["id"]})
    chatter = host.call("neyvia.prompt.amplify", {"text": "Thanks!", "requestId": "manual-checks-awareness-2"})
    chatter_record = host.call("neyvia.prompt.get", {"id": chatter["amplification"]["id"]})
    other = host.call("neyvia.prompt.amplify", {"text": "Open the notes pane.", "requestId": "manual-checks-awareness-3"})
    other_record = host.call("neyvia.prompt.get", {"id": other["amplification"]["id"]})
    from .prompt_amplifier import for_agent
    handed = for_agent(prepared)  # what "better prompt" gives an agent: the words, what is left to do, and the shape
    _require(handed["text"] == text and handed["id"] == prepared["amplification"]["id"] and "write the better prompt yourself" in handed["todo"] and handed["shape"],
             "awareness.manual.checks-observe-goal", "a better-prompt call hands the agent the words and how to write them")
    broken = deepcopy(record)
    broken["amplification"]["coverage"].update(ok=False, errors=["sentence:2:uncovered_span:40:83"])
    inputs = {"text": text, "requestId": "manual-checks-awareness-1"}
    proven.append(require("awareness", "prompt-amplification", "coverage", record, inputs=inputs, results={"prompt": prepared}, root=host.root,
                          tool="neyvia.prompt.get", args={"id": prepared["amplification"]["id"]},
                          misses=[chatter_record, other_record, broken, {"amplification": {"coverage": {"ok": True}}}]))
    # ended-claim-released: the agent's claim really existed and was released, not merely absent
    agent = "manual-checks-agent"
    elsewhere = host.call("neyvia.work.claim", {"files": ["src/demo/other.py"], "intent": "Another agent's finished work", "agent": "manual-checks-other"})
    host.call("neyvia.work.release", {"id": elsewhere["claim"]["id"]})
    never = host.call("neyvia.work.list", {"agent": agent})  # this agent never claimed: the old check (count 0) passed here
    _require(never["count"] == 0 and never["recentlyReleased"], "awareness.manual.checks-observe-goal", "the never-claimed board is the old check's false pass")
    claimed = host.call("neyvia.work.claim", {"files": ["src/demo/feature.py"], "intent": "Prove the release check", "agent": agent})
    live = host.call("neyvia.work.list", {"agent": agent})
    host.call("neyvia.work.release", {"id": claimed["claim"]["id"]})
    ended = host.call("neyvia.work.list", {"agent": agent})
    proven.append(require("awareness", "realbugs-lifecycle", "ended-claim-released", ended, inputs={"agent": agent}, root=host.root,
                          tool="neyvia.work.list", args={"agent": agent}, misses=[live, never]))
    return {"checks": proven, "amplificationId": record["amplification"]["id"], "released": claimed["claim"]["id"]}


# ---------------------------------------------------------------- perception

VISUAL_ANSWER = {"layout": [{"description": "A single bold word on a plain background", "bounds": None, "certainty": "observed"}],
                 "text": [{"text": "NEYVIA", "bounds": None, "certainty": "observed"}], "objects": [], "charts": [], "frontier": []}


@contextmanager
def _codex_answer():
    """Replace only the Codex CLI process behind visual transcription; every other subprocess (FFmpeg) is real."""
    from . import perception_visual
    real = subprocess.run
    calls = []

    def run(command, *args, **kwargs):
        if not command or command[0] != "codex-proof-answer":
            return real(command, *args, **kwargs)
        calls.append(command)
        target = Path(command[command.index("--output-last-message") + 1])
        target.write_text(json.dumps(VISUAL_ANSWER), encoding="utf-8")
        events = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": 0}})
        return subprocess.CompletedProcess(command, 0, stdout=events + "\n", stderr="")
    with mock.patch.object(perception_visual, "_cli", lambda: ["codex-proof-answer"]), mock.patch.object(perception_visual.subprocess, "run", run):
        yield calls


def _windows_rows():
    """CuaService.refresh rows for an allowed session window (neyvia_cua.py refresh)."""
    return {"windows": [{"window_id": 1311234, "pid": 4120, "app_name": "notepad", "process": "notepad.exe", "title": "notes.txt - Notepad",
                         "bounds": {"x": 0, "y": 0, "width": 900, "height": 640}, "is_on_screen": True, "minimized": False,
                         "allowed": True, "manual": None, "frame": None}]}


def _inspect_tree():
    """A cua-driver window inspection (structuredContent) as neyvia_cua returns it for op inspect."""
    return {"window_id": 1311234, "elements": [
        {"element_index": 0, "element_token": "e0-1311234-0", "parent_index": None, "depth": 0, "role": "Window", "label": "notes.txt - Notepad",
         "value": None, "enabled": True, "selected": False, "actions": ["focus"], "frame": {"x": 0, "y": 0, "width": 900, "height": 640}},
        {"element_index": 1, "element_token": "e0-1311234-1", "parent_index": 0, "depth": 1, "role": "Edit", "label": "Text editor",
         "value": "hello", "enabled": True, "selected": False, "actions": ["set_value", "type_text"], "frame": {"x": 0, "y": 40, "width": 900, "height": 560}}],
        "tree_markdown": "- Window notes.txt - Notepad\n  - Edit Text editor = hello", "elements_complete": True, "truncated": False}


def _make_video(path: Path):
    from .perception_video import extract_frame  # noqa: F401 - same decoder lookup the layer uses
    import shutil
    executable = shutil.which("ffmpeg") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright/ffmpeg-1011/ffmpeg-win64.exe")
    done = subprocess.run([executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=96x64:rate=5",
                           "-pix_fmt", "yuv420p", "-y", str(path)], capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or not path.is_file():
        raise RuntimeError("FFmpeg could not write the scratch video: " + done.stderr.decode(errors="replace")[:300])


def _perception_layer(host, layer, source, *, misses_from=(), extra_misses=()):
    """Read one layer through the real observe, then prove its layer-confirmed check on the real projection."""
    from .manual_check_proof import evaluate, require
    from .neyvia_manuals import resolve
    from .manual_check_proof import _check_row
    read = host.call("neyvia.perception.observe", {"layer": layer, "reset": True, "source": source})
    row = _check_row("perception", layer, "layer-confirmed")
    args = resolve(row["args"], {"source": source}, {"read": read}, host.root)
    observed = host.call("neyvia.perception.project", args)
    echo = host.call("neyvia.perception.project", {"handle": read["handle"], "path": "/layer"})  # what the old check read
    misses = [echo, *({**miss, "handle": read["handle"]} for miss in extra_misses)]  # same observation, only the value misses
    for other in misses_from:  # the same projection of another layer's real observation (a pointer it lacks fails the read itself)
        try:
            misses.append(host.call("neyvia.perception.project", {**args, "handle": other["handle"]}) | {"handle": read["handle"]})
        except (KeyError, IndexError, TypeError, ValueError, RuntimeError):
            pass
    proof = require("perception", layer, "layer-confirmed", observed, inputs={"source": source}, results={"read": read}, root=host.root,
                    tool="neyvia.perception.project", args=args, misses=misses)
    _require(evaluate("perception", layer, "layer-confirmed", observed, inputs={"source": source}, results={"read": read}, root=host.root)["passed"],
             "perception.manual.checks-observe-goal", f"{layer} passes on its own observation")
    return proof, read


def check_perception(host: _Host, browser_tab=None) -> dict:
    from . import neyvia_perception
    from PIL import Image
    identity = "perception.manual.checks-observe-goal"
    root = host.root
    proven, reads, notes = [], {}, []
    (root / "notes.txt").write_text("Perception proof note\n", encoding="utf-8")
    (root / "folder").mkdir(exist_ok=True)
    (root / "folder" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    Image.new("RGB", (64, 32), (240, 240, 240)).save(root / "word.png")
    _make_video(root / "clip.mp4")
    big = {"tooLarge": True, "ok": True, "total": 6, "hint": "Choose a deeper path or smaller limit; no value was pasted."}
    proof, reads["file"] = _perception_layer(host, "file", {"path": "notes.txt"}, extra_misses=[{**big, "handle": "x"}])
    proven.append(proof)
    proof, reads["directory"] = _perception_layer(host, "file", {"path": "folder"})
    proven.append(proof)
    proof, reads["app"] = _perception_layer(host, "app", {"tool": "neyvia.time.now", "arguments": {}})
    proven.append(proof)
    proof, reads["app-state"] = _perception_layer(host, "app", {}, misses_from=[reads["file"]])
    proven.append(proof)
    with _codex_answer() as calls:
        proof, reads["image"] = _perception_layer(host, "image", {"path": "word.png"}, misses_from=[reads["file"], reads["app"]])
        proven.append(proof)
        undecoded = {"ok": True, "handle": "x", "path": "/state/video", "value": {"sha256": "0" * 64, "frame": 2}, "offset": 0, "total": 2}
        proof, reads["video"] = _perception_layer(host, "video", {"path": "clip.mp4", "frame": 2}, misses_from=[reads["image"]], extra_misses=[undecoded])
        proven.append(proof)
        _require(not calls and "near-empty" in reads["image"]["cl"] and reads["video"]["localImage"],
                 identity, "image and decoded video frame used local projection")
        _perception_layer(host, "image", {"path": "word.png", "transcription": "model"})
    _require(len(calls) == 1, identity, "only explicit model transcription invoked the provider")
    notes.append("Image and selected video frame used the local default; a schema-valid stub served only the explicit model request.")
    with mock.patch.object(neyvia_perception, "native", lambda workspace, op, source: _windows_rows() if op == "windows" else _inspect_tree()):
        proof, reads["os"] = _perception_layer(host, "os", {"sessionId": "s-proof"}, misses_from=[reads["file"]],
                                               extra_misses=[{"ok": True, "handle": "x", "path": "/state/windows", "value": [], "total": 0}])
        proven.append(proof)
        no_tree = {"ok": True, "handle": "x", "path": "/state/elements", "value": [], "offset": 0, "total": 0}
        proof, reads["window"] = _perception_layer(host, "window", {"sessionId": "s-proof", "window_id": 1311234}, misses_from=[reads["os"]], extra_misses=[no_tree])
        proven.append(proof)
    notes.append("os/window: a captured cua-driver window list and UIA tree feed the real projection (a real one needs an app window on the agent desktop)")
    if browser_tab is not None:
        loading = {"ok": True, "handle": "x", "path": "/state/readyState", "value": "loading", "offset": 0, "total": 7}
        proof, reads["browser"] = _perception_layer(host, "browser", {"tabId": browser_tab}, extra_misses=[loading])
        proven.append(proof)
    return {"checks": proven, "layers": sorted(reads), "notes": notes}


# ---------------------------------------------------------------- computer use

def _computer_use_driver_dir():
    """The hash-verified cua-driver runtime the driver-ready check reads.

    The proof worker redirects LOCALAPPDATA (and HOME/USERPROFILE) to an empty scratch home, so the shared
    per-user helper is no longer discoverable and driver-ready would read a missing driver that is in fact
    installed. Recover the operator's real profile from USERNAME (never redirected) and admit that location
    only when both pinned executables still hash-verify, so the check keeps reading a real, verified runtime.
    """
    from . import cua_upstream
    discovered = cua_upstream.runtime_directory()
    if discovered is not None:
        return discovered
    user = os.environ.get("USERNAME", "")
    if not user:
        return None
    candidate = (Path(os.environ.get("SystemDrive", "C:") + "\\") / "Users" / user / "AppData" / "Local"
                 / "Neyvia" / "runtimes" / "cua-driver" / cua_upstream.DRIVER_VERSION)
    return candidate if cua_upstream.runtime_status(directory=candidate)["available"] else None


def check_computer_use(host: _Host) -> dict:
    from .manual_check_proof import require
    previous_driver_dir = os.environ.get("NEYVIA_CUA_DRIVER_DIR")
    if previous_driver_dir is None:
        discovered = _computer_use_driver_dir()
        if discovered is not None:
            os.environ["NEYVIA_CUA_DRIVER_DIR"] = str(discovered)
    try:
        state = host.call("neyvia.cua.state", {})
        if os.name != "nt":  # there is no private desktop to observe; what the state says about that is still checked
            desk = state["agentDesktop"]
            _require(desk["available"] is False and desk["ok"] is False and desk.get("reason") and desk.get("nextStep"),
                     "computer-use.manual.checks-observe-goal", f"a computer without the private desktop says so and why: {json.dumps(desk)[:300]}")
            from .manual_check_proof import evaluate
            for chapter, check in (("drive", "driver-ready"), ("private-journey", "desktop-undisturbed")):
                hit = evaluate("computer-use", chapter, check, state, inputs={}, root=host.root)
                _require(not hit["passed"], "computer-use.manual.checks-observe-goal", f"{check} passes without a private desktop")
            raise RuntimeError("The private agent desktop works on Windows only")
        guard = state["agentDesktop"]["guard"]
        _require(guard["ok"] is True, "computer-use.manual.checks-observe-goal", f"the agent desktop guard is clean on this PC: {guard.get('violations')}")
        unavailable = deepcopy(state)
        unavailable["driver"].update(available=False, reason="missing", missing="cua-driver.exe")
        violated = deepcopy(state)
        violated["agentDesktop"]["guard"].update(ok=False, violations={"owned_foreground_change": 1}, foreground_changes=1)
        typed = deepcopy(state)
        typed["agentDesktop"]["guard"].update(injected_keyboard_events=3)
        shown = deepcopy(state)
        shown["agentDesktop"]["guard"]["new_visible_windows"] = 1
        owner = deepcopy(state)
        owner["agentDesktop"].update(name="WinSta0\\Default")
        unhooked = deepcopy(state)
        unhooked["agentDesktop"]["guard"].update(input_hooks_installed=False)
        proven = [
            require("computer-use", "drive", "driver-ready", state, root=host.root, tool="neyvia.cua.state", args={},
                    misses=[unavailable, violated, {"driver": {"available": True}}]),
            require("computer-use", "private-journey", "desktop-undisturbed", state, root=host.root, tool="neyvia.cua.state", args={},
                    misses=[violated, typed, shown, owner, unhooked, {"agentDesktop": {"guard": {"ok": True}}}]),
        ]
        return {"checks": proven, "desktop": state["agentDesktop"]["name"], "guard": {k: guard[k] for k in ("ok", "contract", "violations", "samples")}}
    finally:
        if previous_driver_dir is None:
            os.environ.pop("NEYVIA_CUA_DRIVER_DIR", None)
        else:
            os.environ["NEYVIA_CUA_DRIVER_DIR"] = previous_driver_dir


# ---------------------------------------------------------------- browser (headless Obscura)

@contextmanager
def _obscura(root: Path):
    from .neyvia_browser import service_for
    from .proof_ports import proof_port
    backend_port, engine_port = proof_port(48461), proof_port(48462)

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            title = "Proof page " + self.path.split("?")[0].strip("/")
            body = ("<!doctype html><meta charset=utf-8><title>" + title + "</title><main><h1>" + title + "</h1><p>Manual check proof</p></main>").encode()
            if self.path.startswith("/act"):  # one control with a visible effect, one that does nothing
                body = ("<!doctype html><meta charset=utf-8><title>" + title + "</title><main><h1>" + title + "</h1>"
                        "<button id=press type=button onclick=\"document.getElementById('out').textContent='Pressed once'\">Press</button>"
                        "<button id=idle type=button>Idle</button><p id=out>Waiting</p></main>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    from .browser_obscura import loopback_port_free
    if not loopback_port_free(backend_port):  # refuse an occupied port rather than attaching to an unrelated listener
        raise OSError(f"Port {backend_port} is in use")
    server = ThreadingHTTPServer(("127.0.0.1", backend_port), Fixture)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="manual-checks-browser-fixture", daemon=True)
    thread.start()
    prior = os.environ.get("NEYVIA_BROWSER_PROOF_PORTS")
    os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = f"{backend_port}-{engine_port}"
    service = service_for(root)
    try:
        status = service.request("headless.start", {"port": engine_port, "assignedPorts": [backend_port, engine_port], "allowLocalFixtures": True,
                                                    "colorScheme": "light", "reducedMotion": "reduce"}, owner=True)
        if status.get("engine") != "obscura" or status.get("stealth") is not False or not status.get("connected"):
            raise ValueError("The admitted non-stealth Obscura engine did not start on its assigned port")
        yield service, f"http://127.0.0.1:{backend_port}"
    finally:
        try:
            if service.headless:
                service.request("headless.stop", {}, owner=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            if prior is None:
                os.environ.pop("NEYVIA_BROWSER_PROOF_PORTS", None)
            else:
                os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = prior


def check_browser(host: _Host, service, base: str) -> dict:
    from .manual_check_proof import require
    identity = "browser.manual.checks-observe-goal"
    opened = host.call("neyvia.browser.open", {"engine": "obscura", "url": base + "/first"})
    tab = opened["tabId"]
    service.request("tab.grant", {"tabId": tab, "enabled": True}, owner=True)
    before = host.call("neyvia.browser.observe", {"tabId": tab})
    target = base + "/second?step=2"
    navigated = host.call("neyvia.browser.tab", {"op": "navigate", "tabId": tab, "url": target})
    page = host.call("neyvia.browser.observe", {"tabId": tab})
    _require(page["url"] == target and before["url"] == base + "/first", identity, f"the engine moved the tab: {before['url']} -> {page['url']}")
    second = host.call("neyvia.browser.open", {"engine": "obscura", "url": target})
    elsewhere = host.call("neyvia.browser.observe", {"tabId": second["tabId"]})
    loading = {**deepcopy(page), "readyState": "loading"}
    inputs = {"tabId": tab, "url": target}
    proven = [require("browser", "backend", "navigated", page, inputs=inputs, results={"navigated": navigated}, root=host.root,
                      tool="neyvia.browser.observe", args={"tabId": tab}, misses=[before, elsewhere, loading])]
    open_state = host.call("neyvia.browser.state", {})
    host.call("neyvia.browser.tab", {"op": "close", "tabId": tab})
    closed_state = host.call("neyvia.browser.state", {})
    _require(any(t["id"] == second["tabId"] for t in closed_state["tabs"]), identity, "the other tab stays open, so the check reads a non-empty list")
    proven.append(require("browser", "backend", "closed", closed_state, inputs={"tabId": tab}, root=host.root,
                          tool="neyvia.browser.state", args={}, misses=[open_state]))
    return {"checks": proven, "tab": tab, "otherTab": second["tabId"], "url": page["url"], "title": page["title"]}


def browser_ref_bindings(root: Path) -> dict:
    """Production CL binding only, with a confined observation shape; no browser or action is dispatched."""
    from .neyvia_gateway import NeyviaToolGateway
    from .cl.protocol import Protocol
    from .cl.parser import parse_action
    from .cl.host import StaleHandleError
    identity = 'browser.action.receipt-verified'
    root.mkdir(parents=True, exist_ok=True)
    protocol = Protocol(NeyviaToolGateway(root, allow_mutations=True,
        allowed_mutation_tools={'neyvia.browser.observe', 'neyvia.browser.action'}, managed_capabilities=False), lazy_manuals=True)
    protocol.describe(level=1, layer='browser')
    bound = protocol.host
    def observe(revision):
        value = {'tabId':'owned-tab', 'revision':revision,
                 'elements':[{'id':'7', 'role':'switch', 'name':'Yearly', 'actions':['click']}]}
        bound.latest['browser'] = value
        bound._state('browser', value, observer='neyvia.browser.observe', args={'tabId':'owned-tab'})
        return next(ref for ref in reversed(bound.refs) if ref.startswith('e') and bound.refs[ref]['layer']=='browser')
    def arguments(element, internal=False):
        return bound._arguments(parse_action(f'browser.action(tabId="owned-tab",element={element},action="click")'), internal=internal)[0]
    first = observe('rev-one')
    quoted, bare, procedure = arguments(json.dumps(first)), arguments(first), arguments(json.dumps(first), True)
    _require(quoted == bare == procedure and quoted['element']=='7' and quoted['revision']=='rev-one', identity,
             'quoted/unquoted references or a manual step did not bind to the same native element/revision')
    second = observe('rev-two')
    rejected = []
    for internal in (False, True):
        try:
            arguments(json.dumps(first), internal)
        except StaleHandleError:
            rejected.append(internal)
    _require(rejected == [False, True], identity, 'a stale quoted ref reached argument dispatch')
    try:
        arguments('"unseen-control"')
        unseen = False
    except ValueError:
        unseen = True
    current = arguments(json.dumps(second))
    _require(unseen and current['element']=='7' and current['revision']=='rev-two', identity,
             'an unseen literal was admitted, or the refreshed ref/revision did not bind')
    return {'quotedNativeElement':quoted['element'], 'procedureNativeElement':procedure['element'],
            'staleDirectAndProcedureRefused':len(rejected), 'unseenLiteralRefused':unseen,
            'freshRevision':current['revision'], 'boundary':'Actual CL gateway/adapter and argument binder, confined native shape only; no browser or dispatch.'}


def check_browser_action(host: _Host, service, base: str) -> dict:
    bindings = browser_ref_bindings(host.root / 'browser-ref-bindings')
    """B20: a headless browser.action returns an actionId and a receipt that browser.receipt reads back, so the manual's
    drive-single-action procedure, run through the real manual runner on the headless Obscura engine, checks the
    action's own receipt (its id, element, verb and revision, done, verified) instead of page readiness."""
    from . import neyvia_manuals as nm
    from .manual_check_proof import evaluate, require
    from .neyvia_browser import BrowserError
    identity = "browser.action.receipt-verified"
    opened = host.call("neyvia.browser.open", {"engine": "obscura", "url": base + "/act"})
    tab = opened["tabId"]
    service.request("tab.grant", {"tabId": tab, "enabled": True}, owner=True)
    page = host.call("neyvia.browser.observe", {"tabId": tab})
    named = lambda name: next(str(e["id"]) for e in page["elements"] if e.get("name") == name)
    press, idle = named("Press"), named("Idle")
    inputs = {"tabId": tab, "revision": page["revision"], "element": press, "action": "click", "value": "",
              "expect": {"path": "/text", "contains": "Pressed once"}}
    dispatch = lambda tool, arguments, action_id="": host.registry.call(tool, arguments)
    run = nm.run(host.service, {"id": "browser", "chapter": "backend", "procedure": "drive-single-action", "inputs": inputs}, host.registry, dispatch)
    _require(run["ok"] and run["status"] == "completed" and [c["passed"] for c in run["checks"]] == [True], identity,
             f"the manual runner completes drive-single-action with its receipt check passed: {run.get('error')}")
    effect = run["results"]["effect"]
    _require(effect["status"] == "done" and effect["actionId"] == effect["receipt"]["id"] and effect["verification"]["verified"] is True,
             identity, "the action returns its actionId, verification and receipt")
    receipt = host.call("neyvia.browser.receipt", {"actionId": effect["actionId"]})
    _require(Path(receipt["receiptPath"]).is_file() and json.loads(Path(receipt["receiptPath"]).read_text(encoding="utf-8"))["id"] == effect["actionId"]
             and "value" not in receipt, identity, "the receipt is saved to disk without the typed value")
    service.actions.pop(effect["actionId"])  # evicted from memory (restart, bound): the saved receipt still answers
    reread = host.call("neyvia.browser.receipt", {"actionId": effect["actionId"]})
    _require(reread["result"]["verification"] == receipt["result"]["verification"], identity, "the saved receipt answers after eviction")
    # Failure path: a real click whose effect never appears is refused with its own failed receipt, and the runner stops.
    fresh = host.call("neyvia.browser.observe", {"tabId": tab})
    idle_inputs = {**inputs, "revision": fresh["revision"], "element": idle, "expect": {"path": "/text", "contains": "Never shown"}}
    refused = nm.run(host.service, {"id": "browser", "chapter": "backend", "procedure": "drive-single-action", "inputs": idle_inputs}, host.registry, dispatch)
    _require(refused["ok"] is False and refused["status"] == "failed" and "effect" not in refused["results"], identity,
             "the runner stops when the single dispatched effect is not verified")
    try:
        service.request("action", {k: idle_inputs[k] for k in ("tabId", "revision", "element", "action", "expect")}, owner=False)
        failed_id = None
    except BrowserError as error:
        failed_id = (getattr(error, "receipt", None) or {}).get("actionId")
    _require(failed_id, identity, "an unverified headless action raises with the actionId of its receipt")
    try:  # through the registry a failed operation's receipt is a tool failure naming its code, like a native one
        host.call("neyvia.browser.receipt", {"actionId": failed_id})
        surfaced = None
    except RuntimeError as error:
        surfaced = str(error)
    _require(surfaced and "effect_unconfirmed" in surfaced, identity, f"reading the failed receipt through the registry reports its failure: {surfaced}")
    failed = service.request("action.get", {"actionId": failed_id})  # the same receipt as data (what browser.wait and the UI read)
    _require(failed["status"] == "failed" and failed["result"]["verification"]["verified"] is False, identity, "the failed receipt is readable")
    other_element = {**deepcopy(receipt), "element": idle}
    unverified = deepcopy(receipt)
    unverified["result"]["verification"]["verified"] = False
    queued = {**deepcopy(receipt), "status": "queued", "result": None}
    proven = [require("browser", "backend", "action-verified", receipt, inputs=inputs, results={"effect": effect}, root=host.root,
                      tool="neyvia.browser.receipt", args={"actionId": effect["actionId"]},
                      misses=[failed, other_element, unverified, queued, {**deepcopy(receipt), "revision": fresh["revision"]}, {"ok": True}])]
    own_failure = evaluate("browser", "backend", "action-verified", failed, inputs=idle_inputs, results={"effect": {"actionId": failed_id}}, root=host.root)
    _require(not own_failure["passed"], identity, "the check fails on the failed action's own receipt")
    host.call("neyvia.browser.tab", {"op": "close", "tabId": tab})
    return {"checks": proven, "clBindings": bindings, "actionId": effect["actionId"], "verification": receipt["result"]["verification"],
            "failedActionId": failed_id, "runnerFailure": refused.get("error")}


class _FrameLaya:
    """LAYA's routing answer for agentview.frames, held to a fixed reply so no model or service is called."""

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def system1(self, prompt, schema, *, scope, preconditions, timeout_s=2):
        self.calls += 1
        if self.answer == "unavailable":
            return {"available": False, "reason": "proof: LAYA is off"}
        return {"available": True, "answer": self.answer, "confidence": .99, "escalate": False}

    @staticmethod
    def query(root, domain, observation, labels=None, **_kwargs):
        return {"answer": None, "confidence": 0, "escalate": True, "reason": "no-episodes", "source": "laya-instant"}


def check_agentview_frames(host: _Host, service, base: str) -> dict:
    """B14: agentview.frames checks the keyframes a real mirrored run recorded. A Codex-labelled agent navigates a
    headless Obscura tab and clicks a button; the agent view mirrors it (its own pump captures the tab) and keeps a
    keyframe before and after the click. The manual's frames-real check passes on that run read from disk, and fails on
    copies of the same run whose after-frame is blank, is the frame from before the click, shows another page (LAYA
    confidently says no visible effect, or LAYA is unavailable and the action is held for Paul), or lost its binding."""
    import shutil
    from PIL import Image
    from . import laya_instant, laya_service
    from .manual_check_proof import require
    from .neyvia_agentview import AGENT_CLIENT, view_for
    from .neyvia_agentview_checks import recorded
    identity = "agent-view.frames.real-run"
    client = {"app": "codex", "chatId": "frames-proof", "title": "Press the button"}
    key = "codex:frames-proof"
    opened = host.call("neyvia.browser.open", {"engine": "obscura", "url": base + "/other"})
    tab = opened["tabId"]
    service.request("tab.grant", {"tabId": tab, "enabled": True}, owner=True)
    view = view_for(host.root)

    def keyframes(predicate, what):
        for _ in range(120):
            with view.lock:
                run = view.runs.get(key)
                rows = [dict(k) for k in run.keyframes] if run else []
            if any(predicate(k) for k in rows):
                return run, rows
            time.sleep(0.1)
        raise ValueError(f"Contract {identity}: the agent view never recorded {what}")

    token = AGENT_CLIENT.set(client)
    try:
        service.request("tab.navigate", {"tabId": tab, "url": base + "/act?frames=1"}, owner=True)
        run, _ = keyframes(lambda k: k["reason"] in {"start", "after"}, "the page before the click")
        page = host.call("neyvia.browser.observe", {"tabId": tab})
        press = next(str(e["id"]) for e in page["elements"] if e.get("name") == "Press")
        acted = host.call("neyvia.browser.action", {"tabId": tab, "revision": page["revision"], "element": press, "action": "click",
                                                    "expect": {"path": "/text", "contains": "Pressed once"}})
        action_entry = next(e for e in reversed(list(run.entries)) if e.get("kind") == "action")
        run, rows = keyframes(lambda k: k["reason"] == "after" and k.get("action") == action_entry["id"], "an after-frame for the click")
    finally:
        AGENT_CLIENT.reset(token)
    with view.lock:
        view.save(run, force=True)
    goal = host.call("neyvia.agentview.frames", {"run": key})
    shows = next(c for c in goal["checks"] if c["id"] == "actions.frame-shows-action")["observed"]
    changed = next(c for c in goal["checks"] if c["id"] == "actions.picture-changed")["observed"]
    _require(goal["ok"] and goal["actions"] == 1 and shows["seen"] and shows["seen"][0]["read"] == "Press" and changed["compared"] == 1,
             identity, f"the real run's after-frame reads the clicked control and differs from the frame before: {json.dumps(goal['checks'])[:600]}")
    after = next(k for k in rows if k["reason"] == "after" and k.get("action") == action_entry["id"])
    before = max((k for k in rows if k["t"] < action_entry["t"]), key=lambda k: k["t"])

    def variant(name, edit_frame=None, edit_index=None, laya="unavailable"):
        """A copy of the recorded run on its own scratch root, with one thing changed, read by the real check."""
        root = host.root.parent / ("frames-" + name)
        copy = root / ".neyvia/agentview" / run.directory.name
        shutil.copytree(run.directory, copy)
        index = json.loads((copy / "index.json").read_text(encoding="utf-8"))
        if edit_frame:
            edit_frame(copy / after["file"])
            row = next(k for k in index["keyframes"] if k["id"] == after["id"])
            row["bytes"] = (copy / after["file"]).stat().st_size  # recorded that way, so only the picture differs
        if edit_index:
            edit_index(index)
        (copy / "index.json").write_text(json.dumps(index), encoding="utf-8")
        fake = _FrameLaya(laya)
        with mock.patch.object(laya_service, "system1", fake.system1), mock.patch.object(laya_instant, "query", fake.query):
            return recorded(root, {"run": key}), fake.calls

    blank, _ = variant("blank", lambda path: Image.new("RGB", (after["w"], after["h"]), (255, 255, 255)).save(path, quality=72))
    stale, _ = variant("stale", lambda path: shutil.copyfile(run.directory / before["file"], path))
    other_page = Image.new("RGB", (after["w"], after["h"]), (250, 250, 250))
    from PIL import ImageDraw
    ImageDraw.Draw(other_page).text((20, 20), "Unrelated page", fill=(0, 0, 0))
    elsewhere = lambda path: other_page.resize((after["w"], after["h"])).save(path, quality=72)
    rejected, rejected_calls = variant("rejected", elsewhere, laya="no-visible-effect")
    held, held_calls = variant("held", elsewhere, laya="unavailable")
    judged, judged_calls = variant("judged", elsewhere, laya="effect-visible")
    unbound, _ = variant("unbound", edit_index=lambda index: [e.pop("kf", None) for e in index["entries"]])
    state = lambda result, check: next(c for c in result["checks"] if c["id"] == check)
    _require(not state(blank, "frames.not-blank")["ok"] and not state(stale, "actions.picture-changed")["ok"]
             and state(rejected, "actions.frame-shows-action")["observed"]["rejected"] and rejected_calls == 1
             and state(held, "actions.frame-shows-action")["observed"]["held"][0]["reason"].startswith("LAYA is unavailable")
             and state(judged, "actions.frame-shows-action")["ok"] and judged_calls == 1
             and not state(unbound, "actions.after-frame")["ok"], identity,
             "each changed copy fails on its own check, and a confident LAYA verdict decides an action the frame text cannot")
    inputs = {"run": key}
    proven = [require("agent-view", "watch", "frames-real", goal, inputs=inputs, root=host.root, tool="neyvia.agentview.frames", args=inputs,
                      misses=[blank, stale, rejected, held, unbound, {**deepcopy(goal), "run": "agent:obscura"}, {"ok": True}])]
    return {"checks": proven, "run": key, "frames": goal["frames"], "seen": shows["seen"], "compared": changed["compared"],
            "glance": state(goal, "frames.laya-glance")["observed"], "action": acted["actionId"],
            "laya": {"judged": state(judged, "actions.frame-shows-action")["observed"]["judgedByLaya"],
                     "held": state(held, "actions.frame-shows-action")["observed"]["held"]}}


# ---------------------------------------------------------------- rea

NVD_ANSWER = {"totalResults": 1, "vulnerabilities": [{"cve": {"id": "CVE-2021-44228", "published": "2021-12-10T10:15:09.143", "lastModified": "2023-11-07T03:39:36.747",
              "vulnStatus": "Analyzed", "descriptions": [{"lang": "en", "value": "Apache Log4j2 JNDI features do not protect against attacker controlled LDAP endpoints."}],
              "metrics": {"cvssMetricV31": [{"cvssData": {"version": "3.1", "baseScore": 10.0, "baseSeverity": "CRITICAL",
                                                          "vectorString": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"}}]},
              "weaknesses": [{"description": [{"lang": "en", "value": "CWE-502"}]}], "references": [{"url": "https://logging.apache.org/log4j/2.x/security.html"}]}}]}


def _fake_network(url, **_kwargs):
    """Public vulnerability services answered from the published response shapes; nothing leaves the machine."""
    import urllib.error
    if url.startswith("https://services.nvd.nist.gov/"):
        return NVD_ANSWER
    if "known_exploited_vulnerabilities" in url:
        return {"catalogVersion": "2026.10.15", "dateReleased": "2026-10-15T00:00:00Z",
                "vulnerabilities": [{"cveID": "CVE-2021-44228", "vendorProject": "Apache", "product": "Log4j2", "vulnerabilityName": "Apache Log4j2 RCE",
                                     "dateAdded": "2021-12-10", "dueDate": "2021-12-24", "knownRansomwareCampaignUse": "Known", "requiredAction": "Apply updates"}]}
    if url.startswith("https://api.first.org/"):
        return {"data": [{"cve": "CVE-2021-44228", "epss": "0.94", "percentile": "0.99", "date": "2026-10-15"}]}
    raise urllib.error.URLError("not served in this proof")


def check_rea(host: _Host, scratch: Path) -> dict:
    from . import rea_security
    from .manual_check_proof import require
    from .neyvia_gamedev import handle_command
    from .proofs_rea import _fake_luanti, luanti_install
    identity = "rea.manual.checks-observe-goal"
    root = host.root
    proven, skipped = [], []
    scratch.mkdir(parents=True, exist_ok=True)
    # identified
    archive = scratch / "fixture.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("a/readme.txt", "hello")
    blob = scratch / "blob.dat"
    blob.write_bytes(bytes((i * 37 + 11) % 256 for i in range(512)))
    unknown = host.call("neyvia.rea.inspect", {"path": str(blob)})
    _require(unknown["format"] == "unknown", identity, f"an unrecognised blob is reported unknown: {unknown['format']}")
    triage = host.call("neyvia.rea.inspect", {"path": str(archive)})
    proven.append(require("rea", "evidence", "identified", triage, inputs={"path": str(archive)}, root=root, tool="neyvia.rea.inspect",
                          args={"path": str(archive)}, misses=[unknown, {"format": "zip"}]))
    # has-callers
    fixture = next(iter(sorted(Path(r"C:\Program Files\dotnet\shared\Microsoft.NETCore.App").glob("*/System.Console.dll"), reverse=True)), None) if os.name == "nt" else None
    if fixture is None:
        skipped.append({"check": "rea/evidence/has-callers", "reason": "no .NET shared runtime assembly on this PC to read"})
    else:
        callers = host.call("neyvia.rea.managed_calls", {"path": str(fixture), "target": "System.Console::get_Out"})
        nobody = host.call("neyvia.rea.managed_calls", {"path": str(fixture), "target": "System.Console::NoSuchMember"})
        proven.append(require("rea", "evidence", "has-callers", callers, inputs={"path": str(fixture), "target": "System.Console::get_Out"}, root=root,
                              tool="neyvia.rea.managed_calls", misses=[nobody]))
    # graphed
    app = scratch / "js-app"
    (app / "src").mkdir(parents=True, exist_ok=True)
    (app / "package.json").write_text(json.dumps({"name": "proof-app", "main": "src/main.js"}), encoding="utf-8")
    (app / "src" / "main.js").write_text("const util = require('./util');\nfunction go() { return util.list(); }\nmodule.exports = { go };\n", encoding="utf-8")
    (app / "src" / "util.js").write_text("module.exports = { list: () => [] };\n", encoding="utf-8")
    graph = host.call("neyvia.rea.javascript", {"path": str(app)})
    empty = deepcopy(graph)
    empty.update(modules=[], moduleCount=0, edges=[])
    proven.append(require("rea", "evidence", "graphed", graph, inputs={"path": str(app), "seed": "go"}, root=root, tool="neyvia.rea.javascript",
                          args={"path": str(app)}, misses=[empty, {"modules": []}]))
    # ledger-open
    gap = {"subject": "fixture.zip", "question": "What produced the archive?", "why": "No producer metadata", "nextProbe": "rea.strings on the producer"}
    recorded = host.call("neyvia.rea.unknown_record", gap)
    ledger = host.call("neyvia.rea.unknowns", {"status": "open", "subject": gap["subject"]})
    elsewhere = host.call("neyvia.rea.unknowns", {"status": "open", "subject": "other.bin"})
    resolved = deepcopy(ledger)
    for row in resolved["unknowns"]:
        row["status"] = "resolved"
    proven.append(require("rea", "evidence", "ledger-open", ledger, inputs=gap, results={"unknown": recorded}, root=root, tool="neyvia.rea.unknowns",
                          args={"status": "open", "subject": gap["subject"]}, misses=[elsewhere, resolved]))
    # read-only scan
    project = scratch / "deps"
    project.mkdir(exist_ok=True)
    (project / "requirements.txt").write_text("requests==2.25.1\n", encoding="utf-8")
    bare = scratch / "no-deps"
    bare.mkdir(exist_ok=True)
    (bare / "README.md").write_text("nothing to scan\n", encoding="utf-8")
    with mock.patch.object(rea_security, "_http", _fake_network):
        scan = host.call("neyvia.rea.security_scan", {"offline": True, "path": str(project)})
        nothing = host.call("neyvia.rea.security_scan", {"offline": True, "path": str(bare)})
        proven.append(require("rea", "security", "read-only", scan, inputs={"path": str(project)}, results={"scan": scan}, root=root,
                              tool="neyvia.rea.security_scan", args={"offline": True, "path": str(project)}, misses=[nothing, {"readOnly": True}]))
        # answered: the online action fills the cache, the offline check reads it back
        cve = "CVE-2021-44228"
        uncached = host.call("neyvia.rea.vuln_lookup", {"cve": "CVE-2014-0160", "offline": True})
        host.call("neyvia.rea.vuln_lookup", {"cve": cve})
        answer = host.call("neyvia.rea.vuln_lookup", {"cve": cve, "offline": True})
    proven.append(require("rea", "security", "answered", answer, inputs={"cve": cve}, root=root, tool="neyvia.rea.vuln_lookup",
                          args={"cve": cve, "offline": True}, misses=[uncached, {"sources": {}}]))
    # modding: target, verify, sandbox run
    previous = os.environ.get("NEYVIA_GAMEDEV_WORKSPACE")
    workspace = scratch / "mods"
    workspace.mkdir(exist_ok=True)
    os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = str(workspace)
    try:
        engine = luanti_install()
        game = engine or _fake_luanti(workspace / "fake-game")
        target = host.call("neyvia.gamedev.mod_target", {"gamePath": str(game)})
        (workspace / "not-a-game").mkdir(exist_ok=True)
        nothing_there = host.call("neyvia.gamedev.mod_target", {"gamePath": str(workspace / "not-a-game")})
        proven.append(require("rea", "modding", "target-known", target, inputs={"gamePath": str(game)}, root=root, tool="neyvia.gamedev.mod_target",
                              misses=[nothing_there]))
        host.call("neyvia.gamedev.mod_create", {"projectPath": "proof_mod", "gamePath": str(game), "id": "proof_mod", "name": "Proof Mod", "description": "manual check proof"})
        files = [row["path"] for row in host.call("neyvia.gamedev.mod_inspect", {"projectPath": "proof_mod"})["files"]]
        host.call("neyvia.gamedev.mod_pack", {"projectPath": "proof_mod", "files": files, "path": "proof_mod.zip", "game": "Luanti"})
        verified = host.call("neyvia.gamedev.mod_verify", {"packagePath": "proof_mod.zip", "gamePath": str(game)})
        (workspace / "proof_mod" / "helper.exe").write_bytes(b"MZ" + b"\0" * 64)
        host.call("neyvia.gamedev.mod_pack", {"projectPath": "proof_mod", "files": files + ["helper.exe"], "path": "proof_bad.zip", "game": "Luanti"})
        refused = handle_command(root, "gamedev_mod_verify_command", {"packagePath": "proof_bad.zip", "gamePath": str(game)})
        _require(refused["verdict"] == "refused", identity, "the package with an executable is refused by the real verifier")
        mismatched = {**deepcopy(verified), "engineMatches": False}
        proven.append(require("rea", "modding", "verified", verified, inputs={"gamePath": str(game), "packagePath": "proof_mod.zip"}, root=root,
                              tool="neyvia.gamedev.mod_verify", misses=[refused, mismatched, {"verdict": "ok"}]))
        if engine is None:
            skipped.append({"check": "rea/modding/mod-loaded", "reason": "no Luanti install (NEYVIA_REA_LUANTI); the loaded-mod receipt needs the real windowless engine run"})
        else:
            host.call("neyvia.gamedev.mod_sandbox", {"packagePath": "proof_mod.zip", "gamePath": str(game), "sandboxPath": "proof-sandbox"})
            unran = host.call("neyvia.gamedev.mod_receipt", {"sandboxPath": "proof-sandbox"})
            run = host.call("neyvia.gamedev.mod_run", {"sandboxPath": "proof-sandbox", "timeoutSeconds": 120, "port": 30996})
            _require(run["window"] is False and run["modLoaded"] is True, identity, f"the windowless engine loaded the mod: {run.get('excerpt', [])[:4]}")
            receipt = host.call("neyvia.gamedev.mod_receipt", {"sandboxPath": "proof-sandbox"})
            failed = deepcopy(receipt)
            failed["run"].update(modLoaded=False, failures=["ERROR[Main]: ModError"])
            proven.append(require("rea", "modding", "mod-loaded", receipt, inputs={"sandboxPath": "proof-sandbox"}, results={"verification": verified}, root=root,
                                  tool="neyvia.gamedev.mod_receipt", args={"sandboxPath": "proof-sandbox"}, misses=[unran, failed, {"run": {"modLoaded": True}}]))
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GAMEDEV_WORKSPACE", None)
        else:
            os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = previous
    return {"checks": proven, "skipped": skipped, "notes": ["answered: NVD/KEV/EPSS answers are served from their published shapes by a patched HTTP seam; the cache and offline read are real"]}


def check_rea_read_only(host: _Host, scratch: Path) -> dict:
    """B21: security_scan observes read-only instead of asserting it. The subject is hashed before and after the scan;
    readOnly is true only when the hashes match, and the manual's read-only check binds the check scan's hashes to the
    procedure's own scan, so a subject that changed during or after the action fails."""
    from . import rea_security
    from .manual_check_proof import evaluate, require
    identity = "rea.security.read-only-observed"
    root = host.root
    scratch.mkdir(parents=True, exist_ok=True)

    def project(name):
        folder = scratch / name
        (folder / "bin").mkdir(parents=True, exist_ok=True)
        (folder / "requirements.txt").write_text("requests==2.25.1\n", encoding="utf-8")
        (folder / "bin" / "tool.exe").write_bytes(b"MZ" + bytes(range(256)) * 2)  # a file the hardening pass reads
        (folder / "notes.md").write_text("not parsed, still part of the subject\n", encoding="utf-8")
        return folder

    steady, moving, later = project("steady"), project("moving"), project("later")
    args = lambda folder: {"offline": True, "path": str(folder)}
    real_query = rea_security.osv_query

    def concurrent_writer(packages, cache, **kwargs):  # another process edits the subject while the scan reads it
        (moving / "requirements.txt").write_text("requests==2.25.1\nurllib3==1.26.4\n", encoding="utf-8")
        return real_query(packages, cache, **kwargs)

    with mock.patch.object(rea_security, "_http", _fake_network):
        scan = host.call("neyvia.rea.security_scan", args(steady))  # the procedure's action
        observed = host.call("neyvia.rea.security_scan", args(steady))  # the check's own observer call
        with mock.patch.object(rea_security, "osv_query", concurrent_writer):
            changed = host.call("neyvia.rea.security_scan", args(moving))
        later_scan = host.call("neyvia.rea.security_scan", args(later))
        (later / "notes.md").write_text("edited between the action and the check\n", encoding="utf-8")
        later_check = host.call("neyvia.rea.security_scan", args(later))
    hashes = scan["subjectHash"]
    _require(scan["readOnly"] is True and hashes["unchanged"] is True and hashes["before"] == hashes["after"] == observed["subjectHash"]["before"],
             identity, f"a scan of an untouched folder observes equal hashes: {hashes}")
    _require(hashes["files"] == 3 and hashes["contentHashed"] >= 2 and hashes["complete"] is True, identity,
             f"the hash covers every file and the content of the files the scan read: {hashes}")
    moved = changed["subjectHash"]
    _require(changed["readOnly"] is False and moved["unchanged"] is False and moved["before"] != moved["after"]
             and any("subject changed during the scan" in text for text in changed["limitations"]), identity,
             f"a subject written during the scan reports readOnly false with both hashes and says so: {moved}")
    _require(later_check["readOnly"] is True and later_check["subjectHash"]["before"] != later_scan["subjectHash"]["after"], identity,
             "an edit between the action and the check changes the hash the check observes")
    inputs = {"path": str(steady)}
    stripped = {k: v for k, v in deepcopy(observed).items() if k != "subjectHash"}  # the old hard-coded shape
    proven = [require("rea", "security", "read-only", observed, inputs=inputs, results={"scan": scan}, root=root,
                      tool="neyvia.rea.security_scan", args=args(steady),
                      misses=[stripped, {**deepcopy(observed), "readOnly": False}, changed, later_check, {"readOnly": True}])]
    # The failure path as the procedure meets it: the action's own scan changed its subject, the check reads it back.
    during = evaluate("rea", "security", "read-only", changed, inputs={"path": str(moving)}, results={"scan": changed}, root=root)
    after_action = evaluate("rea", "security", "read-only", later_check, inputs={"path": str(later)}, results={"scan": later_scan}, root=root)
    _require(not during["passed"] and not after_action["passed"], identity,
             "the check fails when the subject changed during the action's scan or between the action and the check")
    return {"checks": proven, "unchanged": {k: hashes[k] for k in ("before", "files", "contentHashed")},
            "changed": {"before": moved["before"], "after": moved["after"], "readOnly": changed["readOnly"]},
            "failurePath": {"duringScan": during["passed"], "afterAction": after_action["passed"]}}


DICTATION_CLIENT = Path(os.environ.get("NEYVIA_DICTATION_CLIENT") or Path.home() / "Projects/dictation-phonon2/native_dictation_client.py")


def check_owner_input_tag(scratch: Path) -> dict:
    """Paul's dictation keystrokes carry the owner tag and the guard keeps them out of the injected count, while any
    untagged or wrongly tagged injected keystroke is counted (one within an action pauses that session) and logged with
    where it landed. Driven through the
    guard's real recording code and the dictation client's real paste; no key is ever sent to Paul's desktop."""
    import importlib.util
    from .cua_guard import ZeroDisturbanceGuard
    from .owner_input_tag import owner_tag, tag_path
    identity = "computer-use.guard.owner-dictation-tagged"
    scratch.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = str(scratch / "localappdata")
    try:
        tag = owner_tag()
        _require(0 < tag < 2 ** 62 and tag_path().is_file() and owner_tag() == tag, identity, "the tag is created once and read back unchanged")
        guard = ZeroDisturbanceGuard(external_log=scratch / "external-guard.jsonl")
        guard._record_input("keyboard", 0x10, tag, 4242)
        guard._record_input("keyboard", 0x00, 0, 4242)
        _require(guard._owner_keyboard_events == 1 and guard._physical_keyboard_events == 1 and not guard._violations
                 and guard._injected_keyboard_events == 0, identity, "a tagged keystroke and a physical one leave the guard clean")
        guard._record_input("keyboard", 0x10, 0, 4242)
        guard._record_input("keyboard", 0x10, tag + 1, 777)
        _require(guard._injected_keyboard_events == 2 and not guard._violations
                 and [(row["extraInfo"], row["foregroundPid"]) for row in guard._injected_keyboard_log] == [(0, 4242), (tag + 1, 777)],
                 identity, "untagged and wrongly tagged injected keys are counted, logged with their target, and do not stop the guard")
        counted = {k: guard._receipt()[k] for k in ("foreground_changes", "new_visible_windows", "injected_mouse_events", "injected_keyboard_events")}
        before = {"foregroundWindowId": "1", "cursor": [0, 0], "attributedGuard": {**counted, "injected_keyboard_events": 1}}
        from .neyvia_cua import CuaService
        _require(not CuaService.preservation(before, {**before, "attributedGuard": counted})["foregroundPreserved"], identity,
                 "an injected key that falls within an action still pauses its session")
        sent = []
        if DICTATION_CLIENT.is_file():
            spec = importlib.util.spec_from_file_location("neyvia_proof_dictation_client", DICTATION_CLIENT)
            module = importlib.util.module_from_spec(spec)
            import sys
            sys.modules[spec.name] = module  # its dataclasses look their module up while loading
            try:
                spec.loader.exec_module(module)
            finally:
                sys.modules.pop(spec.name, None)
            clipboard = module.WindowsClipboard.__new__(module.WindowsClipboard)
            clipboard.user32 = type("Recorder", (), {"keybd_event": staticmethod(lambda *args: sent.append(args))})()
            clipboard.paste()
            _require(len(sent) == 4 and all(getattr(args[3], "value", None) == tag for args in sent), identity,
                     "every key the dictation client's paste sends carries the owner tag")
        return {"guard": {"owner": guard._owner_keyboard_events, "injected": guard._injected_keyboard_events,
                          "log": guard._injected_keyboard_log},
                "dictationClient": str(DICTATION_CLIENT) if sent else "absent", "pasteKeys": len(sent)}
    finally:
        if previous is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = previous


def check_guard_window_observation(scratch: Path) -> dict:
    """Drive the production visibility recorder; never show or hide an OS window."""
    from unittest import mock
    import time
    from .cua_guard import ZeroDisturbanceGuard
    identity = "computer-use.guard.window-observation-bound"
    scratch.mkdir(parents=True, exist_ok=True)
    with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(scratch / "localappdata")}):
        guard = ZeroDisturbanceGuard(external_log=scratch / "guard.jsonl")
        guard.register_pid(os.getpid())  # this process stands for a program that an agent opened
        guard._started = time.monotonic()
        hidden = []
        # The event callback must carry its actual read to the coverless check.
        guard._record_observed_visible_event(101, os.getpid(), hidden.append,
                                            {"rect": [0, 0, 0, 0]})
        _require(101 in guard._coverless_windows and not guard._violations and not hidden,
                 identity, "a coverless event uses its supplied observation without a sticky callback failure")
        guard._parked[102] = {"pid": os.getpid(), "receipt": {"route": "agent-bureau", "membershipVerified": True}}
        guard._record_observed_visible_event(102, os.getpid(), hidden.append,
                                            {"rect": [0, 0, 100, 100], "cloak": 2, "nativeContainment": True})
        _require(102 in guard._cloaked_observed and not guard._violations and not hidden,
                 identity, "verified cloaked containment stays clean")
        guard._record_observed_visible_event(103, os.getpid(), hidden.append,
                                            {"rect": [0, 0, 100, 100]})
        _require(hidden == [103] and guard._violations.get("new_owned_visible_input_window")
                 and "input_event_observation_failed" not in guard._violations,
                 identity, "an actual drawable escape still fails closed and requests emergency hiding")
        return {"coverless": 101, "contained": 102, "escaped": hidden,
                "violations": guard._violations, "boundary": "Production recorder with supplied observations; no WinEvent hook, OS window or rendered journey proof."}


def check_full_access_own_window(scratch: Path) -> dict:
    """Full access on a window the session launched itself: only money and credentials still ask (Paul, 19 Nov)."""
    from .neyvia_cua import CuaService, external_action, owner_control
    identity = "computer-use.approval.full-access-own-window"

    class Launched:
        def __init__(self, pids):
            self.pids = set(pids)

        def contains(self, pid):
            return pid in self.pids

    session = {"_processes": [Launched({4242})]}
    edge = {"pid": 4242, "processName": "msedge.exe"}
    other = {"pid": 5151, "processName": "msedge.exe"}
    _require(external_action("click", {"x": 634, "y": 546}, None, edge), identity,
             "an unmapped coordinate click in a browser still counts as outbound by the general rule")
    _require(CuaService.launched_here(session, edge) and not CuaService.launched_here(session, other), identity,
             "only a window of a process this session launched counts as its own")
    _require(not owner_control("click", {"x": 634, "y": 546}, None), identity,
             "in its own window a full-access click no longer waits for the owner (the 19 Nov Edge click)")
    _require(owner_control("click", {}, {"label": "Pay now", "role": "Button"}), identity, "money still asks")
    _require(owner_control("type_text", {"text": "x"}, {"label": "Password", "role": "Edit"}), identity, "credentials still ask")
    _require(not owner_control("type_text", {"text": "x"}, {"label": "Search", "role": "Edit"}), identity, "ordinary typing goes through")
    return {"ok": True, "identity": identity}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-manual-checks-perception-")) / "manual-checks-perception").resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        if wants("awareness.manual.checks-observe-goal"):
            checked(cases, "awareness.manual", "awareness.manual.checks-observe-goal", check_awareness, _service(base / "awareness"))
        if wants("computer-use.manual.checks-observe-goal"):
            checked(cases, "computer-use.manual", "computer-use.manual.checks-observe-goal", check_computer_use, _service(base / "computer-use"))
        if wants("computer-use.guard.owner-dictation-tagged"):
            checked(cases, "computer-use.owner-tag", "computer-use.guard.owner-dictation-tagged", check_owner_input_tag, base / "owner-tag")
        if wants("computer-use.guard.window-observation-bound"):
            checked(cases, "computer-use.window-observation", "computer-use.guard.window-observation-bound",
                    check_guard_window_observation, base / "window-observation")
        if wants("computer-use.approval.full-access-own-window"):
            checked(cases, "computer-use.full-access-own-window", "computer-use.approval.full-access-own-window",
                    check_full_access_own_window, base / "full-access-own-window")
        if wants("rea.manual.checks-observe-goal"):
            host = _service(base / "rea")
            checked(cases, "rea.manual", "rea.manual.checks-observe-goal", check_rea, host, base / "rea-scratch")
        if wants("rea.security.read-only-observed"):
            checked(cases, "rea.read-only", "rea.security.read-only-observed", check_rea_read_only, _service(base / "rea-ro"), base / "rea-ro-scratch")
        perception = wants("perception.manual.checks-observe-goal")
        if perception or wants("browser.manual.checks-observe-goal") or wants("browser.action.receipt-verified") or wants("agent-view.frames.real-run"):
            host = _service(base / "web")

            def in_the_browser():
                with _obscura(host.root) as (service, url):
                    if wants("agent-view.frames.real-run"):
                        checked(cases, "agent-view.frames", "agent-view.frames.real-run", check_agentview_frames, host, service, url)
                    if wants("browser.manual.checks-observe-goal"):
                        checked(cases, "browser.manual", "browser.manual.checks-observe-goal", check_browser, host, service, url)
                    if wants("browser.action.receipt-verified"):
                        checked(cases, "browser.action", "browser.action.receipt-verified", check_browser_action, host, service, url)
                    if perception:
                        tab = host.call("neyvia.browser.open", {"engine": "obscura", "url": url + "/perception"})["tabId"]
                        checked(cases, "perception.manual", "perception.manual.checks-observe-goal", check_perception, host, tab)
            try:
                in_the_browser()
            except Exception as error:  # noqa: BLE001 - a browser that is not here holds up nothing but its own four checks
                from .self_check import could_not_run
                if not could_not_run(str(error)):
                    raise
                said = {contract for case in cases for contract in case["contracts"]}
                cases.extend({"id": contract, "contracts": [contract], "ok": False, "error": str(error)[:600]} for contract in (
                    "agent-view.frames.real-run", "browser.manual.checks-observe-goal", "browser.action.receipt-verified",
                    "perception.manual.checks-observe-goal") if wants(contract) and contract not in said)
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}
