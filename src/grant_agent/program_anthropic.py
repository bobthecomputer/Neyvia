"""Anthropic Messages protocol adapter, including native programmatic calls.

Reference: https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling
Inspected 2026-10-23. Claude Code and OpenAI-compatible proxies keep portable PTC.
"""
from __future__ import annotations

import json
import os
import uuid

CODE_TYPE = "code_execution_20260120"
CODE_CALLABLE = {"neyvia_native_call", "neyvia_tools_search", "neyvia_tools_describe", "cl",
                 "neyvia_workspace_read", "workspace_read", "neyvia_manual_index", "neyvia_manual_load", "neyvia_access_context"}


def native_tools(tools, enabled):
    rows = []
    for tool in tools:
        if not hasattr(tool, "params_json_schema"):
            raise ValueError("Anthropic Messages supports Neyvia function tools only")
        row = {"name": tool.name, "description": tool.description, "input_schema": tool.params_json_schema}
        # These wrappers return text/JSON and capture the caller's gateway. Image,
        # question and specialist tools retain their normal direct SDK lifecycle.
        if enabled and tool.name in CODE_CALLABLE:
            row["allowed_callers"] = ["direct", CODE_TYPE]
        rows.append(row)
    if enabled:
        rows.append({"type": CODE_TYPE, "name": "code_execution"})
    return rows


def continuation(body, response, results):
    """Preserve opaque content (caller/thinking/server results) and container ID."""
    container = (response.get("container") or {}).get("id") or body.get("container")
    if not container:
        raise ValueError("Anthropic paused a program without a container ID")
    return {**body, "container": container, "messages": [*body["messages"],
        {"role": "assistant", "content": response["content"]},
        {"role": "user", "content": results}]}


def messages(items):
    if isinstance(items, str):
        return [{"role": "user", "content": items}]
    rows = []
    for item in items:
        kind = item.get("type", "message")
        if kind == "function_call":
            row = {"role": "assistant", "content": [{"type": "tool_use", "id": item["call_id"],
                "name": item["name"], "input": json.loads(item["arguments"])}]}
        elif kind == "function_call_output":
            row = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": item["call_id"],
                "content": item["output"] if isinstance(item["output"], str) else json.dumps(item["output"])}]}
        elif kind == "message":
            content = item.get("content", "")
            if not isinstance(content, str):
                if any(part.get("type") not in {"input_text", "output_text", "text"} for part in content):
                    raise ValueError("This Anthropic Messages adapter currently accepts text input only")
                content = [{"type": "text", "text": part["text"]} for part in content]
            row = {"role": item.get("role", "user"), "content": content}
            if row["role"] in {"system", "developer"}:
                raise ValueError("Pass Anthropic instructions through the system field")
        else:
            continue
        if isinstance(row["content"], str):
            row["content"] = [{"type": "text", "text": row["content"]}]
        if rows and rows[-1]["role"] == row["role"]:
            rows[-1]["content"].extend(row["content"])
        else:
            rows.append(row)
    return rows


class AnthropicRequestError(RuntimeError):
    """A refused request in Anthropic's own words. status_code and body are what model_capacity (wait and try again) and
    native_context_recovery (send less history) read from every provider's errors."""

    def __init__(self, response):
        self.status_code = response.status_code
        try:
            self.body = response.json()
        except ValueError:
            self.body = response.text[:2000]  # not an API's answer; the run says so when it is a web page
        error = self.body.get("error") if isinstance(self.body, dict) else None
        said = error.get("message") if isinstance(error, dict) else ""
        super().__init__(str(said or f"The provider answered HTTP {self.status_code} without a reason"))


class AnthropicProvider:
    def __init__(self, config):
        self.config = config
        self.ptc_status = {"mode": "pending", "reason": "The API capability has not been checked yet"}

    def get_model(self, model_name):
        from agents.models.interface import Model
        provider = self

        class AnthropicModel(Model):
            async def get_response(self, system_instructions, input, model_settings, tools, output_schema,
                                   handoffs, tracing, **kwargs):
                from agents.items import ModelResponse
                from agents.usage import Usage
                from agents.tool_context import ToolContext
                from openai.types.responses import ResponseOutputMessage, ResponseOutputText, ResponseFunctionToolCall
                import httpx
                from .opencode_go_key import web_page
                from .outgoing import httpx_options
                if handoffs or output_schema:
                    raise ValueError("Anthropic Messages does not support Neyvia handoffs/structured final outputs yet")
                config = provider.config
                model = model_name or config.model
                # Haiku and explicitly unsupported routes use the portable program tool.
                enabled = ("sonnet" in model or "opus" in model) and os.environ.get("NEYVIA_ANTHROPIC_NATIVE_PTC", "0") == "1"
                provider.ptc_status = {"mode": "native" if enabled else "portable",
                    "reason": "Documented code execution requested" if enabled else "This model or configuration uses Neyvia's local program tool"}
                body = {"model": model, "max_tokens": model_settings.max_tokens or 8192,
                        "system": system_instructions or "", "messages": messages(input), "tools": native_tools(tools, enabled)}
                # Plan 41 L1: a forced first call (the needs step) travels as Anthropic's tool_choice; the SDK resets it after a tool ran.
                choice = getattr(model_settings, "tool_choice", None)
                if isinstance(choice, str) and choice == "required":
                    body["tool_choice"] = {"type": "any"}
                elif isinstance(choice, str) and choice not in {"auto", "none"} and choice in {tool.name for tool in tools}:
                    body["tool_choice"] = {"type": "tool", "name": choice}
                endpoint =(config.base_url or "https://api.anthropic.com").rstrip("/")
                if not endpoint.endswith("/v1"):
                    endpoint += "/v1"
                key = os.environ.get(config.api_key_env or "ANTHROPIC_API_KEY", "")
                if not key:
                    raise RuntimeError("Anthropic Messages credential is unavailable")
                usage = {"input_tokens": 0, "output_tokens": 0}
                requests = 0
                programs = {}
                native_seen = tools_ran = False
                by_name = {tool.name: tool for tool in tools}
                async with httpx.AsyncClient(timeout=300, **httpx_options(endpoint)) as client:
                    while True:
                        response = await client.post(endpoint + "/messages", json=body,
                            headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
                        if response.status_code == 400 and enabled and requests == 0 and any(
                                field in response.text for field in ("allowed_callers", CODE_TYPE, "not supported", "not available")):
                            enabled = False
                            provider.ptc_status = {"mode": "portable", "reason": "The API rejected native program calling; the local program tool remains available"}
                            body["tools"] = native_tools(tools, False)
                            self.event("runtime.progress", "Native program calling is unavailable on this API; using Neyvia's local program tool.", {})
                            continue
                        if not response.is_success or web_page(response.text):
                            refused = AnthropicRequestError(response)
                            if tools_ran:
                                # Their results live only in this request: whoever sent it again would run them twice.
                                raise RuntimeError(f"Anthropic answered HTTP {refused.status_code} after tools of this step had run, "
                                                   "so the step was not repeated. Look at what they did, then continue.") from refused
                            raise refused
                        value = response.json()
                        requests += 1
                        body.pop("tool_choice", None)  # forced once; later rounds of this request choose freely
                        for field in usage:
                            usage[field] += value.get("usage", {}).get(field, 0)
                        results = []
                        native_seen = native_seen or any(block.get("type") == "server_tool_use" and block.get("name") == "code_execution"
                            or (block.get("caller") or {}).get("type") == CODE_TYPE for block in value.get("content", []))
                        for block in value.get("content", []):
                            if block["type"] == "server_tool_use" and block.get("name") == "code_execution":
                                programs[block["id"]] = {"code": block.get("input", {}).get("code", ""), "tools": [], "stdout": ""}
                                self.event("runtime.tool", "neyvia.program.run", {"eventType": "tool_called", "tool": "neyvia.program.run", "callId": block["id"], "toolStatus": "started", "input": json.dumps(block.get("input", {}))})
                            if block["type"] == "tool_use" and native_seen:
                                from_code = (block.get("caller") or {}).get("type") == CODE_TYPE
                                if not from_code:
                                    self.event("runtime.tool", block["name"], {"eventType": "tool_called", "tool": block["name"], "callId": block["id"], "toolStatus": "started", "input": json.dumps(block["input"])})
                                tool = by_name[block["name"]]
                                arguments = json.dumps(block["input"])
                                context = ToolContext(context=None, tool_name=tool.name,
                                    tool_call_id=block["id"], tool_arguments=arguments)
                                tools_ran = True
                                answer = await tool.on_invoke_tool(context, arguments)
                                if not isinstance(answer, str):
                                    answer = json.dumps(answer)
                                results.append({"type": "tool_result", "tool_use_id": block["id"], "content": answer})
                                try:
                                    decoded = json.loads(answer)
                                except ValueError:
                                    decoded = {}
                                if not isinstance(decoded, dict):
                                    decoded = {}
                                if from_code:
                                    program = programs.setdefault(block["caller"]["tool_id"], {"code": "", "tools": [], "stdout": ""})
                                    program["tools"].append({"tool": block["input"].get("tool_id", block["name"]), "status": decoded.get("status", "completed")})
                                    if decoded.get("status") in {"approval_required", "cl_goal_required", "action_id_required", "mutation_outside_contract"}:
                                        program["gate"] = decoded
                                else:
                                    self.event("runtime.tool", block["name"], {"eventType": "tool_output", "tool": block["name"], "callId": block["id"], "toolStatus": "failed" if decoded.get("ok") is False else "completed", "output": answer})
                            if block["type"] == "code_execution_tool_result":
                                program = programs.get(block["tool_use_id"], {"code": "", "tools": []})
                                content = block.get("content", {})
                                if isinstance(content, dict):
                                    program.update(stdout=content.get("stdout", "")[:65536], error=content.get("stderr", "")[:2000],
                                        ok=content.get("return_code", 1) == 0 and not content.get("error_code"), schema="neyvia.program-run.v1")
                                else:
                                    program.update(ok=False, error="Anthropic code execution failed")
                                if getattr(provider, "gateway", None) is not None:
                                    from .durability import atomic_write_json
                                    path = provider.gateway.work_root / ".agent_control" / "programs" / ("anthropic-" + uuid.uuid4().hex + ".json")
                                    program["runId"] = path.stem
                                    atomic_write_json(path, program)
                                    program["receiptPath"] = str(path)
                                self.event("runtime.tool", "neyvia.program.run", {"eventType": "tool_output", "tool": "neyvia.program.run", "callId": block["tool_use_id"], "toolStatus": "completed" if program["ok"] else "failed", "output": json.dumps(program)})
                        if results:
                            body = continuation(body, value, results)
                            continue
                        if value.get("stop_reason") == "pause_turn":
                            body = {**body, "container": (value.get("container") or {}).get("id") or body.get("container"),
                                    "messages": [*body["messages"], {"role": "assistant", "content": value["content"]}]}
                            continue
                        provider.neyvia_answer_cut = value.get("stop_reason") == "max_tokens"
                        output = []
                        for block in value.get("content", []):
                            if block["type"] == "text":
                                output.append(ResponseOutputMessage(id="msg_" + uuid.uuid4().hex, role="assistant", type="message", status="completed",
                                    content=[ResponseOutputText(type="output_text", text=block["text"], annotations=[])]))
                            elif block["type"] == "tool_use":
                                output.append(ResponseFunctionToolCall(type="function_call", call_id=block["id"], name=block["name"], arguments=json.dumps(block["input"])))
                        return ModelResponse(output=output, usage=Usage(requests=requests, input_tokens=usage["input_tokens"],
                            output_tokens=usage["output_tokens"], total_tokens=sum(usage.values())), response_id=None)

            @staticmethod
            def event(kind, message, data):
                if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
                    print("FLUXIO_EVENT:" + json.dumps({"kind": kind, "message": message, "data": data}), flush=True)

            async def stream_response(self, *args, **kwargs):
                from openai.types.responses import Response, ResponseCompletedEvent, ResponseUsage
                result = await self.get_response(*args, **kwargs)
                response = Response(id="resp_" + uuid.uuid4().hex, created_at=0, model=model_name or provider.config.model,
                    object="response", output=result.output, parallel_tool_calls=True, tool_choice="auto", tools=[], status="completed",
                    usage=ResponseUsage(input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
                        total_tokens=result.usage.total_tokens, input_tokens_details={"cached_tokens": 0}, output_tokens_details={"reasoning_tokens": 0}))
                yield ResponseCompletedEvent(type="response.completed", response=response, sequence_number=0)

        return AnthropicModel()


def protocol_contract():
    from types import SimpleNamespace
    gateway = SimpleNamespace(name="neyvia_native_call", description="Gateway", params_json_schema={"type": "object", "properties": {}})
    image = SimpleNamespace(name="neyvia_view_image", description="Image", params_json_schema={"type": "object", "properties": {}})
    declared = native_tools([gateway, image], True)
    assert declared[0]["allowed_callers"] == ["direct", CODE_TYPE]
    assert "allowed_callers" not in declared[1] and declared[-1] == {"type": CODE_TYPE, "name": "code_execution"}
    assert all("allowed_callers" not in row for row in native_tools([gateway], False))
    body = {"tools": [{"type": CODE_TYPE, "name": "code_execution"}], "messages": [{"role": "user", "content": "count"}]}
    block = {"type": "tool_use", "id": "call", "name": "read", "input": {}, "caller": {"type": CODE_TYPE, "tool_id": "program"}}
    result = continuation(body, {"content": [block], "container": {"id": "container"}},
                          [{"type": "tool_result", "tool_use_id": "call", "content": "data"}])
    assert result["tools"] == body["tools"] and result["container"] == "container"
    assert result["messages"][-2]["content"][0]["caller"] == block["caller"]
    assert all(row["type"] == "tool_result" and isinstance(row["content"], str) for row in result["messages"][-1]["content"])
    replay = messages([{"role": "user", "content": "read"},
        {"type": "function_call", "call_id": "call", "name": "neyvia_native_call", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call", "output": "data"}])
    assert replay[-1] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call", "content": "data"}]}
    return True
