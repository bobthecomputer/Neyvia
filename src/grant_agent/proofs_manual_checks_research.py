"""Contracts that the research, research-assistant, efficiency and game-dev manuals' own checks assert their goal.

Each case produces the goal's real tool result on a scratch root (the workflow evaluator over host-measured evidence
files, the Sol research route with its model and page capture held to local fixtures, the game-dev bridge service
with an in-process editor session, the Khronos glTF validator) and proves with ``manual_check_proof.require`` that the
manual's check passes on it and fails on results that miss the goal: a verdict for another manual or another score, a
receipt whose citations never resolved to a fetched source, a request that never succeeded, an asset with errors.
No model, provider or network call is made.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from queue import Empty, Queue
from types import SimpleNamespace
from unittest import mock

CONTRACTS = ("research.manual.checks-observe-goal", "efficiency.manual.checks-observe-goal", "efficiency.manual.fading-history-observes-goal",
             "research-assistant.manual.checks-observe-goal", "game-dev.manual.checks-observe-goal",
             "game-dev.manual.operate-exact-session-waits")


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


# ---------------------------------------------------------------- research and efficiency: the workflow evaluator

def _evidence(root: Path, receipts: dict) -> dict:
    """Write host measurements as receipt files and describe them as the public tool takes them (path + SHA256)."""
    described = {}
    for identity, measurement in receipts.items():
        relative = "evidence/" + identity + ".json"
        content = json.dumps(measurement, sort_keys=True).encode()
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(content)
        described[identity] = {"path": relative, "sha256": hashlib.sha256(content).hexdigest()}
    return described


def _research_report(item: dict, supported: bool) -> dict:
    test = item["evidence"]["derivative-test"]
    return {"events": [
        {"stage": "question", "data": {"question": f"Does the proposed derivative of (3*x*x+1)^(-{test['exponent']}) agree at x={test['x']}?"}},
        {"stage": "prior-art", "data": {"sources": [
            {"source": "Local course note on the chain rule", "finding": "d/dx f(g(x)) = f'(g(x)) * g'(x)"},
            {"source": "Central finite difference with step 1e-5", "finding": "Approximates the derivative with second-order error"}]}},
        {"stage": "claim", "data": {"prediction": "The proposed derivative matches the central finite difference within 1e-5 relative tolerance",
                                    "falsifier": "A relative disagreement above 1e-5 at the tested point"}},
        {"stage": "test", "data": {"receipt": "derivative-test"}},
        {"stage": "result", "data": {"supported": supported, "limitations": ["One tested point cannot prove the closed form everywhere"]}}],
        "result": {"supported": supported}}


def _efficiency_report() -> dict:
    return {"events": [
        {"stage": "paths", "data": {"available": ["script", "memory", "small-model", "big-model"]}},
        {"stage": "attempt", "data": {"path": "script", "reason": "An exact SHA256 is a deterministic host script", "receipt": "exact-read"}},
        {"stage": "measure", "data": {"receipt": "measured-cost"}},
        {"stage": "log", "data": {"receipt": "cost-ledger"}}], "result": {"path": "script"}}


def _workflow_args(root: Path, manual: str) -> tuple[dict, dict]:
    """The public check arguments for one frozen panel task: its real host measurements as receipt files and a
    conforming report. Research uses a task whose derivative test really succeeds."""
    from .workflow_panels import frozen_panels
    item = next(row for panel in frozen_panels(manual) for row in panel["items"]
                if manual != "research" or row["evidence"]["derivative-test"]["success"])
    root.mkdir(parents=True, exist_ok=True)
    report = _research_report(item, True) if manual == "research" else _efficiency_report()
    return item, {"evidence": _evidence(root, item["evidence"]), "manual": manual, "outcomeQuality": 0.9, "report": report, "tokens": 0}


def check_workflow_adhered(root: Path, manual: str) -> dict:
    """The workflow chapter's ``adhered`` check accepts only this manual's fully passed verdict at the host's score."""
    from .manual_check_proof import require
    from .workflow_manuals import call_tool
    identity = manual + ".manual.checks-observe-goal"
    root = (root / manual).resolve()
    item, args = _workflow_args(root, manual)
    report = args["report"]
    inputs = {key: args[key] for key in ("report", "evidence", "outcomeQuality", "tokens")}
    goal = call_tool(root, "check", args)
    _require(goal["accepted"] and not goal["errors"], identity, f"the host-measured {manual} report is accepted: {goal['errors']}")
    recorded = call_tool(root, "record", args)
    _require(Path(recorded["receipt"]).is_file() and recorded["sha256"], identity, "the record step persists its receipt")
    # Misses: the old `accepted == true` passed every one except the rejected report.
    other_root = root / "other-manual"
    _, other_args = _workflow_args(other_root, "efficiency" if manual == "research" else "research")
    other_manual = call_tool(other_root, "check", other_args)
    _require(other_manual["accepted"], identity, "the other manual's verdict is itself accepted (a real passing verdict, wrong manual)")
    rescored = call_tool(root, "check", {**args, "outcomeQuality": 0.4})
    retokened = call_tool(root, "check", {**args, "tokens": 120})
    misses = [other_manual, rescored, retokened, {"accepted": True}]
    if manual == "research":
        misses.append(call_tool(root, "check", {**args, "report": _research_report(item, False)}))  # result contradicts the test
    else:
        escalated = deepcopy(report)
        escalated["events"][1]["data"]["path"] = "big-model"  # escalation without observed cheaper failures
        misses.append(call_tool(root, "check", {**args, "report": escalated}))
    tampered = deepcopy(goal)
    tampered["errors"] = ["Required stages must occur once in chronological order"]
    misses.append(tampered)
    # The verdict must name the report it judged: a verdict without the digest and stages (the old shape), or with
    # the stages out of order, is not this report's verdict.
    unnamed = {key: value for key, value in goal.items() if key not in {"reportSha256", "stages"}}
    reordered = {**goal, "stages": list(reversed(goal["stages"]))}
    misses.extend([unnamed, reordered, {**goal, "reportSha256": "not-a-digest"}])
    if manual == "research":
        misses.append({**goal, "sources": goal["sources"][:1]})  # one source is not prior art compared
    else:
        misses.append({**goal, "chosenPath": "bigger-model"})
    proven = require(manual, "workflow", "adhered", goal, misses=misses, inputs=inputs, root=root,
                     tool="neyvia.workflow.check", args=args)
    # recorded: the receipt read back by its SHA256 is intact and is the verdict on exactly the report verified.
    read = call_tool(root, "receipt", {"sha256": recorded["sha256"]})
    results = {"verified": goal, "recorded": recorded}
    stale = {**read, "intact": False}
    other_report = {**read, "reportSha256": rescored["reportSha256"] if rescored["reportSha256"] != goal["reportSha256"] else "0" * 64,
                    "storedReportSha256": "0" * 64}
    other_receipt = call_tool(other_root, "receipt", {"sha256": call_tool(other_root, "record", other_args)["sha256"]})
    restaged = {**read, "stages": read["stages"][:-1]}
    receipt_misses = [stale, other_report, other_receipt, restaged, {"ok": True, "intact": True}]
    if manual == "research":
        receipt_misses.append({**read, "question": "A different question"})
    else:
        receipt_misses.append({**read, "chosenPath": "big-model"})
    recorded_proof = require(manual, "workflow", "recorded", read, misses=receipt_misses, inputs=inputs, results=results, root=root,
                             tool="neyvia.workflow.receipt", args={"sha256": recorded["sha256"]})
    return {"checks": [proven, recorded_proof], "gatesTotal": goal["gatesTotal"], "receiptSha256": recorded["sha256"],
            "reportSha256": goal["reportSha256"], "stages": goal["stages"]}


# ---------------------------------------------------------------- efficiency: fading chat history

DIAGNOSTIC = "error[E0412]: cannot find type `Widget` in this scope"


def check_fading_history(root: Path) -> dict:
    """recover-earlier-detail: ``recalled`` needs a real record match, ``expanded`` needs the zoom page of that same step
    to carry the matched record, through the registry's history tools over a chat whose history really faded."""
    from jsonschema import Draft202012Validator
    from .cl.manuals import cl_to_manual
    from .fading_history import history_for
    from .fading_tools import handlers as fading_handlers
    from .manual_check_proof import REPO, require
    identity = "efficiency.manual.fading-history-observes-goal"
    root = (root / "fading-history").resolve()
    root.mkdir(parents=True, exist_ok=True)
    session = "manual-proof-chat"
    output = json.dumps({"ok": False, "stdout": "warning: unused import\n" * 40, "stderr": "x" * 600 + DIAGNOSTIC + "\n" + "y" * 900})
    large = json.dumps({"ok": True, "stdout": "doc: generated page\n" * 750})  # a 15,000-char earlier tool result in the same step
    _require(len(large) >= 15_000, identity, "the earlier tool result of the step is at least 15,000 characters")
    items = [{"role": "user", "content": "Build the plugin"}]
    for n in range(30):
        call_args = lambda command: json.dumps({"command": command})
        if n == 2:  # one model response with two parallel calls: the large docs build, then the failing build
            items.append({"type": "function_call", "name": "shell.run", "call_id": "c2doc", "arguments": call_args("cargo doc")})
            items.append({"type": "function_call", "name": "shell.run", "call_id": "c2", "arguments": call_args("cargo build --step 2")})
            items.append({"type": "function_call_output", "call_id": "c2doc", "output": large})
            items.append({"type": "function_call_output", "call_id": "c2", "output": output})
            continue
        items.append({"type": "function_call", "name": "shell.run", "call_id": f"c{n}", "arguments": call_args(f"cargo build --step {n}")})
        items.append({"type": "function_call_output", "call_id": f"c{n}", "output": json.dumps({"ok": True, "stdout": "ok"})})
    items.append({"role": "user", "content": "Fix it"})
    faded = history_for(root, session, recent_steps=4, wake_lines=16)
    faded.replay(items)
    _require(faded.receipt()["status"] == "faded", identity, "the long build chat fades")
    handlers = fading_handlers(SimpleNamespace(root=root))  # the registry's own history.* handlers on this workspace root
    call = lambda tool, args: handlers[tool](args)
    chapter = cl_to_manual((REPO / "manuals/cl/efficiency.cl").read_text(encoding="utf-8"))["chapters"]["fading-history"]
    inputs = {"sessionId": session, "pattern": "E0412"}
    found = call("history.recall", inputs)
    Draft202012Validator(chapter["actions"]["recall"]["returns"]).validate(found)  # the runner validates every action result
    hit = found["records"][0]
    _require(DIAGNOSTIC in hit["snippet"] and hit["kind"] == "tool_result", identity, "recall finds the diagnostic in the saved tool result")
    absent = call("history.recall", {**inputs, "pattern": "E9999"})
    proven = [require("efficiency", "fading-history", "recalled", found, inputs=inputs, root=root, tool="history.recall", args=inputs,
                      misses=[absent, {**deepcopy(found), "records": []}, {"ok": True}])]
    zoom_args = {"chars": 2000, "offset": hit["offset"], "sessionId": session, "step": hit["step"]}
    page = call("history.zoom", zoom_args)
    Draft202012Validator(chapter["actions"]["zoom"]["returns"]).validate(page)
    shown = next((row for row in page["records"] if row["index"] == hit["record"]), None)
    _require(shown is not None and shown["text"].startswith(DIAGNOSTIC[DIAGNOSTIC.index("E0412"):]), identity,
             "the page at the recalled step and offset opens the matched record at the diagnostic, past the 15,000-char earlier result")
    _require(hit["offset"] > len(large) and hit["recordOffset"] < hit["offset"], identity, "the recalled offset is step-wide, not record-local")
    # The bug this case reproduces: a record-local offset pages inside the earlier 15,000-char result, never the match.
    record_local = call("history.zoom", {**zoom_args, "offset": hit["recordOffset"]})
    _require(all(row["index"] != hit["record"] for row in record_local["records"]), identity,
             "a zoom at the record-local offset would land inside the earlier large result")
    other_step = call("history.zoom", {**zoom_args, "step": hit["step"] + 1})  # another step, same zoom arguments
    before = call("history.zoom", {**zoom_args, "offset": 0, "chars": 200})  # the step's first page, not the recalled offset
    wrong_text = deepcopy(page)
    for row in wrong_text["records"]:
        if row["index"] == hit["record"]:
            row.update(textOffset=0, text=row["text"][:200])  # the matched record, but opened at its start, not at the match
    proven.append(require("efficiency", "fading-history", "expanded", page, inputs=inputs, results={"found": found}, root=root,
                          tool="history.zoom", args=zoom_args,
                          misses=[record_local, other_step, before, wrong_text,
                                  {**deepcopy(page), "records": [r for r in page["records"] if r["index"] != hit["record"]]}, {"ok": True}]))
    return {"checks": proven, "hit": {k: hit[k] for k in ("step", "record", "offset", "recordOffset", "kind")},
            "earlierRecordChars": len(large), "pageChars": page["chars"]}


# ---------------------------------------------------------------- research-assistant: the Sol research route

BRIDGE_PAGE = ("The Example Bridge is a suspension bridge that crosses the Sample River in Sampletown. "
               "The Example Bridge opened to traffic in 1932 after four years of construction by the county. "
               "It was repainted in 1987 and remains in daily use by local traffic.")
BRIDGE_URL = "https://example.org/wiki/Example_Bridge"
BRIDGE_QUESTION = "In what year did the Example Bridge open to traffic?"


class _FixturePipeline:
    """The research pipeline's capture seam with local pages: the same source shape and receipt file Obscura capture
    writes, with no browser and no network."""

    def __init__(self, root: Path, pages: dict):
        self.root, self.pages = Path(root), pages
        self.slots = Queue()
        self.slots.put("fixture-profile")
        self.runtime = {"engine": "fixture-pages", "boundary": "local pages; no browser or network"}
        self.source_binding, self.timeout, self.rounds = {}, 600, 3

    def acquire(self, url, profile, question, queries, destination, as_of=None):
        from .transition_memory import atomic_json
        text = self.pages.get(url)
        if text is None:
            raise ValueError("Obscura returned no useful source text")
        atomic_json(destination, {"projection": {"url": url, "title": "Example Bridge", "text": text, "tables": []},
                                  "laya": {"available": False}, "historical": {"status": "current"}})
        return {"url": url, "requestedUrl": url, "title": "Example Bridge", "text": text, "fullText": text, "tables": [],
                "revision": 1, "receiptPath": str(destination), "laya": {"available": False}, "historical": {"status": "current"},
                "documentExtraction": None, "truncated": False}


def _fixture_model(answer: dict, support: str, *, usage: bool = True):
    """A local stand-in for the Sol call: the answer for answer prompts, a fixed verdict for evaluator prompts, each with a
    model receipt file and (unless ``usage`` is off) provider token usage."""
    from .research_evaluator import EVALUATION
    from .transition_memory import atomic_json
    calls = {"n": 0}

    def decide(prompt, spec, directory, **_):
        calls["n"] += 1
        axis = {"applicable": True, "pass": True, "reason": "fixture"}
        out = ({"definitive": axis, "freshness": {**axis, "applicable": False}, "plurality": {**axis, "applicable": False},
                "completeness": axis, "support": support, "issues": "" if support == "supported" else "The opening year is not in captured text",
                "queries": []} if spec is EVALUATION else deepcopy(answer))
        path = Path(directory) / f"fixture-model-{calls['n']}.json"
        atomic_json(path, {"model": "fixture", "answer": out})
        tokens = {"input": 120, "cachedInput": 0, "output": 30, "reasoningOutput": 0, "total": 150} if usage else None
        return {"model": "gpt-6.1-sol", "status": "completed", "answer": deepcopy(out), "receiptPath": str(path), "tokens": tokens}
    return decide


def _research(root: Path, question: str, request_id: str, *, cite: str = BRIDGE_URL, support: str = "supported", usage: bool = True) -> dict:
    from . import research_sol
    answer = {"answer": "1932", "explanation": "The bridge opened to traffic in 1932.",
              "citations": [{"url": cite, "claim": "The Example Bridge opened to traffic in 1932", "quote": "", "kind": "paraphrase"}]}
    with mock.patch.object(research_sol, "decide", _fixture_model(answer, support, usage=usage)):
        return research_sol.run(_FixturePipeline(root, {BRIDGE_URL: BRIDGE_PAGE}), question, request_id)


def check_research_grounded(root: Path) -> dict:
    """``grounded`` accepts only a completed receipt for this question whose every citation resolved to a captured source,
    which the independent evaluator supported, with complete provider usage and no forced finalization."""
    from .manual_check_proof import require
    from .research_pipeline import call
    identity = "research-assistant.manual.checks-observe-goal"
    root = (root / "research-assistant").resolve()
    root.mkdir(parents=True, exist_ok=True)
    workspace = SimpleNamespace(bus=SimpleNamespace(root=root))
    read = lambda receipt: call(workspace, "research.receipt", {"path": receipt["receiptPath"]})  # the check's observer tool
    produced = _research(root, BRIDGE_QUESTION, "grounded-goal")
    goal = read(produced)
    _require(goal["status"] == "completed" and goal["claimGrounding"]["accepted"] is True and goal["citationCapture"]["accepted"] is True,
             identity, f"the fixture research run completes grounded: {str(goal.get('errors'))[:200]}")
    inputs, results = {"question": BRIDGE_QUESTION, "obscuraPort": 0}, {"research": produced}
    # Misses: the old `claimGrounding.accepted == true` passes the first three.
    uncaptured = read(_research(root, BRIDGE_QUESTION, "uncaptured", cite="https://example.org/wiki/Unreadable_Page"))
    _require(uncaptured["claimGrounding"]["accepted"] is True and uncaptured["citationCapture"]["accepted"] is False,
             identity, "an evaluator-supported answer whose citation never resolved to a fetched source is a real receipt")
    other_question = read(_research(root, "When was the Example Bridge repainted?", "other-question"))
    no_usage = read(_research(root, BRIDGE_QUESTION, "no-usage", usage=False))
    _require(no_usage["tokens"]["complete"] is False, identity, "a run without provider usage records incomplete tokens")
    forced = read(_research(root, BRIDGE_QUESTION, "forced", support="needs_more_evidence"))
    _require("beastMode" in forced, identity, "an unsupported answer is finalized by Beast Mode")
    supported_but_forced = deepcopy(goal)
    supported_but_forced["beastMode"] = {"trigger": "budget", "forcedFinalAnswer": True}
    misses = [uncaptured, other_question, no_usage, forced, supported_but_forced, {"claimGrounding": {"accepted": True}}]
    proven = [require("research-assistant", "public-research", "grounded", goal, misses=misses, inputs=inputs, results=results,
                      root=root, tool="neyvia.research.receipt", args={"path": produced["receiptPath"]})]
    return {"checks": proven, "sources": len(goal["sources"]), "references": [r["status"] for r in goal["citationCapture"]["references"]]}


# ---------------------------------------------------------------- game-dev: bridge service and asset validator

@contextmanager
def _gamedev_env(root: Path):
    """Private bridge ports (never the live 48261/48263) and a process-local Godot editor override for setup."""
    editor = root / "godot-editor.exe"
    editor.write_bytes(b"fixture editor; never executed")
    from .proof_ports import proof_port
    values = {"NEYVIA_GAMEDEV_WS_PORT": str(proof_port(48495)), "NEYVIA_WEB_PORT": str(proof_port(48496)),
              "NEYVIA_GAMEDEV_GODOT": str(editor), "NEYVIA_GAMEDEV_WORKSPACE": str(root)}
    from . import neyvia_gamedev
    try:
        with mock.patch.dict(os.environ, values):
            yield
    finally:  # release the scratch bridge database so the scratch root can be removed
        with neyvia_gamedev._services_lock:
            service = neyvia_gamedev._services.pop(str(root.resolve()), None)
        if service is not None:
            service.db.close()


def check_gamedev(root: Path) -> dict:
    from .manual_check_proof import require
    from .neyvia_gamedev import handle_command, service_for
    identity = "game-dev.manual.checks-observe-goal"
    root = (root / "game-dev").resolve()
    root.mkdir(parents=True, exist_ok=True)
    command = lambda name, payload: handle_command(root, "gamedev_" + name + "_command", payload)
    proven = []
    with _gamedev_env(root):
        # configured: setup-project installs the bridge; the status proves configuration and installed package hashes
        for project in ("godot-game", "drift-game", "babylon-web", "unset-game"):
            (root / project).mkdir(exist_ok=True)
        setup = command("setup", {"engine": "godot", "projectPath": "godot-game"})
        goal = command("project_status", {"engine": "godot", "projectPath": "godot-game"})
        _require(goal["configured"] and len(goal["files"]) == len(setup["files"]) >= 1, identity, "the Godot bridge is installed with hashed files")
        babylon_setup = command("setup", {"engine": "babylon", "projectPath": "babylon-web"})
        babylon = command("project_status", {"engine": "babylon", "projectPath": "babylon-web"})
        unset = command("project_status", {"engine": "godot", "projectPath": "unset-game"})
        command("setup", {"engine": "godot", "projectPath": "drift-game"})
        changed = command("project_status", {"engine": "godot", "projectPath": "drift-game"})["files"][0]["path"]
        Path(changed).write_text("# edited by hand\n", encoding="utf-8")
        drifted = command("project_status", {"engine": "godot", "projectPath": "drift-game"})
        _require(drifted["configured"] is False, identity, "a changed package file is not configured")
        emptied = {**deepcopy(goal), "files": []}
        other_engine = {**deepcopy(goal), "engine": "unity"}
        proven.append(require("game-dev", "bridges", "configured", goal, inputs={"engine": "godot", "projectPath": "godot-game"},
                              results={"setup": setup}, root=root, tool="neyvia.gamedev.project_status",
                              args={"engine": "godot", "projectPath": "godot-game"},
                              misses=[unset, drifted, emptied, other_engine, {"configured": True}]))
        proven.append(require("game-dev", "bridges", "configured", babylon, inputs={"engine": "babylon", "projectPath": "babylon-web"},
                              results={"setup": babylon_setup}, root=root, tool="neyvia.gamedev.project_status",
                              misses=[{**deepcopy(babylon), "configured": False}, {**deepcopy(babylon), "engine": "godot"}]))
        # complete: one native request queued, polled and completed by an in-process editor session through the real bridge
        token =json.loads((root / "godot-game/.neyvia/gamedev-bridge.json").read_text(encoding="utf-8"))["token"]
        service = service_for(root)
        session = service.bridge("register", {"engine": "godot", "projectPath": str(root / "godot-game"), "context": "Edit",
                                              "capabilities": ["inspect", "edit"], "clientId": "manual-proof"}, token)["sessionId"]

        def native(request_id, status, result=None, error=""):
            queued = command("action", {"sessionId": session, "action": "inspect", "args": {}, "requestId": request_id})
            _require(queued["status"] == "queued", identity, "the action is queued for the selected session")
            polled = service.bridge("poll", {"sessionId": session}, token)["request"]
            _require(polled and polled["requestId"] == request_id, identity, "the editor session receives exactly this request")
            if status:
                service.bridge("complete", {"sessionId": session, "requestId": request_id, "status": status,
                                            "result": result or {}, "error": error}, token)
            return command("receipt", {"requestId": request_id})

        done = native("manual-goal", "succeeded", {"nodes": ["Main", "Player"]})
        failed = native("manual-failed", "failed", error="Node Player not found")
        other = native("manual-other", "succeeded", {"nodes": ["Main"]})
        running = native("manual-running", None)  # the editor took it and has not answered (polls now wait on it)
        queued = command("action", {"sessionId": session, "action": "inspect", "args": {}, "requestId": "manual-queued"})
        proven.append(require("game-dev", "bridges", "complete", done, inputs={"requestId": "manual-goal"}, root=root,
                              tool="neyvia.gamedev.receipt", args={"requestId": "manual-goal"},
                              misses=[failed, running, queued, other, {**deepcopy(done), "error": "partial"}, {"status": "succeeded"}]))
        # valid-asset: the Khronos validator on a valid export and on a broken one
        (root / "exports").mkdir(exist_ok=True)
        (root / "exports/room.gltf").write_text(json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
                                                            "nodes": [{"name": "Room"}]}), encoding="utf-8")
        (root / "exports/broken.gltf").write_text(json.dumps({"asset": {"version": "2.0"}, "scene": 7, "scenes": [], "nodes": []}), encoding="utf-8")
        valid = command("asset_validate", {"path": "exports/room.gltf"})
        broken = command("asset_validate", {"path": "exports/broken.gltf"})
        _require(valid["valid"] is True and broken["valid"] is False and broken["errors"], identity, "the validator separates the two exports")
        flagged = {**deepcopy(valid), "errors": deepcopy(broken["errors"])}  # a verdict that disagrees with its own errors
        proven.append(require("game-dev", "bridges", "valid-asset", valid, inputs={"path": "exports/room.gltf"}, root=root,
                              tool="neyvia.gamedev.asset_validate", args={"path": "exports/room.gltf"},
                              misses=[broken, flagged, {**deepcopy(valid), "validator": "self-reported"}, {"valid": True}]))
    return {"checks": proven, "receipt": {k: done[k] for k in ("requestId", "status", "result")}, "assetErrors": len(broken["errors"])}


def check_gamedev_waits(root: Path) -> dict:
    """B22: operate-exact-session queues one request, then gamedev.wait polls it while an editor session working in its
    own thread (the same in-process editor protocol as check_gamedev: register, poll, complete through the real bridge)
    takes it and answers later; the complete check then reads the settled receipt. Run through the real manual runner."""
    import threading
    from . import neyvia_manuals as nm
    from .manual_check_proof import evaluate
    from .native_tools import NativeToolRegistry
    from .neyvia_gamedev import handle_command, service_for
    from .neyvia_workspace_tools import workspace_for
    identity = "game-dev.manual.operate-exact-session-waits"
    root = (root / "game-dev-wait").resolve()
    root.mkdir(parents=True, exist_ok=True)
    command = lambda name, payload: handle_command(root, "gamedev_" + name + "_command", payload)
    with _gamedev_env(root), mock.patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(root)}):
        (root / "godot-game").mkdir(exist_ok=True)
        command("setup", {"engine": "godot", "projectPath": "godot-game"})
        token = json.loads((root / "godot-game/.neyvia/gamedev-bridge.json").read_text(encoding="utf-8"))["token"]
        service = service_for(root)
        registry = NativeToolRegistry(root)  # built before the editor registers: a session is live for 15 s after its last call
        workspace = workspace_for(root)
        session = service.bridge("register", {"engine": "godot", "projectPath": str(root / "godot-game"), "context": "Edit",
                                              "capabilities": ["inspect", "edit"], "clientId": "manual-wait-proof"}, token)["sessionId"]
        answers, seen, stop = Queue(), [], threading.Event()

        def editor():  # polls without pause like a live editor plugin (its heartbeat), takes a request, works, completes it
            while not stop.is_set():
                taken = service.bridge("poll", {"sessionId": session}, token)["request"]
                if taken is None:
                    time.sleep(0.05)
                    continue
                seen.append({"requestId": taken["requestId"], "polledAt": time.monotonic()})
                outcome = None
                while outcome is None and not stop.is_set():
                    try:
                        outcome = answers.get(timeout=1)  # the editor is busy with the request until the proof lets it answer
                    except Empty:
                        service.bridge("poll", {"sessionId": session, "busy": True}, token)  # busy heartbeat: keeps the session live, takes nothing
                if outcome is None:
                    return
                time.sleep(1.5)  # the wait must begin before the answer comes, also on a busy PC
                service.bridge("complete", {"sessionId": session, "requestId": taken["requestId"], **outcome}, token)

        worker = threading.Thread(target=editor, name="manual-wait-editor", daemon=True)
        worker.start()
        dispatch = lambda tool, arguments, action_id="": registry.call(tool, arguments)
        procedure = lambda request_id: nm.run(workspace, {"id": "game-dev", "chapter": "bridges", "procedure": "operate-exact-session",
                                                          "inputs": {"sessionId": session, "action": "inspect", "args": {}, "requestId": request_id}},
                                              registry, dispatch)
        try:
            # Before the fix the check ran right after queueing: a request the editor has not answered yet fails it.
            queued = command("action", {"sessionId": session, "action": "inspect", "args": {}, "requestId": "wait-unanswered"})
            unanswered = command("wait", {"requestId": "wait-unanswered", "timeoutMs": 300})
            _require(queued["status"] == "queued" and unanswered["settled"] is False and unanswered["status"] in {"queued", "running"}
                     and unanswered["waitedMs"] >= 300, identity, f"a request nobody answers stays pending through the wait: {unanswered['status']}")
            old_shape = evaluate("game-dev", "bridges", "complete", command("receipt", {"requestId": "wait-unanswered"}),
                                 inputs={"requestId": "wait-unanswered"}, root=root)
            _require(not old_shape["passed"], identity, "the complete check fails on a receipt read right after queueing")
            answers.put({"status": "succeeded", "result": {"nodes": ["Main", "Player"]}, "error": ""})  # takes wait-unanswered first
            answers.put({"status": "succeeded", "result": {"nodes": ["Main", "Player"]}, "error": ""})
            goal = procedure("wait-goal")
            _require(goal["ok"] and goal["status"] == "completed" and [c["passed"] for c in goal["checks"]] == [True], identity,
                     f"the runner completes operate-exact-session once the editor answers: {goal.get('error')} "
                     f"{json.dumps((goal.get('results') or {}).get('settled'), default=str)[:400]}")
            settled = goal["results"]["settled"]
            _require(settled["settled"] is True and settled["status"] == "succeeded" and settled["result"] == {"nodes": ["Main", "Player"]}
                     and settled["waitedMs"] >= 300 and goal["results"]["request"]["status"] == "queued", identity,
                     f"the action was queued and the wait observed the editor's later completion: {settled.get('waitedMs')}")
            # Failure path: the editor answers with an error; the wait settles and the check stops the procedure.
            answers.put({"status": "failed", "result": {}, "error": "Node Player not found"})
            refused = procedure("wait-failed")
            failed = command("receipt", {"requestId": "wait-failed"})
            # The settled failure surfaces as the wait step's tool failure (status failed), so the procedure stops before
            # claiming completion; the complete check on that receipt fails too.
            _require(refused["ok"] is False and refused["status"] == "failed" and "Node Player not found" in str(refused.get("error"))
                     and not any(c["passed"] for c in refused["checks"]) and failed["status"] == "failed"
                     and not evaluate("game-dev", "bridges", "complete", failed, inputs={"requestId": "wait-failed"}, root=root)["passed"],
                     identity, f"an editor failure settles the wait and stops the procedure: {refused.get('error')}")
        finally:
            stop.set()
            worker.join(timeout=10)
    return {"goal": {k: settled[k] for k in ("requestId", "status", "settled", "waitedMs")}, "editorPolls": len(seen),
            "unanswered": {k: unanswered[k] for k in ("status", "settled", "waitedMs")}, "failure": refused.get("error")}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-manual-checks-research-")) / "manual-checks-research").resolve()
    base.mkdir(parents=True, exist_ok=True)
    cases = []
    if wants("research.manual.checks-observe-goal"):
        checked(cases, "research.manual", "research.manual.checks-observe-goal", check_workflow_adhered, base, "research")
    if wants("efficiency.manual.checks-observe-goal"):
        checked(cases, "efficiency.manual", "efficiency.manual.checks-observe-goal", check_workflow_adhered, base, "efficiency")
    if wants("efficiency.manual.fading-history-observes-goal"):
        checked(cases, "efficiency.fading-history", "efficiency.manual.fading-history-observes-goal", check_fading_history, base)
    if wants("research-assistant.manual.checks-observe-goal"):
        checked(cases, "research-assistant.manual", "research-assistant.manual.checks-observe-goal", check_research_grounded, base)
    if wants("game-dev.manual.checks-observe-goal"):
        checked(cases, "game-dev.manual", "game-dev.manual.checks-observe-goal", check_gamedev, base)
    if wants("game-dev.manual.operate-exact-session-waits"):
        checked(cases, "game-dev.wait", "game-dev.manual.operate-exact-session-waits", check_gamedev_waits, base)
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}
