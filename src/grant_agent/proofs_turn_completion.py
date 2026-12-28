"""B3 completion proofs: real scratch effects; scripted transports are labelled.

Run sequentially: PYTHONPATH=src python -m grant_agent.proofs_turn_completion
Add --real-c for the separately reported gpt-6-astra subscription journey.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from .subprocess_utils import hidden_windows_subprocess_kwargs, install_hidden_subprocess_default
from .turn_completion import TurnCompletion, apply_completion


def require(value, message):
    if not value:
        raise AssertionError(message)


def execute(gate, expression="assert value == 5; print('verified 5')"):
    command = [sys.executable, "-B", "-c", "from calc import value; " + expression]
    identity = "check-" + str(len(gate.calls))
    gate.observe({"tool": "terminal.exec", "callId": identity, "status": "started",
                  "input": {"command": subprocess.list2cmdline(command)}})
    result = subprocess.run(command, cwd=gate.root, capture_output=True, text=True,
                            **hidden_windows_subprocess_kwargs())
    gate.observe({"callId": identity, "status": "completed",
                  "exitCode": result.returncode, "output": result.stdout + result.stderr})
    return result


def changed(root, value=5):
    root.mkdir(parents=True, exist_ok=True)
    target = root / "calc.py"
    target.write_text("value = 0\n", encoding="utf-8")
    gate = TurnCompletion(root)
    target.write_text(f"value = {value}\n", encoding="utf-8")
    gate.observe_codex("item/completed", {"item": {"type": "fileChange", "id": "edit",
        "status": "completed", "changes": [{"path": str(target)}]}})
    return gate


def outcomes(root):
    gate = changed(root / "pass")
    execute(gate)
    passed = gate.assess("Changed calc.py and checked its value.")
    require(passed["verifiedOutcome"] == "done" and passed["extraModelCalls"] == 0, passed)
    require(not gate.repair_prompt(passed), "passing checks must not request another model call")
    gate.observe_codex("item/completed", {"item": {"type": "fileChange", "id": "unknown-failed-edit", "status": "failed", "error": "patch rejected"}})
    require(gate.assess("Done:")["verifiedOutcome"] == "failed", "failed edit with unreported path accepted")
    fail = changed(root / "repair", 4)
    execute(fail)
    before = fail.assess("Done: fixed calc.py")
    require(before["verifiedOutcome"] == "failed", before)
    repair = fail.repair_prompt(before)
    require(repair and "last check failed" in repair, "coach must carry actual failure")
    (fail.root / "calc.py").write_text("value = 5\n", encoding="utf-8")
    execute(fail)
    after = fail.assess("Changed calc.py; verified 5.")
    require(after["verifiedOutcome"] == "done" and after["repairAttempts"] == 1
            and after["repairReasons"][0]["outcome"] == "failed" and after["repairReasons"][0]["issues"], after)
    still = changed(root / "still", 3)
    execute(still)
    require(still.repair_prompt(still.assess("Done:")), "failed check must get a bounded repair")
    execute(still)
    failed = still.assess("Done:")
    require(failed["verifiedOutcome"] == "failed" and not still.repair_prompt(failed), failed)
    stale = changed(root / "stale")
    execute(stale)
    require(stale.assess("Changed calc.py")["verifiedOutcome"] == "done", "initial evidence missing")
    (stale.root / "calc.py").write_text("value = 7\n", encoding="utf-8")
    outdated = stale.assess("Done:")
    require(outdated["verifiedOutcome"] == "unverified" and not outdated["evidence"], outdated)
    unrun = changed(root / "unrun")
    unsupported = unrun.assess("Done:")
    require(unsupported["verifiedOutcome"] == "unverified" and unrun.repair_prompt(unsupported), unsupported)
    empty = root / "noop"; empty.mkdir()
    noop = TurnCompletion(empty)
    require(noop.assess("This function returns five.")["verifiedOutcome"] == "not_applicable", "no-op penalised")
    require(noop.assess("Which file?", pending=True)["verifiedOutcome"] == "not_applicable", "question penalised")
    require(noop.assess("Done: no changes needed")["verifiedOutcome"] == "not_applicable", "explicit no-op penalised")
    require(noop.assess("Done: implemented the change")["verifiedOutcome"] == "unverified", "unsupported claim accepted")
    # Evidence from another run and a merely successful echo cannot clear edits.
    replay = changed(root / "replay")
    replay.checks.extend(passed["evidence"])
    replay.observe({"tool": "shell", "status": "completed", "command": "echo calc.py PASS", "exitCode": 0, "output": "PASS"})
    require(replay.assess("Done:")["verifiedOutcome"] == "unverified", "unrelated/replayed check accepted")
    apply_completion(unsupported, unrun.assess("Done:"))
    return {"pass": passed, "failRepairPass": [before["verifiedOutcome"], after["verifiedOutcome"]],
            "stillFailing": failed["verifiedOutcome"], "stale": outdated["verifiedOutcome"],
            "unrun": "unverified", "noOpAndQuestion": "not_applicable", "foreignReceipt": "rejected"}


def judge_outage(root):
    from . import neyvia_autopilot as autopilot

    def offline(*args, **kwargs):
        raise OSError("proof observation unavailable")

    service = SimpleNamespace(bus=SimpleNamespace(root=root))
    run = {"scopeTools": ["workspace.read"]}
    item = {"ask": "Fix calc.py", "doneWhen": "value is five"}
    turn = {"state": "completed", "runId": "proof-outage", "report": "Done: fixed it and all checks pass."}
    # Current autopilot requires an observation bound to this ask even when the worker reports success.
    guarded = autopilot.agent_check(service, run, item, {**turn, "verifiedOutcome": "unverified"}, triage=offline)
    require(guarded["reportedDone"] and not guarded["done"] and guarded["needsReview"], guarded)
    item["acceptance"] = {**item, "verify": {"tool": "workspace.read", "args": {"path": "calc.py"},
                           "expect": {"path": "content", "op": "eq", "value": "value = 5"}}}
    registry = SimpleNamespace(describe=lambda name: {"mutability_class": "read", "inputSchema": {"type": "object"}})
    verdict = autopilot.agent_check(service, run, item, turn, triage=offline, registry=registry, dispatcher=offline)
    require(not verdict["done"] and verdict["needsReview"] and "proof observation unavailable" in verdict["gap"], verdict)
    return verdict


SCRIPTED_SERVER = r'''
import json, subprocess, sys
from pathlib import Path
turns = 0
def send(value):
    print(json.dumps(value), flush=True)
for line in sys.stdin:
    row = json.loads(line); method = row.get('method'); ident = row.get('id')
    if method == 'initialize': send({'id':ident,'result':{}})
    if method == 'thread/start':
        with open('.agent_control/thread-starts','a') as f: f.write('start\n')
        send({'id':ident,'result':{'thread':{'id':'kept-proof-thread'}}})
    if method == 'thread/read':
        send({'id':ident,'error':{'code':-32600,'message':'No stored history for this ephemeral thread'}})
    if method != 'turn/start': continue
    turns += 1
    with open('.agent_control/rpc.jsonl','a') as f: f.write(json.dumps(row)+'\n')
    send({'id':ident,'result':{'turn':{'id':str(turns)}}})
    send({'method':'item/started','params':{'item':{'id':'edit'+str(turns),'type':'fileChange','status':'inProgress','changes':[{'path':'calc.py'}]}}})
    Path('calc.py').write_text('value = %d\n' % (4 if turns == 1 else 5))
    send({'method':'item/completed','params':{'item':{'id':'edit'+str(turns),'type':'fileChange','status':'completed','changes':[{'path':'calc.py'}]}}})
    argv = [sys.executable,'-B','-c',"from calc import value; assert value == 5; print('verified 5')"]
    result = subprocess.run(argv,capture_output=True,text=True,creationflags=0x08000000 if sys.platform=='win32' else 0)
    send({'method':'item/completed','params':{'item':{'id':'check'+str(turns),'type':'commandExecution','status':'completed','command':subprocess.list2cmdline(argv),'exitCode':result.returncode,'aggregatedOutput':result.stdout+result.stderr}}})
    answer = {'id':'answer'+str(turns),'type':'agentMessage','phase':'commentary' if turns == 1 else 'final_answer',
              'text':'First check failed' if turns == 1 else 'Verified 5 in calc.py'}
    send({'method':'item/completed','params':{'item':answer}})
    send({'method':'turn/completed','params':{'turn':{'id':str(turns),'status':'completed'}}})
'''


def c_transport(root):
    from . import turn_loop, warm_sessions
    from .codex_app_server_stream import run_codex_streamed
    root.mkdir(); control = root / ".agent_control"; control.mkdir()
    server = control / "server.py"; server.write_text(SCRIPTED_SERVER, encoding="utf-8")
    wrapper = root / "codex.cmd"
    wrapper.write_text(f'@"{sys.executable}" -B "{server}" %*\r\n' if os.name == "nt" else
        f'#!/bin/sh\nexec "{sys.executable}" -B "{server}" "$@"\n', encoding="utf-8")
    if os.name != "nt": wrapper.chmod(0o755)
    prompt = "Fix calc.py"
    loop = turn_loop.start(root, route="neyvia-codex", built_by="codex", request=prompt, state_root=control)
    require(loop and loop.ready(), "No Codex turn loop")

    def stream_once(text=prompt, carry=""):
        return run_codex_streamed(command=str(wrapper), config_args=[], cwd=root, model="scripted-proof-provider",
            effort="medium", base_instructions="Scratch proof", prompt=text, allow_mutations=True,
            timeout=30, completion=loop, continuation_prompt=carry)

    # The worker owns a warm connection. Give the proof its own pool and stop its scripted child.
    with patch.object(warm_sessions, "_is_worker", True), patch.object(warm_sessions, "_codex_idle", []):
        try:
            result = turn_loop.codex_rounds(loop, stream_once(), stream_once, prompt, lambda *_: None, stop_at_final=True)
        finally:
            loop.close()
            for connection in warm_sessions._codex_idle:
                connection.stop()
    receipt = result["turnCompletion"]
    require(result["output"].startswith("Verified 5 in calc.py") and "First check failed" not in result["output"], result["output"])
    require((root / "calc.py").read_text() == "value = 5\n", "Displayed result disagrees with calc.py")
    require((control / "thread-starts").read_text().splitlines() == ["start"], "Thread restarted")
    rows = [json.loads(line) for line in (control / "rpc.jsonl").read_text().splitlines()]
    require(receipt["verifiedOutcome"] == "done" and receipt["repairAttempts"] == 1, receipt)
    require([r["outcome"] for r in receipt["turnLoop"]["rounds"]] == ["failed", "done"], receipt)
    require(len(rows) == 2 and all(r["params"]["threadId"] == "kept-proof-thread" for r in rows), rows)
    return {"provider": "scripted stdio process; real edit/check effects", "sameThread": True,
            "turnStarts": len(rows), "completion": receipt}


def d_transport(root):
    from . import turn_completion_codex
    from .connected_sessions.codex import CodexAdapter, _Run
    root.mkdir()
    events, requests = [], []
    adapter = object.__new__(CodexAdapter)
    adapter._rpc = lambda method, params, **kw: requests.append((method, params)) or {"turn": {"id": "repaired-turn"}}
    adapter._set_turn = lambda run, identity, turn: setattr(run, "turn_id", identity)
    work = root / "work"
    work.mkdir()
    (work / "calc.py").write_text("value = 0\n", encoding="utf-8")
    run = _Run("direct-proof", lambda: events.append)
    run.thread_id, run.turn_id, run.session_id = "same-thread", "initial-turn", "codex:proof"
    params = {"threadId": "same-thread", "model": "scripted-proof-provider", "approvalPolicy": "never",
              "input": [{"type": "text", "text": "Fix calc.py"}]}
    turn_completion_codex.begin(run, work, params, state_root=root)
    require(run.turn_loop and run.turn_loop.ready(), "No connected Codex turn loop")
    with closing(run.turn_loop) as loop:
        for value, answer in ((4, "Done: changed calc.py"), (5, "Verified 5 in calc.py")):
            change = {"id": f"edit{value}", "type": "fileChange", "changes": [{"path": "calc.py"}]}
            adapter._on_run_note(run, "item/started", {"item": {**change, "status": "inProgress"}})
            (work / "calc.py").write_text(f"value = {value}\n", encoding="utf-8")
            adapter._on_run_note(run, "item/completed", {"item": {**change, "status": "completed"}})
            require((execute(loop.gate).returncode == 0) == (value == 5), "Unexpected result from calc.py")
            adapter._on_run_note(run, "item/completed", {"item": {"id": f"answer{value}", "type": "agentMessage",
                                                               "phase": "final_answer", "text": answer}})
            require(loop.gate.answer == answer, "Missing current answer")
            state = adapter._on_run_note(run, "turn/completed", {"turn": {"id": run.turn_id, "status": "completed"}})
            require(state == ("completed", None), state)
            retry = turn_completion_codex.finish(adapter, run, *state)
            require(retry == (value == 4), "Expected a single repair after the failed check")
            if retry:
                require(not loop.gate.answer, "Stale answer after send-back")
    require(len(requests) == 1 and requests[0][0] == "turn/start" and requests[0][1]["threadId"] == "same-thread", requests)
    require(events[-1]["verifiedOutcome"] == "done" and events[-1]["turnCompletion"]["deliveryAnswer"] == "Verified 5 in calc.py", events)
    return {"provider": "scripted RPC; real edit/check effects", "repairStarts": len(requests), "completionEvent": events[-1]}


def n_transport(root):
    """Real Agents SDK/tool gateway/session loop, with a finite scripted model."""
    import asyncio
    from agents import Model, ModelProvider, ModelResponse, Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
    from .neyvia_agent import NeyviaAgentConfig, run_neyvia_agent
    from .turn_loop import SENDBACK_HEAD
    root.mkdir()
    model_inputs = []
    class Peer(Model):
        async def get_response(self, system_instructions, input, *args, **kwargs):
            model_inputs.append(input)
            n = len(model_inputs)
            if n in {1, 3}:
                tool = "workspace.write" if n == 1 else "terminal.exec"
                arguments = {"path": "calc.py", "content": "value = 5\nassert value == 5\nprint('verified value=5')\n"} if n == 1 else {
                    "command": "python -B calc.py", "shell": "cmd" if os.name == "nt" else "auto"}
                output = [ResponseFunctionToolCall(type="function_call", name="neyvia_native_call", call_id="call" + str(n),
                    arguments=json.dumps({"tool_id": tool, "arguments_json": json.dumps(arguments), "action_id": "native-proof-" + str(n)}))]
            elif n == 2:
                # The SDK respects a final answer. An unfinished batch can receive one send-back.
                output = []
            else:
                output = [ResponseOutputMessage(type="message", id="answer" + str(n), role="assistant", status="completed",
                    content=[ResponseOutputText(type="output_text", text="Verified 5 in calc.py", annotations=[])])]
            return ModelResponse(output=output, usage=Usage(requests=1, input_tokens=10, output_tokens=5, total_tokens=15), response_id="r" + str(n))
        async def stream_response(self, **kwargs):
            raise AssertionError("non-streaming proof unexpectedly switched transports")
            yield
    peer = Peer()
    class Provider(ModelProvider):
        def get_model(self, model_name):
            return peer
    instructions = root / "instructions.md"
    instructions.write_text("Execute the synthetic local file proof with tools.", encoding="utf-8")
    receipt = asyncio.run(run_neyvia_agent(NeyviaAgentConfig(root=root, session_id="native-proof", model="scripted-proof-provider",
        transport="responses", allow_mutations=True, permission_mode="full-access", enable_specialists=False,
        instructions_file=instructions, timeout_seconds=90), "Create calc.py and verify its value.", provider=Provider()))
    completion = receipt["turnCompletion"]
    require(completion["verifiedOutcome"] == "done" and completion["repairAttempts"] == 1, completion)
    require(len(model_inputs) == 4 and SENDBACK_HEAD in json.dumps(model_inputs[-2]), "No single SDK send-back")
    require(completion["changedFiles"]["calc.py"] == hashlib.sha256((root / "calc.py").read_bytes()).hexdigest(), completion)
    require(receipt["output"].startswith("Verified 5 in calc.py"), receipt["output"])
    return {"provider": "scripted model; real Agents SDK, gateway, shell and SQLite session", "modelRequests": len(model_inputs),
            "sameSession": receipt["sessionId"], "completion": receipt["turnCompletion"]}


def native_journal(root):
    from .turn_completion_journal import start, attach
    root.mkdir(); (root / "calc.py").write_text("value = 0\n", encoding="utf-8")
    parent = TurnCompletion(root, run_id="journal-proof"); start(parent)
    # Upstream edits happen before MCP's lazy gateway is first constructed.
    (root / "calc.py").write_text("value = 5\n", encoding="utf-8")
    def native(tool_id, args, action_id=""):
        result = subprocess.run([sys.executable, "-B", "calc.py"], cwd=root, capture_output=True, text=True, **hidden_windows_subprocess_kwargs())
        return {"ok": True, "toolResult": {"command": args["command"], "exitCode": result.returncode, "stdout": result.stdout}}
    (root / "calc.py").write_text("value = 5\nassert value == 5\nprint(value)\n", encoding="utf-8")
    gateway = SimpleNamespace(root=root, cl_task_id=parent.run_id, call_native=native)
    attach(gateway)
    gateway.call_native("terminal.exec", {"command": "python -B calc.py"}, action_id="current-check")
    current = parent.assess("Done: changed calc.py")
    require(current["verifiedOutcome"] == "done" and current["evidence"], current)
    size = len(parent.calls)
    parent.assess("Done:")
    require(len(parent.calls) == size, "native journal replay duplicated calls")
    (root / "calc.py").write_text("value = 6\n", encoding="utf-8")
    stale = parent.assess("Done:")
    require(stale["verifiedOutcome"] == "unverified", stale)
    return {"current": current["verifiedOutcome"], "stale": stale["verifiedOutcome"], "deduplicated": True}


def episodes(root):
    from . import task_memory as memory
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True, **hidden_windows_subprocess_kwargs())
    old = memory.database_path
    memory.database_path = lambda _root=None: root / ".agent_control" / "memory.sqlite3"
    try:
        capture = memory.RunCapture(root)
        (root / "calc.py").write_text("value = 4\n", encoding="utf-8")
        identity = capture.finish({"runId": "unsupported", "state": "completed", "taskText": "Synthetic proof edit"})
        unverified = memory.get_episode(identity, root=root)
        require(unverified["outcome"] == "partial" and unverified["reported_outcome"] == "completed"
                and unverified["verified_outcome"] == "unverified", unverified)
        capture = memory.RunCapture(root)
        (root / "calc.py").write_text("value = 5\n", encoding="utf-8")
        identity = capture.finish({"runId": "verified", "state": "completed", "taskText": "Synthetic proof edit",
            "doneStatus": "ok", "reportedOutcome": "completed", "verifiedOutcome": "done"})
        verified = memory.get_episode(identity, root=root)
        require(verified["outcome"] == "done" and verified["verified_outcome"] == "done", verified)
        # Upgrade an existing v1 store in place, preserving its episodes/FTS.
        with memory._database(root) as db:
            db.execute("ALTER TABLE episodes DROP COLUMN reported_outcome")
            db.execute("ALTER TABLE episodes DROP COLUMN verified_outcome")
            db.execute("UPDATE task_memory_meta SET version=1")
        upgraded = memory.get_episode(identity, root=root)
        require(upgraded["outcome"] == "done" and upgraded["summary"] == verified["summary"]
                and upgraded["verified_outcome"] == "", "v1 migration lost episode content")
        return {"unsupported": {k: unverified[k] for k in ("outcome", "reported_outcome", "verified_outcome")},
                "verified": {k: verified[k] for k in ("outcome", "reported_outcome", "verified_outcome")}, "v1Migration": "preserved"}
    finally:
        memory.database_path = old


def ui_journey(root):
    from playwright.sync_api import sync_playwright
    install_hidden_subprocess_default()
    root.mkdir(); page_file = root / "index.html"
    page_file.write_text('<button id="save" onclick="localStorage.setItem(\'value\',\'saved\');location.reload()">Save</button><output id="value"><script>document.write(localStorage.getItem("value")||"empty")</script></output>', encoding="utf-8")
    gate = TurnCompletion(root)
    page_file.write_text(page_file.read_text().replace("Save</button>", "Save value</button>"), encoding="utf-8")
    url = page_file.as_uri()
    gate.observe({"tool": "preview.inspect", "input": {"url": url}, "status": "completed", "output": {"url": url}})
    require(gate.assess("Changed index.html")["verifiedOutcome"] == "unverified", "preview alone accepted")
    for name, arguments in (("neyvia.browser.action", {"action": "click"}), ("neyvia.browser.tab", {"op": "reload"}),
                            ("neyvia.browser.observe", {})):
        gate.observe({"tool": name, "status": "completed", "input": {"tabId": "queued-page", **arguments},
                      "output": {"ok": True, "status": "queued", "actionId": name}})
    require(gate.assess("Done:")["verifiedOutcome"] == "unverified", "queued browser actions accepted")
    with sync_playwright() as playwright:
        # Honour the same explicit Chromium path as browser_preflight in isolated test runs.
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", "").strip()
        launch = {"executable_path": executable} if executable else {"channel": "chrome"}
        browser = playwright.chromium.launch(headless=True, **launch)
        try:
            version = browser.version
            page = browser.new_page(offline=True)
            page.goto(url)
            page.get_by_role("button", name="Save value").click()
            gate.observe({"tool": "neyvia.browser.action", "callId": "click", "status": "completed",
                "input": {"tabId": "proof-page", "action": "click"}, "output": {"ok": True, "status": "done", "observation": {"url": url}}})
            page.reload()
            gate.observe({"tool": "neyvia.browser.tab", "callId": "reload", "status": "completed",
                "input": {"tabId": "proof-page", "op": "reload"}, "output": {"ok": True, "status": "done", "observation": {"url": url}}})
            value = page.locator("#value").inner_text()
            require(value == "saved", "interaction did not persist across reload")
            gate.observe({"tool": "neyvia.browser.observe", "callId": "read", "status": "completed",
                "input": {"tabId": "proof-page"}, "output": {"url": url, "readyState": "complete", "value": value}})
        finally:
            browser.close()
    receipt = gate.assess("Changed index.html; clicked and reloaded.")
    require(receipt["verifiedOutcome"] == "done", receipt)
    return {"headlessChromium": True, "browserVersion": version, "browserSource": "explicit" if executable else "chrome",
            "persistedValue": value, "completion": receipt}


def cl_readback(root):
    from .neyvia_agent import NeyviaAgentConfig, _product_cl_completion
    from .neyvia_gateway import NeyviaToolGateway
    from .ui_command_bus import bus_for
    root.mkdir(); notes = root / "notes"; notes.mkdir()
    note = notes / "Proof.md"; note.write_text("Original", encoding="utf-8")
    bus_for(root).put("notes:folder", str(notes))
    gateway = NeyviaToolGateway(root, allow_mutations=True, action_scope="completion-proof")
    gateway.task_goal_root, gateway.cl_task_id = root, "cl-proof"
    config = NeyviaAgentConfig(root=root, session_id="completion-proof", allow_mutations=True)
    gate = TurnCompletion(root)
    result = gateway.call_native("neyvia.cl", {"lines": 'G: notes.read(path="Proof.md").body == "Original"\ndone("checked")'})
    require(result["ok"], result)
    current = gate.assess("Done: observed the current note", cl=_product_cl_completion(config, gateway, "cl-proof"))
    note.write_text("Changed", encoding="utf-8")
    refused = gate.assess("Done: observed the current note", cl=_product_cl_completion(config, gateway, "cl-proof"))
    require(current["verifiedOutcome"] == "done" and refused["verifiedOutcome"] == "unverified", (current, refused))
    return {"actualNoteReadback": note.read_text(), "fresh": current["verifiedOutcome"], "changed": refused["verifiedOutcome"]}


def data_and_prose(root):
    """Prose and data edits are verified by the harness itself; a data file that does not parse and code that never
    ran are not."""
    root.mkdir(parents=True, exist_ok=True)
    for name, before in (("notes.md", "# Notes\n"), ("config.json", "{}\n"), ("calc.py", "value = 0\n")):
        (root / name).write_text(before, encoding="utf-8")
    gate = TurnCompletion(root)
    (root / "notes.md").write_text("# Notes\n\nDecided: keep the card.\n", encoding="utf-8")
    (root / "config.json").write_text('{"card": true}\n', encoding="utf-8")
    prose = gate.assess("Updated notes.md and config.json.")
    require(prose["verifiedOutcome"] == "done" and not gate.repair_prompt(prose)
            and {c["kind"] for c in prose["evidence"]} == {"harness-readback"}, prose)
    (root / "config.json").write_text('{"card": tru', encoding="utf-8")
    broken = gate.assess("Updated config.json.")
    require(broken["verifiedOutcome"] == "unverified" and "config.json" in str(broken["issues"]), broken)
    (root / "config.json").write_text('{"card": true}\n', encoding="utf-8")
    (root / "calc.py").write_text("value = 5\n", encoding="utf-8")
    code = gate.assess("Updated calc.py.")
    require(code["verifiedOutcome"] == "unverified" and "calc.py" in str(code["issues"]), code)
    return {"prose": prose["verifiedOutcome"], "brokenJson": broken["verifiedOutcome"], "codeUnrun": code["verifiedOutcome"]}


def transient_files(root):
    """Temp files a check creates inside the project and removes again are no change: no repair, no listed file."""
    gate = changed(root)
    scratch = root / "tmpcheck" / "jobs.sqlite3"
    scratch.parent.mkdir(); scratch.write_bytes(b"temp")
    execute(gate)
    scratch.unlink(); scratch.parent.rmdir()
    receipt = gate.assess("Changed calc.py and checked its value.")
    require(receipt["verifiedOutcome"] == "done" and not gate.repair_prompt(receipt)
            and "tmpcheck/jobs.sqlite3" not in receipt["changedFiles"], receipt)
    (root / "calc.py").unlink()
    removed = gate.assess("Removed calc.py.")
    require(removed["changedFiles"].get("calc.py") == "deleted", removed)
    return {"verified": receipt["verifiedOutcome"], "changed": sorted(receipt["changedFiles"])}


CODEX_SHELL = '"C:\\Users\\agent\\AppData\\Local\\Microsoft\\WindowsApps\\pwsh.exe" -Command '


def wrapped(gate, argv, shown, identity):
    """Run argv for real; show the gate the command as Codex reports it (wrapped in pwsh -Command, labelled shape)."""
    gate.observe({"tool": "commandExecution", "callId": identity, "status": "started", "command": CODEX_SHELL + shown})
    result = subprocess.run(argv, cwd=gate.root, capture_output=True, text=True, **hidden_windows_subprocess_kwargs())
    gate.observe({"tool": "commandExecution", "callId": identity, "status": "completed" if result.returncode == 0 else "failed",
                  "command": CODEX_SHELL + shown, "exitCode": result.returncode, "output": result.stdout + result.stderr})
    return result


def check_shapes(root):
    """22 Oct bench repairs that were gate noise: a failed copy/hash/`git diff --no-index` after a passing check is no
    failed run, and a check script kept in .agent_control counts for the modules it imports. A plain read is no check,
    and a failing run of the changed code still is."""
    gate = changed(root / "housekeeping")
    execute(gate)
    empty = gate.root / ".agent_control" / "empty"; empty.parent.mkdir(exist_ok=True); empty.write_text("", encoding="utf-8")
    differs = wrapped(gate, ["git", "diff", "--no-index", "--check", "--", str(empty), "calc.py"],
                      "'Copy-Item calc.py .agent_control\\calc.py; git diff --no-index --check -- NUL calc.py'", "diff")
    require(differs.returncode == 1, "git diff --no-index must report 'differs' as exit 1 for this case to mean anything")
    housekeeping = gate.assess("Changed calc.py and checked its value.")
    require(housekeeping["verifiedOutcome"] == "done" and not gate.repair_prompt(housekeeping), housekeeping)
    broken = changed(root / "broken", 4)
    wrapped(broken, [sys.executable, "-B", "-c", "from calc import value; assert value == 5"],
            "'$ErrorActionPreference = \"Stop\"; python -B -c \"from calc import value; assert value == 5\"'", "run")
    failing = broken.assess("Done: fixed calc.py")
    require(failing["verifiedOutcome"] == "failed" and broken.repair_prompt(failing), failing)
    read = changed(root / "read")
    wrapped(read, [sys.executable, "-B", "-c", "print(open('calc.py').read())"], "'Get-Content calc.py'", "read")
    reading = read.assess("Changed calc.py.")
    require(reading["verifiedOutcome"] == "unverified" and "calc.py" in str(reading["issues"]), reading)
    package = root / "package"; (package / "store").mkdir(parents=True); (package / ".agent_control").mkdir()
    (package / "store" / "__init__.py").write_text("", encoding="utf-8")
    (package / "store" / "orders.py").write_text("value = 0\n", encoding="utf-8")
    script = package / ".agent_control" / "verify_store.py"
    script.write_text("import os, sys\nsys.path.insert(0, os.getcwd())\nfrom store.orders import value\n"
                      "assert value == 5\nprint('store ok')\n", encoding="utf-8")
    store = TurnCompletion(package)
    (package / "store" / "orders.py").write_text("value = 5\n", encoding="utf-8")
    wrapped(store, [sys.executable, "-B", str(script)], "'python -B .agent_control\\verify_store.py'", "script")
    scripted = store.assess("Changed store/orders.py and checked it.")
    require(scripted["verifiedOutcome"] == "done" and "store/orders.py" in str(scripted["evidence"]), scripted)
    require(TurnCompletion._names("store/orders.py", '$code = "import json`nfrom store.orders import Orders"')
            and TurnCompletion._names("cache.js", "const { TtlCache } = require('./cache');")
            and not TurnCompletion._names("store/orders.py", "from store.stock import Stock"), "module references")
    return {"housekeepingAfterCheck": housekeeping["verifiedOutcome"], "failingRun": failing["verifiedOutcome"],
            "plainRead": reading["verifiedOutcome"], "agentControlScript": scripted["verifiedOutcome"]}


def self_check(scratch):
    root = Path(scratch) / "turn-completion"; root.mkdir(parents=True, exist_ok=True)
    cases = []; started = time.perf_counter()
    for name, action in (("outcomes", outcomes), ("judge-outage", judge_outage), ("C-transport", c_transport),
                         ("N-transport", n_transport), ("D-transport", d_transport), ("native-journal", native_journal),
                         ("task-episodes", episodes), ("CL-readback", cl_readback), ("UI-reload", ui_journey),
                         ("data-and-prose", data_and_prose), ("transient-files", transient_files),
                         ("check-shapes", check_shapes)):
        try:
            with patch.dict(os.environ, NEYVIA_UI_STATE_ROOT=str(root / "state"), NEYVIA_TURN_CHECKER="0",
                            OPENAI_AGENTS_DISABLE_TRACING="1"):
                result = action(root / name)
            cases.append({"id": name, "ok": True, "observed": result})
        except Exception as exc:
            cases.append({"id": name, "ok": False, "error": type(exc).__name__ + ": " + str(exc)})
    return {"area": "turn-completion", "ok": all(c["ok"] for c in cases), "cases": cases,
            "durationMs": round((time.perf_counter() - started) * 1000)}


def real_c(root, timeout=300):
    """The actual CLI/C/app-server/model route, with synthetic public proof text only."""
    root.mkdir(parents=True, exist_ok=True)
    control = root / ".agent_control"; control.mkdir(exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n\nif __name__ == '__main__':\n    assert add(2, 3) == 5\n    print('verified add=5')\n", encoding="utf-8")
    instructions = control / "instructions.md"
    instructions.write_text("Complete the synthetic scratch task using tools. Keep all file access within the supplied scratch root. Never read credentials, auth files, NAS files or other projects. Run the changed program and inspect its result. No delegation or network tools. Do not make a CL product plan for this single file task.", encoding="utf-8")
    command = [sys.executable, "-B", "-m", "grant_agent.neyvia_agent_cli",
        "Fix add in calc.py to add its arguments. Run python -B calc.py and check verified add=5 before finishing.",
        "--root", str(root), "--control-root", str(root), "--transport", "codex-cli", "--model", "gpt-6-astra",
        "--reasoning-effort", "medium", "--allow-mutations", "--permission-mode", "workspace",
        "--no-specialists", "--no-computer-use", "--instructions-file", str(instructions),
        "--timeout-seconds", str(timeout), "--json"]
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "NEYVIA_STREAM_EVENTS": "1"}
    for key in ("NEYVIA_PROOF_ROOT", "NEYVIA_PROOF_CONVERSATION_ID", "FLUXIO_SESSION_FILE", "NEYVIA_STEER_INBOX", "NEYVIA_STEER_ACK"):
        env.pop(key, None)
    started = time.perf_counter()
    result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, encoding="utf-8",
        timeout=timeout + 30, **hidden_windows_subprocess_kwargs())
    (control / "cli.stdout").write_text(result.stdout, encoding="utf-8")
    (control / "cli.stderr").write_text(result.stderr, encoding="utf-8")
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    require(result.returncode == 0 and rows, "real C CLI failed; inspect scratch cli.stderr/stdout")
    receipt = rows[-1]
    gate = receipt.get("turnCompletion") or {}
    require(receipt["model"] == "gpt-6-astra" and receipt["provider"]["transport"] == "codex-app-server", receipt)
    require(gate.get("verifiedOutcome") == "done" and gate.get("evidence"), gate)
    require(gate["extraModelCalls"] == 0, "already verified turn made an extra model call")
    checked = subprocess.run([sys.executable, "-B", "calc.py"], cwd=root, capture_output=True, text=True, **hidden_windows_subprocess_kwargs())
    require(checked.returncode == 0 and "verified add=5" in checked.stdout, checked.stdout + checked.stderr)
    return {"ok": True, "model": receipt["model"], "transport": receipt["provider"]["transport"],
        "reportedOutcome": gate["reportedOutcome"], "verifiedOutcome": gate["verifiedOutcome"],
        "usage": receipt["usage"], "durationMs": receipt["durationMs"],
        "wallMs": round((time.perf_counter() - started) * 1000), "completion": gate,
        "independentReadback": checked.stdout.strip(), "receiptPath": receipt["receiptPath"],
        "receiptSha256": hashlib.sha256(Path(receipt["receiptPath"]).read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--real-c", action="store_true")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    root = (args.scratch or Path(tempfile.mkdtemp(prefix="neyvia-b3-"))).resolve()
    result = real_c(root / "real-C", args.timeout) if args.real_c else self_check(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / ("real-C.json" if args.real_c else "proof.json")).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
