"""Outcome contracts for CL completion and stale native references."""
from __future__ import annotations

import json
from pathlib import Path

CONTRACTS = ("cl.completion-after-effect", "cl.stale-reference-preserves", "cl.turn-records-per-chat")


def require(condition, contract, detail):
    if not condition:
        raise ValueError(f"Contract {contract}: {detail}")


def check_completion(root):
    """Run CL against a real scratch note, then verify completion after a write."""
    from .neyvia_agent import NeyviaAgentConfig, _product_cl_completion
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_intent_plan import publish_plan
    from .ui_command_bus import bus_for

    root = Path(root).resolve()
    notes = root / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    note = notes / "Ideas.md"
    note.write_text("Original", encoding="utf-8")
    bus_for(root).put("notes:folder", str(notes))
    session = "cl-completion-proof"
    task = "cl-completion-proof-run"
    expression = 'notes.read(path="Ideas.md").body == "Original"'
    publish_plan(root, {"sessionId": session, "plan": [{
        "step": "Confirm the saved note", "status": "pending", "doneWhen": expression,
    }]})
    gateway = NeyviaToolGateway(root, allow_mutations=True, action_scope=session,
        allowed_mutation_tools={"neyvia.notes.write"})
    gateway.task_goal_root = root
    gateway.cl_task_id = task
    config = NeyviaAgentConfig(root=root, session_id=session, allow_mutations=True,
        native_mutation_tools=("neyvia.notes.write",))

    observed = gateway.call_native("neyvia.cl", {"lines":
        'notes.read(path="Ideas.md")\nG: notes.read(path="Ideas.md").body == "Original"\ndone("verified")'})
    require(observed["ok"], CONTRACTS[0], "CL did not observe and explicitly complete the authored note goal")
    bus = bus_for(root)
    require(bus.get_turn_record("completion", session, task) and bus.get_turn_record("protected", session, task)
            and not any(key.startswith(("cl:completion:", "cl:protected:")) for key in bus.snapshot()),
            CONTRACTS[2], "the CL run's per-turn records were not saved per chat, or leaked into the window state")
    before = _product_cl_completion(config, gateway, task)
    require(before["status"] == "completed" and before["goalChecks"]
            and before["goalChecks"][0]["passed"] and before["goalChecks"][0]["observed"],
            CONTRACTS[0], "product completion did not report a fresh passing observer")

    seen = gateway.call_native("neyvia.notes.read", {"path": "Ideas.md"})
    written = gateway.call_native("neyvia.notes.write", {"path": "Ideas.md", "body": "Changed", "expectedModified": seen["result"]["modified"]},
                                  action_id="cl-completion-proof-write")
    require(written.get("ok") is True and note.read_text(encoding="utf-8") == "Changed",
            CONTRACTS[0], "native write did not persist the changed note bytes")
    after = _product_cl_completion(config, gateway, task)
    require(after["status"] == "incomplete" and after.get("doneStatus") == "unverified"
            and gateway._cl_protocol.host.done_status is None,
            CONTRACTS[0], "a real native mutation retained prior CL completion")
    return {"before": before, "write": written, "savedText": note.read_text(encoding="utf-8"), "after": after}


def check_stale_reference(root):
    """Exercise HostContext refs while dispatching against a real scratch file."""
    from .cl.host import HostContext

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    note = root / "stale-reference.txt"
    note.write_text("Original", encoding="utf-8")
    token = "native-target-fixture"
    tools = [
        {"name": "win.observe", "inputSchema": {"type": "object", "properties": {}},
         "annotations": {"readOnlyHint": True}},
        {"name": "win.value", "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string"}}, "required": ["target"]}, "annotations": {"readOnlyHint": True}},
        {"name": "win.fill", "effect": "!", "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string"}, "value": {"type": "string"}}, "required": ["target", "value"]}},
    ]

    def dispatch(name, args, action_id=""):
        if name == "win.observe":
            return {"elements": [{"element_token": token, "role": "textbox", "label": "Note",
                                   "value": note.read_text(encoding="utf-8")}]}
        require(args.get("target") == token, CONTRACTS[1], "host changed the selected native target")
        if name == "win.fill":
            note.write_text(args["value"], encoding="utf-8")
            return {"ok": True}
        return {"value": note.read_text(encoding="utf-8")}

    contracts = {
        "win.value": {"refs": ["target"]},
        "win.fill": {"refs": ["target"], "snapshot": lambda args: dispatch("win.observe", {}),
            "checks_factory": lambda args: [{"name": "value", "observer": "win.value",
                "check": lambda args, value, before: host._observer("win.value", [],
                    {"target": args["target"]})["value"] == args["value"]}]},
    }
    window_tools=[
        {'name':'win.windows','inputSchema':{'type':'object','properties':{}},'annotations':{'readOnlyHint':True}},
        {'name':'win.text','inputSchema':{'type':'object','properties':{'window_id':{'type':'integer'}},
            'required':['window_id']},'annotations':{'readOnlyHint':True}}]
    def window_dispatch(name,args,action_id=''):
        if name=='win.windows':
            return {'windows':[{'window_id':note.stat().st_ino,'title':str(note),'process':'owned-file-observer'}]}
        require(args['window_id']==note.stat().st_ino,CONTRACTS[1],'Restored observer changed its file identity')
        return {'text':note.read_text(encoding='utf-8')}
    window_contracts={'win.text':{'window_selection':True}}
    host = HostContext(window_tools,window_dispatch,contracts=window_contracts)
    first = host.execute('win.windows()\nG: win.text(w1).text == "Original"\ndone("observed")')
    require(first["ok"], CONTRACTS[1], "initial native observation did not bind a live reference")
    bindings = json.loads(json.dumps(host.completion_bindings()))
    restored = HostContext(window_tools,window_dispatch,contracts=window_contracts)
    restored.restore_completion_bindings(bindings)
    require(restored.evaluate(host.goals[0])["passed"], CONTRACTS[1], "restored completion binding lost its current observation")
    note.write_text("External writer", encoding="utf-8")
    current = restored.evaluate(host.goals[0])
    require(not current["passed"] and current["observations"][0]["value"]["text"] == "External writer",
            CONTRACTS[1], "completion reused a cached pre-change value instead of rereading the file")

    host = HostContext(tools, dispatch, contracts=contracts)
    require(host.execute('win.observe()\nG: win.value(target=e1).value == "External writer"')["ok"],
            CONTRACTS[1], "could not bind the current native reference")
    require(host.execute("win.observe()")["ok"] and "e1" not in host.live_refs() and "e2" in host.live_refs(),
            CONTRACTS[1], "fresh observation did not supersede the old reference")
    edited = host.execute('win.fill(target=e2, value="First edit")')
    require(edited["ok"] and note.read_text(encoding="utf-8") == "First edit",
            CONTRACTS[1], "current reference failed to apply its real file effect")
    stale = host.execute('win.fill(target=e1, value="Stale edit")')
    require(not stale["ok"] and stale["status"] == "stale" and note.read_text(encoding="utf-8") == "First edit",
            CONTRACTS[1], "stale reference mutated the file or was not refused")
    require(token not in stale["text"], CONTRACTS[1], "stale-ref feedback exposed the native target token")
    return {"restoredObservation": current, "freshWrite": edited, "staleResult": stale,
            "finalText": note.read_text(encoding="utf-8")}


def check_turn_records(root):
    """Per-turn CL records leave the window-wide snapshot, stay readable per chat, and stay bounded.

    A bus made before turn_records existed is adopted on start; the product completion
    reader then finds its saved record; growth is capped per chat, by age and by bytes.
    """
    import sqlite3
    import time
    from . import ui_command_bus as module
    from .neyvia_agent import NeyviaAgentConfig, _product_cl_completion

    contract = CONTRACTS[2]
    root = Path(root).resolve()
    (root / ".agent_control").mkdir(parents=True, exist_ok=True)
    chat, task = "turn-records-proof", "turn-records-proof-run"
    legacy = {"cl:completion:" + json.dumps([chat, task], separators=(",", ":")): {"active": True, "doneStatus": "refused"},
              "cl:protected:" + json.dumps([chat, task], separators=(",", ":")): {"schema": "neyvia.cl-protected-state.v1",
                                                                                  "state": "x" * 200_000},
              "theme": "night"}
    with sqlite3.connect(root / ".agent_control" / "ui_commands.sqlite3") as db:
        db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executemany("INSERT INTO state VALUES(?,?)", [(key, json.dumps(value)) for key, value in legacy.items()])
    bus = module.bus_for(root)
    snapshot = bus.snapshot()
    require(snapshot == {"theme": "night"}, contract, "the window snapshot still carries per-turn CL records: " + ", ".join(snapshot)[:200])
    require(bus.get_turn_record("protected", chat, task)["state"] == "x" * 200_000, contract,
            "the adopted protected state did not read back byte for byte")
    listed = bus.turn_records(chat)
    require({row["kind"] for row in listed} == {"completion", "protected"} and all(row["storedBytes"] < 10_000 for row in listed),
            contract, "the chat's records were not listed, or were stored uncompressed")
    config = NeyviaAgentConfig(root=root, session_id=chat)
    product = _product_cl_completion(config, None, task)
    require(product["status"] == "incomplete" and product.get("doneStatus") == "refused", contract,
            "the product completion reader did not find the chat's saved record: " + str(product)[:200])

    for index in range(module.TURN_RECORDS_PER_CHAT + 2):
        bus.put_turn_record("completion", chat, "bounded-%d" % index, {"index": index})
    kept = [row["task"] for row in bus.turn_records(chat) if row["kind"] == "completion"]
    require(len(kept) == module.TURN_RECORDS_PER_CHAT and kept[0] == "bounded-%d" % (module.TURN_RECORDS_PER_CHAT + 1)
            and "bounded-0" not in kept, contract, "one chat's records grew past its bound: " + ", ".join(kept))

    stale = time.time() - module.TURN_RECORD_MAX_AGE_SECONDS - 60
    for name, value in (("old", 1), ("new", 2)):
        bus.put_turn_record("protected", "turn-records-aged", name, {"turn": value})
    bus.put_turn_record("protected", "turn-records-quiet", "only", {"quiet": True})
    with bus.connect() as db:
        db.execute("UPDATE turn_records SET updated=? WHERE (conversation=? AND task=?) OR conversation=?",
                   (stale, "turn-records-aged", "old", "turn-records-quiet"))
    bus.put_turn_record("completion", chat, "after-age", {"fresh": True})
    require(bus.get_turn_record("protected", "turn-records-aged", "old") is None
            and bus.get_turn_record("protected", "turn-records-aged", "new") == {"turn": 2}
            and bus.get_turn_record("protected", "turn-records-quiet", "only") == {"quiet": True}, contract,
            "age pruning kept a superseded record or dropped a chat's newest record")

    budget = module.TURN_RECORD_BUDGET_BYTES
    try:
        module.TURN_RECORD_BUDGET_BYTES = 0
        bus.put_turn_record("protected", "turn-records-budget", "newest", {"value": "y" * 1000})
        with bus.connect() as db:
            left = db.execute("SELECT conversation, task FROM turn_records").fetchall()
    finally:
        module.TURN_RECORD_BUDGET_BYTES = budget
    require([tuple(row) for row in left] == [("turn-records-budget", "newest")], contract,
            "the byte budget did not evict older records while keeping the one just written")
    return {"snapshot": snapshot, "adopted": listed, "product": product["status"], "boundedTasks": kept}


def check_procedure_goal(root):
    """Live-stream failure shapes, replayed through the real gateway on scratch files.

    A declared procedure's own G admits its steps without an authored G; a change
    without a G runs and the host checks it, and one that is refused for a missing
    argument leaves nothing pending; colon-less G, label-only batches, approval
    waits and describe(level=3) get the answers a model can act on. Completion follows.
    """
    from .neyvia_gateway import NeyviaToolGateway
    from .cl.protocol import unwrap

    contract = CONTRACTS[0]
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    report = root / "report.txt"
    report.write_text("# Replay report: two checks, both passed\n", encoding="utf-8")
    text = "# Made note: one line, 雪\U0001f642"
    # Scratch only. Local output registration needs an explicit grant. The gateway still
    # excludes commands and every other mutation outside this three-tool allowlist.
    gateway = NeyviaToolGateway(root, allow_mutations=True, action_scope="cl-procedure-goal-proof",
        managed_capabilities=False, permission_mode="full-access",
        allowed_mutation_tools={"workspace.write", "neyvia.artifact.publish", "neyvia.plan.update"})
    gateway.task_goal_root = root
    gateway.cl_task_id = "cl-procedure-goal-proof-run"

    def cl(lines):
        return gateway.call_native("neyvia.cl", {"lines": lines})

    def brief(result):
        return " / ".join(line for line in result["text"].splitlines() if line[:2] in {"R ", "X ", "Q ", "F "})[-400:]

    bare = cl('artifact.publish(title="Replay report")')
    host = gateway._cl_protocol.host
    reason = bare["results"][-1].get("error", "")
    require(not bare["ok"] and bare["status"] == "refused" and "needs path" in reason, contract,
            "a change without its argument was not refused by name: " + reason[:200])
    listed = unwrap(gateway.call_native("neyvia.artifact.list", {"limit": 50}))
    require(not listed.get("artifacts") and not host.pending_actions, contract,
            "the refused change published an artifact or stayed pending against done()")

    made = cl('run workspace.create-and-confirm(path="made.txt", content=' + json.dumps(text, ensure_ascii=False) + ')')
    require(made["ok"] and made["status"] == "ok" and "R workspace.create-and-confirm ok +G" in made["text"]
            and (root / "made.txt").read_text(encoding="utf-8") == text,
            contract, "a declared procedure without an authored G did not write and confirm its file: " + brief(made))

    goal = cl('G workspace.read(path="made.txt")["content"] == ' + json.dumps(text, ensure_ascii=False))
    require(goal["ok"] and "R G ok" in goal["text"].splitlines(), contract, "a colon-less G line was not authored")

    published = cl('artifact.publish(path="report.txt", kind="file", title="Replay report", requestId="cl-procedure-goal-1")')
    listed = unwrap(gateway.call_native("neyvia.artifact.list", {"limit": 50}))
    require(published["ok"] and "+effect-artifact-publish" in published["text"] and len(listed.get("artifacts") or []) == 1,
            contract, "a change under a goal already met did not publish and check exactly one artifact: " + brief(published))

    done = cl('done("Wrote made.txt and published report.txt")')
    require(done["ok"] and done["status"] == "ok", contract, "done() did not complete after procedure effects: " + brief(done))

    labels = cl('P workspace.create-and-confirm(path:"x.txt")')
    require(not labels["ok"] and "No CL statement ran" in labels["text"] and not (root / "x.txt").exists(),
            contract, "a manual label ran or the refusal had no explanation")
    plan = cl('run agents.verify-effect-plan-update(plan=[{"step":"Replay","status":"in_progress"}])')
    direct = 'plan.update(plan=[{"step":"Replay","status":"in_progress"}])'
    # "ok +G" on a procedure is printed only when its steps' effects were read back and passed (host._procedure).
    require(plan["ok"] and "R agents.verify-effect-plan-update ok +G" in plan["text"] and cl(direct)["ok"], contract,
            "a procedure without a G of its own was not checked by its step's effect: " + brief(plan))

    described = gateway.call_native("neyvia.cl.describe", {"layer": "workspace", "level": 3})
    first, _, body = described["text"].partition("\n")
    two = gateway.call_native("neyvia.cl.describe", {"layer": "workspace", "level": 2})["text"]
    require(first.startswith("Q level 3 reads as 2") and body == two, contract,
            "describe(level=3) did not explain and return level 2")
    primer = gateway.call_native("neyvia.cl.describe", {"primer": True, "level": 0})
    require(primer["text"].startswith("CL 1.1"), contract, "the standalone L0 primer was refused")

    # Exercise the normal restricted permission path separately from output registration.
    restricted = NeyviaToolGateway(root, managed_capabilities=False, action_scope="cl-procedure-restricted")
    waiting = restricted.call_native("neyvia.cl", {"lines":
        'run workspace.execute-scoped-command(command="echo replay", shell="powershell", cwd=".", timeoutMs=10000, maxOutputChars=2000)'})
    require(not waiting["ok"] and waiting["status"] == "ask" and "R terminal.exec ask" in waiting["text"],
            contract, "the ungranted command did not stop at ask: " + brief(waiting))
    return {"refusal": reason, "procedure": brief(made), "published": brief(published),
            "done": done["status"], "labelsRefusal": labels["results"][-1]["error"], "directCall": direct,
            "approvalWait": waiting["status"], "artifacts": len(listed["artifacts"])}


def self_check(scratch):
    import time
    from .contract_gate import wants
    root = Path(scratch).resolve() / "cl-completion"
    root.mkdir(parents=True, exist_ok=True)
    cases=[];started=time.perf_counter()
    for case,identity,action in ((CONTRACTS[0],CONTRACTS[0],check_completion),(CONTRACTS[1],CONTRACTS[1],check_stale_reference),
                                 ('cl.procedure-goal-journey',CONTRACTS[0],check_procedure_goal),
                                 (CONTRACTS[2],CONTRACTS[2],check_turn_records)):
        if not wants(identity):continue
        try:
            observed=action(root/case)
            cases.append({'id':case,'contracts':[identity],'ok':True,'observed':observed})
        except Exception as error:
            cases.append({'id':case,'contracts':[identity],'ok':False,'error':str(error)})
    return {'area':'cl-completion','ok':bool(cases) and all(c['ok'] for c in cases),'cases':cases,
            'durationMs':round((time.perf_counter()-started)*1000)}
