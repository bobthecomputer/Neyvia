"""Worker setup contracts with real disposable files and fresh SDK closures."""
from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import time
from dataclasses import replace
from pathlib import Path

CACHE = "perf-worker.manual-freshness"
AUTHORITY = "perf-worker.fresh-bindings"
SCHEMA = "perf-worker.schema-validation"


def _manual_freshness(root):
    from .cl.protocol import _source_digest
    from .manual_versions import session_manual, session_scope, _canonical
    source = root / "manual.cl"
    source.write_text("first", encoding="utf-8")
    before = _source_digest(source)
    source.write_text("other", encoding="utf-8")
    after = _source_digest(source)
    assert before != after and after == hashlib.sha256(source.read_bytes()).hexdigest()
    with session_scope("perf-worker-proof"):
        assert session_manual(root, "worker", "first", {"value": 1}) == ("first", {"value": 1})
        _, document = session_manual(root, "worker")
        document["value"] = 99
        assert session_manual(root, "worker")[1] == {"value": 1}
        pin = next(root.glob("manual-session-pins/*/worker.json"))
        saved = json.loads(pin.read_text(encoding="utf-8"))
        saved.update(sha256="second", data={"value": 2})
        saved["snapshotSha256"] = hashlib.sha256(_canonical(saved["data"])).hexdigest()
        pin.write_text(json.dumps(saved), encoding="utf-8")
        assert session_manual(root, "worker") == ("second", {"value": 2})
        saved["data"]["value"] = 3
        pin.write_text(json.dumps(saved), encoding="utf-8")
        try:
            session_manual(root, "worker")
        except ValueError:
            pass
        else:
            raise AssertionError("A changed pin with an invalid checksum was accepted")
    return {"sourceChanged": True, "pinRefreshed": True, "tamperRefused": True, "copyIsolated": True}


async def _fresh_bindings(root):
    from agents import OpenAIProvider, RunContextWrapper
    from openai import AsyncOpenAI
    from .neyvia_agent import NeyviaAgentConfig, build_neyvia_agent
    client = AsyncOpenAI(api_key="disposable-contract-no-model-call")
    provider = OpenAIProvider(openai_client=client, use_responses=False)
    config = NeyviaAgentConfig(root=root, control_root=root, session_id="worker-contract",
        model="deepseek-v4.1-flash", transport="chat-completions", enable_specialists=False,
        situation_interface=False, permission_mode="workspace", native_mutation_tools=("workspace.write",))
    gateways = []
    timings = []
    try:
        for selected in (config, replace(config, permission_mode="read-only", native_mutation_tools=())):
            started = time.perf_counter()
            agent, _run_config, gateway = build_neyvia_agent(selected, provider=provider, instructions="Reply briefly.")
            timings.append(round((time.perf_counter() - started) * 1000, 3))
            gateways.append(gateway)
            tool = next(tool for tool in agent.tools if tool.name == "neyvia_native_call")
            target = "allowed.txt" if gateway.allow_mutations else "denied.txt"
            arguments = json.dumps({"tool_id": "workspace.write", "arguments_json": json.dumps({
                "path": target, "content": "current grant"}), "action_id": "worker-" + target})
            result = await tool.on_invoke_tool(RunContextWrapper(context=None), arguments)
            if gateway.allow_mutations:
                assert (root / target).is_file(), result
        assert (root / "allowed.txt").read_text(encoding="utf-8") == "current grant"
        assert not (root / "denied.txt").exists()
        assert gateways[0] is not gateways[1] and gateways[0].native is not gateways[1].native
        assert "workspace.write" in gateways[0].allowed_mutation_tools
        assert "workspace.write" not in gateways[1].allowed_mutation_tools
        prior_memory = gateways[0].memory_context
        gateways[0].memory_context = {"proof": "prior turn"}
        assert gateways[1].memory_context != gateways[0].memory_context
        gateways[0].memory_context = prior_memory
        assert all(not gateway._cl_protocol.manual_documents for gateway in gateways)
        prior_schema = gateways[0].native._specs["neyvia.state"].input_schema
        prior_schema["workerProofOnly"] = True
        assert "workerProofOnly" not in gateways[1].native._specs["neyvia.state"].input_schema
        help_result = gateways[0]._cl_protocol.run('help("notes")')
        assert "notes." in help_result["text"] and "notes" in gateways[0]._cl_protocol.manual_documents
        return {"buildMs": timings, "allowedWriteObserved": True, "nextTurnWriteRefused": True,
                "distinctGateways": True, "memoryNotShared": True, "manualsDeferred": True,
                "schemaCopiesIsolated": True, "deferredManualActuallyLoaded": True}
    finally:
        await client.close()


async def _schema_validation():
    from agents import RunContextWrapper
    from .neyvia_agent import _worker_function_tool
    observed = []

    def bind(identity):
        @_worker_function_tool(name_override="worker_schema_proof", description_override=identity)
        def current(amount: int) -> str:
            observed.append((identity, amount))
            return identity
        return current

    first, second = bind("first"), bind("second")
    context = RunContextWrapper(context=None)
    assert await first.on_invoke_tool(context, '{"amount":1}') == "first"
    assert await second.on_invoke_tool(context, '{"amount":2}') == "second"
    result = await second.on_invoke_tool(context, '{"amount":"invalid"}')
    assert "error" in result.lower() and observed == [("first", 1), ("second", 2)]
    assert first.description == "first" and second.description == "second"
    return {"freshClosures": True, "invalidArgumentsRefusedBeforeEffect": True, "descriptionsFresh": True}


def self_check(scratch=None):
    from .contract_gate import wants
    root = Path(tempfile.mkdtemp(prefix="perf-worker-", dir=scratch)).resolve()
    parent = Path(scratch or tempfile.gettempdir()).resolve()
    assert root.is_relative_to(parent) and root != parent
    checks = {CACHE: lambda: _manual_freshness(root),
              AUTHORITY: lambda: asyncio.run(_fresh_bindings(root)),
              SCHEMA: lambda: asyncio.run(_schema_validation())}
    cases = [{"id": identity, "contracts": [identity], "ok": True, "observed": check()}
             for identity, check in checks.items() if wants(identity)]
    return {"ok": bool(cases), "cases": cases, "contracts": [row["id"] for row in cases]}
