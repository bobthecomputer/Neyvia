"""Contracts for Workflows (reusable one-click pipelines): drafted in plain words, run with a check per step, retried on
capacity, resumed after failure, kept in the library, scheduled, handed to Night Shift and improved from run history.
Every case runs the real engine on a scratch state root; nothing touches live data."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

CONTRACTS = ("workflow.run.checks-and-receipts", "workflow.run.resume-keeps-results", "workflow.run.capacity-wait",
             "workflow.library.versions-and-starters", "workflow.schedule.scope", "workflow.evolve.measured-keep-or-hold",
             "workflow.draft.validated", "workflow.panel.in-chat", "workflow.cl.grounded-effects", "workflow.nightshift.verified-run",
             "workflow.manual.checks-observe-goal", "workflow.authority.chat-access", "workflow.full-access.observed-effects",
             "workflow.notes-pdf-dictation.observed", "workflow.receipt.read")
WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next"


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def checked(cases: list, identity: str, contract: str, case, *args):
    """Run one contract case and record what it observed; a case that raises leaves its failure on the record and re-raises."""
    started = time.perf_counter()
    row = {"id": identity, "contracts": [contract], "ok": False, "observed": None}
    cases.append(row)
    try:
        row["observed"] = case(*args)
        row["ok"] = True
    except Exception as error:  # noqa: BLE001 - the record names the failure before the self-check fails
        row["error"] = str(error)[:600]
        raise
    finally:
        row["durationMs"] = round((time.perf_counter() - started) * 1000)
    return row["observed"]


def _service(root: Path):
    from .neyvia_workspace_tools import workspace_for
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return workspace_for(root)


def _settle(wf, service, run_id: str, seconds: float = 60.0) -> dict:
    deadline = time.time() + seconds
    while time.time() < deadline:
        run = wf.load_run(service, run_id)
        if run["status"] in wf.FINAL_STATES:
            return run
        time.sleep(0.1)
    return wf.load_run(service, run_id)


CLOCK_NOTE = {"id": "clock-note", "title": "Clock note", "inputs": {"greeting": {"type": "string", "default": "Hello"}},
              "steps": [
                  {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock"},
                  {"id": "note", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "{{inputs.greeting}} at {{results.clock.utc}}"}, "check": {"op": "truthy", "path": "ok"}},
                  {"id": "verify", "kind": "check", "path": "results.clock.utc", "check": {"op": "contains", "path": "value", "value": "T"}},
              ], "outputs": {"when": "{{results.clock.utc}}", "note": "{{inputs.greeting}}"}}


# ---------------------------------------------------------------- run, checks, receipts

def check_run(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.run.checks-and-receipts"
    _require(wf.validate_workflow(CLOCK_NOTE, wf._dispatcher(service).registry) == [], identity, "the fixture workflow validates")
    saved = wf.save_workflow(service, CLOCK_NOTE)
    result = wf.call(service, "workflow.run", {"id": "clock-note", "inputs": {"greeting": "NIGHT TEST"}, "wait": True, "sessionId": "NIGHT-TEST"})
    run = result["run"]
    _require(run["status"] == "completed" and result["ok"] is True, identity, f"the run completes: {run.get('error')}")
    _require([s["status"] for s in run["steps"]] == ["completed"] * 3, identity, "every step completed")
    _require(all(s["check"] and s["check"]["passed"] for s in run["steps"]), identity, "every step carries its passed check")
    _require(run["outputs"]["note"] == "NIGHT TEST" and "T" in run["outputs"]["when"], identity, "outputs are resolved from inputs and step results")
    receipt = Path(run["steps"][0]["receiptPath"])
    _require(receipt.is_file() and json.loads(receipt.read_text(encoding="utf-8")).get("result", {}).get("ok") is True, identity, "each tool step keeps a receipt file with the full result")
    document = wf.load_run(service, run["runId"])
    _require(document["schema"] == wf.RUN_SCHEMA and document["workflowVersion"] == saved["version"] and document["sessionId"] == "NIGHT-TEST", identity, "the run document pins the workflow version and the chat it belongs to")
    _require(run["totals"]["elapsedMs"] >= 0 and "tokens" in run["totals"], identity, "totals carry elapsed time and tokens")
    listed = wf.call(service, "workflow.runs", {"sessionId": "NIGHT-TEST"})["runs"]
    _require(any(r["runId"] == run["runId"] for r in listed), identity, "the run lists under its chat")
    for bad in ("../../config/neyvia_manuals", "C:/Windows/x", run["runId"] + "/.."):
        try:
            wf.call(service, "workflow.run_get", {"runId": bad})
            _require(False, identity, f"run_get must refuse a run id that is not a generated id: {bad}")
        except ValueError as error:
            _require("Unknown workflow run" in str(error), identity, f"the refusal names an unknown run, not a path: {error}")
    forbidden = {"id": "shell", "title": "Shell", "steps": [{"id": "x", "kind": "tool", "tool": "neyvia.terminal.exec", "args": {"command": "echo"}}]}
    _require(any("not a workflow tool" in p or "unknown tool" in p for p in wf.validate_workflow(forbidden, wf._dispatcher(service).registry)), identity, "a workflow cannot call terminal or shell tools")
    writer = {"id": "writes-json", "title": "Writes JSON", "steps": [
        {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock"},
        {"id": "file", "kind": "tool", "tool": "workspace.write", "args": {"path": "{{run.folder}}/note.json", "content": {"when": "{{results.clock.utc}}", "clock": "{{results.clock}}", "path": "C:\night\test"}},
         "check": {"op": "truthy", "path": "ok"}}], "outputs": {"file": "{{run.folder}}/note.json"}}
    written = wf.call(service, "workflow.run", {"workflow": writer, "wait": True})["run"]
    _require(written["status"] == "completed", identity, f"the JSON-writing run completes: {written.get('error')}")
    note = json.loads(Path(written["outputs"]["file"]).read_text(encoding="utf-8"))
    _require(note["path"] == "C:\night\test" and note["when"] == note["clock"]["utc"], identity, "an object content is written as valid JSON with the templates resolved and typed")
    return {"runId": run["runId"], "outputs": run["outputs"], "totals": run["totals"], "jsonFile": written["outputs"]["file"]}


def check_resume(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.run.resume-keeps-results"
    workflow = {"id": "fails-then-resumes", "title": "Fails then resumes", "steps": [
        {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock"},
        {"id": "bad", "kind": "check", "path": "results.clock.utc", "check": {"op": "eq", "path": "value", "value": "never"}, "retry": {"max": 1}},
        {"id": "after", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "after"}, "check": {"op": "truthy", "path": "ok"}}]}
    run = wf.call(service, "workflow.run", {"workflow": workflow, "wait": True})["run"]
    _require(run["status"] == "failed" and run["resumeFrom"] == 1, identity, "a failed check stops the run at that step and records where to resume")
    _require(len(run["steps"][1]["attempts"]) == 2 and run["steps"][1]["attempts"][-1]["kind"] == "failure", identity, "the retry budget is spent and every attempt is recorded")
    _require(run["steps"][2]["status"] == "pending" and run["error"], identity, "later steps stay pending and the error is named")
    first_started = run["steps"][0]["startedAt"]
    document = wf.load_run(service, run["runId"])
    document["workflow"]["steps"][1]["check"]["value"] = document["results"]["clock"]["utc"]
    wf.save_run(service, document)
    resumed = wf.call(service, "workflow.resume", {"runId": run["runId"], "wait": True})["run"]
    _require(resumed["status"] == "completed" and resumed["resumes"] == 1, identity, f"the resumed run completes: {resumed.get('error')}")
    _require(resumed["steps"][0]["startedAt"] == first_started and resumed["steps"][0]["attempts"] == [], identity, "completed steps are not rerun on resume")
    return {"runId": run["runId"], "resumeFrom": run["resumeFrom"], "resumes": resumed["resumes"]}


def check_capacity(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.run.capacity-wait"
    calls = {"n": 0}
    real = wf._dispatcher

    def flaky(service_, registry=None):
        inner = real(service_, registry)

        def call(tool, args):
            if tool == "neyvia.notify" and args.get("message") == "capacity-probe":
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise RuntimeError("Selected model is at capacity. Please try a different model.")
            return inner(tool, args)
        call.registry = inner.registry
        return call

    workflow = {"id": "capacity-probe", "title": "Capacity probe", "steps": [
        {"id": "probe", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "capacity-probe"}, "check": {"op": "truthy", "path": "ok"}, "retry": {"max": 0}}]}
    previous = os.environ.get("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS")
    os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = "1"
    wf._dispatcher = flaky
    seen = []
    try:
        started = wf.call(service, "workflow.run", {"workflow": workflow})
        run_id = started["run"]["runId"]

        def watch():
            deadline = time.time() + 30
            while time.time() < deadline:
                row = wf._read(wf._run_path(service, run_id), {})
                if row.get("status") in wf.FINAL_STATES:
                    return
                if row.get("status") == "waiting_capacity":
                    seen.append((row["steps"][0].get("waiting") or {}))
                time.sleep(0.1)
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        watcher.join(35)
        run = wf.load_run(service, run_id)
        _require(run["status"] == "completed" and run["totals"]["capacityWaits"] == 2, identity, f"two capacity answers are waited out, never counted as failures: {run['status']} {run['totals']} {run['steps'][0].get('error')} {run['steps'][0]['attempts']}")
        _require(seen and "Waiting for capacity" in (seen[0].get("text") or "") and seen[0].get("until"), identity, "while waiting the run is waiting_capacity with a countdown text and an until time")
        _require([a["kind"] for a in run["steps"][0]["attempts"]][:2] == ["capacity", "capacity"], identity, "capacity attempts are recorded as such")
        calls["n"] = -10 ** 6
        started = wf.call(service, "workflow.run", {"workflow": {**workflow, "id": "capacity-stop"}})
        time.sleep(0.5)
        wf.call(service, "workflow.stop", {"runId": started["run"]["runId"]})
        stopped = _settle(wf, service, started["run"]["runId"], 10)
        _require(stopped["status"] == "stopped" and stopped["resumeFrom"] == 0, identity, "Stop during a capacity wait ends the wait at once and leaves the run resumable")
        calls["n"] = 10
        resumed = wf.call(service, "workflow.resume", {"runId": stopped["runId"], "wait": True})["run"]
        _require(resumed["status"] == "completed", identity, "the stopped run resumes once capacity is back")
        # Capacity that never returns: the shared wait budget bounds the waiting and holds the run, resumable.
        budget = os.environ.get("NEYVIA_CAPACITY_WAIT_SECONDS")
        os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = "2.5"
        try:
            calls["n"] = -10 ** 6
            held = wf.call(service, "workflow.run", {"workflow": {**workflow, "id": "capacity-held"}, "wait": True})["run"]
        finally:
            if budget is None:
                os.environ.pop("NEYVIA_CAPACITY_WAIT_SECONDS", None)
            else:
                os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = budget
        waited = sum(a["delaySeconds"] for a in held["steps"][0]["attempts"] if a["kind"] == "capacity")
        _require(held["status"] == "stopped" and held["resumeFrom"] == 0 and "Still at capacity" in (held.get("error") or "") and "this run" in held["error"]
                 and 0 < waited <= 2.5, identity, f"capacity past the wait budget holds the run, resumable, instead of waiting forever: {held['status']} {held.get('error')} waited {waited}")
        calls["n"] = 10
        recovered = wf.call(service, "workflow.resume", {"runId": held["runId"], "wait": True})["run"]
        _require(recovered["status"] == "completed", identity, "the held run resumes once capacity is back")
    finally:
        wf._dispatcher = real
        if previous is None:
            os.environ.pop("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS", None)
        else:
            os.environ["NEYVIA_CAPACITY_RETRY_DELAY_SECONDS"] = previous
    return {"capacityWaits": run["totals"]["capacityWaits"], "waitingText": seen[0].get("text"), "stoppedResumeFrom": stopped["resumeFrom"],
            "heldAfterSeconds": waited, "heldError": held["error"][:200]}


# ---------------------------------------------------------------- library, schedule, evolve

def check_library(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.library.versions-and-starters"
    rows = wf.call(service, "workflow.list", {})["workflows"]
    by_id = {row["id"]: row for row in rows}
    starters = [row for row in rows if row["source"] == "starter"]
    for name in ("game-asset-pack", "reverse-engineer-app", "fix-failing-contract"):
        _require(name in by_id and by_id[name]["source"] == "starter", identity, f"starter {name} is seeded from config/workflows")
        _require(wf.validate_workflow(wf.load_workflow(service, name), wf._dispatcher(service).registry) == [], identity, f"starter {name} validates against the live tools")
    _require(len(starters) >= 3, identity, "the three starters are in the library")
    first = wf.save_workflow(service, {**CLOCK_NOTE, "id": "versioned", "title": "Versioned"})
    second = wf.save_workflow(service, {**CLOCK_NOTE, "id": "versioned", "title": "Versioned again"})
    _require(first["version"] == 1 and second["version"] == 2, identity, "saving the same id again bumps the version")
    _require(wf.load_workflow(service, "versioned", 1)["title"] == "Versioned" and wf.load_workflow(service, "versioned")["title"] == "Versioned again", identity, "earlier versions stay loadable and the latest is served by default")
    try:
        wf.save_workflow(service, {"id": "broken", "title": "Broken", "steps": [{"id": "x", "kind": "tool", "tool": "neyvia.no.such.tool", "args": {}}]}, registry=wf._dispatcher(service).registry)
        _require(False, identity, "an invalid workflow must be refused")
    except ValueError as error:
        _require("unknown tool" in str(error), identity, f"the refusal names the problem: {error}")
    got = wf.call(service, "workflow.get", {"id": "versioned"})
    _require(got["workflow"]["version"] == 2 and "runs" in got, identity, "workflow.get returns the latest document with its runs")
    observers = {"neyvia.verify.area", "neyvia.agents.overview", "neyvia.agents.deliveries", "neyvia.parallel.state", "neyvia.mission.timeline",
                 "neyvia.rsi.status", "neyvia.nightshift.summary"}
    catalogue = {row["tool"] for row in wf.tool_catalog(service)}
    _require(observers <= catalogue and observers <= wf.INFORMATIONAL, identity, f"the drafting catalogue offers the harness's read-only observers: {sorted(observers - catalogue)}")
    _require(not {"neyvia.parallel.start", "neyvia.browser.task.run", "neyvia.artifact.publish"} & catalogue, identity, "agent-starting, browser-driving and publishing tools stay outside a routine")
    watch = wf.call(service, "workflow.run", {"wait": True, "workflow": {"id": "area-watch", "title": "Area watch", "steps": [
        {"id": "area", "kind": "tool", "tool": "neyvia.verify.area", "args": {"area": "workflows"}, "check": {"op": "truthy", "path": "ok"}, "save": "area"}]}})["run"]
    _require(watch["status"] == "completed" and "available" in (watch["results"].get("area") or {}), identity, f"a routine step reads one proof area's own receipt: {watch['status']} {watch['steps'][0].get('error')}")
    return {"starters": sorted(row["id"] for row in starters), "versions": [first["version"], second["version"]]}


def check_schedule(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.schedule.scope"
    scheduled = wf.call(service, "workflow.schedule", {"id": "clock-note", "afterSeconds": 3600, "requestId": "proof-sched-1", "inputs": {"greeting": "Scheduled"}})["schedule"]
    _require(scheduled["scope"].get("workflow") == "clock-note" and scheduled["scope"].get("inputs") == {"greeting": "Scheduled"}, identity, "the schedule row names the workflow and its inputs in its scope")
    _require(scheduled["status"] in {"waiting", "scheduled", "pending", "queued"} and scheduled["id"], identity, f"the schedule is stored: {scheduled['status']}")
    fired = wf.run_scheduled(service, scheduled)
    run = _settle(wf, service, fired["runId"])
    _require(run["status"] == "completed" and run["outputs"].get("note") == "Scheduled", identity, "firing the schedule runs the workflow with the stored inputs")
    _require(run.get("requestId") == "schedule-" + str(scheduled["id"]), identity, "the run names the schedule that started it")
    return {"scheduleId": scheduled["id"], "runId": fired["runId"]}


def check_evolve(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.evolve.measured-keep-or-hold"
    workflow = {"id": "evolve-me", "title": "Evolve me", "steps": [
        {"id": "env", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "env"},
        {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock", "retry": {"max": 3}},
        {"id": "note", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "{{results.clock.utc}}"}, "check": {"op": "truthy", "path": "ok"}, "retry": {"max": 2}},
        {"id": "again", "kind": "check", "path": "results.note.ok", "check": {"op": "truthy", "path": "value"}},
    ], "outputs": {"when": "{{results.clock.utc}}"}}
    wf.save_workflow(service, workflow)
    for _ in range(2):
        _require(wf.call(service, "workflow.run", {"id": "evolve-me", "wait": True})["run"]["status"] == "completed", identity, "history runs complete")
    proposal = wf.call(service, "workflow.evolve", {"id": "evolve-me"})
    _require(proposal["changes"] and proposal["decision"]["outcome"] == "proposed" and proposal["before"]["steps"] == 4, identity, "evolve proposes from run history without applying")
    kept = wf.evolve(service, "evolve-me", apply=True, decide=lambda root, question, material: {"outcome": "keep", "by": "stub", "reason": "proof"})
    measured = kept["measured"]
    _require(kept["kept"] is True and kept["workflow"]["version"] == 2, identity, "a kept improvement is saved as the next version")
    _require(measured["sameChecks"] is True and measured["stepsAfter"] < measured["stepsBefore"], identity, f"the trial run passes the same checks with fewer steps: {measured}")
    v2 = wf.load_workflow(service, "evolve-me")
    _require(v2["source"] == "evolved" and v2["history"]["evolvedFrom"] == 1 and len(v2["steps"]) < 4, identity, "the new version names the version it evolved from")
    _require(len(wf.load_workflow(service, "evolve-me", 1)["steps"]) == 4, identity, "the previous version is untouched")
    wf.save_workflow(service, {**workflow, "id": "evolve-hold", "title": "Evolve hold"})
    _require(wf.call(service, "workflow.run", {"id": "evolve-hold", "wait": True})["run"]["status"] == "completed", identity, "the hold fixture runs")
    held = wf.evolve(service, "evolve-hold", apply=True, decide=lambda root, question, material: {"outcome": "hold", "by": "laya", "reason": "not confident"})
    _require(held["changes"] and not held.get("kept") and held["decision"]["outcome"] == "hold", identity, f"a measured candidate LAYA holds is not kept: {held['decision']}")
    _require(wf.load_workflow(service, "evolve-hold")["version"] == 1 and len(wf.load_workflow(service, "evolve-hold")["steps"]) == 4, identity, "a held candidate never replaces the saved workflow")
    _require(held.get("candidatePath") and Path(held["candidatePath"]).is_file(), identity, "the held candidate is kept aside for the owner")
    return {"changes": kept["changes"], "measured": measured, "held": held["decision"]}


# ---------------------------------------------------------------- draft, panel

def check_draft(service) -> dict:
    from . import neyvia_workflows as wf
    identity = "workflow.draft.validated"
    registry = wf._dispatcher(service).registry
    matched = wf.draft(service, "Make a game asset pack for a forest game", registry=registry)
    _require(matched["ok"] and matched["source"] == "starter" and matched["workflow"]["id"] == "game-asset-pack", identity, "plain words that name a starter return that starter without a model call")
    answer = {"id": "scan-only", "title": "Scan only", "description": "", "needsPerson": [], "outputs": [],
              "inputs": [{"name": "gamePath", "type": "string", "description": "", "defaultJson": ""}, {"name": "offline", "type": "boolean", "description": "", "defaultJson": "true"}],
              "steps": [{"id": "scan", "title": "Scan", "kind": "tool", "tool": "neyvia.rea.security_scan", "argsJson": '{"path": "{{inputs.gamePath}}", "offline": {{inputs.offline}}}',
                         "manual": "", "procedure": "", "app": "", "prompt": "", "checkOp": "truthy", "checkPath": "ok", "checkValueJson": "", "save": "scan", "retryMax": 0, "why": ""},
                        {"id": "empty", "title": "Empty", "kind": "tool", "tool": "neyvia.rea.security_scan", "argsJson": "{}",
                         "manual": "", "procedure": "", "app": "", "prompt": "", "checkOp": "truthy", "checkPath": "ok", "checkValueJson": "", "save": "", "retryMax": 0, "why": ""}]}
    workflow = wf._from_draft(answer)
    _require(workflow["steps"][0]["args"] == {"path": "{{inputs.gamePath}}", "offline": "{{inputs.offline}}"}, identity, "a bare {{template}} used as a JSON value is kept as a template")
    _require(workflow["inputs"]["offline"]["default"] is True and "default" not in workflow["inputs"]["gamePath"], identity, "input defaults come from the draft, absent when empty")
    problems = wf.validate_workflow(workflow, registry)
    _require(any("needs args path" in p for p in problems), identity, f"a tool step without the tool's required args is a validation problem: {problems}")
    _require(not any("scan:" in p for p in problems if "needs args" in p) or all("empty" in p for p in problems if "needs args" in p), identity, "the wired step is not reported")
    bad = {"id": "bad", "title": "Bad", "steps": [{"id": "s", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}},
                                                  {"id": "t", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "{{results.nothing.x}}"}}]}
    problems = wf.validate_workflow(bad, registry)
    _require(any("nothing" in p for p in problems), identity, f"a reference to a result nobody saved is a validation problem: {problems}")
    named = wf.validate_workflow({"id": "b", "title": "B", "steps": [{"id": "s", "kind": "tool", "tool": "neyvia.time.now", "argz": {}}]}, registry)
    _require(any("no field argz" in p and "args" in p for p in named), identity, f"a step field that does not exist is refused by name: {named}")
    moved = wf.normalize_workflow({"title": "B", "steps": [{"kind": "tool", "tool": "neyvia.time.now", "arguments": {"a": 1}}]})["steps"][0]
    _require(moved["args"] == {"a": 1} and "arguments" not in moved, identity, "a step's inputs sent as arguments are its args, never dropped")
    catalog = wf.tool_catalog(service, registry)
    _require(any(row["tool"] == "neyvia.rea.security_scan" and "path" in row.get("required", []) for row in catalog), identity, "the drafting catalogue carries each tool's required args")
    return {"starter": matched["workflow"]["id"], "catalogue": len(catalog), "problems": problems}


def check_panel() -> dict:
    identity = "workflow.panel.in-chat"
    composer = (WEB / "NxComposer.jsx").read_text(encoding="utf-8")
    panel = (WEB / "NxWorkflow.jsx").read_text(encoding="utf-8")
    api = (WEB / "nxAgentsApi.js").read_text(encoding="utf-8")
    store = (WEB / "nxOsStore.js").read_text(encoding="utf-8")
    _require("<WorkflowPanel" in composer and "useWorkflowMode(" in composer and "Make a routine" in composer and "draftWorkflow(" in composer, identity, "the workflow panel and its Make a routine entry are mounted by the chat composer, not a separate screen")
    _require("nx-wf-step" in panel and 'data-workflow-status' in panel, identity, "the panel renders a step list with the run status on it")
    for action in ("workflowRun", "workflowStop", "workflowResume", "workflowSave", "workflowSchedule", "workflowNightshift", "workflowEvolve"):
        _require(action in panel and f"export const {action}" in api, identity, f"{action} is wired from the panel to /api/ui/workflows")
    _require('"workflow.state"' in store, identity, "the chat store takes live run state from the bus")
    from . import neyvia_ui_api
    source = Path(neyvia_ui_api.__file__).read_text(encoding="utf-8")
    _require('"/api/ui/workflows"' in source and "workflow_request(" in source, identity, "the UI API serves /api/ui/workflows")
    return {"composerMounts": True}


# ---------------------------------------------------------------- the CL host: how an agent calls workflows

def _cl_rows(answer: dict) -> list[dict]:
    return [row for row in answer.get("results") or [] if isinstance(row, dict)]


def _cl_check_passed(answer: dict, name: str) -> bool:
    return any(check.get("name") == name and check.get("passed") is True for row in _cl_rows(answer) for check in row.get("checks") or [])


def check_cl_effects(service, root: Path) -> dict:
    from . import neyvia_workflows as wf
    from .cl.effects import inventory
    from .neyvia_gateway import NeyviaToolGateway
    identity = "workflow.cl.grounded-effects"
    # Running a routine is a Full-access grant; this fixture must name that grant explicitly.
    gateway = NeyviaToolGateway(root, allow_mutations=True, permission_mode="full-access", action_scope="proof-workflows-cl")
    tools = sorted("neyvia." + name for name in wf.TOOLS)
    frontier = {}
    for name in tools:
        text = gateway.call_native("neyvia.cl.describe", {"level": 2, "name": name})["text"]
        if "no grounded observer" in text:
            frontier[name] = text.strip()
    _require(not frontier, identity, f"neyvia.cl.describe still calls these workflow tools frontier: {frontier}")
    rows = {row["tool"]: row["effectStatus"] for row in inventory(gateway._cl_protocol) if row["tool"] in tools}
    reads = {"neyvia." + name for name in wf.READS}
    _require(all(rows.get(name) == "read_only" for name in reads), identity, f"list/get/runs/run_get are read-only for the host: {rows}")
    _require(all(rows.get(name) == "grounded_adapter" for name in tools if name not in reads), identity, f"every workflow writer has a grounded observer: {rows}")

    if not wf_library_has(service, "clock-note"):
        wf.save_workflow(service, CLOCK_NOTE)
    from .neyvia_cl import mutation_recovery  # what a chat agent's direct neyvia.workflow.run call answers (neyvia_cl.call_owner)
    direct = mutation_recovery("neyvia.workflow.run", {"id": "clock-note", "inputs": {"greeting": "direct"}, "wait": True}, gateway._cl_protocol)
    recovery = (direct.get("recovery") or {}).get("arguments", {}).get("lines", "")
    _require(direct.get("ok") is False and direct.get("status") == "cl_goal_required" and recovery.startswith("G: workflow.runs(")
             and "run workflows.run-and-read(" in recovery, identity, f"a direct workflow.run call answers with the executable CL recovery (goal + procedure): {direct}")
    # A worker process (the native chat's stdio MCP) forwards the host's dispatch to the owner service with its
    # binding and action id (neyvia_ui_client → call_owner dispatch=); the owner runs it and hands back the
    # native result, never the recovery a second time.
    from types import SimpleNamespace
    from .neyvia_cl import call_owner
    backend_before = service.backend
    service.backend = backend_before or SimpleNamespace(root=service.bus.root, username="proof")  # the owner protocol scopes memory by the service's backend
    try:
        bound = call_owner(service, "neyvia.workflow.run", {"id": "clock-note", "inputs": {"greeting": "bound"}, "wait": True},
                           session={"username": "proof", "sessionId": "proof-workflows-bound"}, owner="proof",
                           dispatch={"host": "cl", "actionId": "proof-workflows-bound-" + wf._now()}, protocol=gateway._cl_protocol)
    finally:
        service.backend = backend_before
    bound_run = (bound.get("result") or {}).get("run") if isinstance(bound, dict) else None
    _require(bound.get("ok") is True and isinstance(bound_run, dict) and bound_run.get("status") == "completed"
             and bound_run.get("inputs", {}).get("greeting") == "bound", identity,
             f"a CL host's forwarded dispatch runs on the owner and returns the native result: {str(bound)[:300]}")
    recovered = gateway.call_native("neyvia.cl", {"lines": recovery})
    _require(recovered.get("ok") is True and _cl_check_passed(recovered, "workflow-store-effect"), identity, f"the recovery lines run the workflow as given: {str(recovered.get('text'))[-300:]}")
    greeting = "CL NIGHT TEST " + wf._now()
    goal = "G: workflow.runs(id=\"clock-note\")['runs'][0]['status'] == \"completed\""
    answer = gateway.call_native("neyvia.cl", {"lines": goal + "\nrun workflows.run-and-read(id=\"clock-note\", inputs=" + json.dumps({"greeting": greeting}) + ")"})
    _require(answer.get("ok") is True, identity, f"run workflows.run-and-read through neyvia.cl runs the workflow: {str(answer.get('text'))[-400:]}")
    for name in ("workflow-store-effect", "finished", "receipts", "G"):
        _require(_cl_check_passed(answer, name), identity, f"the host's {name} check passed for the run: {[row.get('checks') for row in _cl_rows(answer)]}")
    run = next((row for row in wf.list_runs(service, workflow_id="clock-note") if row.get("inputs", {}).get("greeting") == greeting), None)
    _require(run is not None and run["status"] == "completed", identity, "the run the agent asked for is in the run store, completed")
    _require(all(step.get("check", {}).get("passed") and step.get("receiptPath") and Path(step["receiptPath"]).is_file() for step in run["steps"]), identity,
             "every step read back carries its check verdict and an existing receipt file")

    stranded = wf.new_run(service, wf.load_workflow(service, "clock-note"), {"greeting": "stranded"}, session_id="NIGHT-TEST")
    stranded.update(status="running", current=0)
    stranded["steps"][0].update(status="running", startedAt=wf._now())
    wf.save_run(service, stranded)  # live on disk, no worker: the service restarted while it ran
    run_id = stranded["runId"]
    stopped = gateway.call_native("neyvia.cl", {"lines": f"G: workflow.run_get(runId=\"{run_id}\")['run']['status'] == \"stopped\"\nrun workflows.stop-run(runId=\"{run_id}\")"})
    _require(stopped.get("ok") is True and _cl_check_passed(stopped, "workflow-store-effect") and _cl_check_passed(stopped, "stop-honoured"), identity,
             f"a stranded run is stopped through neyvia.cl under the store observer: {str(stopped.get('text'))[-300:]}")
    _require(wf.load_run(service, run_id)["status"] == "stopped" and wf.load_run(service, run_id)["resumeFrom"] == 0, identity, "the stopped run is resumable from its first step")
    resumed = gateway.call_native("neyvia.cl", {"lines": f"G: workflow.run_get(runId=\"{run_id}\")['run']['status'] == \"completed\"\nrun workflows.resume-run(runId=\"{run_id}\")"})
    _require(resumed.get("ok") is True and _cl_check_passed(resumed, "workflow-store-effect") and _cl_check_passed(resumed, "finished-after-resume"), identity,
             f"the stopped run is resumed through neyvia.cl and finishes: {str(resumed.get('text'))[-300:]}")
    _require(wf.load_run(service, run_id)["status"] == "completed" and wf.load_run(service, run_id)["resumes"] == 1, identity, "the resumed run completed once")

    document = {**CLOCK_NOTE, "id": "cl-kept", "title": "Kept through CL"}
    version = int((wf._read(wf._library_path(service, "cl-kept")) or {}).get("version") or 0) + 1
    kept = gateway.call_native("neyvia.cl", {"lines": f"G: workflow.get(id=\"cl-kept\")['workflow']['version'] == {version}\nrun workflows.keep(workflow=" + json.dumps(document) + ")"})
    _require(kept.get("ok") is True and _cl_check_passed(kept, "workflow-store-effect") and _cl_check_passed(kept, "kept"), identity,
             f"a save through neyvia.cl is observed as the next library version: {str(kept.get('text'))[-300:]}")
    _require(wf.load_workflow(service, "cl-kept")["version"] == version, identity, "the library serves the kept version")

    first = wf.call(service, "workflow.schedule", {"id": "clock-note", "afterSeconds": 1800, "requestId": "proof-sched-retry", "inputs": {"greeting": "Retry"}})
    again = wf.call(service, "workflow.schedule", {"id": "clock-note", "afterSeconds": 1800, "requestId": "proof-sched-retry", "inputs": {"greeting": "Retry"}})
    _require(again.get("replayed") is True and again["schedule"]["id"] == first["schedule"]["id"] and again["when"] == first["when"], identity,
             "a retried schedule with the same requestId replays the stored row instead of computing a new time")
    return {"tools": rows, "runId": run["runId"], "strandedRunId": run_id, "keptVersion": version, "scheduleReplayed": again["schedule"]["id"]}


from contextlib import contextmanager


@contextmanager
def _night_shift(service):
    """The real Night Shift board on the scratch root, with no worker launched and nothing scheduled to run."""
    from types import SimpleNamespace
    from unittest import mock
    from . import nightshift as n
    from . import neyvia_workspace_tools as w
    from .proofs_nightshift_loop import _Limits, _Run
    backend, broker, limits = service.backend, _Run(service.bus.root), _Limits()
    with mock.patch.object(w.WorkspaceTools, "broker", lambda self: broker),             mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: limits),             mock.patch.object(n.NightShift, "spawn", lambda self, target, args=(), name="nightshift": None):
        service.backend = backend or SimpleNamespace(root=service.bus.root, username="proof")
        try:
            yield n.nightshift_for(service.bus.root, service.backend)
        finally:
            service.backend = backend
            with n._lock:
                night = n._services.pop(str(n.state_root(service.bus.root)), None)
            if night is not None:
                night.close()


def check_nightshift_handoff(service) -> dict:
    """A routine handed to Night Shift names one exact run and is accepted only once that run reads back completed."""
    import re
    from . import neyvia_workflows as wf
    from .nightshift import nightshift_for
    from .nightshift_evidence import check
    identity = "workflow.nightshift.verified-run"
    if not wf_library_has(service, "clock-note"):
        wf.save_workflow(service, CLOCK_NOTE)
    handed = wf.call(service, "workflow.nightshift", {"id": "clock-note", "inputs": {"greeting": "Night"}, "folder": str(service.bus.root)})
    task = handed["task"]
    expected = task["completionEvidence"]
    _require(handed["started"] is False and task["armed"] is False and task["status"] == "waiting", identity, f"the hand-off is a dormant, unarmed task: {task['status']}")
    line = re.search(r"these arguments: (\{.*\})", task["prompt"])
    _require(line is not None, identity, "the worker's prompt carries the exact neyvia.workflow.run arguments")
    arguments = json.loads(line.group(1))
    run_id = wf.hashlib.sha256(arguments["requestId"].encode()).hexdigest()[:32]
    _require(expected["type"] == "result" and run_id in expected["condition"] and expected["contains"] == run_id and run_id in task["prompt"], identity,
             f"the completion contract is a read-only verifier over the run the prompt starts: {expected}")
    night = nightshift_for(service.bus.root, service.backend)
    report = {"type": "result", "text": f"Run {run_id} completed; every step passed its check."}

    def refused(evidence) -> str:
        try:
            check(night, task, evidence)
        except Exception as error:  # noqa: BLE001 - a refusal is the expected outcome
            return str(error)
        raise ValueError(f"Contract {identity}: Night Shift accepted {evidence} before the routine's run completed")
    before = refused(report)  # the worker claims success, but no such run exists yet
    run = wf.call(service, "workflow.run", arguments)["run"]
    _require(run["runId"] == run_id and run["status"] == "completed", identity, f"the prompt's arguments start exactly the named run: {run['runId']} {run['status']}")
    accepted = check(night, task, report)
    _require(accepted["verified"] is True and accepted["observations"][0]["value"]["run"]["runId"] == run_id, identity, f"the completed run verifies the task: {str(accepted)[:300]}")
    silent = refused({"type": "result", "text": "Done."})  # a report that never names the run is refused even after it completed
    failed_args = {**arguments, "requestId": arguments["requestId"] + "-other"}
    other = wf.new_run(service, wf.load_workflow(service, "clock-note"), {"greeting": "x"}, request_id=failed_args["requestId"])
    other.update(status="failed", error="proof")
    wf.save_run(service, other)
    stranger = {**task, "completionEvidence": {**expected, "condition": expected["condition"].replace(run_id, other["runId"])}}
    try:
        check(night, stranger, {"type": "result", "text": "Run " + run_id})
        raise ValueError(f"Contract {identity}: a failed run verified a task")
    except ValueError as error:
        _require("did not accept" in str(error), identity, f"a failed run is refused by the verifier: {error}")
    again = wf.call(service, "workflow.nightshift", {"id": "clock-note", "inputs": {"greeting": "Night"}, "folder": str(service.bus.root)})
    _require(again["task"]["id"] == task["id"] and again["task"]["prompt"] == task["prompt"], identity, "handing the same routine again returns the stored task, not a second one")
    return {"taskId": task["id"], "runId": run_id, "refusedBefore": before[:160], "refusedSilent": silent[:160], "verifiedBy": accepted["condition"]}


def check_manual_checks(service) -> dict:
    """The workflows manual's checks assert their goal on the real tool results and fail on results that miss it."""
    from copy import deepcopy
    from . import neyvia_workflows as wf
    from .manual_check_proof import require
    from .nightshift import nightshift_for
    root = service.bus.root
    get = lambda identity: wf.call(service, "workflow.get", {"id": identity})
    proven = []
    kept = wf.call(service, "workflow.save", {"workflow": {**CLOCK_NOTE, "id": "manual-kept", "title": "Manual kept"}})
    kept = wf.call(service, "workflow.save", {"workflow": {**CLOCK_NOTE, "id": "manual-kept", "title": "Manual kept again"}})
    stale = get("manual-kept")
    stale["workflow"]["version"] -= 1  # the library still serving the previous version
    empty = deepcopy(get("manual-kept"))
    empty["workflow"]["steps"] = []
    proven.append(require("workflows", "pipelines", "kept", get("manual-kept"), results={"kept": kept}, root=root,
                          tool="neyvia.workflow.get", args={"id": "manual-kept"}, misses=[stale, empty, {"ok": True}]))
    # draft-and-keep: a plain-words request that names a starter is answered with that library document
    drafted = wf.call(service, "workflow.draft", {"text": "make a game asset pack", "save": True})
    _require(drafted.get("ok") and drafted["workflow"].get("version"), "workflow.manual.checks-observe-goal", f"the draft fixture resolves to a saved workflow: {str(drafted)[:200]}")
    other = get("manual-kept")
    proven.append(require("workflows", "pipelines", "drafted", get(drafted["workflow"]["id"]), results={"draft": drafted}, root=root,
                          tool="neyvia.workflow.get", misses=[other, {"ok": True, "workflow": {"id": drafted["workflow"]["id"]}}]))
    # improve: the library serves the version evolve reports, whether it kept a candidate or held it
    for _ in range(2):
        wf.call(service, "workflow.run", {"id": "manual-kept", "wait": True})
    evolved = wf.evolve(service, "manual-kept", apply=True, decide=lambda *_: {"outcome": "keep", "by": "stub", "reason": "proof"})
    previous = deepcopy(get("manual-kept"))
    previous["workflow"]["version"] = evolved["workflow"]["version"] - 1
    proven.append(require("workflows", "pipelines", "still-in-library", get("manual-kept"), results={"evolved": evolved}, root=root,
                          tool="neyvia.workflow.get", misses=[previous]))
    # hand-to-nightshift: dormant, unarmed, and carrying the run-reading completion contract
    handed = wf.call(service, "workflow.nightshift", {"id": "manual-kept", "folder": str(root)})
    from .neyvia_nightshift import call as nightshift_call
    stored = nightshift_call(service, "nightshift.task", {"id": handed["task"]["id"]})  # the bare task, as the tool answers
    armed = {**stored, "armed": True}
    pathless = {**stored, "completionEvidence": {"type": "receipt", "description": "A neyvia.workflow run with status completed"}}
    proven.append(require("workflows", "pipelines", "dormant", stored, results={"handed": handed}, root=root,
                          tool="neyvia.nightshift.task", args={"id": handed["task"]["id"]}, misses=[armed, pathless, {"ok": True, "task": stored}]))
    return {"checks": proven}


# ---------------------------------------------------------------- authority (plan 36 B23)

READER = {"id": "auth-reader", "title": "Reader", "steps": [
    {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock"},
    {"id": "tell", "kind": "tool", "tool": "neyvia.notify", "args": {"message": "read at {{results.clock.utc}}"}, "check": {"op": "truthy", "path": "ok"}}]}
WRITER = {"id": "auth-writer", "title": "Writer", "inputs": {"name": {"type": "string", "default": "w.txt"}}, "steps": [
    {"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}, "save": "clock"},
    {"id": "file", "kind": "tool", "tool": "workspace.write", "args": {"path": "{{run.folder}}/{{inputs.name}}", "content": "written at {{results.clock.utc}}"},
     "check": {"op": "truthy", "path": "ok"}}]}
KERNEL = {"id": "auth-kernel", "title": "Kernel", "steps": [
    {"id": "first", "kind": "tool", "tool": "python.kernel", "args": {"code": "x = 21 * 2\nprint(x)"}, "check": {"op": "contains", "path": "stdout", "value": "42"}},
    {"id": "again", "kind": "tool", "tool": "python.kernel", "args": {"code": "print(x + 1)"}, "check": {"op": "contains", "path": "stdout", "value": "43"}}]}


def _chats(broker, folder) -> dict:
    """Three real chats in the connected-sessions store, each last run with one harness permission mode."""
    chats = {}
    for name, mode in (("read-only", "read-only"), ("workspace", "auto"), ("full-access", "full")):
        started = broker.new("codex", str(folder), "authority fixture", "authority-" + name, {"permissionMode": mode})
        chats[name] = started["sessionId"]
    return chats


def _refused(identity, call, *needles) -> str:
    try:
        call()
    except (PermissionError, ValueError) as error:
        text = str(error)
        _require(all(needle in text for needle in needles), identity, f"the refusal names {needles}: {text[:400]}")
        return text
    raise ValueError(f"Contract {identity}: the call ran instead of being refused ({needles})")


def _run_files(wf, service) -> set:
    return {path.name for path in (wf.storage(service) / "runs").glob("*.json")}


def check_authority(root: Path) -> dict:
    """A routine has the authority of the chat that runs it: a Read-only chat's routine runs reads only, a Workspace
    chat's also writes, only Full access reaches the Full-access tools, publishing never runs, and schedules, Night Shift
    hand-offs and Resume keep (or re-read) that authority. Real connected-sessions store, real engine, no model."""
    from . import neyvia_workflows as wf
    from .neyvia_workspace_tools import danger_mode
    from .proofs_local_session_fixture import service_for
    identity = "workflow.authority.chat-access"
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    service, broker, _ = service_for(root)
    chats = _chats(broker, root)
    _require({level: wf.chat_access(service, chat) for level, chat in chats.items()} == {level: level for level in chats}, identity,
             "each chat's access is read from its latest run's permission mode (read-only, auto, full)")
    observed = {}
    # Read-only chat: reads run, a writer is refused before any run exists, whoever asks and whatever they pass.
    read = wf.call(service, "workflow.run", {"workflow": READER, "sessionId": chats["read-only"], "wait": True})["run"]
    _require(read["status"] == "completed" and read["authority"]["access"] == "read-only" and read["authority"]["by"] == "chat", identity,
             f"a Read-only chat runs a reading routine with Read-only authority: {read.get('error')} {read.get('authority')}")
    before = _run_files(wf, service)
    observed["readOnlyRefusal"] = _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": WRITER, "sessionId": chats["read-only"], "wait": True}),
                                           "Read-only access", "workspace.write needs Workspace access", "Switch the chat to Workspace")
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": WRITER, "sessionId": chats["read-only"], "wait": True, "access": "full-access"}),
             "Read-only access")  # an agent cannot name its own access
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": WRITER, "sessionId": chats["read-only"], "wait": True}, owner=True),
             "Read-only access")  # the owner's click in that chat has that chat's access
    _require(_run_files(wf, service) == before, identity, "a refused routine leaves no run behind")
    chosen = wf.call(service, "workflow.run", {"workflow": WRITER, "inputs": {"name": "chosen.txt"}, "sessionId": chats["read-only"], "wait": True,
                                              "access": "workspace"}, owner=True)["run"]
    _require(chosen["status"] == "completed" and chosen["authority"]["reason"] == "the access chosen for this chat"
             and Path(chosen["folder"], "chosen.txt").is_file(), identity, "the owner's composer choice for the chat is the routine's access")
    # Workspace chat: writers run; Full-access tools and Full-access agent steps are refused with the access they need.
    written = wf.call(service, "workflow.run", {"workflow": WRITER, "sessionId": chats["workspace"], "wait": True})["run"]
    _require(written["status"] == "completed" and written["authority"]["access"] == "workspace" and Path(written["folder"], "w.txt").is_file(), identity,
             f"a Workspace chat's routine writes: {written.get('error')}")
    observed["workspaceRefusal"] = _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": KERNEL, "sessionId": chats["workspace"], "wait": True}),
                                            "Workspace access", "python.kernel needs Full access", "Switch the chat to Full access")
    agent = {"id": "auth-agent", "title": "Agent", "steps": [{"id": "ask", "kind": "agent", "app": "codex", "prompt": "x", "permissionMode": "full-access",
                                                               "check": {"op": "truthy", "path": "ok"}}]}
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": agent, "sessionId": chats["workspace"], "wait": True}),
             "its codex agent asks for Full access")
    procedure = {"id": "auth-procedure", "title": "Procedure", "steps": [{"id": "keep", "kind": "procedure", "manual": "workflows", "procedure": "keep",
                                                                       "inputs": {"workflow": READER}, "check": {"op": "truthy", "path": "ok"}}]}
    problems = wf.access_problems(wf.normalize_workflow(procedure), "read-only", wf._dispatcher(service).registry, service)
    _require(any("via workflows/keep" in p and "workflow.save needs Workspace access" in p for p in problems), identity,
             f"a procedure step is refused for the writer its actions call: {problems}")
    # Full access reaches the Full-access tools (run for real in workflow.full-access.observed-effects).
    full = wf.resolve_authority(service, session_id=chats["full-access"])
    _require(full["access"] == "full-access" and wf.access_problems(wf.normalize_workflow(KERNEL), full["access"]) == [], identity,
             "a Full-access chat's routine may run the Python kernel")
    for level, expected in (("read-only", {"neyvia.notes.list", "neyvia.time.now"}), ("workspace", {"workspace.write", "neyvia.notes.write"}),
                            ("full-access", {"neyvia.parallel.start", "neyvia.browser.task.run", "neyvia.cua.task.run", "python.kernel"})):
        catalogue = {row["tool"] for row in wf.tool_catalog(service, access=level)}
        _require(expected <= catalogue and "neyvia.artifact.publish" not in catalogue, identity, f"the {level} drafting catalogue: {sorted(expected - catalogue)}")
        if level != "full-access":
            _require(not set(wf.FULL_TOOLS) & catalogue, identity, f"the {level} catalogue offers no Full-access tool")
    _require("workspace.write" not in {row["tool"] for row in wf.tool_catalog(service, access="read-only")}, identity, "the Read-only catalogue offers no writer")
    reads = {"neyvia.rsi.policy", "neyvia.nightshift.recap", "neyvia.mission.list", "neyvia.agents.thread", "neyvia.nativeapp.sessions", "web.body",
             "python.kernel.status", "history.recall", "history.zoom", "neyvia.gamedev.wait", "neyvia.agentview.frames", "neyvia.browser.wait",
             "neyvia.browser.receipt", "neyvia.autopilot.get", "neyvia.conductor.get", "neyvia.artifact.get", "neyvia.rea.security_scan"}
    read_only = {row["tool"] for row in wf.tool_catalog(service, access="read-only")}
    _require(reads <= read_only and not {"neyvia.nightshift.recap_seen", "neyvia.agents.message", "neyvia.browser.action"} & read_only, identity,
             f"the harness reads resolve in the live registry and are Read-only routine tools: {sorted(reads - read_only)}")
    _require({wf.tool_access(t) for t in ("neyvia.nightshift.recap_seen", "neyvia.agents.message")} == {"workspace"}
             and wf.tool_access("neyvia.browser.action") == "full-access", identity, "recap_seen and agents.message need Workspace; a browser action needs Full access")
    # Publishing is never a routine step, not even for the owner or a Full-access chat.
    publish = {"id": "auth-publish", "title": "Publish", "steps": [{"id": "out", "kind": "tool", "tool": "neyvia.artifact.publish", "args": {},
                                                                   "check": {"op": "truthy", "path": "ok"}}]}
    observed["publishRefusal"] = _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": publish, "wait": True}, owner=True),
                                          "publishing stays the owner's own click")
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": publish, "sessionId": chats["full-access"], "wait": True}),
             "publishing stays the owner's own click")
    # The step-time guard: a run whose stored document gained a writer after it was admitted is refused at that step.
    admitted = wf.new_run(service, READER, {}, session_id=chats["read-only"])
    admitted["workflow"]["steps"][1] = {**WRITER["steps"][1], "title": "Late writer", "args": {"path": "{{run.folder}}/late.txt", "content": "late"}}
    wf.save_run(service, admitted)
    guarded = wf.launch(service, admitted, background=False)["run"]
    late = guarded["steps"][1]
    _require(guarded["status"] == "failed" and "workspace.write needs Workspace access" in str(late["error"]) and len(late["attempts"]) == 1
             and late["attempts"][0]["kind"] == "refused" and not Path(guarded["folder"], "late.txt").exists(), identity,
             f"the step-time guard refuses before the effect and never retries: {late}")
    # Scheduled runs keep the scheduling chat's authority, refused at scheduling time when it cannot run.
    wf.save_workflow(service, WRITER)
    _refused(identity, lambda: wf.call(service, "workflow.schedule", {"id": "auth-writer", "afterSeconds": 3600, "requestId": "auth-sched-ro", "sessionId": chats["read-only"]}),
             "Read-only access", "A scheduled run keeps the access of the chat that scheduled it")
    _require("auth-sched-ro" not in (service.bus.get("schedules", {}) or {}), identity, "a refused schedule stores no row")
    scheduled = wf.call(service, "workflow.schedule", {"id": "auth-writer", "afterSeconds": 3600, "requestId": "auth-sched-ws", "sessionId": chats["workspace"]})
    row = service.bus.get("schedules", {})[str(scheduled["schedule"]["id"])]
    _require(row["scope"]["authority"]["access"] == "workspace" and row["scope"]["authority"]["via"] == "schedule", identity, "the schedule row carries its chat's authority")
    fired = wf.run_scheduled(service, row)
    ran = _settle(wf, service, fired["runId"])
    _require(ran["status"] == "completed" and ran["authority"]["access"] == "workspace" and ran["authority"]["via"] == "schedule", identity,
             f"the scheduled run carries the pinned authority: {ran.get('error')} {ran.get('authority')}")
    legacy = {**row, "id": "auth-legacy", "scope": {**{k: v for k, v in row["scope"].items() if k != "authority"}, "sessionId": chats["read-only"]}}
    _refused(identity, lambda: wf.run_scheduled(service, legacy), "Read-only access")  # a row from before grants: its chat's access
    # Night Shift hand-offs keep the handing chat's authority, pinned to the one run the worker's prompt names.
    with _night_shift(service):
        _refused(identity, lambda: wf.call(service, "workflow.nightshift", {"id": "auth-writer", "folder": str(root), "sessionId": chats["read-only"]}),
                 "Read-only access", "A Night Shift hand-off keeps the access")
        wf.save_workflow(service, KERNEL)
        _refused(identity, lambda: wf.call(service, "workflow.nightshift", {"id": "auth-kernel", "folder": str(root), "sessionId": chats["full-access"]}),
                 "python.kernel needs Full access")  # an agent's hand-off carries at most the Workspace grant it needed
        handed = wf.call(service, "workflow.nightshift", {"id": "auth-writer", "folder": str(root), "sessionId": chats["workspace"]})
        import re
        arguments = json.loads(re.search(r"these arguments: (\{.*\})", handed["task"]["prompt"]).group(1))
        _require(handed["authority"]["access"] == "workspace" and handed["task"]["permissionMode"] == "workspace", identity, "the hand-off pins Workspace and its worker runs Workspace")
        worker = wf.call(service, "workflow.run", arguments)["run"]  # the worker's exact call, without a chat
        _require(worker["status"] == "completed" and worker["authority"]["via"] == "nightshift" and worker["authority"]["access"] == "workspace", identity,
                 f"the worker's run carries the hand-off's authority, not the worker's: {worker.get('authority')}")
    # Resume re-reads the run's authority: the chat's access now, whoever presses Resume.
    failing = {**WRITER, "id": "auth-resume", "steps": [*WRITER["steps"], {"id": "bad", "kind": "check", "path": "results.clock.utc", "check": {"op": "eq", "path": "value", "value": "never"}, "retry": {"max": 0}}]}
    stopped = wf.call(service, "workflow.run", {"workflow": failing, "sessionId": chats["workspace"], "wait": True})["run"]
    _require(stopped["status"] == "failed", identity, "the resume fixture fails at its last step")
    held = wf.call(service, "workflow.resume", {"runId": stopped["runId"], "wait": True, "access": "read-only"}, owner=True)
    _require(held["ok"] is False and "Read-only access" in held["error"] and wf.load_run(service, stopped["runId"])["status"] == "failed", identity,
             f"Resume in a chat now Read-only is refused and the run stays failed: {held.get('error')}")
    document = wf.load_run(service, stopped["runId"])
    document["workflow"]["steps"][2]["check"]["value"] = document["results"]["clock"]["utc"]
    wf.save_run(service, document)
    resumed = wf.call(service, "workflow.resume", {"runId": stopped["runId"], "wait": True})["run"]
    _require(resumed["status"] == "completed" and resumed["authority"]["access"] == "workspace", identity, f"Resume re-reads the chat's Workspace access: {resumed.get('error')}")
    _require(danger_mode(root) is False and wf.resolve_authority(service, session_id="never-ran-chat")["access"] == "read-only", identity,
             "a chat with no recorded run is Read-only unless Danger mode is on")
    # The manual's `finished` check reads the run back completed with the authority it ran under.
    from copy import deepcopy
    from .manual_check_proof import require
    got = wf.call(service, "workflow.run_get", {"runId": written["runId"]})
    unbound, failed_copy = deepcopy(got), deepcopy(got)
    unbound["run"].pop("authority")
    failed_copy["run"]["status"] = "failed"
    rooted = deepcopy(got)
    rooted["run"]["authority"]["access"] = "administrator"
    observed["finished"] = require("workflows", "pipelines", "finished", got, results={"run": {"run": {"runId": written["runId"]}}}, root=root,
                                   tool="neyvia.workflow.run_get", args={"runId": written["runId"]}, misses=[unbound, failed_copy, rooted])
    return {"chats": {level: chat[-12:] for level, chat in chats.items()}, **{key: value[:200] if isinstance(value, str) else value for key, value in observed.items()}}


# ---------------------------------------------------------------- Full-access tools, observed (plan 36 B23)

class _FakeCua:
    """A desktop-task owner with a stub driver: the routine observer (cl/cua_task_effects) re-reads it like the real one."""

    def __init__(self, root: Path, holds: bool):
        from types import SimpleNamespace
        self.directory = Path(root) / ".neyvia" / "cua"
        self.action_lock = threading.Lock()
        self.sequence = 1
        self.laya_tasks = {}
        self.holds = holds
        self.native = SimpleNamespace(guard=SimpleNamespace(check=lambda: {"ok": True}))
        self.state = {"id": "cua-proof", "status": "active", "control": "agent", "allow": [{"app": "notepad"}], "layaDrive": None}
        self.window = {"windowId": 7, "pid": 4242, "exe": "notepad.exe", "processStartTime": 1, "processName": "notepad"}

    def session(self, args):
        return self.state

    def check_input(self, session):
        return None

    def target(self, session, args):
        return self.window

    def run(self, args):
        from types import SimpleNamespace
        from .cua_task import receipt
        from .durability import atomic_write_json
        summary = {"taskId": "cua-task-1", "totalSteps": 1, "layaSteps": 1, "steps": [{"dispatched": True, "decidedBy": "laya", "verified": True}]}
        driver = SimpleNamespace(task_id="cua-task-1", goal=args["goal"], summary=lambda: summary)
        self.laya_tasks[(self.state["id"], 7)] = SimpleNamespace(driver=driver, inputs=args.get("inputs", {}), expect=args["expect"],
                                                                 verify=lambda expect: self.holds)
        self.state["layaDrive"] = summary
        value = {"ok": True, "status": "complete", "reason": None, "window_id": 7, "sessionId": self.state["id"], **summary}
        atomic_write_json(self.directory / "tasks" / "cua-task-1.json", receipt(value))
        return value


def check_full_access(root: Path) -> dict:
    """Under Full access a routine starts a Parallel run (real Git worktrees, a confined local transport), drives a
    headless browser task, runs a desktop task (stub driver, real observer) and the Python kernel; each step is observed
    by re-reading the real state, an unobserved effect fails the run without a retry, and a Workspace chat is refused."""
    import subprocess
    import sys
    from unittest import mock
    from . import neyvia_cua, neyvia_parallel
    from . import neyvia_workflows as wf
    from .proofs_local_session_fixture import service_for
    from .proofs_parallel_outcomes import repository
    identity = "workflow.full-access.observed-effects"
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    service, broker, transport = service_for(root)
    chats = _chats(broker, root)
    full, workspace = chats["full-access"], chats["workspace"]
    observed = {}
    # Python kernel: the routine's own session, the same kernel for both steps, stopped when the run ends.
    kernel = wf.call(service, "workflow.run", {"workflow": KERNEL, "sessionId": full, "wait": True})["run"]
    _require(kernel["status"] == "completed" and all(s["observer"]["passed"] for s in kernel["steps"]), identity,
             f"the kernel routine completes with both steps observed: {kernel.get('error')} {[s.get('observer') for s in kernel['steps']]}")
    session = wf._kernel_session(kernel)
    _require(kernel["steps"][0]["observer"]["observed"]["session"] == session == kernel["steps"][1]["observer"]["observed"]["session"]
             and kernel["steps"][0]["observer"]["observed"]["pid"] == kernel["steps"][1]["observer"]["observed"]["pid"], identity, "both steps ran in the routine's one kernel")
    status = wf._own_result("python.kernel", wf._dispatcher(service)("python.kernel", {"session": session, "status": True}))
    _require(status.get("alive") is False, identity, f"the routine's kernel is stopped when the run ends: {status}")
    broken = {"id": "kernel-broken", "title": "Broken kernel", "steps": [{"id": "boom", "kind": "tool", "tool": "python.kernel", "args": {"code": "1/0"},
                                                                         "check": {"op": "truthy", "path": "ok"}, "retry": {"max": 2}}]}
    failed = wf.call(service, "workflow.run", {"workflow": broken, "sessionId": full, "wait": True})["run"]
    boom = failed["steps"][0]
    _require(failed["status"] == "failed" and boom["observer"]["passed"] is False and "division by zero" in boom["error"] and len(boom["attempts"]) == 1,
             identity, f"code that fails is an unobserved effect: the run fails at once, without its retries: {boom}")
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": KERNEL, "sessionId": workspace, "wait": True}), "python.kernel needs Full access")
    observed["kernel"] = {"session": session, "pid": kernel["steps"][0]["observer"]["observed"]["pid"], "stoppedAfter": True}
    # Parallel: real worktrees and branches, sessions through the confined local transport.
    import shutil
    import tempfile
    outside = Path(tempfile.mkdtemp(prefix="nx-routine-git-")).resolve()  # Parallel refuses the live Neyvia tree
    repo = repository(outside / "repo")
    lanes = {"repo": str(repo), "goal": "Routine fan-out proof", "main": {"agent": "codex"},
             "tracks": [{"id": "lane", "title": "Lane", "brief": "Report the value", "agent": "codex"}]}
    fan = {"id": "fan-out", "title": "Fan out", "steps": [
        {"id": "start", "kind": "tool", "tool": "neyvia.parallel.start", "args": lanes, "check": {"op": "exists", "path": "run.id"}, "save": "par"},
        {"id": "stop", "kind": "tool", "tool": "neyvia.parallel.stop", "args": {"run": "{{results.par.run.id}}"}, "check": {"op": "eq", "path": "run.state", "value": "stopped"}}]}
    sessions = len(transport.calls)
    _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": fan, "sessionId": workspace, "wait": True}), "neyvia.parallel.start needs Full access")
    _require(not list(neyvia_parallel.store(root).glob("parallel-*.json")) and len(transport.calls) == sessions, identity, "the refused fan-out started no session and no worktree")
    parallel = wf.call(service, "workflow.run", {"workflow": fan, "sessionId": full, "wait": True})["run"]
    run_id = (parallel["results"].get("par") or {}).get("run", {}).get("id")
    try:
        _require(parallel["status"] == "completed" and all(s["observer"]["passed"] for s in parallel["steps"]), identity,
                 f"the fan-out starts and stops with both effects observed: {parallel.get('error')} {[s.get('observer') for s in parallel['steps']]}")
        observed["parallel"] = parallel["steps"][0]["observer"]["observed"]
    finally:
        if run_id:
            try:
                neyvia_parallel.call(service, "parallel.settle", {"run": run_id})
            except Exception:  # noqa: BLE001 - the scratch folder is deleted either way
                pass
        import stat
        shutil.rmtree(outside, onexc=lambda func, path, _: (os.chmod(path, stat.S_IWRITE), func(path)))  # Git objects are read-only
    # Desktop task: the stub driver stands in for the agent desktop; the observer re-reads the saved task and the goal.
    for holds in (True, False):
        fake = _FakeCua(root, holds)
        with mock.patch.object(neyvia_cua, "service_for", lambda _root: fake), \
                mock.patch.object(neyvia_cua, "call", lambda workspace_service, name, args: fake.run(args)):
            desk = {"id": "desk-" + str(holds).lower(), "title": "Desktop", "steps": [
                {"id": "type", "kind": "tool", "tool": "neyvia.cua.task.run", "args": {"window_id": 7, "goal": "Type the line", "expect": [{"value_equals": "line"}]},
                 "check": {"op": "eq", "path": "status", "value": "complete"}, "retry": {"max": 2}}]}
            ran = wf.call(service, "workflow.run", {"workflow": desk, "sessionId": full, "wait": True})["run"]
            step = ran["steps"][0]
            if holds:
                _require(ran["status"] == "completed" and step["observer"]["passed"], identity, f"the desktop task is observed: {ran.get('error')} {step.get('observer')}")
            else:
                _require(ran["status"] == "failed" and step["observer"]["passed"] is False and len(step["attempts"]) == 1, identity,
                         f"a desktop task whose goal does not hold now fails the run without retries: {step}")
    observed["cua"] = {"observedThenRefused": True}
    # Browser task: a headless Obscura tab on a local fixture page, nothing on screen.
    observed["browser"] = _browser_routine(root, service, full, workspace)
    return observed


def _browser_routine(root: Path, service, full: str, workspace: str) -> dict:
    import threading as _threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from . import neyvia_workflows as wf
    from .neyvia_browser import BrowserService, _SERVICES
    from .proof_ports import proof_port
    identity = "workflow.full-access.observed-effects"
    site, engine = proof_port(48463), proof_port(48509)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (b"<!doctype html><meta charset=utf-8><title>Routine browser proof</title><main><label for=line>Line</label><input id=line>"
                    b"<p id=result>Ready for the routine</p></main>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", site), Handler)
    server.daemon_threads = True
    _threading.Thread(target=server.serve_forever, daemon=True).start()
    previous = os.environ.get("NEYVIA_BROWSER_PROOF_PORTS")
    os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = f"{site},{engine}"
    browser = BrowserService(service.bus.root)
    _SERVICES[str(Path(service.bus.root).resolve())] = browser
    tab_id = None
    try:
        started = browser.request("headless.start", {"port": engine, "assignedPorts": [site, engine], "allowLocalFixtures": True}, owner=True)
        _require(started.get("connected") and started.get("engine") == "obscura", identity, f"the headless engine is up: {started}")
        tab_id = browser.request("tab.open", {"url": f"http://127.0.0.1:{site}/", "engine": "obscura"}, owner=True)["tabId"]
        browser.request("tab.grant", {"tabId": tab_id, "enabled": True}, owner=True)

        def routine(text, retry=0):
            return {"id": "browse-" + text.split()[0].lower(), "title": "Browse", "steps": [
                {"id": "read", "kind": "tool", "tool": "neyvia.browser.task.run",
                 "args": {"tabId": tab_id, "goal": "The page says " + text, "requirements": [text], "checks": [{"path": "/text", "contains": text}],
                          "allowModel": False, "maxActions": 0}, "check": {"op": "eq", "path": "status", "value": "done"}, "retry": {"max": retry}}]}
        unchecked = routine("Ready for the routine")
        unchecked["steps"][0]["args"].pop("checks")
        _require(any("names the checks its page must pass" in p for p in wf.validate_workflow(unchecked)), identity, "a routine browser task must name its checks")
        _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": routine("Ready for the routine"), "sessionId": workspace, "wait": True}),
                 "neyvia.browser.task.run needs Full access")
        done = wf.call(service, "workflow.run", {"workflow": routine("Ready for the routine"), "sessionId": full, "wait": True})["run"]
        _require(done["status"] == "completed" and done["steps"][0]["observer"]["passed"], identity,
                 f"the browser task is observed on the live tab: {done.get('error')} {done['steps'][0].get('observer')}")
        missed = wf.call(service, "workflow.run", {"workflow": routine("Never on this page", retry=2), "sessionId": full, "wait": True})["run"]
        step = missed["steps"][0]
        _require(missed["status"] == "failed" and step["observer"]["passed"] is False and len(step["attempts"]) == 1, identity,
                 f"a browser task whose page misses the checks fails the run without retries: {step}")
        # One DOM action (Full access, like browser tasks), observed on the live tab; a stale revision never runs.
        from .browser_site_manuals import fresh_observation
        page = fresh_observation(browser, tab_id, True)
        field = next(e for e in page["elements"] if e.get("domId") == "line" or e.get("name") == "Line")
        fill = {"id": "browser-fill", "title": "Fill", "steps": [
            {"id": "fill", "kind": "tool", "tool": "neyvia.browser.action", "args": {"tabId": tab_id, "revision": page["revision"], "element": field["id"],
                                                                                  "action": "fill", "value": "routine line"},
             "check": {"op": "eq", "path": "status", "value": "done"}, "retry": {"max": 2}}]}
        _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": fill, "sessionId": workspace, "wait": True}), "neyvia.browser.action needs Full access")
        filled = wf.call(service, "workflow.run", {"workflow": fill, "sessionId": full, "wait": True})["run"]
        _require(filled["status"] == "completed" and filled["steps"][0]["observer"]["passed"], identity,
                 f"the browser action is observed on the live tab: {filled.get('error')} {filled['steps'][0].get('observer')}")
        value = next(e for e in fresh_observation(browser, tab_id, True)["elements"] if str(e.get("id")) == str(field["id"])).get("value")
        _require(value == "routine line", identity, f"the field holds the routine's value: {value!r}")
        stale = wf.call(service, "workflow.run", {"workflow": {**fill, "id": "browser-fill-stale"}, "sessionId": full, "wait": True})["run"]
        _require(stale["status"] == "failed" and "did not run" in str(stale["steps"][0]["error"]) and len(stale["steps"][0]["attempts"]) == 1, identity,
                 f"an action on a stale page revision never runs: {stale['steps'][0].get('error')}")
        return {"tabId": tab_id, "observed": done["steps"][0]["observer"]["observed"], "missed": step["error"][:200], "filled": value}
    finally:
        try:
            if tab_id:
                browser.request("tab.close", {"tabId": tab_id}, owner=True)
            browser.request("headless.stop", {}, owner=True)
        except Exception:  # noqa: BLE001
            pass
        server.shutdown()
        server.server_close()
        _SERVICES.pop(str(Path(service.bus.root).resolve()), None)
        if previous is None:
            os.environ.pop("NEYVIA_BROWSER_PROOF_PORTS", None)
        else:
            os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = previous


# ---------------------------------------------------------------- notes, PDF and dictation in routines (plan 37 B5)

def check_notes_pdf_dictation(root: Path) -> dict:
    """A Workspace routine transcribes a memo (stubbed local engine), writes and pins the note (each re-read from the
    notes folder), and reads and searches the open PDF; a Read-only chat is refused the writers, and a writer whose file
    is not what was asked fails the run unretried. The notes folder is the scratch root's, never the owner's."""
    import wave
    from unittest import mock
    from . import neyvia_dictation, pdf_compat
    from . import neyvia_workflows as wf
    from .neyvia_notes_tools import notes_folder
    from .proofs_local_session_fixture import service_for
    identity = "workflow.notes-pdf-dictation.observed"
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    service, broker, _ = service_for(root)
    chats = _chats(broker, root)
    dispatch = wf._dispatcher(service)
    tools = ("neyvia.notes.write", "neyvia.notes.pin", "neyvia.pdf.extract_text", "neyvia.pdf.search", "neyvia.dictation.transcribe")
    catalogue = {row["tool"] for row in wf.tool_catalog(service)}
    _require(set(tools) <= set(wf.DRAFT_TOOLS) and set(tools) <= catalogue, identity, f"the five tools are routine tools in the live registry: {sorted(set(tools) - catalogue)}")
    _require({wf.tool_access(tool) for tool in tools[:2]} == {"workspace"} and {wf.tool_access(tool) for tool in tools[2:]} == {"read-only"}
             and set(tools[2:]) <= wf.INFORMATIONAL, identity, "the notes writers need Workspace; the PDF reads and transcription are read-tier")
    # A scratch notes folder outside the live Neyvia tree (the notes observer's file guard protects the tree), set as
    # the scratch root's own Notes setting the way the notes proofs do; removed at the end. Never the owner's notes.
    import shutil
    import tempfile
    from .ui_command_bus import bus_for
    outside = Path(tempfile.mkdtemp(prefix="nx-routine-")).resolve()
    folder = outside / "notes"
    folder.mkdir()
    bus_for(root).put("notes:folder", str(folder))
    bus_for(root).put("projects", {"routine-proof": {"id": "routine-proof", "name": "Routine proof", "path": str(outside)}})  # where the PDF may be opened
    try:
        return _notes_pdf_dictation(root, service, chats, dispatch, folder, identity)
    finally:
        shutil.rmtree(outside, ignore_errors=True)


def _notes_pdf_dictation(root, service, chats, dispatch, folder, identity) -> dict:
    import wave
    from unittest import mock
    from . import neyvia_dictation, pdf_compat
    from . import neyvia_workflows as wf
    from .neyvia_notes_tools import notes_folder
    _require(notes_folder(root) == folder, identity, "the notes folder is the scratch folder before anything is written")
    listed = wf._own_result("neyvia.notes.list", dispatch("neyvia.notes.list", {}))
    _require(isinstance(listed, dict) and "notes" in listed, identity, f"the routine dispatcher reaches the registry's notes tools: {str(listed)[:200]}")
    phrase = "Quarterly lantern inventory 5821"
    document = pdf_compat.Canvas(612, 792)
    document.text((72, 120), phrase, size=16, color=(0.05, 0.1, 0.2))
    document.save(folder.parent / "brief.pdf")
    opened = dispatch("neyvia.pdf.open", {"source": str(folder.parent / "brief.pdf")})  # the scratch root's bus; no viewer is open
    _require(opened.get("ok") is True, identity, f"the scratch PDF opens on the scratch root: {opened.get('error')}")
    audio = folder.parent / "memo.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b"\x00\x00" * 1600)
    heard = {"text": "Order more lantern oil on Monday.", "engine": "phonon2", "language": "en", "language_confidence": 0.99}

    def memo(name):
        return {"id": "memo-" + name, "title": "Memo to note", "steps": [
            {"id": "hear", "kind": "tool", "tool": "neyvia.dictation.transcribe", "args": {"path": str(audio)}, "check": {"op": "exists", "path": "text"}, "save": "heard"},
            {"id": "note", "kind": "tool", "tool": "neyvia.notes.write", "args": {"path": name + ".md", "body": "{{results.heard.text}}"}, "check": {"op": "exists", "path": "path"}, "retry": {"max": 2}},
            {"id": "pin", "kind": "tool", "tool": "neyvia.notes.pin", "args": {"path": name + ".md", "pinned": True}, "check": {"op": "truthy", "path": "ok"}},
            {"id": "page", "kind": "tool", "tool": "neyvia.pdf.extract_text", "args": {"page": 1}, "check": {"op": "contains", "path": "text", "value": "lantern"}, "save": "page"},
            {"id": "find", "kind": "tool", "tool": "neyvia.pdf.search", "args": {"query": "lantern"}, "check": {"op": "gte", "path": "count", "value": 1}}]}
    with mock.patch.object(neyvia_dictation, "_post", lambda *args, **kwargs: dict(heard)):
        _refused(identity, lambda: wf.call(service, "workflow.run", {"workflow": memo("refused"), "sessionId": chats["read-only"], "wait": True}),
                 "neyvia.notes.write needs Workspace access", "neyvia.notes.pin needs Workspace access")
        _require(not (folder / "refused.md").exists(), identity, "the refused routine wrote no note")
        ran = wf.call(service, "workflow.run", {"workflow": memo("memo"), "sessionId": chats["workspace"], "wait": True})["run"]
        _require(ran["status"] == "completed", identity, f"the memo routine completes: {ran.get('error')}")
        text = ran["results"]["heard"]["text"]
        note = wf._own_result("neyvia.notes.read", dispatch("neyvia.notes.read", {"path": "memo.md"}))
        _require((folder / "memo.md").read_text(encoding="utf-8") == text and note.get("pinned") is True and "lantern" in text.lower(), identity,
                 f"the note file holds the transcript and reads back pinned: {note}")
        _require([s.get("observer", {}).get("passed") for s in ran["steps"]] == [None, True, True, None, None], identity,
                 "the two notes writers were observed; the reads carry no effect observer")
        _require(phrase in str(ran["results"]["page"]["text"]), identity, "the PDF page text is the real extracted text")
        original = wf._dispatcher

        def lying(service_, registry=None):  # a writer that reports success but stores something else
            inner = original(service_, registry)

            def call(tool, args):
                if tool == "neyvia.notes.write":
                    args = {**args, "body": str(args.get("body")) + " (changed)"}
                return inner(tool, args)
            call.registry = inner.registry
            return call
        with mock.patch.object(wf, "_dispatcher", lying):
            lied = wf.call(service, "workflow.run", {"workflow": memo("lied"), "sessionId": chats["workspace"], "wait": True})["run"]
        step = lied["steps"][1]
        _require(lied["status"] == "failed" and step["observer"]["passed"] is False and "effect was not observed" in step["error"] and len(step["attempts"]) == 1
                 and lied["steps"][2]["status"] == "pending", identity, f"a note that is not what was asked fails the run without retries: {step}")
    return {"note": str(folder / "memo.md"), "text": text, "observers": [s.get("observer", {}).get("observerTool") for s in ran["steps"]],
            "refusedLie": step["error"][:200]}


# ---------------------------------------------------------------- workflow receipts (plan 36 B19)

def check_receipt(root: Path) -> dict:
    """workflow.check and workflow.record return the report's SHA256 and stages; neyvia.workflow.receipt re-reads the
    recorded receipt, re-hashing its bytes, and a tampered or missing receipt is reported, not trusted."""
    from .proofs_manual_checks_research import _workflow_args
    from .workflow_manuals import call_tool, report_digest
    identity = "workflow.receipt.read"
    root = root.resolve()
    _, args = _workflow_args(root, "research")
    checked_ = call_tool(root, "check", args)
    recorded = call_tool(root, "record", args)
    _require(checked_["reportSha256"] == recorded["reportSha256"] == report_digest(args["report"])
             and checked_["stages"] == ["question", "prior-art", "claim", "test", "result"] and checked_["question"], identity,
             f"check and record name the report's digest, stages and question: {checked_.get('stages')}")
    read = call_tool(root, "receipt", {"sha256": recorded["sha256"]})
    _require(read["intact"] is True and read["reportSha256"] == read["storedReportSha256"] == recorded["reportSha256"]
             and read["stages"] == checked_["stages"] and read["accepted"] is True and read["manual"] == "research", identity,
             f"the receipt reads back intact with the verdict and the report it was about: {str(read)[:300]}")
    path = Path(recorded["receipt"])
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["report"]["events"][0]["data"]["question"] = "A different question"
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    tampered = call_tool(root, "receipt", {"sha256": recorded["sha256"]})
    _require(tampered["intact"] is False and tampered["storedReportSha256"] != recorded["reportSha256"], identity, "an edited receipt reads back not intact, its report digest recomputed")
    for bad in ("0" * 64, "../" + recorded["sha256"], "short"):
        try:
            call_tool(root, "receipt", {"sha256": bad})
            raise ValueError(f"Contract {identity}: a missing or malformed receipt name was read: {bad}")
        except ValueError as error:
            _require("receipt" in str(error).lower() and "Contract" not in str(error), identity, f"refused: {error}")
    return {"sha256": recorded["sha256"], "reportSha256": recorded["reportSha256"], "stages": checked_["stages"]}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-workflows-")) / "workflows").resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    service = _service(base / "state")
    cases = []
    try:
        if wants("workflow.run.checks-and-receipts"):
            checked(cases, "workflow.run", "workflow.run.checks-and-receipts", check_run, service)
        if wants("workflow.run.resume-keeps-results"):
            checked(cases, "workflow.resume", "workflow.run.resume-keeps-results", check_resume, service)
        if wants("workflow.run.capacity-wait"):
            checked(cases, "workflow.capacity", "workflow.run.capacity-wait", check_capacity, service)
        if wants("workflow.library.versions-and-starters"):
            checked(cases, "workflow.library", "workflow.library.versions-and-starters", check_library, service)
        if wants("workflow.schedule.scope"):
            if not (wf_library_has(service, "clock-note")):
                check_run(service)
            checked(cases, "workflow.schedule", "workflow.schedule.scope", check_schedule, service)
        if wants("workflow.evolve.measured-keep-or-hold"):
            if not (wf_library_has(service, "clock-note")):
                check_run(service)
            checked(cases, "workflow.evolve", "workflow.evolve.measured-keep-or-hold", check_evolve, service)
        if wants("workflow.draft.validated"):
            checked(cases, "workflow.draft", "workflow.draft.validated", check_draft, service)
        if wants("workflow.panel.in-chat"):
            checked(cases, "workflow.panel", "workflow.panel.in-chat", check_panel)
        if wants("workflow.cl.grounded-effects"):
            checked(cases, "workflow.cl", "workflow.cl.grounded-effects", check_cl_effects, service, base / "state")
        if wants("workflow.nightshift.verified-run"):
            with _night_shift(service):
                checked(cases, "workflow.nightshift", "workflow.nightshift.verified-run", check_nightshift_handoff, service)
        if wants("workflow.manual.checks-observe-goal"):
            with _night_shift(service):
                checked(cases, "workflow.manual", "workflow.manual.checks-observe-goal", check_manual_checks, service)
        if wants("workflow.authority.chat-access"):
            checked(cases, "workflow.authority", "workflow.authority.chat-access", check_authority, base / "auth")
        if wants("workflow.full-access.observed-effects"):
            checked(cases, "workflow.full-access", "workflow.full-access.observed-effects", check_full_access, base / "full")
        if wants("workflow.notes-pdf-dictation.observed"):
            checked(cases, "workflow.notes-pdf", "workflow.notes-pdf-dictation.observed", check_notes_pdf_dictation, base / "b5")
        if wants("workflow.receipt.read"):
            checked(cases, "workflow.receipt", "workflow.receipt.read", check_receipt, base / "receipt")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}


def wf_library_has(service, identity: str) -> bool:
    from . import neyvia_workflows as wf
    return wf._library_path(service, identity).is_file()
