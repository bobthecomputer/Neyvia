"""Only PTC's executable manual contracts; no global gates or model stand-ins."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time

CONTRACTS = (
    "ptc.gateway-and-summary", "ptc.permissions", "ptc.isolation-and-limits",
    "ptc.clean-errors", "ptc.route-parity", "ptc.anthropic-protocol",
)


def _anthropic_adapter():
    """Exercise protocol plumbing with documented blocks, not a live API claim."""
    import asyncio
    import os
    import httpx
    from types import SimpleNamespace
    from agents import ModelSettings, function_tool
    from .neyvia_gateway import NeyviaToolGateway
    from .program_anthropic import AnthropicProvider, CODE_TYPE
    original = httpx.AsyncClient
    variable = "NEYVIA_PTC_PROTOCOL_FIXTURE_KEY"
    previous = os.environ.get(variable)
    os.environ[variable] = "protocol-fixture-not-a-live-credential"
    requests = []
    try:
        with tempfile.TemporaryDirectory(prefix="neyvia-ptc-protocol-") as folder:
            root = Path(folder)
            (root / "count.json").write_text('{"count":3}', encoding="utf-8")
            gateway = NeyviaToolGateway(root, managed_capabilities=False)
            @function_tool
            def neyvia_native_call(tool_id: str, arguments_json: str) -> str:
                return json.dumps(gateway.call_native(tool_id, json.loads(arguments_json)))
            def transport(request):
                body = json.loads(request.content)
                requests.append(body)
                number = len(requests)
                assert body["tools"][-1] == {"type": CODE_TYPE, "name": "code_execution"}
                if number == 1:
                    content = [{"type": "server_tool_use", "id": "program", "name": "code_execution", "input": {"code": "print(await neyvia_native_call(...))"}},
                        {"type": "tool_use", "id": "call", "name": "neyvia_native_call", "input": {"tool_id": "workspace.read", "arguments_json": '{"path":"count.json"}'}, "caller": {"type": CODE_TYPE, "tool_id": "program"}}]
                else:
                    assert body["container"] == "fixture-container" and body["tools"] == requests[0]["tools"]
                    assert body["messages"][-2]["content"][1]["caller"]["tool_id"] == "program"
                    last = body["messages"][-1]["content"]
                    assert len(last) == 1 and last[0]["type"] == "tool_result" and isinstance(last[0]["content"], str)
                    actual = json.loads(last[0]["content"])
                    assert actual["ok"] and json.loads(actual["result"]["content"])["count"] == 3
                    content = [{"type": "code_execution_tool_result", "tool_use_id": "program", "content": {"type": "code_execution_result", "stdout": "3\n", "stderr": "", "return_code": 0}}, {"type": "text", "text": "3"}]
                return httpx.Response(200, json={"content": content, "container": {"id": "fixture-container"}, "stop_reason": "tool_use" if number == 1 else "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})
            httpx.AsyncClient = lambda **kwargs: original(transport=httpx.MockTransport(transport), **kwargs)
            provider = AnthropicProvider(SimpleNamespace(model="claude-sonnet-4-6", api_key_env=variable, base_url="https://api.anthropic.com"))
            provider.gateway = gateway
            model = provider.get_model(provider.config.model)
            from unittest.mock import patch
            with patch.dict(os.environ, {"NEYVIA_ANTHROPIC_NATIVE_PTC": "1"}):
                result = asyncio.run(model.get_response("Read the file", "count", ModelSettings(), [neyvia_native_call], None, [], None))
            assert len(requests) == 2 and result.output[0].content[0].text == "3"
            assert result.usage.requests == 2
            assert len(list((root / ".agent_control/programs").glob("anthropic-*.json"))) == 1
    finally:
        httpx.AsyncClient = original
        if previous is None:
            os.environ.pop(variable, None)
        else:
            os.environ[variable] = previous


def self_check():
    from .neyvia_gateway import NeyviaToolGateway
    from .manual_first import core_tools
    from .program_tools import NAME
    checked = []
    def require(value, contract, message):
        if not value:
            raise ValueError(contract + ": " + message)
    with tempfile.TemporaryDirectory(prefix="neyvia-ptc-") as folder:
        root = Path(folder)
        root.joinpath("one.json").write_text('{"count":3}', encoding="utf-8")
        root.joinpath("two.json").write_text('{"count":7}', encoding="utf-8")
        gateway = NeyviaToolGateway(root, managed_capabilities=False)
        def run(code, **limits):
            return gateway.call_native(NAME, {"code": code, **limits})
        receipt = run("total = 0\nfor path in ['one.json', 'two.json']:\n    r = workspace_read(path=path)\n    total += json.loads(r['result']['content'])['count']\nprint(total)")
        require(receipt["ok"] and receipt["stdout"] == "10\n" and len(receipt["tools"]) == 2,
                CONTRACTS[0], str(receipt))
        saved = json.loads(Path(receipt["receiptPath"]).read_text(encoding="utf-8"))
        from .program_tools import read_receipt
        require(read_receipt(root, receipt["runId"])["code"] == saved["code"], CONTRACTS[0], "Saved code unavailable to the owner UI")
        try:
            read_receipt(root, "../outside")
        except ValueError:
            pass
        else:
            raise ValueError(CONTRACTS[2] + ": receipt traversal accepted")
        require(saved["code"] and all(row["receiptPath"] for row in saved["tools"]) and "one.json" not in receipt["stdout"], CONTRACTS[0], "Missing normal tool receipts or leaked intermediates")
        checked.append(CONTRACTS[0])
        helpers = run("def read_count(path):\n    r = workspace_read(path=path)\n    if not isinstance(r, dict) or not r['ok']:\n        raise ValueError('Read failed')\n    return json.loads(r['result']['content'])['count']\ntry:\n    assert read_count('one.json') == 3\n    print('helpers work')\nexcept Exception as error:\n    print(str(error))")
        require(helpers["ok"] and helpers["stdout"] == "helpers work\n", CONTRACTS[0], str(helpers))
        gate = run("workspace_write(path='blocked.txt', content='no', action_id='ptc-blocked')\nprint('wrong')")
        require(gate["status"] == "approval_required" and gate["gate"]["status"] == "approval_required"
                and not root.joinpath("blocked.txt").exists() and not gate["stdout"], CONTRACTS[1], str(gate))
        checked.append(CONTRACTS[1])
        swallowed = run("try:\n    workspace_write(path='blocked.txt', content='no', action_id='ptc-swallow')\nexcept:\n    print('wrong')\nprint('also wrong')")
        require(swallowed["status"] == "approval_required" and not swallowed["stdout"], CONTRACTS[1], "Program swallowed a permission gate")
        for code in ["import os", "open('one.json')", "print((1).__class__)", "import socket", "print(globals())", "import pathlib", "print(json.__dict__)"]:
            require(not run(code)["ok"], CONTRACTS[2], "Escape accepted: " + code)
        timeout = run("while True:\n    pass", timeoutSeconds=1)
        require(not timeout["ok"] and "time limit" in timeout.get("error", ""), CONTRACTS[2], str(timeout))
        # Out of time: what finished comes back with its answers, and a call still running is named (nothing may assume
        # it failed). Before 15 Dec only the error line came back, so the finished reads were paid for and lost.
        from .program_tools import run as run_program
        def slow(name, arguments, *, action_id=""):
            if name == "neyvia.files.list":
                time.sleep(4)
            return {"ok": True, "status": "completed", "receipt_path": "r.json", "result": {"path": arguments.get("path")}}
        late = run_program(gateway, {"code": "print('start')\nworkspace_read(path='one.json')\nneyvia_files_list(path='.')\nprint('never')",
                                     "timeoutSeconds": 2}, dispatcher=slow)
        require(late["status"] == "timed_out" and late["stdout"] == "start\n" and late["finished"] == [{"tool": "workspace.read", "result": {"path": "one.json"}}]
                and [row["tool"] for row in late["stillRunning"]] == ["neyvia.files.list"] and "neyvia.files.list" in late["next"]
                and "finished" not in json.loads(Path(late["receiptPath"]).read_text(encoding="utf-8")), CONTRACTS[2], str(late))
        bounded = run("print('é' * 20000)", maxOutputBytes=256)
        require(bounded["ok"] and bounded["truncated"] and len(bounded["stdout"].encode()) <= 256, CONTRACTS[2], "Output limit failed")
        memory = run("x = 'x' * 300000000", memoryMb=64)
        require(not memory["ok"], CONTRACTS[2], "Memory limit failed")
        calls = run("workspace_read(path='one.json')\nworkspace_read(path='two.json')", maxToolCalls=1)
        require(not calls["ok"] and len(calls["tools"]) == 1 and 'tool limit' in calls.get('error',''), CONTRACTS[2], "Tool call limit failed")
        outside = run("print(workspace_read(path='../outside.txt'))")
        require("outside" in outside["stdout"].lower() or "error" in outside["stdout"].lower(), CONTRACTS[2], str(outside))
        checked.append(CONTRACTS[2])
        failure = run("print('before')\nprint(1/0)")
        require(failure["status"] == "failed" and "ZeroDivisionError" in failure["error"] and failure["stdout"] == "before\n", CONTRACTS[3], str(failure))
        syntax = run("for")
        require("SyntaxError" in syntax.get("error", ""), CONTRACTS[3], str(syntax))
        checked.append(CONTRACTS[3])
        from .tool_doors import choose
        require(any(row["name"] == "neyvia.run" for row in core_tools()) and choose("run", {"code": "print(1)"}, {NAME}, {})["tool"] == NAME,
                CONTRACTS[4], "Codex MCP lacks PTC")
        from .claude_code_host import _tools
        require(any(row["neyviaName"] == NAME for row in _tools(root)), CONTRACTS[4], "Claude mod lacks PTC")
        from .connected_sessions.neyvia_items import receipt_of
        overlay = {"options": None, "optionsGate": {"proposal": False}}
        complete = {"toolTimeline": [{"tool": NAME}], "runtime": "neyvia-agent"}
        replay = receipt_of({"turnReceipt": overlay, "runtimeResult": {"turnReceipt": overlay, "compartment": {"turnReceipt": complete}}})
        require(replay["toolTimeline"] == complete["toolTimeline"], CONTRACTS[4], "Options overlay hid the real program on replay")
        from agents import function_tool
        from agents.tool_context import ToolContext
        from .program_tools import sdk_tool
        import asyncio
        bound = sdk_tool(gateway, function_tool)
        sdk_answer = json.loads(asyncio.run(bound.on_invoke_tool(ToolContext(context=None, tool_name=bound.name,
            tool_call_id="ptc-contract-sdk", tool_arguments="{}"),
            json.dumps({"code": "print(json.loads(workspace_read(path='one.json')['result']['content'])['count'])"}))))
        require(sdk_answer["ok"] and sdk_answer["stdout"] == "3\n" and len(sdk_answer["tools"]) == 1,
                CONTRACTS[4], "The actual SDK program binding did not dispatch the real workspace read")
        # Exercise the HTTP-owner dispatch helper with its actual nested owner call.
        from .neyvia_cl import call_owner
        from .neyvia_workspace_tools import workspace_for
        from types import SimpleNamespace
        workspace = workspace_for(root, SimpleNamespace(root=root, username="ptc-contract"))
        owner_answer = call_owner(workspace, NAME,
            {"code": "for i in range(2):\n    print(tool('neyvia.time.now', {}))"},
            session={"username": "ptc-contract", "sessionId": "ptc-contract-owner"}, owner="ptc-contract")
        require(owner_answer["ok"] and len(owner_answer["tools"]) == 2 and owner_answer["stdout"],
                CONTRACTS[4], str(owner_answer))
        checked.append(CONTRACTS[4])
    from .program_anthropic import protocol_contract
    protocol_contract()
    _anthropic_adapter()
    checked.append(CONTRACTS[5])
    return {"ok": True, "contracts": checked, "skipped": [{"contract": "ptc.chat-card", "reason":
            "it shows the card of one recorded model task in a real browser; scripts/proof_program_calling.mjs runs it after such a task"}]}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=2))
