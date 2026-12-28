"""Neyvia chat turns and chat-stream events as connected-session items.

Tool calls and reasoning follow ``web/src/neyvia/neyviaChatStream.js``, which the classic UI uses to
render the same records: only recorded tool events and provider-authored reasoning summaries become
items, and nothing is inferred. ``turn_items`` maps a stored turn; ``LiveTurn`` maps the events of a
running turn, and gives its items the ids and sequence numbers ``turn_items`` gives them once saved.

Sequence numbers are ``(turn ordinal + 1) * 100 + slot``: a turn's activity uses slots 0-98 in
order and its own text slot 99, so items sort the way the transcript reads and a page can be
requested by turn.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from .context_parts import clean_parts
from .model import ContextUsage, Item
from .neyvia_options import model_label, normalize_runtime
from .plan import plan_op
from .. import summary_meaning
from ..chat_message_events import reply_finished
from ..failure_words import CUT_ANSWER, failure_notice
from .. import proofs_a_sessions as _proofs

TEXT_LIMIT = 8 * 1024  # tool output, tool input and reasoning text per item
SEQ_STRIDE = 100
TEXT_SLOT = SEQ_STRIDE - 1

_SUMMARY_KINDS = frozenset({"reasoning_summary", "runtime_reasoning_summary", "runtime_reasoning_summary_delta", "summary"})
_TOOL_KINDS = frozenset({"tool", "runtime_tool", "tool_call", "tool_result", "runtime_tool_call", "runtime_tool_result"})
_THINKING_KINDS = frozenset({"thinking_text", "runtime_thinking", "runtime_thinking_delta"})
_PROVIDER_REASONING = "provider.reasoning_content"
# Codex reports its answer and reasoning as items too; they are text in the chat, never tool rows.
_NOT_TOOLS = frozenset({"agentMessage", "reasoning", "userMessage"})
_OK = frozenset({"completed", "ok", "success", "succeeded", "done"})
_FAILED = frozenset({"failed", "error"})
_CATEGORY_RULES = (
    (re.compile(r"^mcp|[._]mcp[._]"), "mcp"),
    (re.compile(r"terminal|shell|command|powershell|bash|(^|[._])exec($|[._])"), "command"),
    (re.compile(r"write|edit|patch|apply|delete|rename|move"), "edit"),
    (re.compile(r"web|browser|situation|fetch|url|preview"), "web"),
    (re.compile(r"search|find|grep|glob|list|describe|retrieve|memory"), "search"),
    (re.compile(r"read|open|inspect|view|screenshot"), "read"),
    (re.compile(r"agent|delegate|spawn|goal|ask_user|question"), "agent"),
)
_PLAIN_SOURCES = frozenset({"operator-submitted", "backend-runtime-reply", "backend-model-message"})
_PATH_KEYS = ("path", "file", "file_path", "filePath")
_QUERY_KEYS = ("query", "url", "pattern", "q")


def more_activity_text(count: int) -> str:
    return "1 more activity row is not shown." if count == 1 else f"{count} more activity rows are not shown."


def seq_for(ordinal: int, slot: int) -> int:
    return (ordinal + 1) * SEQ_STRIDE + slot


def ordinal_of(seq: int) -> int:
    return seq // SEQ_STRIDE - 1


def _iso(value: Any) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value) if value else None


def _clip(text: str, limit: int = TEXT_LIMIT) -> tuple[str, bool]:
    return (text[:limit], True) if len(text) > limit else (text, False)


def _json_value(text: str) -> Any:
    if not isinstance(text, str) or not re.match(r"\s*[\[{]", text):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _json_object(text: str) -> dict[str, Any]:
    value = _json_value(text)
    return value if isinstance(value, dict) else {}


def _refused(parsed: dict[str, Any]) -> bool:
    """A gateway answer that refused the call ({"ok": false}), directly or as MCP text content.
    The call itself completed, but nothing it asked for happened (a plan update the CL gate bounced)."""
    if parsed.get("ok") is False:
        return True
    content = parsed.get("content")
    first = content[0] if isinstance(content, list) and content and isinstance(content[0], dict) else {}
    return _json_object(str(first.get("text") or "")).get("ok") is False


def _display(value: Any) -> str:
    """A tool input or output as text; JSON is pretty-printed like the classic UI does."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        parsed = _json_value(value)
        return json.dumps(parsed, ensure_ascii=False, indent=2) if parsed is not None else value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


# -- tools -------------------------------------------------------------------------------------


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_tool_category(args[0], result))
def tool_category(name: str) -> str:
    lowered = str(name or "").lower()
    return next((category for pattern, category in _CATEGORY_RULES if pattern.search(lowered)), "other")


def _first(args: dict[str, Any], keys: tuple[str, ...]) -> str:
    return next((str(args[key]) for key in keys if isinstance(args.get(key), (str, int)) and str(args[key]).strip()), "")


_SHELL_WRAPPER = re.compile(r'^\s*"?[^"\s]*?(?:powershell|pwsh|bash|sh|cmd)(?:\.exe)?"?\s+(?:-NoProfile\s+)?(?:-Command|-lc|-c|/c)\s+(.+)$',
                            re.I | re.S)


def _inner_command(command: str) -> str:
    """``powershell.exe -Command "git status"`` as ``git status``: the shell wrapper says nothing about the step."""
    match = _SHELL_WRAPPER.match(command)
    if not match:
        return command
    inner = match.group(1).strip()
    if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "'\"":
        inner = inner[1:-1]
    return inner.replace("\\\\", "\\")


def tool_title(name: str, category: str, args: dict[str, Any]) -> str:
    detail = ""
    if category == "command":
        detail = (_inner_command(_first(args, ("command", "cmd"))).strip().splitlines() or [""])[0]
    elif category in ("read", "edit"):
        detail = _first(args, _PATH_KEYS)
    elif category in ("search", "web"):
        detail = _first(args, _QUERY_KEYS)
    return (detail[:160] if detail else name) or "tool"


def _tool_input(category: str, args: dict[str, Any], text: str) -> str:
    if category == "command" and _first(args, ("command", "cmd")):
        return " ".join(_first(args, ("command", "cmd")).split())[:2000]
    if args:
        return json.dumps(args, ensure_ascii=False, separators=(",", ":"), default=str)[:2000]
    return " ".join(text.split())[:2000]


def _bodies(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """A tool result's own object and the nested one it reports the outcome in (``toolResult`` or ``result``)."""
    return [parsed] + [parsed[key] for key in ("toolResult", "result") if isinstance(parsed.get(key), dict)]


def _find_number(parsed: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for source in _bodies(parsed):
        for key in keys:
            value = source.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(value)
    return None


def _readable_output(category: str, parsed: dict[str, Any], text: str) -> str:
    """What a person wants to see of a result: a command's output or a file's content, else the recorded text."""
    for body in _bodies(parsed)[1:]:
        if category == "command" and isinstance(body.get("stdout"), str):
            errors = body.get("stderr") if isinstance(body.get("stderr"), str) else ""
            return body["stdout"] + ("\n" + errors if errors else "")
        if category == "read" and isinstance(body.get("content"), str):
            return body["content"]
    return text


def normalize_tool_call(raw: dict[str, Any], index: int) -> dict[str, Any]:
    """One tool row as neyviaChatStream.js normalizeNeyviaChatStreamToolCalls reads it."""
    data = raw["data"] if isinstance(raw.get("data"), dict) else raw
    output = data.get("output") if data.get("output") is not None else data.get("result")
    parsed = _json_value(output) if isinstance(output, str) else output
    parsed = parsed if isinstance(parsed, dict) else {}
    failed = parsed.get("ok") is False or parsed.get("isError") is True or parsed.get("is_error") is True
    failure = parsed.get("failure") if isinstance(parsed.get("failure"), dict) else {}
    error = data.get("error") or (failure.get("message") or parsed.get("error") or parsed.get("message") or output if failed else "")
    status = "failed" if error else str(data.get("toolStatus") or data.get("status") or "started")[:32]
    ident = str(data.get("callId") or data.get("itemId") or data.get("id") or f"tool-call-{index + 1}")[:240]
    first = next((data[key] for key in ("input", "command", "code") if data.get(key) not in (None, "")), "")
    row = {"id": ident, "tool": str(data.get("tool") or "tool")[:240], "status": status, "input": _display(first),
           "output": _display(output), "error": _display(error), "at": raw.get("at") or data.get("at")}
    for key in ("exitCode", "durationMs"):  # the provider's own figures, live and in a saved receipt
        if isinstance(data.get(key), int) and not isinstance(data.get(key), bool):
            row[key] = data[key]
    return row


def _kind_of(raw: dict[str, Any]) -> str:
    return re.sub(r"[.-]", "_", str(raw.get("kind") or raw.get("type") or "").lower())


def _token_count(value: Any) -> int | None:
    """A provider-reported token count, or None (never a bool, zero-or-less, or a float)."""
    return value if type(value) is int and value > 0 else None


def native_context(data: dict[str, Any], at: Any = None) -> ContextUsage:
    """A Native context.usage event as the chat's context: the provider's input tokens, and the window only when
    the run's policy knew it (models.dev or the owner's override). An assumed window arrives as windowSource
    "unknown" with no size, and stays unknown here."""
    window, trigger = _token_count(data.get("contextTokens")), _token_count(data.get("triggerTokens"))
    source = data.get("windowSource")
    unknown = source == "unknown"
    return ContextUsage(used_tokens=data.get("inputTokens"), window_tokens=None if unknown else window,
                        auto_compact_tokens=trigger, source="provider-usage", updated_at=_iso(at) if at is not None else None,
                        window_source="unknown" if unknown else (str(source) if source and window else None),
                        parts=clean_parts(data.get("parts"), data.get("inputTokens")))


def _text_of(raw: dict[str, Any], *keys: str) -> str:
    return next((str(raw[key]).strip() for key in keys if raw.get(key)), "")


def merge_calls(existing: dict[str, Any], call: dict[str, Any]) -> dict[str, Any]:
    """A later row of one call updates it; an earlier input or output stays when the later row has none."""
    merged = {**existing, **{key: value for key, value in call.items() if value not in ("", None)}}
    merged["status"] = "failed" if merged.get("error") else call["status"]
    return merged


def segments_from(rows: Any) -> list[dict[str, Any]]:
    """Reasoning and tool segments from a receipt's ``activitySegments`` or ``toolTimeline``."""
    segments: list[dict[str, Any]] = []
    tool_at: dict[str, int] = {}
    for index, raw in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(raw, dict):
            continue
        data = raw["data"] if isinstance(raw.get("data"), dict) else raw
        kind = _kind_of(raw)
        if kind == "assistant_message":
            text = str(data.get("text") or "")
            if text:
                segments.append({"kind": "assistant_message", "id": str(raw.get("id") or f"message-{index + 1}"), "text": text,
                                 "messageKind": data.get("messageKind")})
        elif kind in _SUMMARY_KINDS:
            text = _text_of(data, "text", "message", "output", "summary")
            if text:
                segments.append({"kind": "reasoning_summary", "id": str(raw.get("id") or data.get("id") or f"reasoning-{index + 1}"), "text": text})
        elif kind in _THINKING_KINDS and data.get("source") == _PROVIDER_REASONING:
            text = str(data.get("text") or data.get("message") or data.get("output") or "")
            if text:
                segments.append({"kind": "thinking_text", "id": str(raw.get("id") or data.get("id") or f"thinking-{index + 1}"), "text": text})
        elif (kind in _TOOL_KINDS or raw.get("tool") or data.get("tool")) and data.get("tool") not in _NOT_TOOLS:
            call = normalize_tool_call(raw, index)
            if call["id"] in tool_at:  # the start and the result of one call are two rows
                position = tool_at[call["id"]]
                segments[position] = {"kind": "tool", **merge_calls(segments[position], call)}
            else:
                tool_at[call["id"]] = len(segments)
                segments.append({"kind": "tool", **call})
    return segments


def receipt_of(metadata: Any) -> dict[str, Any] | None:
    """Prefer a complete turn receipt over an options-only overlay on replay."""
    if not isinstance(metadata, dict):
        return None
    result = metadata.get("runtimeResult")
    result = result if isinstance(result, dict) else {}
    compartment = result.get("compartment")
    compartment = compartment if isinstance(compartment, dict) else {}
    candidates = [row for row in (metadata.get("turnReceipt"), result.get("turnReceipt"), compartment.get("turnReceipt"))
                  if isinstance(row, dict)]
    full = next((row for row in candidates if any(key in row for key in
                 ("toolTimeline", "activitySegments", "assistantMessage", "finalMessage", "runtime", "schema"))), None)
    if full is not None:
        overlays = {key: value for row in [result, *reversed(candidates)] for key, value in row.items()
                    if key in {"options", "optionsGate"}}
        return {**full, **overlays}
    return candidates[0] if candidates else ({key: result[key] for key in ("options", "optionsGate") if key in result} or None)


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_segments(args[0], result))
def activity_segments(receipt: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The turn's ordered reasoning and tool segments, as neyviaChatTraceFields resolves them."""
    if not receipt:
        return []
    timeline = receipt.get("toolTimeline") if isinstance(receipt.get("toolTimeline"), list) else []
    recorded = segments_from(receipt.get("activitySegments")) or segments_from(timeline)
    summary = str(receipt.get("reasoningSummary") or "")
    legacy = [{"kind": "reasoning_summary", "id": "reasoning-legacy", "text": summary}] if summary.strip() else []
    if recorded:
        return recorded if any(seg["kind"] == "reasoning_summary" for seg in recorded) else legacy + recorded
    return legacy


def compaction_rows(receipt: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Compaction recorded in the receipt's timeline: one row per compaction, completed once it says so."""
    rows: list[dict[str, Any]] = []
    for row in (receipt or {}).get("toolTimeline") or []:
        text = str(row.get("summary") or "") if isinstance(row, dict) and _kind_of(row) == "runtime_progress" else ""
        if not re.search(r"compact", text, re.I):
            continue
        done = bool(re.search(r"compacted|finished|done", text, re.I))
        if rows and rows[-1]["state"] == "started":
            # A summary call's progress line ("Compacting saved conversation") belongs to the compaction already
            # started; it is not a second compaction.
            rows[-1] = {**rows[-1], "state": "completed" if done else "started", "text": text[:300] if done else rows[-1]["text"]}
        else:
            rows.append({"state": "completed" if done else "started", "text": text[:300], "at": row.get("at")})
    return rows


# Start-up progress a native turn reports before its first item (chat_stream / codex_app_server_stream).
# worker.cold: a cold start's "Starting the selected model" (warm_sessions.capture) was dropped as unknown (12 Nov).
_START_PHASES = frozenset({"workspace.preparing", "startup.phase", "worker.cold", "thread.starting", "tools.loading", "thread.started", "turn.started", "turn.retry"})


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_tool(kwargs, result))
def tool_item(call: dict[str, Any], item_id: str, seq: int, at: str | None, *, finished: bool,
              duration_ms: int | None = None) -> Item:
    name = call["tool"]
    category = tool_category(name)
    args = _json_object(call["input"])
    if category == "command" and not args and call["input"].strip():
        args = {"command": call["input"]}  # the runtime recorded the command line itself, not JSON arguments
    status = call["status"].lower()
    if call.get("error") or status in _FAILED:
        state = "error"
    elif status in _OK:
        state = "ok"
    else:
        state = "error" if finished else "running"  # a finished turn never leaves a call running
    parsed = _json_object(call["output"])
    text = call["error"] or call["output"] if state == "error" else _readable_output(category, parsed, call["output"])
    output, cut = _clip(text or "")
    files = [_first(args, _PATH_KEYS)] if category in ("read", "edit") and _first(args, _PATH_KEYS) else []
    # The progressive gateway's tools.invoke names the tool it ran; that tool is the row's title, not the wrapper.
    inner = args.get("tool") if str(name).endswith("tools.invoke") and isinstance(args.get("tool"), str) else ""
    data: dict[str, Any] = {
        "name": name, "category": category, "title": inner[:160] or tool_title(name, category, args),
        "input": _tool_input(category, args, call["input"]), "status": state, "output": output,
        "exitCode": next((code for code in (_find_number(parsed, ("exit_code", "exitCode", "exitcode")), call.get("exitCode")) if code is not None), None),
        "files": files,
        # The tool's own figure first, then the provider's (Codex item durationMs), then the gap between the
        # call's start and result events, which is only what the stream observed.
        "durationMs": _find_number(parsed, ("duration_ms", "durationMs")) or call.get("durationMs") or duration_ms,
    }
    if data["durationMs"] is not None and not _find_number(parsed, ("duration_ms", "durationMs")) and (
            not call.get("durationMs") or call.get("durationSource") == "transport-observed"):
        data["durationSource"] = "transport-observed"
    if cut:
        data["outputTruncated"] = True
    plan = plan_op(name, args) if state != "error" and not _refused(parsed) else None
    if plan is not None:
        data["plan"] = plan  # a run's own checklist (update_plan, TodoWrite) from the call's input
    if finished and state == "error" and status not in _FAILED and not call.get("error"):
        data["note"] = "No result was recorded for this call."
    return Item(id=item_id, seq=seq, kind="tool", at=at, data=data)


# -- stored turns ------------------------------------------------------------------------------


def route_of(turn: dict[str, Any]) -> tuple[str, str, str] | None:
    """(runtime, provider, model) a turn ran on, when it recorded one."""
    metadata = turn.get("metadata") if isinstance(turn.get("metadata"), dict) else {}
    result = metadata.get("runtimeResult") if isinstance(metadata.get("runtimeResult"), dict) else {}
    runtime = normalize_runtime(result.get("runtime") or metadata.get("runtime"))
    if not runtime:
        return None
    route = result.get("route") if isinstance(result.get("route"), dict) else {}
    return runtime, str(route.get("provider") or ""), str(route.get("model") or route.get("model_id") or "")


def _route_notice(previous: tuple[str, str, str] | None, current: tuple[str, str, str] | None) -> str | None:
    if not previous or not current or previous == current:
        return None
    if previous[0] != current[0]:
        label = current[0].replace("-", " ").title() if current[0] != "neyvia-agent" else "Neyvia Native"
        return f"Now running on {label}" + (f" with {model_label(current[2])}." if current[2] else ".")
    # A hand-back turn names its runtime but no model; only two named models can differ.
    return f"Model changed to {model_label(current[2])}." if previous[2] and current[2] and previous[2] != current[2] else None


def _attachments(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for entry in metadata.get("attachments") or []:
        if isinstance(entry, dict) and entry.get("name"):
            mime = str(entry.get("mime") or "")
            # The chat keeps only a receipt of an attachment (name, type, size, hash). The message as it was sent has the
            # picture itself, and NeyviaAdapter.media finds it there by this hash.
            digest = str(entry.get("sha256") or "")
            rows.append({"id": digest if mime.startswith("image/") and re.fullmatch(r"[0-9a-f]{64}", digest) else "", "kind": "image" if mime.startswith("image/") else "file", "label": str(entry["name"])[:200],
                         "url": None, "mime": mime or None})
    return rows


def with_command(segment: dict[str, Any], commands: Any) -> dict[str, Any]:
    """A saved command call with its command line, exit code and duration restored from the turn's stream when its
    receipt kept none (receipts before 2 Nov dropped the last two). Absent in the stream too stays absent."""
    missing = [key for key in ("input", "exitCode", "durationMs") if segment.get(key) in (None, "")]
    if not missing or not callable(commands) or tool_category(str(segment.get("tool") or "")) != "command":
        return segment
    facts = commands().get(str(segment.get("id") or ""))
    if isinstance(facts, str):  # a reader of command lines only
        facts = {"command": facts}
    if not isinstance(facts, dict):
        return segment
    restored = {"input": facts.get("command"), "exitCode": facts.get("exitCode"), "durationMs": facts.get("durationMs")}
    added = {key: restored[key] for key in missing if restored.get(key) not in (None, "")}
    if "durationMs" in added and facts.get("durationSource"):
        added["durationSource"] = facts["durationSource"]
    return {**segment, **added} if added else segment


def saved_activity(turn: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep commentary, but show a terminal reply retained in the saved answer only once."""
    metadata = turn.get("metadata") if isinstance(turn.get("metadata"), dict) else {}
    segments = activity_segments(receipt_of(metadata))
    result = metadata.get("runtimeResult") if isinstance(metadata.get("runtimeResult"), dict) else {}
    status, source = str(result.get("status") or "").lower(), str(turn.get("source") or "")
    # Answers the saved reply already shows (its mid-reports, or a stopped turn's kept answer) are not repeated as
    # activity rows (plans/41/keep-replies.md).
    shown = {str(part).strip() for part in result.get("answerParts") or [] if isinstance(part, str) and part.strip()}
    if shown:
        segments = [segment for segment in segments
                    if not (segment["kind"] == "assistant_message" and str(segment["text"]).strip() in shown)]
    if status in {"failed", "error", "timeout", "cancelled", "stop_unconfirmed", "interrupted"} or source.endswith("error") or source == "chat-interrupted":
        return segments
    # The last streamed message is the saved reply itself whatever the runtime called it: Antigravity (ACP) records
    # its only message as a mid-report, and the reply showed twice, as "Progress update" and as "Final answer".
    if segments and segments[-1]["kind"] == "assistant_message":
        streamed, saved = str(segments[-1]["text"]).strip(), str(turn.get("content") or "").strip()
        if streamed and (saved == streamed or saved.startswith(streamed + "\n")):
            return segments[:-1]
    return segments


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_turn(kwargs, result))
def turn_items(turn: dict[str, Any], ordinal: int,
               previous: tuple[str, str, str] | None = None, commands: Any = None,
               compactions: Any = None) -> tuple[list[Item], tuple[str, str, str] | None]:
    """The items of one stored turn, and the route to compare the next assistant turn with.

    ``compactions`` is a lazy reader of the turn's measured compactions (chat_stream.stream_compactions), in order.
    """
    turn_id, at = str(turn["turnId"]), turn.get("createdAt")
    metadata = turn.get("metadata") if isinstance(turn.get("metadata"), dict) else {}
    content = str(turn.get("content") or "")
    source = str(turn.get("source") or "")
    extra = {key: value for key, value in (("source", source if source not in _PLAIN_SOURCES else ""),
                                           ("author", metadata.get("author"))) if value}
    if turn.get("role") == "user":
        data = {"text": content, "attachments": _attachments(metadata), **extra}
        return [Item(id=turn_id, seq=seq_for(ordinal, TEXT_SLOT), kind="user", at=at, data=data)], previous
    route = route_of(turn)
    result = metadata.get("runtimeResult") if isinstance(metadata.get("runtimeResult"), dict) else {}
    receipt = receipt_of(metadata)
    slot = 0
    activity: list[Item] = []

    def add(kind: str, data: dict[str, Any], key: str, when: Any = None) -> None:
        nonlocal slot
        if slot < TEXT_SLOT:
            activity.append(Item(id=f"{turn_id}#{key}", seq=seq_for(ordinal, slot), kind=kind, at=when or at, data=data))
            slot += 1

    notice = _route_notice(previous, route)
    if notice:
        add("notice", {"text": notice, "level": "info"}, "route")
    if result.get("accessNote") and (not previous or not route or previous[0] != route[0]):  # once, when this agent takes over
        add("notice", {"text": str(result["accessNote"])[:400], "level": "warning"}, "access")
    recovery = (receipt or {}).get("capacityRetry") or {}
    if recovery.get("attempts"):
        recovered = str((receipt or {}).get("status") or "") in {"completed", "completed_no_reply"}
        add("notice", {"text": "Continued after temporary model capacity." if recovered else "Capacity recovery stopped. Progress was retained.",
                       "level": "info"}, "capacity")
    rows = compaction_rows(receipt)
    # The provider-reported input of the last call before each completed compaction and the first call after it,
    # from the turn's own stream (read only for a turn that compacted). Unmeasured stays None, never estimated.
    measured = compactions() if rows and callable(compactions) else []
    done = 0
    for number, row in enumerate(rows, 1):
        counts = {"beforeTokens": None, "afterTokens": None}
        if row["state"] == "completed":
            if done < len(measured):
                counts = {key: _token_count(measured[done].get(key)) for key in counts}
            done += 1
        add("compaction", {"state": row["state"], **counts, "text": row["text"]}, f"compaction-{number}", row["at"])
    # The streamed final reply is the saved answer itself (main item below); show it once, as hidden_activity counts.
    segments = saved_activity(turn)
    room = TEXT_SLOT - slot
    shown = segments[:room - 1] if len(segments) > room else segments  # keep one slot for the "more" notice
    reasoning = 0
    for segment in shown:
        if segment["kind"] == "tool":
            segment = with_command(segment, commands)
            item = tool_item(segment, f"{turn_id}#tool-{segment['id']}", seq_for(ordinal, slot), at, finished=True)
            add("tool", item.data, f"tool-{segment['id']}", segment.get("at"))
        elif segment["kind"] == "assistant_message":
            add("assistant", {"text": segment["text"], "attachments": [], "messageKind": segment.get("messageKind") or "mid_report"}, segment["id"])
        else:
            reasoning += 1
            text, cut = _clip(segment["text"])
            add("reasoning", {"summary": text, "hidden": False, **({"truncated": True} if cut else {})}, f"reasoning-{reasoning}")
    if len(segments) > len(shown):
        add("notice", {"text": more_activity_text(len(segments) - len(shown)), "level": "info",
                       "more": {"turnId": turn_id, "from": len(shown), "count": len(segments) - len(shown)}}, "more")
    raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
    steered = result.get("steeredMessages", raw.get("steered"))
    steered = steered if isinstance(steered, list) else []
    for number, row in enumerate((row for row in steered if isinstance(row, dict) and (row.get("text") or row.get("attachments"))), 1):
        # Preserve runtime-admitted corrections, distinguishing an unapplied
        # queue (for example, Stop before the next model call) from delivery.
        when = datetime.fromtimestamp(row["at"], timezone.utc).isoformat() if isinstance(row.get("at"), (int, float)) else None
        add("user", {"text": str(row.get("text") or ""), "attachments": _attachments(row), "steered": True,
                     "steerDelivery": row.get("delivery") or "accepted"}, f"steer-{number}", when)
    status = str(result.get("status") or "").lower()
    main_slot = seq_for(ordinal, TEXT_SLOT)
    kept = result.get("keptAnswer") if isinstance(result.get("keptAnswer"), str) else ""
    if kept.strip():
        # A turn that stopped early after the model already answered: the answer stays the reply, with one plain
        # line under it saying why it stopped (plans/41/keep-replies.md). Never just an error.
        level = "info" if status == "cancelled" else "error" if status in ("failed", "error", "timeout") else "warning"
        stopped = {"text": str(result.get("stopLine") or "The run stopped before it finished.")[:600], "level": level,
                   "status": status or "interrupted"}
        data = {"text": kept, "attachments": [], "stopped": stopped, **extra}
        if route:
            data.update(runtime=route[0], provider=route[1] or None, model=route[2] or None)
        main = Item(id=turn_id, seq=main_slot, kind="assistant", at=at, data=data)
    elif status in ("failed", "error", "timeout") or source.endswith("error"):
        main = Item(id=f"{turn_id}#outcome", seq=main_slot, kind="notice", at=at, data=failure_notice(content))
    elif status in ("cancelled", "stop_unconfirmed", "interrupted") or source == "chat-interrupted":
        level = "info" if status == "cancelled" else "warning"
        main = Item(id=f"{turn_id}#outcome", seq=main_slot, kind="notice", at=at, data={"text": content, "level": level})
    else:
        data = {"text": content, "attachments": [], "messageKind": (receipt or {}).get("messageKind") or result.get("messageKind") or "final_answer",
                "options": (receipt or {}).get("options", result.get("options")), **extra}
        if route:
            data.update(runtime=route[0], provider=route[1] or None, model=route[2] or None)
        if (receipt or {}).get("answerCut"):
            data["stopped"] = {"text": CUT_ANSWER, "level": "warning", "status": status or "completed"}
        main = Item(id=turn_id, seq=main_slot, kind="assistant", at=at, data=data)
    # A recent page may omit the user boundary; keep the turn's own recorded timing/spend on its final item.
    duration = result.get("elapsedMs")
    if type(duration) in (int, float) and 0 <= duration < float("inf"):
        main.data["durationMs"] = duration
    for key in ("usage", "proof"):
        value = (receipt or {}).get(key) or raw.get(key) or result.get(key)
        if isinstance(value, dict):
            main.data[key] = value
    classify_proof = getattr(summary_meaning, "proof", None)
    if "proof" not in main.data and callable(classify_proof):
        main.data["proof"] = classify_proof(main.data["text"] if main.data.get("level") == "error" else content)
    return [*activity, main], route or previous


def hidden_activity(turn: dict[str, Any], start: int, commands: Any = None) -> list[Item]:
    """The rows a saved turn folds into its "more activity" notice (its activity from ``start`` on), for a person
    who opens them. They live inside that notice, not in the thread, so their seq is only their order."""
    turn_id, at = str(turn["turnId"]), turn.get("createdAt")
    metadata = turn.get("metadata") if isinstance(turn.get("metadata"), dict) else {}
    items: list[Item] = []
    for index, segment in enumerate(saved_activity(turn)[max(0, int(start)):]):
        if segment["kind"] == "tool":
            segment = with_command(segment, commands)
            items.append(tool_item(segment, f"{turn_id}#tool-{segment['id']}", index, segment.get("at") or at, finished=True))
        elif segment["kind"] == "assistant_message":
            items.append(Item(id=f"{turn_id}#{segment['id']}", seq=index, kind="assistant", at=at,
                              data={"text": segment["text"], "attachments": [], "messageKind": segment.get("messageKind") or "mid_report"}))
        else:
            text, cut = _clip(segment["text"])
            items.append(Item(id=f"{turn_id}#more-reasoning-{index}", seq=index, kind="reasoning", at=at,
                              data={"summary": text, "hidden": False, **({"truncated": True} if cut else {})}))
    return items


# -- a running turn ----------------------------------------------------------------------------


from .. import proofs_a_native_sessions as _native_proofs


# What a capacity notice says once its wait is over (a later "runtime.done" leaves these alone).
_CAPACITY_SETTLED = frozenset({
    "Continued after a temporary connection problem.", "Continued after temporary model capacity.",
    "Could not reach the model; the retries ran out. Progress was retained.", "Capacity recovery stopped. Progress was retained.",
    "Stopped while waiting for the connection to come back.", "Stopped while waiting for model capacity.",
})


class LiveTurn:
    """The events of one running turn as item events; ``apply`` is applyNeyviaChatStreamEvents.

    Items carry the ids and slots ``turn_items`` gives the saved turn, so a client that reads the
    session after the turn ends replaces its live rows instead of duplicating them.
    """

    def __init__(self, session_id: str, turn_id: str, ordinal: int):
        self.session_id, self.turn_id, self.ordinal = session_id, turn_id, ordinal
        self.items: dict[str, Item] = {}
        self.context: ContextUsage | None = None
        self._slot = 0
        self._identity = ""
        self._answer_id = ""
        self._message_count = 0
        self._last_reasoning: dict[str, Any] | None = None
        self._calls: dict[str, dict[str, Any]] = {}
        self._call_count = 0
        self._started: dict[str, float] = {}
        self._compaction: Item | None = None
        self._measuring: Item | None = None  # the completed compaction whose first post-compaction call has not reported yet
        self._capacity: Item | None = None
        self._notices = 0
        self._steers = 0
        self._hidden: set[str] = set()  # rows past the slot budget, counted by the live "more activity" notice
        self._hidden_items: dict[str, Item] = {}  # those rows, kept for a person who opens the notice
        from ..chat_message_events import AnswerParts
        self._answers = AnswerParts()  # earlier rounds' answers stay in the reply slot (plans/41/keep-replies.md)
        self._reply_finished = False  # the final reply fully arrived and nothing has started since (run.reply)

    def _overflow(self, out: list[dict[str, Any]], key: str, at: Any) -> None:
        """A long turn past its row budget keeps showing that it works: one notice row, the same "more" row a saved
        turn shows, whose count grows live (an answer streamed past the budget is saved with the turn)."""
        if not key.startswith("message-"):
            self._hidden.add(key)
        text = more_activity_text(len(self._hidden)) if self._hidden else "More activity is not shown."
        item_id = f"{self.turn_id}#more"
        existing = self.items.get(item_id)
        if existing is not None and existing.data.get("text") == text:
            return
        more = {"turnId": self.turn_id, "live": True, "count": len(self._hidden)}
        item = Item(id=item_id, seq=existing.seq if existing else seq_for(self.ordinal, TEXT_SLOT - 1),
                    kind="notice", at=existing.at if existing else _iso(at), data={"text": text, "level": "info", "more": more})
        self.items[item_id] = item
        out.append(self._event("item.updated" if existing else "item.added", item))

    def hidden_items(self) -> list[Item]:
        """The rows this turn folded into its "more activity" notice, in order."""
        return list(self._hidden_items.values())

    def _event(self, kind: str, item: Item) -> dict[str, Any]:
        return {"type": kind, "sessionId": self.session_id, "item": item.public()}

    def _delta(self, item_id: str, text: str) -> dict[str, Any]:
        return {"type": "item.delta", "sessionId": self.session_id, "itemId": item_id, "textDelta": text}

    def _next_slot(self) -> int | None:
        if self._slot >= TEXT_SLOT - 1:  # the last activity slot is the "more activity" notice, as in a saved turn
            return None
        self._slot += 1
        return self._slot - 1

    def _add(self, out: list[dict[str, Any]], key: str, kind: str, data: dict[str, Any], at: Any) -> Item | None:
        slot = self._next_slot()
        if slot is None:
            self._overflow(out, key, at)
            hidden = Item(id=f"{self.turn_id}#{key}", seq=len(self._hidden_items), kind=kind, at=_iso(at), data=data)
            self._hidden_items[hidden.id] = hidden
            return hidden
        item = Item(id=f"{self.turn_id}#{key}", seq=seq_for(self.ordinal, slot), kind=kind, at=_iso(at), data=data)
        self.items[item.id] = item
        out.append(self._event("item.added", item))
        return item

    @_native_proofs.live_contract
    def apply(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict):
                continue
            kind, message = str(event.get("kind") or ""), str(event.get("message") or "")
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            self._answers.feed(event)
            self._reply_mark(out, kind, data, event.get("at"))
            if kind == "runtime.answer_start":
                self._start_answer(data)
            elif kind == "runtime.mid_report" and message:
                self._append_answer(out, {**data, "messageKind": "mid_report"}, message, event.get("at"))
            elif kind == "runtime.answer_end":
                identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")])
                answer = self.items.get(self._answer_id)
                if identity == self._identity and answer is not None and data.get("messageKind"):
                    answer.data["messageKind"] = data["messageKind"]
                    out.append(self._event("item.updated", answer))
            elif kind == "runtime.answer_delta" and message:
                self._append_answer(out, data, message, event.get("at"))
            elif kind == "runtime.reasoning_summary_delta" and message:
                # One block per provider reasoning item (Codex names it), at its own place between the tool calls.
                self._reasoning(out, message, "reasoning_summary", str(data.get("itemId") or ""), event.get("at"))
            elif kind == "runtime.reasoning_withheld" and message:
                # One plain line per turn for reasoning the provider kept encrypted; the chat shows it only when the
                # turn shares no summary at all (nxTransparencyModel hides it beside real text).
                if f"{self.turn_id}#reasoning-withheld" not in self.items:
                    self._add(out, "reasoning-withheld", "reasoning", {"summary": None, "hidden": True, "exposure": "withheld",
                                                                       "notice": message[:300]}, event.get("at"))
                self._last_reasoning = None
            elif kind == "runtime.thinking_delta" and data.get("source") == _PROVIDER_REASONING and message:
                identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")])
                self._reasoning(out, message, "thinking_text", identity, event.get("at"))
            elif kind == "runtime.options" and data.get("options"):
                answer = self.items.get(self._answer_id)
                if answer is not None:
                    answer.data.update(options=data["options"], engine=data.get("engine"))
                    out.append(self._event("item.updated", answer))
            elif kind == "runtime.tool":
                self._tool(out, event, data, message)
            elif kind == "runtime.user_steer" and (message or data.get("attachments")):
                self._steers += 1
                self._add(out, f"steer-{self._steers}", "user", {"text": message, "attachments": _attachments(data), "steered": True}, event.get("at"))
            elif kind in ("runtime.stream_error", "runtime.error", "runtime.failed"):
                self._notices += 1
                text = message or "The provider stream ended before the reply completed."
                self._add(out, f"notice-{self._notices}", "notice", failure_notice(text), event.get("at"))
            elif kind == "runtime.progress":
                self._progress(out, event, data, message)
            elif kind == "runtime.done" and self._capacity is not None and self._capacity.data.get("text") not in _CAPACITY_SETTLED:
                # The turn ended during a wait (Stop, or the runtime gave up): never leave a "retrying in Ns" behind.
                transport = self._capacity.data.get("retryKind") == "transport"
                self._capacity.data["text"] = (("Stopped while waiting for the connection to come back." if transport
                                                else "Stopped while waiting for model capacity.") if str(event.get("status") or "") == "cancelled"
                                               else ("Could not reach the model; the retries ran out. Progress was retained." if transport
                                                     else "Capacity recovery stopped. Progress was retained."))
                out.append(self._event("item.updated", self._capacity))
        return out

    def _reply_mark(self, out: list[dict[str, Any]], kind: str, data: dict[str, Any], at: Any) -> None:
        """Tell the broker when the turn's final reply has fully arrived, and when the turn works on after it.

        The broker writes it on the run at once, so a restart during the after-turn work (checks, judge, memory,
        proof) ends the turn as completed with a note instead of interrupted or failed (18 Nov, robot24)."""
        before, self._reply_finished = self._reply_finished, reply_finished(self._reply_finished, kind, data)
        if self._reply_finished != before or self._reply_finished and kind == "runtime.answer_end":
            out.append({"type": "run.reply", "sessionId": self.session_id, "finished": self._reply_finished, "at": at})

    def _start_answer(self, data: dict[str, Any]) -> None:
        identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")])
        if identity != self._identity:
            self._identity = identity
            self._answer_id = ""
            self._last_reasoning = None

    def _append_answer(self, out: list[dict[str, Any]], data: dict[str, Any], text: str, at: Any) -> None:
        if any(key in data for key in ("responseId", "itemId", "outputIndex")):
            self._start_answer(data)
        self._last_reasoning = None
        answer = self.items.get(self._answer_id)
        if answer is None:
            self._message_count += 1
            if self._slot >= TEXT_SLOT - 1:
                answer = self._latest_reply(out, text, at)
            else:
                answer = self._add(out, f"message-{self._message_count}", "assistant", {"text": text, "attachments": []}, at)
            self._answer_id = answer.id
        else:
            answer.data["text"] += text
            out.append(self._delta(answer.id, text))
        kind = data.get("messageKind")
        if kind and answer.data.get("messageKind") != kind:
            answer.data["messageKind"] = kind
            out.append(self._event("item.updated", answer))

    def _latest_reply(self, out: list[dict[str, Any]], text: str, at: Any) -> Item:
        """Past the row budget the agent's newest words still show live: one row in the turn's own answer slot, which
        the saved turn's final answer takes over. Each new message replaces its text, but an answer an earlier round
        already gave (before a CL or turn-loop send-back, the goal loop or steering) stays in front of it."""
        from ..chat_message_events import MID_REPORT_SEPARATOR
        existing = self.items.get(self.turn_id)
        rows = {str(row.data.get("text") or "").strip() for row in self.items.values() if row.kind == "assistant" and row.id != self.turn_id}
        earlier = "".join(part + MID_REPORT_SEPARATOR for part in self._answers.mid_reports if part not in rows)
        item = Item(id=self.turn_id, seq=seq_for(self.ordinal, TEXT_SLOT), kind="assistant",
                    at=existing.at if existing else _iso(at), data={"text": earlier + text, "attachments": []})
        self.items[item.id] = item
        out.append(self._event("item.updated" if existing else "item.added", item))
        return item

    def _reasoning(self, out: list[dict[str, Any]], text: str, kind: str, identity: str, at: Any) -> None:
        last = self._last_reasoning
        same = last is not None and (last["identity"] == identity
                                     or kind == "reasoning_summary" and not (identity and last["identity"]))
        if last is not None and last["kind"] == kind and same:
            item = self.items.get(last["id"]) or self._hidden_items[last["id"]]
            piece = text[:max(0, TEXT_LIMIT - len(item.data["summary"]))]
            if piece:
                item.data["summary"] += piece
                if item.id in self.items:  # a folded row grows quietly; its notice already counts it
                    out.append(self._delta(item.id, piece))
            return
        number = sum(1 for item in (*self.items.values(), *self._hidden_items.values()) if item.kind == "reasoning") + 1
        item = self._add(out, f"reasoning-{number}", "reasoning", {"summary": text[:TEXT_LIMIT], "hidden": False}, at)
        self._last_reasoning = {"id": item.id, "kind": kind, "identity": identity} if item else None

    def _tool(self, out: list[dict[str, Any]], event: dict[str, Any], data: dict[str, Any], message: str) -> None:
        if str(data.get("tool") or message) in _NOT_TOOLS:
            return
        event_type = str(data.get("eventType") or "")
        status = str(data.get("toolStatus") or data.get("status") or ("completed" if re.search("output", event_type, re.I) else "started")).lower()
        supplied = str(data.get("callId") or data.get("itemId") or event.get("itemId") or "")
        row = normalize_tool_call({**event, "data": {**data, "tool": str(data.get("tool") or message or "tool"), "status": status}}, 0)
        if supplied:
            row["id"] = supplied
        else:
            self._call_count += 1
            row["id"] = f"tool-call-{self._call_count}"
        self._last_reasoning = None
        previous = self._calls.get(row["id"])
        call = {**previous, **{key: value for key, value in row.items() if value not in ("", None)}} if previous else row
        call["status"] = "failed" if call.get("error") else (row["status"] if row["status"] in _OK | _FAILED | {"running"} else "started")
        self._calls[row["id"]] = call
        at = event.get("at")
        started = self._started.setdefault(row["id"], at if isinstance(at, (int, float)) else 0.0)
        finished_now = call["status"] in _OK | _FAILED
        duration = int((at - started) * 1000) if finished_now and isinstance(at, (int, float)) and started else None
        item_id = f"{self.turn_id}#tool-{row['id']}"
        existing = self.items.get(item_id)
        folded = self._hidden_items.get(item_id)
        if folded is not None:
            self._hidden_items[item_id] = tool_item(call, item_id, folded.seq, folded.at, finished=False, duration_ms=duration)
            return
        if existing is None:
            slot = self._next_slot()
            if slot is None:
                self._overflow(out, "tool-" + row["id"], at)
                self._hidden_items[item_id] = tool_item(call, item_id, len(self._hidden_items), _iso(at), finished=False)
                return
            item = tool_item(call, item_id, seq_for(self.ordinal, slot), _iso(at), finished=False)
            self.items[item_id] = item
            out.append(self._event("item.added", item))
        else:
            item = tool_item(call, item_id, existing.seq, existing.at, finished=False, duration_ms=duration)
            self.items[item_id] = item
            out.append(self._event("item.updated", item))

    def _progress(self, out: list[dict[str, Any]], event: dict[str, Any], data: dict[str, Any], message: str) -> None:
        event_type = str(data.get("eventType") or "")
        if event_type in {"turn.capacity_wait", "turn.capacity_retry", "turn.transport_wait", "turn.transport_retry"}:
            retry_kind = "transport" if event_type.startswith("turn.transport") else "capacity"
            if self._capacity is None:
                self._capacity = self._add(out, "capacity", "notice", {"text": message[:1000], "level": "info", "retryKind": retry_kind},
                                           event.get("at"))
            else:
                self._capacity.data["text"] = message[:1000]
                self._capacity.data["retryKind"] = retry_kind
                out.append(self._event("item.updated", self._capacity))
            # The run itself shows the wait as a live countdown with its Stop (the broker keeps it on the run).
            waiting = None
            if event_type.endswith("_wait"):
                waiting = {"reason": retry_kind, "attempt": data.get("attempt") or 1, "retryInSeconds": data.get("waitSeconds") or 0,
                           "message": str(data.get("reason") or message)[:300], "model": data.get("model"),
                           "since": _iso(event.get("at")) or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
            out.append({"type": "run.waiting", "sessionId": self.session_id, "waiting": waiting})
            return
        if self._capacity is not None and event_type in {"turn.completed", "turn.failed"}:
            transport = self._capacity.data.get("retryKind") == "transport"
            self._capacity.data["text"] = (("Continued after a temporary connection problem." if transport
                                            else "Continued after temporary model capacity.") if event_type == "turn.completed"
                                           else ("Could not reach the model; the retries ran out. Progress was retained." if transport
                                                 else "Capacity recovery stopped. Progress was retained."))
            out.append(self._event("item.updated", self._capacity))
            return
        if event_type == "model.usage" and isinstance(data.get("usage"), dict):
            out.append({"type": "usage.updated", "sessionId": self.session_id, "usage": data["usage"]})
            return
        if event_type == "model.answer_cut":
            answer = self.items.get(self._answer_id)
            if answer is not None:  # the line under the answer that a turn which stopped early has too
                answer.data["stopped"] = {"text": CUT_ANSWER, "level": "warning", "status": "completed"}
                out.append(self._event("item.updated", answer))
            return
        if event_type in _START_PHASES:
            # Release QA M16: the start-up steps (workspace, harness, tools, first model call) reach the chat as the
            # run's phase, so the person sees what is happening from the first second instead of a bare "Working".
            out.append({"type": "run.phase", "sessionId": self.session_id,
                        "phase": {"eventType": event_type, "text": message[:200], "stage": data.get("phase"),
                                  "since": _iso(event.get("at")) or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}})
            return
        if event_type == "context.compaction.started" and self._compaction is None:
            self._compaction = self._add(out, f"compaction-{len(self.items) + 1}", "compaction",
                                         {"state": "started", "beforeTokens": None, "afterTokens": None, "text": message[:300]}, event.get("at"))
            policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
            window, trigger = policy.get("contextTokens"), policy.get("triggerTokens")
            # Only a window the policy knew (models.dev or an owner override); an assumed one is not shown as a size.
            if isinstance(window, int) and not isinstance(window, bool) and window > 0 and policy.get("windowKnown") is True:
                # The compaction policy is the only place a Native run records its context window.
                self.context = ContextUsage(window_tokens=window, auto_compact_tokens=trigger if isinstance(trigger, int) else None,
                                            source="neyvia-compaction-policy", updated_at=_iso(event.get("at")),
                                            window_source=str(policy.get("metadataSource") or "") or None)
                out.append({"type": "context.updated", "sessionId": self.session_id, "context": asdict(self.context)})
        elif event_type == "context.usage" and type(data.get("inputTokens")) is int:
            self.context = native_context(data, event.get("at"))
            out.append({"type": "context.updated", "sessionId": self.session_id, "context": asdict(self.context)})
        elif event_type == "context.compaction.completed" and self._compaction is not None:
            # "before" is the provider's input for the last call before this compaction; "after" arrives with the
            # first call after it (context.compaction.measured below).
            self._compaction.data.update(state="completed", text=message[:300] or self._compaction.data["text"],
                                         beforeTokens=_token_count(data.get("beforeTokens")), afterTokens=None)
            out.append(self._event("item.updated", self._compaction))
            self._measuring, self._compaction = self._compaction, None
        elif event_type == "context.compaction.failed" and self._compaction is not None:
            # A failed compaction ends its card with the reason instead of leaving it on "started" (12 Nov); a later
            # compaction in the same turn then gets its own card.
            reason = str(data.get("reason") or "").strip()
            self._compaction.data.update(state="failed", text=("Earlier messages could not be summarized: " + reason)[:300]
                                         if reason else "Earlier messages could not be summarized.")
            out.append(self._event("item.updated", self._compaction))
            self._compaction = None
        elif event_type == "context.compaction.mechanical" and self._compaction is not None:
            # The summary model failed, so the oldest messages were trimmed instead; "completed" follows.
            self._compaction.data.update(text="The summarizer did not answer, so the oldest messages were trimmed instead.")
            out.append(self._event("item.updated", self._compaction))
        elif event_type == "context.compaction.measured" and self._measuring is not None:
            self._measuring.data.update(beforeTokens=_token_count(data.get("beforeTokens")), afterTokens=_token_count(data.get("afterTokens")))
            out.append(self._event("item.updated", self._measuring))
            self._measuring = None
