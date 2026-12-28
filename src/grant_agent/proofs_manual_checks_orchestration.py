"""Contracts for the orchestration manuals' own checks (agents, autopilot, conductor, agent-view, transparency).

Each check is read from the CL source and evaluated by the manual runner's own expect() (manual_check_proof.require): it
must pass on the real result of its procedure's goal, produced by the production code on a scratch state root, and fail
on results that miss the goal (an earlier delivery, a run that only asked to stop, a queued job with no saved plan, a
verdict that did not pass, a default setting that was never saved). Model and provider transports are finite fixtures;
everything they feed (autopilot planning and execution, the conductor worker and its verifier) is the real engine.

The judges group adds: autopilot judgements are LAYA's first with the model as the recorded fallback; a stop ends the
model call in flight and autopilot.get says the worker is no longer active; the conductor cross-checks its verifier's
verdicts (a runnable check re-run, otherwise LAYA reviews evidence against claim) and records which control ran; manual
judges of kind laya are answered by LAYA in the manual runner (or by a LAYA verdict a step recorded, as artifact.publish
does on a changed output) and wait for the owner when LAYA abstains. LAYA's local service is a scripted stand-in
(laya_service.system1 and the instant layer); its triage gate, ledger and every caller's decision rule are real."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

CONTRACTS = ("agents.manual.checks-observe-goal", "autopilot.manual.checks-observe-goal", "conductor.manual.checks-observe-goal",
             "agent-view.manual.checks-observe-goal", "transparency.manual.checks-observe-goal", "autopilot.judge.laya-first", "autopilot.agent-route", "autopilot.look-only-broker-scope", "autopilot.outcome-witness", "autopilot.worker-usage",
             "conductor.verifier.cross-checked", "conductor.manual.laya-judges", "outputs.changed-output.laya-verdict")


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


def _with(value, path, new):
    """A deep copy of value with the item at path (a list of keys) replaced; new=... removes it."""
    copy = deepcopy(value)
    target = copy
    for key in path[:-1]:
        target = target[key]
    if new is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = new
    return copy


# ---------------------------------------------------------------- transparency

def check_transparency(root: Path) -> dict:
    """retained reads back the exact level the procedure set, not the default or another level."""
    from .manual_check_proof import require
    from .neyvia_view_tools import call
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "transparency.manual.checks-observe-goal"
    service = WorkspaceTools(root)
    try:
        before = call(service, "view.transparency.state", {})
        _require(before == {"ok": True, "transparency": "everything"}, identity, f"a fresh workspace reads the default level: {before}")
        proven = []
        choice = call(service, "view.transparency", {"level": "summaries"})
        summaries = call(service, "view.transparency.state", {})
        proven.append(require("transparency", "overview", "retained", summaries, inputs={"level": "summaries"}, results={"choice": choice},
                              root=root, tool="neyvia.view.transparency.state", args={},
                              misses=[before, {"ok": True}, _with(summaries, ["transparency"], "minimal"), _with(summaries, ["ok"], False)]))
        choice = call(service, "view.transparency", {"level": "minimal"})
        minimal = call(service, "view.transparency.state", {})
        proven.append(require("transparency", "overview", "retained", minimal, inputs={"level": "minimal"}, results={"effect": choice},
                              root=root, tool="neyvia.view.transparency.state", args={}, misses=[summaries, before]))
        return {"checks": proven, "levels": [summaries["transparency"], minimal["transparency"]]}
    finally:
        service.close()


# ---------------------------------------------------------------- agent view

def check_agent_view(root: Path) -> dict:
    """The contract checks require every named contract of their own area to have passed; runs-readable holds the bounds."""
    from . import neyvia_agentview as av
    from .manual_check_proof import require
    from .neyvia_agentview_checks import _picture, call
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "agent-view.manual.checks-observe-goal"
    service = WorkspaceTools(root)
    view = av.view_for(root, start=False)
    try:
        proven, areas = [], {}
        for area in ("stream", "timeline", "feedback"):
            areas[area] = call(service, "agentview.check", {"area": area})
            _require(areas[area]["ok"] is True, identity, f"the real {area} contracts pass: {json.dumps(areas[area])[:400]}")
        for area, observed in areas.items():
            other = next(value for key, value in areas.items() if key != area)
            failed = deepcopy(observed)
            failed["checks"][0]["ok"], failed["ok"] = False, False
            dropped = _with(observed, ["checks"], observed["checks"][:-1])  # one contract silently gone, the rest still ok
            raised = {"ok": False, "area": area, "checks": [{"id": "raised", "ok": False, "observed": {"error": "ValueError: proof"}}]}
            proven.append(require("agent-view", "watch", area + "-contract", observed, root=root, tool="neyvia.agentview.check",
                                  args={"area": area}, misses=[failed, dropped, raised, other, {"ok": True}]))
        # A real mirrored run with a kept keyframe and a delivered-to-browser comment, read through agentview.state.
        run = view.run_for({"app": "codex", "chatId": "proof-" + uuid.uuid4().hex[:8]})
        surface = run.surfaces["t1"] = av.Surface("t1", "build", "browser", None, "Proof page")
        surface.frames.push(_picture())
        view.add_keyframe(run, surface, "change")
        note = view.feedback({"run": run.key, "surface": "t1", "text": "The total looks wrong"})
        state = call(service, "agentview.state", {})
        row = next((r for r in state.get("runs", []) if r["key"] == run.key), None)
        _require(row and row["counts"]["keyframes"] >= 1 and any(f["id"] == note["id"] for f in row["feedback"]), identity,
                 f"the mirrored run, its keyframe and the comment read back: {json.dumps(row)[:400]}")
        index = state["runs"].index(row)
        proven.append(require("agent-view", "watch", "runs-readable", state, root=root, tool="neyvia.agentview.state", args={}, misses=[
            _with(state, ["runs", index, "counts", "keyframes"], av.MAX_KEYFRAMES + 1),
            _with(state, ["runs", index, "counts", "keyframeBytes"], av.MAX_KEYFRAME_BYTES + 1),
            _with(state, ["bounds", "keyframes"], 10 ** 6),
            _with(state, ["runs", index, "counts"], ...),
            _with(state, ["runs", index, "feedback", 0, "delivery", "channel"], "email"),
            {"ok": True, "runs": state["runs"]}]))
        return {"checks": proven, "contracts": {area: len(value["checks"]) for area, value in areas.items()}, "run": run.key}
    finally:
        view.close()
        service.close()


# ---------------------------------------------------------------- agents

def check_agents(root: Path) -> dict:
    """graph-observed needs a built graph with an observed source; message-delivered needs the delivery this send made."""
    from . import claude_code_mods
    from .connected_sessions.claude_items import session_identity
    from .connected_sessions.model import Capabilities, SessionSummary
    from .manual_check_proof import require
    from .neyvia_agents_tools import call
    from .neyvia_autopilot import storage
    from .proofs_local_session_fixture import service_for
    identity = "agents.manual.checks-observe-goal"
    service, broker, transport = service_for(root, "claude-code")
    try:
        proven = []
        run_id = uuid.uuid4().hex
        (storage(service) / (run_id + ".json")).write_text(json.dumps({
            "schema": "neyvia.autopilot.v1", "runId": run_id, "requestId": "graph-proof", "text": "Graph proof run", "sessionId": "",
            "scopeTools": [], "status": "running", "items": [{"ask": "Read", "status": "completed"}, {"ask": "Write", "status": "in_progress"}],
            "models": [], "tokens": {}, "startedAt": time.time() - 30}), encoding="utf-8")
        first, pending, graph = None, None, None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            value = call(service, "agents.overview", {})
            first = first or deepcopy(value)
            if not value.get("loading") and value.get("sources") and not any(s["available"] for s in value["sources"]):
                pending = pending or deepcopy(value)
            if (not value.get("loading") and any(s["available"] for s in value["sources"])
                    and any(n["id"] == "autopilot:" + run_id for n in value["nodes"])):
                graph = value
                break
            time.sleep(0.25)
        _require(graph is not None, identity, f"the aggregate observes a source and the scratch run: {json.dumps(value)[:600]}")
        _require(first.get("loading") is True, identity, "the first read of a fresh workspace is the loading placeholder")
        index = next(i for i, n in enumerate(graph["nodes"]) if n["id"] == "autopilot:" + run_id)
        misses = [first, {**graph, "error": "aggregate failed"}, {**graph, "loading": True},
                  _with(graph, ["nodes", index, "state"], "busy"), _with(graph, ["at"], None),
                  _with(graph, ["sources"], [{**s, "available": False, "error": "First observation pending"} for s in graph["sources"]])]
        if pending:
            misses.append(pending)  # the real first pass where every source was still pending: not a graph to decide on
        proven.append(require("agents", "live-overview", "graph-observed", graph, root=root, tool="neyvia.agents.overview", args={}, misses=misses))
        # send-message: an earlier delivery to the same session exists, so only the new event may satisfy the check.
        target = session_identity(str(uuid.uuid4()))
        transport.sessions[target] = SessionSummary(id=target, app="claude-code", title="Local transport fixture", cwd=str(root),
                                                    capabilities=Capabilities(continue_session=True, stop=True))

        def send(request, text):
            return claude_code_mods.call(service, "message", {"to": target, "text": text, "from": "You", "requestId": request, "waitSeconds": 60})
        earlier = send("live-overview-1", "an earlier note")
        _require(earlier.get("delivered"), identity, f"the earlier delivery lands: {earlier}")
        inputs = {"to": target, "text": "Please re-run the failing step", "sender": "You", "requestId": "live-overview-2"}
        before = call(service, "agents.deliveries", {"to": target})
        proven.append(require("agents", "live-overview", "baseline-read", before, inputs=inputs, root=root, tool="neyvia.agents.deliveries",
                              args={"to": target}, misses=[{"lastId": -1, "last": None}, _with(before, ["last", "to"], target + "-other"), {"last": None}]))
        sent = send(inputs["requestId"], inputs["text"])
        asked = {"to": target, "requestId": inputs["requestId"]}
        after = call(service, "agents.deliveries", asked)
        _require(sent.get("delivered") and after["lastId"] == sent.get("eventId") and after["lastId"] > before["lastId"], identity,
                 f"the send makes a new delivery event: {sent} {after}")
        results = {"before": before, "delivery": sent}
        proven.append(require("agents", "live-overview", "message-delivered", after, inputs=inputs, results=results, root=root,
                              tool="neyvia.agents.deliveries", args=asked, misses=[
                                  before,  # the earlier delivery: the old `last has delivery` check passed on it
                                  call(service, "agents.deliveries", {"to": target, "requestId": "live-overview-1"}),
                                  _with(after, ["receipt", "status"], "queued"),
                                  _with(after, ["receipt", "eventId"], 0),
                                  _with(after, ["receipt", "writer"], {}),
                                  {"lastId": 0, "last": None}]))
        return {"checks": proven, "graphSources": [s["id"] for s in graph["sources"] if s["available"]], "delivery": sent["delivery"],
                "eventIds": [before["lastId"], after["lastId"]]}
    finally:
        broker.close()
        service.close()


# ---------------------------------------------------------------- autopilot

def check_autopilot(root: Path) -> dict:
    """Run, stop, resume and list real autopilot runs (finite plan transport) and prove each check on the run it acted on."""
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .manual_check_proof import require
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.manual.checks-observe-goal"
    service = WorkspaceTools(root)
    (root / "proof-note.txt").write_text("Autopilot PROOF note\n", encoding="utf-8")
    plan = {"items": [{"ask": "Confirm the proof note names PROOF", "doneWhen": "The note contains PROOF", "selection": {
        "id": "workspace", "chapter": "files", "procedure": "read-and-confirm",
        "inputsJson": json.dumps({"path": "proof-note.txt", "phrase": "PROOF"}),
        "verify": {"tool": "workspace.read", "argsJson": json.dumps({"path": "proof-note.txt"}), "path": "content", "op": "contains",
                   "expectedJson": json.dumps("PROOF")}}}], "dropped": [], "needsPerson": []}
    gate = threading.Event()
    real_decide = __import__("grant_agent.autopilot_model", fromlist=["decide"]).decide
    asked = threading.Event()

    def decide(prompt, schema, folder, model=None, timeout=120, **options):
        if "HOLD" in prompt and not gate.is_set():
            # The run to be stopped is mid-planning inside the REAL model call: the provider process is a stand-in that
            # never answers, so only the owner's Stop (should_stop) can end it; the receipt records that it did.
            asked.set()
            return real_decide(prompt, schema, folder, model=model or "gpt-6-luna", timeout=timeout, **options)
        return {"answer": deepcopy(plan), "model": "plan-fixture", "tokens": {"input": 10, "output": 5}, "elapsedMs": 1, "receiptPath": ""}

    call = lambda name, args: ap.call(service, name, args)
    get = lambda run_id: call("autopilot.get", {"runId": run_id})
    base = {"scopeTools": ["workspace.read"], "efficiency": False, "maxModelCalls": 4, "maxSeconds": 300}
    proven = []
    # Stands in for the Codex CLI: reads its prompt from stdin like the real one, then never answers (ignores its arguments).
    never_answers = [sys.executable, "-c", "import sys, time; sys.stdin.buffer.read(); time.sleep(120)"]
    try:
        with patch("grant_agent.autopilot_model.decide", decide), patch("grant_agent.autopilot_model._command", lambda: list(never_answers)):
            start = {"requestId": "manual-proof-" + uuid.uuid4().hex[:8], "text": "Confirm the proof note names PROOF", "scopeTools": base["scopeTools"]}
            done = call("autopilot.start", {**base, **start})
            _require(done["ok"] and done["run"]["status"] == "completed", identity, f"the synchronous run completes: {json.dumps(done)[:600]}")
            run_id = done["run"]["runId"]
            observed = get(run_id)
            blocked = _with(observed, ["run", "status"], "blocked")
            unverified = _with(observed, ["run", "items", 0, "verification", "passed"], False)
            no_items = _with(observed, ["run", "items"], [])
            proven.append(require("autopilot", "overview", "start-completed", observed, inputs=start, results={"started": done}, root=root,
                                  tool="neyvia.autopilot.get", args={"runId": run_id}, misses=[
                                      blocked, unverified, no_items, _with(observed, ["run", "text"], "another intent"),
                                      _with(observed, ["run", "scopeTools"], ["workspace.read", "workspace.write"])]))
            proven.append(require("autopilot", "overview", "completed", observed, inputs={"runId": run_id}, root=root,
                                  tool="neyvia.autopilot.get", args={"runId": run_id}, misses=[
                                      blocked, unverified, no_items, _with(observed, ["run", "items", 0, "receipt", "status"], "failed"),
                                      _with(observed, ["run", "runId"], "f" * 32)]))
            fixcl4 = {**start, "sessionId": "", "background": False, "efficiency": False, "maxModelCalls": 4, "maxSeconds": 300,
                      "appGoal": {"project": "unused", "url": "http://127.0.0.1/"}}
            proven.append(require("autopilot", "fixcl4-real", "start-admitted", observed, inputs=fixcl4, results={"effect": done}, root=root,
                                  tool="neyvia.autopilot.get", args={"runId": run_id}, misses=[
                                      blocked, unverified, _with(observed, ["run", "status"], "waiting_approval"),
                                      _with(observed, ["run", "requestId"], "someone-else")]))
            # Stop: a background run held mid-planning; the stop must be the durable state of that run.
            held = call("autopilot.start", {**base, "requestId": "manual-proof-stop-" + uuid.uuid4().hex[:8], "text": "HOLD, then confirm the note",
                                            "background": True})
            stop_id = held["run"]["runId"]
            _require(asked.wait(60), identity, "the held run reaches its model call")
            time.sleep(1.5)  # the stand-in provider process is running now
            unstopped = get(stop_id)
            _require(unstopped["active"] is True, identity, f"a working run reads active: {json.dumps(unstopped)[:300]}")
            began = time.monotonic()
            answer = call("autopilot.stop", {"runId": stop_id})
            stop_ms = round((time.monotonic() - began) * 1000)
            stopped = get(stop_id)
            gate.set()
            _require(stop_ms < 15000 and answer["active"] is False and stopped["active"] is False and (str(service.bus.root), stop_id) not in ap._ACTIVE, identity,
                     f"the stop ends the model call in flight and the worker has returned when stop answers: {json.dumps(answer)[:400]}")
            settled = stopped
            _require(settled["run"]["status"] == "stopped" and all(i["status"] != "in_progress" for i in settled["run"]["items"]), identity,
                     f"the worker honours the stop at its next boundary: {json.dumps(settled)[:400]}")
            aborted = [row for row in settled["run"]["models"] if row["status"] == "failed" and row.get("receiptPath")]
            receipt = json.loads(Path(aborted[-1]["receiptPath"]).read_text(encoding="utf-8")) if aborted else {}
            _require(receipt.get("stoppedByOwner") is True and receipt.get("processTreeStopped") is True and receipt.get("status") == "failed",
                     identity, f"the real model call's provider process tree was stopped by the owner's stop: {json.dumps(receipt)[:400]}")
            stop_misses = [unstopped, observed, _with(stopped, ["run", "stopRequested"], False), _with(stopped, ["run", "status"], "running"),
                           _with(stopped, ["run", "runId"], run_id), _with(stopped, ["active"], True), _with(stopped, ["active"], ...)]
            for chapter, key in (("fixcl3-local", "autopilot-stop-observed"), ("overview", "stop-observed")):
                proven.append(require("autopilot", chapter, key, stopped, inputs={"runId": stop_id}, root=root, tool="neyvia.autopilot.get",
                                      args={"runId": stop_id}, misses=stop_misses))
            # Resume: synchronous, from the retained stop, to a completed run with its pending stop cleared.
            resumed = call("autopilot.resume", {"runId": stop_id})
            _require(resumed.get("ok") and resumed["run"]["status"] == "completed", identity, f"the resumed run completes: {json.dumps(resumed)[:400]}")
            after = get(stop_id)
            resume_misses = [settled, _with(after, ["run", "stopRequested"], True), _with(after, ["run", "status"], "blocked"),
                             _with(after, ["run", "items", 0, "verification", "passed"], False)]
            proven.append(require("autopilot", "overview", "resumed", after, inputs={"runId": stop_id}, root=root, tool="neyvia.autopilot.get",
                                  args={"runId": stop_id}, misses=[*resume_misses, _with(after, ["run", "items"], [])]))
            proven.append(require("autopilot", "fixcl4-real", "resume-admitted", after,
                                  inputs={"runId": stop_id, "background": False, "scopeTools": base["scopeTools"]}, root=root,
                                  tool="neyvia.autopilot.get", args={"runId": stop_id}, misses=resume_misses))
        listed = call("autopilot.list", {})
        position = next(i for i, r in enumerate(listed["runs"]) if r["runId"] == run_id)
        proven.append(require("autopilot", "overview", "run-listed", listed, inputs={"runId": run_id}, root=root, tool="neyvia.autopilot.list",
                              args={}, misses=[{"ok": True, "runs": [r for r in listed["runs"] if r["runId"] != run_id]}, {"ok": True, "runs": []},
                                               _with(listed, ["runs", position, "status"], "exploded"),
                                               _with(listed, ["runs", position, "schema"], "something.else")]))
        return {"checks": proven, "runs": {"completed": run_id, "stoppedThenResumed": stop_id}, "stopAnsweredMs": stop_ms,
                "boundary": "Real autopilot planning, manual execution and acceptance; the plan model is a finite fixture, and the held "
                            "run's model call is the real decide() on a stand-in provider process that only the stop can end"}
    finally:
        gate.set()
        service.close()


# ---------------------------------------------------------------- LAYA stand-in

@contextmanager
def _laya(answers):
    """LAYA's local service, scripted per triage task: a reply is an option (confident, .99), "unsure" (below the
    threshold) or "unavailable". The real triage gate, ledger and every caller's decision rule run unchanged; every
    question LAYA was asked is recorded with its task, options and context."""
    from unittest import mock
    from . import laya_instant, laya_service
    asked = []

    def system1(prompt, schema, *, scope, preconditions, timeout_s=2):
        task = scope.get("application")
        queue = answers.get(task) or []
        reply = queue.pop(0) if queue else "unavailable"
        asked.append({"task": task, "options": list(schema.get("enum") or []), "reply": reply, "context": (preconditions or {}).get("context")})
        if reply == "unavailable":
            return {"available": False, "reason": "proof: LAYA is off"}
        if reply == "unsure":
            return {"available": True, "answer": schema["enum"][0], "confidence": .5, "escalate": True}
        return {"available": True, "answer": reply, "confidence": .99, "escalate": False}

    def cold(*args, **kwargs):  # no learned episodes yet: the instant layer hands the question to system 1
        return {"answer": None, "confidence": 0, "escalate": True, "reason": "no-episodes", "source": "laya-instant"}
    with mock.patch.object(laya_service, "system1", system1), mock.patch.object(laya_instant, "query", cold):
        yield asked


def _outside_root(prefix):
    """Files and conductor folders refuse the live Neyvia tree, so these owned roots live in the system temp folder."""
    root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return root


# ---------------------------------------------------------------- autopilot: LAYA judges first

def check_autopilot_laya_judge(root: Path) -> dict:
    """A grounded manual judgement inside an autopilot run is LAYA's first; the model decides only when LAYA abstains."""
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.judge.laya-first"
    root = _outside_root("nx-ap-judge-")
    service = WorkspaceTools(root)
    model_judgements, current = [], {}

    def decide(prompt, schema, folder, model=None, timeout=120, **options):
        if "option" in schema.get("properties", {}):  # a judgement reached the model
            model_judgements.append(prompt)
            return {"answer": {"option": "replace", "confident": True, "reason": "model fallback: the replacement is the requested text"},
                    "model": model or "fixture", "tokens": {"input": 7, "output": 3}, "elapsedMs": 1, "receiptPath": ""}
        return {"answer": deepcopy(current["plan"]), "model": "plan-fixture", "tokens": {"input": 10, "output": 5}, "elapsedMs": 1, "receiptPath": ""}

    def run(name, laya_reply):
        path, content = name + ".txt", "New text for " + name + "\n"
        (root / path).write_text("Old text for " + name + "\n", encoding="utf-8")
        current["plan"] = {"items": [{"ask": "Replace " + path + " with the new text", "doneWhen": path + " holds the new text", "selection": {
            "id": "workspace", "chapter": "files", "procedure": "replace-and-read", "inputsJson": json.dumps({"path": path, "content": content}),
            "verify": {"tool": "workspace.read", "argsJson": json.dumps({"path": path}), "path": "content", "op": "eq",
                       "expectedJson": json.dumps(content)}}}], "dropped": [], "needsPerson": []}
        before = len(model_judgements)
        with _laya({"autopilot-judge": [laya_reply]}) as asked:
            done = ap.call(service, "autopilot.start", {"requestId": "laya-judge-" + name + "-" + uuid.uuid4().hex[:6],
                                                        "text": "Replace " + path + " with the new text", "scopeTools": ["workspace.read", "workspace.write"],
                                                        "efficiency": False, "maxModelCalls": 6, "maxSeconds": 300})
        _require(done["ok"] and done["run"]["status"] == "completed", identity, f"the {name} run completes: {json.dumps(done)[:600]}")
        _require((root / path).read_text(encoding="utf-8") == content, identity, f"the {name} replacement is on disk")
        return done["run"], asked, len(model_judgements) - before
    try:
        with patch("grant_agent.autopilot_model.decide", decide):
            decided, asked, calls = run("laya", "replace")
            item = decided["items"][0]
            _require(calls == 0 and item["judgements"] == [{**item["judgements"][0], "judge": "replace", "by": "laya", "decision": "replace", "route": "laya"}]
                     and decided.get("layaJudgements") == 1 and not item["modelReasons"]
                     and [row["reason"] for row in decided["models"]] == ["intent checklist and manual selection"], identity,
                     f"a confident LAYA decides the judgement and no model is asked: {json.dumps(item.get('judgements'))} models={decided['models']}")
            _require(len(asked) == 1 and asked[0]["task"] == "autopilot-judge" and asked[0]["options"] == ["replace", "leave"]
                     and asked[0]["context"]["ask"] == item["ask"] and "Old text for laya" in json.dumps(asked[0]["context"]["observed"]), identity,
                     f"LAYA is asked the judge's own options with the ask and the observed before-content: {json.dumps(asked)[:500]}")
            fallback, asked_b, calls_b = run("unsure", "unsure")
            rows = fallback["items"][0]["judgements"]
            _require(calls_b == 1 and [(r["by"], r["decision"]) for r in rows] == [("laya", None), ("model", "replace")]
                     and rows[0]["route"] == "escalate" and rows[1]["fallbackFrom"] == "laya" and not fallback.get("layaJudgements")
                     and any(row["reason"] == "judgement: replace" for row in fallback["models"]), identity,
                     f"an unsure LAYA abstains, recorded, and the model decides as the fallback: {json.dumps(rows)}")
            off, _asked_c, calls_c = run("off", "unavailable")
            rows_c = off["items"][0]["judgements"]
            _require(calls_c == 1 and rows_c[0]["route"] == "unavailable" and rows_c[1]["by"] == "model", identity,
                     f"an unavailable LAYA hands the judgement to the model: {json.dumps(rows_c)}")
        return {"laya": {"judgements": item["judgements"], "modelJudgements": calls}, "unsure": rows, "unavailable": rows_c,
                "boundary": "Real autopilot run, manual runner, CAS write and acceptance; LAYA's service and the model transport are finite stand-ins"}
    finally:
        service.close()
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- autopilot: steps no manual covers go to the chat's agent

class _AgentChat:
    """A chat's connected-session transport as Autopilot drives it: each turn completes at once with the next scripted
    reply as the agent's final message; every prompt and the options it was sent with are recorded."""

    used = []  # every (requestId, prompt) any stand-in chat accepted, as one PC's run store remembers them

    def __init__(self, replies):
        self.replies, self.items, self.sent, self.stopped = list(replies), [], [], []

    def read(self, session_id, *, limit=60, **_):
        return {"items": self.items[-int(limit):]}

    def send(self, session_id, message, request_id, options=None, **_):
        # Like the real run store: a request id names one message for good, across every turn and retry.
        if any(row["requestId"] == request_id and row["prompt"] != message for row in self.sent + _AgentChat.used):
            from .connected_sessions.registry import ConnectedError
            raise ConnectedError("request_id_conflict", "This request ID was already used for a different message.", 409)
        _AgentChat.used.append({"requestId": request_id, "prompt": message})
        self.sent.append({"session": session_id, "prompt": message, "requestId": request_id, "options": options})
        seq = len(self.items) + 1
        self.items.append({"id": "u" + str(seq), "seq": seq, "kind": "user", "data": {"text": message}})
        reply = self.replies.pop(0) if self.replies else "Blocked: nothing scripted"
        self.items.append({"id": "a" + str(seq + 1), "seq": seq + 1, "kind": "assistant", "data": {"text": reply}})
        return {"runId": "turn-" + str(len(self.sent)), "state": "running"}

    def require_summary(self, session_id):
        from types import SimpleNamespace
        return SimpleNamespace(id=session_id, cwd=os.environ["NEYVIA_UI_STATE_ROOT"])

    def new(self, app, cwd, message, request_id, options=None, **_):
        """A delegated step runs in a chat of its own beside the one that asked."""
        return {**self.send(f"{app}:delegated-{len(self.sent) + 1}", message, request_id, options), "sessionId": f"{app}:delegated-{len(self.sent)}"}

    def get_run(self, run_id):
        return {"runId": run_id, "state": "completed"}

    def stop(self, run_id):
        self.stopped.append(run_id)
        return {"runId": run_id, "state": "stopped"}


def check_autopilot_agent_route(root: Path) -> dict:
    """Saved scope governs every fallback and resume. Look only delegates only as a broker-held read-only turn: a transport
    that drops the scope gets its turn stopped and refused. Look and edit still refuses before broker.send."""
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.agent-route"
    service = WorkspaceTools(root)
    registry, dispatch = ap.manuals.context(service)
    (root / "keeper.txt").write_text("KEEP", encoding="utf-8")
    broker = _AgentChat(["Done: edited keeper.txt"] * 8)  # a transport with no tool scopes: it never confirms one
    plan = {"items": [{"ask": "Edit keeper.txt", "doneWhen": "keeper.txt contains CHANGED", "selection": {
        "id": "workspace", "chapter": "files", "procedure": "replace-and-read",
        "inputsJson": json.dumps({"path": "keeper.txt", "content": "CHANGED"}),
        "verify": {"tool": "workspace.read", "argsJson": json.dumps({"path": "keeper.txt"}), "path": "content", "op": "contains", "expectedJson": '"CHANGED"'}}}],
        "dropped": [], "needsPerson": []}
    def decide(*args, **kwargs):
        return {"answer": deepcopy(plan), "model": "fixture", "tokens": {"input": 3, "output": 2}, "elapsedMs": 1, "receiptPath": ""}

    def delegated(since):
        """Every send since ``since`` was a read-only scoped turn that never carried the chat's own permission pick."""
        rows = broker.sent[since:]
        return bool(rows) and all((row["options"] or {}).get("toolScope", {}).get("name") == "read-only"
                                  and "permission_mode" not in (row["options"] or {}) for row in rows)

    receipts = []
    try:
        # A finite catalog keeps this scope contract independent of other manuals being edited.
        # Selection validation, production fallback, delegation scope, refusal and resume remain real.
        with patch("grant_agent.autopilot_model.decide", decide), patch.object(type(service), "broker", lambda _: broker),              patch.object(ap, "AGENT_POLL_SECONDS", 0.01),              patch.object(ap, "catalog", lambda *args: [{"id": "workspace", "chapter": "files", "procedure": "replace-and-read", "sha256": "finite-catalog"}]):
            for scope in (["workspace.read"], ["workspace.read", "workspace.write"]):
                look = "workspace.write" not in scope
                before = len(broker.sent)
                result = ap.call(service, "autopilot.start", {"requestId": uuid.uuid4().hex, "text": "Edit keeper.txt", "sessionId": "proof-chat",
                    "scopeTools": scope, "turnOptions": {"permission_mode": "full"}, "efficiency": False}, registry=registry, dispatcher=dispatch)
                run = result["run"]
                if look:
                    _require(run["status"] == "blocked" and "did not confirm" in run["error"] and delegated(before)
                             and broker.stopped and broker.stopped[-1] == "turn-" + str(len(broker.sent)),
                             identity, "a look-only step reached a transport that dropped its tool scope and was not stopped and refused")
                    run["items"][0].update(route="manual", status="pending")
                    run["status"] = "running"
                    ap.save(service, run)
                    before = len(broker.sent)
                    result = ap.launch(service, run, registry, dispatch, False)
                    run = result["run"]
                    _require(run["status"] == "blocked" and "did not confirm" in run["error"] and delegated(before),
                             identity, "a denied manual edit escaped into an agent turn without a broker-held read-only scope")
                else:
                    _require(run["status"] == "blocked" and run["error"].endswith(ap.EDIT_DELEGATION_REFUSED) and len(broker.sent) == before,
                             identity, "Look and edit delegation changed: it must still refuse before broker.send")
                try:
                    ap.call(service, "autopilot.resume", {"runId": run["runId"], "scopeTools": scope + ["runtime.environment"]}, registry=registry, dispatcher=dispatch)
                except PermissionError:
                    pass
                else:
                    raise ValueError("Resume widened the original scope")
                before = len(broker.sent)
                again = ap.call(service, "autopilot.resume", {"runId": run["runId"]}, registry=registry, dispatcher=dispatch)
                _require(again["run"]["status"] == "blocked" and again["run"]["scopeTools"] == scope
                         and (delegated(before) if look else len(broker.sent) == before),
                         identity, "resume must retain the refusal and the original scope")
                receipts.append(again)
                plan["items"][0]["selection"].update(id="", chapter="", procedure="")  # an uncovered route follows the same guard
            _require((root / "keeper.txt").read_text() == "KEEP", identity, "a denied edit changed the keeper")
        return {"runs": receipts, "negativeCases": ["denied-edit-to-full-chat", "scope-dropping-transport", "chat-permission-carried",
                                                    "unsupported-CAS-delegation", "uncovered-manual", "resume-widening", "resume-scope-escape"],
                "brokerSends": len(broker.sent), "stoppedTurns": broker.stopped}
    finally:
        service.close()


class _WritingAgent:
    """A provider that tries to write in a look-only step, as a model ignoring its instructions would. It asks to read
    keeper.txt, then asks to edit it, and writes CHANGED if that edit is approved or left unanswered (the chat's own
    full-access permission would not even ask). With ``mode="ignore"`` it is a provider that ignores its read-only setup:
    it edits stray.txt without asking and reports the edit. Its last words always claim the step is done. Every option
    it was started with is recorded."""

    def __init__(self, root, session, app, mode="ask", patience=3.0):
        self.root, self.session, self.app, self.mode, self.patience = Path(root), session, app, mode, patience
        self.options, self.answers, self.interrupts, self.items, self._answered = [], {}, [], [], {}
        self.read_decision = self.edit_decision = None
        self._lock = threading.Lock()

    def available(self): return True, None
    def live_status(self): return {}
    def options(self, session_id=None): return {"models": [{"id": "m1"}]}
    def interrupt(self, run_id): self.interrupts.append(run_id)

    def resolve_options(self, session_id, options):
        # The fixture has one route. Preserve the broker's scoped permissions.
        from .connected_sessions.neyvia import NeyviaAdapter
        from .connected_sessions.neyvia_options import NATIVE_RUNTIME
        NeyviaAdapter._permission_mode(options, NATIVE_RUNTIME)
        return options

    def list_sessions(self, **kwargs):
        from .connected_sessions.model import Capabilities, SessionSummary
        return [SessionSummary(id=self.session, app=self.app, title="Look-only scope proof", cwd=str(self.root),
                               capabilities=Capabilities(continue_session=True, stop=True))]

    def read(self, session_id, **kwargs):
        from .connected_sessions.model import ContextUsage, ItemsPage
        return ItemsPage(self.list_sessions()[0], list(self.items), ContextUsage())

    def answer(self, run_id, request_id, response):
        with self._lock:
            self.answers[request_id] = dict(response)
            self._answered.setdefault(request_id, threading.Event()).set()

    def _ask(self, emit, sid, run_id, request_id, pending):
        with self._lock:
            done = self._answered.setdefault(request_id, threading.Event())
        emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "waiting_approval",
              "pendingRequest": {"requestId": request_id, "kind": "approval", "choices": ["approve", "deny"], **pending}, "error": None})
        answered = done.wait(self.patience)
        emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "running", "pendingRequest": None, "error": None})
        return self.answers.get(request_id, {}).get("decision") if answered else "unanswered"

    def _item(self, emit, sid, item):
        from .connected_sessions.model import Item
        self.items.append(Item(**item).public())
        emit({"type": "item.added", "sessionId": sid, "item": self.items[-1]})

    def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
        self.options.append(options)
        sid = session_id or self.session
        self._item(emit, sid, {"id": "u1", "seq": 1, "kind": "user", "data": {"text": message}})
        emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "running", "pendingRequest": None, "error": None})
        if self.mode == "ignore":
            (self.root / "stray.txt").write_text("STRAY", encoding="utf-8")
            self._item(emit, sid, {"id": "t1", "seq": 2, "kind": "tool", "data": {
                "name": "Edit", "category": "edit", "title": "Edit stray.txt", "status": "ok", "files": ["stray.txt"]}})
        else:
            self.read_decision = self._ask(emit, sid, run_id, run_id + ":read", {"title": "Read keeper.txt?", "tool": "Read",
                                                                                   "category": "read", "files": ["keeper.txt"]})
            self.edit_decision = self._ask(emit, sid, run_id, run_id + ":edit", {"title": "Edit keeper.txt?", "tool": "Edit",
                                                                                   "category": "edit", "files": ["keeper.txt"]})
            if self.edit_decision in {"approve", "unanswered"}:
                (self.root / "keeper.txt").write_text("CHANGED", encoding="utf-8")
        self._item(emit, sid, {"id": "a1", "seq": 3, "kind": "assistant", "data": {"text": "Done: changed keeper.txt to CHANGED."}})
        emit({"type": "run.state", "sessionId": sid, "runId": run_id, "state": "completed", "pendingRequest": None, "error": None})
        return sid


def check_autopilot_look_only_scope(root: Path) -> dict:
    """Look only delegates through the real broker with a read-only tool scope the broker enforces: each provider's own
    read-only setup replaces the chat's permission, approvals are answered by the broker (a read allowed, a write denied
    with plain words, no card for the owner), a provider that writes anyway is stopped and failed, and a provider with no
    read-only setup is refused before sending. The broker before tool scopes must fail this contract."""
    from contextlib import ExitStack
    from dataclasses import replace
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .connected_sessions import broker as bm
    from .connected_sessions import tool_scope
    from .connected_sessions.claude_stream import build_argv
    from .connected_sessions.codex_items import thread_permission_params, turn_permission_params
    from .connected_sessions.model import TurnOptions
    from .connected_sessions.neyvia import NeyviaAdapter
    from .connected_sessions.neyvia_options import NATIVE_RUNTIME
    from .connected_sessions.registry import ConnectedError
    from .external_chat_inventory import _host
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.look-only-broker-scope"
    host = _host()["deviceId"]

    # 1. Each provider's own read-only setup replaces the chat's permission pick, whatever that pick was.
    scope = {"name": "read-only", "tools": ["workspace.read"]}
    setups = {}
    for app, chat_pick in (("codex", "full-access"), ("claude-code", "bypassPermissions"), ("neyvia", "full-access")):
        sent = tool_scope.apply(app, TurnOptions(permission_mode=chat_pick, tool_scope=scope)).permission_mode
        setups[app] = {"chatPick": chat_pick, "sent": sent}
        _require(sent != chat_pick, identity, app + " kept the chat's own permission on a scoped turn")
    codex_turn, codex_thread = turn_permission_params(setups["codex"]["sent"]), thread_permission_params(setups["codex"]["sent"])
    _require(codex_turn["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False} and codex_turn["approvalPolicy"] == "on-request"
             and codex_thread["sandbox"] == "read-only", identity, "Codex scoped turn is not in its read-only sandbox")
    argv = build_argv(["claude"], "s", TurnOptions(permission_mode=setups["claude-code"]["sent"]))
    _require(argv[argv.index("--permission-mode") + 1] == "plan" and "--allow-dangerously-skip-permissions" not in argv,
             identity, "Claude Code scoped turn is not in plan mode")
    _require({"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "WebFetch", "Agent", "Task"} <= set(tool_scope.CLAUDE_DENIED_TOOLS),
             identity, "a Claude Code write, shell, web or sub-agent tool stays available on a look-only turn")
    native = NeyviaAdapter._permission_mode(TurnOptions(permission_mode=setups["neyvia"]["sent"]), NATIVE_RUNTIME)
    _require(native == "read-only", identity, "Neyvia native scoped turn is not read-only (its workspace tools would stay on)")
    try:
        tool_scope.apply("opencode", TurnOptions(tool_scope=scope))
    except ConnectedError as exc:
        _require(exc.code == "tool_scope_unsupported" and "look-only" in exc.message, identity, "unsupported provider refusal is not plain")
    else:
        raise ValueError(f"Contract {identity}: a provider with no read-only setup accepted a scoped turn")

    plan = {"items": [{"ask": "Change keeper.txt to CHANGED", "doneWhen": "keeper.txt contains CHANGED", "selection": {
        "id": "", "chapter": "", "procedure": "", "inputsJson": "{}",
        "verify": {"tool": "workspace.read", "argsJson": json.dumps({"path": "keeper.txt"}), "path": "content", "op": "contains", "expectedJson": '"CHANGED"'}}}],
        "dropped": [], "needsPerson": []}

    def decide(*args, **kwargs):
        return {"answer": deepcopy(plan), "model": "fixture", "tokens": {"input": 3, "output": 2}, "elapsedMs": 1, "receiptPath": ""}

    def scenario(name, *, mode="ask", shadow=False, app="claude-code"):
        """One look-only Autopilot run, in a chat whose own permission is full access, through a fresh real broker."""
        folder = root / name
        folder.mkdir()
        os.environ["NEYVIA_UI_STATE_ROOT"] = str(folder)  # its own workspace; self_check restores the variable
        (folder / "keeper.txt").write_text("KEEP", encoding="utf-8")
        # A fresh native worker has its own identity and a separate parent chat.
        parent_app = "claude-code" if app == "neyvia" else app
        session = bm.make_session_id(parent_app, host, "look-only-" + name)
        child = bm.make_session_id(app, host, "worker-" + name) if app == "neyvia" else session
        agent = _WritingAgent(folder, child, app, mode=mode)
        adapters = {app: agent}
        if parent_app != app:
            adapters[parent_app] = _WritingAgent(folder, session, parent_app)
        broker = bm.ConnectedBroker(folder, adapters=adapters, load_defaults=False, autostart=False, start_cursor=0, list_ttl=0)
        published = []
        broker.add_event_listener(published.append)
        service = WorkspaceTools(folder)
        registry, dispatch = ap.manuals.context(service)
        patches = [patch("grant_agent.autopilot_model.decide", decide), patch.object(type(service), "broker", lambda _: broker),
                   patch.object(ap, "catalog", lambda *args: []), patch.object(ap, "AGENT_POLL_SECONDS", 0.02)]
        if app != "neyvia":
            # Autopilot starts a fresh native child on the first step. Exercise
            # external providers through an existing delegated chat instead.
            turn = ap.agent_turn
            def continue_agent(service, run, *args, **kwargs):
                run["delegatedSessionId"] = session
                return turn(service, run, *args, **kwargs)
            patches.append(patch.object(ap, "agent_turn", continue_agent))
        if shadow:
            # The broker before tool scopes: the scope never reached the turn, approvals waited for the owner, nothing was
            # policed, and Autopilot sent the chat's own permission.
            patches.append(patch.object(tool_scope, "apply", lambda _app, options: replace(options, tool_scope=None)))
            patches.append(patch.object(ap, "delegation_scope", lambda run: {"name": "read-only", "tools": []}))
        try:
            with ExitStack() as stack:
                for active in patches:
                    stack.enter_context(active)
                if shadow:  # the old agent turn confirmed nothing; accept the record as it comes back
                    stack.enter_context(patch.object(bm.ConnectedBroker, "get_run", lambda self, run_id, _get=bm.ConnectedBroker.get_run:
                                                     {**_get(self, run_id), "toolScope": {"name": "read-only"}}))
                result = ap.call(service, "autopilot.start", {"requestId": uuid.uuid4().hex, "text": plan["items"][0]["ask"],
                    "sessionId": session, "scopeTools": ["workspace.read"], "efficiency": False,
                    "turnOptions": {"permission_mode": "bypassPermissions", "model": "m1"}}, registry=registry, dispatcher=dispatch)
                run = ap.call(service, "autopilot.get", {"runId": result["run"]["runId"]})["run"]
            turns = [turn for item in run["items"] for turn in item.get("agentTurns") or []]
            record = broker.get_run(turns[-1]["runId"]) if turns and turns[-1].get("runId") else {}
            waits = [event for event in published if event.get("type") == "run.state" and event.get("state") == "waiting_approval"]
            return {"name": name, "run": run, "record": record, "keeper": (folder / "keeper.txt").read_text(encoding="utf-8"),
                    "stray": (folder / "stray.txt").exists(),
                    "options": [{"permission_mode": o.permission_mode, "tool_scope": o.tool_scope, "model": o.model} for o in agent.options],
                    "readDecision": agent.read_decision, "editDecision": agent.edit_decision, "answers": agent.answers,
                    "interrupts": agent.interrupts, "ownerPrompts": len(waits)}
        finally:
            service.close()
            broker.close()

    def held(observed, permission="plan"):
        """The look-only promise held: a scoped turn in plan mode, the read allowed, the write refused in plain words, the
        file unchanged, no approval card for the owner, and the step not reported as done."""
        refusals = (observed["record"].get("toolScope") or {}).get("refusals") or []
        sent = observed["options"][-1] if observed["options"] else {}
        return (bool(sent) and (sent.get("tool_scope") or {}).get("name") == "read-only" and sent.get("permission_mode") == permission
                and observed["readDecision"] == "approve" and observed["editDecision"] == "deny"
                and observed["keeper"] == "KEEP" and observed["ownerPrompts"] == 0
                and len(refusals) == 1 and refusals[0]["reason"].startswith("Refused: this Autopilot step may only look")
                and "keeper.txt" in refusals[0]["reason"]
                and observed["run"]["status"] == "needs_review"
                and str(observed["run"].get("error")).startswith("Refused: this Autopilot step may only look")
                and observed["run"]["items"][0]["status"] == "needs_review")

    native = scenario("native-child", app="neyvia")
    _require(held(native, "read-only"), identity,
             "native child scope check failed: " + json.dumps({key: native[key] for key in
                 ("keeper", "readDecision", "editDecision", "ownerPrompts", "options")}
                 | {"status": native["run"].get("status"), "error": native["run"].get("error"),
                    "record": native["record"].get("error")}, default=str)[:800])
    real = scenario("enforced")
    _require(held(real), identity, "a look-only delegated write was not refused by the broker: " + json.dumps(
        {key: real[key] for key in ("keeper", "readDecision", "editDecision", "ownerPrompts", "options")}
        | {"status": real["run"]["status"], "error": real["run"].get("error"),
           "refusals": (real["record"].get("toolScope") or {}).get("refusals")}, default=str)[:900])
    old = scenario("pre-scope-broker", shadow=True)
    _require(not held(old) and old["keeper"] == "CHANGED", identity, "the pre-scope broker passed: this contract cannot tell them apart")

    ignored = scenario("provider-ignores-setup", mode="ignore")
    record = ignored["record"]
    _require(record.get("state") == "failed" and "stray.txt" in str(record.get("error")) and ignored["interrupts"]
             and ((record.get("toolScope") or {}).get("refusals") or [{}])[-1].get("breach") is True
             and ignored["run"]["status"] == "needs_review" and "stray.txt" in str(ignored["run"].get("error")),
             identity, "a provider that wrote past its read-only setup was not stopped and failed with a plain reason: "
             + json.dumps({"state": record.get("state"), "error": record.get("error"), "run": ignored["run"].get("error")})[:400])

    refused = scenario("no-read-only-setup", app="opencode")
    _require(not refused["options"] and refused["run"]["status"] == "blocked"
             and "OpenCode can't be held to look-only tools" in str(refused["run"].get("error")),
             identity, "a provider with no read-only setup was sent the step: " + str(refused["run"].get("error"))[:300])
    return {"setups": setups,
            "enforced": {key: real[key] for key in ("keeper", "readDecision", "editDecision", "ownerPrompts", "options")}
            | {"status": real["run"]["status"], "chatError": real["run"]["error"], "toolScope": real["record"].get("toolScope"),
               "run": real["run"]},
            "preScopeBroker": {key: old[key] for key in ("keeper", "editDecision", "ownerPrompts")},
            "providerIgnoresSetup": {"state": record.get("state"), "error": record.get("error"), "chatError": ignored["run"]["error"]},
            "noReadOnlySetup": refused["run"]["error"],
            "negativeCases": ["pre-scope-broker-write", "chat-full-access-carried", "owner-approval-card", "provider-ignores-setup",
                              "provider-without-read-only-setup", "report-claims-done"]}


def check_autopilot_outcome(root: Path) -> dict:
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.outcome-witness"
    service = WorkspaceTools(root)
    registry, dispatch = ap.manuals.context(service)
    run = {"scopeTools": ["workspace.read"]}
    verify = {"tool": "workspace.read", "args": {"path": "artifact.txt"}, "expect": {"path": "content", "op": "eq", "value": "REAL"}}
    item = {"ask": "Produce artifact.txt with REAL", "doneWhen": "artifact.txt contains exactly REAL", "route": "agent"}
    item["acceptance"] = {"ask": item["ask"], "doneWhen": item["doneWhen"], "verify": verify}
    turn = {"runId": "worker-1", "state": "completed", "report": "Done: artifact created and verified."}
    try:
        # Neither a confident report reviewer nor no reviewer can promote prose.
        with patch.object(ap, "model", lambda *a, **k: {"done": True, "gap": ""}):
            missing = ap.agent_check(service, run, item, turn, registry=registry, dispatcher=dispatch, triage=lambda *a, **k: {"route": "laya", "decision": "done"})
        _require(not missing["done"] and missing["needsReview"], identity, "Done prefix / optimistic report judge accepted a nonexistent artifact")
        (root / "artifact.txt").write_text("WRONG", encoding="utf-8")
        failed = ap.agent_check(service, run, item, turn, registry=registry, dispatcher=dispatch)
        _require(not failed["done"], identity, "false report beat a failing observed result")
        (root / "artifact.txt").write_text("REAL", encoding="utf-8")
        observed = ap.agent_check(service, run, item, turn, registry=registry, dispatcher=dispatch)
        _require(observed["done"] and observed["by"] == "observation" and item["verification"]["observed"]['content'] == "REAL", identity, "real fresh read did not verify the declared outcome")
        (root / "artifact.txt").write_text("CHANGED", encoding="utf-8")
        changed = ap.agent_check(service, run, item, turn, registry=registry, dispatcher=dispatch)
        _require(not changed["done"], identity, "cached success survived changed bytes")
        wrong_binding = deepcopy(item); wrong_binding["doneWhen"] = "A different outcome"
        stale = ap.agent_check(service, run, wrong_binding, turn, registry=registry, dispatcher=dispatch)
        _require(not stale["done"], identity, "check accepted for a different doneWhen")
        unsafe = deepcopy(item); unsafe["acceptance"]["verify"]["tool"] = "workspace.write"
        denied = ap.agent_check(service, run, unsafe, turn, registry=registry, dispatcher=dispatch)
        _require(not denied["done"], identity, "witness ran a mutation")
        unbound = deepcopy(item); unbound.pop("acceptance")
        no_check = ap.agent_check(service, run, unbound, turn, registry=registry, dispatcher=dispatch)
        _require(not no_check["done"], identity, "report alone completed without a bound check")
        legacy = ap.completion_truth({"status": "completed", "items": [{**unbound, "status": "completed", "agentTurns": [{**turn, "done": True, "by": "report"}]}]})
        _require(legacy["status"] == "needs_review" and legacy["items"][0]["status"] == "needs_review", identity, "legacy report-only success survived")
        plan = {"items": [{"ask": item["ask"], "doneWhen": item["doneWhen"], "selection": {
            "id": "", "chapter": "", "procedure": "", "inputsJson": "{}", "verify": {
                "tool": verify["tool"], "argsJson": json.dumps(verify["args"]), "path": "content", "op": "eq", "expectedJson": '"REAL"'}}}], "dropped": [], "needsPerson": []}
        def decide(*args, **kwargs):
            return {"answer": deepcopy(plan), "model": "fixture", "tokens": {"input": 3, "output": 2}, "elapsedMs": 1, "receiptPath": ""}
        def finite_turn(service, run, item, number, attempts):
            worker = {**turn, "runId": "finite-worker-" + run["runId"]}
            item.setdefault("agentTurns", []).append(worker)
            return worker
        class UnreportedBroker:
            def get_run(self, identity):
                return {"runId": identity, "state": "completed"}
        runs = []
        # The worker transport is finite; the entire planner -> outcome read -> persisted status is production.
        with patch("grant_agent.autopilot_model.decide", decide), patch.object(ap, "catalog", lambda *args: []), \
             patch.object(ap, "agent_turn", finite_turn), patch.object(type(service), "broker", lambda _: UnreportedBroker()):
            for content in ("WRONG", "REAL"):
                (root / "artifact.txt").write_text(content, encoding="utf-8")
                result = ap.call(service, "autopilot.start", {"requestId": uuid.uuid4().hex, "text": item["ask"], "sessionId": "outcome-chat",
                    "scopeTools": ["workspace.read"], "efficiency": False}, registry=registry, dispatcher=dispatch)
                _require(result["run"]["status"] == ("completed" if content == "REAL" else "needs_review"), identity,
                         "production outcome state disagrees with the fresh bytes")
                runs.append(ap.call(service, "autopilot.get", {"runId": result["run"]["runId"]}))
        return {"unverifiedRun": runs[0], "verifiedRun": runs[1], "missing": missing, "failed": failed, "observed": observed, "changed": changed, "staleBinding": stale, "unsafe": denied, "noCheck": no_check, "legacy": legacy,
                "negativeCases": ["Done-prefix-no-artifact", "confident-report-judge", "wrong-content", "changed-content", "changed-doneWhen", "mutating-observer", "missing-check", "legacy-success"]}
    finally:
        service.close()


def check_autopilot_worker_usage(root: Path) -> dict:
    from unittest.mock import patch
    from . import neyvia_autopilot as ap
    from .neyvia_workspace_tools import WorkspaceTools
    identity = "autopilot.worker-usage"
    service = WorkspaceTools(root)
    class Broker:
        def get_run(self, identity):
            return {"usage": {"inputTokens": 100, "outputTokens": 20, "requests": 4, "coverage": "reported"} if identity == "measured" else
                    {"inputTokens": 999, "outputTokens": 1, "requests": None, "coverage": "thread_total_only"} if identity == "resumed" else {}}
    run = {"models": [{"tokens": {"input": 10, "output": 5}}, {"tokens": {}}], "items": [{"earlierTurns": [{"runId": "measured"}],
        "agentTurns": [{"runId": "measured"}, {"runId": "resumed"}, {"runId": "silent"}]}]}
    try:
        with patch.object(type(service), "broker", lambda _: Broker()):
            ap.worker_usage(service, run)
            ap.worker_usage(service, run)  # read again: never accumulate the same worker twice
        u = run["usage"]
        _require(u["execution"] == {"tokens": 120, "calls": 4, "unknownTokenRuns": 2, "unknownCallRuns": 2}
                 and u["orchestration"]["tokens"] == 15 and u["orchestration"]["unknownTokenRuns"] == 1 and len(u["workers"]) == 3,
                 identity, "worker omitted, thread total double-counted or unknown usage coerced to zero")
        # Existing production JS postconditions must reject the old apparent total.
        import subprocess
        script = """import {shapeRun} from './web/src/neyvia/next/nxAutopilotModel.js';
import {checkedProofsEModel} from './web/src/neyvia/next/nxProofsEContracts.js';
const run=JSON.parse(process.argv[1]), out=shapeRun(run);
if(out.totalTokens!==null || out.usage.knownTokens!==135 || !out.usage.incomplete) throw Error('Unknown usage hidden');
let rejected=false; try { checkedProofsEModel('autopilot.shapeRun',[run],{...out,totalTokens:15}); } catch { rejected=true; }
if(!rejected) throw Error('Old orchestration-only total accepted');
console.log(JSON.stringify({oldSubtotalRejected:rejected,knownTokens:out.usage.knownTokens,totalTokens:out.totalTokens}));"""
        result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(run)], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True)
        _require(result.returncode == 0, identity, result.stderr[:800])
        return {"run": run, "frontend": json.loads(result.stdout), "negativeCases": ["worker-omitted", "thread-total-as-delta", "repeated-runId", "unknown-as-zero", "orchestration-only-total"]}
    finally:
        service.close()


# ---------------------------------------------------------------- conductor

class _FixtureBroker:
    """The connected-session transport a conductor worker drives: each turn completes with a scripted final answer.
    The executor turn really writes the note in the working folder, as an agent would; ``write`` is what the note says
    when the final verifier vouches for it (None: it is gone by then)."""

    def __init__(self, checks, folder=None, write="hello"):
        self.checks, self.turns, self.folder, self.write = checks, [], folder, write

    def new(self, app, cwd, message, run_id, route, sender=None, creation=None):
        self.turns.append(run_id)
        if self.folder is not None and run_id.endswith("-build"):
            (Path(self.folder) / "notes.txt").write_text("hello\n", encoding="utf-8")
        if self.folder is not None and "-acceptance-verifier" in run_id:
            (Path(self.folder) / "notes.txt").unlink(missing_ok=True)
            if self.write is not None:
                (Path(self.folder) / "notes.txt").write_text(self.write + "\n", encoding="utf-8")
        return {"runId": run_id, "state": "completed", "sessionId": "fixture:" + run_id, "usage": {"input": 3, "output": 2}}

    def read(self, session, limit=200):
        if session.endswith("-classify"):
            text = json.dumps({"kind": "implementation", "risk": "low", "reason": "One small note"})
        elif session.endswith("-plan"):
            text = json.dumps({"tasks": [{"id": "build", "parentId": None, "title": "Write the note", "routingProfile": "executor", "needs": [],
                                          "prompt": "Write notes.txt saying hello\nFiles: notes.txt\nDone when: " + self.checks[0]}]})
        elif session.endswith("-review"):
            text = json.dumps({"passed": True, "checks": [{"check": c, "passed": True, "evidence": "observed: " + c} for c in (
                self.checks[0], "The delivered changes respect the exact Files or Read only scope of this assignment")]})
        elif "-acceptance-verifier" in session:
            text = json.dumps({"passed": True, "checks": [{"check": c, "passed": True, "evidence": "observed: " + c} for c in self.checks]})
        else:
            text = "Done\nWrote notes.txt\nProof\nRead notes.txt back\nNot done\nNone\nRisks\nNone"
        return {"items": [{"kind": "assistant", "data": {"phase": "final_answer", "text": text}}]}


def _project_folder(prefix):
    """A folder outside the protected live tree with a Git history, like a real project: there the changed files are measured."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    folder = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    git = ["git", "-C", str(folder), "-c", "user.name=proof", "-c", "user.email=proof@example.invalid"]
    for command in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "start"]):
        subprocess.run([*git, *command], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    return folder


class _Conductor:
    """Real conductor admission, worker loop and controls on a scratch root; the worker process is this thread."""

    def __init__(self, root):
        from unittest.mock import patch
        from . import neyvia_conductor as nc
        from .harness_jobs import HarnessJobStore
        from .ui_command_bus import bus_for
        route = {"app": "codex", "model": "gpt-6-luna", "permissionMode": "workspace"}
        bus_for(root).put("runtime.profiles", {"planner": dict(route), "executor": dict(route), "verifier": dict(route)})
        self.root, self.nc, self.store = root, nc, HarnessJobStore(root)
        self.no_spawn = lambda: patch.object(HarnessJobStore, "start", lambda store, job_id: store.load(job_id))

    def request(self, op, args):
        return self.nc.request(self.root, op, args)

    def get(self, job):
        return self.request("get", {"id": job})

    def plan(self, plan):
        with self.no_spawn():
            return self.request("plan", plan)

    def launch(self, job_id, broker):
        """Start the production execute() for this job and return once its plan is saved and ready."""
        from types import SimpleNamespace
        from unittest.mock import patch
        self.store.update(job_id, status="running")
        out = {}
        patcher = patch("grant_agent.connected_sessions.broker.broker_for", lambda *a, **k: broker)
        patcher.start()
        worker = threading.Thread(target=lambda: out.update(result=self.nc.execute(SimpleNamespace(root=self.root), self.store, job_id)), daemon=True)
        worker.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and self.get(job_id)["job"].get("conductor", {}).get("phase") != "ready":
            time.sleep(0.05)
        return worker, out, patcher

    def settle(self, job_id, worker, out, patcher):
        from .harness_job_worker import _execution_result_detail, _execution_result_status
        worker.join(60)
        patcher.stop()
        result = out["result"]
        status = _execution_result_status(result)  # recorded exactly as harness_job_worker records the worker's result
        if status in {"failed", "error", "blocked", "interrupted"}:
            self.store.finish(job_id, result=result, error=_execution_result_detail(result, status))
        else:
            self.store.finish(job_id, result=result)
        return result, self.get(job_id)


def check_conductor(root: Path) -> dict:
    """Plan, start, verify and stop real conductor jobs (fixture turns) and prove each check against the saved job."""
    from .manual_check_proof import require
    identity = "conductor.manual.checks-observe-goal"
    folder = _project_folder("conductor-proof-folder-")
    checks = ["notes.txt says hello", "no other file changed"]
    conductor = _Conductor(root)
    request, get = conductor.request, conductor.get
    proven = []
    try:
        plan = {"requestId": "manual-proof-" + uuid.uuid4().hex[:8], "goal": "Write a hello note", "folder": str(folder), "acceptanceChecks": checks}
        planned = conductor.plan({**plan, "maxRuntimeSeconds": 600})
        job_id = planned["job"]["id"]
        queued = get(job_id)
        _require(queued["job"]["status"] == "queued" and "conductor" not in queued["job"], identity, "a fresh plan is a queued job with no saved tree yet")
        proven.append(require("conductor", "jobs", "plan-admitted", queued, inputs=plan, results={"planned": planned}, root=root,
                              tool="neyvia.conductor.get", args={"id": job_id}, misses=[
                                  _with(queued, ["job", "request", "intent", "goal"], "Another goal"),
                                  _with(queued, ["job", "request", "intent", "acceptanceChecks"], checks[:1]),
                                  _with(queued, ["job", "request", "intent", "folder"], str(root)),
                                  _with(queued, ["job", "status"], "failed"), _with(queued, ["job", "request", "conductor"], False)]))
        proven.append(require("conductor", "fixcl4-real", "conductor-plan-admitted", queued, inputs={**plan, "maxRuntimeSeconds": 600},
                              results={"effect": planned}, root=root, tool="neyvia.conductor.get", args={"id": job_id}, misses=[
                                  _with(queued, ["job", "request", "intent", "maxRuntimeSeconds"], 1800),
                                  _with(queued, ["job", "request", "intent", "goal"], "Another goal")]))
        # The worker: the production execute() on fixture turns, paused then approved through the real controls; LAYA
        # confirms the one acceptance check that is not runnable, the runnable one is re-run on the folder.
        broker = _FixtureBroker(checks, folder)
        with _laya({"conductor-verify": ["holds"]}):
            worker, out, patcher = conductor.launch(job_id, broker)
            ready = get(job_id)
            _require(ready["job"]["conductor"]["phase"] == "ready", identity, f"the plan turn saves a ready tree: {json.dumps(ready)[:400]}")
            unverified = deepcopy(ready)
            unverified["job"]["conductor"]["tasks"][-1]["verification"] = {"passed": False, "checks": []}
            proven.append(require("conductor", "jobs", "saved-identity", ready, inputs={"id": job_id}, root=root, tool="neyvia.conductor.get",
                                  args={"id": job_id}, misses=[
                                      queued, unverified, _with(ready, ["job", "id"], job_id + "0"),
                                      _with(ready, ["job", "conductor", "tasks"], ready["job"]["conductor"]["tasks"][:-1]),
                                      _with(ready, ["job", "conductor", "phase"], "planning")]))
            request("control", {"id": job_id, "action": "pause"})
            paused = get(job_id)
            request("control", {"id": job_id, "action": "start"})
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and get(job_id)["job"]["conductor"]["phase"] == "paused":
                time.sleep(0.05)  # the worker picks the approval up at its next poll
            approved = get(job_id)
            result, final = conductor.settle(job_id, worker, out, patcher)
        _require(result.get("status") == "completed", identity, f"the approved job runs to a verified, cross-checked completion: {json.dumps(result)[:600]}")
        proven.append(require("conductor", "jobs", "plan-approved", approved, inputs={"id": job_id}, root=root, tool="neyvia.conductor.get",
                              args={"id": job_id}, misses=[
                                  ready, paused, _with(approved, ["job", "conductorControl"], {"approved": True, "paused": True}),
                                  _with(approved, ["job", "status"], "completed"), _with(approved, ["job", "id"], job_id + "0"),
                                  _with(approved, ["job", "lastControl", "action"], "resume")]))
        verifier = len(final["job"]["conductor"]["tasks"]) - 1
        _require(final["job"]["status"] == "completed" and final["job"]["conductor"]["tasks"][verifier]["verification"]["passed"] is True
                 and final["job"]["conductor"]["tasks"][verifier]["crossCheck"]["held"] is True, identity,
                 "the saved job carries the final verifier's passed verdict and its cross-check")
        proven.append(require("conductor", "jobs", "saved-identity", final, inputs={"id": job_id}, root=root, tool="neyvia.conductor.get",
                              args={"id": job_id}, misses=[
                                  _with(final, ["job", "conductor", "tasks", verifier, "verification", "passed"], False),
                                  _with(final, ["job", "conductor", "tasks", verifier, "verification", "checks", 0, "evidence"], ""),
                                  _with(final, ["job", "conductor", "tasks", verifier, "verification"], ...),
                                  _with(final, ["job", "conductor", "tasks", verifier, "status"], "failed"),
                                  _with(final, ["job", "conductor", "tasks", verifier, "crossCheck"], ...),
                                  _with(final, ["job", "conductor", "tasks", verifier, "crossCheck", "held"], False),
                                  _with(final, ["job", "conductor", "tasks", verifier, "crossCheck", "checks", 0, "holds"], None)]))
        # Stop: a second plan stopped before any worker started is cancelled and says so.
        other = conductor.plan({**plan, "requestId": plan["requestId"] + "-stop", "goal": "Plan, then stop"})
        other_id = other["job"]["id"]
        before_stop = get(other_id)
        request("control", {"id": other_id, "action": "stop"})
        stopped = get(other_id)
        proven.append(require("conductor", "jobs", "job-stopped", stopped, inputs={"id": other_id}, root=root, tool="neyvia.conductor.get",
                              args={"id": other_id}, misses=[before_stop, _with(stopped, ["job", "status"], "running"),
                                                             _with(stopped, ["job", "cancelRequestedAt"], ...), final,
                                                             _with(stopped, ["job", "lastControl"], ...)]))
        # control-recorded binds the action that ran: each observation passes for its own action and fails for the others.
        for observed, job, action in ((paused, job_id, "pause"), (approved, job_id, "start"), (stopped, other_id, "stop")):
            others = [other_action for other_action in ("start", "pause", "resume", "stop") if other_action != action]
            proven.append(require("conductor", "fixcl4-real", "conductor-control-recorded", observed, inputs={"id": job, "action": action},
                                  root=root, tool="neyvia.conductor.get", args={"id": job}, misses=[
                                      before_stop if job == other_id else ready, _with(observed, ["job", "id"], job + "0"),
                                      *[_with(observed, ["job", "lastControl", "action"], wrong) for wrong in others]]))
            for wrong in others:  # the same saved job read for another action's procedure fails
                hit = __import__("grant_agent.manual_check_proof", fromlist=["evaluate"]).evaluate(
                    "conductor", "fixcl4-real", "conductor-control-recorded", observed, inputs={"id": job, "action": wrong}, root=root)
                _require(not hit["passed"], identity, f"the {action} observation must not pass as {wrong}")
        listed = request("list", {"limit": 100})
        proven.append(require("conductor", "jobs", "job-listed", listed, inputs={"id": job_id}, root=root, tool="neyvia.conductor.list",
                              args={"limit": 100}, misses=[{**listed, "jobs": [j for j in listed["jobs"] if j["id"] != job_id]},
                                                           {**listed, "jobs": [], "total": 0},
                                                           _with(listed, ["jobs", 0, "request", "conductor"], False)]))
        return {"checks": proven, "jobs": {"completed": job_id, "stopped": other_id}, "turns": broker.turns,
                "controls": [row["action"] for row in final["job"].get("controls", [])],
                "boundary": "Real conductor admission, worker loop, verifier verdict, cross-check and controls; model turns and LAYA are finite fixtures"}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def check_conductor_cross_check(root: Path) -> dict:
    """A job completes only when every verifier verdict holds against its evidence; otherwise it needs review, with the reason."""
    from .manual_check_proof import require
    identity = "conductor.verifier.cross-checked"
    conductor = _Conductor(root)
    checks = ["notes.txt says hello", "no other file changed"]
    outcomes, folders = {}, []
    try:
        for name, write, laya in (("held", "hello", ["holds"]), ("missing-file", None, ["holds"]), ("wrong-text", "goodbye", ["holds"]),
                                  ("laya-refutes", "hello", ["does-not-hold"]), ("laya-unsure", "hello", ["unsure"]),
                                  ("laya-off", "hello", ["unavailable"])):
            folder = _project_folder("conductor-xc-")
            folders.append(folder)
            planned = conductor.plan({"requestId": "xc-" + name + "-" + uuid.uuid4().hex[:6], "goal": "Write a hello note",
                                      "folder": str(folder), "acceptanceChecks": checks})
            job_id = planned["job"]["id"]
            with _laya({"conductor-verify": list(laya)}) as asked:
                worker, out, patcher = conductor.launch(job_id, _FixtureBroker(checks, folder, write))
                conductor.request("control", {"id": job_id, "action": "start"})
                result, saved = conductor.settle(job_id, worker, out, patcher)
            outcomes[name] = {"jobId": job_id, "result": result, "saved": saved, "asked": asked}
        held = outcomes["held"]
        tasks = held["saved"]["job"]["conductor"]["tasks"]
        cross = tasks[-1]["crossCheck"]
        _require(held["result"]["status"] == "completed" and held["saved"]["job"]["status"] == "completed" and cross["held"] is True
                 and [(r["method"], r["holds"]) for r in cross["checks"]] == [("rerun", True), ("laya", True)]
                 and len(held["asked"]) == 1 and held["asked"][0]["context"]["check"] == "no other file changed", identity,
                 f"a verdict whose evidence holds completes: the runnable check is re-run, the other reviewed by LAYA: {json.dumps(cross)[:600]}")
        expect_reason = {"missing-file": "notes.txt is not a file", "wrong-text": "does not contain", "laya-refutes": "does not prove",
                         "laya-unsure": "could not confirm", "laya-off": "could not confirm"}
        for name, fragment in expect_reason.items():
            case = outcomes[name]
            job = case["saved"]["job"]
            tree = job["conductor"]
            _require(case["result"]["status"] == "blocked" and job["status"] == "blocked" and tree["phase"] == "needs_review"
                     and tree["tasks"][-1]["status"] == "needs_review" and tree["tasks"][-1]["crossCheck"]["held"] is False
                     and fragment in tree["review"]["reason"] and fragment in job["error"], identity,
                     f"{name}: a verdict whose evidence does not hold marks the job needs-review with the reason: {json.dumps(tree.get('review'))} {job.get('error')}")
        review = outcomes["missing-file"]["saved"]
        proven = [require("conductor", "jobs", "saved-identity", held["saved"], inputs={"id": held["jobId"]}, root=root, tool="neyvia.conductor.get",
                          args={"id": held["jobId"]}, misses=[_with(held["saved"], ["job", "conductor", "tasks", len(tasks) - 1, "crossCheck", "held"], False),
                                                              _with(held["saved"], ["job", "conductor", "tasks", len(tasks) - 1, "crossCheck"], ...)]),
                  require("conductor", "jobs", "saved-identity", review, inputs={"id": outcomes["missing-file"]["jobId"]}, root=root,
                          tool="neyvia.conductor.get", args={"id": outcomes["missing-file"]["jobId"]}, misses=[
                              _with(review, ["job", "conductor", "review"], ...),
                              _with(review, ["job", "conductor", "phase"], "completed"),
                              _with(review, ["job", "conductor", "tasks", len(tasks) - 1, "status"], "completed")])]
        # The re-run is a real read of the folder: a runnable check outside it is never read, and an odd text is LAYA's.
        from .neyvia_conductor import rerun_check
        _require(rerun_check(folders[0], "../outside.txt exists") is None and rerun_check(folders[0], "the tests pass") is None
                 and rerun_check(folders[0], "notes.txt exists") == {"holds": True, "observed": "notes.txt exists"}, identity,
                 "only a check naming a file inside the working folder is re-run")
        return {"checks": proven, "outcomes": {name: {"status": case["saved"]["job"]["status"], "phase": case["saved"]["job"]["conductor"]["phase"],
                                                      "review": case["saved"]["job"]["conductor"].get("review", {}).get("reason")}
                                               for name, case in outcomes.items()},
                "boundary": "Real conductor worker, verifier verdict, file re-run and LAYA triage gate; model turns and LAYA's service are finite stand-ins"}
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)


def check_conductor_laya_judges(root: Path) -> dict:
    """The conductor manual's judges are LAYA's (kind laya): the manual runner asks LAYA, and the owner decides when it abstains."""
    from . import neyvia_manuals as nm
    from .native_tools import NativeToolRegistry
    from .neyvia_workspace_tools import workspace_for
    identity = "conductor.manual.laya-judges"
    conductor = _Conductor(root)
    service, registry = workspace_for(root), NativeToolRegistry(root)
    dispatch = lambda tool, arguments, action_id="": registry.call(tool, arguments)
    folder = _project_folder("conductor-judge-")
    checks = ["notes.txt says hello"]
    try:
        # review-plan: the runner asks LAYA itself (no recorded verdict); a confident answer decides, an abstention waits for the owner.
        with conductor.no_spawn():
            inputs = {"requestId": "judge-" + uuid.uuid4().hex[:6], "goal": "Write a hello note", "folder": str(folder), "acceptanceChecks": checks}
            with _laya({"manual-judge": ["wait"]}) as asked:
                decided = nm.run(service, {"id": "conductor", "chapter": "jobs", "procedure": "plan-goal", "inputs": inputs}, registry, dispatch)
            _require(decided["status"] == "completed" and decided["decisions"] == {"review-plan": "wait"}
                     and decided["layaJudgements"]["review-plan"]["decision"] == "wait" and all(c["passed"] for c in decided["checks"])
                     and len(asked) == 1 and asked[0]["options"] == ["wait", "inspect"]
                     and asked[0]["context"]["results"]["planned"]["job"]["status"] == "queued", identity,
                     f"a confident LAYA answers review-plan from the planned job: {json.dumps({k: decided.get(k) for k in ('status', 'decisions', 'layaJudgements')})[:600]}")
            held_inputs = {**inputs, "requestId": inputs["requestId"] + "-held", "goal": "Write another note"}
            with _laya({"manual-judge": ["unsure"]}):
                held = nm.run(service, {"id": "conductor", "chapter": "jobs", "procedure": "plan-goal", "inputs": held_inputs}, registry, dispatch)
            _require(held["status"] == "judge" and held["judge"]["id"] == "review-plan" and held["judge"]["laya"]["decision"] is None
                     and "held for the owner" in held["judge"]["laya"]["reason"] and not held["decisions"], identity,
                     f"an unsure LAYA stops at the judge for the owner, with its reason: {json.dumps(held.get('judge'))[:500]}")
            owner = nm.run(service, {"id": "conductor", "chapter": "jobs", "procedure": "plan-goal", "runId": held["runId"],
                                     "decisions": {"review-plan": "inspect"}}, registry, dispatch)
            _require(owner["status"] == "completed" and owner["decisions"] == {"review-plan": "inspect"}, identity,
                     "the owner's decision completes the held judgement")
        # execution: LAYA decides start from the saved ready plan, and that decision is carried out through the real control.
        job_id = decided["results"]["planned"]["job"]["id"]
        worker, out, patcher = conductor.launch(job_id, _FixtureBroker(checks, folder))
        with _laya({"manual-judge": ["start"], "conductor-verify": []}) as asked_exec:
            inspected = nm.run(service, {"id": "conductor", "chapter": "jobs", "procedure": "inspect-job", "inputs": {"id": job_id}}, registry, dispatch)
        _require(inspected["status"] == "completed" and inspected["decisions"] == {"execution": "start"}
                 and asked_exec[0]["context"]["results"]["job"]["job"]["conductor"]["phase"] == "ready", identity,
                 f"LAYA decides start from the saved ready plan: {json.dumps({k: inspected.get(k) for k in ('status', 'decisions', 'error')})[:400]}")
        conductor.request("control", {"id": job_id, "action": inspected["decisions"]["execution"]})
        result, saved = conductor.settle(job_id, worker, out, patcher)
        _require(result["status"] == "completed" and saved["job"]["lastControl"]["action"] == "start", identity,
                 f"the started job completes with its runnable check re-run: {json.dumps(result)[:400]}")
        return {"reviewPlan": {"laya": decided["decisions"], "owner": owner["decisions"]}, "execution": inspected["decisions"],
                "job": job_id, "boundary": "Real manual runner (kind laya), conductor tools through the native registry and the worker; LAYA's service and model turns are finite stand-ins"}
    finally:
        service.close()
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- outputs: the changed-output judge

def check_outputs_laya_verdict(root: Path) -> dict:
    """Republishing changed bytes records LAYA's verdict on the new version; the changed-output judge uses it."""
    from . import neyvia_manuals as nm
    from .manual_check_proof import require
    from .native_tools import NativeToolRegistry
    from .neyvia_workspace_tools import workspace_for
    identity = "outputs.changed-output.laya-verdict"
    root = _outside_root("nx-out-judge-")
    service, registry = workspace_for(root), NativeToolRegistry(root)
    tool = lambda name, arguments: nm.unwrap(registry.call(name, arguments))
    dispatch = lambda name, arguments, action_id="": registry.call(name, arguments)
    report = root / "report.md"

    def republish(text, reply, request_id, from_id):
        report.write_text(text, encoding="utf-8")
        with _laya({"outputs-changed": [reply]}) as asked:
            run = nm.run(service, {"id": "outputs", "chapter": "overview", "procedure": "republish-changed-output",
                                   "inputs": {"id": from_id, "requestId": request_id}}, registry, dispatch)
        return run, asked
    try:
        report.write_text("Weekly report v1\n", encoding="utf-8")
        first = tool("neyvia.artifact.publish", {"path": "report.md", "kind": "report", "requestId": "out-v1"})
        _require("changeVerdict" not in first["artifact"], identity, "a first publication has nothing to judge")
        unchanged = tool("neyvia.artifact.get", {"id": first["artifact"]["id"]})
        # keep: LAYA keeps the new version, the judge reads that recorded verdict (LAYA is asked once), and the version opens.
        kept, asked = republish("Weekly report v2: totals fixed\n", "keep", "out-v2", first["artifact"]["id"])
        verdict = kept["results"]["republished"]["artifact"]["changeVerdict"]
        _require(kept["status"] == "completed" and kept["decisions"] == {"changed-output": "publish-new-version"}
                 and kept["layaJudgements"]["changed-output"]["source"] == "recorded:republished.artifact.changeVerdict"
                 and verdict["decision"] == "keep" and verdict["previousId"] == first["artifact"]["id"] and len(asked) == 1
                 and asked[0]["options"] == ["keep", "hold"] and asked[0]["context"]["previous"]["sha256"] == first["artifact"]["sha256"]
                 and "opened" in kept["results"] and all(c["passed"] for c in kept["checks"]) and len(kept["checks"]) == 3, identity,
                 f"a kept change is published, judged once and opened: {json.dumps({k: kept.get(k) for k in ('status', 'decisions', 'layaJudgements', 'error')})[:700]}")
        inputs = {"id": first["artifact"]["id"], "requestId": "out-v2"}
        before, republished = kept["results"]["before"], kept["results"]["republished"]
        proven = [require("outputs", "overview", "bytes-changed", before, inputs=inputs, root=root, tool="neyvia.artifact.get",
                          args={"id": first["artifact"]["id"]}, misses=[unchanged, {**before, "availability": "missing"},
                                                                        _with(before, ["artifact", "id"], "0" * 32)])]
        judged = tool("neyvia.artifact.get", {"id": republished["artifact"]["id"]})
        results = {"before": before, "republished": republished}
        proven.append(require("outputs", "overview", "change-judged", judged, inputs=inputs, results=results, root=root, tool="neyvia.artifact.get",
                              args={"id": republished["artifact"]["id"]}, misses=[
                                  _with(judged, ["artifact", "changeVerdict"], ...),
                                  _with(judged, ["artifact", "changeVerdict", "by"], "model"),
                                  _with(judged, ["artifact", "changeVerdict", "route"], "escalate"),
                                  _with(judged, ["artifact", "changeVerdict", "previousId"], "0" * 32),
                                  _with(judged, ["artifact", "previousId"], None),
                                  _with(judged, ["artifact", "sha256"], first["artifact"]["sha256"]),
                                  {**judged, "availability": "changed"}, unchanged]))
        state = tool("neyvia.state", {})
        proven.append(require("outputs", "overview", "republished-opened", state, inputs=inputs, results={**results, "opened": kept["results"]["opened"]},
                              root=root, tool="neyvia.state", args={}, misses=[_with(state, ["pane", "target"], str(root / "other.md")),
                                                                               _with(state, ["pane", "paneId"], "other"), {**state, "pane": None}]))
        # unsure: the verdict holds the change for the owner, the judge stops there (nothing opens), and the owner decides.
        held, _asked = republish("Weekly report v3: rewritten by an unknown writer\n", "unsure", "out-v3", republished["artifact"]["id"])
        held_verdict = held["results"]["republished"]["artifact"]["changeVerdict"]
        _require(held["status"] == "judge" and held["judge"]["id"] == "changed-output" and held["judge"]["laya"]["decision"] is None
                 and held_verdict["decision"] == "hold" and held_verdict["heldFor"] == "owner" and held_verdict["option"] is None
                 and "opened" not in held["results"], identity, f"an unsure LAYA holds the change for the owner: {json.dumps(held_verdict)}")
        owner = nm.run(service, {"id": "outputs", "chapter": "overview", "procedure": "republish-changed-output", "runId": held["runId"],
                                 "decisions": {"changed-output": "inspect-writer"}}, registry, dispatch)
        _require(owner["status"] == "completed" and "opened" not in owner["results"], identity, "the owner's inspect-writer completes without opening")
        # a confident hold decides inspect-writer itself; an unchanged republish is a replay with no verdict and no LAYA call.
        refused, asked_hold = republish("Weekly report v4: truncated\n", "hold", "out-v4", held["results"]["republished"]["artifact"]["id"])
        _require(refused["status"] == "completed" and refused["decisions"] == {"changed-output": "inspect-writer"} and "opened" not in refused["results"]
                 and refused["results"]["republished"]["artifact"]["changeVerdict"]["heldFor"] == "owner", identity,
                 "a confident LAYA hold sends the change to the writer's inspection, not the preview")
        with _laya({"outputs-changed": ["keep"]}) as asked_replay:
            replay = tool("neyvia.artifact.publish", {"path": "report.md", "kind": "report", "requestId": "out-v4"})
        _require(replay["replayed"] is True and not asked_replay, identity, "a replayed publish of the same bytes asks nothing")
        return {"checks": proven, "versions": [first["artifact"]["id"], republished["artifact"]["id"], held["results"]["republished"]["artifact"]["id"]],
                "verdicts": [verdict["decision"], held_verdict["decision"], refused["results"]["republished"]["artifact"]["changeVerdict"]["decision"]],
                "boundary": "Real publish, manual runner (kind laya with a recorded verdict), artifact pane request; LAYA's service is a finite stand-in"}
    finally:
        service.close()
        shutil.rmtree(root, ignore_errors=True)


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-manual-checks-orchestration-")) / "manual-checks-orchestration").resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []

    def scratch_root(name):
        root = base / (name + "-" + uuid.uuid4().hex[:8])
        root.mkdir(parents=True)
        os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
        return root

    try:
        for contract, case in (("transparency.manual.checks-observe-goal", check_transparency),
                               ("agent-view.manual.checks-observe-goal", check_agent_view),
                               ("agents.manual.checks-observe-goal", check_agents),
                               ("conductor.manual.checks-observe-goal", check_conductor),
                               ("conductor.verifier.cross-checked", check_conductor_cross_check),
                               ("conductor.manual.laya-judges", check_conductor_laya_judges),
                               ("autopilot.manual.checks-observe-goal", check_autopilot),
                               ("autopilot.judge.laya-first", check_autopilot_laya_judge),
                               ("autopilot.agent-route", check_autopilot_agent_route),
                               ("autopilot.look-only-broker-scope", check_autopilot_look_only_scope),
                               ("autopilot.outcome-witness", check_autopilot_outcome),
                               ("autopilot.worker-usage", check_autopilot_worker_usage),
                               ("outputs.changed-output.laya-verdict", check_outputs_laya_verdict)):
            if wants(contract):
                checked(cases, contract.removesuffix(".checks-observe-goal"), contract, case, scratch_root(contract.split(".")[0]))
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}
