"""Catalog CLI turns over ACP with a single host-bound, read-only MCP server.

The caller owns admission and the execution copy. This transport never imports
credentials or changes CLI configuration. Native filesystem/terminal requests
are unsupported, and permission decisions only approve the supplied Neyvia MCP.
"""
from __future__ import annotations

import re
import sys
import time
import uuid
from pathlib import Path

from .connected_sessions.broker import ConnectedError
from .connected_sessions.codex_rpc import RpcError
from .connected_sessions.model import TurnOptions
from .connected_sessions.opencode_acp import AcpTurn

NAMES = {"grok-build": "Grok Build", "prime-agent": "Prime Agent", "antigravity": "Antigravity"}  # what the person calls them
RUNTIMES = frozenset(NAMES)
_MCP_ENV = frozenset({"PYTHONPATH", "NEYVIA_AGENT_BINDING_FILE", "NEYVIA_AGENT_BINDING_REQUIRED",
    "NEYVIA_PROOF_ROOT", "NEYVIA_PROOF_CONVERSATION_ID", "NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL",
    "NEYVIA_CL_TASK_ID", "NEYVIA_TASK_TEXT", "NEYVIA_TASK_TEXT_FILE", "NEYVIA_CL_GOAL_ROOT",
    "NEYVIA_MEMORY_SCOPE", "NEYVIA_MEMORY_HOST_ROOT", "NEYVIA_TASK_MEMORY_ROOT", "NEYVIA_WARM_CONTEXT_FILE",
    "NEYVIA_CHANGE_RECORD"})


def _bound_server(servers, env):
    """Accept the shared bootstrap's exact read-only descriptor, not arbitrary MCPs."""
    if not isinstance(servers, list) or len(servers) != 1:
        raise ValueError("ACP requires exactly the host-generated Neyvia MCP server.")
    spec = servers[0]
    if not isinstance(spec, dict) or spec.get("name") != "neyvia":
        raise ValueError("Only the Neyvia MCP namespace may receive ACP permission.")
    if Path(spec.get("command") or "").resolve() != Path(sys.executable).resolve():
        raise ValueError("The ACP MCP command must use the host's Python interpreter.")
    args = spec.get("args") or []
    bootstraps = {str(Path(__file__).with_name(name))
                  for name in ("neyvia_mcp_bootstrap.py", "harness_mcp_stdio.py")}
    if (not isinstance(args, list) or len(args) != 9 or args[0] != "-B" or args[1] not in bootstraps
            or args[2] != "--root" or not isinstance(args[3], str)
            or args[4:7] != ["--permission-mode", "read-only", "--read-only"]
            or args[7] != "--session-id" or not isinstance(args[8], str) or not args[8]):
        raise ValueError("ACP requires the unchanged read-only Neyvia bootstrap arguments.")
    rows = spec.get("env")
    if (not isinstance(rows, list) or any(not isinstance(row, dict) or set(row) != {"name", "value"}
                                        for row in rows)):
        raise ValueError("ACP MCP environment must use named wire entries.")
    scoped = {row["name"]: row["value"] for row in rows}
    if len(scoped) != len(rows) or set(scoped) - _MCP_ENV:
        raise ValueError("Unexpected or repeated ACP MCP environment entries.")
    if (not env.get("NEYVIA_AGENT_BINDING_FILE") or env.get("NEYVIA_AGENT_BINDING_REQUIRED") != "1"
            or scoped["NEYVIA_AGENT_BINDING_FILE"] != env["NEYVIA_AGENT_BINDING_FILE"]
            or scoped["NEYVIA_AGENT_BINDING_REQUIRED"] != "1"
            or Path(scoped.get("PYTHONPATH") or "").resolve() != Path(__file__).resolve().parents[1]):
        raise ValueError("ACP MCP must retain this turn's host binding and source path.")
    return "neyvia"


# How these agents say that a saved session is no longer there, and that nobody is signed in.
_GONE = re.compile(r"\bsession\b[^.]{0,80}\b(?:not found|unknown|does not exist|no longer|expired)\b|\b(?:unknown|no such|invalid) session\b", re.I)
_SIGNED_OUT = re.compile(r"\bauthentication required\b|\bnot (?:logged|signed) in\b|\bunauthenticated\b|\blogin required\b", re.I)


def _in_words(error, label):
    """What the person can do about it, for the failures these agents name in their own terms."""
    if isinstance(error, RpcError) and (_SIGNED_OUT.search(error.raw_message) or error.rpc_code == -32000 and "auth" in error.raw_message.lower()):
        return ConnectedError("auth_failed", f"{label} is not signed in on this computer. Sign in from Settings, Connections, "
                              "then send your message again.", 409)
    return error


def _qualified(name, namespace):
    return isinstance(name, str) and any(name.startswith(prefix) and len(name) > len(prefix)
                                        for prefix in (namespace + "__", "mcp__" + namespace + "__"))


def _permission(namespace, call, choices, params):
    """Do not trust display titles without structured MCP identity."""
    raw = call.get("rawInput") or {}
    if ("allow_once" not in choices or not isinstance(raw, dict)
            or call.get("kind") in {"execute", "edit", "delete", "move"}
            or any(field in raw for field in ("command", "shell", "script"))):
        return None
    # Grok publishes its qualified tool and server prefix on the MCP scope option.
    for option in params.get("options") or []:
        meta = option.get("_meta") or {}
        if (isinstance(meta, dict) and meta.get("server_prefix") in {namespace, namespace + "__"}
                and _qualified(meta.get("tool_name"), namespace)):
            return "allow_once"
    # Other ACP agents identify the MCP invocation on the tool call itself.
    if raw.get("variant") in {"MCPTool", "UseTool"}:
        name = raw.get("tool_name") or raw.get("toolName") or call.get("title")
        if _qualified(name, namespace):
            return "allow_once"
    meta = call.get("_meta") or {}
    if isinstance(meta, dict) and meta.get("serverName") == namespace and _qualified(meta.get("toolName"), namespace):
        return "allow_once"
    # Antigravity names the MCP call in a structured field apart from its title: "mcp_<server>_<tool>" (11 Dec,
    # agy 1.5.16). Without this, every call to Neyvia's own read-only tools was declined and the turn could end
    # with no reply. The bound server is the only one mounted (_bound_server); the title alone is never trusted.
    name, echoed = call.get("name"), (params.get("toolCall") or {}).get("name")
    if (isinstance(name, str) and name == echoed and call.get("kind") in {None, "other", "read", "fetch", "search"}
            and re.fullmatch(r"mcp_" + re.escape(namespace) + r"_[a-z][a-z0-9_]{0,80}", name)):
        return "allow_once"
    return None


def select_options(rows):
    """Yield the selectable entries of a flat or grouped ACP option."""
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("value"), str):
            yield row
        yield from select_options(row.get("options"))


def model_config_option(configs):
    return next((row for row in configs or [] if isinstance(row, dict)
                 and (row.get("category") == "model" or row.get("id") == "model")), None)


def _configure(turn, setup):
    configs = [row for row in setup.get("configOptions") or [] if isinstance(row, dict)]
    requested = turn.options.model
    model_config = model_config_option(configs)
    if requested:
        if model_config and any(row["value"] == requested for row in select_options(model_config.get("options"))):
            if model_config.get("currentValue") != requested:
                turn.rpc.request("session/set_config_option", {"sessionId": turn.sid,
                    "configId": model_config["id"], "value": requested})
        else:
            # Antigravity groups Flash under one config value, but advertises its exact
            # thinking variants as separate IDs accepted by session/set_model.
            models = setup.get("models") or {}
            ids = {row.get("modelId") or row.get("id") for row in models.get("availableModels") or []
                   if isinstance(row, dict)}
            if requested not in ids:
                raise ConnectedError("invalid_option", f"{turn.label} does not advertise model {requested}", 400)
            if models.get("currentModelId") != requested:
                turn.rpc.request("session/set_model", {"sessionId": turn.sid, "modelId": requested})
    # Never guess an agent's mode ID. The permission gate remains fail-closed
    # when the agent advertises no separate planning/read-only mode.
    safe = ("read-only", "plan", "ask")
    mode_config = next((row for row in configs if row.get("category") == "mode" or row.get("id") == "mode"), None)
    if mode_config is not None:
        available = {row["value"] for row in select_options(mode_config.get("options"))}
        selected = next((value for value in safe if value in available), None)
        if selected is not None and mode_config.get("currentValue") != selected:
            turn.rpc.request("session/set_config_option", {"sessionId": turn.sid,
                "configId": mode_config["id"], "value": selected})
    else:
        modes = setup.get("modes") or {}
        available = {row.get("id") for row in modes.get("availableModes") or []}
        selected = next((value for value in safe if value in available), None)
        if selected is not None and modes.get("currentModeId") != selected:
            turn.rpc.request("session/set_mode", {"sessionId": turn.sid, "modeId": selected})
    if getattr(turn, "source_app", None) == "grok-build":
        _wait_mcp(turn)


def _wait_mcp(turn):
    """Await the actual session catalog, not merely completion of session/new.

    Grok's MCP handshakes run asynchronously. Its private extension appears as
    ``x.ai/mcp/list`` in Rust ExtRequest; ACP prefixes it with ``_`` on JSON-RPC.
    Polling with cache=true inspects state without retrying OAuth enrollment.
    Only names and state are emitted; the catalog also contains private config.
    """
    deadline = time.monotonic() + 120.0
    previous, detail = None, "Neyvia MCP catalog has not resolved"
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConnectedError("mcp_startup_timeout", "Grok Neyvia MCP startup timed out: " + detail, 409)
        result = turn.rpc.request("_x.ai/mcp/list", {"sessionId": turn.sid, "cache": True},
                                  timeout=min(10.0, remaining))
        # Some Grok versions wrap the already unwrapped ACP response once more.
        if isinstance(result, dict) and isinstance(result.get("result"), (dict, list)):
            result = result["result"]
        rows = result if isinstance(result, list) else result.get("servers", []) if isinstance(result, dict) else []
        resolved = result.get("sessionMcpResolved") is True if isinstance(result, dict) else False
        server = next((row for row in rows if isinstance(row, dict) and row.get("name") == "neyvia"), None)
        session = (server.get("session") or {}) if server else {}
        status = session.get("status") or "missing"
        enabled = session.get("enabled") is True
        tools = sorted({row["name"] for row in session.get("tools") or []
                        if isinstance(row, dict) and isinstance(row.get("name"), str) and row.get("enabled", True) is True})
        state = (status, enabled, resolved, tuple(tools))
        if state != previous:
            turn.emit({"type": "mcp.state", "sessionId": turn.sid,
                       "data": {"server": "neyvia", "mcpStatus": status, "enabled": enabled,
                                "resolved": resolved, "enabledTools": tools}})
            previous = state
        detail = f"server=neyvia status={status} enabled={enabled} resolved={resolved}; enabled tools={','.join(tools) or 'none'}"
        if status == "ready" and enabled and any(name in tools for name in ("neyvia_cl", "neyvia__neyvia_cl")):
            return
        if (resolved or status in {"setuprequired", "needsauth"}) and status != "initializing":
            raise ConnectedError("mcp_unavailable", "Grok Neyvia MCP is not usable: " + detail, 409)
        if status == "ready":
            raise ConnectedError("mcp_tool_unavailable", "Grok Neyvia MCP did not register its CL tool: " + detail, 409)
        if turn.cancelled.is_set():
            raise ConnectedError("cancelled", "Grok MCP startup cancelled", 409)
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))


def run(runtime, command, cwd, prompt, model, child_env, mcp_servers, emit_event, *,
        session_id="", resume_session=False):
    """Return (code, assistant_text, session_id, raw_tail) for one native ACP turn.

    ``command`` is the installed CLI prefix, not an ACP command already built.
    The caller retains the execution-copy/MCP mount until this function returns.
    Setup is bounded; healthy inference has no arbitrary wall-clock timeout.
    """
    if runtime not in RUNTIMES:
        raise ValueError("No catalog ACP adapter for " + str(runtime))
    namespace = _bound_server(mcp_servers, child_env)
    from .external_cli_bridge import _popen_args

    argv = [command] if isinstance(command, str) else list(command)
    if runtime == "grok-build":
        # The caller quarantines project integrations in an execution copy.
        # Grok otherwise excludes session/new's stdio MCP servers as untrusted.
        argv += ["--trust", "--no-auto-update", "agent", "--no-leader", *(["--model", model] if model else []), "stdio"]
    elif runtime == "antigravity":
        from .antigravity_acp import agent_command, only_reads
        argv = agent_command(child_env.get("NEYVIA_UI_STATE_ROOT") or cwd, argv)
        try:
            argv = only_reads(argv, child_env)
        except RuntimeError as why:  # already said in words for the person
            emit_event(kind="runtime.error", message=str(why), status="failed", data={"runtime": runtime, "source": "acp"})
            return 1, "", "", [str(why)]
    else:
        argv += ["--mode", "acp", "--cwd", str(cwd)]
    argv = _popen_args(argv)
    tail, text_by_item = [], {}
    turn = None

    def event(kind, message, status="running", **data):
        emit_event(kind=kind, message=message, status=status, data={"runtime": runtime,
            "source": "acp", "sessionId": turn.sid if turn else None,
            "processId": turn.rpc.pid if turn else None, **data})

    def observe(row):
        kind, item = row.get("type"), row.get("item") or {}
        if kind == "session.updated":
            event("runtime.session", "ACP session created")
        elif kind == "mcp.state":
            event("runtime.mcp_state", "Neyvia MCP " + str((row.get("data") or {}).get("mcpStatus")), **row["data"])
        elif kind == "item.delta":
            identity, delta = row["itemId"], row.get("textDelta") or ""
            text_by_item[identity] = text_by_item.get(identity, "") + delta
            event("runtime.answer_delta", delta)
        elif kind in {"item.added", "item.updated"}:
            data = item.get("data") or {}
            if item.get("kind") == "assistant":
                text = data.get("text") or ""
                old = text_by_item.get(item["id"], "")
                text_by_item[item["id"]] = text
                if text.startswith(old) and text[len(old):]:
                    event("runtime.answer_delta", text[len(old):])
            elif item.get("kind") == "tool":
                tool_data = {key: value for key, value in data.items() if key != "status"}
                if not tool_data.get("output") and tool_data.get("result"):
                    tool_data["output"] = tool_data["result"]
                event("runtime.tool", data.get("title") or data.get("name") or "ACP tool",
                      status={"ok": "completed", "error": "failed"}.get(data.get("status"), "running"),
                      **{**tool_data, "tool": data.get("name"), "callId": item["id"], "toolStatus": data.get("status")})
            elif item.get("kind") == "notice":
                event("runtime.progress", data.get("text") or "", eventType="agent.notice", level=data.get("level"))
            elif item.get("kind") == "reasoning":
                event("runtime.reasoning", data.get("summary") or data.get("notice") or "Reasoning not exposed", **data)

    def permission(call, choices, params):
        decision = _permission(namespace, call, choices, params)
        if runtime == "antigravity" and decision is None and "reject_once" in choices:
            # Cancelling a permission request ends Google's whole turn. Decline the
            # individual tool so it can still answer with its remaining capabilities.
            decision = "reject_once"
        summary = {"allow_once": "Bound Neyvia MCP approved once", "reject_once": "Tool request declined"}
        event("runtime.permission", summary.get(decision, "ACP permission cancelled"),
              decision=decision or "cancelled", tool=call.get("title"))
        return decision

    turn = AcpTurn(argv[0], str(cwd), TurnOptions(model=model or None, permission_mode="read-only"),
                   "harness-acp-" + uuid.uuid4().hex, observe, mcp_servers=mcp_servers,
                   command_argv=argv, process_environment=child_env, agent_label=NAMES[runtime],
                   source_app=runtime, configure=_configure, permission_policy=permission, setup_timeout=120.0)
    code = 0
    try:
        native_session = None
        if resume_session and session_id:
            turn.rpc.ensure_started()
            capabilities = turn.rpc.server_info.get("agentCapabilities") or {}
            if capabilities.get("loadSession") is True or "resume" in (capabilities.get("sessionCapabilities") or {}):
                native_session = session_id
                event("runtime.continuity", "Loading the prior native ACP session", continuity="native-resume")
            else:
                event("runtime.continuity", "ACP agent cannot load sessions; starting a new native turn with supplied Neyvia history",
                      continuity="reconstructed", previousSessionId=session_id)
        try:
            turn.run(native_session, prompt)
        except RpcError as exc:
            # Only while the session is opened: once the message is out, sending it again could do the work twice.
            if not native_session or exc.method == "session/prompt" or not (exc.rpc_code == -32002 or _GONE.search(exc.raw_message)):
                raise
            event("runtime.continuity", NAMES[runtime] + " no longer has this session; starting a new one with this chat's saved history",
                  continuity="reconstructed", previousSessionId=session_id)
            turn.run(None, prompt)
    except Exception as exc:
        exc = _in_words(exc, NAMES[runtime])
        code = 1
        tail.append(f"{type(exc).__name__}: {exc}")
        event("runtime.error", str(exc), status="failed", errorCode=getattr(exc, "code", None))
    finally:
        stderr = turn.rpc.last_stderr()
        if stderr:
            tail.extend(stderr[-6:])
            from .chat_stream import safe_tool_display
            diagnostic = "\n".join(line for line in stderr
                                   if any(word in line.lower() for word in ("mcp", "neyvia", "error", "failed")))
            if diagnostic:
                event("runtime.diagnostic", safe_tool_display(diagnostic), status="recorded")
        process_id = turn.rpc.pid
        turn.rpc.close()
        event("runtime.lifecycle", "ACP process closed", status="completed", processId=process_id)
    assistant = "\n".join(item["data"].get("text", "") for item in turn.items.values()
                          if item["kind"] == "assistant").strip()
    return code, assistant, turn.sid or "", tail[-8:]


def self_check(scratch=None):
    """Protocol-only assertions; no process, credentials, model, or host grant."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from .connected_sessions import opencode_acp

    calls = []
    rpc = SimpleNamespace(request=lambda method, params: calls.append((method, params)))
    turn = SimpleNamespace(options=TurnOptions(model="advertised-model"), label="fixture", sid="fixture", rpc=rpc)
    _configure(turn, {"configOptions": [{"id": "chosen-model", "category": "model", "currentValue": "old",
        "options": [{"group": "models", "options": [{"value": "advertised-model"}]}]},
        {"id": "chosen-mode", "category": "mode", "currentValue": "build", "options": [{"value": "plan"}]}]})
    assert calls[0][1] == {"sessionId": "fixture", "configId": "chosen-model", "value": "advertised-model"}
    assert calls[1][1]["value"] == "plan"
    calls.clear()
    _configure(turn, {"models": {"availableModels": [{"modelId": "advertised-model"}]},
                      "modes": {"availableModes": [{"id": "ask"}]}})
    assert [row[0] for row in calls] == ["session/set_model", "session/set_mode"]
    try:
        _configure(turn, {"models": {"availableModels": [{"modelId": "unrelated"}]}})
    except ConnectedError:
        pass
    else:
        raise AssertionError("Unadvertised model accepted")
    options = {"allow_once": "once", "allow_always": "forever"}
    call = {"title": "neyvia__neyvia_cl", "rawInput": {"variant": "MCPTool", "tool_input": {}}}
    assert _permission("neyvia", call, options, {}) == "allow_once"
    for denied in ({**call, "kind": "execute"}, {**call, "title": "neyviaevil__tool"},
                   {"title": call["title"], "rawInput": {}},
                   {**call, "rawInput": {"command": "write"}}, {**call, "title": "other__tool"}):
        assert _permission("neyvia", denied, options, {}) is None
    assert _permission("neyvia", call, {"allow_always": "forever"}, {}) is None
    # Antigravity: the structured name, echoed in the request, is the identity; a title alone or another server is not.
    agy = {"title": "Run mcp_neyvia_pack_context", "name": "mcp_neyvia_pack_context", "kind": "other",
           "rawInput": {"query": "Sunday lunch", "toolSummary": "Read Neyvia context"}}
    agy_choices = {"allow_once": "allow", "reject_once": "deny"}
    assert _permission("neyvia", agy, agy_choices, {"toolCall": dict(agy)}) == "allow_once"
    for denied in ({**agy, "name": "mcp_other_pack_context"}, {**agy, "kind": "execute"}, {k: v for k, v in agy.items() if k != "name"},
                   {**agy, "rawInput": {"command": "del"}}, {**agy, "name": "mcp_neyvia_"}):
        assert _permission("neyvia", denied, agy_choices, {"toolCall": dict(denied)}) is None, denied
    assert _permission("neyvia", agy, agy_choices, {"toolCall": {**agy, "name": "mcp_neyvia_other"}}) is None
    env = {"NEYVIA_AGENT_BINDING_FILE": "fixture-only", "NEYVIA_AGENT_BINDING_REQUIRED": "1"}
    spec = {"name": "neyvia", "command": sys.executable,
        "args": ["-B", str(Path(__file__).with_name("neyvia_mcp_bootstrap.py")), "--root", str(Path.cwd()),
                 "--permission-mode", "read-only", "--read-only", "--session-id", "fixture-only"],
        "env": [{"name": key, "value": value} for key, value in
                {**env, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}.items()]}
    assert _bound_server([spec], env) == "neyvia"
    try:
        _bound_server([{**spec, "args": spec["args"] + ["--native-mutation-tool", "anything"]}], env)
    except ValueError:
        pass
    else:
        raise AssertionError("Mutation arguments accepted")
    # Use the production descriptor builder; the fixture is a path only, no
    # bearer is created or opened and no model/transport process is launched.
    from .harness_mcp import acp_server
    actual = acp_server(Path(scratch or Path.cwd()), env, "fixture-only")
    assert _bound_server([actual], env) == "neyvia"
    instances = []

    class Protocol:
        def __init__(self, command, **kwargs):
            self.kwargs, self.command = kwargs, command
            self.pid, self.alive = 0, True
            self.server_info = {"agentCapabilities": {"loadSession": True}}
            self.responses, self.methods = [], []
            instances.append(self)

        def ensure_started(self):
            pass

        def request(self, method, params, timeout=30):
            self.methods.append((method, params))
            if method in {"session/new", "session/load"}:
                assert params["mcpServers"] == [actual]
                return {"sessionId": "fixture-native", "models": {
                    "currentModelId": "advertised-model", "availableModels": [{"modelId": "advertised-model"}]}}
            if method == "_x.ai/mcp/list":
                assert params == {"sessionId": "fixture-native", "cache": True}
                return {"result": {"servers": [{"name": "neyvia", "session": {"enabled": True,
                    "status": "ready", "tools": [{"name": "neyvia__neyvia_cl", "enabled": True}]}}]}}
            if method == "session/prompt":
                self.kwargs["on_server_request"](1, 7, "session/request_permission", {
                    "toolCall": call, "options": [{"kind": "allow_once", "optionId": "once"}]})
                for update in ({"sessionUpdate": "tool_call", "toolCallId": "tool-1", "title": call["title"],
                                "kind": "other", "rawInput": call["rawInput"], "status": "pending"},
                               {"sessionUpdate": "tool_call_update", "toolCallId": "tool-1", "status": "completed",
                                "content": [{"type": "content", "content": {"type": "text", "text": "manual receipt"}}]},
                               {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "fixture "}},
                               {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "answer"}}):
                    self.kwargs["on_notification"](1, "session/update", {"update": update})
                return {"stopReason": "end_turn"}
            return {}

        def respond(self, generation, identity, result):
            self.responses.append(result)

        def reject(self, *args):
            raise AssertionError("Unexpected client operation")

        def last_stderr(self):
            return []

        def close(self):
            self.alive = False

    events = []
    with patch.object(opencode_acp, "AppServerConnection", Protocol):
        result = run("grok-build", "fixture-native-cli", Path.cwd(), "fixture prompt", "advertised-model",
                     env, [actual], lambda **event: events.append(event))
        assert result == (0, "fixture answer", "fixture-native", [])
        assert instances[-1].responses == [{"outcome": {"outcome": "selected", "optionId": "once"}}]
        assert instances[-1].command() == ["fixture-native-cli", "--trust", "--no-auto-update", "agent", "--no-leader", "--model", "advertised-model", "stdio"]
        assert not instances[-1].alive and any(row["kind"] == "runtime.tool" and row["status"] == "completed" for row in events)
        assert "".join(row["message"] for row in events if row["kind"] == "runtime.answer_delta") == "fixture answer"
        result = run("prime-agent", "fixture-native-cli", Path.cwd(), "fixture prompt", "advertised-model",
                     env, [actual], lambda **event: None, session_id="fixture-native", resume_session=True)
        assert result[:3] == (0, "fixture answer", "fixture-native")
        assert instances[-1].methods[0][0] == "session/load"
        # Default OpenCode constructor retains its command and configuration
        # branch, and continues declining read-only permission requests.
        default = AcpTurn("fixture-opencode", str(Path.cwd()), TurnOptions(permission_mode="read-only"),
                          "fixture-opencode", lambda event: None)
        assert default.rpc.command() == ["fixture-opencode", "acp", "--cwd", str(Path.cwd())]
        assert default.configure is None and default.permission_policy is None
        default.request(1, 8, "session/request_permission", {"toolCall": call,
                        "options": [{"kind": "allow_once", "optionId": "once"}]})
        assert default.rpc.responses[-1] == {"outcome": {"outcome": "cancelled"}}
    import threading
    states = []
    snapshots = iter([{"servers": [{"name": "neyvia", "session": {"enabled": True, "status": "initializing"}}]},
                      {"servers": [{"name": "neyvia", "session": {"enabled": True, "status": "ready",
                        "tools": [{"name": "neyvia__neyvia_cl"}]}}], "sessionMcpResolved": True}])
    wait_turn = SimpleNamespace(sid="fixture-native", emit=states.append, cancelled=threading.Event(),
        rpc=SimpleNamespace(request=lambda *args, **kwargs: next(snapshots)))
    with patch.object(time, "sleep", lambda seconds: None):
        _wait_mcp(wait_turn)
    assert [row["data"]["mcpStatus"] for row in states] == ["initializing", "ready"]
    assert set(states[-1]["data"]) == {"server", "mcpStatus", "enabled", "resolved", "enabledTools"}
    for snapshot in ({"servers": [], "sessionMcpResolved": True},
                     {"servers": [{"name": "neyvia", "session": {"enabled": True, "status": "unavailable"}}], "sessionMcpResolved": True},
                     {"servers": [{"name": "neyvia", "session": {"enabled": True, "status": "ready", "tools": [
                         {"name": "neyvia__neyvia_cl", "enabled": False}]}}]}):
        wait_turn.rpc = SimpleNamespace(request=lambda *args, **kwargs: snapshot)
        try:
            _wait_mcp(wait_turn)
        except ConnectedError as exc:
            assert exc.code in {"mcp_unavailable", "mcp_tool_unavailable"}
        else:
            raise AssertionError("An unavailable or disabled Neyvia CL tool accepted")
    return {"ok": True, "modelSelection": "advertised values only; configOptions and legacy models",
            "permission": "bound namespace allow_once only; shell, foreign namespace and allow_always denied",
            "descriptor": "production helper output accepted; extra mutation flags rejected",
            "protocol": "mock RPC only: native continuation, tool and assistant events, process cleanup; OpenCode defaults preserved",
            "mcpReadiness": "initializing-to-ready fixture; failed/absent server and disabled CL rejected; exact _x.ai/mcp/list cache:true",
            "liveAuthorityOrModelProven": False}
