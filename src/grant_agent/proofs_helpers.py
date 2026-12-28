"""Executable CL contracts for helpers (neyvia_helpers) and outside-session rows (harness_mod_sessions): a helper starts
inside Neyvia or as the CLI the person asked for, links under the chat that started it, its card moves through honest
states, and Neyvia's own and Codex's internal calls never become sidebar chats (plans/logs/delegation-findings.md)."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
PARENT = "external:claude-code:proof-device:parent-chat"


def require(condition, reason):
    if not condition:
        raise ValueError("helpers: " + reason)


def _backend(root):
    from .neyvia_conversations import NeyviaConversationStore
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(root=root, username="proof", conversation_store=NeyviaConversationStore(root))


def _row(backend, cid):
    try:
        return backend.conversation_store.get_conversation(cid, include_semantic=False)
    except KeyError:
        return None


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(Path(path).parent))
    return module


@contextlib.contextmanager
def _env(**values):
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update({key: value for key, value in values.items() if value is not None})
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def no_stray_rows(root):
    """mods.session.no-stray-rows: context, inbox and tool calls never make a chat; Codex's own unsaved or memory
    threads are skipped by the hook; the pack MCP joins the hook's chat instead of making its own; one report, one row."""
    from .harness_mod_sessions import request
    root = Path(root)
    backend = _backend(root / "store")
    body = {"harness": "codex", "session": "plain-thread", "cwd": str(root)}
    for operation in ("context", "inbox"):
        answer = request(backend, {**body, "operation": operation, "query": "hello"}, user="proof")
        require(not answer["linked"] and _row(backend, answer["conversationId"]) is None,
                f"a {operation} call made a sidebar chat")
    hook = _load("neyvia_proof_codex_hook", REPO / "plugins/neyvia-core/mcp/codex_hook.py")
    home = root / "codex-home"
    (home / "memories").mkdir(parents=True, exist_ok=True)
    transcript = root / "rollout.jsonl"
    transcript.write_text(json.dumps({"type": "session_meta", "payload": {"originator": "Codex Desktop", "source": "vscode"}}) + "\n", encoding="utf-8")
    with _env(CODEX_HOME=str(home)):
        require(hook.internal({"transcript_path": None, "cwd": str(root)}), "an unsaved Codex thread (thread/sample) was not skipped")
        require(hook.internal({"transcript_path": str(transcript), "cwd": str(home / "memories")}), "Codex memory consolidation was not skipped")
        require(not hook.internal({"transcript_path": str(transcript), "cwd": str(root)}), "a real Codex thread was skipped")
    origin = hook.origin({"transcript_path": str(transcript)})
    require(origin.get("originator") == "Codex Desktop", "the hook did not read what started the thread")
    pack = _load("neyvia_proof_pack_server", REPO / "plugins/neyvia-core/mcp/pack_server.py")
    pack.PACK, pack.HARNESS = root / "pack", "codex"
    pack.codex_process = lambda: 4242
    pack.remember("codex-hookchosen", str(root), {"parentChat": PARENT})
    here = os.getcwd()
    try:
        os.chdir(root)
        with _env(NEYVIA_PACK_SESSION=None):
            joined = pack.session()
    finally:
        os.chdir(here)
    require(joined == "codex-hookchosen", f"the pack MCP made its own chat ({joined}) instead of the hook's")
    # 11 Dec: in a chat Neyvia itself started (NEYVIA_RUN_ID set), pack calls answer locally and never open an outside chat.
    class _NoBackend:
        def request(self, *args, **kwargs):
            raise AssertionError("a Neyvia-run chat's pack call reached Neyvia")
    with _env(NEYVIA_RUN_ID="run-proof"):
        local = pack.Server.call(type("S", (), {"backend": _NoBackend()})(), "pack_context", {"query": "Plan lunch"})
    require(not local.get("isError") and "automatic here" in json.dumps(local), "a Neyvia-run chat's pack_context did not answer locally")
    first = request(backend, {**body, "operation": "report", "state": "idle", "answer": "Renamed the build step", **origin}, user="proof")
    again = request(backend, {**body, "operation": "report", "state": "idle", "answer": "Second report"}, user="proof")
    row = _row(backend, first["conversationId"])
    require(row is not None and first["conversationId"] == again["conversationId"], "a report did not land in one chat")
    require(row["title"] == "Codex app · Renamed the build step", f"an outside chat is not named by what it is: {row['title']}")
    count = sum(1 for item in backend.conversation_store.list_conversations(limit=50) if str(item.get("conversationId") or item.get("id") or "").startswith("mod_"))
    require(count == 1, f"{count} outside rows exist after one reported session")
    return {"contextRows": 0, "inboxRows": 0, "internalSkipped": True, "packJoinsHook": True, "title": row["title"], "rows": count}


def helper_links_parent(root):
    """helpers.link.parent: a CLI started under a Neyvia chat (inherited NEYVIA_PARENT_* or a helper id) shows linked
    under that chat, named as the CLI helper it is, from its first prompt; its own prompt never returns as an owner
    message; a Codex sub-agent links under its parent thread's chat."""
    from .harness_mod_sessions import request, linked_session_id, _cid
    root = Path(root)
    backend = _backend(root / "store")
    body = {"harness": "codex", "session": "cli-thread", "cwd": str(root), "parentChat": PARENT, "source": "exec"}
    started = request(backend, {**body, "operation": "context", "query": "Count the Python files and report the number"}, user="proof")
    row = _row(backend, started["conversationId"])
    require(row is not None, "a CLI started under a chat was not shown")
    require(row["metadata"].get("parentSessionId") == PARENT, "the CLI chat is not linked to the chat that started it")
    require(row["title"].startswith("Codex CLI helper · Count the Python files"), f"the CLI chat is not named as a CLI helper: {row['title']}")
    inbox = request(backend, {**body, "operation": "inbox"}, user="proof")
    require(not inbox["messages"], "the CLI's own prompt came back to it as an owner message")
    helper = request(backend, {"harness": "codex", "session": "helper-hlp-000000000001", "cwd": str(root), "operation": "report",
                               "state": "working", "answer": "Lint the docs", "helperId": "hlp-000000000001", "parentChat": PARENT}, user="proof")
    hrow = _row(backend, helper["conversationId"])
    require(hrow["metadata"].get("helperId") == "hlp-000000000001" and hrow["metadata"].get("parentSessionId") == PARENT,
            "a started helper's chat lost its helper id or parent")
    request(backend, {"harness": "codex", "session": "codex-parentthread", "cwd": str(root), "operation": "report", "state": "idle",
                      "answer": "Parent thread"}, user="proof")
    sub = request(backend, {"harness": "codex", "session": "codex-subthread", "cwd": str(root), "operation": "report", "state": "idle",
                            "answer": "Checked one file", "source": "subagent", "codexParent": "codex-parentthread"}, user="proof")
    srow = _row(backend, sub["conversationId"])
    require(srow["metadata"].get("parentSessionId") == linked_session_id(_cid("proof", "codex", "codex-parentthread")),
            "a Codex sub-agent is not linked under its parent thread")
    require(srow["title"].startswith("Codex sub-agent · "), f"a Codex sub-agent is not named as one: {srow['title']}")
    return {"cliLinked": True, "cliTitle": row["title"], "promptNotEchoed": True, "helperId": True, "subAgentLinked": True}


class _Broker:
    """Records what a helper start asks the broker for; never launches a model."""

    def __init__(self, root, level="workspace", runs=None):
        self.root, self.calls, self.level = Path(root), [], level
        self.store = SimpleNamespace(latest_many=lambda keys: {key: (runs or {}).get(key) or ({"permissionMode": level} if key == PARENT else {}) for key in keys},
                                     run_binding=lambda run_id: None)

    def access_now(self, run):
        return (run or {}).get("permissionMode")

    def _marked(self, run):
        return run

    def find_summary(self, session_id, refresh=False):
        return SimpleNamespace(cwd=str(self.root)) if session_id == PARENT else None

    def new(self, app, cwd, message, request_id, options, quiet=False, sender=None, creation=None):
        self.calls.append({"app": app, "cwd": cwd, "message": message, "options": options, "quiet": quiet, "sender": sender, "creation": creation})
        return {"runId": "run-proof-1", "sessionId": "external:codex:proof-device:child-thread", "state": "running"}

    def get_run(self, run_id):
        return {"runId": run_id, "sessionId": "external:codex:proof-device:child-thread", "state": "running"}

    def _adapter(self, app):
        raise KeyError(app)


def _service(root, approvals):
    from .ui_command_bus import UICommandBus
    UICommandBus(Path(root)).put("settings", {"otherCompanyModels": True})  # these chats with Claude hand work to Codex
    def require_approval(key, description, details=None):
        approvals.append(key)
        return {"ok": False, "requiresApproval": True, "key": key}
    return SimpleNamespace(bus=SimpleNamespace(root=Path(root)), backend=SimpleNamespace(root=Path(root), username="proof"),
                           require_approval=require_approval, safe_path=lambda value: Path(value).resolve())


def helper_starts_inside(root):
    """helpers.start.inside: helper.start makes a Neyvia chat linked to the calling chat by default, at most at that
    chat's own permission (more asks the owner), refuses the CLI route for anything but Codex, and is the one tool every
    agent is told about; an agent's own codex exec, or a helper call, is marked as the hand-off it is."""
    from . import neyvia_helpers as helpers
    from .connected_sessions import broker as broker_module
    from .connected_sessions.claude_items import tool_data, apply_tool_result
    from .chat_work import CALLER_CHAT
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fake, approvals = _Broker(root), []
    service = _service(root, approvals)
    original = broker_module.broker_for
    broker_module.broker_for = lambda *args, **kwargs: fake
    token = CALLER_CHAT.set(PARENT)
    try:
        started = helpers.start(service, {"brief": "Count the Python files under src and report the number", "model": "gpt-6.1-sol", "effort": "low",
                                          "permissionMode": "read-only"})
        refused = helpers.start(service, {"brief": "Rewrite everything", "permissionMode": "full-access"})
        try:
            helpers.start(service, {"brief": "x", "agent": "claude-code", "where": "cli"})
        except ValueError:
            cli_refused = True
        else:
            cli_refused = False
        replay = helpers.start(service, {"brief": "Count the Python files under src and report the number", "model": "gpt-6.1-sol", "effort": "low",
                                         "permissionMode": "read-only", "requestId": started["helperId"]})
        # The answer to a start was lost and the agent sends it again: no id of its own (the pack mints one per call).
        again = {"brief": "Count the Python files under src and report the number", "model": "gpt-6.1-sol", "effort": "low",
                 "permissionMode": "read-only"}
        twice = helpers.start(service, {**again, "requestId": "hlp-" + "a" * 32})
        listed = helpers.call(service, "helper.list", {"requestId": "hlp-" + "a" * 32})
        first_calls = len(fake.calls)
        second = helpers.start(service, {**again, "again": True})
        own = helpers.start(service, {**again, "requestId": "count-again"})
        helpers.save(root, {**helpers._find(root, second["helperId"]), "status": "failed"})
        helpers.save(root, {**helpers._find(root, own["helperId"]), "status": "stopped"})
        helpers.save(root, {**helpers._find(root, started["helperId"]), "startedAt": "2026-01-01T00:00:00Z"})
        after = helpers.start(service, again)
        started_again = len(fake.calls) - first_calls
        fake.calls = fake.calls[:first_calls]
        level = fake.store.latest_many
        fake.store.latest_many = lambda parents: {}  # an outside chat: no run, so no level
        before = len(fake.calls)
        outside = helpers.start(service, {"brief": "Fix the failing import in app.py", "requestId": "outside-1"})
        unstarted = len(fake.calls) == before
        reader = helpers.start(service, {"brief": "Fix the failing import in app.py", "permissionMode": "read-only", "requestId": "outside-1"})
        fake.store.latest_many = level
    finally:
        CALLER_CHAT.reset(token)
        broker_module.broker_for = original
    require(twice.get("replayed") and twice["helperId"] == started["helperId"] and "no second one was started" in twice["message"] and first_calls == 1,
            f"a start repeated because its answer was lost made a second helper: {twice}")
    require(started["helperId"] in json.dumps(listed), "the id of the repeated start does not find the helper that runs")
    require(started_again == 3 and len({started["helperId"], second["helperId"], own["helperId"], after["helperId"]}) == 4,
            "again=true, a requestId of its own, or an old, failed or stopped one did not start a new helper")
    require(outside["ok"] is False and unstarted and outside["permission"]["level"] == "read-only" and "no level recorded" in outside["permission"]["from"]
            and outside["example"]["arguments"]["permissionMode"] == "workspace" and "Nothing was started" in outside["error"],
            f"a read-only helper told to change files started without saying its level: {outside}")
    require(reader.get("ok") and reader["permission"]["from"] == "the permissionMode you sent" and started["permission"]["level"],
            "helper.start does not say the permission level it uses")
    fake.calls = [call for call in fake.calls if call["options"].get("model")]
    require(started.get("ok") and started.get("where") == "neyvia" and started.get("childId") == "external:codex:proof-device:child-thread",
            f"the default helper is not a Neyvia chat: {started}")
    call = fake.calls[0]
    require(call["options"].get("parentSessionId") == PARENT and call["quiet"] and call["sender"].author == "agent" and call["sender"].identity == PARENT
            and call["creation"]["derived"] is False and call["options"].get("model") == "gpt-6.1-sol",
            "the helper chat is not linked under the chat that started it")
    require(call["cwd"] == str(root), "the helper did not start in its parent's folder")
    require(refused.get("requiresApproval") and approvals and len(fake.calls) == 1, "a helper got more permission than its parent without asking")
    require(cli_refused, "the CLI route accepted an agent that is not the Codex CLI")
    require(replay.get("replayed") and len(fake.calls) == 1, "the same request started a second helper")
    from .claude_code_host import CORE, _static_section
    section = _static_section()
    require("agents" in CORE and 'agents(do="start"' in section and "never start codex exec" in section, "Claude Code chats are not told how to start a helper")
    item = tool_data("mcp__plugin_neyvia_neyvia__agents", {"do": "start", "brief": "Count the Python files", "agent": "codex"})
    apply_tool_result(item, text=json.dumps({"ok": True, **{key: started[key] for key in ("helperId", "childId", "status")}}), is_error=False)
    require((item.get("agent") or {}).get("helper") and item["agent"].get("helperId") == started["helperId"]
            and item["agent"].get("sessionId") == started["childId"], "a helper call is not marked as a hand-off with its child")
    shell = tool_data("Bash", {"command": 'codex exec "fix the build"'})
    require((shell.get("agent") or {}).get("selfStarted"), "an agent's own codex exec is not marked as a hand-off")
    require(not tool_data("Bash", {"command": "codex login status"}).get("agent"), "a plain codex command was taken for a hand-off")
    fast = _fast_admission(root / "fast")
    return {"route": "neyvia", "linked": True, "permissionCapped": True, "cliOnlyCodex": True, "replayed": True, "taught": True, "tagged": True,
            **fast}


class _QueuedBroker(_Broker):
    """A broker whose Codex has no room yet: the run is admitted and queued under its requestId (7 Dec live shape)."""

    def __init__(self, root):
        super().__init__(root)
        self.runs, self.stopped = {}, []
        self.store.run_binding = lambda run_id: self.runs.get(run_id)

    def new(self, app, cwd, message, request_id, options, quiet=False, sender=None, creation=None):
        self.calls.append({"app": app, "options": options})
        self.runs[request_id] = {"runId": request_id, "app": app, "state": "queued", "parentSessionId": options["parentSessionId"],
                                 "sessionId": None, "pendingSessionId": "external:codex:proof-device:pending%3A" + request_id}
        return {"runId": request_id, "sessionId": self.runs[request_id]["pendingSessionId"], "state": "queued"}

    def get_run(self, run_id):
        return self.runs[run_id]

    def stop(self, run_id, pause=False):
        self.stopped.append(run_id)
        self.runs[run_id] = {**self.runs[run_id], "state": "cancelled", "error": "Stopped"}
        return self.runs[run_id]

    def read(self, session_id, **kwargs):
        return {"items": []}


def _wait_aliases(service, listed):
    from . import neyvia_helpers as helpers
    fields = next(row[2] for row in helpers.DEFINITIONS if row[0] == "helper.wait")
    for alias in ("helperId", "id", "requestId"):
        require(alias in fields, f"helper.wait does not advertise {alias}")
        key = listed["requestId" if alias == "requestId" else "helperId"]
        row = helpers.call(service, "helper.wait", {alias: key, "seconds": 0})
        require(row["helperId"] == listed["helperId"] and row["status"] == listed["status"],
                f"helper.wait({alias}) lost the listed helper")


def _helper_admission_backoff(root):
    import time
    from unittest.mock import patch
    from . import neyvia_helpers as helpers
    from .chat_work import CALLER_CHAT
    from .connected_sessions.codex_rpc import CodexError
    from .connected_sessions.registry import as_connected
    from .ui_command_bus import state_root
    service = _service(root, [])
    broker = _QueuedBroker(root)
    admit = broker.new
    times = []
    def cold(*args, **kwargs):
        times.append(time.monotonic())
        if len(times) == 1 or args[3] == "broken":
            raise as_connected(CodexError("app_server_backoff", "Codex can't start. Missing package.",
                                          data={"retryAfterSeconds": .12}), "start_failed")
        return admit(*args, **kwargs)
    token = CALLER_CHAT.set(PARENT)
    try:
        with _env(NEYVIA_UI_STATE_ROOT=str(root)), patch("grant_agent.connected_sessions.broker.broker_for", return_value=broker), patch.object(broker, "new", cold):
            require(state_root(root) == root.resolve(), "helper fixture needs its own UI database")
            recovered = helpers.start(service, {"brief": "Check the folder", "permissionMode": "read-only", "requestId": "warm"})
            failed = helpers.start(service, {"brief": "Check the folder", "permissionMode": "read-only", "requestId": "broken"})
            listed = helpers.listing(service, {"requestId": "warm"})["helper"]
            require(listed["status"] == "queued", f"helper was not queued: {listed}")
            _wait_aliases(service, listed)
        require(recovered["status"] == "queued" and failed["ok"] is False and "Missing package" in failed["error"],
                "helper.start did not preserve the provider's final admission outcome")
        require(len(times) == 4 and len(broker.runs) == 1 and min(times[1]-times[0], times[3]-times[2]) >= .115,
                "helper admission failed to wait once and reuse the original request")
    finally:
        CALLER_CHAT.reset(token)


def _fast_admission(root):
    """The 7 Dec failure: a pack chat's helper.start ran a G/do/done program whose done() walked the whole service root
    (2-4 min), so admitted starts came back as "not reachable" and were retried into duplicate helpers. Now the start
    answers at once with its requestId and true state, a repeat never starts a second helper, the returned helper id,
    requestId and run id all resolve in list/wait/stop, a queued helper is listed and stoppable, and the client names
    a timeout as a call that may still be running, never as "not reachable"."""
    import threading
    import time
    from . import neyvia_helpers as helpers
    from .connected_sessions import broker as broker_module
    from .chat_work import CALLER_CHAT
    root.mkdir(parents=True, exist_ok=True)
    _helper_admission_backoff(root / "backoff")
    fake, approvals = _QueuedBroker(root), []
    service = _service(root, approvals)
    gateway_calls = []

    def call_native(name, args, action_id=""):
        gateway_calls.append((name, action_id))
        try:
            return {"ok": True, "tool": name, "result": helpers.call(service, name.removeprefix("neyvia."), args)}
        except ValueError as exc:
            return {"ok": False, "tool": name, "error": str(exc)}
    gateway = SimpleNamespace(call_native=call_native, native=SimpleNamespace(receipt_root=root))
    original = broker_module.broker_for
    broker_module.broker_for = lambda *args, **kwargs: fake
    token = CALLER_CHAT.set(PARENT)
    try:
        began = time.monotonic()
        first = helpers.pack_call(gateway, "neyvia.helper.start", {"brief": "Dress the arena", "requestId": "proof-arena-1"})
        seconds = time.monotonic() - began
        again = helpers.pack_call(gateway, "neyvia.helper.start", {"brief": "Dress the arena", "requestId": "proof-arena-1"})
        keys = {"helper id": first.get("helperId"), "requestId": "proof-arena-1", "run id": fake.runs["proof-arena-1"]["runId"]}
        found = {label: helpers.call(service, "helper.list", {"requestId": key}) for label, key in keys.items()}
        # This chat may already have helpers from an earlier step here; the one just started is the one looked at.
        listed = [row for row in helpers.call(service, "helper.list", {})["helpers"] if row.get("requestId") == "proof-arena-1"]
        _wait_aliases(service, listed[0])
        waited = helpers.call(service, "helper.wait", {"id": first.get("helperId"), "seconds": 0})
        stopped = helpers.pack_call(gateway, "neyvia.helper.stop", {"requestId": first.get("helperId")})
        twice = helpers.call(service, "helper.stop", {"id": "proof-arena-1"})
        try:
            helpers.call(service, "helper.stop", {"id": "hlp-not-this-chats"})
        except ValueError:
            foreign_refused = True
        else:
            foreign_refused = False
    finally:
        CALLER_CHAT.reset(token)
        broker_module.broker_for = original
    require(seconds < 5 and first.get("ok") and first.get("state") == "queued" and first.get("admitted") is True
            and first.get("requestId") == "proof-arena-1" and "helper.stop" in str(first.get("next")),
            f"helper.start did not answer at once with its requestId and queued state: {first}")
    require(not any(name == "neyvia.cl" for name, _ in gateway_calls), "the pack start still runs a CL done() program")
    require(again.get("helperId") == first["helperId"] and len(fake.calls) == 1, "a repeated requestId started a second helper")
    require(all(row.get("admitted") and (row.get("helper") or {}).get("helperId") == first["helperId"] for row in found.values()),
            f"an id helper.start returned does not resolve in helper.list: {found}")
    require([row["status"] for row in listed] == ["queued"] and listed[0].get("requestId") == "proof-arena-1",
            f"a queued helper is not listed as queued: {listed}")
    require(waited.get("done") is False and waited.get("status") == "queued" and "helper.stop" in waited.get("next", ""),
            f"helper.wait on a queued helper is not a pending answer: {waited}")
    require(stopped.get("stopped") and stopped.get("status") == "stopped" and fake.stopped == ["proof-arena-1"],
            f"helper.stop did not stop the queued run by its helper id: {stopped}")
    require(twice.get("stopped") is False and twice.get("already") == "stopped" and foreign_refused,
            "helper.stop repeated, or on an unknown id, did not answer truthfully")
    mcp = _load("neyvia_proof_mcp_core", REPO / "plugins/neyvia-core/mcp/neyvia_mcp.py")
    sent = []

    class _Backend:
        def request(self, path, body=None, timeout=90, headers=None):
            sent.append((body, timeout))
            raise TimeoutError("timed out")
    server = mcp.Server(_Backend())
    server.names, server.catalog = {"helper_start": "neyvia.helper.start"}, {"neyvia.helper.start": {"name": "neyvia.helper.start"}}
    cut = server.call("neyvia.helper.start", {"brief": "Dress the arena"})  # the command bridge's neyvia.<name>
    text = cut["content"][0]["text"]
    rid = sent[0][0]["args"]["requestId"]
    require(rid.startswith("hlp-") and sent[0][1] >= 120 and rid in text and "may still be running" in text and "not reachable" not in text,
            f"a cut-off helper.start reads as unreachable or loses its requestId: {text}")
    require(mcp.unanswered("neyvia.agents.state", {}, ConnectionRefusedError("refused")).startswith("Neyvia is not reachable"),
            "a refused connection is no longer reported as unreachable")
    require(mcp.long_call("neyvia.helper.wait", {"seconds": 300}) == 360 and mcp.long_call("neyvia.helper.wait", {}) == 300,
            "helper.wait's client timeout is shorter than its own wait")
    release, answered = threading.Event(), []
    def handle(message):
        if message["method"] == "tools/call":
            release.wait(5)  # a slow tool call
        return {"id": message["id"]}
    stub = SimpleNamespace(handle=handle)
    saved_output, mcp.output = mcp.output, answered.append
    try:
        slow = mcp.dispatch(stub, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}})
        quick = mcp.dispatch(stub, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        release.set()
        for _ in range(50):
            if answered:
                break
            time.sleep(0.05)
    finally:
        mcp.output = saved_output
    require(slow is None and quick == {"id": 2} and answered == [{"id": 1}], "one slow tool call still holds the chat's other calls")
    from .cl.protocol import Protocol
    limits = SimpleNamespace(gateway=SimpleNamespace(native=SimpleNamespace(_specs={"neyvia.agents.limits": SimpleNamespace(mutability_class="none")})), contracts={})
    require(not Protocol._mutating(limits, "neyvia.agents.limits", {}) and Protocol._mutating(limits, "neyvia.agents.limits", {"refresh": True}),
            "a plain agents.limits read needs a CL goal, or a refresh no longer does")
    from . import tool_feelings
    saved = tool_feelings.enabled, tool_feelings.active
    tool_feelings.enabled = lambda: True
    tool_feelings.active = lambda root: {"neyvia.helper.start": {"authored": "Old text", "after": "Felt sentence"}}
    try:
        stale = tool_feelings.overlay(root, [{"name": "neyvia.helper.start", "description": "New text"}])[0]["description"]
        fresh = tool_feelings.overlay(root, [{"name": "neyvia.helper.start", "description": "Old text"}])[0]["description"]
    finally:
        tool_feelings.enabled, tool_feelings.active = saved
    require(stale == "New text" and fresh.startswith("Old text ") and fresh.endswith("Felt sentence"),
            "an agents' line hides a tool's own description, or outlives the text it was written next to")
    return {"answersAtOnce": round(seconds, 3), "queuedVisible": True, "idsResolve": sorted(keys), "stoppable": True,
            "timeoutNamed": True, "callsConcurrent": True, "limitsRead": True, "staleRewriteRetired": True}


def helper_stop_reaches_current_turn(root):
    """helpers.stop.current-turn, in the shape of 11 Dec (hlp-cbc29bcc2fc8): the helper's first run was cut off by a
    restart, an update continued it under another run id, and that turn was asking for permission. helper.stop stopped
    the run that had already ended and answered "stopped"; the chat kept asking and the helper came back as waiting."""
    from . import neyvia_helpers as helpers
    from .chat_work import CALLER_CHAT
    from .connected_sessions import broker as broker_module
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    chat, first, now = "external:codex:proof-device:continued", "proof-continued-1", "apply-resume-resume-proof-continued-1"
    fake = _QueuedBroker(root)
    parent_row = fake.store.latest_many
    fake.store.latest_many = lambda keys: {**parent_row(keys), **({chat: fake.runs[now]} if chat in keys and now in fake.runs else {})}
    service = _service(root, [])
    original = broker_module.broker_for
    broker_module.broker_for = lambda *args, **kwargs: fake
    token = CALLER_CHAT.set(PARENT)
    try:
        started = helpers.call(service, "helper.start", {"brief": "Build the engine", "requestId": first})
        helper = started["helperId"]
        fake.runs[first] = {**fake.runs[first], "sessionId": chat, "state": "interrupted", "error": "This turn was cut off before it finished."}
        helpers.call(service, "helper.list", {})
        fake.runs[now] = {"runId": now, "app": "codex", "sessionId": chat, "state": "waiting_approval",
                          "pendingRequest": {"kind": "approval", "title": "Codex requests permission to run a command", "requestId": "ask-1"}}
        by_id = helpers.call(service, "helper.list", {"requestId": first})["helper"]
        stopped = helpers.call(service, "helper.stop", {"id": helper})
        mine = lambda: next(row for row in helpers.call(service, "helper.list", {})["helpers"] if row["helperId"] == helper)
        after = mine()
        # Someone writes to the stopped helper: it works again, with nothing left of the old stop.
        fake.runs[now] = {**fake.runs[now], "state": "running", "error": None, "pendingRequest": None}
        again = mine()
    finally:
        CALLER_CHAT.reset(token)
        broker_module.broker_for = original
    require(by_id["status"] == "waiting_approval", f"helper.list by request id reads the cut-off run, not the turn that continued it: {by_id}")
    require(stopped["stopped"] and stopped["status"] == "stopped" and fake.stopped == [now],
            f"helper.stop did not stop the turn that is asking: it stopped {fake.stopped}")
    require(after["status"] == "stopped" and after["stopReason"].startswith(helpers.STOPPED_BY_PARENT), f"the stopped helper came back: {after}")
    require(again["status"] == "running" and not {"stopReason", "error", "endedAt"} & set(again), f"a helper at work again still reads as stopped: {again}")
    return {"stopped": fake.stopped, "after": after["status"]}


CARD_SCRIPT = """
const model = await import(process.argv[2]);
const view = await import(process.argv[3]);
const rows = JSON.parse(process.argv[4]);
const cards = rows.map(row => view.cardRow(row));
const helperItem = { kind: "tool", id: "t1", at: "2026-11-17T10:00:00Z", data: { category: "mcp", name: "mcp__neyvia__helper_start", status: "ok", input: { brief: "Count files" }, agent: { helper: true, app: "codex", where: "neyvia", helperId: "hlp-000000000001", description: "Count files" } } };
const shellItem = { kind: "tool", id: "t2", at: "2026-11-17T10:00:00Z", data: { category: "command", name: "Bash", status: "ok", output: "Done: 42 files", agent: { helper: true, app: "codex", where: "cli", selfStarted: true, description: "Codex CLI helper" } } };
const running = { ...shellItem, data: { ...shellItem.data, status: "running", output: "" } };
console.log(JSON.stringify({
  cards: cards.map(card => ({ status: card.status, summarised: card.summarised, result: card.result, terminalId: card.terminalId, helperId: card.helperId, word: model.statusOf(card.status).word, live: model.isLive(card) })),
  spawn: [model.isSubAgentSpawn(helperItem), model.isSubAgentSpawn(shellItem)],
  self: [model.subAgentRow(shellItem, { parentApp: "claude-code" }), model.subAgentRow(running, { parentApp: "claude-code" })].map(row => ({ status: row.status, result: row.result, harness: row.harness })),
}));
"""


def _keyframes(css, name):
    start = css.index("@keyframes " + name)
    depth, index = 0, css.index("{", start)
    for position in range(index, len(css)):
        depth += {"{": 1, "}": -1}.get(css[position], 0)
        if depth == 0:
            return css[index:position + 1]
    return ""


def _helper_rows(root):
    from . import neyvia_helpers as helpers
    runs = {"external:codex:proof-device:done": {"state": "completed", "finishedAt": "2026-11-17T10:02:00Z"},
            "external:codex:proof-device:failed": {"state": "failed", "error": "The build broke"},
            "external:codex:proof-device:working": {"state": "running"}}
    fake = _Broker(root, runs=runs)
    fake.read = lambda session_id, **kwargs: {"items": [{"kind": "assistant", "data": {"text": "Counted 42 Python files under src."}}]}
    for index, (session, where) in enumerate((("working", "neyvia"), ("done", "neyvia"), ("failed", "neyvia"), ("", "cli")), 1):
        extra = ({"sessionId": "external:codex:proof-device:" + session, "runId": "run-" + session} if session else
                 {"terminalId": "abc123def456", "sessionId": "external:neyvia:proof-device:mod_x"})
        helpers.save(root, {"id": f"hlp-00000000000{index}", "requestId": f"r{index}", "mainChatId": PARENT, "app": "codex", "where": where,
                            "title": f"Helper {index}", "brief": "Count files", "permissionMode": "workspace", "folder": str(root),
                            "startedAt": "2026-11-17T10:00:00Z", "status": "running", **extra})
    rows = helpers.roster(fake, PARENT)
    by_title = {row["title"]: row for row in rows}
    require([by_title[f"Helper {n}"]["status"] for n in (1, 2, 3, 4)] == ["running", "done", "error", "running"],
            f"helper states read wrong: {[r['status'] for r in rows]}")
    require(by_title["Helper 2"]["result"] == "Counted 42 Python files under src.", "a finished helper's final reply is not its result")
    require(by_title["Helper 3"]["result"] == "The build broke", "a failed helper does not say what went wrong")
    require(by_title["Helper 4"]["terminalId"] == "abc123def456" and by_title["Helper 4"]["harness"] == "Codex CLI",
            "a CLI helper does not offer its terminal")
    return [by_title[f"Helper {n}"] for n in (1, 2, 3, 4)]


def _card_model(root, rows):
    node = shutil.which("node")
    require(bool(node), "node is missing")
    script = root / "card-states.mjs"
    script.write_text(CARD_SCRIPT, encoding="utf-8")
    web = REPO / "web/src/neyvia/next"
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    run = subprocess.run([node, str(script), (web / "nxSubAgentModel.js").as_uri(), (web / "nxRunViewModel.js").as_uri(), json.dumps(rows)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **hidden_windows_subprocess_kwargs())
    lines = [line for line in (run.stdout or "").splitlines() if line.startswith("{")]
    require(bool(lines), "the card model did not load: " + (run.stderr or "")[-400:])
    return json.loads(lines[-1])


def helper_card_states(root):
    """helpers.card.states: a helper's card is Working (calm sweep and breathing ring) while it runs, then settles once
    into Done or Failed with its result in the same line slot, one click from the whole of it; a CLI helper offers its
    terminal; motion is transform/opacity only and stands still under reduced motion."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    rows = _helper_rows(root)
    seen = _card_model(root, rows)
    words = [card["word"] for card in seen["cards"]]
    require(words == ["Working", "Done", "Failed", "Working"], f"card words read wrong: {words}")
    require(all(card["summarised"] is False for card in seen["cards"]), "a helper card does not read its own newest step")
    require(seen["cards"][1]["result"] and seen["cards"][3]["terminalId"] == "abc123def456", "a card lost its result or terminal")
    require(seen["spawn"] == [True, True], "a helper call or an agent's own codex exec does not draw a card")
    require(seen["self"][0] == {"status": "ok", "result": "Done: 42 files", "harness": "Codex CLI"} and seen["self"][1]["status"] == "running",
            f"a self-started CLI card does not follow its shell step: {seen['self']}")
    web = REPO / "web/src/neyvia/next"
    jsx = (web / "NxSubAgents.jsx").read_text(encoding="utf-8")
    require("Open result" in jsx and "Watch its terminal" in jsx and "is-settling" in jsx and "nx-subagent-result" in jsx,
            "the card has no result line, terminal link or settle state")
    css = (web / "nxSubAgents.css").read_text(encoding="utf-8")
    for name in ("nx-subagent-breathe", "nx-subagent-settle", "nx-subagent-done", "nx-subagent-in", "nx-subagent-sweep"):
        frames = _keyframes(css, name)
        props = {part.split(":")[0].strip() for block in frames.split("{")[2:] for part in block.split("}")[0].split(";") if ":" in part}
        require(frames and props <= {"opacity", "transform"}, f"{name} animates {sorted(props - {'opacity', 'transform'})}, not only transform/opacity")
    motion = css.split("@media (prefers-reduced-motion: no-preference)", 1)[-1].split("@media (prefers-reduced-motion: reduce)", 1)[0]
    require("nx-subagent-breathe" in motion and "nx-subagent-settle" in motion, "card motion is not limited to people who allow motion")
    return {"states": words, "result": True, "terminal": True, "selfStarted": True, "compositorOnly": True, "reducedMotion": True}


CONTRACTS = ["helpers.start.inside", "helpers.link.parent", "helpers.card.states", "mods.session.no-stray-rows", "helpers.stop.current-turn"]


def observations(root):
    root = Path(root)
    return [helper_starts_inside(root / "start"), helper_links_parent(root / "link"), helper_card_states(root / "card"), no_stray_rows(root / "stray"),
            helper_stop_reaches_current_turn(root / "stop")]
