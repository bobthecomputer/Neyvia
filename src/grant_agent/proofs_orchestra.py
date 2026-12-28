"""Orchestration in the chat: a sub-agent's own thread, writing to it, and starting a proposed plan's chosen steps.

Scratch-only: a scratch Claude Code transcript with one sub-agent file, a scratch mission store, and an in-process
broker stand-in that records what would be delivered. Nothing reaches a provider, the PC's chats or the mod inbox
of a real session.

The two-model exchange (orchestra.manual.two-model-exchange) uses no stand-in: the orchestra manual's procedures run
through the manual runner and native tools against the production ConnectedBroker, whose sessions' turns are child
processes (ExchangeTransport). ExchangeTransport also serves other proofs that need a real broker turn with a reply.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

CONTRACTS = ("orchestra.subagent-thread", "orchestra.subagent-message", "orchestra.start-chosen-steps", "orchestra.manual.two-model-exchange",
             "orchestra.message.settles")


def _require(condition, identity, evidence):
    if not condition:
        raise AssertionError(f"{identity}: {evidence}")


# ---------------------------------------------------------------- a real exchange through the real broker

# The fixture "model": one child process per turn. It reads the turn's messages as JSON lines on stdin and answers each
# from what it received: a folder's .fixture-reply.txt when present (a verifier's prepared report), else
# "<app> heard: <message>". A message containing [hold] keeps the turn open for steered messages until one says [done].
_MODEL = r"""
import json, os, pathlib, sys
app = os.environ["EXCHANGE_FIXTURE_APP"]  # not argv: the proof guard reads a bare "codex" argument as the real provider
canned = pathlib.Path(".fixture-reply.txt")
held = False
for line in sys.stdin:
    text = json.loads(line)
    held = held or "[hold]" in text
    reply = canned.read_text(encoding="utf-8") if canned.is_file() else app + " heard: " + text.replace("[hold]", "").replace("[done]", "").strip()
    print(json.dumps(reply), flush=True)
    if not held or "[done]" in text:
        break
"""


class ExchangeTransport:
    """A connected-session adapter whose turns are real child processes (``_MODEL``), driven by the production
    ConnectedBroker: new/send start a turn, steer writes into the running turn's process, read pages what it said."""

    def __init__(self, root, app, *, steer=True):
        import uuid as _uuid
        self.root, self.app, self.sessions, self.items, self.live, self.calls = Path(root), app, {}, {}, {}, []
        self.key = _uuid.uuid4().hex[:6]
        if not steer:
            self.steer = None  # the broker reads a missing steer hook as "this app cannot take a message mid-turn"

    def available(self): return True, None
    def options(self, *args): return {}
    def live_status(self): return {}
    def answer(self, *args): return None
    def list_sessions(self, **kwargs): return list(self.sessions.values())

    def interrupt(self, run_id):
        live = self.live.get(run_id)
        if live:
            live["process"].kill()

    def _add(self, identity, kind, text, emit):
        from .connected_sessions.runs import iso
        rows = self.items.setdefault(identity, [])
        item = {"id": f"{kind}-{len(rows) + 1}", "seq": len(rows) + 1, "kind": kind, "at": iso(time.time()), "data": {"text": text}}
        rows.append(item)
        emit({"type": "item.added", "sessionId": identity, "item": item})

    def read(self, identity, *, cursor=None, before_seq=None, limit=200):
        from .connected_sessions.model import ContextUsage, Item, ItemsPage
        rows = [row for row in self.items.get(identity, []) if before_seq is None or row["seq"] < before_seq][-int(limit or 200):]
        return ItemsPage(self.sessions[identity], [Item(**row) for row in rows], ContextUsage())

    def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
        import subprocess
        from .connected_sessions.model import Capabilities, SessionSummary
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        identity = session_id or make_session_id(self.app, _host()["deviceId"], f"{self.app}-{self.key}-{len(self.sessions) + 1}")
        self.calls.append((identity, message, run_id))
        self.sessions[identity] = SessionSummary(id=identity, app=self.app, title="Exchange fixture " + self.app, cwd=cwd,
                                                 capabilities=Capabilities(continue_session=True, stop=True, steer=self.steer is not None))
        process = subprocess.Popen([sys.executable, "-I", "-c", _MODEL], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   env={**os.environ, "EXCHANGE_FIXTURE_APP": self.app}, text=True, encoding="utf-8",
                                   **hidden_windows_subprocess_kwargs())
        self.live[run_id] = {"process": process, "session": identity, "emit": emit}
        try:
            self._add(identity, "user", message, emit)
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
            for line in process.stdout:
                self._add(identity, "assistant", json.loads(line), emit)
            if process.wait(30):
                raise RuntimeError("The fixture model process failed")
        finally:
            self.live.pop(run_id, None)
        return identity

    def steer(self, run_id, message):  # noqa: F811 - replaced by None on a transport that cannot take messages mid-turn
        live = self.live[run_id]
        self._add(live["session"], "user", message, live["emit"])
        live["process"].stdin.write(json.dumps(message) + "\n")
        live["process"].stdin.flush()


def exchange_broker(root, apps=("claude-code", "codex"), steer=("claude-code", "codex")):
    """The production ConnectedBroker over one ExchangeTransport per app (no default adapters, nothing on the PC)."""
    from .connected_sessions.broker import ConnectedBroker
    transports = {app: ExchangeTransport(root, app, steer=app in steer) for app in apps}
    return ConnectedBroker(Path(root), adapters=transports, load_defaults=False, autostart=False), transports


def wait_idle(broker, session_id, seconds=30.0):
    deadline = time.monotonic() + seconds
    while True:
        run = broker.latest_run(session_id)
        if run and run["state"] not in {"queued", "running", "waiting_approval", "waiting_input"}:
            return run
        if time.monotonic() > deadline:
            raise TimeoutError("The fixture turn did not finish: " + session_id)
        time.sleep(0.02)


class _Broker:
    """The broker surface the orchestra paths use; it records deliveries instead of making them."""

    def __init__(self, adapter, runs):
        self.adapter, self.runs, self.steered, self.sent = adapter, runs, [], []

    def _host_check(self, session_id):
        app = str(session_id).split(":")[1] if str(session_id).startswith("external:") else "claude-code"
        return app, "scratch"

    def _adapter(self, app):
        return self.adapter

    def latest_run(self, session_id):
        return self.runs.get(session_id)

    def get_run(self, run_id):
        return next((dict(run) for run in self.runs.values() if run and run.get("runId") == run_id), {"runId": run_id, "state": "completed"})

    def steer(self, run_id, text, attachments=None, sender=None):  # the real call names its sender (28 Oct)
        self.steered.append((run_id, text))
        return {"runId": run_id, "steered": True, "lastSteer": {"delivery": "accepted"}}  # as the real broker acknowledges

    def send(self, session_id, text, request_id, options=None, sender=None):
        self.sent.append((session_id, text))
        return {"runId": "scratch-new-run"}

    def require_summary(self, session_id):  # an idle chat this host can send to
        from types import SimpleNamespace
        return SimpleNamespace(id=session_id, live_owner=None, archived=False, status="idle")

    def read(self, session_id, limit=200, before_seq=None):  # the transcript baseline taken before a send
        return {"items": [], "run": self.runs.get(session_id)}


def _scratch_claude(root: Path):
    from .connected_sessions.claude import ClaudeAdapter
    from .proofs_a_providers import _Transcript
    config = root / "claude"
    project = config / "projects/scratch"
    project.mkdir(parents=True)
    sid = "scratch-orchestra-parent"
    parent = _Transcript(project / (sid + ".jsonl"), sid, str(root))
    parent.write([parent.user("split the work", timestamp="2026-10-13T08:00:00Z"),
                  *parent.assistant([{"type": "tool_use", "id": "lead-agent", "name": "Agent",
                                      "input": {"description": "Map the files", "prompt": "Map the files and report", "subagent_type": "Explore"}}],
                                    timestamp="2026-10-13T08:00:01Z")])
    folder = project / sid / "subagents"
    folder.mkdir(parents=True)
    (folder / "agent-scratch-mapper.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "Map the files", "toolUseId": "lead-agent"}), encoding="utf-8")
    child = _Transcript(folder / "agent-scratch-mapper.jsonl", sid, str(root))
    child.write([child.user("Map the files and report", isSidechain=True, agentId="scratch-mapper", timestamp="2026-10-13T08:00:02Z"),
                 *child.assistant([{"type": "text", "text": "Mapped the two owned files."}], mid="child-1", isSidechain=True, agentId="scratch-mapper", timestamp="2026-10-13T08:00:03Z")])
    peer = Path(__file__).resolve().parents[2] / "tests/fixtures/fake_claude_cli.py"
    adapter = ClaudeAdapter(config_dir=config, cli_path=[sys.executable, str(peer)], agents_ttl=0, context_probe=False)
    return adapter, sid, child


def _subagent_thread(root: Path):
    from .agents_subthread import read
    from .connected_sessions.broker import ConnectedError
    identity = CONTRACTS[0]
    adapter, sid, child = _scratch_claude(root / "thread")
    broker = _Broker(adapter, {})
    page = read(broker, sid, "lead-agent")
    kinds = [row["kind"] for row in page["items"]]
    brief = next((row for row in page["items"] if row["kind"] == "user"), None)
    _require(brief is not None and brief["data"].get("brief") is True and "Map the files" in brief["data"].get("text", ""), identity, "the parent's brief is the sub-agent's first row, marked as the brief")
    _require(any(row["kind"] == "assistant" and "two owned files" in row["data"].get("text", "") for row in page["items"]), identity, "the sub-agent's own reply is read: " + repr(kinds))
    _require(page["agent"]["agentId"] == "scratch-mapper" and page["agent"]["type"] == "Explore" and page["agent"]["description"] == "Map the files", identity, "agent identity comes from its meta file")
    child.write(child.assistant([{"type": "text", "text": "Found a third file."}], mid="child-2", isSidechain=True, agentId="scratch-mapper", timestamp="2026-10-13T08:00:05Z"), append=True)
    delta = read(broker, sid, "lead-agent", cursor=page["cursor"])
    _require([row["data"].get("text") for row in delta["items"]] == ["Found a third file."] and not any(row["data"].get("brief") for row in delta["items"]), identity, "a cursor read returns only what the sub-agent wrote since, and never re-marks a brief")
    refused = {}
    for label, call in (("unknown", lambda: read(broker, sid, "no-such-call")), ("invalid", lambda: read(broker, sid, "bad id!")),
                        ("other-app", lambda: read(broker, "external:codex:scratch:thread", "lead-agent"))):
        try:
            call()
        except ConnectedError as exc:
            refused[label] = exc.code
    _require(refused == {"unknown": "agent_not_found", "invalid": "invalid_request", "other-app": "not_supported"}, identity, "refusals: " + repr(refused))
    return {"items": len(page["items"]), "delta": len(delta["items"]), "refused": refused}


@contextlib.contextmanager
def _patched(module, **values):
    saved = {key: getattr(module, key) for key in values}
    for key, value in values.items():
        setattr(module, key, value)
    try:
        yield
    finally:
        for key, value in saved.items():
            setattr(module, key, value)


def _subagent_message(root: Path):
    from . import agents_message, claude_code_host as host
    from .connected_sessions import broker as broker_module
    from .connected_sessions.broker import ConnectedError
    identity = CONTRACTS[1]
    adapter, sid, _ = _scratch_claude(root / "message")
    child = "external:codex:scratch:collab-thread"
    runs = {}
    broker = _Broker(adapter, runs)
    backend = type("Backend", (), {"root": root})()
    send = lambda **args: agents_message.message_subagent(backend, args)  # noqa: E731
    with _patched(broker_module, broker_for=lambda root, backend=None: broker), _patched(agents_message, _sent=lambda *args: None):
        try:
            send(text="   ", childId=child)
            empty = None
        except ConnectedError as exc:
            empty = exc.code
        _require(empty == "invalid_message", identity, "an empty message is refused")
        runs[child] = {"runId": "collab-run", "state": "running", "canSteer": True}
        steered = send(text="Also check the CSS", childId=child)
        _require(steered["delivery"] == "steered" and broker.steered[-1] == ("collab-run", "Also check the CSS"), identity, "a working child chat is steered mid-turn with the exact text")
        runs[child] = {"runId": "collab-run", "state": "running", "canSteer": False}
        held = send(text="Now", childId=child)
        _require(held.get("status") == "queued" and held.get("delivery") == "next turn" and len(broker.sent) == 0, identity,
                 "a working child that can't take a message mid-step keeps it for its next turn (no refusal, no second turn): "
                 + json.dumps({k: held.get(k) for k in ("status", "delivery", "error")}))
        runs[child] = {"runId": "collab-run", "state": "completed"}
        deadline = time.monotonic() + 10
        while (child, "Now") not in broker.sent and time.monotonic() < deadline:
            time.sleep(0.05)
        _require((child, "Now") in broker.sent, identity, "the kept message goes in as the next turn once the busy turn ends")
        turn = send(text="One more pass", childId=child)
        _require(turn["delivery"] == "new turn" and (child, "One more pass") in broker.sent, identity, "an idle child chat gets the text as its next turn")
        runs[sid] = {"runId": "lead-run", "state": "running", "canSteer": True}
        relayed = send(text="Skip the tests folder", id=sid, toolId="lead-agent")
        framed = broker.steered[-1][1]
        _require(relayed["delivery"] == "relayed" and relayed["to"] == "scratch-mapper" and "SendMessage to: 'scratch-mapper'" in framed and "Skip the tests folder" in framed and "“Map the files”" in framed,
                 identity, "a Claude Code sub-agent's message is relayed through its working parent, addressed to its id: " + framed[:160])
        runs.pop(sid)
        try:
            queued = send(text="Report sizes too", id=sid, toolId="lead-agent")
            with host._lock:
                event = dict(host._mailbox.get(host._session(sid), [])[-1])
        finally:
            with host._lock:
                host._mailbox.pop(host._session(sid), None)
        _require(queued["delivery"] == "queued" and event.get("toAgent") == "scratch-mapper" and event.get("toAgentText") == "Report sizes too" and event.get("from") == "You",
                 identity, "with the parent idle the message waits in the parent's inbox, addressed to the sub-agent: " + repr({k: event.get(k) for k in ("from", "toAgent", "toAgentText")}))
    return {"steered": len(broker.steered), "sent": len(broker.sent), "queued": event.get("toAgent")}


class _Missions:
    """The mission store surface control() reads, on a scratch SQLite file; start never gets past approval here."""

    def __init__(self, root: Path, tasks):
        self.root, self.lock, self._tasks, self.started = root, threading.RLock(), tasks, []
        self.path = root / "missions.sqlite3"

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def tasks(self):
        return self._tasks

    def start(self, ids, validate_only=False):
        self.started.append((list(ids), validate_only))


def _start_chosen(root: Path):
    from . import neyvia_missions as missions
    identity = CONTRACTS[2]
    folder = root / "missions"
    folder.mkdir(parents=True)
    mid = "scratch-plan"
    task = lambda key, title, needs=(), status="waiting": {"id": f"{mid}:{key}", "title": title, "missionId": mid, "needs": [f"{mid}:{n}" for n in needs], "status": status}  # noqa: E731
    service = _Missions(folder, [task("map", "Map the files"), task("build", "Build the cards", ["map"]), task("verify", "Verify headless", ["build"])])
    missions.initialize(service)
    with service.connect() as db:
        db.execute("CREATE TABLE attempts(task TEXT, run_id TEXT, usage TEXT)")
        db.execute("INSERT INTO missions VALUES(?,?,?,?,?)", (mid, json.dumps({"id": mid, "goal": "Scratch plan", "acceptanceChecks": ["cards tick"]}), "x", "draft", "2026-10-13T08:00:00Z"))
    outcomes = {}
    for label, only in (("unknown", [f"{mid}:nope"]), ("empty", []), ("missing-need", [f"{mid}:build"])):
        try:
            missions.control(service, {"id": mid, "action": "start", "only": only})
            outcomes[label] = "accepted"
        except ValueError as exc:
            outcomes[label] = str(exc)
    _require(outcomes["unknown"].startswith("only lists task IDs") and outcomes["empty"].startswith("only lists task IDs"), identity, "unknown or empty step lists are refused: " + repr(outcomes))
    _require(outcomes["missing-need"] == "Also choose the steps these need: Map the files", identity, "a chosen step whose prerequisite is not chosen or done is refused by name: " + outcomes["missing-need"])
    refusal = missions.control(service, {"id": mid, "action": "start", "only": [f"{mid}:map", f"{mid}:build"]})
    status = (refusal.get("data") or refusal).get("status") if isinstance(refusal, dict) else None
    _require(status == "approval_required" and not service.started, identity, "starting chosen steps still needs the owner's approval and starts nothing before it: " + json.dumps(refusal)[:240])
    listed = missions.call(service, "mission.list", {})
    _require(listed.get("startOnly") is True and [row["id"] for row in listed["missions"]] == [mid], identity, "the mission list tells the chat its confirm card may offer step choices")
    return {"refused": outcomes, "approval": status}


EXCHANGE = "orchestra.manual.two-model-exchange"


def _two_model_exchange(root: Path):
    """The orchestra manual's procedures run through the real manual runner and native tool registry against the
    production ConnectedBroker: a lead chat (claude-code) and a sub-agent chat (codex) are two live sessions whose turns
    are real child processes (ExchangeTransport). The sub-agent's answer is relayed word for word to the lead; a
    steerable running sub-agent takes a message mid-turn; a running one that cannot take it queues it for its next turn."""
    from copy import deepcopy
    from . import neyvia_manuals as nm
    from .connected_sessions.broker import ConnectedError
    from .manual_check_proof import require
    from .native_tools import NativeToolRegistry
    from .neyvia_workspace_tools import workspace_for
    identity = EXCHANGE
    state = (root / "state").resolve()
    folder = root / "project"
    folder.mkdir(parents=True)
    broker, transports = exchange_broker(state, apps=("claude-code", "codex", "opencode"), steer=("claude-code", "codex"))
    service = workspace_for(state)
    saved_broker = service.__dict__.get("broker")
    service.broker = lambda: broker  # this workspace's chats are the fixture sessions; nothing reaches the PC's apps
    registry = NativeToolRegistry(state)
    dispatch = lambda tool, arguments, action_id="": registry.call(tool, arguments)  # noqa: E731
    thread = lambda sid: service.call("agents.thread", {"childId": sid})  # noqa: E731

    def run(procedure, inputs):
        out = nm.run(service, {"id": "orchestra", "chapter": "overview", "procedure": procedure, "inputs": inputs}, registry, dispatch)
        _require(out.get("ok") and out["status"] == "completed" and all(row["passed"] for row in out["checks"]), identity,
                 procedure + " completes with every check passing: " + json.dumps({k: out.get(k) for k in ("status", "error", "checks")})[:600])
        return out

    def observed(out, check):
        return next(row["observed"] for row in out["checks"] if row["check"] == check)

    try:
        started = [broker.new("claude-code", str(folder), "You lead: split the parser work", "orchestra-lead-0001"),
                   broker.new("codex", str(folder), "You map the parser files", "orchestra-child-0001")]
        _require(all(isinstance(run.get("sessionId"), str) for run in started), identity, "both fixture chats are named: "
                 + json.dumps([{k: run.get(k) for k in ("app", "state", "error", "sessionId")} for run in started])[:600])
        lead, child = (run["sessionId"] for run in started)
        wait_idle(broker, lead), wait_idle(broker, child)
        lead_before, child_before = thread(lead), thread(child)
        # 1. Two-model exchange: ask the sub-agent, hand its answer word for word to the lead, read the lead's reply.
        #    A relay is two write-and-read calls (relay-to-lead left the manual on 6 Nov, 178020761): the answer read
        #    from the sub-agent's thread is the text written to the lead.
        question = "Which files hold the parser?"
        inputs = {"childId": child, "text": question}
        out = run("write-and-read", inputs)
        answer = out["results"]["answer"]["exchange"]["reply"]["text"]
        lead_inputs = {"childId": lead, "text": answer}
        relay = run("write-and-read", lead_inputs)
        lead_reply = relay["results"]["answer"]["exchange"]["reply"]["text"]
        # A model turn opens with the host's <neyvia-continuity> clock note (turn_clock.start); the fixture apps echo
        # their whole input, so compare what the person and the agents wrote, without that note.
        import re
        plain = lambda text: re.sub(r"<neyvia-continuity>.*?</neyvia-continuity>\s*", "", str(text), flags=re.S)  # noqa: E731
        _require(plain(answer) == "codex heard: " + question and any(call[0] == out["results"]["sent"]["to"] and plain(call[1]) == question for call in transports["codex"].calls),
                 identity, "the codex process received the question and answered it: " + answer)
        _require(any(call[0] == relay["results"]["sent"]["to"] and plain(call[1]) == plain(answer) for call in transports["claude-code"].calls)
                 and plain(lead_reply) == "claude-code heard: " + plain(answer),
                 identity, "the lead's process received exactly the sub-agent's answer and replied to it: " + lead_reply)
        results = out["results"]
        sent, replied = observed(out, "delivered"), observed(out, "replied")
        relayed, lead_replied = observed(relay, "delivered"), observed(relay, "replied")
        queued = deepcopy(sent); queued["delivery"]["delivery"] = "queued"
        elsewhere = deepcopy(sent); elsewhere["to"] = lead
        silent = deepcopy(replied); silent["exchange"].update(reply=None, replied=False)
        failed = deepcopy(replied); failed["run"]["state"] = "failed"
        question_relayed = deepcopy(lead_replied); question_relayed["exchange"]["message"]["text"] = question
        relay_queued = deepcopy(relayed); relay_queued["delivery"]["delivery"] = "queued"
        proven = [
            require("orchestra", "overview", "delivered", sent, inputs=inputs, results=results, root=state, tool="neyvia.agents.thread",
                    args={"childId": child}, misses=[child_before, queued, elsewhere, lead_before]),
            require("orchestra", "overview", "replied", replied, inputs=inputs, results=results, root=state, tool="neyvia.agents.thread",
                    args={"childId": child}, misses=[child_before, silent, failed]),
            require("orchestra", "overview", "delivered", relayed, inputs=lead_inputs, results=relay["results"], root=state, tool="neyvia.agents.thread",
                    args={"childId": lead}, misses=[lead_before, relay_queued, sent]),
            require("orchestra", "overview", "replied", lead_replied, inputs=lead_inputs, results=relay["results"], root=state, tool="neyvia.agents.thread",
                    args={"childId": lead}, misses=[lead_before, question_relayed]),
        ]
        # The pending ids the chats were started under now name their real threads; the fixtures key on those.
        child, lead = out["results"]["sent"]["to"], relay["results"]["sent"]["to"]
        # 2. A running sub-agent that can take a message gets it mid-turn (steered), and answers it in the same run.
        held = broker.send(child, "[hold] keep mapping", "orchestra-child-hold-01")
        deadline = time.monotonic() + 15
        while not (broker.latest_run(child) or {}).get("canSteer") or len(transports["codex"].items[child]) < 6:
            _require(time.monotonic() < deadline, identity, "the held turn starts and answers")
            time.sleep(0.02)
        steer_inputs = {"childId": child, "text": "Also map the tests [done]"}
        steered = run("write-and-read", steer_inputs)
        _require(steered["results"]["sent"]["delivery"] == "steered" and steered["results"]["sent"]["run"]["runId"] == held["runId"]
                 and plain(steered["results"]["answer"]["exchange"]["reply"]["text"]) == "codex heard: Also map the tests", identity,
                 "the running sub-agent took the message mid-turn and answered it in that run")
        proven.append(require("orchestra", "overview", "replied", observed(steered, "replied"), inputs=steer_inputs, results=steered["results"], root=state,
                              tool="neyvia.agents.thread", args={"childId": child}, misses=[replied, silent]))
        # 3. A running chat whose app cannot take a message mid-turn queues it for its next turn (8 Dec: it answered
        #    "cannot take a message mid-step; nothing was sent"). Nothing starts now, and the owner's Stop of that turn
        #    drops it: a queued message never restarts a stopped chat.
        other = broker.new("opencode", str(folder), "[hold] long step", "orchestra-other-0001")
        busy = other["runId"]
        deadline = time.monotonic() + 15
        while (broker.get_run(busy)["state"] != "running" or not transports["opencode"].live) and time.monotonic() < deadline:
            time.sleep(0.02)
        sid = broker.get_run(busy)["sessionId"]
        queued = service.call("agents.message", {"childId": sid, "text": "Now please"})
        after = thread(sid)
        _require(queued.get("ok") is True and queued.get("status") == "queued" and queued.get("delivery") == "next turn"
                 and queued.get("after") == busy and "next turn" in str(queued.get("message")) and after["delivery"] is None
                 and after["run"]["runId"] == busy and len(transports["opencode"].calls) == 1, identity,
                 "a busy chat that cannot be steered queues the message for its next turn: "
                 + json.dumps({k: queued.get(k) for k in ("ok", "status", "delivery", "after", "error")}))
        broker.stop(busy)
        dropped = service.call("agents.deliveries", {"to": sid, "requestId": queued["requestId"]})["receipt"]
        _require(dropped["status"] == "failed" and dropped["delivery"] == "dropped by Stop" and len(transports["opencode"].calls) == 1,
                 identity, "Stop drops the queued message and starts nothing: " + json.dumps({k: dropped.get(k) for k in ("status", "delivery", "error")}))
        refused = "queued"
        try:
            service.call("agents.message", {"childId": child, "text": "   "})
            empty = None
        except ConnectedError as exc:
            empty = exc.code
        _require(empty == "invalid_message", identity, "an empty message is refused")
        return {"checks": proven, "answer": answer, "leadReply": lead_reply, "steered": steered["results"]["sent"]["delivery"], "refused": refused,
                "boundary": "Production manual runner, native tool registry, agents.message/agents.thread and ConnectedBroker; each app's turn "
                            "is a child process (ExchangeTransport) that answers what it received. No provider, no PC chat."}
    finally:
        if saved_broker is None:
            service.__dict__.pop("broker", None)
        else:
            service.broker = saved_broker
        broker.close()


def _message_settles(root: Path):
    """orchestra.message.settles: the sender never asks again, and its saved message still says what became of it. On
    8 Dec 42 messages whose turn had finished read "queued" for good, because only a read by request id settled one."""
    from .neyvia_workspace_tools import workspace_for
    state, folder = (root / "state").resolve(), root / "settles"
    folder.mkdir(parents=True)
    broker, transports = exchange_broker(state, apps=("codex",))
    service = workspace_for(state)
    saved_broker = service.__dict__.get("broker")
    service.broker = lambda: broker

    def saved(sent, seconds=20.0):
        deadline = time.monotonic() + seconds
        while True:
            with service.bus.connect() as db:
                row = json.loads(db.execute("SELECT value FROM state WHERE key LIKE 'agent-delivery:%' AND json_extract(value,'$.requestId')=?",
                                            (sent["requestId"],)).fetchone()[0])
            if row["status"] != "queued" or time.monotonic() > deadline:
                return row
            time.sleep(0.05)

    def open_chat(name):
        run = broker.new("codex", str(folder), name, "settles-" + name)
        sid = broker.get_run(run["runId"])["sessionId"] or run["sessionId"]
        wait_idle(broker, sid)
        return broker.get_run(run["runId"])["sessionId"]
    try:
        chat, held, gone = open_chat("finishes"), open_chat("stopped"), open_chat("restart")
        finished = service.call("agents.message", {"childId": chat, "text": "Count the files"})
        row = saved(finished)
        _require(row["status"] == "delivered", "orchestra.message.settles", "a message whose turn finished still reads " + row["status"])
        stopped = service.call("agents.message", {"childId": held, "text": "[hold] long step"})
        deadline = time.monotonic() + 20
        while len(transports["codex"].items[held]) < 4 and time.monotonic() < deadline:
            time.sleep(0.02)
        broker.stop(broker.latest_run(held)["runId"])
        row = saved(stopped)
        _require(row["status"] == "delivered" and row["acknowledgement"]["state"] == "cancelled", "orchestra.message.settles",
                 "a message the chat was already working on reads as " + json.dumps({k: row.get(k) for k in ("status", "error")}))
        # A turn that ended while Neyvia was closed: the next start writes it down.
        late = service.call("agents.message", {"childId": gone, "text": "Count them again"})
        saved(late)
        with service.bus.connect() as db:
            db.execute("UPDATE state SET value=json_set(value,'$.status','queued') WHERE key LIKE 'agent-delivery:%' AND json_extract(value,'$.requestId')=?",
                       (late["requestId"],))
        from .agents_message import resume_queued
        resume_queued(broker, state)
        row = saved(late)
        _require(row["status"] == "delivered", "orchestra.message.settles", "after a restart the finished message still reads " + row["status"])
        return {"finished": "delivered", "stopped while working": "delivered", "ended while closed": "delivered"}
    finally:
        if saved_broker is None:
            service.__dict__.pop("broker", None)
        else:
            service.broker = saved_broker
        broker.close()


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    import os
    base = Path(scratch or tempfile.mkdtemp(prefix="orchestra-")) / "orchestra" / ("run-" + str(time.time_ns()))
    base.mkdir(parents=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(base / "state")
    try:
        checks = {CONTRACTS[0]: _subagent_thread, CONTRACTS[1]: _subagent_message, CONTRACTS[2]: _start_chosen, EXCHANGE: _two_model_exchange,
                  CONTRACTS[4]: _message_settles}
        observed = {identity: check(base) for identity, check in checks.items() if wants(identity)}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    cases = [{"id": identity, "contracts": [identity], "ok": True, "observed": observed[identity]} for identity in CONTRACTS if identity in observed]
    return {"ok": bool(cases), "cases": cases, "contracts": [row["id"] for row in cases]}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
