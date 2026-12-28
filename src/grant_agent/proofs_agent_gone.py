"""Agent-gone contract (connected_sessions/broker.py _reap_agentless): a turn whose agent process exited never stays running.

22 Oct: two Native turns stayed ``running`` for good after their agent CLI exited, because the service call that ran
the CLI never returned; Stop answered 200 and changed nothing, and Apply update waited on the rows until they were
fixed by hand. Here a real broker, the real Native adapter and the real web backend dispatch (conversation store,
chat-run records, chat stream) run a turn whose stand-in runtime starts a real child process, records it the way
``_run_process_capture`` does, and then never returns, even after the child is gone (the 22 Oct wedge). The check
kills only that child's pid. No model, provider, live service or live data is involved.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

CONTRACT = "connected.run.agent-gone"
CONTRACTS = (CONTRACT,)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def require(value, message):
    if not value:
        raise AssertionError(f"{CONTRACT}: {message}")


def _row(root: Path, run_id: str) -> dict:
    with sqlite3.connect(root / ".agent_control" / "connected_chats.sqlite3", timeout=5) as db:
        found = db.execute("SELECT state, updated, data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
    require(found is not None, f"no run row for {run_id}")
    data = json.loads(found[2])
    return {"state": found[0], "updated": found[1], "error": data.get("error"), "agentProcess": data.get("agentProcess"),
            "sessionId": data.get("sessionId")}


def _wait(predicate, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"{CONTRACT}: {what}")


def _kill(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"] if os.name == "nt" else ["kill", "-9", str(pid)],
                   capture_output=True, creationflags=NO_WINDOW)


def _procedure(base: Path) -> dict:
    from . import web_backend as wb
    from .chat_run_control import RUNTIME_GONE_MESSAGE, chat_run_status, note_runtime_process
    from .chat_stream import append_chat_stream
    from .connected_sessions.broker import _AGENT_GONE_GRACE_SECONDS, ConnectedBroker
    from .connected_sessions.neyvia import create_adapter
    from .connected_sessions.runs import AGENT_GONE, AGENT_GONE_STOPPED
    from .neyvia_conversations import NeyviaConversationStore
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import nx_promote

    root = base / "root"
    root.mkdir(parents=True)
    store = NeyviaConversationStore(root)
    backend = object.__new__(wb.FluxioWebBackend)
    backend.root = root
    backend._neyvia_mcp = SimpleNamespace(conversations=store)
    backend._lazy_services_lock = threading.RLock()
    backend._agent_chat_persistence_lock = threading.RLock()
    backend._agent_chat_persistence_inflight = {}
    backend._provider_env = lambda: {}
    children, wedge, started = {}, threading.Event(), threading.Semaphore(0)

    def runtime(payload):
        """The agent runtime: a real child process, recorded like _run_process_capture records it, then a service
        call that never comes back, whatever happens to the child or to a stop request."""
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        children[payload["assistantTurnId"]] = child
        note_runtime_process(child.pid)
        append_chat_stream(root, payload["assistantTurnId"], {"kind": "runtime.progress", "message": "Working",
                                                               "data": {"eventType": "turn.started"}})
        started.release()
        wedge.wait(300)
        raise RuntimeError("released at the end of the agent-gone check")

    backend._run_neyvia_chat = runtime
    observed = {"graceSeconds": _AGENT_GONE_GRACE_SECONDS}
    with ExitStack() as scope:
        scope.enter_context(patch.object(wb, "_resolve_codex_cli", lambda: None))
        scope.enter_context(patch.object(wb, "_send_chat_completion_web_push_safely", lambda **kwargs: None))
        adapter = create_adapter(backend)
        broker = ConnectedBroker(root, backend=backend, adapters={"neyvia": adapter}, autostart=False)
        # The warm runtime looks up this same scoped run through broker_for(root).
        from .connected_sessions import broker as broker_module
        key = os.path.normcase(str(root.resolve()))
        scope.enter_context(patch.dict(broker_module._BROKERS, {key: broker}))
        broker._last_outside = float("inf")  # no outside-chat sweep in this check
        scope.callback(broker.close)
        scope.callback(wedge.set)
        scope.callback(lambda: [child.kill() for child in children.values() if child.poll() is None])
        options = {"model": "neyvia-agent|openai-codex|gpt-6.1-sol", "permissionMode": "read-only"}

        def start(label: str, session: str | None):
            before = set(children)
            run = (broker.new("neyvia", str(root), f"agent-gone {label}", f"agent-gone-{label}", options) if session is None
                   else broker.send(session, f"agent-gone {label}", f"agent-gone-{label}", options))
            require(started.acquire(timeout=60), f"{label}: the runtime never started")
            turn = next(key for key in children if key not in before)
            child = children[turn]
            run_id = run["runId"]
            live = _wait(lambda: broker._live.get(run_id), 10, f"{label}: run is not live")
            broker._last_agent_check = float("-inf")
            broker.tick(time.monotonic())
            require(_row(root, run_id)["agentProcess"]["pid"] == child.pid, f"{label}: the run did not record its agent process")
            return run_id, live, child, turn

        # 1. A live agent is never reaped, however long it stays quiet.
        run_id, live, child, turn = start("alive", None)
        session = _wait(lambda: _row(root, run_id)["sessionId"], 10, "the new chat never got its id")
        broker._last_agent_check = float("-inf")
        broker.tick(time.monotonic() + 10 * _AGENT_GONE_GRACE_SECONDS)
        require(_row(root, run_id)["state"] == "running" and not live.terminal, "a run whose agent is alive was ended")
        observed["aliveKeptRunning"] = True

        # 2. The agent exits while the service call stays stuck: the tick ends the run after the grace, and Apply's
        #    wait already skips a row like it only once it has not moved for two minutes.
        killed = time.monotonic()
        _kill(child.pid)
        _wait(lambda: child.poll() is not None, 10, "the agent child did not exit")
        status = adapter.child_status(run_id)
        require(status and status["alive"] is False and status["pid"] == child.pid, "the adapter did not see its agent exit")
        stuck = _row(root, run_id)
        agent = stuck["agentProcess"]
        require(nx_promote._agent_gone(stuck["updated"], agent["pid"], agent["startedAt"]) is False
                and nx_promote._agent_gone(stuck["updated"] - 130, agent["pid"], agent["startedAt"]) is True
                and nx_promote._agent_gone(stuck["updated"] - 130, os.getpid(), None) is False,
                "Apply's wait misjudged a row whose agent is gone (or one whose agent lives)")
        broker._last_agent_check = float("-inf")
        broker.tick(killed + 1)
        require(_row(root, run_id)["state"] == "running", "the run ended before the grace period")
        broker._last_agent_check = float("-inf")
        broker.tick(killed + _AGENT_GONE_GRACE_SECONDS + 2)
        ended = _row(root, run_id)
        require(ended["state"] == "interrupted" and ended["error"] == AGENT_GONE.format(pid=child.pid),
                f"the run was not ended after its agent exited: {ended}")
        require(run_id not in broker._live, "the ended run still holds its chat")
        worker = next((thread for thread in threading.enumerate() if thread.name == f"connected-session-run-{run_id}"), None)
        _wait(lambda: worker is None or not worker.is_alive(), 10, "the broker's turn thread kept following a dead agent")
        require(broker.get_run(run_id)["state"] == "interrupted", "the ended run changed state afterwards")
        record = _wait(lambda: (found := chat_run_status(root, turn))["status"] == "interrupted" and found, 10,
                       "the service's record of the turn still says running, so the chat stays busy")
        require(record["message"] == RUNTIME_GONE_MESSAGE, "the service's record gives the wrong reason")
        observed["reaped"] = {"state": ended["state"], "error": ended["error"], "serviceRecord": record["status"]}

        # 3. The chat takes the next message at once, and Stop on a run whose agent is already gone settles it
        #    at once, with no tick.
        run_id, live, child, turn = start("stop", session)
        require(not getattr(live, "held_by", None), "the next message was held as if the chat were busy elsewhere")
        _kill(child.pid)
        _wait(lambda: child.poll() is not None, 10, "the second agent child did not exit")
        asked = time.monotonic()
        stopped = broker.stop(run_id)
        took = time.monotonic() - asked
        row = _row(root, run_id)
        require(stopped["state"] == "cancelled" and row["state"] == "cancelled"
                and row["error"] == AGENT_GONE_STOPPED.format(pid=child.pid) and took < 5,
                f"Stop did not settle a run whose agent was gone: {stopped['state']} after {took:.2f} s")
        observed["stopped"] = {"state": row["state"], "seconds": round(took, 3)}

        # Pause uses the same path while leaving the chat resumable.
        run_id, live, child, turn = start("pause", session)
        _kill(child.pid)
        _wait(lambda: child.poll() is not None, 10, "the paused agent child did not exit")
        paused = broker.stop(run_id, pause=True)
        row = _row(root, run_id)
        require(paused["state"] == "cancelled" and paused.get("paused") is True
                and row["error"] == "Paused by you. Resume continues from here.",
                "Pause on an exited agent lost the resume action or still reported an unconfirmed stop")
        observed["paused"] = {"state": row["state"], "paused": paused["paused"]}
    return observed


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-agent-gone-")).resolve() / "agent-gone"
    cases = []
    if wants(CONTRACT):
        shutil.rmtree(base, ignore_errors=True)
        base.mkdir(parents=True)
        cases.append({"id": CONTRACT, "contracts": [CONTRACT], "ok": True, "observed": _procedure(base)})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "a real broker, Native adapter and web backend dispatch on a scratch root, with the agent runtime "
                        "replaced by a real child process and a service call that never returns; only that child's pid is "
                        "killed; no model, provider, live service or live data"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
