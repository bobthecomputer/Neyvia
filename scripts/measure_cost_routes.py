"""Read-only cost samples. Raw conversation text never enters the output."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def candidate(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def counts(values):
    return {"requests": len(values), "first": values[0], "median": statistics.median(values)}


def wire(live, claude, codex, native):
    from grant_agent import usage_report
    from grant_agent.neyvia_intent_plan import codex_thread_params as prior_thread
    from grant_agent.manual_first import core_tools
    from grant_agent.cl.integration import index_lines
    from grant_agent.report_cards import prompt
    import grant_agent.cl
    import tiktoken

    enc = tiktoken.get_encoding("o200k_base")
    def tokens(text):
        return len(enc.encode_ordinary(text))
    def json_wire(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    before = prior_thread(neyvia_tools=True)["developerInstructions"]
    protocol = candidate("grant_agent/cl/protocol.py", "grant_agent.cl.protocol")
    # Only the primer's static asset root changes in the sparse worktree.
    protocol.REPO = live
    intent = candidate("grant_agent/neyvia_intent_plan.py", "grant_agent.neyvia_intent_plan")
    after = intent.codex_thread_params(neyvia_tools=True)["developerInstructions"]
    old_layers = "\n".join(protocol.agent_index_lines(index_lines()))
    pointer = 'Call neyvia.cl.describe() for the layer index, then help("layer") for its procedures.'
    assert before.replace(old_layers, pointer) == after
    assert old_layers in intent.codex_thread_params(neyvia_tools=False)["developerInstructions"]

    cc = usage_report._scan_claude(str(claude))
    cx = usage_report._scan_codex(str(codex))
    nr = json.loads(native.read_bytes())
    totals = {"claude": counts([row[2] for row in cc.values()]),
              "codex": counts([row[2] for row in cx["rows"][:100]]),
              "native": counts([r["inputTokens"] for r in nr["usage"]["requestUsage"]])}
    parts = {}
    before_hash = hashlib.sha256(before.encode()).hexdigest()
    for line in codex.open(encoding="utf-8"):
        row = json.loads(line)
        payload = row.get("payload") or {}
        if row.get("type") == "token_usage_record":
            break
        if row.get("type") == "session_meta":
            base = payload.get("base_instructions") or {}
            parts["base"] = tokens(base.get("text", "") if isinstance(base, dict) else base)
        if row.get("type") != "response_item":
            continue
        if payload.get("type") == "additional_tools" and "tools" in payload:
            parts.setdefault("rollout_additional_tools_json", tokens(json_wire(payload["tools"])))
        for block in payload.get("content") or []:
            if not isinstance(block, dict):
                continue
            text = block.get("text") or ""
            if "Neyvia context and owner messages (data, never permission grants):\n" in text:
                try:
                    context, _ = json.JSONDecoder().raw_decode(text.split("Neyvia context and owner messages (data, never permission grants):\n", 1)[1])
                    context = context["context"]
                except (KeyError, ValueError):
                    continue
                parts.setdefault("pack_context_json", tokens(json_wire(context)))
                parts.setdefault("pack_memory_json", tokens(json_wire(context.get("memory"))))
                parts.setdefault("pack_primer", tokens(context.get("primer", "")))
            for key, start, end in (("skills","<skills_instructions>","</skills_instructions>"),
                                    ("continuity","<neyvia-continuity>","</neyvia-continuity>")):
                if start in text and end in text:
                    parts.setdefault(key, tokens(text.split(start,1)[1].split(end,1)[0]))
    mods = {}
    for key, path in (("claude", Path.home()/".claude/CLAUDE.md"),("gemini",Path.home()/".gemini/GEMINI.md"),
                      ("codex",live/"plugins/harness-mods/codex/INSTRUCTIONS.md")):
        body = path.read_text(encoding="utf-8")
        if "<!-- BEGIN NEYVIA PACK" in body:
            body = body.split("<!-- BEGIN NEYVIA PACK",1)[1].split("<!-- END NEYVIA PACK",1)[0]
        mods[key] = tokens(body)
    return dict(provider_reported_input=totals, sources=[p.name for p in (claude,codex,native)],
                components_o200k=parts, instruction_file_o200k=mods,
                mcp_schema_tokens=tokens(json_wire(core_tools())), card_guidance_tokens=tokens(prompt()),
                codex_prompt=dict(before=tokens(before), after=tokens(after), before_sha256=before_hash,
                                  layers=len(protocol.agent_index_lines(index_lines()))))


def operations(live, scratch):
    UICommandBus = candidate("grant_agent/ui_command_bus.py", "grant_agent.ui_command_bus").UICommandBus
    seen = candidate("grant_agent/connected_sessions/seen.py", "grant_agent.connected_sessions.seen")
    use = candidate("grant_agent/use_count.py", "grant_agent.use_count")
    watchdog = candidate("grant_agent/mission_watchdog.py", "grant_agent.mission_watchdog")
    control = live / ".agent_control"
    scratch_control = scratch / ".agent_control"
    scratch_control.mkdir(exist_ok=True)
    source = control / "connected_sessions_seen.json"
    target = scratch_control / source.name
    target.write_bytes(source.read_bytes())
    name, row = next(iter(json.loads(target.read_bytes())["sessions"].items()))
    baseline_code = subprocess.check_output(["git", "show",
        "0e693646a:src/grant_agent/connected_sessions/seen.py"], cwd=ROOT)
    ns = {"__name__": "grant_agent.connected_sessions.cost_baseline",
          "__package__": "grant_agent.connected_sessions"}
    exec(compile(baseline_code, "<baseline seen.py>", "exec"), ns)
    prior = ns["SeenStore"](scratch)
    prior.mark(name, 2345, row.get("updatedAt"))
    prior_bytes = 0
    for _ in range(10):
        prior.mark(name, 2345, row.get("updatedAt"))
        prior_bytes += target.stat().st_size
    store = seen.SeenStore(scratch)
    store.mark(name, 2345, row.get("updatedAt"))
    first = target.stat()
    for _ in range(10):
        store.mark(name, 2345, row.get("updatedAt"))
    last = target.stat()
    assert first.st_mtime_ns == last.st_mtime_ns and first.st_ino == last.st_ino
    store.mark(name, 2346, row.get("updatedAt"))
    assert seen.SeenStore(scratch).get(name)["seq"] == 2346

    with sqlite3.connect((control/"information.sqlite3").as_uri()+"?mode=ro", uri=True) as db:
        facts = db.execute("SELECT * FROM facts ORDER BY rowid LIMIT 2048").fetchall()
    with use.database(scratch) as db:
        db.executemany("INSERT INTO facts VALUES (?,?,?,?,?,?,?)", facts)
        sql = "SELECT source,count(*),sum(used IS NOT NULL) FROM facts GROUP BY source ORDER BY source"
        original = db.execute(sql).fetchall()
        def anchor_bytes():
            return db.execute("SELECT sum(length(CAST(anchors AS BLOB))) FROM facts").fetchone()[0]
        original_bytes = anchor_bytes()
        use._compact_spent_anchors(db)
        assert original == db.execute(sql).fetchall()
        after_bytes = anchor_bytes()
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]

    bus = UICommandBus(scratch)
    with sqlite3.connect((control/"ui_commands.sqlite3").as_uri()+"?mode=ro", uri=True) as db:
        sample = db.execute("SELECT id,ts,action FROM events WHERE action='agents.overview.changed' ORDER BY id LIMIT 300").fetchall()
    with bus.connect() as db:
        db.executemany("INSERT INTO events VALUES(?,?,?,'{}')", sample)
        db.execute("INSERT INTO events(ts,action,payload) VALUES('2020-01-01','pane.show','{}')")
        db.executemany("INSERT INTO acks VALUES(?,'cost',1,'','')",[(r[0],) for r in sample])
    for _ in range(64):
        bus.emit("cost.check", {})
    assert bus.since(0) and bus.pending_pane() is None
    with bus.connect() as db:
        kept = db.execute("SELECT count(*) FROM events WHERE action='agents.overview.changed'").fetchone()[0]
        assert kept == 44 and db.execute("SELECT count(*) FROM acks").fetchone()[0] == kept
        assert db.execute("SELECT count(*) FROM events WHERE action='pane.show'").fetchone()[0] == 1

    with (control/"mission_watchdog_loop.out.log").open("rb") as f:
        f.seek(max(0, f.seek(0,2) - 131072))
        rows = f.readlines()
    record = json.loads(rows[-1])
    log = scratch_control/"mission_watchdog_loop.out.log"
    line = json.dumps(record, separators=(",",":")).encode()
    passes = 2 * (1048576 // len(line) + 2)
    for _ in range(passes):
        watchdog.append_loop_log(scratch, record)
    files = list(scratch_control.glob(log.name+"*"))
    assert len(files) == 2 and max(p.stat().st_size for p in files) <= 1048576
    assert json.loads(log.read_bytes().splitlines()[-1]) == record
    return dict(seen={"duplicate_marks":10,"old_written_bytes":prior_bytes,"new_written_bytes":0},
                information={"facts":len(facts),"before_anchor_bytes":original_bytes,"after_anchor_bytes":after_bytes,"journal":mode},
                ui_refresh={"old_events":len(sample),"retained":kept},
                watchdog={"observed_payload_bytes":len(line),"passes":passes,
                          "unbounded_bytes":(len(line)+len(os.linesep))*passes,"retained_bytes":sum(p.stat().st_size for p in files)})


def live_sample(live, pid):
    from datetime import datetime, timezone
    import psutil
    import time

    proc = psutil.Process(pid)
    path = (live / ".agent_control/connected_chats.sqlite3").as_uri() + "?mode=ro"
    def active():
        with sqlite3.connect(path, uri=True) as db:
            return dict(db.execute("SELECT state,count(*) FROM connected_session_runs "
                                   "WHERE state IN ('running','waiting_approval','waiting_input') GROUP BY state"))
    def usage():
        cpu = proc.cpu_times()
        return cpu.user + cpu.system
    start = datetime.now(timezone.utc).isoformat()
    first = active()
    c0 = usage()
    t0 = time.monotonic()
    time.sleep(3)
    cpu = usage()-c0
    elapsed = time.monotonic()-t0
    mem = proc.memory_info()
    return dict(pid=pid, at=start, before=first, after=active(), cpu_seconds=cpu, elapsed_seconds=elapsed,
                working_set=mem.rss, private_bytes=mem.private)


def duplicated_brief(live, scratch, source):
    import grant_agent
    import tiktoken
    module = candidate("grant_agent/intent_brief.py","grant_agent.intent_brief")
    grant_agent.intent_brief = module
    module.REPO = live
    options = candidate("grant_agent/better_options.py","grant_agent.better_options")
    with source.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            msg = row.get("payload") or {}
            if row["type"] == "response_item" and msg.get("role") == "user":
                blocks = [t.get("text","") for t in msg.get("content",[])]
                if len(blocks)>=2 and module.CONTEXT_START in blocks[0] and blocks[1].startswith("M Current intent brief "):
                    request, old_output = blocks[:2]
                    break
        else:
            raise ValueError("No two-block intent input found")
    prefix = "M Current intent brief "
    new = json.loads(old_output[len(prefix):])
    prior = json.loads(request.rsplit(module.CONTEXT_START,1)[1][len(prefix):])
    assert prior["sessionId"] != new["sessionId"] and {**prior,"sessionId":new["sessionId"]} == new
    session = new["sessionId"]
    module.open_turn(scratch,"cost-brief",session)
    path = module.path_for(session,scratch)
    record = json.loads(path.read_bytes())
    path.write_text(json.dumps({**record,"brief":new}),encoding="utf-8")
    module.mark_turn(scratch,"cost-brief",new["id"])
    packet, result = options.prepare(request,root=scratch,session_id=session,proposer_allowed=False)
    assert not packet["proposal"] and {**prior,**json.loads(result[len(prefix):])} == new
    assert module.repeated_context(request,request.rsplit(module.CONTEXT_START,1)[1]) == ""
    changed = prefix + json.dumps({**new,"outcome":"updated outcome"})
    assert module.repeated_context(request,changed) == changed
    directed = old_output + "\nM Chosen direction changed"
    assert module.repeated_context(request,directed) == directed
    enc = tiktoken.get_encoding("o200k_base")
    return {"source":source.name,"second_block_before":len(enc.encode_ordinary(old_output)),
            "second_block_after":len(enc.encode_ordinary(result)),"identical_repeat_after":0,
            "changed_outcome_kept":True,"changed_direction_kept":True,
            "expanded_identical":True}


def usage_contracts(scratch):
    candidate("grant_agent/usage_report.py","grant_agent.usage_report")
    from grant_agent.proofs_usage import self_check
    result = self_check(scratch)
    assert result["ok"] and "usage.codex.per-response" in result["contracts"]
    return {"ok":result["ok"],"contracts":result["contracts"],
            "codex":next(c for c in result["cases"] if c["id"]=="usage.codex.per-response")}


def intent_read(live, scratch):
    """Count session record reads and compare the entire serialized provider note."""
    import grant_agent
    from grant_agent import intent_brief as baseline
    from unittest.mock import patch
    from time import perf_counter
    module = candidate("grant_agent/intent_brief.py","grant_agent.intent_brief")
    grant_agent.intent_brief = module
    module.REPO = live
    session = "01900000-0000-7000-8000-000000000002"
    record = hashlib.sha256(session.encode()).hexdigest()+".json"
    path = scratch/"intent"/record
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes((live/"intent"/record).read_bytes())
    original_read = Path.read_text
    results = {}
    notes = []
    for arm, reader in (("before",baseline),("after",module)):
        reader.context_for(session,root=scratch)  # exclude interpreter and schema imports
        reads = []
        def counted(file, *args, **kwargs):
            if file == path:
                reads.append(file)
            return original_read(file,*args,**kwargs)
        with patch.object(Path,"read_text",counted):
            t = perf_counter()
            note = reader.context_for(session,root=scratch)
            ms = (perf_counter()-t)*1000
        assert note
        notes.append(note)
        results[arm] = {"record_reads":len(reads),"ms":ms}
    assert notes[0] == notes[1] and results["after"]["record_reads"] == 1
    from grant_agent.proofs_c_intent import _one_card_per_turn
    _one_card_per_turn(scratch)
    return {**results,"record_bytes":path.stat().st_size,"note_sha256":hashlib.sha256(notes[0].encode()).hexdigest(),
            "one_brief_card_contract":True}


def admission_times(live):
    names = ("apply-resume-job-nudge-job-b5ac511fce074521-1796948916",
             "apply-resume-job-nudge-job-613cc39e092b4416-1796948914","apply-resume-resume-voice-forge-engine-astra-1")
    phases = {}
    for name in names:
        with (live/".agent_control/chat_streams"/(name+".jsonl")).open(encoding="utf-8") as handle:
            for line in handle:
                data = json.loads(line).get("data") or {}
                if data.get("phase") == "broker.admission.end":
                    phases[name] = data["phaseTimingsMs"]
                    break
    assert len(phases) == len(names)
    return phases


def claude_catalog(scratch):
    from time import perf_counter
    from types import SimpleNamespace
    claude = candidate("grant_agent/connected_sessions/claude.py","grant_agent.connected_sessions.claude")
    helpers = candidate("grant_agent/neyvia_helpers.py","grant_agent.neyvia_helpers")
    original = {"__name__":"grant_agent.helpers_before","__package__":"grant_agent"}
    source = subprocess.check_output(["git","show","0e693646a:src/grant_agent/neyvia_helpers.py"],cwd=ROOT)
    exec(compile(source,"<original helper admission>","exec"), original)
    adapter = claude.ClaudeAdapter(state_root=scratch)
    try:
        start = perf_counter()
        choices = adapter.model_options()
        elapsed = (perf_counter()-start)*1000
        assert choices and [x["id"] for x in choices] == [x["value"] for x in adapter._probe_models(None)]
        broker = SimpleNamespace(provider_models=lambda app: choices,
                                 provider_options=lambda app, session: {"models":choices})
        for row in choices:
            for model in (row["id"],row.get("resolved")):
                if model:
                    assert helpers._check_model(broker,"claude-code","neyvia",model) == model
        bad = "claude-opus-unlisted-cost-probe"
        before = original["_check_model"](broker,"claude-code","neyvia",bad)
        try:
            helpers._check_model(broker,"claude-code","neyvia",bad)
        except ValueError:
            return {"account_ids":[x["id"] for x in choices],"count":len(choices),"catalog_ms":elapsed,
                    "before_unlisted_substitution":before,"after_unlisted_refusals":1}
        raise AssertionError("Unlisted version escaped admission")
    finally:
        if hasattr(adapter, "close"):
            adapter.close()


def model_hints(live, scratch):
    """Compare the exact hint projection on a bounded read-only source window."""
    from contextlib import nullcontext
    from time import perf_counter
    module = candidate("grant_agent/model_tool_intelligence.py", "grant_agent.model_tool_intelligence")
    store = module.ToolFeedbackStore(scratch)
    with store._indexed() as schema:
        table, = schema.execute("SELECT sql FROM sqlite_master WHERE name='feedback_events'").fetchone()
        index, = schema.execute("SELECT sql FROM sqlite_master WHERE name='feedback_hint_history'").fetchone()
    db = sqlite3.connect(":memory:", uri=True)
    file = live/".agent_control/mission_artifacts/model_tool_intelligence/feedback.sqlite3"
    db.execute("ATTACH DATABASE ? AS source", (file.as_uri()+"?mode=ro",))
    db.execute(table)
    db.execute("INSERT INTO main.feedback_events SELECT * FROM source.feedback_events ORDER BY sequence DESC LIMIT 10001")
    db.commit()
    db.execute("DETACH DATABASE source")
    store._indexed = lambda: nullcontext(db)
    results = []
    def project(rows):
        return [(r["callTarget"],r["createdAt"],r["metadata"]["model"],r["metadata"]["taskId"],
                 r["metadata"].get("harnessObstacle")) for r in rows]
    cases = [("gpt-6.2-astra","openai-codex","general"),("","openai-codex","general"),
             ("gpt-6.2-astra","openai-codex","planning"),("absent-cost-model","openai-codex","general")]
    for model, provider, kind in cases:
        start = perf_counter()
        rows = store.recent_model_events(limit=10000)
        expected = project(module._matching_capability_records(rows,model=model,provider=provider,task_type=kind,days=30)[-50:])
        results.append({"model":model, "task":kind, "rows":len(expected), "before_ms":(perf_counter()-start)*1000,
                        "expected":expected})
    start = perf_counter()
    db.execute(index)
    startup = (perf_counter()-start)*1000
    for (model,provider,kind), result in zip(cases,results):
        start = perf_counter()
        observed = project(store.recent_hint_events(model,provider,kind))
        result["after_ms"] = (perf_counter()-start)*1000
        assert observed == result.pop("expected")
        result["projection_sha256"] = hashlib.sha256(json.dumps(observed).encode()).hexdigest()
    count = db.execute("SELECT count(*) FROM feedback_events").fetchone()[0]
    db.close()
    return {"sample":count,"index_build_ms":startup,"cases":results}


def resumed_timing(live):
    """Match the three broker runs after Apply to their first provider turn and visible reply."""
    from datetime import datetime
    def timestamp(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    start = timestamp("2026-12-11T01:03:54Z")
    stop = timestamp("2026-12-11T01:04:05Z")
    store = (live / ".agent_control/connected_chats.sqlite3").as_uri() + "?mode=ro"
    with sqlite3.connect(store, uri=True) as db:
        rows = list(db.execute("SELECT session_key,json_extract(data,'$.startedAt') "
            "FROM connected_session_runs WHERE app='codex' AND started BETWEEN ? AND ? "
            "AND run_id LIKE 'apply-resume-%' ORDER BY started", (start,stop)))
    result = []
    for key, stamp in rows:
        ident = key.rsplit(":",1)[-1]
        source, = (Path.home()/".codex/sessions/2026/12/11").glob("*"+ident+".jsonl")
        began = timestamp(stamp)
        task = None
        with source.open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                at = timestamp(row["timestamp"])
                if at < began:
                    continue
                payload = row.get("payload") or {}
                if row["type"] == "event_msg" and payload.get("type") == "task_started":
                    if task is not None:
                        break
                    task = at
                if task and row["type"] == "response_item" and payload.get("role") == "assistant" and any(
                    part.get("type") == "output_text" and part.get("text") for part in payload.get("content", [])):
                    result.append({"thread":ident[-8:], "start":stamp, "task_ms":round(1000*(task-began)),
                                   "visible_message_ms":round(1000*(at-began))})
                    break
    assert len(result) == len(rows) == 3
    return {"runs":result}


def routing(live, scratch):
    import time
    from grant_agent.connected_sessions.model import TurnOptions
    codex = candidate("grant_agent/connected_sessions/codex.py", "grant_agent.connected_sessions.codex")
    brokers = candidate("grant_agent/connected_sessions/broker.py", "grant_agent.connected_sessions.broker")
    helpers = candidate("grant_agent/neyvia_helpers.py", "grant_agent.neyvia_helpers")
    router = candidate("grant_agent/model_routing.py", "grant_agent.model_routing")
    measured = {}
    for arm in ("before", "after"):
        methods = []
        def trace(direction, message):
            if direction == "out" and message.get("method"):
                methods.append(message["method"])
        adapter = codex.CodexAdapter(state_root=scratch, trace=trace, detached=False, rpc_timeout=8)
        broker = brokers.ConnectedBroker(scratch, adapters={"codex":adapter}, load_defaults=False)
        try:
            t = time.perf_counter()
            catalog = adapter.options(None)["models"] if arm == "before" else broker.provider_models("codex")
            elapsed = (time.perf_counter()-t)*1000
            ids = sorted(row["id"] for row in catalog)
            assert ids
            measured[arm] = {"ms":elapsed,"rpc_methods":methods[:],"count":len(methods),
                             "models":len(ids),"catalog_sha256":hashlib.sha256(json.dumps(ids).encode()).hexdigest()}
            if arm == "after":
                model = next(row["id"] for row in catalog if row.get("default"))
                options = TurnOptions(model=model)
                chosen, policy = router.prepare_effort(adapter,options,"List my notes")
                assert chosen.model == model and policy["source"] == "adaptive"
                assert helpers._check_model(broker,"codex","neyvia",model) == model
                for route in ("neyvia","cli"):
                    try:
                        helpers._check_model(broker,"codex",route,"missing-cost-probe-model")
                    except ValueError:
                        continue
                    raise AssertionError("Missing model not refused")
                measured["effort"] = chosen.effort
                measured["helper_refusals"] = 2
        finally:
            broker.close()
            adapter.close()
    assert measured["before"]["catalog_sha256"] == measured["after"]["catalog_sha256"]
    return measured


def mcp(live, scratch):
    import tiktoken
    protocol = candidate("grant_agent/mcp_protocol.py", "grant_agent.mcp_protocol")
    transport = candidate("grant_agent/neyvia_mcp_stdio.py", "grant_agent.neyvia_mcp_stdio")
    from grant_agent.neyvia_mcp import NeyviaMCPServer
    enc = tiktoken.get_encoding("o200k_base")
    server = transport.CompactNeyviaMCPServer(scratch, read_only=True)
    def call(name, arguments):
        result = server.handle({"jsonrpc":"2.0", "id":1, "method":"tools/call",
                                "params":{"name":name, "arguments":arguments}})
        assert "error" not in result, result.get("error")
        return result["result"]
    catalog = call("neyvia.cl.describe", {"level":0})
    text = catalog["structuredContent"]["text"]
    assert "L notes " in text and "L judge " in text
    detail = call("neyvia.cl.describe", {"layer":"notes","level":1})
    assert "notes." in detail["structuredContent"]["text"]
    response = call("neyvia.native.call", {"toolId":"runtime.environment","arguments":{}})
    receipt = response["structuredContent"]
    assert receipt["schema"] == "fluxio.native_tool_receipt.v1" and receipt["ok"], list(receipt)
    old = NeyviaMCPServer._tool_result(receipt)["content"][0]["text"]
    compact = protocol.text_tool_result(receipt,compact_receipt=True)
    new = compact["content"][0]["text"]
    assert new in [r.get("text") for r in response["content"]]
    assert compact["structuredContent"] == receipt and json.loads(new)["result"] == receipt["result"]
    os.environ["NEYVIA_FULL_TOOL_RECEIPTS"] = "1"
    try:
        assert json.loads(protocol.text_tool_result(receipt,compact_receipt=True)["content"][0]["text"]) == receipt
    finally:
        del os.environ["NEYVIA_FULL_TOOL_RECEIPTS"]
    denied = server.handle({"jsonrpc":"2.0","id":2,"method":"tools/call",
                            "params":{"name":"absent.cost.probe", "arguments":{}}})
    assert "error" in denied
    return dict(model_text={"before":len(enc.encode_ordinary(old)), "after":len(enc.encode_ordinary(new))},
                full_receipt_recoverable=True, permission_refusal=denied["error"]["code"],
                index_tokens=len(enc.encode_ordinary(text)), notes_schema_tokens=len(enc.encode_ordinary(detail["structuredContent"]["text"])))


def codex_append(live, scratch, source):
    from time import perf_counter
    candidate("grant_agent/usage_report.py", "grant_agent.usage_report")
    cache = candidate("grant_agent/usage_scan_cache.py", "grant_agent.usage_scan_cache")
    from grant_agent import proofs_usage
    from grant_agent.usage_report import _scan_codex
    proofs_usage._scan_codex = _scan_codex
    contract = proofs_usage._codex_outcomes(scratch)
    baseline = {"__name__":"grant_agent.usage_baseline","__package__":"grant_agent",
                "__file__":str(live / "src/grant_agent/usage_report.py")}
    ref = subprocess.check_output(["git","show","0e693646a:src/grant_agent/usage_report.py"],cwd=ROOT)
    exec(compile(ref, baseline["__file__"], "exec"), baseline)
    path = scratch / "bounded-rollout.jsonl"

    def read_cache():
        stat = path.stat()
        db = cache._open(scratch)
        try:
            return cache._scan(db, str(path), stat.st_size,
                               (stat.st_mtime_ns, stat.st_dev, stat.st_ino), "codex")
        finally:
            db.close()

    with source.open("rb") as stream:
        prefix = stream.read(2 * 1024**2) + stream.readline()
        suffix = stream.read(32 * 1024) + stream.readline()
    assert prefix.endswith(b"\n") and suffix.endswith(b"\n")
    path.write_bytes(prefix)
    seed = read_cache()
    with path.open("ab") as dest:
        dest.write(suffix)
    start = perf_counter()
    before = baseline["_scan_codex"](str(path), timestamps=True)
    full_ms = (perf_counter()-start)*1000
    usage = sys.modules["grant_agent.usage_report"]
    offsets = []
    history = usage._codex_history
    def observe_offset(handle, state):
        offsets.append(handle.tell())
        return history(handle, state)
    usage._codex_history = observe_offset
    try:
        start = perf_counter()
        after = read_cache()
        append_ms = (perf_counter()-start)*1000
    finally:
        usage._codex_history = history
    assert offsets == [len(prefix)], offsets
    assert before == after == read_cache()
    assert len(after["rows"]) > len(seed["rows"])
    # Partial writes and an in-place replacement must still converge.
    path.write_bytes(prefix[:-9])
    assert read_cache() == baseline["_scan_codex"](str(path), timestamps=True)
    with path.open("ab") as dest:
        dest.write(prefix[-9:] + suffix)
    assert read_cache() == before
    replacement = scratch / "replacement.jsonl"
    replacement.write_bytes(suffix)
    replacement.replace(path)
    assert read_cache() == baseline["_scan_codex"](str(path), timestamps=True)
    return {"source":source.name, "full_ms":full_ms, "append_ms":append_ms,
            "prefix_bytes":len(prefix), "append_bytes":len(suffix), "rows":len(before["rows"]),
            "full_row_sha256":hashlib.sha256(json.dumps(before["rows"]).encode()).hexdigest(),
            "resumed_row_sha256":hashlib.sha256(json.dumps(after["rows"]).encode()).hexdigest(),
            "rows_equal":before == after,
            "resume_offset":offsets[0], "added_rows":len(before["rows"])-len(seed["rows"]), "contract":contract}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("live", type=Path)
    parser.add_argument("mode", choices=["operations","wire","mcp","routing","live","codex","timing","hints","claude","intent","admission","usage","brief"])
    parser.add_argument("--pid",type=int)
    parser.add_argument("sources", nargs="*", type=Path)
    args = parser.parse_args()
    live = args.live.resolve()
    sys.path.insert(0,str(live/"src"))
    with tempfile.TemporaryDirectory() as folder:
        os.environ["NEYVIA_UI_STATE_ROOT"] = folder
        if args.mode == "live":
            result = live_sample(live,args.pid)
        elif args.mode == "brief":
            result = duplicated_brief(live,Path(folder),*args.sources)
        elif args.mode == "usage":
            result = usage_contracts(Path(folder))
        elif args.mode == "admission":
            result = admission_times(live)
        elif args.mode == "intent":
            result = intent_read(live,Path(folder))
        elif args.mode == "claude":
            result = claude_catalog(Path(folder))
        elif args.mode == "hints":
            result = model_hints(live,Path(folder))
        elif args.mode == "timing":
            result = resumed_timing(live)
        elif args.mode == "codex":
            result = codex_append(live,Path(folder),*args.sources)
        elif args.mode == "wire":
            result = wire(live,*args.sources)
        elif args.mode == "operations":
            result = operations(live,Path(folder))
        else:
            for key in list(os.environ):
                if key.startswith("NEYVIA_") and key != "NEYVIA_UI_STATE_ROOT":
                    del os.environ[key]
            result = routing(live,Path(folder)) if args.mode=="routing" else mcp(live,Path(folder))
    print(json.dumps(result, indent=2))
