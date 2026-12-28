"""Compact stdio MCP transport for model-facing N-E-Y-V-I-A tools."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from contextvars import ContextVar
from functools import partial
from pathlib import Path
from typing import Any, TextIO

from .mcp_protocol import text_tool_result
from .subprocess_utils import install_hidden_subprocess_default

_compact_result = partial(text_tool_result, compact_receipt=True)


COMPACT_TOOL_NAMES = frozenset(
    {
        "neyvia.access.context",
        "neyvia.tools.search",
        "neyvia.tools.describe",
        "neyvia.workspace.browser",
        "neyvia.workspace.intent",
        "neyvia.workspace.prove",
        "neyvia.situation",
        "model.tools.compile",
        "model.tools.run",
    }
)

# Requests with a route of their own below. Every other native tool called by its name goes through the gateway.
OWN_ROUTES = frozenset({"neyvia.cl", "neyvia.cl.describe", "neyvia.native.call", "neyvia.terminal.exec", "neyvia.tools.search",
                        "neyvia.tools.describe", "neyvia.tools.invoke", "neyvia.ask_user", "neyvia.actions.inspect",
                        "neyvia.operations.inspect"})

_IN_CALL = ContextVar("neyvia_mcp_in_call", default=False)  # set while the model's own tools/call runs

WAITING_MESSAGE = "User input required. End this turn and wait for an answer."
UNDELIVERABLE_MESSAGE = ("Neyvia cannot show this question to the person: these Neyvia tools were started without their question "
                         "inbox, so no chat card, sidebar, bell or phone would show it. Nothing is waiting on an answer. "
                         "Put the question in your reply and end your turn, or carry on without it.")

# Codex chats in Full access (neyvia_agent.codex_neyvia_shell): terminal.exec is listed as the chat's command tool, so
# plain reads, listings and searches go through the fast tool layer instead of a new PowerShell per call.
COMMAND_TOOL = {
    "name": "neyvia.terminal.exec",
    "description": ("Run one command in the workspace (PowerShell unless shell says otherwise). Reads, listings and "
                    "searches are answered in about 0.1 s; everything else runs in a real shell. Returns the exit code "
                    "and output."),
    "inputSchema": {"type": "object", "properties": {
        "command": {"type": "string", "minLength": 1},
        "cwd": {"type": "string", "description": "Folder to run in; defaults to the workspace."},
        "timeoutMs": {"type": "integer", "minimum": 1, "maximum": 120000, "description": "Defaults to 30000."},
        "shell": {"type": "string", "enum": ["auto", "powershell", "python", "bash", "cmd"]},
        "maxOutputChars": {"type": "integer", "minimum": 128, "maximum": 50000}},
        "required": ["command"], "additionalProperties": False},
    "annotations": {"readOnlyHint": False},
}


def command_tool_result(value: dict[str, Any]) -> dict[str, Any]:
    """terminal.exec's answer in the shape a shell tool gives (exit code, time, output), not the gateway envelope with
    its receipt paths. The receipt stays on disk; structuredContent keeps the facts the chat and tool_stats read."""
    run = value.get("toolResult") if isinstance(value.get("toolResult"), dict) else None
    if run is None:
        reason = str(value.get("error") or value.get("message") or value.get("status") or "unknown error")
        return {"content": [{"type": "text", "text": "Neyvia did not run the command: " + reason}],
                "structuredContent": {"ok": False, "status": str(value.get("status") or "failed"), "error": reason},
                "isError": True}
    stdout, stderr = str(run.get("stdout") or ""), str(run.get("stderr") or "")
    seconds = (run.get("durationMs") or value.get("duration_ms") or 0) / 1000
    lines = [f"Exit code: {run.get('exitCode')}", f"Wall time: {seconds:.1f} seconds"]
    if run.get("timedOut") or run.get("captureIncomplete"):
        lines.append("Error: " + str(run.get("error") or "the command did not finish"))
    if run.get("noMatch"):
        lines.append(f"Note: nothing matched (the search exited with code {run.get('originalExitCode')}).")
    for row in run.get("repairs") or []:
        if row.get("cause") != "search-no-match":
            lines.append(f"Note: ran `{row.get('now')}` instead ({row.get('change')})" if row.get("worked", True)
                         else f"Note: also tried `{row.get('now')}` ({row.get('change')}); it failed too.")
    if run.get("truncated"):
        lines.append("Note: output was cut; pass maxOutputChars (up to 50000) or narrow the command.")
    lines.append("Output:")
    gap = "\n" if stdout and stderr and not stdout.endswith("\n") else ""
    text = "\n".join(lines) + "\n" + stdout + gap + stderr
    facts = {key: run[key] for key in ("ok", "status", "exitCode", "durationMs", "servedBy", "shell", "cwd", "timedOut",
                                       "truncated", "noMatch", "originalExitCode", "repairedCommand") if key in run}
    if run.get("repairs"):
        facts["repairs"] = [row.get("cause") for row in run["repairs"]]
    facts.setdefault("servedBy", "shell")
    return {"content": [{"type": "text", "text": text}], "structuredContent": facts, "isError": not run.get("ok")}



class CompactNeyviaMCPServer:
    """Keep the subscription-agent hot path limited to progressive gateways."""

    def __init__(self, root: str | Path, *, read_only: bool = False, session_id: str = "", native_mutation_tools: list[str] | None = None, situation_interface: bool = False, permission_mode: str = "") -> None:
        from .native_access import FULL_ACCESS_DENIED, mutation_tools_for_mode
        self.root = Path(root)
        # NEYVIA_QUESTION_ROOT is the store the service shows Paul (chat card, sidebar, bell, phone); a connected
        # chat's gateway sets it. Neyvia's own agent keeps its questions with its goal root.
        # Proof bindings are refreshed per turn for warm connections; prefer
        # that host over an environment value inherited by an older process.
        host_root = os.environ.get("NEYVIA_PROOF_ROOT") if os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") else ""
        self.question_root = Path(host_root or os.environ.get("NEYVIA_QUESTION_ROOT") or os.environ.get("NEYVIA_CL_GOAL_ROOT") or self.root)
        self.session_id = session_id
        self.read_only = bool(read_only)
        self.situation_interface = situation_interface
        self.explicit_permission_mode = bool(permission_mode)
        self.limited_tools = native_mutation_tools is not None
        self.permission_mode = "read-only" if read_only else permission_mode or (
            "read-only" if read_only
            else "full-access" if native_mutation_tools and "terminal.exec" in native_mutation_tools
            else "workspace"
        )
        mode_grants = set(mutation_tools_for_mode(self.permission_mode))
        if self.permission_mode == "full-access":
            from .native_tools import NativeToolRegistry
            # The registry does not list all of them: workspace.browser is a grant for the full catalogue's page tools.
            mode_grants = (mode_grants | set(NativeToolRegistry(self.root)._specs)) - FULL_ACCESS_DENIED
        if self.permission_mode == "read-only":
            self.native_mutation_tools = set()
        elif native_mutation_tools is not None:
            # An explicit per-run grant is the same allowlist used by the SDK.
            # The gateway still enforces mode-specific rules such as Full access
            # for terminal commands; Read-only above always overrides the list.
            self.native_mutation_tools = set(native_mutation_tools) & mode_grants
        elif self.explicit_permission_mode:
            self.native_mutation_tools = mode_grants
        else:
            self.native_mutation_tools = set()
        self.read_only = self.permission_mode == "read-only"
        # CL calls use the native gateway directly. Build the broad MCP
        # catalog only when a catalog/legacy tool actually needs it.
        self._server = None
        self.proof_conversation_id = os.environ.get("NEYVIA_PROOF_CONVERSATION_ID", "")
        proof_root = os.environ.get("NEYVIA_PROOF_ROOT", "")
        self._proof_conversations = None
        if self.proof_conversation_id and proof_root:
            from .neyvia_conversations import NeyviaConversationStore
            from .crashproof import CrashProofStore
            # Validating the conversation must not construct the full catalog.
            self._proof_conversations = NeyviaConversationStore(proof_root, database_path=CrashProofStore(proof_root).database_path)
            self._proof_conversations.get_conversation(self.proof_conversation_id)
        self._native = None
        self._newest = None  # see _for_newest_message
        self._learning_binding: dict[str, Any] | None = None

    @property
    def server(self):
        if self._server is None:
            from .neyvia_mcp import NeyviaMCPServer
            self._server = NeyviaMCPServer(self.root)
            self._server.only_reads = self.read_only
            if self._proof_conversations is not None:
                self._server.conversations = self._proof_conversations
        return self._server

    @server.setter
    def server(self, value):
        self._server = value

    def _gateway(self):
        if self._native is None:
            from .neyvia_gateway import NeyviaToolGateway
            self._native = NeyviaToolGateway(self.root, allow_mutations=not self.read_only,
                action_scope=self.proof_conversation_id or self.session_id,
                action_root=Path(os.environ["NEYVIA_PROOF_ROOT"]) if self.proof_conversation_id and os.environ.get("NEYVIA_PROOF_ROOT") else self.root,
                allowed_mutation_tools=self.native_mutation_tools,
                permission_mode=self.permission_mode)
            self._native.only_reads = self.read_only
            # Connected Codex chats execute in their project, while recorded
            # runs and judgement ledgers belong to the launcher state root.
            self._native.judge_root = self.question_root
            if os.environ.get("NEYVIA_QUESTION_ROOT"):
                self._native.permission_root = self.question_root  # the limits the person allowed, and where they are asked for
            self._native.cl_task_id = os.environ.get("NEYVIA_CL_TASK_ID", "")
            from .neyvia_memory_tools import launcher_context
            self._native.memory_context = launcher_context(Path(os.environ.get('NEYVIA_PROOF_ROOT') or self.root), project=self.root)
            task_file = os.environ.get("NEYVIA_TASK_TEXT_FILE")
            self._native.cl_task_text = (Path(task_file).read_text(encoding="utf-8") if task_file and Path(task_file).is_file()
                                         else os.environ.get("NEYVIA_TASK_TEXT"))
            self._native.task_goal_root = Path(os.environ.get("NEYVIA_CL_GOAL_ROOT") or self.root)
            if os.environ.get("NEYVIA_WORKER_STATE_ROOT") and os.environ.get("NEYVIA_WORKER_TASK_ID"):
                from .neyvia_missions import bind_worker_gateway
                bind_worker_gateway(self._native, Path(os.environ["NEYVIA_WORKER_STATE_ROOT"]), os.environ["NEYVIA_WORKER_TASK_ID"])
        return self._native

    def _call_named(self, name: str, arguments: Any) -> dict[str, Any]:
        """One native tool through the gateway. One call is one intent, so a change that was allowed and only lacks an action
        id gets its own, as the doors do."""
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object")
        gateway = self._gateway()
        action_id = arguments.get("actionId", "")
        if not isinstance(action_id, str):
            raise ValueError("actionId must be a string")
        if "actionId" not in ((gateway.native._specs[name].input_schema or {}).get("properties") or {}):
            arguments = {key: value for key, value in arguments.items() if key != "actionId"}
        return gateway._door_call(name, arguments, action_id)

    def _serve(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """The full catalogue's own tools, told what only this run knows: whether it has Full access, and the gateway that
        any native tool named inside the call must pass."""
        from .progressive_tools import CALLER_APPROVES, NATIVE_CALL
        full = CALLER_APPROVES.set(self.permission_mode == "full-access" and "terminal.exec" in self.native_mutation_tools)
        native = NATIVE_CALL.set(lambda tool, arguments, action_id: self._gateway().call_native(tool, arguments, action_id=action_id))
        try:
            return self.server.handle(request)
        finally:
            NATIVE_CALL.reset(native)
            CALLER_APPROVES.reset(full)

    def _command_capability_summary(self) -> str:
        try:
            environment = self._gateway().call_native("runtime.environment", {})
            while isinstance(environment, dict) and isinstance(environment.get("result"), dict):
                environment = environment["result"]
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            environment = {}
        executables = environment.get("executables") if isinstance(environment, dict) else {}
        executables = executables if isinstance(executables, dict) else {}
        shells = executables.get("shells") if isinstance(executables.get("shells"), dict) else {}
        available = sorted(name for name, executable in shells.items() if executable)
        if executables.get("python") or (environment.get("python") if isinstance(environment, dict) else None):
            available.append("python")
        available_labels = [{"powershell": "PowerShell", "python": "Python", "bash": "Bash", "cmd": "Command Prompt"}.get(name, name) for name in available]
        workspace = str(environment.get("workspaceRoot") or self.root)
        permitted = "terminal.exec" in self.native_mutation_tools and not self.read_only
        return (
            f"Current Native mode: {self.permission_mode}. Selected workspace: {workspace}. "
            f"Detected command routes: {', '.join(available_labels) if available_labels else 'none detected (runtime.environment inspection failed or found none)'}. "
            f"Local command execution: {'permitted' if permitted else 'not permitted in this run'}; "
            "diagnostic availability does not grant execution permission. Inspect runtime.environment for command routes and the relevant tool/device inventory before claiming a command or device is absent; runtime.environment does not enumerate USB devices."
        )

    def _command_tool(self) -> bool:
        return (os.environ.get("NEYVIA_CODEX_SHELL") in {"prefer", "only"} and not self.read_only
                and "terminal.exec" in self.native_mutation_tools)

    def _native_discovery(self, tool: dict[str, Any]) -> dict[str, Any]:
        from .workspace_intelligence import COLLABORATION_NOTE_TOOLS
        managed_note = tool["name"] in COLLABORATION_NOTE_TOOLS and bool(self.session_id or self.proof_conversation_id)
        from .tool_doors import door_of
        # A door holds no grant of its own: the exact tool it calls is checked under its own name and gets its action id.
        mutation = tool.get("mutability_class") not in {"read", "none"} and not door_of(tool["name"])
        if self.read_only and tool.get("mutability_class") == "none":
            from .native_access import changes_when_read_only
            mutation = changes_when_read_only(tool["name"])
        observational_capture = self.read_only and tool["name"] == "preview.screenshot"
        return {**{key:value for key,value in tool.items() if key != "core"},
                "catalogCore": bool(tool.get("core")), "startupCore": False,
                "kind": "native", "callTarget": "neyvia.native.call",
                "callArguments": {"toolId": tool["name"]},
                "callInstructions": ("Pass the inputSchema fields in arguments; include a stable actionId for mutations. "
                    + ("terminal.exec requires Full access in the composer to bypass local approvals." if tool.get("name") in {"terminal.exec", "python.kernel", "neyvia.prove"} and self.permission_mode != "full-access" else "")),
                "actionIdRequired": mutation and not observational_capture,
                "allowedInRun": managed_note or observational_capture or not mutation or (not self.read_only and tool["name"] in self.native_mutation_tools),
                **({"capturePolicy": "Observational capture to a managed proof artifact; requested outputPath is ignored."} if observational_capture else {})}

    def _allowed(self, name: str, arguments: dict[str, Any]) -> bool:
        if name in {"neyvia.eyes.check", "neyvia.eyes.changed"}: return True
        if not self.read_only:
            return True
        if name in {"neyvia.tools.search", "neyvia.tools.describe", "model.tools.compile", "neyvia.pane.state", "neyvia.pane.observe"}:
            return True
        if name == "neyvia.situation":
            return arguments.get("verb") != "change"
        if name == "ui.see":  # its crop goes to Neyvia's own folder; a path named here would overwrite that file
            return isinstance(arguments, dict) and not arguments.get("path") and not arguments.get("output")
        if name == "neyvia.workspace.prove":
            nested = arguments.get("arguments") or {}
            return (str(arguments.get("operation") or "").lower() in {"inspect", "find", "frame", "inspect_frame", "screenshot", "annotate"}
                    and isinstance(nested, dict) and not nested.get("outputPath") and not nested.get("outputDir"))
        if name == "model.tools.run":
            calls = arguments.get("calls")
            return bool(isinstance(calls, list) and 0 < len(calls) <= 12 and all(
                isinstance(call, dict)
                and str(call.get("callTarget") or call.get("tool") or "") != "model.tools.run"
                and self._allowed(str(call.get("callTarget") or call.get("tool") or ""), call.get("arguments") or {})
                for call in calls
            ))
        tool = next((item for item in self.server.tools if item.get("name") == name), None)
        return bool(tool and (tool.get("annotations") or {}).get("readOnlyHint"))

    def _questions_reach_paul(self) -> bool:
        """Whether a question saved here is one the service shows Paul. A connected chat's gateway needs the service's
        question store (NEYVIA_QUESTION_ROOT): without it the question would sit in the chat's own folder, where no chat
        card, sidebar, bell or phone looks. That store shows only questions tied to a sidebar chat id, or to the first
        turn of a chat Neyvia starts in Codex (``codex-run:<run id>``), which the service matches to its chat."""
        from .connected_sessions.registry import FIRST_TURN_PREFIX, parse_session_id
        parsed = parse_session_id(self.session_id)
        connected = bool(parsed) or str(self.session_id or "").startswith(FIRST_TURN_PREFIX)
        conversation = os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or ""
        host_bound = bool(conversation and os.environ.get("NEYVIA_PROOF_ROOT")
                          and (self.session_id == conversation or (parsed and parsed[2] == conversation)))
        if host_bound:
            return True
        return connected if os.environ.get("NEYVIA_QUESTION_ROOT") else not connected

    def _waiting_on_question(self) -> bool:
        """This session's tools pause only for a question Paul can see; an unreadable store pauses nothing."""
        if not self.session_id or not self._questions_reach_paul():
            return False
        from .agent_questions import list_questions
        try:
            return bool(list_questions(self.question_root, self.session_id))
        except (OSError, ValueError):
            return False

    def _for_newest_message(self) -> CompactNeyviaMCPServer:
        """The server that answers this call. Codex keeps a chat's tool process between turns, so the process may have been
        started with another access than the person gave the chat's newest message; one with that access then answers. Less
        access counts at once. More access needs the turn's own credential, which only the app gives; the record alone never
        widens anything, nor does it add to a list of tools this process was limited to."""
        state = os.environ.get("NEYVIA_BOARD_STATE_ROOT")
        if not state or not self.session_id:
            return self
        from .agent_call_binding import current_credential
        from .connected_binding import MODES, normalize_mode
        from .cua_policy import newest_mode
        try:
            admitted = current_credential() is not None and self.explicit_permission_mode and not self.limited_tools
        except ValueError:
            return self  # the call itself says what is wrong with the credential
        if self.read_only and not admitted:
            return self
        mode = normalize_mode(newest_mode(state, {"app": "codex", "chatId": self.session_id}))
        if mode is None or mode == self.permission_mode or not admitted and MODES.index(mode) > MODES.index(self.permission_mode):
            return self
        if self._newest is None or self._newest.permission_mode != mode:
            self._newest = CompactNeyviaMCPServer(self.root, session_id=self.session_id, permission_mode=mode,
                                                  situation_interface=self.situation_interface)
        return self._newest

    def handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if request.get("method") == "tools/call" and not _IN_CALL.get():
            server = self._for_newest_message()
            if server is not self:
                return server.handle(request)
        from .connected_sessions.authors import automation, sender_scope
        from .chat_work_team import BOARD_CALLER
        state = os.environ.get("NEYVIA_BOARD_STATE_ROOT")
        token = BOARD_CALLER.set((state, str(self.root.resolve()), self.session_id) if state else None)
        outer = not _IN_CALL.get()  # neyvia.tools.invoke re-enters handle: only the model's own call is learned from
        inside = _IN_CALL.set(True)
        try:
            with sender_scope(automation("mcp", self.session_id), replace=False):
                response = self._handle(request)
        except Exception as exc:
            if outer:
                self._learn(request, None, exc)
            raise
        finally:
            _IN_CALL.reset(inside)
            BOARD_CALLER.reset(token)
        if outer:
            self._learn(request, response, None)
            if request.get("method") == "tools/call" and isinstance(response, dict) and isinstance(response.get("result"), dict):
                from .ui_visibility import join_mcp
                params = request.get("params") or {}
                response = {**response, "result": join_mcp(self.question_root, str(params.get("name") or ""),
                    params.get("arguments") or {}, response["result"], session_id=self.session_id,
                    question_tool=bool(self.session_id) and self._questions_reach_paul())}
            from .ui_visibility import join_rpc_error
            response = join_rpc_error(self.question_root, request, response, session_id=self.session_id)
        return response

    def _learning(self) -> dict[str, Any] | None:
        """The chat this server's calls are learned for, from the launcher only: a Neyvia conversation the service
        checked (proof root + conversation, validated when this server started), else a connected Codex chat resolved
        through the service's saved run (NEYVIA_BOARD_STATE_ROOT + session). Unknown: None, nothing is learned."""
        if getattr(self, "_learning_binding", None) is None:
            from .learned_rules import bound_chat, bound_native
            proof_root = os.environ.get("NEYVIA_PROOF_ROOT", "")
            if self.proof_conversation_id and proof_root and self._proof_conversations is not None:
                found = bound_native(proof_root, self.root, self.proof_conversation_id, verified=True)
            else:
                found = bound_chat(os.environ.get("NEYVIA_BOARD_STATE_ROOT"), self.root, self.session_id)
            if found or not self.session_id.startswith("codex-run:"):
                self._learning_binding = found or {}  # a new chat's run may get its chat id later: asked again
        return self._learning_binding or None

    def _learn(self, request: dict[str, Any], response: dict[str, Any] | None, raised: BaseException | None) -> None:
        """Plan 41: a finished, failed or raised tool call feeds learned_rules (NEYVIA_LEARNING=0 off). Learning only
        reads the call; the answer, its error and every grant stay exactly as they were."""
        if request.get("method") != "tools/call":
            return
        try:
            binding = self._learning()
            if binding is None:
                return
            params = request.get("params") or {}
            tool = str(params.get("name") or "")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if tool == "neyvia.native.call":
                tool, arguments = str(arguments.get("toolId") or ""), arguments.get("arguments")
            elif tool == "neyvia.tools.invoke":
                tool, arguments = str(arguments.get("tool") or ""), arguments.get("arguments")
            if raised is not None:
                ok, text = False, str(raised)
            elif not isinstance(response, dict):
                return
            elif isinstance(response.get("error"), dict):
                ok, text = False, str(response["error"].get("message") or "")
            else:
                result = response.get("result") if isinstance(response.get("result"), dict) else {}
                from .learned_rules import call_text
                body = result.get('structuredContent')
                text = "\n".join(str(part.get("text") or "") for part in result.get("content") or [] if isinstance(part, dict))
                if not isinstance(body, dict):
                    try:
                        body = json.loads(text)
                    except (ValueError, TypeError):
                        body = None
                if isinstance(body, dict):
                    ok, text = call_text(body)
                    ok = ok and not result.get('isError')
                else:
                    ok = not result.get('isError')
            from .learned_rules import observe_bound
            observe_bound(binding, tool, arguments, ok, text)
        except Exception:  # noqa: BLE001 - learning never changes a call's answer
            import logging
            logging.getLogger(__name__).warning("Learning from an MCP tool call skipped")

    def _handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if request.get("method") == "tools/call":
            params = request.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if name in {"neyvia.program.journey", "neyvia.program.journey.status"}:
                value = self._gateway().call_native(name, arguments)
                return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(value)}
            from .tool_doors import door_of, unknown
            if door_of(str(name or "")):
                # The gateway picks the exact tool and checks this run's grants under that tool's own name.
                if self._waiting_on_question():
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": WAITING_MESSAGE}}
                try:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(self._gateway().call_native(name, arguments))}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name == "neyvia.program.run":
                value = self._gateway().call_native(name, arguments)
                return {"jsonrpc": "2.0", "id": request.get("id"), "result": {"content": [{"type": "text", "text": json.dumps(value)}], "isError": not value.get("ok")}}
            if name in {"neyvia.needs", "neyvia.ladder"}:
                # Plan 41 L1: the same ladder as native chats; Codex names its question tool neyvia.ask_user.
                try:
                    from . import needs_ladder
                    native = self._gateway().native
                    root = Path(self.question_root or native.root)
                    if name == "neyvia.needs":
                        value = needs_ladder.needs_call(root, arguments, search=lambda query, limit: native.search(query, limit=limit),
                                                        session_id=self.session_id or "", harness="codex")
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": {
                            "content": [{"type": "text", "text": value["text"]}], "structuredContent": value, "isError": False}}
                    value = needs_ladder.ladder(str(arguments.get("id") or ""), int(arguments.get("level") or 2), root,
                                                harness="codex", describe=native.describe)
                    return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(value)}
                except (ValueError, KeyError, OSError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            # Named native MCP tools must not fall through to the standalone
            # server's local NativeToolRegistry when a host binding is present.
            # Discovery and the dedicated interpreter/terminal envelopes retain
            # their existing routes and shapes.
            from .agent_call_binding import current_credential
            if current_credential() is not None and isinstance(name, str) and name not in OWN_ROUTES:
                try:
                    gateway = self._gateway()
                    if name in gateway.native._specs:
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be an object")
                        action_id = arguments.get("actionId", "")
                        if not isinstance(action_id, str):
                            raise ValueError("actionId must be a string")
                        value = gateway.call_native(name, arguments, action_id=action_id)
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(value)}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if os.environ.get("NEYVIA_WORKER_TASK_ID") and str(name).startswith(("neyvia.image.", "neyvia.gamedev.")):
                # Legacy/deferred calls must cross the same task grants as CL/native calls.
                try:
                    if not isinstance(arguments, dict):
                        raise ValueError("Tool arguments must be an object")
                    arguments = dict(arguments)
                    action_id = str(arguments.pop("actionId", ""))
                    value = self._gateway().call_native(name, arguments, action_id=action_id)
                    return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(value)}
                except (ValueError, KeyError, OSError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name in {"neyvia.cl", "neyvia.cl.describe"}:
                try:
                    from jsonschema import ValidationError
                    if self._waiting_on_question():
                        raise ValueError(WAITING_MESSAGE)
                    from .agent_call_binding import current_credential
                    if current_credential() is not None:
                        value = self._gateway().call_native(name, arguments)
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": {
                            "content": [{"type": "text", "text": value.get("text", json.dumps(value))}],
                            "structuredContent": value, "isError": value.get("ok") is False}}
                    from .neyvia_cl import prepared
                    arguments, refused = prepared(name, arguments)
                    if refused:
                        return {"jsonrpc":"2.0","id":request.get("id"),"result":{
                            "content":[{"type":"text","text":refused["error"]}],"structuredContent":refused,"isError":True}}
                    arguments = self._gateway().native.prepare_arguments(name, arguments)
                    from .cl.protocol import Protocol
                    if not hasattr(self, "_cl_protocol"):
                        self._cl_protocol = getattr(self._gateway(), "_cl_protocol", None) or Protocol(self._gateway(), lazy_manuals=True)
                        self._native._cl_protocol = self._cl_protocol
                    value = (self._cl_protocol.run(arguments["lines"], action_id=arguments.get("actionId", ""), scope_tools=arguments.get("scopeTools"))
                             if name == "neyvia.cl" else {"ok":True,"text":self._cl_protocol.describe(**arguments)})
                    return {"jsonrpc":"2.0","id":request.get("id"),"result":{
                        "content":[{"type":"text","text":value["text"]}],"structuredContent":value,"isError":not value["ok"]}}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError, ValidationError) as exc:
                    return {"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32003,"message":str(exc)}}
            if name.startswith(("neyvia.manual.", "neyvia.autopilot.", "neyvia.efficiency.", "neyvia.judge.", "neyvia.best_so_far.")) or name in {"neyvia.verify.edges", "neyvia.verify.edges.status", "neyvia.pause"}:
                try:
                    value = self._gateway().call_native(name, arguments)
                    return {"jsonrpc":"2.0","id":request.get("id"),"result":_compact_result(value)}
                except Exception as exc:  # isolate malformed manual/schema input at the MCP boundary
                    return {"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32003,"message":str(exc)}}
            if name == "neyvia.tools.invoke":
                target = arguments.get("tool")
                nested = arguments.get("arguments")
                deferred = {row["name"] for row in self.server.tools} | COMPACT_TOOL_NAMES | {"neyvia.actions.inspect", "neyvia.operations.inspect", "neyvia.terminal.exec", "neyvia.ask_user"}
                if target not in deferred or not isinstance(nested,dict):
                    return {"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32003,"message":"Invoke needs a discovered gateway tool and an arguments object"}}
                if self.read_only and not self._allowed(str(target), nested):
                    # A native tool that only reads (or changes nothing in the workspace) goes the way neyvia.native.call
                    # goes. A read-only worker's plan-board read was refused here while native.call allowed it (2 Nov).
                    try:
                        mutability = self._gateway().native.describe(str(target)).get("mutability_class")
                    except KeyError:
                        mutability = None
                    if mutability in {"read", "none"}:
                        return self.handle({**request,"params":{"name":"neyvia.native.call","arguments":{"toolId":target,"arguments":nested}}})
                # Preserve the selected gateway's grant and identity checks.
                return self.handle({**request,"params":{"name":target,"arguments":nested}})
            if name == "neyvia.access.context":
                from .native_access import access_context
                try:
                    environment = self._gateway().call_native("runtime.environment", {})
                    preview = {}
                    for tool_id, key in (("preview.inspect", "inspectAvailable"), ("preview.screenshot", "captureAvailable")):
                        try:
                            preview[key] = bool(self._gateway().native.describe(tool_id).get("available"))
                        except KeyError:
                            preview[key] = False
                    context = {**access_context(self.permission_mode, environment=environment, preview=preview,
                                                granted_tools=self.native_mutation_tools, mutations_allowed=not self.read_only,
                                                situation_interface=self.situation_interface),
                               "runtimeEnvironment": environment}
                    return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(context)}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name == "neyvia.terminal.exec":
                try:
                    self._gateway()
                    shell_tool = self._command_tool()
                    action_id = str(arguments.get("actionId") or "")
                    if shell_tool and not action_id:
                        # A shell call is a fresh run each time; Codex never replays a tool call, so each gets its own id.
                        import uuid
                        action_id = "codex-shell-" + uuid.uuid4().hex
                    result = self._native.call_native(
                        "terminal.exec",
                        {"command": arguments.get("command"), "shell": arguments.get("shell", "auto"),
                         "cwd": arguments.get("cwd", ""), "timeoutMs": arguments.get("timeoutMs", 30000),
                         "maxOutputChars": arguments.get("maxOutputChars", 12000)},
                        action_id=action_id,
                    )
                    return {"jsonrpc": "2.0", "id": request.get("id"),
                            "result": command_tool_result(result) if shell_tool else _compact_result(result)}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name == "neyvia.situation":
                try:
                    if self._waiting_on_question():
                        raise PermissionError("User input is pending")
                    work_id = self.proof_conversation_id or self.session_id
                    if not work_id or arguments.get("workId",work_id)!=work_id:
                        raise PermissionError("Situation must use the run's durable work identity")
                    from .situation_interface import situation_arguments
                    args = situation_arguments(arguments)
                    result = self.server.situations.call(arguments["verb"],work_id,args,
                        may_change=not self.read_only and "workspace.browser" in self.native_mutation_tools)
                    return {"jsonrpc":"2.0","id":request.get("id"),"result":self.server.situations.tool_result(result)}
                except (ValueError,KeyError,OSError,RuntimeError,TypeError) as exc:
                    return {"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32003,"message":str(exc)}}
            if name == "neyvia.workspace.prove" and self.proof_conversation_id:
                arguments = {**arguments, "conversationId": self.proof_conversation_id}
                request = {**request, "params": {**params, "arguments": arguments}}
            if name in {"neyvia.workspace.browser", "neyvia.workspace.intent", "ui.do", "ui.upload"}:
                if self.read_only:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": "Read-only MCP denied tool: neyvia.workspace.browser"}}
                if "workspace.browser" not in self.native_mutation_tools:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": "Browser interaction authority is not granted for this run; require scoped native mutation tool workspace.browser."}}
                operation = str(arguments.get("operation") or "").lower()
                if (name == "neyvia.workspace.intent" or operation in {"click", "fill", "press", "select", "toggle", "upload", "reload"}) and not str(arguments.get("actionId") or "").strip():
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": "Authorized browser mutations require a stable actionId."}}
            if name != "neyvia.ask_user" and self._waiting_on_question():
                return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": WAITING_MESSAGE}}
            if isinstance(name, str) and name not in OWN_ROUTES:
                # Without a host binding too, a native tool called by its own name runs under this run's mode and grants,
                # exactly as neyvia.native.call runs it. The standalone server's registry knows neither.
                try:
                    if name in self._gateway().native._specs:
                        value = self._call_named(name, arguments)
                        failed = not value.get("ok", True)
                        if not failed and isinstance(value.get("result"), dict):
                            value = value["result"]  # the tool's own answer, the shape a named call has always had
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(value, is_error=failed)}
                except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name.startswith("security.jbheaven."):
                if self.read_only or self.permission_mode != "full-access" or "terminal.exec" not in self.native_mutation_tools:
                    return {"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32003,"message":"JBHEAVEN executes source from its separate checkout and requires the existing Full access terminal grant."}}
                from .jbheaven_tools import EXECUTION_ADMITTED
                token = EXECUTION_ADMITTED.set(True)
                try:
                    return self.server.handle(request)
                finally:
                    EXECUTION_ADMITTED.reset(token)
            if name in {"neyvia.tools.search", "neyvia.tools.describe"}:
                try:
                    native = self._gateway().native
                    names = arguments.get("names")
                    # tools_call names the tool `tool`, so describe reads that key too, as the other routes do.
                    query = str(arguments.get("query") if name.endswith("search") else arguments.get("name") or arguments.get("tool")
                                or (names[0] if isinstance(names, list) and len(names) == 1 else "") or "").strip()
                    if not query and name.endswith("describe"):
                        raise ValueError('Say which one tool: name="neyvia.files.move". tools_search finds tools by what they do.')
                    try:
                        exact = self._native_discovery(native.describe(query))
                    except KeyError:
                        exact = None
                    if exact:
                        result = {"tools": [exact], "flow": ["call"], "schema": "neyvia.progressive_tools.search.v1", "exactMatch": True} if name.endswith("search") else exact
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(result)}
                    from .manual_first import core_tools, deferred_tools
                    deferred = next((row for row in [*self.server.tools,*deferred_tools(),*core_tools(ask_user=bool(self.session_id))] if row["name"] == query), None)
                    if name.endswith("describe") and deferred and query not in {"neyvia.manual.index", "neyvia.manual.load"}:
                        result = {**deferred, "callTarget":"neyvia.tools.invoke", "callArguments":{"tool":query}}
                        return {"jsonrpc":"2.0","id":request.get("id"),"result":_compact_result(result)}
                    if name.endswith("describe") and query not in self.server._progressive._specs:
                        raise ValueError(unknown(query, [*native._specs, *self.server._progressive._specs]))
                    if name.endswith("search"):
                        from .tool_map import found, when
                        limit = max(1, min(int(arguments.get("limit") or 8), 20))
                        native_rows = [{**self._native_discovery(row), **({"when": when(row["name"])} if when(row["name"]) else {})}
                                       for row in native.search(query, limit=max(1, limit // 2))]
                        doors = found(native_rows, query).get("doors")
                        managed = self.server._progressive.search(query, limit=max(1, limit - len(native_rows)))
                        if re.fullmatch(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+", query):
                            tools = native_rows + managed
                            matches = [row for row in tools if row.get("name") == query]
                            result = {"schema": "neyvia.progressive_tools.search.v1", "flow": ["describe", "call"] if matches else [],
                                      "tools": matches, "exactMatch": bool(matches), "alternatives": [] if matches else tools[:limit],
                                      "catalogSource": str(Path(__file__).resolve().parent),
                                      "hint": "An unavailable exact name must not be substituted with an alternative's schema."}
                            return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(result)}
                        result = {"schema": "neyvia.progressive_tools.search.v1", "flow": ["search", "describe", "call"],
                                  **({"doors": doors} if doors else {}), "tools": (native_rows + managed)[:limit]}
                        return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(result)}
                except (ValueError, OSError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
            if name in {"neyvia.native.call", "neyvia.actions.inspect", "neyvia.operations.inspect", "neyvia.ask_user"}:
                try:
                    if name == "neyvia.ask_user":
                        from .agent_questions import settle_or_request
                        if not self.session_id:
                            raise ValueError("Question tool requires an active session.")
                        if not self._questions_reach_paul():
                            # Nothing would show it, so nothing may wait on it: the agent hears so at once.
                            raise ValueError(UNDELIVERABLE_MESSAGE)
                        # The agent is told to end its turn and wait (WAITING_MESSAGE), so its ended run and closing
                        # words must not retire the card: the person's answer or next message does.
                        result = settle_or_request(self.question_root, self.session_id, arguments.get("question", ""),
                                                  arguments.get("options"), arguments.get("context", ""),
                                                  conversation_id=self.proof_conversation_id, across_turns=True)
                    else:
                        self._gateway()
                        if name == "neyvia.operations.inspect":
                            operation_id = str(arguments.get("operationId") or "")
                            result = self._native.operations.inspect(operation_id) if operation_id else self._native.operations.list(limit=int(arguments.get("limit") or 50))
                        elif name == "neyvia.actions.inspect":
                            action_id = str(arguments.get("actionId") or "")
                            result = self._native.actions.inspect_intent(action_id, after=str(arguments.get("after") or "")) if action_id else self._native.actions.list(after=str(arguments.get("after") or ""))
                        else:
                            result = self._native.call_native(str(arguments.get("toolId") or ""), arguments.get("arguments") or {}, action_id=str(arguments.get("actionId") or ""))
                    return {"jsonrpc": "2.0", "id": request.get("id"), "result": _compact_result(result)}
                except (ValueError, KeyError, OSError) as exc:
                    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": str(exc)}}
        if self.read_only and request.get("method") == "tools/call":
            params = request.get("params") or {}
            name = str(params.get("name") or "")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if not self._allowed(name, arguments):
                return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32003, "message": f"Read-only MCP denied tool: {name or 'unknown'}"}}
        method = request.get("method")
        if request.get("jsonrpc") == "2.0":
            # Negotiation describes the compact surface. Construct the durable server
            # only for a request that actually uses its catalog or stores.
            # Codex probes this optional method before initialize. Keep the same
            # unsupported-method reply without constructing every native tool.
            if method == "server/discover":
                return {"jsonrpc": "2.0", "id": request.get("id"),
                        "error": {"code": -32601, "message": "Method not found: server/discover"}}
            if method == "notifications/initialized":
                return None
            if method in {"initialize", "tools/list", "ping"}:
                result = {}
                if method == "initialize":
                    from .manual_first import INSTRUCTIONS
                    from .mcp_protocol import crash_proof_initialize
                    result = crash_proof_initialize(request.get("params") or {})
                    result["instructions"] = INSTRUCTIONS
                elif method == "tools/list":
                    from .manual_first import core_tools
                    from .progressive_tools import ProgressiveToolSurface
                    tools = core_tools(ask_user=bool(self.session_id))
                    if self._command_tool():
                        tools.append(COMMAND_TOOL)
                    result = {"tools": tools, "discovery": ProgressiveToolSurface().discovery_contract(),
                              "catalogPolicy": {"mode": "manual-first", "toolCount": len(tools), "fullCatalogDeferred": True}}
                return {"jsonrpc": "2.0", "id": request.get("id"), "result": result}
        return self._serve(request)


def serve(
    root: str | Path,
    *,
    input_stream: TextIO = sys.stdin,
    output_stream: TextIO = sys.stdout,
    read_only: bool = False,
    session_id: str = "",
    native_mutation_tools: list[str] | None = None,
    situation_interface: bool = False,
    permission_mode: str = "",
    server_class=None,
) -> int:
    from .warm_sessions import refresh_turn_context
    refresh_turn_context()
    def create_server():
        return (server_class or CompactNeyviaMCPServer)(root, read_only=read_only, session_id=session_id, native_mutation_tools=native_mutation_tools, situation_interface=situation_interface, permission_mode=permission_mode)
    server = create_server()
    for raw_line in input_stream:
        line = raw_line.strip()
        if not line:
            continue
        request = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("MCP request must be an object.")
        except (json.JSONDecodeError, ValueError) as exc:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": str(exc)},
            }
        else:
            try:
                if request.get("jsonrpc") != "2.0":
                    response = {"jsonrpc": "2.0", "id": request.get("id"),
                                "error": {"code": -32600, "message": "Invalid Request"}}
                else:
                    if refresh_turn_context():
                        # Discard per-task gateway state; CLI permission flags and the
                        # session identity remain fixed for this retained connection.
                        gateway = server._native
                        if gateway is not None and hasattr(gateway.native, "_codex_plugins"):
                            gateway.native._codex_plugins.close()
                        server = create_server()
                    # Never replace a missing channel with owner authority.
                    from .agent_call_binding import credential_scope, current_credential
                    secret = current_credential()
                    with credential_scope(secret):
                        response = server.handle(request)
            except (ValueError, OSError) as exc:
                response = None if "id" not in request else {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32003, "message": str(exc)},
                }
        if response is not None:
            output_stream.write(
                json.dumps(response, ensure_ascii=True, separators=(",", ":"))
                + "\n"
            )
            output_stream.flush()
    return 0


def main(argv: list[str] | None = None, *, server_class=None) -> int:
    # Build and backend provisioning warm bytecode; stdio workers import on demand.
    install_hidden_subprocess_default()
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    from .outgoing import follow_this_computer
    follow_this_computer()  # this server stays as long as its chat, through every change of network
    # MCP JSON is UTF-8. Windows redirected stdin otherwise inherits the local
    # code page and silently corrupts non-ASCII file contents and arguments.
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Serve N-E-Y-V-I-A's compact model tool gateway over stdio MCP."
    )
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--session-id", default="")
    grants = parser.add_mutually_exclusive_group()
    grants.add_argument("--native-mutation-tool", action="append", default=None)
    grants.add_argument("--no-native-mutation-tools", action="store_true")
    grants.add_argument("--native-mutation-tools-file", type=Path)
    parser.add_argument("--permission-mode", choices=["read-only", "workspace", "full-access"], default="")
    parser.add_argument("--situation-interface", action="store_true")
    args = parser.parse_args(argv)
    from .native_access import read_grant_file, validate_grant_names
    selected = (read_grant_file(args.native_mutation_tools_file) if args.native_mutation_tools_file is not None
                else [] if args.no_native_mutation_tools else args.native_mutation_tool)
    if selected is not None:
        validate_grant_names(selected)
    return serve(args.root, read_only=args.read_only, session_id=args.session_id, native_mutation_tools=selected, situation_interface=args.situation_interface, permission_mode=args.permission_mode, server_class=server_class)


if __name__ == "__main__":
    raise SystemExit(main())
