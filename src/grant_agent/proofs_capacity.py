"""Capacity contracts: "the model is at capacity" never ends a turn (plan 33 §1.1).

Three real procedures, no provider account or network:
1. the Codex app-server streamer against a scripted app-server (a Python process on stdio, the
   production subprocess path) through capacity rejections, held tools, questions, Stop and deadline;
2. the connected broker (every app: Claude Code, Codex, OpenCode, Native) against an adapter that
   reports a capacity failure the way the real adapters do, continued in the same session;
3. the shared reading of provider wording.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

from .proofs_a_sessions import require

FAKE_APP_SERVER = r'''
import json, os, sys, time
scenario = os.environ["CAPACITY_SCENARIO"]
log = open(os.environ["CAPACITY_LOG"], "a", encoding="utf-8")
turns = 0
def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
CAPACITY = "Selected model is at capacity. Please try a different model."
for line in sys.stdin:
    message = json.loads(line)
    method, params, ident = message.get("method"), message.get("params") or {}, message.get("id")
    log.write(json.dumps({"method": method, "params": params, "at": time.time()}) + "\n"); log.flush()
    if method == "initialize":
        send({"id": ident, "result": {}}); continue
    if method == "thread/start":
        send({"id": ident, "result": {"thread": {"id": "kept-thread"}}}); continue
    if method != "turn/start":
        continue
    turns += 1
    if scenario == "rpc" and turns == 1:
        send({"id": ident, "error": {"code": -32001, "message": CAPACITY}}); continue
    send({"id": ident, "result": {"turn": {"id": "turn-%d" % turns}}})
    if (scenario in ("pending", "progress") and turns == 1) or scenario == "ask":
        item = {"id": "tool-1", "type": "mcpToolCall", "tool": "neyvia.ask_user" if scenario == "ask" else "write_file", "status": "completed"}
        send({"method": "item/started", "params": {"item": item}})
        if scenario != "pending":
            send({"method": "item/completed", "params": {"item": item}})
        send({"method": "item/agentMessage/delta", "params": {"itemId": "prior", "delta": "Saved progress."}})
    failures = 2 if scenario in ("recover", "deadline") else 1
    if turns <= failures or scenario == "cancel":
        text = "Authentication failed" if scenario == "auth" else CAPACITY
        send({"method": "turn/completed", "params": {"turn": {"id": "turn-%d" % turns, "status": "failed", "error": {"message": text}}}})
        continue
    send({"method": "item/agentMessage/delta", "params": {"itemId": "answer", "delta": "Recovered."}})
    send({"method": "turn/completed", "params": {"turn": {"id": "turn-%d" % turns, "status": "completed"}}})
'''

DRIVER = r'''
import json, os, sys, time
from pathlib import Path
from grant_agent.codex_app_server_stream import run_codex_streamed
from grant_agent.chat_run_control import active_chat_run, request_chat_cancellation
from grant_agent.connected_sessions.neyvia_items import LiveTurn, turn_items
root = Path(os.environ["CAPACITY_WORK"])
scenario = os.environ["CAPACITY_SCENARIO"]
events, live_events = [], []
live = LiveTurn("capacity-session", "capacity-turn", 1)
cancel_started = None
def receive(event):
    global cancel_started
    events.append(event)
    live_events.extend(json.loads(json.dumps(live.apply([event]))))
    if scenario == "cancel" and event["data"].get("eventType") == "turn.capacity_wait" and cancel_started is None:
        cancel_started = time.monotonic()
        request_chat_cancellation(root, "capacity-turn")
with active_chat_run(root, "capacity-turn"):
    result = run_codex_streamed(command=str(root / "codex.cmd"), config_args=[], cwd=root, model="original-model",
                                effort="medium", base_instructions="fixture", prompt="Original task", allow_mutations=False,
                                timeout=float(os.environ.get("CAPACITY_TIMEOUT", "30")), on_event=receive)
stored, _ = turn_items({"turnId": "capacity-turn", "role": "assistant", "content": result["output"],
                        "metadata": {"turnReceipt": {**result, "status": "failed" if result["failure"] else "completed"}}}, 1)
print(json.dumps({"result": result, "events": events, "liveEvents": live_events,
                  "cancelLatencyMs": (time.monotonic() - cancel_started) * 1000 if cancel_started is not None else None,
                  "storedItems": [item.public() for item in stored]}))
'''


def _codex_scenario(work: Path, scenario: str, *, delay: str = "0.05", timeout: str = "30") -> dict:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    folder = work / scenario
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "server.py").write_text(FAKE_APP_SERVER, encoding="utf-8")
    log = folder / "requests.jsonl"
    if log.exists():
        log.unlink()  # one scenario's requests only, also when the scratch folder is reused
    if os.name == "nt":
        (folder / "codex.cmd").write_text(f'@"{sys.executable}" -B "{folder / "server.py"}" %*\r\n', encoding="utf-8")
        command = folder / "codex.cmd"
    else:
        command = folder / "codex.cmd"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{folder / "server.py"}" "$@"\n', encoding="utf-8")
        command.chmod(0o755)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [os.environ.get("PYTHONPATH"), str(Path(__file__).resolve().parents[1])])),
           "CAPACITY_WORK": str(folder), "CAPACITY_SCENARIO": scenario, "CAPACITY_LOG": str(log),
           "CAPACITY_TIMEOUT": timeout, "NEYVIA_CAPACITY_RETRY_DELAY_SECONDS": delay}
    done = subprocess.run([sys.executable, "-B", "-c", DRIVER], cwd=str(folder), env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=90, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "capacity.same-thread-retry", f"driver failed for {scenario}: {done.stderr[-1500:]}")
    report = json.loads(done.stdout.strip().splitlines()[-1])
    requests = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    report["requests"] = requests
    report["turns"] = [row for row in requests if row["method"] == "turn/start"]
    return report


def _codex_procedure(work: Path) -> dict:
    from .model_capacity import CONTINUE_TEXT
    observed = {}
    # 1. Two capacity failures, then the answer: one thread, the original model, backoff with jitter, the
    #    continuation text, the wait visible in the chat and the saved transcript.
    recovered = _codex_scenario(work, "recover")
    result, turns = recovered["result"], recovered["turns"]
    require(result["failure"] is None and result["output"] == "Recovered.", "capacity.same-thread-retry", "the turn did not recover")
    require(sum(1 for row in recovered["requests"] if row["method"] == "thread/start") == 1
            and all(row["params"]["threadId"] == "kept-thread" and row["params"]["effort"] == "medium" for row in turns)
            and len(turns) == 3, "capacity.same-thread-retry", "a retry left the thread or changed the request")
    attempts = result["capacityRetry"]["attempts"]
    require(len(attempts) == 2 and all(0.05 * 2 ** index * 0.85 <= row["delaySeconds"] <= 0.05 * 2 ** index * 1.15
                                       for index, row in enumerate(attempts)),
            "capacity.same-thread-retry", "backoff is not 15s-doubling with jitter (scaled)")
    require(turns[1]["at"] - turns[0]["at"] >= 0.04 and turns[2]["at"] - turns[1]["at"] >= 0.08,
            "capacity.same-thread-retry", "retries were not spaced by the scheduled wait")
    require(turns[1]["params"]["input"][0]["text"] == CONTINUE_TEXT, "capacity.same-thread-retry", "an accepted turn was replayed instead of continued")
    waits = [event for event in recovered["events"] if event["data"].get("eventType") == "turn.capacity_wait"]
    require(len(waits) == 2 and all(event["message"].startswith("Waiting for capacity") and "retrying in" in event["message"]
                                    and "Stop" in event["message"] for event in waits),
            "capacity.same-thread-retry", "the wait is not shown as 'Waiting for capacity, retrying in Ns'")
    notices = [event for event in recovered["liveEvents"] if event["type"] == "item.added" and event.get("item", {}).get("kind") == "notice"]
    require(len(notices) == 1 and notices[0]["item"]["data"]["text"] == waits[0]["message"], "capacity.same-thread-retry", "the live chat did not show one wait notice")
    final = [event for event in recovered["liveEvents"] if event["type"] == "item.updated" and event.get("item", {}).get("kind") == "notice"][-1]
    stored = next(item for item in recovered["storedItems"] if item["id"] == "capacity-turn#capacity")
    require(final["item"]["data"]["text"] == "Continued after temporary model capacity." == stored["data"]["text"],
            "capacity.same-thread-retry", "the recovery is not recorded in the live and saved transcript")
    observed["recover"] = {"attempts": attempts, "turns": len(turns), "wait": waits[0]["message"]}
    # 2. A completed tool stays done; a rejected turn/start is resent exactly.
    progressed = _codex_scenario(work, "progress")
    require(progressed["result"]["failure"] is None and progressed["result"]["toolEvents"] == ["mcpToolCall"]
            and sum(1 for event in progressed["events"] if event["kind"] == "runtime.tool" and event["data"].get("toolStatus") == "completed") == 1,
            "capacity.same-thread-retry", "completed work was replayed or lost across the retry")
    rejected = _codex_scenario(work, "rpc")
    require(rejected["result"]["failure"] is None and rejected["turns"][1]["params"] == rejected["turns"][0]["params"],
            "capacity.same-thread-retry", "an unaccepted turn/start was not resent unchanged")
    observed["progress"] = {"tools": progressed["result"]["toolEvents"], "rpcTurns": len(rejected["turns"])}
    # 3. Missing tool completion is reconciled on the same thread, never replayed by the host.
    pending = _codex_scenario(work, "pending")
    pending_input = pending["turns"][1]["params"]["input"][0]["text"]
    require(pending["result"]["failure"] is None and len(pending["turns"]) == 2
            and "tool-1" in pending_input and "do not launch replacements" in pending_input
            and pending["result"]["capacityRetry"]["attempts"][0]["unresolvedToolIds"] == ["tool-1"]
            and sum(e["kind"] == "runtime.tool" for e in pending["events"]) == 1,
            "capacity.no-replay-boundaries", "an unresolved call abandoned capacity recovery or was replayed")
    observed["pending"] = {"turns": 2, "unresolvedToolIds": ["tool-1"], "reconcileInstruction": pending_input}
    # Questions and permanent errors retain their original boundary.
    for scenario in ("ask", "auth"):
        report = _codex_scenario(work, scenario)
        require(report["result"]["failure"] is not None and len(report["turns"]) == 1 and report["result"]["capacityRetry"]["attempts"] == [],
                "capacity.no-replay-boundaries", f"{scenario}: the turn was retried")
        if scenario != "auth":
            require(report["result"]["failure"]["partialOutput"] == "Saved progress.", "capacity.no-replay-boundaries", f"{scenario}: partial output lost")
        observed[scenario] = report["result"]["failure"]["code"]
    # 4. Stop ends the wait within a tick; waiting is not charged to the turn's deadline.
    stopped = _codex_scenario(work, "cancel", delay="15")
    require(stopped["result"]["failure"]["code"] == "user_cancelled" and len(stopped["turns"]) == 1
            and stopped["cancelLatencyMs"] is not None and stopped["cancelLatencyMs"] < 5000,
            "capacity.stop-and-deadline", "Stop did not end the capacity wait promptly")
    extended = _codex_scenario(work, "deadline", delay="1", timeout="1.5")
    require(extended["result"]["failure"] is None and extended["result"]["output"] == "Recovered." and len(extended["turns"]) == 3
            and extended["result"]["durationMs"] >= 2500,
            "capacity.stop-and-deadline", "a 1.5s turn deadline ended the turn although only capacity waits (about 3s) used the time")
    observed["cancel"] = {"latencyMs": round(stopped["cancelLatencyMs"], 1)}
    observed["deadline"] = {"durationMs": extended["result"]["durationMs"], "attempts": len(extended["result"]["capacityRetry"]["attempts"])}
    return observed


def _is_continuation(message: str) -> bool:
    from .memory_recall import visible_chat_text
    from .model_capacity import CONTINUE_TEXT
    return message.startswith("<neyvia-continuity>\nM clock today=") and visible_chat_text(message) == CONTINUE_TEXT


def _broker_procedure(work: Path) -> dict:
    from .connected_sessions import broker as bm
    from .connected_sessions.model import Capabilities, SessionSummary
    from .external_chat_inventory import _host
    from .model_capacity import CONTINUE_TEXT
    previous_delay = os.environ.get("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS")
    os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = "0.3"
    host = _host()["deviceId"]
    import uuid
    root = work / ("broker-" + uuid.uuid4().hex[:8])  # a fresh run store: request ids must not replay an earlier run
    root.mkdir(parents=True, exist_ok=True)
    session = bm.make_session_id("claude-code", host, "capacity-scratch")

    class Adapter:
        """Reports failures as the Claude Code, Codex and OpenCode adapters do: a failed run state with a code."""
        app = "claude-code"
        def __init__(self):
            self.calls = []
            self.mode = "recover"
        def available(self): return True, None
        def list_sessions(self, **kwargs):
            return [SessionSummary(id=session, app="claude-code", title="Capacity scratch", cwd=str(root),
                                   capabilities=Capabilities(continue_session=True, stop=True))]
        def live_status(self): return {}
        def auth(self, *, force=False): return {"state": "signed-in"}
        def options(self, session_id=None): return {"models": [{"id": "m1"}]}
        def can_start_new(self): return True, None
        def interrupt(self, run_id): self.calls.append(("interrupt", run_id))
        def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
            self.calls.append(("turn", session_id, message, list(options.images), options.model))
            sid = session_id or session
            if not options.model:
                emit({"type": "turn.model", "runId": run_id, "model": "m-default"})  # as the OpenCode adapter does
            emit({"type": "session.created", "sessionId": sid})
            emit({"type": "item.added", "sessionId": sid, "item": {"id": f"user-{len(self.calls)}", "seq": len(self.calls) * 4, "kind": "user", "data": {"text": message}}})
            emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "running", "pendingRequest": None, "error": None})
            first = sum(1 for call in self.calls if call[0] == "turn") == 1
            if self.mode == "auth":
                emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "failed", "pendingRequest": None,
                      "error": "Claude Code is not signed in on this PC.", "errorCode": "auth_failed"})
                return sid
            if self.mode == "always" or (self.mode == "recover" and first):
                emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "failed", "pendingRequest": None,
                      "error": "Claude is overloaded right now. Try again in a few minutes.", "errorCode": "overloaded"})
                return sid
            emit({"type": "item.added", "sessionId": sid, "item": {"id": "answer", "seq": 40, "kind": "assistant", "data": {"text": "Recovered after the wait."}}})
            emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "completed", "pendingRequest": None, "error": None})
            return sid

    adapter = Adapter()
    broker = bm.ConnectedBroker(root, adapters={"claude-code": adapter}, load_defaults=False, autostart=False, start_cursor=0, list_ttl=0)
    published = []
    broker.add_event_listener(published.append)
    try:
        run = broker.send(session, "Do the task", "req-capacity-1", {"permissionMode": "manual"})
        deadline = time.monotonic() + 20
        while broker.get_run(run["runId"])["state"] not in {"completed", "failed", "cancelled", "interrupted"} and time.monotonic() < deadline:
            time.sleep(0.02)
        final = broker.get_run(run["runId"])
        states = [event for event in published if event.get("type") == "run.state" and event.get("runId") == run["runId"]]
        require(final["state"] == "completed" and final["error"] is None, "capacity.broker-same-session", f"the run ended {final['state']}: {final.get('error')}")
        require(not any(event["state"] == "failed" for event in states), "capacity.broker-same-session", "the capacity failure reached the chat as a failed state")
        holds = [event for event in states if event.get("waiting")]
        require(len(holds) == 1 and holds[0]["state"] == "running" and holds[0]["waiting"]["reason"] == "capacity"
                and holds[0]["waiting"]["attempt"] == 1 and 0.25 <= holds[0]["waiting"]["retryInSeconds"] <= 0.35,
                "capacity.broker-same-session", "the hold was not published as a running state with waiting")
        after_hold = states[states.index(holds[0]) + 1:]
        require(after_hold and after_hold[0]["state"] == "running" and not after_hold[0].get("waiting"),
                "capacity.broker-same-session", "the countdown was not cleared in the chat when the retry started")
        turns = [call for call in adapter.calls if call[0] == "turn"]
        require(len(turns) == 2 and turns[0][1] == session and turns[1][1] == session and _is_continuation(turns[1][2]) and turns[1][3] == [],
                "capacity.broker-same-session", "the retry did not continue the same session with the continuation text")
        require(turns[0][4] is None and turns[1][4] == "m-default",
                "capacity.broker-same-session", "the retry did not pin the model the app resolved for the first attempt")
        continued = [event for event in published if event.get("type") == "item.added" and event["item"]["kind"] == "user"
                     and event["item"]["data"].get("text") == CONTINUE_TEXT]
        require(len(continued) == 1 and continued[0]["item"]["data"].get("capacityContinue") is True,
                "capacity.broker-same-session", "the continuation item is not flagged as Neyvia's own")
        require(final.get("capacityRetry", {}).get("attempts") and len(final["capacityRetry"]["attempts"]) == 1 and final.get("waiting") is None,
                "capacity.broker-same-session", "the stored run does not carry the attempt, or still shows waiting")
        observed = {"recover": {"turns": len(turns), "hold": holds[0]["waiting"], "finalState": final["state"]}}
        # Stop during the wait: no second request, the run ends cancelled.
        adapter.mode = "always"
        os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = "20"
        before = len(adapter.calls)
        second = broker.send(session, "Do more", "req-capacity-2", {"model": "m1", "permissionMode": "manual"})
        deadline = time.monotonic() + 10
        while not any(event.get("type") == "run.state" and event.get("runId") == second["runId"] and event.get("waiting") for event in published) and time.monotonic() < deadline:
            time.sleep(0.02)
        stop_at = time.monotonic()
        broker.stop(second["runId"])
        deadline = time.monotonic() + 10
        while broker.get_run(second["runId"])["state"] not in {"completed", "failed", "cancelled", "interrupted"} and time.monotonic() < deadline:
            time.sleep(0.02)
        ended = broker.get_run(second["runId"])
        stop_latency = time.monotonic() - stop_at
        require(ended["state"] == "cancelled" and sum(1 for call in adapter.calls[before:] if call[0] == "turn") == 1 and stop_latency < 3,
                "capacity.broker-same-session", f"Stop during the wait did not end the run promptly as cancelled ({ended['state']}, {stop_latency:.1f}s)")
        last_state = next((event for event in reversed(published) if event.get("type") == "run.state" and event.get("runId") == second["runId"]), {})
        require(ended.get("waiting") is None and last_state.get("state") == "cancelled" and not last_state.get("waiting"),
                "capacity.broker-same-session", "a Stop during the wait left the cancelled run showing a capacity hold")
        observed["stop"] = {"state": ended["state"], "latencyMs": round(stop_latency * 1000), "holdCleared": True}
        # A non-capacity failure still fails at once.
        adapter.mode = "auth"
        third = broker.send(session, "Do it", "req-capacity-3", {"model": "m1", "permissionMode": "manual"})
        deadline = time.monotonic() + 10
        while broker.get_run(third["runId"])["state"] not in {"completed", "failed", "cancelled", "interrupted"} and time.monotonic() < deadline:
            time.sleep(0.02)
        failed = broker.get_run(third["runId"])
        require(failed["state"] == "failed" and "signed in" in str(failed["error"]), "capacity.broker-same-session", "an authentication failure was treated as capacity")
        observed["auth"] = failed["error"]
        return observed
    finally:
        if previous_delay is None:
            os.environ.pop("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS", None)
        else:
            os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = previous_delay
        try:
            broker.close()
        except Exception:
            pass


def _adopted_procedure(work: Path) -> dict:
    """A turn followed again after a service restart (detached Codex host) waits out capacity and continues too.

    21 Oct: Sol's game-mod chat was adopted after a restart; its turn then failed on "Selected model is at
    capacity" and nothing resumed it, because the adopted-run path skipped the capacity hold."""
    import sqlite3
    import uuid
    from .connected_sessions import broker as bm
    from .connected_sessions.model import Capabilities, SessionSummary
    from .connected_sessions.runs import RunStore
    from .external_chat_inventory import _host
    previous_delay = os.environ.get("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS")
    os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = "0.3"
    host = _host()["deviceId"]
    root = work / ("adopted-" + uuid.uuid4().hex[:8])
    root.mkdir(parents=True, exist_ok=True)
    session = bm.make_session_id("codex", host, "adopted-scratch")
    run_id = "adopted-capacity-1"

    class Adapter:
        """Follows a surviving turn as the Codex adapter does; that turn ends on Codex's capacity failure."""
        app = "codex"
        def __init__(self):
            self.calls = []
        def available(self): return True, None
        def list_sessions(self, **kwargs):
            return [SessionSummary(id=session, app="codex", title="Adopted scratch", cwd=str(root), model="sol-scratch",
                                   capabilities=Capabilities(continue_session=True, stop=True))]
        def live_status(self): return {}
        def auth(self, *, force=False): return {"state": "signed-in"}
        def options(self, session_id=None): return {"models": [{"id": "sol-scratch"}]}
        def can_start_new(self): return True, None
        def survives_restart(self): return True
        def interrupt(self, run_id): self.calls.append(("interrupt", run_id))
        def reattach(self, session_id, *, run_id, emit):
            self.calls.append(("reattach", session_id))
            time.sleep(0.3)  # the contract's listener attaches after the broker starts following
            emit({"type": "run.state", "sessionId": session_id, "runId": run_id, "state": "running", "pendingRequest": None, "error": None})
            emit({"type": "run.state", "sessionId": session_id, "runId": run_id, "state": "failed", "pendingRequest": None,
                  "error": "Selected model is at capacity. Please try a different model."})
            return "failed"
        def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
            self.calls.append(("turn", session_id, message, options.model))
            emit({"type": "run.state", "sessionId": session_id, "runId": run_id, "state": "running", "pendingRequest": None, "error": None})
            emit({"type": "item.added", "sessionId": session_id, "item": {"id": "answer", "seq": 40, "kind": "assistant", "data": {"text": "Continued."}}})
            emit({"type": "run.state", "sessionId": session_id, "runId": run_id, "state": "completed", "pendingRequest": None, "error": None})
            return session_id

    # The row an earlier service left: active, on a detached host, owned by a process that is gone.
    store = RunStore(root / ".agent_control" / "connected_chats.sqlite3", "earlier-service", lambda _run_id: False)
    data = {"runId": run_id, "sessionId": session, "app": "codex", "state": "running", "startedAt": "2026-10-21T07:00:00Z",
            "updatedAt": "2026-10-21T07:00:00Z", "pendingRequest": None, "error": None, "canStop": True, "canSteer": True,
            "model": None, "effort": None, "permissionMode": None, "taskText": "Keep building", "detachedHost": True}
    now = time.time()
    with store.connect() as db:
        db.execute("INSERT INTO connected_session_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (run_id, session, "codex", "fp", "running", 999999, "earlier-service", 1.0, now, now, json.dumps(data)))
    adapter = Adapter()
    broker = None
    try:
        broker = bm.ConnectedBroker(root, adapters={"codex": adapter}, load_defaults=False, autostart=False, start_cursor=0, list_ttl=0)
        published = []
        broker.add_event_listener(published.append)
        def current() -> dict:
            try:
                return broker.get_run(run_id) or {}
            except Exception:  # noqa: BLE001 - not taken over yet
                return {}
        deadline = time.monotonic() + 20
        while current().get("state") not in {"completed", "failed", "cancelled", "interrupted"} and time.monotonic() < deadline:
            time.sleep(0.02)
        final = current()
        states = [event for event in published if event.get("type") == "run.state" and event.get("runId") == run_id]
        require(final.get("state") == "completed" and final.get("error") is None, "capacity.adopted-run-resumes",
                f"the adopted run ended {final.get('state')}: {final.get('error')}")
        require(not any(event["state"] == "failed" for event in states), "capacity.adopted-run-resumes",
                "the capacity failure of an adopted run reached the chat as a failed state")
        holds = [event for event in states if event.get("waiting")]
        require(holds and holds[0]["state"] == "running" and holds[0]["waiting"]["reason"] == "capacity",
                "capacity.adopted-run-resumes", "the adopted run's wait was not shown as a running state with waiting")
        turns = [call for call in adapter.calls if call[0] == "turn"]
        require(adapter.calls[0][0] == "reattach" and len(turns) == 1 and turns[0][1] == session and _is_continuation(turns[0][2]),
                "capacity.adopted-run-resumes", f"the adopted run did not continue the same chat with the continuation text: {adapter.calls}")
        require(turns[0][3] == "sol-scratch", "capacity.adopted-run-resumes",
                f"the retry did not pin the chat's own model (got {turns[0][3]!r}); a model must never be swapped silently")
        return {"calls": [call[:2] if call[0] == "reattach" else (call[0], call[3]) for call in adapter.calls],
                "hold": holds[0]["waiting"], "finalState": final["state"]}
    finally:
        if previous_delay is None:
            os.environ.pop("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS", None)
        else:
            os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = previous_delay
        if broker is not None:
            try:
                broker.close()
            except Exception:
                pass


def _signal_procedure() -> dict:
    from .model_capacity import exception_capacity, is_capacity, wait_seconds
    yes = [("Selected model is at capacity. Please try a different model.", None, None),
           ("Claude is overloaded right now. Try again in a few minutes.", "overloaded", None),
           ("", "rate_limited", None), ("", None, 529), ("", None, 429), ("", None, 503),
           ("The server is currently overloaded; retry later", None, None),
           ("overloaded_error: Overloaded", None, None), ("Too Many Requests", None, None),
           ("The model is experiencing high demand", None, None)]
    no = [("Authentication failed", "auth_failed", None), ("invalid api key", None, 401), ("Unknown model gpt-9", "model_not_found", None),
          ("Claude Code reported a billing problem.", "billing", 402), ("Stopped by you.", "user_cancelled", None), ("", None, 400),
          ("The turn failed.", None, None), ("Codex stopped the turn: Unknown tool", None, None),
          ("You exceeded your current quota, please check your plan and billing details.", "insufficient_quota", 429),
          ("Payment required", None, 402), ("", "insufficient_quota", None)]
    for message, code, status in yes:
        require(is_capacity(message, code, status), "capacity.signal", f"not read as capacity: {message!r} {code} {status}")
    for message, code, status in no:
        require(not is_capacity(message, code, status), "capacity.signal", f"wrongly read as capacity: {message!r} {code} {status}")
    class Overloaded(Exception):
        status_code = 529
        body = {"error": {"type": "overloaded_error", "message": "Overloaded"}}
    class Bad(Exception):
        status_code = 400
        body = {"error": {"type": "invalid_request_error", "message": "bad input"}}
    require(exception_capacity(Overloaded("x")) and not exception_capacity(Bad("y")) and not exception_capacity(ValueError("no")),
            "capacity.signal", "provider exceptions are not classified by status and body")
    class RateLimitError(Exception):
        status_code = 429
        def __init__(self, body): super().__init__(body["error"]["message"]); self.body = body
    quota = RateLimitError({"error": {"type": "insufficient_quota", "code": "insufficient_quota",
                                      "message": "You exceeded your current quota, please check your plan and billing details."}})
    busy = RateLimitError({"error": {"type": "rate_limit_error", "message": "Rate limit reached for gpt-x: try again in 2s"}})
    require(exception_capacity(busy) and not exception_capacity(quota),
            "capacity.signal", "a RateLimitError carrying insufficient_quota (billing) was treated as capacity")
    waits = [wait_seconds(index, base=15.0) for index in range(1, 7)]
    require(all(12.5 <= waits[0] <= 17.5 for _ in [0]) and all(wait <= 60.0 for wait in waits) and waits[2] > waits[0]
            and wait_seconds(8, base=15.0, rate_limited=True) <= 300.0, "capacity.signal", "waits are not 15s doubling to a minute")
    return {"yes": len(yes), "no": len(no), "waits": waits}


def _transport_procedure() -> dict:
    """Transport failures retry within a finite budget and then surface their real reason; capacity still waits."""
    from .model_capacity import (TransportRetryExhausted, exception_capacity, exception_transport, retry_kind,
                                 transport_budget, transport_progress_text, transport_wait)
    from .neyvia_agent import _failure_for_agent_exception
    class APIConnectionError(Exception):
        pass
    class APITimeoutError(Exception):
        pass
    class RateLimitError(Exception):
        status_code = 429
        body = {"error": {"type": "rate_limit_error", "message": "Rate limit reached"}}
    class AuthenticationError(Exception):
        status_code = 401
        body = {"error": {"type": "authentication_error", "message": "invalid api key"}}
    dead_proxy = APIConnectionError("Connection error: All connection attempts failed")
    untrusted = APIConnectionError("Connection error.")
    untrusted.__cause__ = ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate")
    timed_out = APITimeoutError("Request timed out.")
    overloaded_connection = APIConnectionError("Connection error: server is overloaded, try again later")
    require(retry_kind(dead_proxy) == "transport" and retry_kind(timed_out) == "transport"
            and retry_kind(ConnectionRefusedError("refused")) == "transport",
            "capacity.transport-budget", "connection and timeout failures are not read as transport")
    require(retry_kind(untrusted) == "", "capacity.transport-budget", "a certificate this computer does not trust was scheduled for retry")
    require(not exception_capacity(dead_proxy) and not exception_capacity(timed_out),
            "capacity.transport-budget", "a connection failure without capacity wording was read as capacity")
    require(retry_kind(RateLimitError("busy")) == "capacity" and retry_kind(overloaded_connection) == "capacity",
            "capacity.transport-budget", "confirmed capacity no longer waits without limit")
    require(retry_kind(AuthenticationError("invalid api key")) == "" and retry_kind(ValueError("bad")) == ""
            and not exception_transport(APIConnectionError("Connection error: authentication failed for proxy")),
            "capacity.transport-budget", "credential, billing or unrelated failures were scheduled for retry")
    max_attempts, max_seconds = transport_budget()
    require(1 <= max_attempts <= 20 and 0 < max_seconds <= 1800, "capacity.transport-budget", "the transport budget is not finite")
    waits, waited, attempt = [], 0.0, 1
    while True:
        seconds = transport_wait(attempt, waited)
        if seconds is None:
            break
        waits.append(seconds)
        waited += seconds
        attempt += 1
        require(attempt <= max_attempts + 1, "capacity.transport-budget", "transport retries exceed the attempt budget")
    require(1 <= len(waits) <= max_attempts and waited <= max_seconds and all(0 < wait <= 60.0 for wait in waits)
            and transport_wait(max_attempts + 1, 0.0) is None and transport_wait(1, max_seconds) is None,
            "capacity.transport-budget", f"transport waits {waits} are not bounded by {max_attempts} attempts / {max_seconds}s")
    previous = os.environ.get("NEYVIA_TRANSPORT_RETRY_ATTEMPTS")
    os.environ["NEYVIA_TRANSPORT_RETRY_ATTEMPTS"] = "2"
    try:
        require(transport_wait(1) is not None and transport_wait(2) is not None and transport_wait(3) is None,
                "capacity.transport-budget", "the attempt budget override is not honoured")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_TRANSPORT_RETRY_ATTEMPTS", None)
        else:
            os.environ["NEYVIA_TRANSPORT_RETRY_ATTEMPTS"] = previous
    text = transport_progress_text(waits[0], 1, str(dead_proxy), model="gpt-x")
    require("Could not reach the model" in text and "All connection attempts failed" in text and f"of {max_attempts}" in text,
            "capacity.transport-budget", "the transport wait does not show its real reason and budget")
    exhausted = TransportRetryExhausted(str(dead_proxy), attempts=len(waits) + 1, waited=waited, exception_type="APIConnectionError")
    failure = _failure_for_agent_exception(exhausted, max_turns=4, session_id="s1", session_database=Path("x.sqlite3"))
    require(failure["code"] == "model_unreachable" and "All connection attempts failed" in failure["message"]
            and failure["attempts"] == len(waits) + 1 and failure["causeType"] == "APIConnectionError"
            and retry_kind(exhausted) == "", "capacity.transport-budget", "an exhausted transport budget does not surface its real reason")
    return {"maxAttempts": max_attempts, "maxSeconds": max_seconds, "waits": waits, "waited": round(waited, 3),
            "failureCode": failure["code"]}


def _budget_procedure() -> dict:
    """Capacity waits are bounded by one total budget that is never extended; wrong requests never count as capacity."""
    from .model_capacity import CapacityBudgetExhausted, capacity_budget, capacity_wait, is_capacity, retry_kind
    from .neyvia_agent import _failure_for_agent_exception
    # Precedence: an invalid request, unknown model or permission refusal is not capacity, whatever the status.
    wrong = [("Unknown model gpt-9", None, 500), ("The model `x` does not exist or you do not have access to it", None, 503),
             ("Unsupported parameter: reasoning_effort", "invalid_request_error", 500), ("invalid_request: messages[0] empty", None, 502),
             ("", "model_not_found", 503), ("", "invalid_request_error", 429), ("Permission denied for this project", None, 500),
             ("You do not have access to model gpt-x", "permission_error", 503)]
    for message, code, status in wrong:
        require(not is_capacity(message, code, status), "capacity.total-budget", f"a permanent refusal behind a {status} was read as capacity: {message!r} {code}")
    require(is_capacity("", None, 500) and is_capacity("Internal server error", None, 500) and is_capacity("overloaded", None, 503),
            "capacity.total-budget", "a generic 5xx without refusal wording no longer counts as capacity")
    class InternalServerError(Exception):
        status_code = 500
        body = {"error": {"type": "invalid_request_error", "message": "Unsupported parameter: tools"}}
    require(retry_kind(InternalServerError("x")) == "", "capacity.total-budget", "a 500 carrying an invalid-request body was scheduled for retry")
    # The total budget: finite, honoured by every layer through capacity_wait, never extended.
    previous = os.environ.get("NEYVIA_CAPACITY_WAIT_SECONDS")
    os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = "100"
    try:
        require(capacity_budget() == 100.0, "capacity.total-budget", "the capacity budget override is not honoured")
        waits, waited, attempt = [], 0.0, 1
        while True:
            seconds = capacity_wait(attempt, waited, base=15.0)
            if seconds is None:
                break
            waits.append(seconds); waited += seconds; attempt += 1
            require(attempt < 50, "capacity.total-budget", "capacity waits do not run out inside a 100 s budget")
        require(2 <= len(waits) <= 6 and waited <= 100.0 and capacity_wait(1, 100.0) is None and capacity_wait(attempt, 100.0, base=15.0) is None,
                "capacity.total-budget", f"capacity waits {waits} are not bounded by the 100 s budget")
        # The Codex app-server stream's same-thread retry takes its waits from the same budget and ends the turn held.
        from .codex_capacity_retry import CapacityRetry
        from .nightshift_resume import capacity_error
        retry, scheduled, failure = CapacityRetry(), [], {}
        retry.delay = 15.0
        for _ in range(50):
            failure = {"code": "executor_failed", "message": "Selected model is at capacity. Please try a different model."}
            record = retry.schedule(failure, now=0.0, thread_id="t1", turn_id="u" + str(len(scheduled)), asked_user=False)
            if record is None:
                break
            scheduled.append(record["delaySeconds"])
            retry.take(10 ** 9)
        require(scheduled and sum(scheduled) <= 100.0 and failure.get("capacityHeld") is True and failure.get("attempts") == len(scheduled) + 1
                and "held and can be resumed" in failure["message"] and retry.pending is None and retry.due is None, "capacity.total-budget",
                f"the Codex app-server retry waits past the budget or ends without a held failure: {scheduled} {failure}")
        require(capacity_error(failure["message"]), "capacity.total-budget", "Night Shift does not continue a Codex turn held at the capacity budget")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_CAPACITY_WAIT_SECONDS", None)
        else:
            os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = previous
    require(capacity_budget() >= 3600 and capacity_wait(1, 0.0) is not None, "capacity.total-budget", "the default capacity budget is not at least an hour")
    held = CapacityBudgetExhausted("Selected model is at capacity.", attempts=len(waits) + 1, waited=waited)
    failure = _failure_for_agent_exception(held, max_turns=4, session_id="s1", session_database=Path("x.sqlite3"))
    require(failure["code"] == "capacity_hold" and failure["held"] is True and failure["resumable"] is True and failure["sessionId"] == "s1"
            and "resumed" in failure["message"] and retry_kind(held) == "", "capacity.total-budget", "a spent capacity budget does not end in a resumable held state")
    # The broker's hold uses the same budget: once spent, the failed state is forwarded with the run marked held.
    from .connected_sessions.broker import ConnectedBroker
    import inspect
    source = inspect.getsource(ConnectedBroker._capacity_hold)
    require("capacity_wait(" in source and '"held"' in source and "budgetSpent" in source, "capacity.total-budget",
            "the broker's capacity hold does not take its wait from the shared budget or mark the run held")
    # Night Shift's resume reads only a run's error text: it shares the refusals that win over capacity wording.
    from .nightshift_resume import capacity_error
    for text in ("Selected model is at capacity", "rate_limit_exceeded", "HTTP 529", "capacity_exceeded", "Too many requests, try again later"):
        require(capacity_error(text), "capacity.total-budget", f"Night Shift does not resume after {text!r}")
    for text in ("insufficient_quota: plan limit at capacity", "Billing problem: model at capacity", "Unknown model gpt-9 (HTTP 529)", "Permission denied"):
        require(not capacity_error(text), "capacity.total-budget", f"Night Shift would retry a refusal forever: {text!r}")
    return {"wrong": len(wrong), "waits": waits, "waited": round(waited, 3), "budgetDefault": capacity_budget(), "failureCode": failure["code"]}


def _cli_bridge_procedure(work: Path) -> dict:
    """Real stdio children through both native CLI bridges; provider accounts are never opened."""
    from unittest.mock import patch
    from . import external_cli_bridge as claude, opencode_bridge as opencode
    from .chat_run_control import active_chat_run, request_chat_cancellation
    program = r"""
import json,sys
from pathlib import Path
log,runtime=Path(sys.argv[1]),sys.argv[2]
first=not log.exists()
with log.open('a') as f:f.write(json.dumps(sys.argv[3:])+'\n')
def emit(row):print(json.dumps(row),flush=True)
if runtime=='claude-code':
 emit({'type':'system','session_id':'kept-cli-thread'})
 emit({'type':'result','is_error':first,'result':'Selected model is at capacity' if first else 'Recovered.'})
 sys.exit(1 if first else 0)
emit({'type':'step_start','sessionID':'kept-cli-thread'})
if first:emit({'type':'error','error':{'message':'overloaded_error HTTP 529'}})
else:
 emit({'type':'text','part':{'text':'Recovered.'}})
 emit({'type':'step_finish','part':{'reason':'stop'}})
"""
    work.mkdir(parents=True, exist_ok=True)
    observed = {}
    for runtime, module in [('claude-code', claude), ('opencode', opencode)]:
        for stopped in (False, True):
            name = runtime + ('-stop' if stopped else '-recover')
            log = work / (name + '.jsonl')
            log.unlink(missing_ok=True)
            events = []
            def emit(**event):
                events.append(event)
                if stopped and event.get('data', {}).get('eventType') == 'turn.capacity_wait':
                    request_chat_cancellation(work, name)
            def command(args):
                return [sys.executable, '-S', '-c', program, str(log), runtime, *args[1:]]
            env = {'SYSTEMROOT': os.environ.get('SYSTEMROOT', '')}
            with patch.dict(os.environ, {'NEYVIA_CAPACITY_RETRY_DELAY_SECONDS': '.03'}), \
                    patch.object(module, 'emit_event', emit), patch.object(module, '_popen_args', command), \
                    active_chat_run(work, name):
                if runtime == 'claude-code':
                    with patch.object(claude, '_merge_launch_env', return_value=env):
                        result = claude.run_external_cli(runtime=runtime, command='claude', prompt='Scratch task',
                            model='kept-model', session_id='kept-cli-thread', workspace_root=str(work))
                else:
                    with patch.object(opencode, '_launch', return_value=(['opencode', 'run', '--model', 'kept-model'], env)):
                        result = opencode.run_opencode(opencode_command='opencode', prompt='Scratch task', model='kept-model')
            requests = [json.loads(line) for line in log.read_text().splitlines()]
            waits = [e for e in events if e.get('data', {}).get('eventType') == 'turn.capacity_wait']
            require(len(waits) == 1 and waits[0]['message'].startswith('Waiting for capacity'),
                    'capacity.native-cli-bridges', name + ': wait not visible')
            require(len(requests) == (1 if stopped else 2) and result == (130 if stopped else 0),
                    'capacity.native-cli-bridges', name + ': wrong retry/Stop result')
            if not stopped:
                flag = '--resume' if runtime == 'claude-code' else '--session'
                require(flag in requests[1] and requests[1][requests[1].index(flag)+1] == 'kept-cli-thread'
                        and all('kept-model' in request for request in requests),
                        'capacity.native-cli-bridges', name + ': session/model changed')
            observed[name] = {'requests': len(requests), 'exitCode': result, 'wait': waits[0]['message'],
                              'sameSession': True, 'model': 'kept-model'}
    return observed


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    work = (Path(scratch or tempfile.mkdtemp(prefix="proofs-capacity-")) / "capacity").resolve()
    work.mkdir(parents=True, exist_ok=True)
    cases = []
    if wants("capacity.native-cli-bridges"):
        cases.append({"id": "capacity.cli-bridges", "contracts": ["capacity.native-cli-bridges"], "ok": True,
                      "observed": _cli_bridge_procedure(work / "native-cli")})
    if wants("capacity.signal"):
        cases.append({"id": "capacity.signal", "contracts": ["capacity.signal"], "ok": True, "observed": _signal_procedure()})
    if wants(["capacity.same-thread-retry", "capacity.no-replay-boundaries", "capacity.stop-and-deadline"]):
        cases.append({"id": "capacity.codex", "contracts": ["capacity.same-thread-retry", "capacity.no-replay-boundaries", "capacity.stop-and-deadline"],
                      "ok": True, "observed": _codex_procedure(work)})
    if wants("capacity.broker-same-session"):
        cases.append({"id": "capacity.broker", "contracts": ["capacity.broker-same-session"], "ok": True, "observed": _broker_procedure(work)})
    if wants("capacity.adopted-run-resumes"):
        cases.append({"id": "capacity.adopted", "contracts": ["capacity.adopted-run-resumes"], "ok": True, "observed": _adopted_procedure(work)})
    if wants("capacity.transport-budget"):
        cases.append({"id": "capacity.transport", "contracts": ["capacity.transport-budget"], "ok": True, "observed": _transport_procedure()})
    if wants("capacity.total-budget"):
        cases.append({"id": "capacity.budget", "contracts": ["capacity.total-budget"], "ok": True, "observed": _budget_procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "scripted app-server and adapter on this PC; no provider account or network"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
