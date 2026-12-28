"""Neyvia's native model loop with progressive tools and durable sessions."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import base64
import json
import os
import re
import subprocess
import sys
import time
import threading
import traceback
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any
from contextvars import ContextVar
from contextlib import contextmanager, nullcontext

from pydantic import Field

from .capability_contracts import canonical_hash
from .durability import atomic_write_json
from .external_cli_bridge import _assistant_text, _popen_args, _session_id, _tool_labels
from .neyvia_version import NEYVIA_AGENT_VERSION
from .reasoning_capabilities import normalize_reasoning_effort, resolve_reasoning_effort
from .subprocess_utils import hidden_windows_subprocess_kwargs, capture_bounded_process, install_hidden_subprocess_default
from .agent_prompt_library import compiled_role_prompt, ROLES
from .agent_questions import request_question, list_questions, settle_or_request, question_root
from .chat_stream import safe_tool_display
from .native_access import (access_context as build_access_context, mutation_tools_for_mode, PERMISSION_MODES,
                            validate_grant_names, read_grant_file, write_grant_file)


NEYVIA_AGENT_RECEIPT_SCHEMA = "neyvia.agent-run-receipt/v1"
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
AskQuestionText = Annotated[str, Field(max_length=1000)]
AskQuestionOption = Annotated[str, Field(max_length=200)]
AskQuestionOptions = Annotated[list[AskQuestionOption], Field(max_length=3)] | None
AskQuestionContext = Annotated[str, Field(max_length=2000)]


from .neyvia_gateway import NeyviaToolGateway, _LazyUiBrowserRuntime


def _public_thinking_event(raw, config, response_id=""):
    """The reasoning text a provider streams in the open (DeepSeek, Qwen, Kimi, GLM ``reasoning_content``,
    open-weight models on the Responses API). Providers that keep reasoning private never send this event."""
    if getattr(raw, "type", "") != "response.reasoning_text.delta":
        return None
    delta = getattr(raw, "delta", "")
    if not isinstance(delta, str) or not delta:
        return None
    return {"kind": "runtime.thinking_delta", "message": delta, "data": {
        "source": "provider.reasoning_content", "eventType": raw.type,
        "responseId": response_id, "itemId": getattr(raw, "item_id", ""),
        "outputIndex": getattr(raw, "output_index", None),
    }}


def _tool_output_error(value: Any) -> Any:
    """Recognize explicit failed tool results and the SDK's error-as-text outputs."""
    if isinstance(value, dict):
        error = value.get("error") or value.get("message")
        failed = bool(value.get("is_error") or value.get("isError") or value.get("ok") is False
                      or str(value.get("status") or "").lower() in {"failed", "error"}
                      or value.get("error"))
        return error or value if failed else None
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                decoded = json.loads(text)
            except (ValueError, TypeError):
                decoded = None
            if isinstance(decoded, dict):
                return _tool_output_error(decoded)
        if re.match(r"(?i)^An error occurred while (?:running|parsing) tool\b", text):
            return text
        if re.match(r"(?i)^Tool\s+['\"].+['\"] timed out after\s+", text):
            return text
    return None


def door_tools() -> tuple[str, ...]:
    """The doors (tool_doors.py) under their short names: look, find, change..."""
    from .tool_doors import tool_names
    return tuple(name.removeprefix("neyvia.") for name in tool_names())


def _track_needs(tool: Any, pending: set[asyncio.Event]) -> Any:
    """Expose just this turn's in-flight needs calls to sibling tools in the same SDK batch."""
    original = tool.on_invoke_tool

    async def invoke(context: Any, arguments: str) -> Any:
        settled = asyncio.Event()
        pending.add(settled)
        try:
            return await original(context, arguments)
        finally:
            pending.discard(settled)
            settled.set()

    return replace(tool, on_invoke_tool=invoke)


def _needs_gate(tool: Any, gateway: Any, pending: set[asyncio.Event] | None = None) -> Any:
    """Plan 41 L1: a weak model's first non-needs tool call is refused once with the reason; later calls pass, so a model
    that ignores the step is never stuck in a loop (the turn receipt still shows the step was skipped)."""
    import dataclasses
    original = getattr(tool, "on_invoke_tool", None)
    if original is None or not dataclasses.is_dataclass(tool):
        return tool

    async def invoke(context: Any, arguments: str) -> Any:
        # A leading needs call runs in a worker. Wait only for requests already
        # started here. The original gate still decides after failure or cancellation.
        if pending:
            for settled in tuple(pending):
                await settled.wait()
        if not gateway.needs_written and not getattr(gateway, "needs_refused", False):
            gateway.needs_refused = True
            return _json_tool_result({"ok": False, "status": "needs_first",
                                      "message": "First call neyvia_needs with what you need this turn, in plain words "
                                                 "(for example: ask the person a question in the UI; open a page for them to sign "
                                                 "in). Then make this call again."})
        return await original(context, arguments)

    return dataclasses.replace(tool, on_invoke_tool=invoke)


def _ask_user_tool_behavior(context_wrapper: Any, tool_results: list[Any]) -> Any:
    """Pause only when ask_user produced a durable pending question.

    The SDK converts function exceptions into error text. An unconditional
    stop-at-tool-name rule treated that error as the final assistant reply,
    preventing the model from correcting the call and completing its answer.
    """
    from agents import ToolsToFinalOutputResult

    for result in tool_results:
        if getattr(getattr(result, "tool", None), "name", "") in {"cl", "neyvia_native_call", "neyvia_program_run", *door_tools()}:
            try:
                stopped = json.loads(result.output)
            except (ValueError, TypeError):
                stopped = {}
            if isinstance(stopped, dict) and stopped.get('nativeBlocked') is True:
                return ToolsToFinalOutputResult(is_final_output=True, final_output=result.output)
            journey = stopped.get('gate', stopped) if isinstance(stopped, dict) else {}
            if (isinstance(journey, dict) and journey.get('schema') == 'neyvia.tool-journey.v1'
                    and journey.get('status') == 'waiting_input' and journey.get('questionId')):
                return ToolsToFinalOutputResult(is_final_output=True, final_output=result.output)
        if getattr(getattr(result, "tool", None), "name", "") != "neyvia_ask_user":
            continue
        output = getattr(result, "output", None)
        if _tool_output_error(output):
            continue
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except (ValueError, TypeError):
                continue
        if isinstance(output, dict) and output.get("status") == "pending" and output.get("questionId"):
            return ToolsToFinalOutputResult(is_final_output=True, final_output=result.output)
    return ToolsToFinalOutputResult(is_final_output=False, final_output=None)


def _safe_exception_origin(exc: BaseException) -> dict[str, Any]:
    """Return stack identity without exception text, locals, paths, or arguments."""
    frames = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    cause = exc.__cause__ or exc.__context__
    chain = []
    seen: set[int] = set()
    while cause is not None and len(chain) < 3 and id(cause) not in seen:
        seen.add(id(cause))
        chain.append({
            "type": type(cause).__name__,
            "module": type(cause).__module__,
        })
        cause = cause.__cause__ or cause.__context__
    return {
        "frames": [
            {"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
            for frame in frames[-12:]
        ],
        "causeChain": chain,
    }


def _failure_for_agent_exception(exc: BaseException, *, max_turns: int | None, session_id: str, session_database: Path,
                                 credential_env: str = "") -> dict[str, Any]:
    """Classify the SDK's turn ceiling separately from provider/runtime failures."""

    from .prompt_contract import PromptContractError
    from .session_compaction import CompactionError
    from .neyvia_metal import MetalOutputLimit, compute_failure
    if failure := compute_failure(exc):
        return {"code": "local_compute_error", "message": str(failure),
                "exceptionType": type(failure).__name__, "sessionId": session_id,
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Check any completed actions before sending again on this Mac."}
    for cause in (exc, exc.__cause__, exc.__context__):
        if isinstance(cause, MetalOutputLimit):
            return {"code": "local_output_limit", "message": str(cause),
                    "exceptionType": type(cause).__name__, "sessionId": session_id,
                    "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                    "nextAction": "Check completed tool calls and ask for the remaining part in a shorter reply."}
    if isinstance(exc, CompactionError):
        return {"code": "context_compaction_failed", "message": str(exc),
                "exceptionType": type(exc).__name__, "sessionId": session_id,
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Retry to resume automatic compaction from the last saved checkpoint."}
    if isinstance(exc, PromptContractError):
        return {
            "code": "prompt_contract_violation", "message": str(exc),
            "exceptionType": type(exc).__name__, "sessionId": session_id,
            "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
            "nextAction": "Start a clean chat or repair the competing session instructions before retrying. The blocked model call was not sent.",
        }
    exception_type = type(exc).__name__
    if exception_type == "CapacityBudgetExhausted":
        return {"code": "capacity_hold", "exceptionType": exception_type, "message": str(exc), "held": True, "resumable": True,
                "reason": getattr(exc, "reason", ""), "attempts": getattr(exc, "attempts", 0), "waitedSeconds": getattr(exc, "waited", 0.0),
                "sessionId": session_id, "sessionDatabase": str(session_database),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "same_session_continue",
                "nextAction": "Resume this same chat when the provider has capacity; its session, model and completed work are kept."}
    if exception_type == "TransportRetryExhausted":
        # model_capacity: the finite transport budget is spent; the real reason (proxy, certificate, network) surfaces.
        return {"code": "model_unreachable", "exceptionType": exception_type, "message": str(exc),
                "reason": getattr(exc, "reason", ""), "attempts": getattr(exc, "attempts", 0),
                "waitedSeconds": getattr(exc, "waited", 0.0), "causeType": getattr(exc, "exception_type", ""),
                "sessionId": session_id, "sessionDatabase": str(session_database),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Check the provider connection (proxy, certificate, network), then resume this same chat; completed work is saved."}
    if exception_type == "ModelBehaviorError":
        detail = str(exc).lower()
        if "buffered chat completions tool call stream ended without a tool call id" in detail:
            category = "missing_tool_call_id"
        elif "buffered chat completions tool call stream ended without a function name" in detail:
            category = "missing_tool_name"
        elif "finish_reason='tool_calls'" in detail and "without any streamed tool call deltas" in detail:
            category = "missing_tool_call_deltas"
        elif "invalid json input for tool" in detail or "invalid json input for" in detail:
            category = "invalid_tool_arguments"
        elif "tool " in detail and " not found" in detail:
            category = "unknown_tool"
        elif "final response" in detail:
            category = "incomplete_model_response"
        else:
            category = "invalid_model_protocol"
        return {"code": category, "exceptionType": exception_type,
                "message": "The model returned an invalid tool call or response. Your chat and Goal mode are retained.",
                "sessionId": session_id, "sideEffects": "inspect_prior_tool_receipts",
                "retrySafety": "reconcile_before_retry",
                "nextAction": "Continue this same chat after checking the last tool receipts; do not repeat actions whose outcome is uncertain.",
                "diagnostic": category, "origin": _safe_exception_origin(exc)}
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    from .model_capacity import provider_error as said_by_provider
    provider_error = said_by_provider(exc)
    provider_message = str(provider_error.get("message") or "")
    provider_code = str(provider_error.get("code") or "")
    if exception_type == "AuthenticationError" and provider_code == "api_key_expired":
        # Checked before the generic rejection below, which used to catch every AuthenticationError first (12 Nov).
        return {"code": "provider_key_expired", "exceptionType": exception_type, "sessionId": session_id, "httpStatus": status or 401,
                "message": "Your key for the model provider has expired. Paste a new key in Settings, Connections, then send the message again.",
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "repair_connection_before_retry",
                "nextAction": "Replace the key, then send the message again in this same chat."}
    from .model_capacity import google_quota
    if exception_type == "AnswerBrokeOff":
        return {"code": "answer_broke_off", "exceptionType": exception_type, "message": str(exc), "sessionId": session_id,
                "reason": exc.reason, "attempts": exc.attempts,
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Check what the last steps did, then send the message again; finished steps are kept."}
    if exception_type == "StuckOnOneCall":
        return {"code": "stuck_on_one_call", "exceptionType": exception_type, "message": str(exc), "sessionId": session_id,
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Say how to go on, or what to leave out; finished steps are kept."}
    if exception_type == "AnswerCutShort":
        return {"code": "answer_cut_short", "exceptionType": exception_type, "message": str(exc), "sessionId": session_id,
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                "nextAction": "Ask for less at once or choose a lower thinking level, then send the message again."}
    if limit := google_quota(exc) if status == 429 else "":
        return {"code": "provider_quota_spent", "exceptionType": exception_type, "httpStatus": status, "sessionId": session_id,
                "message": ("Your Gemini key's free tier does not include this model. Choose another model, or turn on billing for the key at Google."
                            if limit == "none" else
                            "Your Gemini key has used up today's requests for this model. Google counts again from midnight Pacific time; "
                            "until then, choose another model."),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "repair_connection_before_retry",
                "nextAction": "Choose another model, then send the message again in this same chat."}
    provider_type = str(provider_error.get("type") or "")
    if status == 402 or status in (400, 401, 403, 429, None) and _NO_CREDIT.search(f"{provider_code} {provider_type} {provider_message}"):
        return {"code": "provider_out_of_credit", "exceptionType": exception_type, "httpStatus": status or 0, "sessionId": session_id,
                "message": f"{_key_label(credential_env) or 'The model provider'} says your key's account has no credit left. "
                           "Add credit there or choose another model, then send the message again.",
                "providerSaid": _plain_exception_text(provider_message),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "repair_connection_before_retry",
                "nextAction": "Add credit at the provider or choose another model, then send the message again in this same chat."}
    from .opencode_go_key import web_page
    if status in (200, 401, 403, 404) and web_page(body):
        # A company's filter, a sign-in page or a wrong address answered; it says nothing about the key.
        return {"code": "provider_unexpected_answer", "exceptionType": exception_type, "httpStatus": status, "sessionId": session_id,
                "message": "A web page answered instead of the model provider: a filter or a login page. Log in to your Wi-Fi in a "
                           "browser, or check the provider's address in Settings, Connections.",
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "repair_connection_before_retry",
                "nextAction": "Check the network and the provider's address, then send the message again in this same chat."}
    if exception_type == "PermissionDeniedError" or status == 403 or status == 401 and provider_type in _NOT_ABOUT_THE_KEY:
        # Not about the key as such: this model, this region or this account. The provider's own words say which.
        said = _plain_exception_text(provider_message or (body if isinstance(body, str) else ""))
        return {"code": "provider_refused", "exceptionType": exception_type, "httpStatus": status or 403,
                "message": "The model provider refused this request" + (f": {said.rstrip('.')}." if said else
                           " and gave no reason.") + " Choose another model, or ask the provider what this key may use.",
                "sessionId": session_id, "sessionDatabase": str(session_database),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "repair_connection_before_retry",
                "nextAction": "Choose another model, then send the message again in this same chat."}
    if exception_type == "AuthenticationError" or status == 401 or status == 400 and _BAD_KEY.search(provider_message):
        named = credential_env if credential_env and credential_env not in {"provider-object", "CODEX_HOME"} else "the provider key setting"
        return {"code": "provider_credential_rejected", "exceptionType": exception_type, "httpStatus": status or 401,
                "message": _credential_rejected_message(named),
                "sessionId": session_id, "sessionDatabase": str(session_database),
                "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "retry_after_credential_fix",
                "nextAction": f"Replace the key{'' if ' ' in named else ' ' + named}, then send the message again in this same chat."}
    from .native_context_recovery import is_context_overflow
    if (exception_type == "ContextOverflowExhausted" or is_context_overflow(exc)
            or any(term in provider_message.lower() for term in ("prompt is too long", "maximum context length", "context_length_exceeded"))):
        return {
            "code": "context_window_exceeded", "exceptionType": exception_type,
            "message": str(exc) if exception_type == "ContextOverflowExhausted" else "This conversation exceeded the model's context window. This is a request-size limit, not a plan usage limit. Your full chat is saved.",
            "sessionId": session_id, "sessionDatabase": str(session_database),
            "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
            "nextAction": "Resume with bounded recent history; full saved history and action receipts remain available.",
        }
    limit_reached = "maxturnsexceeded" in exception_type.replace("_", "").lower()
    failure = {
        "code": "run_limit_reached" if limit_reached else "executor_timeout" if isinstance(exc, TimeoutError) else "executor_exception",
        "exceptionType": exception_type,
        "sideEffects": "uncertain",
        "retrySafety": "reconcile_before_retry",
        "sessionId": session_id,
        "sessionDatabase": str(session_database),
        "origin": _safe_exception_origin(exc),
    }
    if limit_reached:
        failure.update(
            maxTurns=max_turns,
            message=f"The Native run reached its {max_turns}-turn limit before completing.",
            nextAction="Resume this session and continue unfinished work; inspect saved action receipts before repeating side effects.",
        )
    else:
        # Say what actually failed (Codex and Claude Code show the provider's own line); the receipts keep the rest.
        cause = _plain_exception_text(provider_message or str(exc))
        if isinstance(exc, TimeoutError):
            failure["message"] = "The model did not answer in time." + (f" ({cause})" if cause else "")
        else:
            failure["message"] = (f"The run stopped on an error: {cause}" if cause
                                  else f"The run stopped on an error ({exception_type}).")
        failure["nextAction"] = "Check what the last steps did, then send the message again; finished steps are kept."
    return failure


_NO_CREDIT = re.compile(r"insufficient[ _](?:quota|credits?|balance|funds)|credit balance|credits? (?:are|is) depleted|check your plan and billing|\bCreditsError\b", re.I)
_NOT_ABOUT_THE_KEY = {"MonthlyLimitError", "UserLimitError", "ModelError"}  # OpenCode says these with 401 to a good key too
_BAD_KEY = re.compile(r"\bAPI key (?:not valid|not found|expired)\b", re.I)  # Google answers a wrong key with 400


def _plain_exception_text(value: str, limit: int = 240) -> str:
    """One readable line of an exception: no traceback, no secrets, bounded."""
    import re
    raw = str(value or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith(("Traceback", "File \"", "^"))]
    # A traceback ends with the exception line; anything else leads with its message.
    text = (lines[-1] if "Traceback" in raw else lines[0]) if lines else ""
    text = re.sub(r"\b(Bearer)\s+\S+", r"\1 [hidden]", text, flags=re.I)
    text = re.sub(r"\b(sk|rk|pk)-[A-Za-z0-9_-]{8,}", "[hidden key]", text)
    text = re.sub(r"((?:api[_-]?key|token|secret|password)\s*[=:]\s*)\S+", r"\1[hidden]", text, flags=re.I)
    return text[:limit].rstrip() + ("…" if len(text) > limit else "")


def _reads_at(config) -> str:
    """Where this run's model is, for what it may read of other chats (chat_sharing.reader). Neyvia calls a server
    elsewhere "local" as well; only a run on this computer has its server named."""
    from .chat_sharing import LOCAL, UNKNOWN, _nearby, place, runs_at_ollama
    if config.provider_id != "local":
        if _nearby(config.base_url or os.environ.get("OPENAI_BASE_URL")):
            return UNKNOWN  # a server here passes it on, and nobody says to whom
        return place(f"neyvia-agent|{config.provider_id}|{config.model}")
    return LOCAL if os.environ.get("NEYVIA_LOCAL_SERVER") else place(f"neyvia-agent|ollama|{config.model}") if runs_at_ollama(config.model) else UNKNOWN


@dataclass(frozen=True)
class NeyviaAgentConfig:
    root: Path
    session_id: str
    control_root: Path | None = None
    model: str = "gpt-5.6-sol"
    provider_id: str = ""
    base_url: str = ""
    api_key_env: str = ""
    transport: str = "auto"
    max_turns: int | None = None
    timeout_seconds: int | None = None
    allow_mutations: bool = False
    enable_specialists: bool = True
    reasoning_effort: str = "high"
    agent_role: str = "chat"
    instructions_file: Path | None = None
    max_output_tokens: int | None = None
    native_mutation_tools: tuple[str, ...] | None = None
    permission_mode: str = ""
    situation_interface: bool = True
    goal_mode: bool = False
    authored_request: str | None = None
    continuation_prompt: str | None = None
    _validated: bool = field(default=False, init=False, repr=False, compare=False)

    def validated(self) -> "NeyviaAgentConfig":
        from .proofs_d_neyvia import agent_config
        agent_config(self)
        if self._validated:
            return self
        root = self.root.expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Neyvia workspace is not a directory: {root}")
        control_root = (
            self.control_root.expanduser().resolve()
            if self.control_root is not None
            else root
        )
        if not control_root.is_dir():
            raise ValueError(
                f"Neyvia control workspace is not a directory: {control_root}"
            )
        if not _SAFE_ID.fullmatch(self.session_id):
            raise ValueError("session_id must be a safe 1-128 character identifier.")
        if not self.model.strip():
            raise ValueError("A concrete model identifier is required.")
        if self.authored_request is not None and not isinstance(self.authored_request, str):
            raise ValueError("authored_request must be text when supplied.")
        if self.continuation_prompt is not None and not isinstance(self.continuation_prompt, str):
            raise ValueError("continuation_prompt must be text when supplied.")
        if self.agent_role not in ROLES:
            raise ValueError("Unknown agent role.")
        if self.max_output_tokens is not None and not 256 <= self.max_output_tokens <= 128_000:
            raise ValueError("max_output_tokens must be between 256 and 128000.")
        effort = normalize_reasoning_effort(self.reasoning_effort, fallback="invalid")
        if effort == "invalid":
            raise ValueError("Unknown reasoning effort.")
        if self.max_turns is not None and (type(self.max_turns) is not int or self.max_turns < 1):
            raise ValueError("max_turns must be a positive integer or None for unlimited.")
        if self.timeout_seconds is not None and (type(self.timeout_seconds) is not int or self.timeout_seconds < 1):
            raise ValueError("timeout_seconds must be a positive integer when supplied.")
        transport = self.transport.strip().lower() or "auto"
        if transport not in {"auto", "responses", "chat-completions", "codex-cli", "anthropic-messages"}:
            raise ValueError(
                "transport must be auto, responses, chat-completions, codex-cli, or anthropic-messages."
            )
        if self.native_mutation_tools is not None:
            validate_grant_names(self.native_mutation_tools)
        if type(self.situation_interface) is not bool:
            raise ValueError("situation_interface must be boolean")
        permission_mode = self.permission_mode
        if permission_mode and permission_mode not in PERMISSION_MODES:
            raise ValueError("permission_mode must be read-only, workspace, or full-access.")
        if not permission_mode:
            permission_mode = (
                "full-access" if self.allow_mutations and self.native_mutation_tools and "terminal.exec" in self.native_mutation_tools
                else "workspace" if self.allow_mutations else "read-only"
            )
        allow_mutations = permission_mode != "read-only" if self.permission_mode else self.allow_mutations
        native_mutation_tools = self.native_mutation_tools
        if self.permission_mode:
            from .native_access import FULL_ACCESS_DENIED
            if native_mutation_tools is not None:
                mode_grants = set(mutation_tools_for_mode(permission_mode))
                native_mutation_tools = tuple(tool for tool in native_mutation_tools
                    if (tool not in FULL_ACCESS_DENIED if permission_mode == "full-access" else tool in mode_grants))
        elif not allow_mutations:
            native_mutation_tools = ()
        if self.agent_role in {"reader", "planner", "verifier"}:
            permission_mode = "read-only"
            allow_mutations = False
            native_mutation_tools = ()
        # Normalize only changed fields. Reconstructing this dataclass by hand
        # silently dropped newly added host context on every validation pass.
        result = replace(self,
            root=root,
            control_root=control_root,
            model=self.model.strip(),
            provider_id=self.provider_id.strip(),
            base_url=self.base_url.strip(),
            api_key_env=self.api_key_env.strip(),
            transport=transport,
            allow_mutations=allow_mutations and self.agent_role not in {"reader", "planner", "verifier"},
            reasoning_effort=effort,
            native_mutation_tools=tuple(native_mutation_tools) if native_mutation_tools is not None else None,
            permission_mode=permission_mode,
            goal_mode=self.goal_mode is True,
        )
        # Revalidation must not reinterpret an inferred mode as a new explicit
        # cap and silently discard caller grants. Frozen instances are safe to
        # reuse; dataclasses.replace resets this init=False marker for edits.
        object.__setattr__(result, "_validated", True)
        return result


def _role_instructions(config: NeyviaAgentConfig, *, codex: bool = False) -> str:
    if config.instructions_file:
        with config.instructions_file.open("r", encoding="utf-8", newline="") as stream:
            text = stream.read()
        if not text.strip() or len(text) > 250000:
            raise ValueError("Agent instructions must contain 1 to 250000 characters.")
    else:
        text = compiled_role_prompt(config.control_root or config.root, config.agent_role,
                                    runtime="neyvia-agent", provider=config.provider_id, model=config.model)
    if config.agent_role == "chat":
        from .chat_work import MAIN_CHAT_GUIDANCE
        text += "\n" + MAIN_CHAT_GUIDANCE
    # Retain authored instructions and append the shared checklist protocol.
    # Tool descriptions and the gateway retain capability/approval boundaries.
    from .neyvia_intent_plan import intent_instructions
    instructions = intent_instructions(text.replace("\r\n", "\n").replace("\r", "\n") + autonomy_note(config))
    if codex:
        from .neyvia_intent_plan import INTENT_INSTRUCTIONS
        if INTENT_INSTRUCTIONS not in text:
            checklist = INTENT_INSTRUCTIONS.replace("neyvia_mid_report on the native route, a short note elsewhere",
                                                    "a short commentary update")
            instructions = instructions.replace(INTENT_INSTRUCTIONS, checklist)
    return instructions


def autonomy_note(config: NeyviaAgentConfig) -> str:
    """What Full access asks of an agent: own the outcome and repair what blocks it, rather than hold and ask. The
    gateway still enforces the deny list; this only says how to use what the grant already allows."""
    if config.permission_mode != "full-access" or not config.allow_mutations or config.agent_role in {"reader", "planner", "verifier"}:
        return ""
    from .neyvia_workspace_tools import danger_mode
    where = ("in its source, Neyvia's own code included (Danger mode is on)" if danger_mode(config.control_root or config.root)
             else "wherever your access reaches")
    return ("\n\nFull access: you own the outcome. Work toward the goal's acceptance checks before giving your final answer; do not stop to "
            "ask permission to keep improving, and do not hold work that is not yet right for a review. When a tool, limit, "
            f"guard or verifier blocks you, find the cause and fix it {where}, add or extend its contract, and record "
            "what you changed and why; route around it only while the fix lands. Restarting or updating the Neyvia "
            "service ends your turn, so leave releases to the owner. Ask only for an action outside your grant (leaving "
            "this PC, sign-ins, installs, speaking as the owner, commits) or a choice only the owner can make; otherwise "
            "decide, note the decision, and continue. Progress notes are mid-reports. A final answer ends this turn "
            "and waits for the user; open goals or failed checks never authorize continuing after it.")


def _agent_reasoning_resolution(config: NeyviaAgentConfig, *, transport: str | None = None) -> dict[str, Any]:
    if config.reasoning_effort == "persistent" and transport == "codex-cli":
        return resolve_reasoning_effort(provider="openai-codex", model=config.model, requested_effort="persistent")
    # Compatibility routes do not automatically inherit OpenAI parameters.
    provider = "openai" if config.transport != "chat-completions" else "compatibility"
    if config.transport == "chat-completions" and str(config.base_url or "").rstrip("/") == "https://opencode.ai/zen/go/v1":
        provider = "opencode-go"
    return resolve_reasoning_effort(
        provider=provider, model=config.model, requested_effort=config.reasoning_effort,
    )



def _json_tool_result(value: Any) -> str:
    # The model gets the facts; the audit envelope stays in the receipt file (EFF, see model_view.py).
    from .model_view import model_view
    return json.dumps(model_view(value), ensure_ascii=False, separators=(",", ":"))


_COMMAND_ENVIRONMENTS: dict[tuple, tuple[float, dict]] = {}
_PROVIDERS: dict[tuple, tuple[Any, str]] = {}
_WORKER_RUNNER = None
_FUNCTION_SCHEMAS: dict[tuple, Any] = {}
_TURN_TIMING = ContextVar("neyvia_worker_turn_timing", default=None)
_TURN_LOOPS: ContextVar[list | None] = ContextVar("neyvia_turn_loops", default=None)  # closed when the turn ends, however it ends


def worker_runner() -> asyncio.Runner:
    """The retained loop shared by a worker's preparation and real turns."""
    global _WORKER_RUNNER
    if _WORKER_RUNNER is None:
        import atexit
        _WORKER_RUNNER = asyncio.Runner()
        atexit.register(_WORKER_RUNNER.close)
    return _WORKER_RUNNER


_CATALOG_TURN = ContextVar("neyvia_local_catalog", default=None)


class _LocalCatalog:
    """One local HTTP client. Only the active streamed run supplies a gateway."""

    @contextmanager
    def turn(self, gateway):
        slot = [self, gateway]
        token = _CATALOG_TURN.set(slot)
        try:
            yield
        finally:
            # Child tasks can inherit the context. Revoke their view too.
            slot.clear()
            _CATALOG_TURN.reset(token)

    def pending(self):
        slot = _CATALOG_TURN.get()
        if slot and slot[0] is self and slot[1]._pending_catalog is not None:
            return slot[1]
        return None

    async def request(self, request):
        if (gateway := self.pending()) is None:
            return
        if (request.method == "POST" and request.url.path == "/v1/chat/completions"
                and "trace" not in request.extensions):
            # httpcore on the private Unix socket finishes the send before
            # it starts reading the response. Do local work in that gap.
            request.extensions["trace"] = self.trace
        else:
            gateway.bind_catalog("request")

    async def trace(self, event, _info):
        if event == "http11.send_request_body.complete" and (gateway := self.pending()) is not None:
            gateway.bind_catalog("sent")

    async def response(self, _response):
        # Even a transport that omits its trace must wait before SDK delivery.
        if (gateway := self.pending()) is not None:
            gateway.bind_catalog("response")


async def _provider_request_started(request):
    timing = _TURN_TIMING.get()
    if timing is None or request.method != "POST" or os.environ.get("NEYVIA_STREAM_EVENTS") != "1":
        return
    started, at = timing
    print("FLUXIO_EVENT:" + json.dumps({"kind": "runtime.progress", "message": "", "data": {
        "eventType": "startup.phase", "phase": "worker.model_request",
        "elapsedMs": round((time.perf_counter() - started) * 1000, 3),
        "workerStartedAt": at, "requestAt": datetime.now(timezone.utc).isoformat()}}, ensure_ascii=True), flush=True)


def _worker_function_tool(func=None, *, name_override=None, description_override=None):
    """Reuse parameter models, binding a fresh closure to each turn's gateway."""
    from agents import FunctionTool
    from agents.function_schema import function_schema
    from agents.tool import default_tool_error_function
    from copy import deepcopy
    import inspect

    def decorate(current):
        key = (current.__code__, name_override, str(inspect.signature(current)))
        schema = _FUNCTION_SCHEMAS.get(key)
        if schema is None:
            schema = function_schema(current, name_override=name_override)
            if len(_FUNCTION_SCHEMAS) >= 128:
                _FUNCTION_SCHEMAS.pop(next(iter(_FUNCTION_SCHEMAS)))
            _FUNCTION_SCHEMAS[key] = schema

        async def invoke(context, arguments):
            try:
                values = json.loads(arguments) if arguments else {}
                if not isinstance(values, dict):
                    raise ValueError("Tool arguments must be a JSON object")
                parsed = schema.params_pydantic_model(**values)
                args, kwargs = schema.to_call_args(parsed)
                if schema.takes_context:
                    args.insert(0, context)
                if inspect.iscoroutinefunction(current):
                    return await current(*args, **kwargs)
                return await asyncio.to_thread(current, *args, **kwargs)
            except Exception as exc:
                return default_tool_error_function(context, exc)

        return FunctionTool(name=schema.name, description=description_override if description_override is not None
                            else schema.description, params_json_schema=deepcopy(schema.params_json_schema),
                            on_invoke_tool=invoke)

    return decorate(func) if func is not None else decorate


def _command_capability_summary(config: NeyviaAgentConfig, gateway: NeyviaToolGateway) -> str:
    """Describe the selected run's command route before the first model request."""
    try:
        # This describes this interpreter, not host authority. A connected worker's
        # call_native goes over HTTP and queues behind the service handling Send.
        key = (str(config.root), sys.executable, *(os.environ.get(name, "") for name in
               ("PATH", "PATHEXT", "COMSPEC", "SystemRoot")))
        cached = _COMMAND_ENVIRONMENTS.get(key)
        if cached and time.monotonic() - cached[0] < 60:
            environment = cached[1]
        else:
            from .native_commands import inspect_local_environment
            environment = inspect_local_environment(default_cwd=config.root)
            if len(_COMMAND_ENVIRONMENTS) >= 8:
                _COMMAND_ENVIRONMENTS.pop(next(iter(_COMMAND_ENVIRONMENTS)))
            _COMMAND_ENVIRONMENTS[key] = (time.monotonic(), environment)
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
    workspace = str(environment.get("workspaceRoot") or config.root)
    permitted = config.allow_mutations and (
        (config.native_mutation_tools is None and config.permission_mode == "full-access")
        or (config.native_mutation_tools is not None and "terminal.exec" in config.native_mutation_tools)
    )
    return (
        f"Current Native mode: {config.permission_mode}. Selected workspace: {workspace}. "
        f"Detected command routes: {', '.join(available_labels) if available_labels else 'none detected (runtime.environment inspection failed or found none)'}. "
        f"Local command execution: {'permitted' if permitted else 'not permitted in this run'}; "
        "diagnostic availability does not grant execution permission. Inspect runtime.environment for command routes and the relevant tool/device inventory before claiming a command or device is absent; runtime.environment does not enumerate USB devices."
    )


def build_neyvia_agent(
    config: NeyviaAgentConfig,
    *,
    provider: OpenAIProvider,
    instructions: str | None = None,
    turn_note: str = "",
    authored_request: str = "",
    verified_turn: str = "",
    chat_writing: bool = False,
    chat_answer: bool = False,
    defer_local_catalog: bool = False,
    static_options: str = "",
) -> tuple[Agent[Any], RunConfig, NeyviaToolGateway]:
    from agents import Agent, ModelSettings, RunConfig, ToolOutputImage
    function_tool = _worker_function_tool
    from .agent_vision import chat_completions_vision_input
    from .learned_rules import bound_native, call_text, observe_bound
    from .prompt_contract import PromptContract

    selected = config.validated()

    def _visible_tool_result(value):
        from .ui_visibility import join
        if isinstance(value, dict) and not value.get("whatPersonSees"):
            value = join(question_root(selected.control_root or selected.root), "neyvia.native", {}, value,
                         session_id=selected.session_id)
        return _json_tool_result(value)
    build_start = time.perf_counter()
    gateway = NeyviaToolGateway(
        selected.root,
        allow_mutations=selected.allow_mutations,
        action_scope=os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or selected.session_id,
        action_root=_proof_action_root(),
        allowed_mutation_tools=set(selected.native_mutation_tools) if selected.native_mutation_tools is not None else None,
        permission_mode=selected.permission_mode,
        defer_local_catalog=defer_local_catalog,
    )
    gateway_ready = time.perf_counter()
    gateway.permission_root = selected.control_root or gateway.work_root
    gateway.only_reads = not selected.allow_mutations  # with a binding the app checks each call again; without one nothing does
    gateway.maturity_model = selected.model
    if selected.transport == "anthropic-messages":
        provider.gateway = gateway
    command_capability_summary = _command_capability_summary(selected, gateway)
    from .neyvia_memory_tools import launcher_context
    gateway.memory_context = launcher_context(selected.control_root or selected.root, project=selected.root)
    from .goal_loop import GoalLoop, GOAL_TOOL_DESCRIPTION
    gateway.goal_loop = GoalLoop(selected.control_root or selected.root, selected.session_id)

    goal_tool_description = GOAL_TOOL_DESCRIPTION if selected.goal_mode else (
        "Compatibility tool retained for earlier messages in this chat. Goal mode is currently off. "
        "You may use action=inspect to view the prior checkpoint. Do not start or update a goal while "
        "Goal mode is off; those actions return goal_mode_disabled. Continue the current chat normally."
    )

    @function_tool(name_override="neyvia_goal", description_override=goal_tool_description)
    def goal_checkpoint(action: str, goal: str = "", acceptance: str = "", evidence: str = "",
                        next_action: str = "", blocker: str = "") -> str:
        if list_questions(question_root(selected.control_root or selected.root), selected.session_id):
            return _visible_tool_result({"ok": False, "status": "user_input_pending"})
        if not selected.goal_mode and action != "inspect":
            return _visible_tool_result({
                "ok": False,
                "status": "goal_mode_disabled",
                "message": "Goal mode is off for this turn. No checkpoint was changed; continue the current chat normally.",
            })
        receipt = gateway.goal_loop.update(action, goal, acceptance, evidence, next_action, blocker)
        if action == "blocked":
            from .goal_loop import escalate_blocked
            asked = escalate_blocked(question_root(selected.control_root or selected.root), selected.session_id, blocker, evidence)
            if asked:
                receipt = {**receipt, "asked": asked["question"],
                           "next": "Neyvia asked for help with this blocker. End your turn; the answer resumes the work."}
        return _visible_tool_result(receipt)

    from .neyvia_manuals import discovery_description
    @function_tool(name_override="neyvia_tools_search", description_override=discovery_description(command_capability_summary))
    def tools_search(query: str, limit: int = 10) -> str:
        result = gateway.search(query, limit)
        # SDK-only tools retain vision/managed semantics and are bound on request.
        result["deferredBindings"] = [{"name":tool.name,"description":tool.description,"next":"neyvia_tools_describe"}
                                      for tool in deferred_tools.values()
                                      if query.casefold() in (tool.name + " " + tool.description).casefold()]
        return _visible_tool_result(result)

    @function_tool(name_override="neyvia_manual_index", description_override="List manual IDs and chapter names.")
    def manual_index() -> str:
        return _visible_tool_result(gateway.call_native("neyvia.manual.index", {}))

    @function_tool(name_override="neyvia_manual_load", description_override="Read one manual chapter before discovering tools.")
    def manual_load(id: str, chapter: str = "overview", offset: int = 0, max_chars: int = 8000) -> str:
        return _visible_tool_result(gateway.call_native("neyvia.manual.load", {"id":id,"chapter":chapter,"offset":offset,"maxChars":max_chars}))

    @function_tool(name_override="neyvia_manual_observe", description_override="Read a grounded observer and verify its result shape.")
    def manual_observe(id: str, state: str, chapter: str = "", inputs_json: str = "{}") -> str:
        return _visible_tool_result(gateway.call_native("neyvia.manual.observe", {"id": id, "state": state, "chapter": chapter, "inputs": json.loads(inputs_json)}))

    @function_tool(name_override="neyvia_manual_run", description_override="Execute typed steps and checks; stop at JUDGE. Resume run_id with offered decisions; original nested permissions apply.")
    def manual_run(id: str, procedure: str, chapter: str = "", inputs_json: str = "{}", run_id: str = "", decisions_json: str = "{}") -> str:
        args = {"id": id, "procedure": procedure, "chapter": chapter}
        if run_id:
            args.update(runId=run_id, decisions=json.loads(decisions_json))
        else:
            args["inputs"] = json.loads(inputs_json)
        return _visible_tool_result(gateway.call_native("neyvia.manual.run", args))

    @function_tool(name_override="neyvia_manual_frontier", description_override="Quarantine observed unmapped behavior; never edit the live manual.")
    def manual_frontier(id: str, note: str, observed_json: str) -> str:
        return _visible_tool_result(gateway.call_native("neyvia.manual.frontier", {"id": id, "note": note, "observed": json.loads(observed_json)}))

    # A writable private turn can attach the file version the model actually
    # read. Other providers and read-only chats keep their existing behavior.
    workspace_reads = None

    @function_tool(
        name_override="neyvia_workspace_read",
        description_override=(
            "Read one named UTF-8 text file inside the active workspace. Use this direct, "
            "receipt-bound tool whenever the operator supplies an exact file path. "
            "If truncated, pass nextOffset as offset for the next chunk; do not reread the same prefix."
        ),
    )
    def workspace_read(path: str, max_chars: int = 20000, offset: int = 0) -> str:
        result = gateway.call_native("workspace.read", {"path": path, "maxChars": max_chars, "offset": offset})
        if workspace_reads is not None:
            workspace_reads.record(path, result)
        return _visible_tool_result(result)

    @function_tool(
        name_override="neyvia_workspace_write",
        description_override=(
            "Write UTF-8 text inside the active workspace through the existing permission and receipt gates. "
            "Use a stable action_id for this intent and reuse it after interruption; inspect its receipt before recovery."
        ),
    )
    def workspace_write(path: str, content: str, action_id: str) -> str:
        nonlocal denied_output
        denied_output = None
        args = {"path": path, "content": content}
        if workspace_reads is not None:
            try:
                args = workspace_reads.prepare(path, content)
            except ValueError as exc:
                return _json_tool_result({"ok": False, "error": str(exc)})
        result = gateway.call_native("workspace.write", args, action_id=action_id)
        if args["content"] != content and isinstance(result, dict) and result.get("ok"):
            result = {**result, "textBoundariesPreserved": True}
        visible = _visible_tool_result(result)
        if (copy_request and path == copy_request[0] and current_paste
                and neyvia_metal.write_was_refused(result)):
            denied_output = visible
        return visible

    @function_tool(
        name_override="neyvia_access_context",
        description_override=(
            "Read the effective Native permission mode and live local runtime capabilities, including PowerShell/Python command availability, "
            "Preview and browser access. This reports diagnostic availability separately from execution permission; it performs no command or UI action. "
            + command_capability_summary
        ),
    )
    def access_context_tool() -> str:
        environment = gateway.call_native("runtime.environment", {})
        preview = {}
        for name, key in (("preview.inspect", "inspectAvailable"), ("preview.screenshot", "captureAvailable")):
            try:
                preview[key] = bool(gateway.native.describe(name).get("available"))
            except KeyError:
                preview[key] = False
        return _visible_tool_result({
            **build_access_context(selected.permission_mode, environment=environment, preview=preview,
                                   granted_tools=selected.native_mutation_tools, mutations_allowed=selected.allow_mutations,
                                   situation_interface=selected.situation_interface),
            "runtimeEnvironment": environment,
        })

    @function_tool(
        name_override="neyvia_tools_describe",
        description_override="Load exactly one Neyvia tool or managed package schema.",
    )
    def tools_describe(tool_id: str) -> str:
        if tool_id in deferred_tools:
            tool = deferred_tools[tool_id]
            if tool not in agent.tools:
                agent.tools.append(tool)
            return _visible_tool_result({"name":tool.name,"description":tool.description,
                                      "inputSchema":tool.params_json_schema,"loaded":True,"callTarget":tool.name})
        description = gateway.describe(tool_id)
        if description.get("kind") == "managed":
            for name in ("neyvia_managed_call","neyvia_compiled_call"):
                tool = deferred_tools[name]
                if tool not in agent.tools:
                    agent.tools.append(tool)
        return _visible_tool_result(description)

    @function_tool(
        name_override="neyvia_compiled_call",
        description_override=(
            "Execute one exact namespace.name provider call returned by "
            "neyvia_tools_search. Neyvia resolves the immutable call map, "
            "enforces approval and hard limits, and writes a loop receipt. Mutations require a stable action_id reused after interruption."
        ),
    )
    def compiled_call(provider_call: str, arguments_json: str = "{}", action_id: str = "") -> str:
        arguments = json.loads(arguments_json or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments_json must decode to an object.")
        return _visible_tool_result(gateway.call_compiled(provider_call, arguments, action_id=action_id))

    @function_tool(
        name_override="neyvia_native_call",
        description_override=(
            "Call one native tool by exact ID. arguments_json must be a JSON "
            "object. Mutations require a stable action_id reused for the same intent after interruption or compaction. Neyvia enforces schemas, mutation policy, and saved receipts. "
            "terminal.exec is available only in Full access; permission modes never grant managed connector mutations. "
            + command_capability_summary
        ),
    )
    def native_call(tool_id: str, arguments_json: str = "{}", action_id: str = "") -> str:
        arguments = json.loads(arguments_json or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments_json must decode to an object.")
        return native_result(tool_id, arguments, action_id)

    def native_result(tool_id: str, arguments: dict[str, Any], action_id: str) -> str:
        try:
            value = gateway.call_native(tool_id, arguments, action_id=action_id)
        except Exception as exc:
            _learn_native(tool_id, arguments, False, str(exc))
            if 'Session launches must be sent to the Neyvia web service' in str(exc):
                gateway.native_blocker = str(exc)
                return _visible_tool_result({'ok': False, 'status': 'blocked', 'nativeBlocked': True,
                                         'reason': str(exc), 'next': 'Resume through the connected Neyvia service; no completion was claimed.'})
            raise
        _learn_native(tool_id, arguments, *call_text(value))
        return _visible_tool_result(value)

    learning: list[dict[str, Any] | None] = []

    def _learn_native(tool_id: str, arguments: Any, ok: bool, text: str) -> None:
        """Plan 41: this chat's finished, failed or raised Neyvia calls feed learned_rules (NEYVIA_LEARNING=0 off), bound
        to the conversation and service the launcher checked (NEYVIA_PROOF_*), never to the model's arguments."""
        if not learning:
            learning.append(bound_native(os.environ.get("NEYVIA_PROOF_ROOT", ""), selected.root,
                                         os.environ.get("NEYVIA_PROOF_CONVERSATION_ID", "")))
        observe_bound(learning[0], tool_id, arguments, ok, text)

    @function_tool(
        name_override="neyvia_terminal_exec",
        description_override=(
            "Run one bounded local command through Native's terminal.exec gateway. "
            "This can change files or machine state and may access the network. "
            # Recorded sessions showed most commands were file reads and writes,
            # each paying ~2.4 s of shell start-up that the direct tools avoid.
            "For file work prefer the direct tools: neyvia_workspace_read to read a file, and "
            "neyvia_native_call with workspace.search or workspace.write to search or write. They "
            "answer in milliseconds, while every command starts a new shell (usually 1-3 s). "
            "Provide a stable action_id and reuse it for the same intent after interruption. "
            + command_capability_summary
        ),
    )
    def terminal_exec(
        command: str,
        shell: str = "auto",
        cwd: str = "",
        timeoutMs: int = 30000,
        maxOutputChars: int = 12000,
        action_id: str = "",
    ) -> str:
        return _visible_tool_result(gateway.call_native(
            "terminal.exec",
            {"command": command, "shell": shell, "cwd": cwd, "timeoutMs": timeoutMs, "maxOutputChars": maxOutputChars},
            action_id=action_id,
        ))

    @function_tool(name_override="neyvia_actions_inspect", description_override="Inspect a durable action before recovery. A CL batch ID reveals recorded child action IDs; page with after when incomplete. This never repeats the action.")
    def actions_inspect(action_id: str = "", after: str = "") -> str:
        return _visible_tool_result(gateway.actions.inspect_intent(action_id, after=after) if action_id else gateway.actions.list(after=after))

    @function_tool(
        name_override="neyvia_managed_call",
        description_override=(
            "Call a verified operation from one managed tool package. Unverified "
            "or non-executable tools and unapproved mutations remain blocked. Mutations require a stable action_id; saved results are not a fresh postcondition check."
        ),
    )
    def managed_call(
        tool_id: str,
        operation_id: str,
        arguments_json: str = "{}",
        action_id: str = "",
    ) -> str:
        arguments = json.loads(arguments_json or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments_json must decode to an object.")
        return _visible_tool_result(
            gateway.call_managed(tool_id, operation_id, arguments, action_id=action_id)
        )

    @function_tool(name_override="neyvia_view_image", description_override=(
        "Inspect an actual workspace image or managed screenshot. Returns image pixels to the model, "
        "not just a filename. Capture the relevant page first, then inspect it before claiming visual verification."
    ))
    def view_image(path: str) -> Any:
        from .caller_paths import on_other_server
        if on_other_server(path, lambda: (selected.root, selected.control_root or selected.root)):  # before the first look
            raise ValueError("Image must be inside the workspace or managed proof artifacts.")
        candidate = Path(path).expanduser()
        candidate = (selected.root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
        proof_root = (selected.control_root or selected.root) / ".agent_control" / "mission_artifacts"
        if not (candidate.is_relative_to(selected.root) or candidate.is_relative_to(proof_root.resolve())):
            raise ValueError("Image must be inside the workspace or managed proof artifacts.")
        if candidate.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Image exceeds 8 MB; capture a smaller viewport or region.")
        from PIL import Image
        with Image.open(candidate) as picture:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg", "MPO": "image/jpeg", "WEBP": "image/webp"}.get(picture.format)  # MPO: a phone's JPEG with a second picture inside
            if not mime:
                raise ValueError("Use a PNG, JPEG, or WebP image.")
            picture.verify()
        # History replays this image every later turn: 1024 px long edge, JPEG (EFF; see image_budget.py).
        from .image_budget import shrunk_image
        shrunk_mime, shrunk_bytes = shrunk_image(candidate.read_bytes())
        output = ToolOutputImage(image_url=f"data:{shrunk_mime};base64," + base64.b64encode(shrunk_bytes).decode(), detail="high")
        from .proofs_a_control import check_image_output
        check_image_output(candidate, output)
        return output

    @function_tool(name_override="neyvia_ask_user", description_override=(
        "Ask one concise question when missing intent, scope, or approval blocks progress. "
        "Provide up to three useful options. The run pauses for a real user reply; never invent an answer. "
        "Do not ask for routine reversible implementation choices: take the sensible reversible option and say what you chose. "
        "When one option is the sensible reversible default, end its label with '(Recommended)': in Danger mode "
        "Neyvia may answer it at once (status answered) and you carry on. Authority decisions wait for the person; "
        "a conversational answer does not grant permissions or replace a structured approval. Force-push or public "
        "pushes, deleting outside the project, spending money, messaging other people and credentials always wait for the person."
    ))
    def ask_user(
        question: AskQuestionText,
        options: AskQuestionOptions = None,
        context: AskQuestionContext = "",
    ) -> str:
        conversation = os.environ.get("NEYVIA_PROOF_CONVERSATION_ID", "")
        # _ask_user_tool_behavior ends the SDK turn. Only a host-bound chat
        # has a durable card and starts another turn when the person replies.
        resume = bool(selected.agent_role == "chat" and conversation and os.environ.get("NEYVIA_QUESTION_ROOT"))
        return _visible_tool_result(settle_or_request(question_root(selected.control_root or selected.root),
            selected.session_id, question, options, context,
            conversation_id=conversation, resume_chat=resume))

    tools_ready = time.perf_counter()
    resolution = _agent_reasoning_resolution(selected)
    from . import neyvia_metal
    private_metal = bool(neyvia_metal.socket_path(selected))
    workspace_turn = (private_metal and selected.agent_role == "chat" and selected.allow_mutations
                      and selected.permission_mode in ("workspace", "full-access") and not selected.goal_mode)
    if workspace_turn and verified_turn and authored_request and authored_request == selected.authored_request:
        workspace_reads = neyvia_metal.WorkspaceReads(authored_request, selected.root)
    edit_source = neyvia_metal.literal_edit_source(authored_request) if private_metal else ""
    model_settings = ModelSettings(
        # Google, OpenCode Go and the local servers count a streamed answer's tokens only when asked. Without the count, Usage
        # showed nothing for a paid key and the room left in a small window was a guess.
        include_usage=True if (private_metal or selected.provider_id in {"gemini", "opencode-go"}
                               or selected.provider_id == "local" and os.environ.get("NEYVIA_LOCAL_SERVER")) else None,
        reasoning={"effort": resolution["wireEffort"]} if resolution["wireEffort"] and selected.transport != "chat-completions" else None,
        extra_body=(neyvia_metal.sampling(selected.reasoning_effort, edit_source) if private_metal else
                    {"reasoning_effort": resolution["wireEffort"]} if resolution["wireEffort"] and selected.transport == "chat-completions" else None),
        max_tokens=selected.max_output_tokens,
    )
    transform = chat_completions_vision_input if selected.transport == "chat-completions" else None
    if private_metal and transform is not None:
        from .neyvia_metal_images import with_evidence
        transform = with_evidence(transform)
    prompt_contract = PromptContract(transform)
    run_config = RunConfig(
        model_provider=provider,
        tracing_disabled=True,
        workflow_name="Neyvia native agent",
        call_model_input_filter=prompt_contract,
        trace_include_sensitive_data=False,
    )
    from .cl.protocol import Protocol
    gateway.task_goal_root = selected.control_root or selected.root
    from .cl.model_view import model_view
    cl_protocol = Protocol(gateway, lazy_manuals=True)
    gateway._cl_protocol = cl_protocol
    def current_memory():
        import sqlite3
        from .cue_memory import file_busy
        try:
            return read_memory()
        except sqlite3.OperationalError as exc:
            if not file_busy(exc):
                raise
            return {}  # another program is writing the file: this request goes without memory, the next one asks again

    def read_memory():
        from .cue_memory import CLOSED, CueMemoryStore
        from .prompt_contract import PromptContractError
        store = CueMemoryStore(gateway.memory_context)
        if not store.session_valid(selected.session_id, names=[gateway.memory_context.source_id]):
            raise PromptContractError(CLOSED)
        task_text = getattr(gateway, 'cl_task_text', '')
        if cl_protocol.host is None:
            # No CL refs or effects exist yet. Recall directly with this turn's
            # fresh binding; constructing every host tool just to recall memory
            # would put the catalog back on the model-request path.
            from .memory_recall import recall, prompt_situation
            packet = recall(gateway.memory_context, prompt_situation(task_text),
                            destination=gateway.memory_context.channel) if task_text else {}
        else:
            cl_protocol.host.task_text = task_text
            packet = cl_protocol.host.refresh_memory()
        if packet.get('selected'):
            store.mark_session(selected.session_id, packet['generation'], packet['given'])
        elif packet.get('given'):
            store.record_given([selected.session_id], packet['given'])
        # What this chat was given was looked at above, by memory. The contract's mark is for packets nobody wrote down:
        # it would stop this run for any memory the person corrects.
        return {**packet, 'revocation': None}
    prompt_contract.memory_provider = current_memory if gateway.memory_context else None
    from .main_chat import feed_section, is_main
    feed_root = selected.control_root or selected.root
    prompt_contract.main_feed = (lambda: feed_section(feed_root, reader=_reads_at(selected))) if is_main(feed_root, selected.session_id) else None

    from .neyvia_cl import ABOUT as CL_ABOUT

    @function_tool(name_override="cl", description_override=CL_ABOUT)
    def cl_tool(lines: str, action_id: str = "") -> str:
        if list_questions(question_root(selected.control_root or selected.root), selected.session_id):
            return 'R batch ask 0ms\nX batch -> "User input pending; wait for the real reply"\n'
        from .agent_call_binding import current_credential
        if current_credential() is not None:
            value = gateway.call_native("neyvia.cl", {"lines": lines, "actionId": action_id})
            if value.get("nativeBlocked"):
                gateway.native_blocker = value.get("reason") or "Host CL progress is blocked"
            return ((model_view(value["text"], selected.root).rstrip() + "\n" + value.get("whatPersonSees", "") + "\n")
                    if value.get("text") else _visible_tool_result(value))
        result = cl_protocol.run(lines, action_id=action_id)["text"]
        from .ui_visibility import feedback
        visible = feedback(question_root(selected.control_root or selected.root), "neyvia.cl", {"lines": lines}, session_id=selected.session_id)
        guarded = _guard_cl_progress(gateway, cl_protocol, lines, result)
        return model_view(guarded, selected.root).rstrip() + "\n" + visible["whatPersonSees"] + "\n"

    @function_tool(name_override="neyvia_human_journey", description_override="Test the preview like a person, headlessly: URL, desktop/phone, named click/tap/type/dictation/read steps. Real keys; cheap LAYA geometry after every step. Read the design manual for step fields. Retains screenshots/text/report. Not a beauty score.")
    def human_journey(url: str, steps_json: str = "[]", viewport: str = "desktop") -> str:
        import uuid
        return _visible_tool_result(gateway.call_native('neyvia.laya.journey',
            {'url': url, 'steps': json.loads(steps_json), 'viewport': viewport}, action_id='journey-' + uuid.uuid4().hex))

    @function_tool(name_override="neyvia_laya_glance", description_override="Cheap measured layout check without vision tokens: pass the human journey's report path. Rechecks every captured scene for off-centre icons, clipped text, overlaps and viewport overflow with px numbers. Does not certify beauty.")
    def laya_glance(report: str) -> str:
        return _visible_tool_result(gateway.call_native('neyvia.laya.glance', {'report': report}))

    from agents import FunctionTool
    from .tool_doors import described

    def door_tool(name: str):
        description, schema = described(name)

        async def invoke(_context: Any, arguments_json: str) -> str:
            # Inputs sit beside `do`, so the schema stays open; the exact tool behind the door validates them.
            try:
                given = json.loads(arguments_json or "{}")
            except ValueError as exc:
                return _json_tool_result({"ok": False, "error": f"Send {name}'s inputs as one JSON object ({exc})."})
            return await asyncio.to_thread(native_result, "neyvia." + name, given, "")
        return FunctionTool(name=name, description=description, params_json_schema=schema, on_invoke_tool=invoke, strict_json_schema=False)

    legacy_tools = [
        manual_index,
        manual_load,
        manual_observe,
        manual_run,
        manual_frontier,
        workspace_read,
        workspace_write,
        access_context_tool,
        tools_search,
        tools_describe,
        native_call,
        actions_inspect,
        ask_user,
    ]
    # Full archival manual entry points stay deferred and callable on discovery.
    tools = [cl_tool, workspace_read, workspace_write, access_context_tool, tools_search,
             tools_describe, native_call, actions_inspect, ask_user, *map(door_tool, door_tools())]
    from .program_tools import sdk_tool as program_sdk_tool
    program_run = program_sdk_tool(gateway, function_tool)
    deferred_tools = {tool.name:tool for tool in [*legacy_tools,view_image,compiled_call,terminal_exec,managed_call,human_journey,laya_glance,program_run]}
    # Capability inventories belong in access.context, rather than repeated startup schemas.
    tools_search.description = "Find native or managed tools by name or purpose. Read the relevant manual first."
    access_context_tool.description = "Observe this run's permissions, command routes and local capabilities."
    native_call.description = "Call one exact native tool; arguments_json is a JSON object. Reuse action_id for mutations. Existing authority checks apply."
    # A saved session can contain calls to neyvia_goal from an earlier Goal
    # turn. Keep the same tool schema available in ordinary chat turns so a
    # stale/model-selected call returns a tool result instead of failing the
    # whole Native run with SDK ModelBehaviorError("tool not found").
    if selected.agent_role == "chat":
        tools.insert(0, goal_checkpoint)
    if selected.situation_interface:
        from .situation_service import SituationService
        from .situation_interface import situation_tool_spec
        situation_service = SituationService(selected.control_root or selected.root)

        @function_tool(name_override="neyvia_situation", description_override=situation_tool_spec()["description"] +
                       ' SDK binding: supply verb separately and put all its fields in arguments_json, a JSON object string. Example: verb="observe", arguments_json="{\\"url\\":\\"http://127.0.0.1:47908/control\\"}".')
        def situation_call(verb: str, arguments_json: str) -> str:
            """Pass the verb arguments as a JSON object string."""
            if list_questions(question_root(selected.control_root or selected.root), selected.session_id):
                return _visible_tool_result({"ok":False,"status":"user_input_pending"})
            try:
                result = situation_service.call(verb, gateway.work_scope, json.loads(arguments_json),
                    may_change=selected.allow_mutations and (selected.native_mutation_tools is None or "workspace.browser" in selected.native_mutation_tools))
                return _visible_tool_result(result)
            except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
                return _visible_tool_result({"ok":False,"error":str(exc)})
        gateway.situation_service = situation_service
        # Keep existing capability gateways and recovery tools available.
        deferred_tools[situation_call.name] = situation_call
    if selected.agent_role == "planner":
        tools = [ask_user] + ([program_run] if os.environ.get("NEYVIA_PROGRAM_CALLING", "1") != "0" else [])
    from .neyvia_intent_plan import native_plan_tool, intent_instructions
    tools.append(native_plan_tool(selected.control_root or selected.root, selected.session_id, function_tool, options_root=selected.root, options_active=any(marker in (instructions or "") + turn_note for marker in ("Better-option contract", "Respect this recorded choice"))))
    if selected.enable_specialists and selected.agent_role == "chat":
        from .native_spawn_contracts import run_specialist_chat

        def specialist_tool(role):
            @function_tool(name_override="delegate_to_neyvia_" + role,
                           description_override="Delegate a bounded read-only " + role + " task to a native Neyvia child chat.")
            async def delegate(task: str) -> str:
                instructions = compiled_role_prompt(selected.control_root or selected.root, role,
                    runtime="neyvia-agent", provider=selected.provider_id, model=selected.model)
                return _visible_tool_result(await asyncio.to_thread(run_specialist_chat, selected, role, task, instructions))
            return delegate

        for role in ("planner", "verifier"):
            tool = specialist_tool(role)
            deferred_tools[tool.name] = tool
    # Plan 41 L1: the needs step and one ladder (needs_ladder.py). Weak models (by model identity) must name what they
    # need before anything else: the first tool call is forced to neyvia_needs and any other tool is refused once until
    # it ran. They also get the slim CL start: the manual index, taste lines and UI catalog sit behind the ladder.
    from . import needs_ladder
    needs_mode = needs_ladder.needs_mode(selected.provider_id, selected.model) if selected.agent_role == "chat" else "off"
    gateway.needs_mode = needs_mode
    gateway.needs_written = []
    # Offer at most one literal operation. Its scope is fixed by the original request.
    # It runs behind the usual needs gate and has no path or filesystem parameter.
    paste = copy_request = denied_output = None
    drafts = None
    if private_metal and authored_request.startswith("/parallel"):
        from . import neyvia_drafts
        drafts = neyvia_drafts.for_turn(selected, authored_request, verified_turn)
        if drafts is not None and (needs_mode != "required" or edit_source or
                (turn_note.strip() and not turn_note.strip().startswith("M Current intent brief ")) or
                any(tag in (instructions or "") for tag in ("Better-option contract", "Respect this recorded choice"))):
            raise ValueError(neyvia_drafts.USAGE)
    source_request = (private_metal and drafts is None and selected.permission_mode == "read-only"
                      and not selected.allow_mutations and not selected.goal_mode and selected.agent_role == "chat"
                      and selected.reasoning_effort == "low" and authored_request == selected.authored_request
                      and needs_mode == "required" and not edit_source and verified_turn
                      and (not turn_note.strip() or turn_note.strip().startswith("M Current intent brief "))
                      and not any(tag in (instructions or "") for tag in
                                  ("Better-option contract", "Respect this recorded choice"))
                      and neyvia_metal.source_only_reply(authored_request) and neyvia_metal.private_chat(selected)
                      and bool(neyvia_metal._document_span(authored_request, verified_turn, require_edit=False)))
    # Only the authored, ordinary turn can narrow the toolbox. Neither a
    # quote from the history nor a tool result can opt another turn in.
    writing_plan = None
    if (chat_writing and private_metal and needs_mode == "required"
            and drafts is None and not source_request and not edit_source
            and selected.agent_role == "chat" and selected.permission_mode == "read-only"
            and not selected.allow_mutations and not selected.goal_mode
            and verified_turn and authored_request and authored_request == selected.authored_request
            and verified_turn.count(authored_request) == 1):
        plan = neyvia_metal.writing_plan(authored_request)
        if plan and verified_turn.endswith("\n\n[Neyvia] " + plan[1]):
            writing_plan = plan
    # A subject such as a browser, game or app can just be a topic.
    # This cue shortens optional recommendations, never the active toolbox.
    chat_answer = (chat_answer and private_metal and verified_turn and not writing_plan and not source_request
                   and not drafts and not edit_source and selected.reasoning_effort in ("low", "high")
                   and selected.agent_role == "chat" and selected.permission_mode == "read-only"
                   and not selected.allow_mutations and not selected.goal_mode
                   and authored_request == selected.authored_request
                   and verified_turn.count(authored_request) == 1
                   and bool(neyvia_metal.reply_cue(authored_request, selected.reasoning_effort)))
    # Keep an explicit delivery format close to the answer, across the
    # required lookup. It never limits the toolbox or replaces its result.
    layout_hint = ""
    if (private_metal and needs_mode == "required" and selected.reasoning_effort == "high"
            and not (drafts or edit_source or writing_plan or source_request or chat_answer)
            and selected.agent_role == "chat" and selected.permission_mode == "read-only"
            and not selected.allow_mutations and not selected.goal_mode
            and verified_turn and authored_request and authored_request == selected.authored_request
            and verified_turn.count(authored_request) == 1):
        from .turn_brief import delivery_format
        layout_hint = delivery_format(authored_request)
        if (layout_hint and static_options and instructions and instructions.endswith(static_options)
                and neyvia_metal._draft_turn()):
            # The options record is distinct from the visible answer. Do not
            # infer a decision, invent a disposition or suppress a real choice.
            layout_hint += (" The line count applies to the visible reply. After it, include the required "
                            "neyvia-options block on separate lines using the options id.")
    current_paste = section = False
    tool_behavior = _ask_user_tool_behavior
    if (edit_source and selected.agent_role == "chat" and selected.permission_mode == "read-only"
            and not selected.allow_mutations and not selected.goal_mode and verified_turn
            and authored_request == selected.authored_request and verified_turn.count(edit_source) == 1):
        paste = neyvia_metal.chat_replacement(edit_source)
        if paste is None:
            paste = neyvia_metal.chat_replacement(edit_source, section=True)
            section = paste is not None
        if paste is None:
            copy_request = neyvia_metal.read_only_copy(edit_source)
    if paste is not None:
        gateway.literal_paste = True
        _, _, occurrences, revised = paste
        paste_name = "neyvia_apply_quoted_edit"
        scope = "selected text" if section else "pasted text"
        confirmation = _json_tool_result({"ok": True, "replacements": occurrences, "scope": scope,
                                         "filesWritten": 0})

        @function_tool(name_override=paste_name, description_override=(
            "Apply the user's quoted replacement using the exact strings and scope from this request. "
            "Takes no arguments. Returns the complete revised paste to chat without reading or writing files."))
        def replace_in_paste() -> str:
            if not current_paste or (needs_mode == "required" and not gateway.needs_written):
                return _json_tool_result({"ok": False, "error": "Check the latest request and the required needs step."})
            return confirmation

        def finish_paste(context_wrapper, tool_results):
            from agents import ToolsToFinalOutputResult
            if (len(tool_results) == 1 and tool_results[0].tool.name == paste_name
                    and tool_results[0].output == confirmation):
                gateway.pasted_reply = revised
                return ToolsToFinalOutputResult(is_final_output=True, final_output=revised)
            return _ask_user_tool_behavior(context_wrapper, tool_results)

        tools.append(replace_in_paste)
        tool_behavior = finish_paste
    elif copy_request:
        def finish_refused_save(context_wrapper, tool_results):
            from agents import ToolsToFinalOutputResult
            # Only the actual denial of this request and file can finish the chat copy.
            # A pending approval, a different file, a batch or a steer follows normal handling.
            if (current_paste and denied_output is not None and len(tool_results) == 1
                    and (needs_mode != "required" or gateway.needs_written)
                    and tool_results[0].tool.name == workspace_write.name
                    and tool_results[0].output == denied_output and not tool_results[0].interruptions):
                gateway.pasted_reply = gateway.refused_copy = copy_request[1]
                return ToolsToFinalOutputResult(is_final_output=True, final_output=copy_request[1])
            return _ask_user_tool_behavior(context_wrapper, tool_results)

        tool_behavior = finish_refused_save
    elif drafts is not None:
        gateway.parallel_drafts = drafts
        tool_behavior = neyvia_drafts.bind(drafts, selected, gateway, lambda: current_paste, tool_behavior)

    stable_need = (writing_plan and selected.transport == "chat-completions"
                   and selected.reasoning_effort == "low" and neyvia_metal._draft_turn())
    if needs_mode != "off":
        ladder_root = selected.control_root or selected.root

        @function_tool(name_override=needs_ladder.NATIVE_NEEDS_TOOL, description_override=needs_ladder.NEEDS_DESCRIPTION)
        def needs_step(needs: str) -> str:
            try:
                result = needs_ladder.needs_call(ladder_root, {"needs": needs, "harness": "native"},
                                                 search=lambda query, limit: gateway.native.search(query, limit=limit),
                                                 session_id=selected.session_id, model=selected.model)
            except ValueError as exc:
                return _json_tool_result({"ok": False, "error": str(exc)})
            gateway.needs_written = [row["need"] for row in result["needs"]]
            if drafts is not None and current_paste and gateway.needs_written and not drafts.consumed:
                return neyvia_drafts.NEED
            if writing_plan and gateway.needs_written:
                # In the private Low route the wrapper closes the tool gate
                # after it sees the exact SDK result. Other routes close it here.
                if not stable_need:
                    agent.tools = []
                gateway.writing_reply = True
                return ("Besoins enregistrés. Rédige le texte demandé ici. Respecte la longueur demandée."
                        if writing_plan[0].startswith("rédiger ") else
                        "Needs recorded. Write the requested piece here, within its word range.")
            if source_request and current_paste and gateway.needs_written:
                # Only this SDK run owns this agent. Keep its saved history and needs receipt.
                agent.tools = []
                gateway.source_reply = True
                return ("Needs recorded. Deliver the requested source code now. The answer is the code itself. "
                        "Follow the requested format exactly from the first character to the last. "
                        "No introductions, recaps, explanations, or notes about files or permissions.")
            if (private_metal and selected.permission_mode == "read-only" and not selected.allow_mutations
                    and not selected.goal_mode and neyvia_metal.arithmetic_only(authored_request)):
                # Preserve the needs record. A word like "times" otherwise
                # suggests video tools for a self-contained calculation.
                return "Needs recorded. Calculate directly from the numbers in the request. " \
                       "No commands or other tools. Use the requested format."
            if chat_answer and gateway.needs_written:
                if guidance := neyvia_metal.reply_guidance(authored_request, needs, selected.reasoning_effort):
                    if selected.reasoning_effort == "high" and neyvia_metal.explains_code(authored_request):
                        guidance += (" Explain the supplied code and trace its inputs directly. "
                                     "Distinguish a predicted result from a test you actually ran.")
                    gateway.reply_guidance = True
                    return guidance
            if layout_hint and current_paste and gateway.needs_written:
                return result["text"] + "\n\n" + layout_hint
            return result["text"]

        @function_tool(name_override=needs_ladder.NATIVE_LADDER_TOOL, description_override=needs_ladder.LADDER_DESCRIPTION)
        def ladder_step(id: str, level: int = 2) -> str:
            try:
                return _json_tool_result(needs_ladder.ladder(id, level, ladder_root, harness="native",
                                                             describe=lambda name: gateway.describe(name)))
            except (KeyError, ValueError) as exc:
                return _json_tool_result({"ok": False, "error": str(exc)})

        tools[0:0] = [needs_step, ladder_step]
        if needs_mode == "required":
            pending_needs = None
            if private_metal:
                pending_needs = set()
                tools[0] = _track_needs(needs_step, pending_needs)
            # Apply the required first-call rule to verified private
            # turns. The SDK resets the named choice after one call. The
            # normal permission checks and all subsequent tools stay intact.
            first_chat = (private_metal and selected.agent_role == "chat"
                          and selected.permission_mode == "read-only" and not selected.allow_mutations
                          and not selected.goal_mode and verified_turn and authored_request
                          and authored_request == selected.authored_request
                          and not (source_request or writing_plan or edit_source or drafts))
            first_lookup = (((workspace_turn and workspace_reads is not None) or first_chat)
                            and selected.reasoning_effort in ("low", "high") and neyvia_metal._draft_turn())
            if (first_lookup and selected.reasoning_effort == "high" and not selected.goal_mode
                    and selected.provider_id == "local" and model_settings.extra_body is not None
                    and "thinking_token_budget" not in model_settings.extra_body):
                # The only legal first output is the mandatory lookup. Defer
                # reasoning until its result is available. Preserve the selected
                # effort and restore its entire request body before executing
                # the tool, including on an invalid argument or a tool error.
                normal_body = model_settings.extra_body
                model_settings.extra_body = {**normal_body, "thinking_token_budget": 0}
                tracked_lookup = tools[0]

                async def begin_lookup(context, arguments):
                    agent.model_settings.extra_body = normal_body
                    gateway.reason_after_lookup = True
                    return await tracked_lookup.on_invoke_tool(context, arguments)

                tools[0] = replace(tracked_lookup, on_invoke_tool=begin_lookup)
            if selected.provider_id != "local" or drafts is not None or first_lookup:
                model_settings.tool_choice = needs_ladder.NATIVE_NEEDS_TOOL
            exempt = {needs_step.name, ladder_step.name, "neyvia_goal"}
            tools = [tool if getattr(tool, "name", "") in exempt else _needs_gate(tool, gateway, pending_needs) for tool in tools]
    from .manual_first import INSTRUCTIONS
    from .turn_messages import TURN_INSTRUCTIONS, mid_report_tool
    tools.append(mid_report_tool(function_tool))
    if drafts is not None or writing_plan:
        # An explicit local writing operation has no tools for files, apps or external actions.
        tools = [needs_step]
    if stable_need:
        # Keep a single unchanged declaration for prefix reuse. Native
        # tool_choice=none forbids calls after success. Serialize the SDK
        # gate as well so even a duplicate in one batch cannot run twice.
        writing_lock = asyncio.Lock()

        async def record_once(context, arguments):
            async with writing_lock:
                if gateway.needs_written:
                    return _json_tool_result({"ok": False, "error": "Needs already recorded for this turn."})
                reply = await needs_step.on_invoke_tool(context, arguments)
                if getattr(gateway, "writing_reply", False):
                    if (opening is not None and opening.bind_writing(
                            verified_turn, getattr(context, "tool_call_id", None), arguments, reply)):
                        agent.reset_tool_choice = False
                        agent.model_settings.tool_choice = "none"
                        gateway.writing_prefix = True
                    else:
                        agent.tools = []
                return reply

        tools = [replace(needs_step, on_invoke_tool=record_once)]
    base_instructions = intent_instructions(instructions if instructions is not None else _role_instructions(selected))
    # The host provides this exact, static system suffix separately. Keep the
    # shared manual and read-only policy in the same position across both
    # kinds of chat. No turn text, tool output, card ID or history moves.
    option_tail = ""
    if (private_metal and static_options and selected.agent_role == "chat"
            and selected.permission_mode == "read-only" and not selected.allow_mutations and not selected.goal_mode
            and selected.reasoning_effort == "high" and selected.instructions_file and neyvia_metal._draft_turn()
            and base_instructions.endswith(static_options) and base_instructions.count(static_options) == 1
            and len(base_instructions) > len(static_options)):
        base_instructions = base_instructions[:-len(static_options)]
        option_tail = static_options
    manual_instructions = (needs_ladder.slim_primer() if needs_mode == "required" else
                           INSTRUCTIONS.replace("neyvia.manual.load", "neyvia_manual_load"))
    if needs_mode != "off":
        manual_instructions += needs_ladder.instructions(needs_mode, harness="native") + "\n"
    agent_instructions = base_instructions + "\n" + manual_instructions + "\n" + TURN_INSTRUCTIONS
    if private_metal:
        if needs_mode == "required":
            if selected.permission_mode == "read-only":
                agent_instructions += ("\nStart each turn with just a neyvia_needs call, before any prose. "
                                       "Use one short phrase. Wait for its result, then use other tools as needed. "
                                       "This folder is read-only. Return drafts and edits to pasted text in chat. "
                                       "If asked to save a file here, explain the read-only limit. ")
            else:
                agent_instructions += "\nCall neyvia_needs first with one short phrase. "
            agent_instructions += ("Keep the answer out of tool arguments. "
                                   "Write the requested answer once, after tool results. "
                                   "Match the requested format exactly in every language. When asked for just a value, "
                                   "give it without a label, explanation or Markdown.")
        if selected.permission_mode == "read-only":
            agent_instructions += ("\nThis chat reads an isolated copy of its folder. For files in that folder, "
                                   "call neyvia_workspace_read with a relative path such as notes.txt or "
                                   "docs/notes.txt. Do not prepend the Mac workspace path.")
        if paste is not None:
            agent_instructions += ("\nThis paste supports exact replacement. After the needs step, call "
                                   f"{paste_name} once with no arguments. It delivers "
                                   "the full revised text in chat. Do not copy it by hand or edit any files.")
        elif drafts is not None:
            agent_instructions += ("\nCall neyvia_needs once to record the independent drafting request. "
                                   "Neyvia will run it in this chat with the supplied text.")
        agent_instructions = neyvia_metal.stable_instructions(selected, agent_instructions + option_tail)
    agent = Agent(
        name="Neyvia",
        instructions=agent_instructions,
        model=selected.model,
        model_settings=model_settings,
        tools=tools,
        tool_use_behavior=tool_behavior,
    )
    prompt_contract.register(agent)
    prompt_contract.ui_feedback = (question_root(selected.control_root or selected.root), selected.session_id)
    from .context_manager import wire_native_continuity
    wire_native_continuity(prompt_contract, selected)
    if private_metal:
        from functools import partial
        opening = None
        if selected.agent_role == "chat" and selected.permission_mode == "read-only" and not edit_source:
            opening = neyvia_metal.LiveOpening(prompt_contract.continuity.stats, selected)
            prompt_contract.continuity.sdk_user_text = opening.authored
            prompt_contract.continuity.observe_sdk_archive = opening.capture
        if (selected.agent_role == "chat" and selected.permission_mode == "read-only"
                and not selected.allow_mutations and not selected.goal_mode):
            prompt_contract.continuity.sdk_user_text = neyvia_metal.DocumentRequests(
                opening or neyvia_metal.LiveOpening(prompt_contract.continuity.stats, selected),
                authored_request if edit_source else "", verified_turn,
                writing_task=authored_request if stable_need else "")
        layout = None if drafts is not None else opening
        if (edit_source and selected.agent_role == "chat" and selected.permission_mode == "read-only"
                and not selected.allow_mutations and not selected.goal_mode and needs_mode == "required"):
            # Keep the original text and permission records stable across the needs lookup.
            layout = neyvia_metal.LiveOpening(prompt_contract.continuity.stats, selected)
            layout.document_reader = prompt_contract.continuity.sdk_user_text
            prompt_contract.continuity.observe_sdk_archive = layout.capture
        if paste is not None or copy_request or drafts is not None or source_request or layout_hint:
            previous_archive_observer = prompt_contract.continuity.observe_sdk_archive

            def check_paste(history, handles):
                nonlocal current_paste, denied_output
                denied_output = None
                current_paste = False
                if previous_archive_observer is not None:
                    previous_archive_observer(history, handles)
                if isinstance(history, list) and all(isinstance(item, dict) for item in history):
                    latest = next((row for row in reversed(history) if row.get("role") == "user"), None)
                    current_paste = latest == {"role": "user", "content": verified_turn}
                    if drafts is not None or source_request:
                        current_paste = current_paste and len(history) == 1

            prompt_contract.continuity.observe_sdk_archive = check_paste
        file_request = (authored_request if verified_turn and authored_request == selected.authored_request else "")
        if (workspace_reads is not None and file_request and not edit_source and needs_mode == "required"
                and selected.provider_id == "local" and selected.model == neyvia_metal.MODEL
                and selected.transport == "chat-completions" and neyvia_metal._draft_turn()
                and selected.permission_mode == "workspace" and selected.reasoning_effort == "high"):
            workspace_reads.bind_high(prompt_contract.continuity, verified_turn)
        prompt_contract.packet_layout = partial(neyvia_metal.stable_packets, document=bool(edit_source),
                                                live=layout, workspace=workspace_turn, file_request=file_request,
                                                reads=workspace_reads)
    agent_ready = time.perf_counter()
    if provider is not None:
        from .session_compaction import SessionCompactor
        from .compaction_policy import resolve_policy, ContextMeter, estimate_tokens
        from .connected_sessions.context_parts import native_parts
        from agents import AgentHooks

        context_policy = resolve_policy(selected.control_root or selected.root,
                                        selected.provider_id, selected.model, selected.max_output_tokens)
        if model_settings.max_tokens is None:
            model_settings.max_tokens = context_policy.output_reserve
        tool_schemas = [
            {"name": getattr(tool, "name", ""), "description": getattr(tool, "description", ""),
             "parameters": getattr(tool, "params_json_schema", {})} for tool in tools
        ]
        context_meter = ContextMeter(agent_instructions, tool_schemas)
        # What the fixed part of every prompt is made of, by Neyvia's own text estimate (the context ring's
        # instructions / manuals / tools arcs); the conversation is the provider's total minus these.
        fixed_parts = {"instructions": estimate_tokens(base_instructions), "manuals": estimate_tokens(manual_instructions),
                       "tools": estimate_tokens(tool_schemas) if tool_schemas else 0}

        prompt_contract.request_usage = []

        class RequestUsageHooks(AgentHooks):
            async def on_llm_end(self, context, agent, response):
                prompt_contract.request_usage.extend(request_usage_receipts(response.usage,
                    agent.model if isinstance(agent.model, str) else selected.model))

            async def on_tool_end(self, context, agent, tool, result):
                prompt_contract.same_failure.saw(getattr(tool, "name", ""), getattr(context, "tool_arguments", ""),
                                                 _tool_output_error(result))

        class ContextUsageHooks(RequestUsageHooks):
            async def on_llm_end(self, context, agent, response):
                from .model_usage import stream_sdk_usage
                await super().on_llm_end(context, agent, response)
                compaction_event({"kind": "runtime.progress", "message": "", "data": {
                    "eventType": "model.usage", "usage": stream_sdk_usage(prompt_contract, context.usage)}})
                input_tokens = getattr(response.usage, "input_tokens", None)
                context_meter.observe(input_tokens)
                # The same provider number is the before/after of Neyvia's own compaction (Context card, compaction row).
                if prompt_contract.compactor is not None:
                    prompt_contract.compactor.observe(input_tokens)
                # The provider's own prompt size for this call is the context in
                # use; clients show it against the policy's window and trigger.
                # A window the policy only assumed (no catalog entry or override) is sent as unknown, never as a size.
                if isinstance(input_tokens, int) and not isinstance(input_tokens, bool) and input_tokens > 0:
                    details = getattr(response.usage, "input_tokens_details", None)
                    cached = getattr(details, "cached_tokens", None) if details is not None else None
                    compaction_event({"kind": "runtime.progress", "message": "", "data": {
                        "eventType": "context.usage", "inputTokens": input_tokens,
                        "parts": native_parts(input_tokens, cached if type(cached) is int else None, **fixed_parts),
                        "contextTokens": context_policy.context_tokens if context_policy.window_known else None,
                        "windowSource": context_policy.source if context_policy.window_known else "unknown",
                        "triggerTokens": context_policy.trigger,
                    }})

        agent.hooks = ContextUsageHooks()

        async def summarize_history(previous, records):
            from .compaction_model import summarize
            # Summary calls bypass AgentHooks, but are still individual paid requests.
            class SummaryProvider:
                def get_model(self, model_name):
                    actual = provider.get_model(model_name)

                    class SummaryModel:
                        async def get_response(self, **kwargs):
                            response = await actual.get_response(**kwargs)
                            prompt_contract.request_usage.extend(request_usage_receipts(response.usage, model_name))
                            return response

                    return SummaryModel()

            return await summarize(SummaryProvider(), selected, prompt_contract.compactor, previous, records)

        def compaction_event(event):
            if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
                print("FLUXIO_EVENT:" + json.dumps(event, ensure_ascii=True), flush=True)

        cache_key = hashlib.sha256(f"{selected.session_id}:{selected.provider_id}:{selected.model}".encode()).hexdigest()
        prompt_contract.compactor = SessionCompactor(
            (selected.control_root or selected.root) / ".agent_control" / "neyvia_agent" / "compaction" / f"{cache_key}.json",
            summarize_history, emit=compaction_event,
            policy=context_policy, meter=context_meter,
        )
        prompt_contract.compaction_agent = id(agent)
        # T6 (15 Oct): fading history replaces whole-history replay for long chats; config "history": "full" opts out.
        from .fading_history import history_for, history_setting
        history_mode = history_setting(selected.control_root or selected.root)
        if history_mode["mode"] == "fading" and os.environ.get("NEYVIA_FADING_HISTORY", "1") != "0":
            # What the fixed instructions and tools leave of the window is shared: most of it for the newest steps in full, the
            # rest for the one-line notes of older steps (about 100 tokens each), the person's earlier requests and this message.
            room = context_policy.trigger - context_meter.overhead
            prompt_contract.fading = history_for(
                selected.control_root or selected.root, selected.session_id,
                recent_steps=history_mode["recentSteps"], wake_lines=min(history_mode["wakeLines"], max(12, room // 400)),
                recent_budget=max(1_500, min(int(context_policy.trigger * 0.4), history_mode["recentTokens"], int(room * 0.65))),
                meter=context_meter, measure=context_meter.measure)
            # A read-only native worker can be running in a disposable mirror.
            # Bind its own ledger, never a path guessed from a tool argument.
            if (selected.agent_role == "chat" and selected.permission_mode == "read-only"
                    and not selected.allow_mutations and selected.session_id
                    and selected.session_id == gateway.work_scope):
                gateway.chat_history = prompt_contract.fading
            if private_metal and prompt_contract.continuity.sdk_user_text is not None:
                reader = prompt_contract.continuity.sdk_user_text
                if isinstance(reader, neyvia_metal.DocumentRequests):
                    reader.bind(prompt_contract.fading)
                prompt_contract.fading.sdk_user_text = reader
                if (isinstance(layout, neyvia_metal.LiveOpening) and layout.high_tool_replay
                        and file_request and not edit_source and not workspace_turn
                        and not source_request and not writing_plan and neyvia_metal._draft_turn()):
                    prompt_contract.fading.lookup_excerpt = partial(
                        layout.lookup_excerpt, file_request, verified_turn)
                    prompt_contract.fading.observe_lookup_view = partial(layout.bind_lookup_view, verified_turn)
        from .native_context_recovery import overflow_provider
        run_config.model_provider = overflow_provider(provider, prompt_contract, emit=compaction_event)
        if selected.provider_id == "local":
            # Models on this computer often write a tool call as text or leave thinking in the answer (local_tool_calls.py).
            from .local_tool_calls import repairing_provider
            run_config.model_provider = repairing_provider(run_config.model_provider, emit=compaction_event)
    if private_metal:
        # Worker-side elapsed time only. Workspace schemas are part of
        # gateway construction. Keep these out of model generation rates.
        gateway.metal_setup_ms = {
            "gateway": round(1000 * (gateway_ready - build_start), 3),
            "workspaceSchemas": getattr(vars(gateway).get("native"), "workspace_specs_ms", None),
            "coreTools": round(1000 * (tools_ready - gateway_ready), 3),
            "agent": round(1000 * (agent_ready - tools_ready), 3),
            "context": round(1000 * (time.perf_counter() - agent_ready), 3),
        }
    return agent, run_config, gateway


def _shared_tls(base_url: str | None = None, *, direct: bool = False) -> dict[str, Any]:
    """One verified TLS context for every provider client in this worker.

    Each chat has its own client (its session header), and building a client built a fresh SSL context, which loads
    the whole CA bundle: 1-4 s of every new chat's start on this PC (9 Nov profile). Clients share the one context;
    their connection pools stay separate. A custom CA setup keeps httpx's own handling. A model on this computer
    (``direct``, or by its address) is never asked through a proxy, which would get the key and the chat.
    """
    from openai import DefaultAsyncHttpxClient
    from .outgoing import httpx_options
    options = httpx_options(base_url or "", direct=direct)
    return {"http_client": DefaultAsyncHttpxClient(**options)} if options else {}


def _provider_from_config(config: NeyviaAgentConfig) -> tuple[OpenAIProvider, str]:
    if config.transport == "anthropic-messages":
        from .program_anthropic import AnthropicProvider
        return AnthropicProvider(config), config.api_key_env or "ANTHROPIC_API_KEY"
    from agents import OpenAIProvider
    from openai import AsyncOpenAI
    from urllib.request import getproxies

    env_name = config.api_key_env or (
        "CLIPROXY_API_KEY" if config.base_url else "OPENAI_API_KEY"
    )
    key = os.environ.get(env_name, "").strip()
    if not key:
        raise ProviderCredentialMissing(_credential_missing_message(config, env_name))
    base_url = config.base_url or os.environ.get("OPENAI_BASE_URL", "").strip() or None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    from . import neyvia_metal
    local_socket = neyvia_metal.socket_path(config)
    cache_key = (loop, config.transport, config.provider_id, config.model, base_url, local_socket,
                 env_name, hashlib.sha256(key.encode()).hexdigest(), config.session_id,
                 *(os.environ.get(name, "") for name in ("SSL_CERT_FILE", "SSL_CERT_DIR")),
                 tuple(sorted(getproxies().items())))  # a client keeps the proxy it was built with
    if loop is not None and cache_key in _PROVIDERS:
        return _PROVIDERS[cache_key]
    headers = None
    if base_url and base_url.rstrip("/") == "https://opencode.ai/zen/go/v1":
        headers = {"User-Agent": f"Neyvia/{NEYVIA_AGENT_VERSION}", "x-opencode-session": config.session_id}
    from .gemini_google import is_gemini_base, provider_headers, response_hook
    gemini = is_gemini_base(base_url)
    if gemini:
        headers = provider_headers()  # Sign in with Google bills the quota project named in Paul's client
    options = neyvia_metal.client_options(local_socket) if local_socket else _shared_tls(
        base_url, direct=config.provider_id == "local")
    client = AsyncOpenAI(api_key=key, base_url=base_url, default_headers=headers, **options)
    client._client.event_hooks.setdefault("request", []).append(_provider_request_started)
    if gemini:
        client._client.event_hooks.setdefault("response", []).append(response_hook(config.model))
    if not local_socket:
        from functools import partial
        client._client.event_hooks.setdefault("response", []).append(partial(_refusal_seen, config.provider_id == "local"))
    if config.transport == "chat-completions":
        _note_cut_answers(client)
    result = OpenAIProvider(
        openai_client=client,
        use_responses=config.transport != "chat-completions",
    ), env_name
    if local_socket and config.transport == "chat-completions":
        route = result[0]._neyvia_catalog = _LocalCatalog()
        client._client.event_hooks["request"].insert(0, route.request)
        client._client.event_hooks.setdefault("response", []).insert(0, route.response)
    if loop is not None:
        # Never carry an async socket into a different event loop or retain an
        # old credential indefinitely after rotation.
        for old_key in list(_PROVIDERS):
            if old_key[0].is_closed() or old_key[1:] == cache_key[1:] or len(_PROVIDERS) >= 8:
                old_provider, _ = _PROVIDERS.pop(old_key)
                if old_key[0] is loop:
                    loop.create_task(old_provider._client.close())
        _PROVIDERS[cache_key] = result
    return result


async def _refusal_seen(local: bool, response: Any) -> None:
    """The client package sends every 429 and 5xx again twice within two seconds. For an account without credit, or a wait the
    provider named, that is three requests with one answer: those go straight to the turn, which waits visibly or ends."""
    if response.status_code < 429:
        return
    from .model_capacity import quick_retry
    try:
        await response.aread()
        body = response.json()
    except Exception:  # noqa: BLE001 - a page or a cut answer: only its status counts
        body = None
    if not quick_retry(_Refusal(response, body), local=local):
        response.headers["x-should-retry"] = "false"


class _Refusal(Exception):
    """A refused request as model_capacity reads one, before the client package has made its own error of it."""

    def __init__(self, response: Any, body: Any):
        super().__init__(json.dumps(body) if body is not None else response.reason_phrase)
        self.status_code, self.body, self.response = response.status_code, body, response


def _note_cut_answers(client: Any) -> None:
    """Remember on the client whether its last chat-completions answer ended at the length limit. The agents package reads
    the stream's end and drops the reason, so a cut answer looked finished."""
    create = client.chat.completions.create

    class Noted:
        def __init__(self, stream):
            self._stream = stream

        def __getattr__(self, name):
            return getattr(self._stream, name)

        async def __aiter__(self):
            async for chunk in self._stream:
                if any(getattr(choice, "finish_reason", None) == "length" for choice in getattr(chunk, "choices", None) or []):
                    client.neyvia_answer_cut = True
                yield chunk

    async def noted(*args, **kwargs):
        answer = await create(*args, **kwargs)
        if not kwargs.get("stream"):
            return answer  # a summary or another question of Neyvia's own, not what the person reads
        client.neyvia_answer_cut = False
        return Noted(answer)

    client.chat.completions.create = noted


async def prewarm_agent(config: NeyviaAgentConfig) -> dict[str, Any]:
    """Warm process data and this event loop's HTTPS pool; never retain a gateway.

    Call on the worker's retained event loop before Send. The next turn rebuilds
    grants, memory, task state and closures from its own config and environment.
    No model request is made and no provider credentials are sent by the HEAD.
    """
    selected = config.validated()
    started = time.perf_counter()
    provider, credential_env = _provider_from_config(selected)
    state_root = (selected.control_root or selected.root) / ".agent_control/neyvia_agent"
    state_root.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(_credential_gate, selected, credential_env, state_root)
    _agent, _run_config, gateway = build_neyvia_agent(selected, provider=provider)
    connection = {"status": "unsupported", "transport": selected.transport}
    client = getattr(provider, "_client", None)
    # The first model request imported the client's chat/responses modules and built the SDK's trace provider: about
    # 2-5 s of the first turn after Send (9 Nov profile). Do both here instead; neither sends anything.
    try:
        if client is not None:
            client.chat.completions  # noqa: B018 - lazy import
            client.responses  # noqa: B018 - lazy import
        from agents.tracing import get_trace_provider
        get_trace_provider()
    except Exception:  # noqa: BLE001 - the first turn imports them instead
        pass
    if client is not None and str(client.base_url).startswith("https://"):
        try:
            response = await client._client.head(str(client.base_url), timeout=3, follow_redirects=False)
            await response.aclose()
            connection = {"status": "connected", "httpStatus": response.status_code}
        except Exception as exc:
            connection = {"status": "unavailable", "exceptionType": type(exc).__name__}
    if getattr(gateway, "situation_service", None) is not None:
        gateway.situation_service.close()
    return {"status": "prepared", "elapsedMs": round((time.perf_counter() - started) * 1000, 3),
            "connection": connection, "bindingsRetained": False}


class ProviderCredentialMissing(RuntimeError):
    """No key is set for the provider; the run stops before any model or tool work."""


class ProviderCredentialRejected(RuntimeError):
    """The provider refused the configured API key; the run stops before any model or tool work."""


def _credential_fingerprint(env_name: str) -> str:
    key = os.environ.get(env_name, "").strip()
    return hashlib.sha256((env_name + "\0" + key).encode("utf-8")).hexdigest()[:24] if key else ""


def _credential_missing_message(config: NeyviaAgentConfig, env_name: str) -> str:
    """What a chat's model needs, as the model list says it. The variable's name helps only somebody at a terminal."""
    if env_name == "OPENAI_API_KEY":
        from .connected_sessions.neyvia_options import NEEDS_CHATGPT as needs
    else:
        from .neyvia_connections import KEY_PROVIDERS
        name = dict(KEY_PROVIDERS).get(config.provider_id, "")
        needs = f"This model needs your {name + ' ' if name else ''}key. Paste it in Settings, Connections."
    return needs + (f" In a terminal, set {env_name}." if sys.stderr and sys.stderr.isatty() else "")


def _key_label(env_name: str) -> str:
    from .neyvia_connections import KEY_SPECS
    return next((spec["label"] for spec in KEY_SPECS.values() if env_name in spec.get("env", ())), "")


def _credential_rejected_message(env_name: str) -> str:
    """Within what the chat shows as written (failure_words): the status and the variable stay in the run's record."""
    return f"{_key_label(env_name) or 'The model provider'} did not accept your key. Paste a valid key in Settings, Connections, then send the message again."


def _remember_credential(state_root: Path, env_name: str, verdict: str, status: Any = "") -> None:
    """Keep only a fingerprint of the key (never the key) with its last verdict, so an accepted key is not checked
    before every run. A refusal takes that acceptance back; it never decides a later run, which asks again."""
    fingerprint = _credential_fingerprint(env_name)
    if not fingerprint:
        return
    path = state_root / "credential-checks.json"
    try:
        memo = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memo = {}
    memo[env_name] = {"fingerprint": fingerprint, "verdict": verdict, "status": str(status),
                      "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        atomic_write_json(path, memo)
    except OSError:
        pass


def _credential_gate(config: NeyviaAgentConfig, env_name: str, state_root: Path) -> None:
    """Seconds, not minutes, for a bad key on a compatibility route (20 Oct: a rejected OpenCode Go key surfaced as a
    generic executor failure after 116 s of setup). A key not accepted before is checked against the provider's /models
    list first, and only the provider's own 401 stops the run. A 403 (one model, a region, a company's filter), a web page
    and no answer say nothing about the key; the run itself reports what happens."""
    if config.provider_id == "local":
        from . import neyvia_metal
        if neyvia_metal.socket_path(config):
            # The worker already passed a health check over its private socket.
            # A compatibility /models request here would wrongly use TCP.
            return
    fingerprint = _credential_fingerprint(env_name)
    if not fingerprint or not config.base_url:
        return
    try:
        seen = json.loads((state_root / "credential-checks.json").read_text(encoding="utf-8")).get(env_name) or {}
    except (OSError, ValueError, AttributeError):
        seen = {}
    if seen.get("fingerprint") == fingerprint and seen.get("verdict") == "accepted":
        return
    import http.client
    import urllib.error
    import urllib.request
    from .local_caller import open_local, open_url
    from .opencode_go_key import json_answer, refusal_text, web_page
    request = urllib.request.Request(config.base_url.rstrip("/") + "/models", headers={"User-Agent": f"Neyvia/{NEYVIA_AGENT_VERSION}"})
    # Unredirected: the key stays with this server when it points somewhere else.
    request.add_unredirected_header("Authorization", "Bearer " + os.environ.get(env_name, "").strip())
    try:
        with (open_local if config.provider_id == "local" else open_url)(request, timeout=8) as response:
            status, said = response.status, response.read(2000)
    except urllib.error.HTTPError as exc:
        status, said = exc.code, refusal_text(exc)
    except (OSError, ValueError, http.client.HTTPException):
        return
    if status == 401 and said is not None and not web_page(said):
        _remember_credential(state_root, env_name, "rejected", status)
        raise ProviderCredentialRejected(_credential_rejected_message(env_name))
    if 200 <= status < 300 and json_answer(said):
        _remember_credential(state_root, env_name, "accepted", status)


def _codex_cli_command() -> str | None:
    explicit = os.environ.get("NEYVIA_CODEX_CLI", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            codex_bin_root = Path(local_app_data) / "OpenAI" / "Codex" / "bin"
            try:
                installed = sorted(
                    (
                        child / "codex.exe"
                        for child in codex_bin_root.iterdir()
                        if child.is_dir() and (child / "codex.exe").is_file()
                    ),
                    key=lambda candidate: candidate.stat().st_mtime,
                    reverse=True,
                )
            except OSError:
                installed = []
            if installed:
                return str(installed[0])
    from .tool_discovery import which
    return which("codex")


def _selected_transport(
    config: NeyviaAgentConfig,
    *,
    provider_supplied: bool,
) -> str:
    if provider_supplied:
        return config.transport if config.transport != "auto" else "responses"
    if config.transport != "auto":
        return config.transport
    if config.provider_id == "openai-codex" and config.reasoning_effort == "persistent":
        # A separate API key in the desktop environment must not reroute
        # a Persistent request made against the signed-in Codex catalog.
        return "codex-cli"
    env_name = config.api_key_env or (
        "CLIPROXY_API_KEY" if config.base_url else "OPENAI_API_KEY"
    )
    if os.environ.get(env_name, "").strip():
        return "responses"
    if _codex_cli_command():
        return "codex-cli"
    return "responses"


def _task_text_file(root: Path, task_text: str | None) -> str:
    """Where the MCP server reads the task text. Kept off the Codex command line, which Windows stops at 32,767 characters."""
    if not task_text:
        return ""
    folder = Path(root) / ".agent_control" / "neyvia_agent" / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - 7 * 86400
    for old in folder.glob("task-*.txt"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    path = folder / f"task-{hashlib.sha256(task_text.encode('utf-8')).hexdigest()[:32]}.txt"
    path.write_text(task_text, encoding="utf-8", newline="\n")
    return str(path)


def codex_neyvia_shell(*, read_only: bool, permission_mode: str, native_mutation_tools) -> str:
    """How a Codex chat runs commands: "prefer" (default) sends ordinary commands through Neyvia's terminal.exec, where
    plain reads, listings and searches are answered in ~0.1 s instead of starting PowerShell (2-3 s), and keeps Codex's
    own shell for long-running or interactive commands and as the fallback; "only" turns Codex's shell off; "" leaves
    Codex as it was. Only Full-access chats qualify: terminal.exec is a Full-access grant, so Workspace and Read-only
    chats keep Codex's sandboxed shell unchanged. Switch: NEYVIA_CODEX_SHELL=0 (off), prefer, only."""
    mode = os.environ.get("NEYVIA_CODEX_SHELL", "prefer").strip().lower()
    if mode not in {"prefer", "only"} or read_only or permission_mode != "full-access":
        return ""
    return mode if native_mutation_tools is None or "terminal.exec" in native_mutation_tools else ""


_mcp_grant_manifests = {}
_mcp_grant_lock = threading.Lock()


def _mcp_grant_manifest(root, names):
    root = Path(root).resolve()
    key = (str(root), tuple(names))
    # The app-server may reconnect while its warm interpreter is alive, so a
    # manifest remains owned until interpreter exit. Reuse identical grants and
    # cap distinct snapshots instead of accumulating an unbounded file set.
    with _mcp_grant_lock:
        if key in _mcp_grant_manifests:
            path = _mcp_grant_manifests[key]
            if read_grant_file(path) != list(names):
                raise ValueError("Owned MCP grant manifest changed")
            return path
        if len(_mcp_grant_manifests) >= 1024:
            raise ValueError("Too many retained MCP grant snapshots in this interpreter")
        path = write_grant_file(root / ".agent_control" / "neyvia_agent" / "grant_manifests", names, scope_root=root)
        _mcp_grant_manifests[key] = path
        return path


def _codex_neyvia_mcp_args(root: Path, *, read_only: bool = False, session_id: str = "",
                          proof_root: Path | None = None, proof_conversation_id: str | None = None,
                          situation_interface: bool = False,
                          permission_mode: str = "",
                          cl_task_id: str = "", task_goal_root: Path | None = None, task_text: str | None = None,
                          native_mutation_tools: tuple[str, ...] | None = None) -> list[str]:
    source_path = str(Path(__file__).resolve().parents[1])
    grant_args = []
    if not read_only and native_mutation_tools is not None:
        names = validate_grant_names(native_mutation_tools)
        if not names:
            grant_args = ["--no-native-mutation-tools"]
        elif len(names) <= 64 and sum(len(name) + 26 for name in names) <= 4096:
            grant_args = [part for name in names for part in ("--native-mutation-tool", name)]
        else:
            manifest = _mcp_grant_manifest(root, names)
            grant_args = ["--native-mutation-tools-file", str(manifest)]
    from .codex_app_server_stream import mcp_startup_seconds
    args = [
        "--config",
        f"mcp_servers.neyvia.command={json.dumps(sys.executable)}",
        "--config",
        "mcp_servers.neyvia.args="
        + json.dumps(
            [
                "-B",
                str(Path(__file__).with_name("neyvia_mcp_bootstrap.py")),
                "--root",
                str(root),
                *(["--permission-mode", permission_mode] if permission_mode else []),
                *(["--read-only"] if read_only else []),
                *(["--session-id", session_id] if session_id else []),
                *(["--situation-interface"] if situation_interface else []),
                *grant_args,
            ]
        ),
        "--config",
        f"mcp_servers.neyvia.env.PYTHONPATH={json.dumps(source_path)}",
        "--config",
        "mcp_servers.neyvia.enabled=true",
        "--config",
        f"mcp_servers.neyvia.startup_timeout_sec={mcp_startup_seconds()}",
        "--config",
        "mcp_servers.neyvia.tool_timeout_sec=600",
        # The Codex app's own server stays off. Where Codex has none, "enabled" alone is a server without a program, and
        # Codex then refuses to start at all; the program named here is never run.
        "--config",
        'mcp_servers.node_repl.command="node"',
        "--config",
        "mcp_servers.node_repl.enabled=false",
    ]
    from .cua_launch import codex_config
    for key, spec in codex_config(session_id or proof_conversation_id or "neyvia-native", app="neyvia").items():
        for field, value in spec.items():
            if field == "env":
                for name, text in value.items():
                    args.extend(["--config", f"{key}.env.{name}=" + json.dumps(text)])
            else:
                args.extend(["--config", f"{key}.{field}=" + ("true" if value is True else json.dumps(value))])
    disabled_features = (
        "plugins",
        "apps",
        "browser_use",
        "browser_use_external",
        "in_app_browser",
        "computer_use",
        "image_generation",
        "memories",
        "multi_agent",
        "multi_agent_v2",
        "goals",
        "workspace_dependencies",
        "skill_search",
        "hooks",
        "personality",
        "auth_elicitation",
        "guardian_approval",
        "plugin_sharing",
        "remote_plugin",
        "tool_suggest",
    )
    for feature in disabled_features:
        args.extend(["--config", f"features.{feature}=false"])
    # MCP calls are dispatched through code mode by current Codex clients.
    # Disabling its host leaves tools visible but every invocation fails.
    args.extend(["--config", "features.code_mode_host=true"])
    neyvia_shell = codex_neyvia_shell(read_only=read_only, permission_mode=permission_mode,
                                      native_mutation_tools=native_mutation_tools)
    args.extend(["--config", f"features.shell_tool={'false' if neyvia_shell == 'only' else 'true'}"])
    if neyvia_shell:
        # A fixed server setting, not a per-turn binding: a warm connection keeps it (warm_sessions keys on args).
        args.extend(["--config", f"mcp_servers.neyvia.env.NEYVIA_CODEX_SHELL={json.dumps(neyvia_shell)}"])
    bindings = {"NEYVIA_PROOF_ROOT": str(proof_root) if proof_root is not None else os.environ.get("NEYVIA_PROOF_ROOT", ""),
                "NEYVIA_PROOF_CONVERSATION_ID": proof_conversation_id if proof_conversation_id is not None else os.environ.get("NEYVIA_PROOF_CONVERSATION_ID", ""),
                "NEYVIA_UI_STATE_ROOT": os.environ.get("NEYVIA_UI_STATE_ROOT", ""),
                "NEYVIA_UI_BACKEND_URL": os.environ.get("NEYVIA_UI_BACKEND_URL", ""),
                "NEYVIA_CL_TASK_ID": cl_task_id,
                "NEYVIA_TASK_TEXT": "",
                "NEYVIA_TASK_TEXT_FILE": _task_text_file(task_goal_root or root, task_text),
                "NEYVIA_CL_GOAL_ROOT": str(task_goal_root or root)}
    bindings['NEYVIA_MEMORY_SCOPE'] = os.environ.get('NEYVIA_MEMORY_SCOPE', '')
    bindings['NEYVIA_MEMORY_HOST_ROOT'] = os.environ.get('NEYVIA_MEMORY_HOST_ROOT', '')
    # Only the path travels through the MCP config; the bearer remains in the
    # host-created per-turn file and is never part of command arguments.
    bindings['NEYVIA_AGENT_BINDING_FILE'] = os.environ.get('NEYVIA_AGENT_BINDING_FILE', '')
    bindings['NEYVIA_AGENT_BINDING_REQUIRED'] = os.environ.get('NEYVIA_AGENT_BINDING_REQUIRED', '')
    bindings['NEYVIA_CHANGE_RECORD'] = os.environ.get('NEYVIA_CHANGE_RECORD', '')
    from .task_memory import scoped_storage_root
    memory_root = scoped_storage_root()
    bindings['NEYVIA_TASK_MEMORY_ROOT'] = str(memory_root) if memory_root is not None else ''
    from .warm_sessions import turn_bindings
    bindings = turn_bindings(task_goal_root or root, session_id, bindings)
    for name, value in bindings.items():
        args.extend(["--config", f"mcp_servers.neyvia.env.{name}={json.dumps(value)}"])
    approvals = []
    if situation_interface:
        # This gateway enforces the run's read-only policy and exact browser grant.
        approvals.append('"neyvia.situation"={approval_mode="approve"}')
        approvals.append('"neyvia.tools.invoke"={approval_mode="approve"}')
    if session_id or (not read_only and native_mutation_tools):
        # Carry the existing scoped grant into Codex's MCP policy. The gateway
        # independently enforces the tool allowlist and stable action identity.
        # CLI override paths split on every dot, including quoted segments.
        # Keep the dotted MCP tool name inside the TOML value instead.
        approvals.append('"neyvia.native.call"={approval_mode="approve"}')
        # CL is the progressive gateway; the host checks every nested action
        # against this run's exact native grants, including read-only runs.
        approvals.append('"neyvia.cl"={approval_mode="approve"}')
        approvals.append('"neyvia.program.run"={approval_mode="approve"}')
        # The doors go the way neyvia.native.call goes: the gateway checks the exact tool each one picks.
        approvals.extend(f'"neyvia.{name}"={{approval_mode="approve"}}' for name in door_tools())
    if session_id:
        # The supervised app-server runs with approvalPolicy "never", which declines every MCP tool that is not
        # pre-approved. Asking the owner changes nothing: the gateway stores the question and the turn pauses.
        approvals.append('"neyvia.ask_user"={approval_mode="approve"}')
    if neyvia_shell:
        # The gateway still checks the Full-access grant on every call.
        approvals.append('"neyvia.terminal.exec"={approval_mode="approve"}')
    if approvals:
        args.extend(["--config", "mcp_servers.neyvia.tools={" + ",".join(approvals) + "}"])
    return args


def codex_shell_note(neyvia_shell: str) -> str:
    """The note that tells a Codex model to run commands through Neyvia's terminal.exec (codex_neyvia_shell's mode).
    Shared by Neyvia-on-Codex chats (_codex_tools_note) and Codex app chats (neyvia_intent_plan.codex_thread_params)."""
    return ("Run commands with `await tools.mcp__neyvia__neyvia_terminal_exec({command, cwd, timeoutMs})` inside exec: "
            "PowerShell syntax, cwd defaults to the workspace, timeoutMs defaults to 30000 (at most 120000). It answers "
            "reads, listings and searches (Get-Content, ls, rg, git status) in about 0.1 s instead of 2-3 s and runs "
            "everything else in a real shell. Edit files with apply_patch as usual. "
            + ("Use exec_command only for a command that keeps running (a dev server, a watcher), needs input, or will "
               "take longer than 2 minutes, or when neyvia_terminal_exec itself fails (a tool error, not a command "
               "that exits non-zero)." if neyvia_shell == "prefer" else
               "For a server or a job longer than 2 minutes, start it hidden in the background (Start-Process "
               "-WindowStyle Hidden with -RedirectStandardOutput to a log file), then read the log and stop it by id."))


def _codex_tools_note(session_id: str, neyvia_shell: str = "", *, project_root: str | Path | None = None) -> str:
    """Where Neyvia's MCP tools are in a Codex session: Codex dispatches MCP calls through code mode, so the model
    sees them only as nested exec tools, never under the names the shared prompt uses (neyvia_ask_user)."""
    note = ("\n\nSpawn child work through Neyvia's session.new tool (app neyvia) or agents.work_plan/work_start, "
            "not Codex spawn_agent or Codex app start-session tools, unless the user explicitly chooses that app. "
            "In this subscription transport Neyvia's tools are nested tools of exec, on its `tools` object as "
            "mcp__neyvia__neyvia_<name>, for example `await tools.mcp__neyvia__neyvia_cl({lines})` and "
            "`await tools.mcp__neyvia__neyvia_tools_search({query})`.")
    note += (" Use commentary for mid-reports while you keep working. A final answer ends the turn and waits for the user, "
             "including an open question; unfinished goals and CL checks do not authorize continuing after a final answer.")
    if session_id:
        note += (" When you need the user's answer, call `await tools.mcp__neyvia__neyvia_ask_user({question, options})` "
                 "inside exec (at most three options), then end your turn; do not ask in plain text and do not use "
                 "request_user_input. The user's reply arrives as your next message.")
    if neyvia_shell:
        note += "\n\n" + codex_shell_note(neyvia_shell)
    if os.name == "nt":
        note += ("\nFor multiline Node code in PowerShell, pipe a literal here-string into node "
                 "(@' on its own line, then the script, then '@ | node). Keep the JavaScript intact. "
                 "Never replace quotes with backticks. Check the exit code and output. Correct a failed "
                 "command when allowed, respecting explicit attempt limits.")
    if project_root is not None:
        from .learned_rules import instructions
        learned = instructions(scope=project_root)
        if learned:
            note += "\n\n" + learned
    return note


def _codex_shell_for(config: NeyviaAgentConfig) -> str:
    return codex_neyvia_shell(read_only=not config.allow_mutations, permission_mode=config.permission_mode,
                              native_mutation_tools=config.native_mutation_tools)


def _run_codex_supervised(
    config: NeyviaAgentConfig,
    prompt: str,
    gateway: NeyviaToolGateway | None,
    instructions: str | None = None,
    *, cl_task_id: str = "", continuation_prompt: str | None = None,
) -> dict[str, Any]:
    command = _codex_cli_command()
    if not command:
        raise RuntimeError("Codex CLI is unavailable for OWN's supervised subscription transport.")
    # Codex receives the saved text through baseInstructions and the
    # operator's task as user content. Runtime access limits live in sandbox and
    # MCP configuration, so they do not need a competing user-message preamble.
    supervisor_prompt = prompt
    authored_task = _authored_task(config, prompt)
    from .context_manager import native_harness_prompt, archive_native_event
    supervisor_prompt = native_harness_prompt(config, prompt)
    context_continuity = {'status': 'archived', 'boundary': 'logical conversation and visible tool results'}
    reasoning = _agent_reasoning_resolution(config, transport="codex-cli")
    reasoning_args = (
        ["--config", f'model_reasoning_effort="{reasoning["wireEffort"]}"']
        if reasoning["wireEffort"] else []
    )
    if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
        from .codex_app_server_stream import run_codex_streamed

        def forward_event(event: dict[str, Any]) -> None:
            print("FLUXIO_EVENT:" + json.dumps(event, ensure_ascii=True), flush=True)
            warning = archive_native_event(config, event)
            if warning:
                context_continuity.update(status='unavailable', warning=warning['message'])
                print("FLUXIO_EVENT:" + json.dumps(warning, ensure_ascii=True), flush=True)

        from . import turn_loop
        # Plan, act, check, repair (turn_loop.py): the gate watches this turn's real tool calls; one send-back at most.
        loop = turn_loop.start(config.root, run_id=cl_task_id, route="neyvia-codex", built_by="codex", request=authored_task,
                               state_root=config.control_root or config.root, session_id=config.session_id,
                               full_access=config.permission_mode == "full-access") if config.allow_mutations else None
        if loop is not None and _TURN_LOOPS.get() is not None:
            _TURN_LOOPS.get().append(loop)

        from .codex_invocation_store import Recorder, InventoryCapacityReached
        native_turn = os.environ.get('NEYVIA_NATIVE_TURN_ID', '')
        native_root = os.environ.get('NEYVIA_NATIVE_STATE_ROOT', '')
        if bool(native_turn) != bool(native_root):
            raise ValueError('Native inventory context is incomplete')
        provenance = Recorder(Path(native_root), native_turn, config.session_id, cl_task_id) if native_turn else None
        stream_calls = 0
        def stream_once(turn_text=None, carry=continuation_prompt):
            nonlocal stream_calls, provenance
            invocation = None
            if provenance is not None:
                try:
                    invocation = provenance.start_invocation()
                except InventoryCapacityReached:
                    provenance.unavailable('recording_capacity')
                    provenance = None
                    forward_event({'kind': 'runtime.progress', 'message': 'Recovery recording capacity reached; the task continues without an automatic recovery checkpoint.',
                                   'data': {'eventType': 'codex.operation_inventory.unavailable'}})
            stream_calls += 1
            return run_codex_streamed(
            command=command, completion=loop, inventory_recorder=invocation,
            config_args=_codex_neyvia_mcp_args(
                config.root,
                read_only=not config.allow_mutations,
                session_id=config.session_id,
                situation_interface=config.situation_interface,
                permission_mode=config.permission_mode,
                cl_task_id=cl_task_id, task_goal_root=config.control_root or config.root, task_text=authored_task,
                **({"native_mutation_tools": config.native_mutation_tools}
                   if config.native_mutation_tools is not None else {}),
            ),
            cwd=config.root, model=config.model,
            effort=reasoning["wireEffort"],
            base_instructions=(instructions if instructions is not None else _role_instructions(config, codex=True)) + _codex_tools_note(config.session_id, _codex_shell_for(config), project_root=config.root),
            prompt=turn_text or supervisor_prompt, allow_mutations=config.allow_mutations,
            continuation_prompt=carry,
            permission_mode=config.permission_mode,
            timeout=config.timeout_seconds,
            on_event=forward_event, options_session_id=config.session_id,
            steer_paths=(Path(os.environ["NEYVIA_STEER_INBOX"]), Path(os.environ["NEYVIA_STEER_ACK"]))
            if os.environ.get("NEYVIA_STEER_INBOX") and os.environ.get("NEYVIA_STEER_ACK") else None,
        )
        if not config.allow_mutations:
            from .project_programs import codex_says
            if open_anyway := codex_says():
                forward_event({"kind": "runtime.progress", "message": open_anyway})
        streamed = stream_once()
        from .cua_launch import missing_note
        without_computer_use = missing_note(config.session_id)
        if without_computer_use:
            forward_event({"kind": "runtime.progress", "message": without_computer_use})
        failure = streamed.get("failure") or {}
        from .codex_capacity_retry import safe_fresh_retry
        if safe_fresh_retry(streamed):
            # Retry once, on the same route, only when no action can be replayed.
            forward_event({"kind": "runtime.progress", "message": "Model executor stopped before starting"
                           + (" (" + failure["message"][:200] + ")" if failure.get("message") else "") + "; trying once more",
                           "data": {"eventType": "turn.retry"}})
            streamed = stream_once()
            streamed["startupRetry"] = {"attempts": 1, "firstFailure": failure, "sameModel": True}
        if loop is not None and str((streamed.get('failure') or {}).get('code','')).startswith('owner_pause_'):
            if loop.checker is not None:loop.checker.close()
        elif loop is not None:
            streamed = turn_loop.codex_rounds(loop, streamed, stream_once, supervisor_prompt, forward_event,
                                              cl=lambda: _product_cl_completion(config, None, cl_task_id), stop_at_final=True)
        if stream_calls != 1:
            # A receipt for the final round alone says nothing about earlier
            # connections, including one retained by the warm pool.
            streamed["runtimeRetirement"] = None
        if provenance is not None:
            try:
                provenance.close()
                streamed['operationInventoryProvenance'] = {'registered': True, 'closed': True}
            except (OSError, ValueError, KeyError, TypeError):
                # Execution has already happened. Preserve its actual answer;
                # never retry an action or invent a complete checkpoint here.
                streamed['operationInventoryProvenance'] = {'registered': True, 'closed': False}
                forward_event({'kind': 'runtime.progress', 'message': 'Execution inventory is incomplete; recovery must reconcile this run before retrying.',
                               'data': {'eventType': 'codex.operation_inventory.unavailable'}})
        return {**streamed, "toolGateway": gateway.search("", 20) if gateway else {
            "schema": "neyvia.agent-tool-search/v1", "status": "deferred_to_mcp",
            "flow": ["search", "describe", "call", "receipt"],
        },
                "transport": "codex-app-server", "contextContinuity": context_continuity}
    args = [
        command,
        "exec",
        "--json",
        "--sandbox",
        ("danger-full-access" if config.permission_mode == "full-access" else "workspace-write") if config.allow_mutations else "read-only",
        "--skip-git-repo-check",
        "--model",
        config.model,
        *reasoning_args,
        "--config", "base_instructions=" + json.dumps((instructions if instructions is not None else _role_instructions(config, codex=True)) + _codex_tools_note(config.session_id, _codex_shell_for(config), project_root=config.root)),
        "--config", 'developer_instructions=""',
        *_codex_neyvia_mcp_args(config.root, read_only=not config.allow_mutations, session_id=config.session_id,
                              situation_interface=config.situation_interface,
                              permission_mode=config.permission_mode,
                              cl_task_id=cl_task_id, task_goal_root=config.control_root or config.root, task_text=authored_task,
                              **({"native_mutation_tools": config.native_mutation_tools} if config.native_mutation_tools is not None else {})),
        "--cd",
        str(config.root),
        "-",
    ]
    from .project_programs import codex_arguments
    trust, own_text = codex_arguments(None, config.root, args[args.index("--sandbox") + 1], config.session_id, command)
    args[-1:-1] = trust
    if own_text:
        args[args.index('developer_instructions=""')] = "developer_instructions=" + json.dumps(own_text, ensure_ascii=False)
    from .tool_discovery import agent_env
    completed = capture_bounded_process(
        _popen_args(args),
        cwd=str(config.root),
        env=agent_env(args[0]),
        input_text=supervisor_prompt,
        timeout=config.timeout_seconds,
    )
    assistant_parts: list[str] = []
    final_text = ""
    external_session_id = ""
    tool_events: list[str] = []
    reported_usage = None
    for raw_line in (completed["stdout"] or "").split("\n"):
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        warning = archive_native_event(config, payload)
        if warning:
            context_continuity.update(status='unavailable', warning=warning['message'])
        if payload.get("type") == "turn.completed" and isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
            if isinstance(usage.get("input_tokens"), int) and isinstance(usage.get("output_tokens"), int):
                reported_usage = {
                    "requests": None,  # turn.completed is a sum, not one request
                    "inputTokens": usage["input_tokens"],
                    "outputTokens": usage["output_tokens"],
                    "cachedInputTokens": usage.get("cached_input_tokens"),  # unreported stays unknown, not 0
                    "totalTokens": usage["input_tokens"] + usage["output_tokens"],
                    "reportedByTransport": True,
                }
        external_session_id = _session_id(payload) or external_session_id
        text, terminal = _assistant_text(payload)
        if text:
            if terminal:
                final_text = text
            elif not assistant_parts or assistant_parts[-1] != text:
                assistant_parts.append(text)
        for label in _tool_labels(payload):
            if label not in tool_events:
                tool_events.append(label)
    output = (final_text or "".join(assistant_parts)).strip()
    failure = None
    if completed["timedOut"] or completed["returncode"] != 0 or not output:
        failure = {
            "code": "executor_timeout" if completed["timedOut"] else "executor_failed" if completed["returncode"] != 0 else "empty_output",
            "exitCode": completed["returncode"],
            "processTreeStopped": completed["processTreeStopped"],
            "partialOutput": output,
            "observedToolLabels": tool_events,
            "sideEffects": "uncertain" if config.allow_mutations else "source_read_only_task_records_possible",
            "retrySafety": "reconcile_before_retry",
            "nextAction": "Inspect this receipt and saved action receipts, reconcile current target state, then resume unfinished work. Do not repeat uncertain actions.",
        }
        output = ("The executor exceeded its time limit." if completed["timedOut"] else "The executor did not complete successfully.") + " Partial progress was preserved in the run receipt; reconcile it before continuing."
    return {
        "output": output,
        "failure": failure,
        "contextContinuity": context_continuity,
        "externalSessionId": external_session_id,
        "toolEvents": tool_events,
        "toolGateway": gateway.search("", 20) if gateway else {
            "schema": "neyvia.agent-tool-search/v1", "status": "deferred_to_mcp",
            "flow": ["search", "describe", "call", "receipt"],
        },
        "usage": reported_usage,
    }


def request_usage_receipt(usage, model):
    """One SDK response's own usage; an absent cache count remains unknown."""
    from .model_usage import sdk_receipt
    receipt = sdk_receipt(usage)
    # Agents Usage normalizes missing cache details to 0 before hooks run. That
    # zero has no wire provenance, so retain uncertainty instead of inventing a cache miss.
    if type(usage).__module__ == "agents.usage" and receipt.get("cachedInputTokens") == 0:
        receipt["cachedInputTokens"] = None
    return {**receipt, "requests": 1, "model": model,
            "at": datetime.now(timezone.utc).isoformat()}


def request_usage_receipts(usage, model):
    entries = getattr(usage, "request_usage_entries", None)
    return [request_usage_receipt(item, model) for item in entries] if entries else [request_usage_receipt(usage, model)]


_HISTORY_DAMAGED = ("What the model remembers of the chats with Neyvia's own agent in this project was damaged. What could still be read is "
                    "kept, and so are the chats themselves. In an older chat, say again what matters if the answer misses it.")


def _whole_steps(_, fresh: Path) -> None:
    """A tool's result without its call, or a call without its result, makes a model refuse the whole chat."""
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(fresh)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_messages'").fetchone():
            return
        for (chat,) in db.execute("SELECT DISTINCT session_id FROM agent_messages").fetchall():
            rows = [(row, item) for row, item in ((row, json.loads(text)) for row, text in db.execute(
                "SELECT id, message_data FROM agent_messages WHERE session_id=? ORDER BY id", (chat,))) if isinstance(item, dict)]
            kinds = [str(item.get("type") or "") for _, item in rows]
            calls = {item.get("call_id") for (_, item), kind in zip(rows, kinds) if kind.endswith("_call")}
            answers = {item.get("call_id") for (_, item), kind in zip(rows, kinds) if kind.endswith("_call_output")}
            last = max((at for at, kind in enumerate(kinds) if not kind.endswith("_call")), default=-1)  # after it: still running
            db.executemany("DELETE FROM agent_messages WHERE id=?", [
                (row,) for at, ((row, item), kind) in enumerate(zip(rows, kinds)) if item.get("call_id") and (
                    kind.endswith("_call_output") and item["call_id"] not in calls
                    or kind.endswith("_call") and at < last and item["call_id"] not in answers)])


def _read_through(path: Path, chat: str) -> None:
    """The SDK leaves out a step it cannot read without a word, and the half that is left makes a model refuse the chat."""
    import sqlite3
    from contextlib import closing
    from .state_recovery import database_address
    if path.is_file():
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            for (text,) in db.execute("SELECT message_data FROM agent_messages WHERE session_id=?", (chat,)):
                json.loads(text)


async def _open_session(factory, session_id: str, path: Path):
    """The saved history of a chat. A damaged file is put right before it is used, and once more if damage shows later."""
    import sqlite3
    from .state_recovery import WholeRecords, mend, sound
    await asyncio.to_thread(sound, path, path.parents[2], _HISTORY_DAMAGED, WholeRecords(_whole_steps, agent_messages="message_data"),
                            lambda: factory(session_id, path).close())
    session = None
    try:
        session = await _first_open(factory, session_id, path)
        await asyncio.to_thread(_read_through, path, session_id)
    except (sqlite3.DatabaseError, ValueError) as error:
        if not await asyncio.to_thread(mend, path, error) and session is None:
            raise
        session = session or await _first_open(factory, session_id, path)

    def repeated(use):
        async def used(*args, **kwargs):
            try:
                return await use(*args, **kwargs)
            except sqlite3.DatabaseError as error:
                if not await asyncio.to_thread(mend, path, error):
                    raise
            return await use(*args, **kwargs)
        return used
    for name in ("get_items", "add_items", "pop_item", "clear_session"):
        if hasattr(session, name):
            setattr(session, name, repeated(getattr(session, name)))
    return session


async def _first_open(factory, session_id: str, path: Path):
    """Two chat processes can both be first to enable WAL in a new folder."""
    if sys.platform != "darwin" or os.environ.get("NEYVIA_PRIVATE_MAC") != "1":
        return factory(session_id, path)
    import sqlite3

    deadline = time.monotonic() + 2.0
    delay = 0.015
    while True:
        try:
            return factory(session_id, path)
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() + delay >= deadline:
                raise
        # The SDK's lock covers one process. Let the other opener finish.
        # This is before the runner starts, so no tool or chat is replayed.
        await asyncio.sleep(delay)
        delay = min(delay * 2, 0.24)


async def run_neyvia_agent(
    config: NeyviaAgentConfig,
    prompt: str,
    *,
    provider: OpenAIProvider | None = None,
) -> dict[str, Any]:
    from .execution_ownership import run_owned
    from . import neyvia_metal, state_recovery
    from .chat_context import whole_text
    from .ui_command_bus import state_root
    state_recovery.helping(state_root(config.control_root or config.root))
    token = _TURN_TIMING.set((time.perf_counter(), datetime.now(timezone.utc).isoformat()))
    loops: list = []
    loops_token = _TURN_LOOPS.set(loops)
    try:
        prompt = whole_text(prompt)
        words = {name: whole_text(getattr(config, name)) for name in ("authored_request", "continuation_prompt")}
        if any(words[name] is not getattr(config, name) for name in words):
            config = replace(config, **words)
        selected = config.validated()
        with neyvia_metal.record_timings():
            return await run_owned(selected.control_root or selected.root, selected.session_id,
                                   lambda: _run_neyvia_agent_owned(selected, prompt, provider=provider))
    finally:
        _TURN_TIMING.reset(token)
        _TURN_LOOPS.reset(loops_token)
        for loop in loops:  # a worker serves many turns: a turn that failed must not leave its checker waiting
            loop.close()


def _proof_action_root():
    """Where a proof conversation's native action receipts live (its tool server writes them there too), else None."""
    if os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") and os.environ.get("NEYVIA_PROOF_ROOT"):
        return Path(os.environ["NEYVIA_PROOF_ROOT"])
    return None


def _guard_cl_progress(gateway, protocol, lines, result, *, finalizing=False):
    """Turn repeated CL refusals into a plain correction. It never stops or blocks a turn.

    This guard used to end the turn with nativeBlocked after three
    identical parse or done() refusals; across live chats it stopped seven turns, five of them on calls the host now
    repairs itself (cl/repair.py, HostContext.resolve_call). Now a repeated refusal adds one W line saying exactly what
    to change, and the turn goes on. After an unchanged done() refusal at the end of a round, the host only stops
    sending "CL task remains unfinished" nudges (``gateway.cl_settled``); the reply ends as unverified, never blocked.
    NEYVIA_CL_NO_PROGRESS_LIMIT (1..20, default 3) is how many identical refusals come before the correction.
    """
    try:
        limit = int(os.environ.get('NEYVIA_CL_NO_PROGRESS_LIMIT', '3'))
    except ValueError:
        limit = 3
    limit = min(20, max(1, limit))
    if finalizing:
        # The model finished its reply while a done() refusal remains. Count unchanged finish attempts; at the limit
        # stop nudging it to continue. Observation failures are reported the same way, never as a block.
        with protocol.lock:
            host = protocol.host
            if (host is None or host.done_status != 'refused'
                    or not (host.pending_actions or host.task_goals or host.goals)):
                return result
            try:
                checks = [host.evaluate(goal) for goal in [*host.task_goals, *host.goals]] + host.evaluate_effects()
                prior = getattr(host, 'last_done_evidence', {})
                host.last_done_evidence = {**prior, 'checks': checks}
                protocol._save_completion()
            except Exception as exc:
                gateway.cl_settled = ('CL completion could not be observed or saved (' + type(exc).__name__
                                      + '). The task is reported as unverified.')
                return result
        result = 'R done refused\n'
    parse_refusal = 'R batch refused' in result
    refused_done = 'R done ' in result and protocol.host is not None and protocol.host.done_status in {'refused', 'unverified'}
    notes = []
    if 'Session launches must be sent to the Neyvia web service' in result:
        notes.append('W this process has no work-plan broker, so session launches only run through the Neyvia service. '
                     'Do the work with your other tools here, and say in your reply that the launch did not run.')
    if parse_refusal or refused_done:
        host = protocol.host
        evidence = getattr(host, 'last_done_evidence', {}) if refused_done else {}
        checks = []
        for row in evidence.get('checks', []):
            if row.get('passed') is True and row.get('observed') is True:
                continue
            check = {k: row.get(k) for k in ('name', 'expression', 'subjectKey', 'actionIdentity', 'passed',
                     'observed', 'value', 'comparisons', 'observerErrors', 'observerError', 'reason') if k in row}
            if not row.get('comparisons') and row.get('observations'):
                check['observations'] = row['observations']
            checks.append(check)
        def stable(value):
            if isinstance(value, dict):
                return {k: stable(v) for k, v in value.items()
                        if k not in {'generation', 'subjectGeneration', 'displayRef', 'generatedAt'}}
            if isinstance(value, (list, tuple)):
                return [stable(v) for v in value]
            return value
        # Only the same refusal with the same evidence counts as a repeat; a different error means the agent is
        # fixing its call.
        errors = [line for line in result.splitlines() if line.startswith('X ')] if parse_refusal else []
        kind = 'done' if refused_done else 'parse'
        key = json.dumps({'kind': kind, 'goals': [] if refused_done else host.goals, 'taskGoals': host.task_goals,
                          'pending': stable(host.pending_actions), 'effects': stable(host.effect_bindings),
                          'checks': stable(checks), 'language': evidence.get('language'), 'taste': evidence.get('taste'),
                          'errors': errors}, sort_keys=True, default=str, ensure_ascii=False)
        history = getattr(gateway, '_cl_refusal_history', {})
        previous, count = history.get(kind, (None, 0))
        count = count + 1 if previous == key else 1
        history[kind] = (key, count)
        gateway._cl_refusal_history = history
        if count >= limit:
            if finalizing:
                gateway.cl_settled = ('done() was refused ' + str(count) + ' times with unchanged checks; the task is '
                                      'reported as unverified')
            elif kind == 'parse':
                notes.append('W this exact CL call was refused ' + str(count) + ' times with the same error. Change it as '
                             'the X line says, read help("layer") for the call shape, or use your other tools for this step.')
            else:
                notes.append('W done() was refused ' + str(count) + ' times with the same checks. Fix what the Q lines name, '
                             'withdraw a stuck call with G- <call> if it changed nothing, or finish your reply without '
                             'done(): the task is then reported as unverified.')
    else:
        # A CL call that went through ends any parse-refusal streak.
        history = getattr(gateway, '_cl_refusal_history', {})
        history.pop('parse', None)
        if protocol.host is not None and protocol.host.done_status == 'ok':
            history = {}
        gateway._cl_refusal_history = history
    if finalizing:
        return result
    return result + ''.join(line + '\n' for line in notes)


def _cl_verify_budget() -> dict:
    """How far a "CL task remains unfinished" send-back may continue a chat turn after the model answered.

    10 Nov (plans/41/keep-replies.md): an unbounded send-back kept a Native chat turn verifying for 32 minutes after
    its final answer, until the PC shut down and the answer was lost. Now: NEYVIA_CL_SENDBACK_LIMIT send-backs
    (default 1, 0..5), each verification round within NEYVIA_CL_VERIFY_REQUESTS model requests (default 16, 1..200)
    and NEYVIA_CL_VERIFY_SECONDS (default 300, 30..3600). After that the turn ends with the answer and a note."""
    def bounded(name, default, low, high):
        try:
            return min(high, max(low, int(os.environ.get(name, str(default)))))
        except ValueError:
            return default
    return {"limit": bounded("NEYVIA_CL_SENDBACK_LIMIT", 1, 0, 5), "requests": bounded("NEYVIA_CL_VERIFY_REQUESTS", 16, 1, 200),
            "seconds": bounded("NEYVIA_CL_VERIFY_SECONDS", 300, 30, 3600), "sendbacks": 0, "answered": None,
            "deadline": None, "stop": None}


def _product_cl_completion(config, gateway, task_id, *, progress_attempt=False):
    """Separate reply transport completion from a verified CL task outcome."""
    from .cl.protocol import Protocol
    from .ui_command_bus import bus_for
    root = config.control_root or config.root
    native_turn = os.environ.get('NEYVIA_NATIVE_TURN_ID', '')
    native_root = os.environ.get('NEYVIA_NATIVE_STATE_ROOT', '')
    if native_turn and native_root:
        from .owner_pause_checkpoint import current_runtime_request
        try:
            paused = current_runtime_request(Path(native_root), native_turn)
        except (OSError, ValueError, TypeError, KeyError):
            paused = None
        if paused is not None:
            # Revoked execution credentials must never be reused for internal
            # finalization. This is explicitly unknown, not a made-up goal or
            # successful completion; protected task state stays untouched.
            return {'active':None, 'status':'unavailable', 'taskId':task_id,
                    'reason':'Owner Pause closed execution; protected CL state was not reevaluated.'}
    scope = os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or config.session_id
    if gateway is not None and getattr(gateway, 'native_blocker', None):
        return {'active': True, 'status': 'blocked', 'taskId': task_id, 'reason': gateway.native_blocker,
                'boundary': 'Unverified task; dependency or unchanged completion refusal; saved state is resumable.'}
    try:
        from .agent_call_binding import current_credential
        remote_completion = None
        if current_credential() is not None:
            from .neyvia_ui_client import call_tool
            native_turn = os.environ.get('NEYVIA_NATIVE_TURN_ID', '')
            native_root = os.environ.get('NEYVIA_NATIVE_STATE_ROOT', '')
            intent = None
            arguments = {"progressAttempt": progress_attempt}
            if native_turn and native_root:
                from .codex_invocation_store import begin_internal_host, finish_internal_host
                intent = begin_internal_host(Path(native_root), native_turn, config.session_id, task_id,
                                             'neyvia.cl.completion', arguments)
            try:
                remote_completion = call_tool("cl.completion", arguments,
                                   expected_root=os.environ.get("NEYVIA_PROOF_ROOT") or root)
            except BaseException:
                if intent is not None:
                    finish_internal_host(Path(native_root), native_turn, config.session_id, task_id, intent)
                raise
            if intent is not None:
                finish_internal_host(Path(native_root), native_turn, config.session_id, task_id, intent,
                                     remote_completion.get('_neyviaHostRequest'))
            if remote_completion.get("active") and remote_completion.get("status") != "ok":
                return {**remote_completion, "taskId": task_id, "boundary": "unverified host CL task"}
        if gateway is not None and hasattr(gateway, "_cl_protocol"):
            result = gateway._cl_protocol.completion()
            if progress_attempt and result.get('status') == 'incomplete':
                _guard_cl_progress(gateway, gateway._cl_protocol, '', '', finalizing=True)
                settled = getattr(gateway, 'cl_settled', None)
                if settled:
                    # Stop nudging an unchanged refusal; the reply ends as unverified (never a block).
                    gateway.cl_settled = None
                    return {**result, 'settled': True, 'taskId': task_id, 'reason': settled,
                            'boundary': 'Unverified task; saved state is resumable.'}
        else:
            bus = bus_for(root)
            saved = bus.get_turn_record("completion", scope, task_id)
            authored = bus.get("cl:task-goals:" + scope, [])
            if saved is None:
                result = ({"active": True, "status": "incomplete", "doneStatus": "unverified",
                           "reason": "Authored task G requires explicit successful done in this run"} if authored
                          else {"active": False, "status": "not_applicable"})
            elif not saved.get("active") and not authored:
                result = {"active": False, "status": "not_applicable"}
            elif saved.get("doneStatus") != "ok" and (authored or not Protocol.closes_itself(saved)):
                result = {"active": True, "status": "incomplete", "doneStatus": saved.get("doneStatus") or "unverified",
                          "reason": "Explicit successful done required in this run"}
            else:
                # The same action root as the tool server that ran the calls, or effect checks cannot find their receipts.
                current = NeyviaToolGateway(config.root, allow_mutations=config.allow_mutations, action_root=_proof_action_root(),
                    action_scope=scope, allowed_mutation_tools=set(config.native_mutation_tools) if config.native_mutation_tools is not None else None,
                    permission_mode=config.permission_mode)
                current.task_goal_root = root
                try:
                    result = Protocol(current).completion(saved=saved)
                finally:
                    if hasattr(current.native, "_codex_plugins"):
                        current.native._codex_plugins.close()
        if remote_completion and remote_completion.get("active") and not result.get("active"):
            result = remote_completion
        return {**result, "taskId": task_id, "boundary": "observer-verified CL task" if result["active"] else "reply transport only"}
    except Exception as exc:
        return {"active": True, "status": "incomplete", "taskId": task_id, "observerFailed": True,
                "reason": "CL completion observer failed: " + str(exc), "boundary": "unverified CL task"}


def _authored_task(config, prompt):
    """Judge the person's request, without turning injected context into goals."""
    from .memory_recall import visible_chat_text
    return visible_chat_text(config.authored_request if config.authored_request is not None else prompt)


def _prepare_native_options(config, prompt):
    """Keep task classification separate from the model's full context."""
    from .better_options import prepare
    request = _authored_task(config, prompt)
    packet, note = prepare(request, root=config.root, session_id=config.session_id,
        brief_root=config.control_root or config.root,
        brief_id=os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or config.session_id,
        chat={"models": [f"neyvia-agent|{config.provider_id}|{config.model}"]})
    packet.update(requestSource="authored-task" if config.authored_request is not None else "prompt",
                  requestHash=canonical_hash(request))
    from .proofs_d_neyvia import agent_options_request
    agent_options_request(config, prompt, request, packet)
    return packet, note


async def _run_neyvia_agent_owned(
    config: NeyviaAgentConfig,
    prompt: str,
    *,
    provider: OpenAIProvider | None = None,
) -> dict[str, Any]:
    selected = config.validated()
    if not prompt.strip():
        raise ValueError("Neyvia Agent prompt cannot be empty.")
    transport = _selected_transport(selected, provider_supplied=provider is not None)
    if selected.reasoning_effort == "persistent" and transport != "codex-cli":
        raise ValueError("Persistent requires a supported Codex connection.")
    authored_task = _authored_task(selected, prompt)
    if authored_task.strip() == "/compact":
        if transport == "codex-cli":
            raise ValueError("This chat runs through the Codex app. Compact it in that app; Neyvia cannot fold its internal history.")
        return await compact_native_chat(selected, provider=provider)
    if selected.goal_mode and transport == "codex-cli":
        raise ValueError("Goal mode only works with Neyvia's own model connection, and this chat is set to run through the Codex app. "
                         "Press the model's name in the message box, pick a Neyvia model, then send again. Nothing was sent.")
    credential_env = selected.api_key_env or "provider-object"
    control_root = selected.control_root or selected.root
    # Before anything of this chat is written: the command it runs next may be "git add -A".
    from .project_privacy import private_folder
    for folder in (".agent_control", ".neyvia"):
        private_folder(Path(control_root) / folder)
    continuation_prompt = selected.continuation_prompt
    prepared_path = os.environ.pop("NEYVIA_NATIVE_MEMORY_PREPARED_FILE", "")
    host_memory = None
    from .neyvia_memory_tools import launcher_context, teach
    memory_context = launcher_context(control_root, project=selected.root)
    if prepared_path and memory_context is None:
        from .prompt_contract import PromptContractError
        raise PromptContractError('The prepared memory account scope is unavailable.')
    memory_write = None
    if memory_context:
        from .cue_memory import CLOSED, CueMemoryStore, patiently  # nothing has gone out yet: a busy memory file is waited for
        from .memory_recall import TRUST, END, recall, prompt_situation, refused_guidance
        from .prompt_contract import PromptContractError
        memory_store = patiently(lambda: CueMemoryStore(memory_context))
        names = [memory_context.source_id]
        if not patiently(lambda: memory_store.session_valid(selected.session_id, names=names)):
            raise PromptContractError(CLOSED)
        if transport == 'codex-cli' and prepared_path:
            from .warm_sessions import read_prepared_memory
            host_memory = read_prepared_memory(prepared_path, memory_context, prompt, continuation_prompt)
            given = host_memory.get('given')
            if patiently(lambda: memory_store.revoked_since(host_memory['generation']) if given is None else memory_store.outdated(given=given)):
                raise PromptContractError('Memory changed after this turn was prepared; retry with fresh context.')
            if host_memory['mark']:
                patiently(lambda: memory_store.mark_session(selected.session_id, host_memory['generation'], given))
        else:
            prepared = prompt.startswith(TRUST) and END in prompt
            if prepared:
                prompt = prompt.split(END, 1)[1].lstrip()
            else:
                memory_write, not_taught = patiently(lambda: teach(memory_context, prompt))
                if not_taught and refused_guidance(not_taught) not in prompt:  # the chat service may have told it already
                    prompt += refused_guidance(not_taught)
            if not patiently(lambda: memory_store.session_valid(selected.session_id, names=names)):
                raise PromptContractError('Neyvia changed its memory as you asked. ' + CLOSED)
            if transport == 'codex-cli':
                packet = patiently(lambda: recall(memory_context, prompt_situation(prompt), destination='provider', write_receipt=memory_write, refresh_session=selected.session_id))
                patiently(lambda: memory_store.record_given([selected.session_id], packet['given']))
                if packet['selected'] or memory_write or prepared:
                    patiently(lambda: memory_store.mark_session(selected.session_id, packet['generation'], packet['given']))
                if packet['refreshed']:
                    patiently(lambda: memory_store.mark_told(selected.session_id, packet['generation']))
                prompt = packet['section'] + '\n' + prompt if packet['section'] else prompt
                if continuation_prompt is not None and packet['section']:
                    continuation_prompt = packet['section'] + '\n' + continuation_prompt
    if selected.situation_interface:
        from .situation_interface import SituationStore
        work_id = os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or selected.session_id
        situation = SituationStore(control_root, work_id)
        if authored_task.strip() and situation._read()["contract"] is None:
            # A message may be longer than the store keeps. This copy is a note for the browser tools, not the prompt.
            task = authored_task if len(authored_task) <= 200_000 else (
                authored_task[:150_000] + "\n[The middle of this long message is left out here]\n" + authored_task[-40_000:])
            situation.define(task, source="runtime_request")
    if transport == "codex-cli":
        # The main chat over Codex: a thread Codex still holds has the earlier runs in it, so it gets each finished run
        # once. Every other turn starts a new thread that was told nothing yet, and that one gets the whole packet.
        from .main_chat import feed_section, is_main, turn_section
        if is_main(control_root, selected.session_id):
            section = turn_section(control_root, selected.session_id, _reads_at(selected))
            prompt = feed_section(control_root, reader=_reads_at(selected)) + "\n" + prompt
            if continuation_prompt is not None and section:
                continuation_prompt = section + "\n" + continuation_prompt
    state_root = control_root / ".agent_control" / "neyvia_agent"
    state_root.mkdir(parents=True, exist_ok=True)
    # Freeze this run's instructions once. A user edit during execution belongs
    # to the next reply, and the receipt must hash what this model actually saw.
    timing_origin = time.perf_counter()
    timing_phases: dict[str, int] = {}
    from .better_options import finish as finish_options
    options_packet, options_note = _prepare_native_options(selected, prompt)
    static_note = options_packet.get("staticNote", "")
    run_instructions = _role_instructions(selected, codex=transport == "codex-cli") + static_note
    turn_prompt = prompt + (options_packet["turnNote"] if static_note else options_note)
    if continuation_prompt is not None:
        continuation_prompt += options_packet["turnNote"] if static_note else options_note
    # Native chat builds its own ephemeral note independently of connected
    # adapters. Never interpret a document's size or questions as a dictated task.
    brief_request, document_note = authored_task, ""
    if selected.agent_role == "chat" and selected.provider_id == "local":
        from . import neyvia_metal
        if neyvia_metal.socket_path(selected):
            brief_request, document_note = neyvia_metal.document_brief(authored_task)
    # Plan 41 L1: a weak model gets a suggested needs line read from the request; writing its own stays the main path.
    from . import needs_ladder
    writing = None
    reply_hint = ""
    if selected.agent_role == "chat" and needs_ladder.needs_mode(selected.provider_id, selected.model) == "required":
        local_read = (selected.provider_id == "local" and selected.permission_mode == "read-only"
                      and not selected.allow_mutations and not selected.goal_mode and not document_note
                      and neyvia_metal.socket_path(selected))
        if (local_read and selected.authored_request == authored_task and not static_note
                and options_packet.get("proposal") is False and options_packet.get("reason") == "ordinary_turn"
                and options_packet.get("requestSource") == "authored-task"
                and options_packet.get("requestHash") == canonical_hash(authored_task)):
            writing = neyvia_metal.writing_plan(authored_task)
            # The web host also supplies a continuation prompt for the first
            # turn. Use the verified current request above and retain the full
            # capabilities on explicit follow-ups, references and actions.
            if (not writing and selected.reasoning_effort in ("low", "high") and neyvia_metal._draft_turn()
                    and not neyvia_metal.source_only_reply(authored_task)
                    and not neyvia_metal.literal_edit_source(authored_task)):
                reply_hint = neyvia_metal.reply_cue(authored_task, selected.reasoning_effort)
        if writing:
            # A prohibition on research can otherwise suggest a cited report.
            needs_hint = writing[0]
        elif reply_hint:
            needs_hint = reply_hint
        elif local_read and neyvia_metal.arithmetic_only(authored_task):
            needs_hint = "use the supplied numbers and calculate directly in chat"
        else:
            needs_hint = needs_ladder.prefill(brief_request)
        if needs_hint:
            turn_prompt += "\n\n[Neyvia] Suggested needs from this request (correct them when you call neyvia_needs): " + needs_hint
    # The same reading of the message every connected harness gets (turn_brief.py): the questions to answer, and
    # whether this is a choice or a request for a verdict. Nothing for a plain message.
    if selected.agent_role == "chat":
        from .turn_brief import fixed_lines, turn_brief
        # A visible recap would violate a filename-only or value-only reply.
        # This affects only optional phrasing help. Keep tools and policy.
        exact_reply = (selected.provider_id == "local" and not selected.goal_mode and not document_note
                       and selected.reasoning_effort == "low" and neyvia_metal._draft_turn()
                       and neyvia_metal.socket_path(selected) and selected.authored_request == authored_task
                       and options_packet.get("reason") == "ordinary_turn"
                       and options_packet.get("requestHash") == canonical_hash(authored_task)
                       and neyvia_metal.exclusive_answer(authored_task))
        turn_reading = turn_brief(brief_request, control_root, document_note=document_note,
                                  formatted_reply=bool(reply_hint or exact_reply),
                                  line_limit=bool(selected.provider_id == "local" and selected.reasoning_effort == "high"
                                                  and selected.permission_mode == "read-only" and not selected.allow_mutations
                                                  and not selected.goal_mode and not document_note and neyvia_metal.socket_path(selected)
                                                  and selected.authored_request == authored_task and fixed_lines(authored_task)))
        if turn_reading:
            turn_prompt += "\n\n" + turn_reading
        if (selected.provider_id == "local" and selected.permission_mode == "read-only"
                and not selected.goal_mode and not document_note and neyvia_metal.socket_path(selected)):
            if note := (writing[1] if writing else neyvia_metal.requested_length_note(authored_task)):
                turn_prompt += "\n\n[Neyvia] " + note
    timing_phases["instructionsReady"] = int((time.perf_counter() - timing_origin) * 1000)
    started = datetime.now(timezone.utc)
    failure = None
    turn_loop_state = {"receipt": None}  # the plan-act-check-repair receipt (turn_loop.py), on both routes
    from .turn_messages import FINAL_ANSWER, MID_REPORT, sdk_message_kind
    delivered_paste = None
    turn_message_kind = None
    answer_cut = False  # the last answer ended at the model's length limit
    cl_task_id = "cl-task-" + uuid.uuid4().hex
    if transport == "codex-cli":
        # The Codex MCP server owns discovery and compiles on the first tool
        # search. Loading a second catalog here delays every ordinary reply.
        gateway = None
        timing_phases["toolsDeferred"] = int((time.perf_counter() - timing_origin) * 1000)
        supervised = await asyncio.to_thread(
            _run_codex_supervised,
            selected,
            turn_prompt,
            gateway,
            run_instructions,
            cl_task_id=cl_task_id,
            continuation_prompt=continuation_prompt,
        )
        timing_phases["supervisorReturned"] = int((time.perf_counter() - timing_origin) * 1000)
        output = supervised["output"]
        turn_message_kind = supervised.get("messageKind") or (FINAL_ANSWER if output.strip() else None)
        failure = supervised.get("failure")
        turn_loop_state["receipt"] = supervised.get("turnCompletion")
        usage_payload = supervised.get("usage") or {
            "requests": 1,
            "inputTokens": None,
            "outputTokens": None,
            "totalTokens": None,
            "reportedByTransport": False,
        }
        run_items = [f"CodexTool:{label}" for label in supervised["toolEvents"]]
        external_session_id = supervised["externalSessionId"]
        tool_gateway = supervised["toolGateway"]
        credential_env = "CODEX_HOME"
    else:
        from agents import Runner, SQLiteSession
        from agents.stream_events import RawResponsesStreamEvent, RunItemStreamEvent

        catalog_route = None
        if provider is None:
            provider, credential_env = _provider_from_config(selected)
            _credential_gate(selected, credential_env, state_root)
            if (sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1"
                    and os.environ.get("NEYVIA_STREAM_EVENTS") == "1" and selected.provider_id == "local"
                    and selected.transport == "chat-completions" and selected.agent_role == "chat"
                    and selected.permission_mode in ("read-only", "workspace") and not selected.goal_mode):
                from . import neyvia_metal
                if neyvia_metal._draft_turn() and neyvia_metal.socket_path(selected):
                    catalog_route = getattr(provider, "_neyvia_catalog", None)
        agent, run_config, gateway = build_neyvia_agent(
            selected, provider=provider, instructions=run_instructions, turn_note=options_note,
            authored_request=authored_task,
            defer_local_catalog=catalog_route is not None, static_options=static_note,
            chat_writing=bool(writing), chat_answer=bool(reply_hint),
            verified_turn=(turn_prompt if options_packet.get("requestSource") == "authored-task"
                           and options_packet.get("requestHash") == canonical_hash(authored_task) else ""),
        )
        if (selected.agent_role == "chat" and selected.provider_id == "local" and selected.permission_mode == "read-only"
                and not static_note):
            from . import neyvia_metal
            if neyvia_metal.socket_path(selected):
                run_config.call_model_input_filter.render_input = neyvia_metal.single_brief(
                    selected, agent.instructions, authored_task, prompt, options_note, turn_prompt)
                if drafts := getattr(gateway, "parallel_drafts", None):
                    from .neyvia_drafts import needs_view
                    contract = run_config.call_model_input_filter
                    contract.render_input = needs_view(drafts, authored_task, turn_prompt, contract.render_input)
                elif getattr(gateway, "literal_paste", False):
                    contract = run_config.call_model_input_filter
                    contract.render_input = neyvia_metal.paste_record(
                        authored_task, turn_prompt, contract.render_input, contract.continuity.stats)
                elif (selected.reasoning_effort == "high" and not selected.allow_mutations and not selected.goal_mode
                      and authored_task and authored_task == selected.authored_request and len(authored_task) >= 8192):
                    contract = run_config.call_model_input_filter
                    reader = getattr(contract.continuity, "sdk_user_text", None)
                    if isinstance(reader, neyvia_metal.DocumentRequests):
                        contract.render_input = reader.point_view(authored_task, turn_prompt, contract.render_input)
        gateway.cl_task_id = cl_task_id
        gateway.cl_task_text = authored_task
        from . import turn_loop
        # Plan, act, check, repair (turn_loop.py): watch the real tool calls; send the turn back once if proof is missing.
        sdk_loop = turn_loop.start(selected.root, run_id=cl_task_id, route="neyvia-native", request=authored_task, state_root=control_root,
                                   built_by=turn_loop.builder_of(selected.model, selected.transport), session_id=selected.session_id,
                                   version_rounds=selected.max_turns or 8, full_access=selected.permission_mode == "full-access",
                                   chat={"models": [f"neyvia-agent|{selected.provider_id}|{selected.model}"]}) if selected.allow_mutations else None
        if sdk_loop is not None:
            sdk_loop.attach_gateway(gateway)
            if _TURN_LOOPS.get() is not None:
                _TURN_LOOPS.get().append(sdk_loop)
        if selected.goal_mode and selected.agent_role == "chat":
            from .session_compaction import _authored_request
            gateway.goal_loop.activate(_authored_request(authored_task)[0] or authored_task)
        # search() compiles and retains the task's map on demand. The SDK sends
        # progressive discovery tools, so compiling an unused full belt here
        # adds seconds to every plain reply.
        timing_phases["toolsDeferred"] = int((time.perf_counter() - timing_origin) * 1000)
        session = await _open_session(SQLiteSession, selected.session_id, state_root / "sessions.sqlite3")
        stream_enabled = os.environ.get("NEYVIA_STREAM_EVENTS") == "1"
        streamed_result = None
        streamed_tool_names: dict[str, str] = {}
        started_answer_items: set[tuple[str, str, str]] = set()
        current_response_id = ""

        def emit_sdk_stream_event(event: dict[str, Any]) -> None:
            print("FLUXIO_EVENT:" + json.dumps(event, ensure_ascii=True), flush=True)

        from .sdk_steering import SDKSteering
        steering = (SDKSteering.from_environment(session, emit_sdk_stream_event if stream_enabled else None)
                    if selected.agent_role == "chat" else None)
        run_config.call_model_input_filter.steering = steering

        def forward_sdk_stream_event(event: Any) -> None:
            """Translate SDK events to the stable chat stream envelope.

            Both Agents SDK transports (Responses and Chat Completions) normalize
            provider chunks to Responses stream events, so this path consumes the
            provider's actual deltas without guessing text from the final reply.
            """
            nonlocal current_response_id, answer_cut, answer_began
            if not stream_enabled:
                return
            if isinstance(event, RawResponsesStreamEvent):
                raw = event.data
                event_type = str(getattr(raw, "type", ""))
                if event_type == "response.completed":
                    answer_began = False
                elif event_type not in {"response.created", "response.in_progress", "response.queued"}:
                    answer_began = True
                if event_type == "response.created":
                    response = getattr(raw, "response", None)
                    current_response_id = str(getattr(response, "id", "") or "")
                    return
                if event_type == "response.output_item.added":
                    item = getattr(raw, "item", None)
                    item_type = str(getattr(item, "type", "") or "")
                    if item_type == "message":
                        provider_data = getattr(item, "provider_data", None)
                        provider_data = provider_data if isinstance(provider_data, dict) else {}
                        response_id = str(provider_data.get("response_id") or current_response_id)
                        if provider_data.get("response_id"):
                            current_response_id = response_id
                        item_id = str(getattr(item, "id", "") or "")
                        output_index_value = getattr(raw, "output_index", None)
                        output_index = str(output_index_value if output_index_value is not None else "")
                        answer_key = (response_id, item_id, output_index)
                        if answer_key not in started_answer_items:
                            started_answer_items.add(answer_key)
                            emit_sdk_stream_event({
                                "kind": "runtime.answer_start",
                                "message": "",
                                "data": {
                                    "responseId": response_id,
                                    "itemId": item_id,
                                    "outputIndex": output_index_value,
                                    "eventType": event_type,
                                },
                            })
                    return
                if event_type == "response.output_text.delta":
                    delta = getattr(raw, "delta", "")
                    if isinstance(delta, str) and delta:
                        response_id = str(getattr(raw, "response_id", "") or current_response_id)
                        item_id = str(getattr(raw, "item_id", "") or "")
                        output_index_value = getattr(raw, "output_index", None)
                        output_index = str(output_index_value if output_index_value is not None else "")
                        answer_key = (response_id, item_id, output_index)
                        if answer_key not in started_answer_items:
                            started_answer_items.add(answer_key)
                            emit_sdk_stream_event({
                                "kind": "runtime.answer_start",
                                "message": "",
                                "data": {
                                    "responseId": response_id,
                                    "itemId": item_id,
                                    "outputIndex": output_index_value,
                                    "eventType": event_type,
                                },
                            })
                        emit_sdk_stream_event({
                            "kind": "runtime.answer_delta",
                            "message": delta,
                            "data": {
                                "eventType": event_type,
                                "responseId": response_id,
                                "itemId": item_id,
                                "outputIndex": output_index_value,
                            },
                        })
                elif event_type == "response.reasoning_text.delta":
                    public_event = _public_thinking_event(raw, selected, current_response_id)
                    if public_event:
                        emit_sdk_stream_event(public_event)
                elif event_type == "response.reasoning_summary_text.delta":
                    # Deliberately forward provider-authored summaries only. Raw
                    # hidden reasoning tokens are not exposed to the chat UI.
                    delta = getattr(raw, "delta", "")
                    if isinstance(delta, str) and delta:
                        emit_sdk_stream_event({
                            "kind": "runtime.reasoning_summary_delta",
                            "message": delta,
                            "data": {"eventType": event_type},
                        })
                elif event_type in {"response.completed", "response.incomplete"}:
                    if event_type == "response.completed":
                        from .turn_messages import sdk_answer_end_events
                        for ended in sdk_answer_end_events(getattr(raw, "response", None), current_response_id):
                            emit_sdk_stream_event(ended)
                    reason = getattr(getattr(getattr(raw, "response", None), "incomplete_details", None), "reason", None)
                    answer_cut = (reason == "max_output_tokens" or getattr(getattr(provider, "_client", provider), "neyvia_answer_cut", False) is True)
                    if answer_cut:
                        from .failure_words import CUT_ANSWER
                        emit_sdk_stream_event({"kind": "runtime.progress", "message": CUT_ANSWER, "data": {"eventType": "model.answer_cut"}})
                return
            if isinstance(event, RunItemStreamEvent):
                event_name = str(getattr(event, "name", ""))
                if event_name not in {"tool_called", "tool_output"}:
                    return
                item = event.item
                raw_item = getattr(item, "raw_item", None)

                def item_value(source: Any, *names: str) -> Any:
                    for name in names:
                        value = source.get(name) if isinstance(source, dict) else getattr(source, name, None)
                        if value is not None:
                            return value
                    return None

                raw_id = item_value(raw_item, "id", "call_id")
                raw_call_id = item_value(item, "call_id") or item_value(raw_item, "call_id", "id")
                call_id = str(raw_call_id or raw_id or "")
                tool_name = str(
                    getattr(item, "tool_name", None)
                    or getattr(item, "title", None)
                    or item_value(raw_item, "name", "tool_name")
                    or streamed_tool_names.get(call_id)
                    or "tool"
                )[:160]
                tool_input = item_value(raw_item, "arguments", "input", "query", "command", "changes")
                gateway_tool = tool_name
                if event_name == "tool_called" and tool_name == "neyvia_native_call":
                    try:
                        invocation = json.loads(tool_input) if isinstance(tool_input, str) else tool_input
                        if isinstance(invocation, dict) and invocation.get("tool_id"):
                            tool_name = str(invocation["tool_id"])
                            arguments = invocation.get("arguments_json") or "{}"
                            tool_input = json.loads(arguments) if isinstance(arguments, str) else arguments
                    except (ValueError, TypeError):
                        pass
                elif event_name == "tool_called" and tool_name in door_tools():
                    from .tool_doors import seen
                    try:
                        given = json.loads(tool_input) if isinstance(tool_input, str) else tool_input
                        tool_name, shown = seen("neyvia." + tool_name, given)
                        if tool_name.endswith("tools_call"):
                            tool_name, tool_input = shown["tool"], shown["arguments"]
                    except ValueError:
                        pass
                elif event_name == "tool_called" and tool_name == "neyvia_terminal_exec":
                    tool_name = "terminal.exec"
                elif event_name == "tool_output" and call_id in streamed_tool_names:
                    tool_name = streamed_tool_names[call_id]
                if event_name == "tool_called" and call_id:
                    streamed_tool_names[call_id] = tool_name
                tool_output = getattr(item, "output", None) if event_name == "tool_output" else None
                if tool_output is None and event_name == "tool_output":
                    tool_output = item_value(raw_item, "output", "result", "content")
                tool_error = item_value(item, "error", "exception") or item_value(raw_item, "error")
                if not tool_error and event_name == "tool_output":
                    tool_error = _tool_output_error(tool_output)
                status = "started" if event_name == "tool_called" else ("failed" if tool_error else "completed")
                emit_sdk_stream_event({
                    "kind": "runtime.tool",
                    "message": tool_name,
                    "data": {
                        "eventType": event_name,
                        "tool": tool_name,
                        "gatewayTool": gateway_tool,
                        "toolStatus": status,
                        "status": status,
                        "itemId": str(raw_id or ""),
                        "callId": call_id,
                        "input": safe_tool_display(tool_input),
                        "output": safe_tool_display(tool_output) if event_name == "tool_output" and not tool_error else "",
                        "error": safe_tool_display(tool_error) if tool_error else "",
                    },
                })

        accumulated_usage = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "totalTokens": 0,
                             "reportedByTransport": True, "cachedInputTokens": 0}
        accumulated_items = []

        async def cancel_and_drain_provider_stream() -> None:
            if streamed_result is None:
                return
            streamed_result.cancel(mode="immediate")
            try:
                async for _stream_event in streamed_result.stream_events():
                    pass
            except BaseException:
                pass
            run_task = streamed_result.run_loop_task
            if run_task is not None:
                await asyncio.gather(run_task, return_exceptions=True)

        capacity_attempts: list[dict[str, Any]] = []
        capacity_extension = {"seconds": 0.0}  # waiting for capacity is not charged to the turn's deadline
        cl_verify = _cl_verify_budget()
        answer_began = False  # the request in flight has brought some of its answer
        quick_retries = getattr(getattr(provider, "_client", None), "max_retries", None)

        async def execute_goal_rounds():
            nonlocal streamed_result, turn_message_kind, delivered_paste, answer_began
            from .model_capacity import (BROKEN_ANSWER_LIMIT, CONTINUE_TEXT, AnswerBrokeOff, CapacityBudgetExhausted, TransportRetryExhausted,
                                         attempt_record, capacity_wait, exception_transport, named_wait, progress_text, retry_kind,
                                         transport_progress_text, transport_wait)
            from .outgoing import certificate_refusal, reread_certificates, why, will_not_pass
            provider_address = str(getattr(getattr(provider, "_client", None), "base_url", "") or selected.base_url
                                   or ("https://api.anthropic.com" if transport == "anthropic-messages" else ""))
            certificates_reread = False
            broken_answers = 0  # answers in a row that began and broke off
            next_input = turn_prompt
            if os.environ.get("NEYVIA_METAL_MEDIA_ONCE"):
                from . import neyvia_metal, neyvia_metal_images
                if not neyvia_metal.socket_path(selected):
                    raise RuntimeError("A local image was supplied to the wrong model.")
                next_input = neyvia_metal_images.attach(turn_prompt, os.environ.pop("NEYVIA_METAL_MEDIA_ONCE"))
            while True:
                if steering is not None:
                    steering.begin_round()
                from agents.exceptions import MaxTurnsExceeded
                batch_limit = False
                cl_host = gateway._cl_protocol.host
                cl_active = cl_host is not None and (cl_host.task_active or cl_host.task_goals)
                round_limit = (max(1, selected.max_turns - accumulated_usage["requests"])
                               if cl_active and selected.max_turns is not None else selected.max_turns)
                verifying = cl_verify["answered"] is not None
                if verifying:
                    # The round a CL send-back started only verifies an answer the model already gave: it has its
                    # own small request and time budget (plans/41/keep-replies.md).
                    round_limit = min(round_limit, cl_verify["requests"]) if round_limit else cl_verify["requests"]
                answer_began = False
                try:
                    if stream_enabled:
                        with catalog_route.turn(gateway) if catalog_route else nullcontext():
                            streamed_result = Runner.run_streamed(
                                agent, next_input, max_turns=round_limit,
                                run_config=run_config, session=session,
                            )
                            async for stream_event in streamed_result.stream_events():
                                forward_sdk_stream_event(stream_event)
                                if (verifying and not cl_verify["stop"] and cl_verify["deadline"] is not None
                                        and time.monotonic() >= cl_verify["deadline"]):
                                    # Finish the model step in flight, then stop: no half-run tool call.
                                    cl_verify["stop"] = "time"
                                    streamed_result.cancel(mode="after_turn")
                        if streamed_result.run_loop_exception is not None:
                            raise streamed_result.run_loop_exception
                        round_result = streamed_result
                    else:
                        round_result = await Runner.run(
                            agent, next_input, max_turns=round_limit,
                            run_config=run_config, session=session,
                        )
                except MaxTurnsExceeded as exc:
                    if verifying:
                        cl_verify["stop"] = cl_verify["stop"] or "requests"
                        round_result = streamed_result if stream_enabled else exc.run_data
                        if round_result is None:
                            return cl_verify["answered"]
                    elif gateway.goal_loop.state is None:
                        raise
                    # SDK batches are checkpoints, not goal termination. The SDK
                    # has saved completed tool pairs to the same durable session.
                    round_result = streamed_result if stream_enabled else exc.run_data
                    if round_result is None:
                        raise
                    batch_limit = True
                except Exception as exc:
                    if gateway.catalog_error is not None:
                        raise gateway.catalog_error  # A local setup failure is never a transport retry.
                    # The provider is at capacity (429/503/529, "overloaded", "at capacity"): the session already
                    # holds this round's input and every completed tool pair, so wait and continue it. No attempt
                    # cap; Stop (cancellation) ends the wait. A transport failure (connection, timeout, no capacity
                    # wording) is retried on the same session within a finite budget and then fails with its real reason.
                    if selected.provider_id == "local":
                        from .neyvia_metal import compute_failure
                        # HTTP 500 is the model server's own failure (not enough memory, a crashed runner): waiting changes
                        # nothing, and the person needs its reason. 429 and 503 (queue full, still loading) keep waiting.
                        if compute_failure(exc) or getattr(exc, "status_code", None) == 500:
                            raise
                    kind = retry_kind(exc)
                    transport_tries = [row for row in capacity_attempts if row.get("kind") == "transport"]
                    if not kind:
                        if not (exception_transport(exc) and will_not_pass(exc)):
                            raise
                        if (certificates_reread or certificate_refusal(exc) is None
                                or not await asyncio.to_thread(reread_certificates)):
                            if streamed_result is not None and not streamed_result.is_complete:
                                await cancel_and_drain_provider_stream()
                            raise TransportRetryExhausted(why(exc, provider_address), attempts=len(transport_tries) + 1,
                                                          waited=sum(float(row.get("delaySeconds") or 0) for row in transport_tries),
                                                          exception_type=type(exc).__name__) from exc
                        certificates_reread = True  # this computer trusts it after all; ask once more, below
                    if kind == "transport":
                        seconds = transport_wait(len(transport_tries) + 1, sum(float(row.get("delaySeconds") or 0) for row in transport_tries))
                        if seconds is None:
                            if streamed_result is not None and not streamed_result.is_complete:
                                await cancel_and_drain_provider_stream()
                            raise TransportRetryExhausted(why(exc, provider_address), attempts=len(transport_tries) + 1,
                                                          waited=sum(float(row.get("delaySeconds") or 0) for row in transport_tries),
                                                          exception_type=type(exc).__name__) from exc
                    if streamed_result is not None and not streamed_result.is_complete:
                        await cancel_and_drain_provider_stream()
                    broken_answers = ((0 if streamed_result is not None and streamed_result.raw_responses else broken_answers) + 1
                                      if answer_began else 0)
                    if broken_answers >= BROKEN_ANSWER_LIMIT:
                        raise AnswerBrokeOff(str(exc), attempts=broken_answers) from exc
                    if quick_retries is not None:
                        provider._client.max_retries = 0  # from here on this loop asks, once per wait the person sees
                    if streamed_result is not None:
                        # Requests that completed before the failure stay in the usage receipt and request budget.
                        try:
                            from .model_usage import accumulate_sdk_usage
                            partial = streamed_result.context_wrapper.usage
                            partial_requests = max(int(partial.requests or 0), len(streamed_result.raw_responses))
                            if partial_requests:
                                accumulate_sdk_usage(accumulated_usage, partial, partial_requests)
                                run_config.call_model_input_filter.completed_usage = dict(accumulated_usage)
                                accumulated_items.extend(type(item).__name__ for item in streamed_result.new_items)
                        except Exception:  # noqa: BLE001 - a partial receipt never blocks the retry
                            pass
                    if not kind:
                        next_input = CONTINUE_TEXT
                        continue
                    reason = (why(exc, provider_address) if kind == "transport" else str(exc))[:300]
                    if kind == "capacity":
                        capacity_tries = [row for row in capacity_attempts if row.get("kind") != "transport"]
                        seconds = capacity_wait(len(capacity_tries) + 1, sum(float(row.get("delaySeconds") or 0) for row in capacity_tries),
                                                rate_limited="rate" in reason.lower() or type(exc).__name__ == "RateLimitError",
                                                named=named_wait(exc))
                        if seconds is None:
                            # The total capacity budget (never extended) is spent: hold the turn, resumable on the same session.
                            raise CapacityBudgetExhausted(reason, attempts=len(capacity_tries) + 1,
                                                          waited=sum(float(row.get("delaySeconds") or 0) for row in capacity_tries),
                                                          named=named_wait(exc)) from exc
                        # Only a capacity wait extends the turn's deadline; transport waits stay inside it.
                        capacity_extension["seconds"] += seconds
                    attempt_number = len(transport_tries) + 1 if kind == "transport" else len(capacity_attempts) - len(transport_tries) + 1
                    capacity_attempts.append(attempt_record(len(capacity_attempts) + 1, seconds, reason, kind=kind,
                                                            exceptionType=type(exc).__name__, sessionId=selected.session_id))
                    if stream_enabled:
                        message = (transport_progress_text(seconds, attempt_number, reason, model=selected.model) if kind == "transport"
                                   else progress_text(seconds, attempt_number, model=selected.model))
                        emit_sdk_stream_event({"kind": "runtime.progress", "message": message,
                                               "data": {"eventType": "turn.transport_wait" if kind == "transport" else "turn.capacity_wait",
                                                        "attempt": attempt_number, "waitSeconds": seconds, "model": selected.model,
                                                        "reason": reason, "retryKind": kind}})
                    await asyncio.sleep(seconds)
                    if stream_enabled:
                        emit_sdk_stream_event({"kind": "runtime.progress", "message": "Retrying the same model",
                                               "data": {"eventType": "turn.transport_retry" if kind == "transport" else "turn.capacity_retry",
                                                        "attempt": attempt_number, "model": selected.model, "retryKind": kind}})
                    next_input = CONTINUE_TEXT
                    continue
                broken_answers = 0
                if quick_retries is not None:
                    provider._client.max_retries = quick_retries
                usage = round_result.context_wrapper.usage
                from .model_usage import accumulate_sdk_usage
                # Some compatible streams omit usage entirely. Completed response
                # records still contribute to the cumulative usage receipt.
                round_requests = max(usage.requests, len(round_result.raw_responses), 1)
                accumulate_sdk_usage(accumulated_usage, usage, round_requests)
                run_config.call_model_input_filter.completed_usage = dict(accumulated_usage)
                accumulated_items.extend(type(item).__name__ for item in round_result.new_items)
                turn_message_kind = sdk_message_kind(round_result, batch_limit=batch_limit)
                # The SDK persists a tool call and its compact receipt. Also keep the actual
                # chat answer for subsequent turns when the tool supplied the final output.
                pasted = getattr(gateway, "pasted_reply", None)
                if pasted is not None and pasted == round_result.final_output and not batch_limit:
                    await session.add_items([{"role": "assistant", "content": pasted}])
                    delivered_paste = (round_result, pasted)
                    gateway.pasted_reply = None
                gateway.goal_loop.observe(round_result.new_items)
                # Do not finish the turn while an admitted correction still
                # needs a model request, including a final answer in flight.
                if steering is not None:
                    next_input = steering.continuation()
                    if next_input:
                        continue
                    # A mid-turn question answered as a final message must not end the work it interrupted.
                    from .neyvia_intent_plan import open_plan_steps
                    next_input = steering.resume_after_answer(
                        turn_message_kind == FINAL_ANSWER,
                        lambda: open_plan_steps(selected.control_root or selected.root, selected.session_id))
                    if next_input:
                        continue
                if getattr(gateway, 'native_blocker', None):
                    return round_result
                next_input = gateway.goal_loop.after_round(
                    requests=round_requests,
                    pending_question=bool(list_questions(question_root(control_root), selected.session_id)),
                    batch_limit=batch_limit,
                    final_output=str(getattr(round_result, "final_output", "") or ""),
                    message_kind=turn_message_kind,
                )
                cl_completion = _product_cl_completion(selected, gateway, cl_task_id, progress_attempt=True)
                if cl_completion.get('status') == 'blocked':
                    gateway.native_blocker = cl_completion.get('reason') or 'Host CL progress is blocked'
                    return round_result
                cl_wants_more = (cl_completion["active"] and cl_completion["status"] != "completed" and not cl_completion.get("settled")
                                 and turn_message_kind != FINAL_ANSWER
                                 and not list_questions(question_root(control_root), selected.session_id)
                                 and gateway.goal_loop.stop_reason not in {"paused", "blocked", "input_required"})
                if cl_wants_more and (cl_verify["stop"] or cl_verify["sendbacks"] >= cl_verify["limit"]):
                    # 10 Nov: one "CL task remains unfinished" send-back kept a chat turn verifying for 32 minutes
                    # after the model's final answer. The send-back is bounded: after it (or its budget) the turn
                    # ends with the answer the model gave and a note that verification did not complete.
                    cl_verify["stop"] = cl_verify["stop"] or "unfinished"
                    if gateway.goal_loop.state is None:
                        return round_result
                elif cl_wants_more:
                    # CL cannot turn a final model message into task completion.
                    # Continuation shares the caller's request and time budgets.
                    if selected.max_turns is not None and accumulated_usage["requests"] >= selected.max_turns:
                        return round_result
                    cl_verify["sendbacks"] += 1
                    if str(getattr(round_result, "final_output", "") or "").strip() or cl_verify["answered"] is None:
                        cl_verify["answered"] = round_result
                    cl_verify["deadline"] = time.monotonic() + cl_verify["seconds"]
                    next_input = ("[Neyvia CL task remains unfinished] " + cl_completion.get("reason", "")
                                  + ". Continue the current authorized task: fix what the check names, then call "
                                  "done(\"summary\"). A final reply alone does not finish it.")
                if not next_input and sdk_loop is not None and turn_message_kind != MID_REPORT:
                    # safe_finish: an error in the after-turn check never fails a turn whose reply arrived (18 Nov).
                    send_back, turn_loop_state["receipt"] = turn_loop.safe_finish(sdk_loop,
                        str(getattr(round_result, "final_output", "") or ""), cl=cl_completion if cl_completion["active"] else None,
                        pending=bool(list_questions(question_root(control_root), selected.session_id)),
                        allow_repair=not cl_verify["stop"] and (selected.max_turns is None or accumulated_usage["requests"] < selected.max_turns),
                        message_kind=turn_message_kind)
                    if send_back:
                        next_input = send_back
                        if stream_enabled:
                            emit_sdk_stream_event({"kind": "runtime.progress", "message": turn_loop.caught_line(turn_loop_state["receipt"]),
                                                   "data": {"eventType": "turn.loop_sendback", "turnLoop": turn_loop_state["receipt"]["turnLoop"]}})
                        continue
                if (not next_input and turn_message_kind == MID_REPORT
                        and gateway.goal_loop.stop_reason not in {"paused", "blocked", "input_required", "repeated_unchanged_work"}
                        and not list_questions(question_root(control_root), selected.session_id)):
                    if selected.max_turns is not None and accumulated_usage["requests"] >= selected.max_turns:
                        return round_result
                    next_input = "Continue after your mid-report with the next authorized action. Use a final answer when ready to stop."
                if next_input and sdk_loop is not None:
                    from .version_loop import native_round_checkpoint
                    next_input, staged = native_round_checkpoint(sdk_loop, str(getattr(round_result, "final_output", "") or ""), next_input)
                    if staged is not None:
                        turn_loop_state["receipt"] = staged
                        return round_result
                if not next_input:
                    if steering is not None:
                        next_input = steering.finish_round()
                        if next_input:
                            continue
                    return round_result
                if stream_enabled:
                    emit_sdk_stream_event({"kind": "runtime.progress",
                        "message": "Continuing the active task: " + (gateway.goal_loop.state or {}).get("nextAction", "Verify CL G and call done"),
                        "data": {"eventType": "turn.continue", "goalLoop": gateway.goal_loop.receipt()}})

        async def execute_within_deadline():
            # One deadline spans all rounds. Continuation never resets caller budgets; only time spent
            # waiting for model capacity extends it.
            if selected.timeout_seconds is None:
                return await execute_goal_rounds()
            task = asyncio.ensure_future(execute_goal_rounds())
            due = time.monotonic() + selected.timeout_seconds
            try:
                while True:
                    remaining = due + capacity_extension["seconds"] - time.monotonic()
                    if remaining <= 0:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        raise TimeoutError(f"Native run exceeded {selected.timeout_seconds}s")
                    done, _pending = await asyncio.wait({task}, timeout=min(remaining, 1.0))
                    if done:
                        return task.result()
            except asyncio.CancelledError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise

        try:
            result = await execute_within_deadline()
        except asyncio.CancelledError:
            gateway.goal_loop.stop_reason = "cancelled"
            gateway.goal_loop.save()
            if streamed_result is not None:
                await cancel_and_drain_provider_stream()
            raise
        except Exception as exc:
            gateway.goal_loop.stop_reason = "failed"
            gateway.goal_loop.save()
            if streamed_result is not None and not streamed_result.is_complete:
                await cancel_and_drain_provider_stream()
            result = None
            failure = _failure_for_agent_exception(
                exc, max_turns=selected.max_turns, session_id=selected.session_id,
                session_database=state_root / "sessions.sqlite3", credential_env=credential_env,
            )
            if failure.get("code") == "provider_credential_rejected":
                _remember_credential(state_root, credential_env, "rejected", failure.get("httpStatus") or 401)
            if stream_enabled:
                emit_sdk_stream_event({
                    "kind": "runtime.stream_error",
                    "message": failure.get("message") or "The run stopped before it finished.",
                    "status": "failed",
                    "data": {"code": failure["code"], "exceptionType": type(exc).__name__,
                             **({"diagnostic": failure.get("diagnostic"),
                                 "origin": failure.get("origin")} if failure.get("origin") else {}),
                             **({"maxTurns": selected.max_turns} if failure["code"] == "run_limit_reached" else {})},
                })
        finally:
            if quick_retries is not None:
                provider._client.max_retries = quick_retries
            if steering is not None:
                await steering.close()
            if getattr(gateway, "situation_service", None) is not None:
                gateway.situation_service.close()
            if hasattr(vars(gateway).get("native"), "_codex_plugins"):
                gateway.native._codex_plugins.close()
        gateway._cl_verify_stop = cl_verify["stop"]
        if (result is not None and cl_verify["answered"] is not None and result is not cl_verify["answered"]
                and not str(getattr(result, "final_output", "") or "").strip()):
            # A verification round cut short by its budget has no reply of its own: the answer is the one it verified.
            result = cl_verify["answered"]
        if result is not None:
            output = str(getattr(result, "final_output", "") or "")
            usage_payload = accumulated_usage
            run_items = accumulated_items
            from .goal_loop import declares_blocked, escalate_blocked
            if (not getattr(gateway, "native_blocker", None)
                    and not (delivered_paste is not None and delivered_paste[0] is result
                             and delivered_paste[1] == output and getattr(gateway, "parallel_drafts", None))
                    and declares_blocked(output, literal_request=authored_task if gateway.goal_loop.state is None else "")
                    and escalate_blocked(question_root(control_root), selected.session_id, output)):
                # A reply that stops as BLOCKED asks instead; the person or the starting agent answers it.
                gateway.goal_loop.stop_reason = "input_required"
            goal_stop = gateway.goal_loop.stop_reason
            if gateway.goal_loop.state and goal_stop not in {"completed", "input_required", "final_answer"}:
                output += "\n\n" + turn_loop.GOAL_OPEN + (goal_stop or "interrupted") + "). " + (
                    gateway.goal_loop.state.get("blocker") or gateway.goal_loop.state.get("nextAction", "")
                )
        else:
            output = (
                failure["message"] if failure and failure.get("code") in {"provider_credential_rejected", "provider_refused", "provider_key_expired",
                                                       "provider_unexpected_answer", "provider_out_of_credit", "provider_quota_spent",
                                                       "answer_broke_off", "answer_cut_short", "context_window_exceeded",
                                                       "stuck_on_one_call"}
                else failure["message"] + " Finished steps are kept; send the message again to continue."
                if failure and failure.get("message")
                else "The run stopped before it finished its reply. Finished steps are kept; send the message again to continue."
            )
            usage_payload = {**getattr(run_config.call_model_input_filter, "live_usage", accumulated_usage),
                             "coverage": "partial", "reportedByTransport": False}
            run_items = accumulated_items
        external_session_id = ""
        tool_gateway = gateway.search("", 20)
        from .model_usage import include_compaction
        usage_payload = include_compaction(usage_payload, run_config.call_model_input_filter.compactor)
        usage_payload["requestUsage"] = list(getattr(run_config.call_model_input_filter, "request_usage", []))
        if drafts := getattr(gateway, "parallel_drafts", None):
            drafts.record(usage_payload)
        if getattr(gateway, "source_reply", False):
            usage_payload["sourceReply"] = True
        if getattr(gateway, "reason_after_lookup", False):
            usage_payload["reasonAfterLookup"] = True
        if reply_hint:
            usage_payload["replyHint"] = True
        if getattr(gateway, "reply_guidance", False):
            usage_payload["replyGuidance"] = True
        if getattr(gateway, "writing_reply", False):
            usage_payload["writingReply"] = True
            if getattr(gateway, "writing_prefix", False):
                usage_payload["writingPrefix"] = True
        if selected.provider_id == "local":
            from .neyvia_metal import generation_stats, include_output_limit
            if failure and failure.get("code") == "local_output_limit":
                usage_payload = include_output_limit(
                    usage_payload, selected.model, datetime.now(timezone.utc).isoformat())
            if stats := generation_stats():
                usage_payload["metal"] = stats
                if setup := getattr(gateway, "metal_setup_ms", None):
                    usage_payload["metalSetupMs"] = setup
                    if gateway.catalog_timing is not None:
                        usage_payload["metalCatalog"] = gateway.catalog_timing
                        setup["workspaceSchemas"] = getattr(gateway.native, "workspace_specs_ms", None)
    finished = datetime.now(timezone.utc)
    timing_phases["executionFinished"] = int((time.perf_counter() - timing_origin) * 1000)
    pending_questions = list_questions(question_root(control_root), selected.session_id)
    if transport != "codex-cli" and not pending_questions and (turn_loop_state["receipt"] or {}).get("deliveryAnswer") is not None:
        from .version_loop import delivery_text
        output = delivery_text(turn_loop_state["receipt"], output)
    if transport != "codex-cli" and not failure and output.strip() and (turn_loop_state["receipt"] or {}).get("afterTurnNote"):
        output += "\n\n" + turn_loop_state["receipt"]["afterTurnNote"]  # the codex-cli route adds it in codex_rounds
    cl_completion = _product_cl_completion(selected, gateway, cl_task_id)
    from . import turn_loop
    from .manual_first import core_tools
    native_mcp_tool_count = len(core_tools(ask_user=bool(selected.session_id)))
    cl_incomplete = cl_completion["active"] and cl_completion["status"] != "completed"
    if cl_incomplete and not failure and not pending_questions:
        verify_stop = getattr(gateway, "_cl_verify_stop", None) if gateway is not None else None
        if cl_completion.get("observerFailed"):
            # The look itself failed: nobody knows whether the work is complete. The cause is for the receipt.
            if turn_loop.AFTER_TURN_FAILED not in output:
                output += "\n\n" + turn_loop.LOOK_FAILED
        elif verify_stop:
            # One bounded check round ran and did not finish it: say so in plain words; the answer above stays.
            output += ("\n\n" + turn_loop.CHECK_CUT_SHORT + {"time": "its time ran out", "requests": "its step budget ran out"}.get(
                verify_stop, "one check round did not finish it") + "): " + cl_completion.get("reason", "explicit done() was not reached")
                + ". The answer above is unverified.")
        else:
            output += "\n\n" + turn_loop.TASK_OPEN + cl_completion.get("reason", "Current observer G and explicit done are required")
    if pending_questions and not failure:
        pending = pending_questions[-1]
        from .agent_questions import resume_context
        explanation = resume_context(pending)
        detail = explanation["why"] if explanation else pending.get("context", "")
        output = (detail + "\n\n" if detail else "") + pending["question"]
        if pending["options"]:
            output += "\n" + "\n".join(f"• {option}" for option in pending["options"])
    if transport != "codex-cli" and not failure and not pending_questions and not output.strip():
        # Without this the run is "failed" with nothing to read. A page with status 200 streams as an empty answer.
        # Counted tokens or a step prove that a model was asked, however little it said.
        wrote = bool(run_items) or any((usage_payload or {}).get(name) for name in ("inputTokens", "outputTokens"))
        failure = {"code": "empty_model_reply" if wrote else "provider_unexpected_answer", "sessionId": selected.session_id,
                   "message": "The model stopped without writing a reply." if wrote else
                              "The provider's address answered without a model's reply; a filter or a login page can do this. "
                              "Log in to your Wi-Fi in a browser, or check the address in Settings, Connections.",
                   "sideEffects": "inspect_prior_tool_receipts", "retrySafety": "reconcile_before_retry",
                   "nextAction": "Check what the last steps did, then send the message again; finished steps are kept."}
        output = failure["message"]
        if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
            print("FLUXIO_EVENT:" + json.dumps({"kind": "runtime.stream_error", "message": output, "status": "failed",
                                                "data": {"code": failure["code"]}}), flush=True)
    from .workspace_intelligence import COLLABORATION_NOTE_TOOLS
    options_result = finish_options(output, options_packet, root=selected.root, context_root=control_root,
        emit=(lambda event: print("FLUXIO_EVENT:" + json.dumps(event), flush=True))
        if os.environ.get("NEYVIA_STREAM_EVENTS") == "1" else None)
    if (selected.provider_id == "local" and not failure and not pending_questions
            and turn_message_kind == FINAL_ANSWER and isinstance(usage_payload, dict) and usage_payload.get("metal")
            and delivered_paste is None):
        from .neyvia_metal import record_answer_tokens
        await record_answer_tokens(selected, usage_payload, output)
    finished = datetime.now(timezone.utc)
    timing_phases["optionsFinished"] = int((time.perf_counter() - timing_origin) * 1000)
    receipt = {
        **options_result,
        "schema": NEYVIA_AGENT_RECEIPT_SCHEMA,
        "runId": f"neyvia_{uuid.uuid4().hex}",
        "sessionId": selected.session_id,
        "status": "failed" if failure else "input_required" if pending_questions else (
            "completed" if turn_message_kind == FINAL_ANSWER and output.strip() else
            "incomplete" if cl_incomplete else "incomplete" if gateway and hasattr(gateway, "goal_loop") and gateway.goal_loop.state
            and gateway.goal_loop.state["status"] != "completed" else "completed" if output.strip() else "failed"),
        "recovery": failure,
        "messageKind": turn_message_kind,
        "pendingQuestions": pending_questions,
        "agentRole": selected.agent_role,
        "promptHash": canonical_hash(run_instructions),
        "preparedMemoryGeneration": host_memory['generation'] if host_memory is not None else None,
        "promptContract": run_config.call_model_input_filter.receipt() if transport != "codex-cli" else {
            "mode": "base_instructions_replacement", "boundary": "codex_configuration",
            "remoteProviderInstructionsObservable": False,
        },
        "workspaceRoot": str(selected.root),
        "controlRoot": str(control_root),
        "model": selected.model,
        "reasoningResolution": _agent_reasoning_resolution(selected, transport=transport),
        "provider": {
            "kind": (
                "codex-app-server-supervised-subscription"
                if transport == "codex-cli" and supervised.get("transport") == "codex-app-server"
                else "codex-cli-supervised-subscription"
                if transport == "codex-cli"
                else "openai-chat-completions-compatible"
                if transport == "chat-completions"
                else "anthropic-messages" if transport == "anthropic-messages"
                else "openai-responses-compatible"
            ),
            "transport": supervised.get("transport", transport) if transport == "codex-cli" else transport,
            "baseUrlConfigured": bool(
                selected.base_url or os.environ.get("OPENAI_BASE_URL")
            ),
            "credentialEnv": credential_env,
            "credentialValueStored": False,
        },
        "policy": {
            "planFirst": True,
            "allowMutations": selected.allow_mutations,
            "permissionMode": selected.permission_mode,
            "allowedNativeMutationTools": (sorted(gateway.allowed_mutation_tools) if gateway is not None
                                           else list(selected.native_mutation_tools) if selected.native_mutation_tools is not None
                                           else None),
            "nativeMutationToolSelection": "mode-default" if selected.native_mutation_tools is None else "explicit",
            "scopedTaskRecordTools": sorted(COLLABORATION_NOTE_TOOLS) if selected.session_id else [],
            "maxTurns": selected.max_turns,
            "goalMode": selected.goal_mode and transport != "codex-cli",
            "executorTimeoutSeconds": selected.timeout_seconds,
            "progressiveTools": True,
            "situationInterface": selected.situation_interface,
            "specialistsEnabled": selected.enable_specialists and selected.agent_role == "chat" and transport != "codex-cli",
            "turnLimitEnforcement": "sdk-batch-with-goal-continuation" if transport != "codex-cli" else "prompt-and-process-timeout",
            "maxOutputTokens": selected.max_output_tokens if transport != "codex-cli" else None,
            "nativeToolLoopActive": transport in {
                "responses",
                "chat-completions",
                "codex-cli",
                "anthropic-messages",
            },
            "modelToolTransport": (
                "compact-neyvia-mcp"
                if transport == "codex-cli"
                else "chat-completions-function-tools"
                if transport == "chat-completions"
                else "anthropic-messages-with-programs" if transport == "anthropic-messages"
                else "responses-function-tools"
            ),
            "modelVisibleToolCount": (
                native_mcp_tool_count
                if transport == "codex-cli"
                else len(agent.tools)
            ),
            "toolCountScope": "configured Neyvia gateways; CLI may own additional tools" if transport == "codex-cli" else "SDK agent tools",
            "fullCatalogDeferred": True,
        },
        "goalLoop": gateway.goal_loop.receipt() if gateway and hasattr(gateway, "goal_loop") else None,
        "clCompletion": cl_completion,
        "turnCompletion": turn_loop_state["receipt"],
        "turnLoop": (turn_loop_state["receipt"] or {}).get("turnLoop"),
        **({"proof": turn_loop_state["receipt"]["proof"]} if (turn_loop_state["receipt"] or {}).get("proof") else {}),
        "toolGateway": tool_gateway,
        "programCalling": {"portable": os.environ.get("NEYVIA_PROGRAM_CALLING", "1") != "0",
            "anthropic": getattr(provider, "ptc_status", {"mode": "portable", "reason": "This route uses Neyvia local program calling"})},
        "toolCompiler": gateway.compiler_snapshot() if gateway else {"status": "deferred_to_mcp", "providerCalls": 0},
        "toolLoopReceipts": gateway.tool_loop_receipts if gateway else [],
        "output": output,
        **({"answerCut": True} if answer_cut else {}),
        "usage": usage_payload,
        "capacityRetry": (supervised.get("capacityRetry") if transport == "codex-cli"
                          else {"attempts": capacity_attempts, "sameSession": True, "model": selected.model} if capacity_attempts else None),
        "startupRetry": supervised.get("startupRetry") if transport == "codex-cli" else None,
        "contextContinuity": supervised.get('contextContinuity') if transport == 'codex-cli' else run_config.call_model_input_filter.receipt().get('continuity'),
        "transportTiming": ({
            "phaseTimingsMs": supervised.get("phaseTimingsMs") or {},
            "localSetupMs": supervised.get("localSetupMs"),
            "providerToFirstOutputMs": supervised.get("providerToFirstOutputMs"),
            "agentPhasesMs": timing_phases,
        } if transport == "codex-cli" and supervised.get("transport") == "codex-app-server" else None),
        "runItems": run_items,
        "externalRuntimeSessionId": external_session_id,
        "startedAt": started.isoformat().replace("+00:00", "Z"),
        "finishedAt": finished.isoformat().replace("+00:00", "Z"),
        "durationMs": max(1, int((finished - started).total_seconds() * 1000)),
    }
    # Only the tool round that actually supplied the final answer can request exact delivery.
    if delivered_paste is not None and receipt["status"] == "completed" and turn_message_kind == FINAL_ANSWER:
        paste_round, paste_text = delivered_paste
        if result is paste_round and output == paste_text:
            receipt["exactPastedReply"] = True
            drafts = getattr(gateway, "parallel_drafts", None)
            if drafts is not None and drafts.visible and usage_payload.get("parallelDrafts"):
                usage_payload["parallelDrafts"]["delivered"] = True
                receipt["proof"] = {
                    "verdict": "partial", "source": "observed", "claimsDone": True,
                    "checked": [f"Received all {len(drafts.plan.parts)} drafts in request order."],
                    "notChecked": ["Accuracy or consistency between drafts."], "line": "All drafts received.",
                }
            if getattr(gateway, "refused_copy", None) == paste_text:
                receipt["pasteAfterRefusedSave"] = True
    retirement = supervised.get("runtimeRetirement") if transport == "codex-cli" and not failure else None
    if receipt["status"] == "completed" and isinstance(retirement, dict):
        # The existing chat-result projection carries recovery, not arbitrary
        # receipt fields. Keep completion evidence distinct from failure data.
        receipt["recovery"] = {"completedRetirement": {**retirement, "agentReceiptRunId": receipt["runId"]}}
    receipt_path = state_root / "receipts" / f"{receipt['runId']}.json"
    atomic_write_json(receipt_path, receipt)
    return {**receipt, "receiptPath": str(receipt_path)}


def main(argv: list[str] | None = None) -> int:
    install_hidden_subprocess_default()
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    from .outgoing import follow_this_computer
    follow_this_computer()
    parser = argparse.ArgumentParser(
        description="Run Neyvia's native provider-neutral agent."
    )
    from .proofs_d_neyvia import agent_version
    parser.add_argument("--version", action="version", version=agent_version())
    parser.add_argument("prompt")
    parser.add_argument("--authored-request", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--continuation-prompt-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--control-root",
        type=Path,
        default=None,
        help=(
            "Canonical Neyvia state/tool root. Keep --root as the isolated "
            "execution workspace when read-only isolation is active."
        ),
    )
    parser.add_argument("--session-id", default=f"session-{uuid.uuid4().hex[:12]}")
    parser.add_argument("--model", default="gpt-5.6-sol")
    parser.add_argument("--provider-id", default="", help="Provider identity used for saved prompt scope selection.")
    parser.add_argument("--reasoning-effort", default="high",
                        choices=["default", "none", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"])
    parser.add_argument("--base-url", default="")
    parser.add_argument("--api-key-env", default="")
    parser.add_argument(
        "--transport",
        choices=["auto", "responses", "chat-completions", "codex-cli", "anthropic-messages"],
        default="auto",
    )
    parser.add_argument("--max-turns", type=lambda value: None if value.lower() == "unlimited" else int(value),
                        default=None, help="Optional positive request budget; unlimited by default.")
    parser.add_argument("--goal-mode", action="store_true", help="Continue the current goal across SDK batches until completion, input or a demonstrated blocker.")
    parser.add_argument("--timeout-seconds", type=int, help="Executor deadline, leaving the caller time to preserve the run receipt.")
    parser.add_argument("--agent-role", choices=ROLES, default="chat")
    parser.add_argument("--instructions-file", type=Path)
    parser.add_argument("--max-output-tokens", type=int)
    parser.add_argument("--allow-mutations", action="store_true")
    parser.add_argument("--permission-mode", choices=["read-only", "workspace", "full-access"], default="")
    grants = parser.add_mutually_exclusive_group()
    grants.add_argument("--native-mutation-tool", action="append", default=None,
                        help="Restrict mutation authority to these named Native tools (repeatable).")
    grants.add_argument("--no-native-mutation-tools", action="store_true",
                        help="Explicitly grant no Native mutation tools.")
    grants.add_argument("--native-mutation-tools-file", type=Path,
                        help="Read an exact bounded JSON list of Native mutation tool identifiers.")
    parser.add_argument("--no-specialists", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        receipt = _run_from_args(args)
    except (ProviderCredentialMissing, ProviderCredentialRejected) as exc:
        if args.json:  # the chat shows this as the run's error, word for word
            print("FLUXIO_EVENT:" + json.dumps({"kind": "runtime.error", "message": str(exc), "status": "failed"}), flush=True)
        print(str(exc), file=sys.stderr)
        return 2
    if os.environ.get("FLUXIO_SESSION_FILE"):
        # The worker consumes line events. Keep the full receipt on disk instead
        # of turning its capability catalog into hundreds of activity messages.
        print("FLUXIO_EVENT:" + json.dumps({
            "kind": "runtime.model_message",
            "message": receipt["output"],
            "status": receipt["status"],
            "data": {"receiptPath": receipt["receiptPath"]},
        }, ensure_ascii=True))
    elif args.json:
        # ASCII JSON survives Windows pipe code pages; json.loads restores the
        # original Unicode without losing accents, arrows, or non-Latin text.
        print(json.dumps(receipt, ensure_ascii=True,
                         indent=None if os.environ.get("NEYVIA_STREAM_EVENTS") == "1" else 2))
    else:
        print(receipt["output"])
        print(f"\nReceipt: {receipt['receiptPath']}")
    return 0


def _run_from_args(args: argparse.Namespace) -> dict[str, Any]:
    from . import warm_sessions
    run = asyncio.run
    if getattr(warm_sessions, "_is_worker", False):
        run = worker_runner().run
    return run(
        run_neyvia_agent(
            NeyviaAgentConfig(
                root=args.root,
                authored_request=args.authored_request,
                continuation_prompt=args.continuation_prompt_file.read_bytes().decode("utf-8") if args.continuation_prompt_file else None,
                session_id=args.session_id,
                control_root=args.control_root,
                model=args.model,
                provider_id=args.provider_id,
                reasoning_effort=args.reasoning_effort,
                base_url=args.base_url,
                api_key_env=args.api_key_env,
                transport=args.transport,
                max_turns=args.max_turns,
                goal_mode=args.goal_mode,
                timeout_seconds=args.timeout_seconds,
                allow_mutations=args.allow_mutations,
                native_mutation_tools=tuple(read_grant_file(args.native_mutation_tools_file)) if getattr(args, "native_mutation_tools_file", None) is not None else () if args.no_native_mutation_tools else tuple(args.native_mutation_tool) if args.native_mutation_tool is not None else None,
                permission_mode=args.permission_mode,
                enable_specialists=not args.no_specialists,
                agent_role=args.agent_role,
                instructions_file=args.instructions_file,
                max_output_tokens=args.max_output_tokens,
            ),
            args.prompt,
        )
    )


async def compact_native_chat(selected, *, provider=None, emit=None):
    """Immediate semantic fold of the faded portion, using this chat's configured provider."""
    from agents import SQLiteSession
    from .chat_context import whole_text
    if os.environ.get("NEYVIA_NATIVE_COMPACT_NOW", "1") == "0":
        raise ValueError("Compact now is switched off for native chats on this PC.")
    from .neyvia_memory_tools import launcher_context
    memory_context = launcher_context(selected.control_root or selected.root, project=selected.root)
    if memory_context is not None:
        from .cue_memory import CLOSED, CueMemoryStore
        from .prompt_contract import PromptContractError
        if not CueMemoryStore(memory_context).session_valid(selected.session_id, names=[memory_context.source_id]):
            raise PromptContractError(CLOSED)
    if provider is None:
        provider, _ = _provider_from_config(selected)
    _, run_config, _ = build_neyvia_agent(selected, provider=provider)
    contract = run_config.call_model_input_filter
    compactor, history = contract.compactor, contract.fading
    if history is None:
        raise ValueError("Compact now needs fading history switched on for this native chat.")
    forward = emit or compactor.emit
    completed_events = []
    def report(event):
        if event.get("data", {}).get("eventType") == "context.compaction.completed":
            completed_events.append(event)
        else:
            forward(event)
    compactor.emit = report
    state_root = (selected.control_root or selected.root) / ".agent_control" / "neyvia_agent"
    session = await _open_session(SQLiteSession, selected.session_id, state_root / "sessions.sqlite3")
    try:
        items = whole_text(await session.get_items())
    finally:
        session.close()
    plan = history.plan(items)
    _, hashes = compactor._chain(plan["body"])
    count, summary = compactor._load(plan["body"], hashes)
    previous = compactor._note(plan["body"], count, summary, hashes, fading=True) if summary else None
    before = compactor.meter.measure(history.render(plan, previous))
    note = await compactor.fold(plan["body"], plan["boundary"], force=True)
    after = compactor.meter.measure(history.render(plan, note))
    status = compactor.stats.get("status")
    for completed in completed_events:
        forward({**completed, "message": f"Older history folded. Estimated next prompt: {before:,} to {after:,} tokens.",
                 "data": {**completed["data"], "estimatedBeforeTokens": before, "estimatedAfterTokens": after}})
    event = {"kind": "runtime.progress", "message": "Older history folded" if status != "failed" else "Older history could not be folded",
             "data": {"eventType": "context.compaction.manual", "estimatedBeforeTokens": before,
                      "estimatedAfterTokens": after, "beforeTokens": None, "afterTokens": None,
                      "status": status, "coveredRecords": compactor.stats.get("coveredRecords", 0)}}
    forward(event)
    output = ("Older history could not be folded. Your full chat is saved; try again later." if status == "failed" else
              f"Older history folded. Estimated next prompt: {before:,} → {after:,} tokens." if status == "compacted" else
              f"Older history is already folded, or there is no older history to fold. Estimated prompt: {after:,} tokens.")
    from .model_usage import include_compaction, ZERO
    from .turn_messages import FINAL_ANSWER
    usage = include_compaction({"requests": 0, **ZERO, "reportedByTransport": True}, compactor)
    usage["requestUsage"] = list(getattr(contract, "request_usage", []))
    transport = _selected_transport(selected, provider_supplied=True)
    return {"schema": NEYVIA_AGENT_RECEIPT_SCHEMA, "sessionId": selected.session_id,
            "status": "failed" if status == "failed" else "completed", "output": output,
            "messageKind": FINAL_ANSWER, "model": selected.model, "usage": usage,
            "provider": {"kind": selected.provider_id, "transport": transport, "credentialValueStored": False},
            "compaction": dict(compactor.stats), "context": event["data"]}


if __name__ == "__main__":
    raise SystemExit(main())
