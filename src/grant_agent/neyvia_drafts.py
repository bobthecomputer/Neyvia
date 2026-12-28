"""Independent text replies for an explicit /parallel request on the private Mac.

Only the original shared paragraph and one original task reach each decoder
request. The SDK keeps the full prompt and ordered result. No task has tools.
"""
from __future__ import annotations

import asyncio
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone

_COMMAND = re.compile(r"^/parallel(?=\s|$)")
_BREAK = re.compile(r"\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*")
_RESERVED = re.compile(
    r"neyvia-ui|fluxio_event:|<\||\|>|</?(?:think|tool_call)>|"
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\u2028\u2029\ufffd\ud800-\udfff]", re.I)
_FENCE = re.compile(r"\x60{3}[a-z0-9_+#.-]*[ \t]*\r?\n(.*?)\r?\n\x60{3}", re.I | re.S)
_PLAIN = re.compile(r"\b(?:no markdown|no (?:code )?fences|without markdown|sans (?:blocs? de code|markdown))\b", re.I)
_INSTRUCTIONS = (
    "You are writing a standalone text reply in Neyvia. Use the user's rules and only the material in this "
    "message. You have no tools, workspace access, or previous conversation here. Never claim to have "
    "taken actions. Give the requested result directly, in the requested language and format. Keep any "
    "supplied headings exactly. You have ONE assigned item. Other items have their own replies. Complete "
    "your item once. Do not invent extra tasks or titles. Skip greetings and sign-offs unless requested. "
    "Before responding, "
    "check every condition, including units, ordering, limits and exceptions. For code, mentally trace "
    "normal and boundary inputs and check the language's built-in operations. Respect the requested "
    "signatures and output only plain source if a file is requested."
)
NEED = "Prepare the independent drafts in the order requested."
USAGE = ("Start a new Q6 chat with Parallel drafts, Low, Read only and No folder. "
         "Use text only. Put the shared instructions after /parallel, then 2–16 separate tasks. "
         "Leave a blank line between paragraphs.")


def requested(text):
    return isinstance(text, str) and bool(_COMMAND.match(text))


@dataclass(frozen=True)
class Plan:
    shared: str
    parts: tuple[str, ...]


def prepare(text):
    if not requested(text):
        return None
    if len(text) > 24576 or _RESERVED.search(text) or "\r" in text.replace("\r\n", ""):
        raise ValueError("Use plain text without app commands or control characters.")
    shared, *parts = (p.strip() for p in _BREAK.split(text[len("/parallel"):].strip()))
    if not shared or not 2 <= len(parts) <= 16 or not all(parts):
        raise ValueError(USAGE)
    if (len(text.encode()) > 24576 or len(shared.encode()) > 4096
            or any(len(p.encode()) > 6144 for p in parts)):
        raise ValueError("Use at most 4 KB of shared instructions, 6 KB per task and 24 KB in all.")
    return Plan(shared, tuple(parts))


def _enabled():
    from . import neyvia_metal as metal
    return metal._draft_turn() and os.environ.get("NEYVIA_METAL_PARALLEL") == "1"


def for_turn(selected, authored, turn):
    from . import neyvia_metal as metal
    plan = prepare(authored)
    if plan is None:
        return None
    if (selected.agent_role != "chat" or selected.permission_mode != "read-only"
            or selected.allow_mutations or selected.goal_mode or selected.reasoning_effort != "low"
            or selected.transport != "chat-completions" or not turn or authored != selected.authored_request
            or not _enabled() or not (path := metal.socket_path(selected))
            or not metal._document_span(authored, turn, require_edit=False)):
        raise ValueError(USAGE)
    budget = min(selected.max_output_tokens or 16384, 16384)
    limit = min(2048, (budget - 64) // len(plan.parts))
    if limit < 128:
        raise ValueError("The reply limit is too low. Request fewer parts or allow more output.")
    return Drafts(plan, limit, path)


def _require(ok):
    if not ok:
        raise ValueError("Q6 did not return every part of the parallel reply.")


def _format(text, shared):
    _require(isinstance(text, str) and not _RESERVED.search(text))
    text = text.strip()
    # Respect an explicit request for unfenced content. Never unwrap nested
    # fences or change any other formatting inside a returned section.
    if _PLAIN.search(shared) and (match := _FENCE.fullmatch(text)) and "\x60\x60\x60" not in match[1]:
        text = match[1].strip()
    _require(text)
    return text


class Drafts:
    def __init__(self, plan, limit, path):
        self.plan, self.limit, self.path = plan, limit, path
        self.consumed = False
        self.usage = []
        self.visible = self.elapsed = None

    def record(self, payload):
        """Keep all child calls in the usage ledger exactly once, including partial runs."""
        if not self.usage:
            return
        from .model_usage import FIELDS
        payload["requestUsage"].extend(dict(entry) for entry in self.usage)
        for key in ("requests", *FIELDS):
            for entry in self.usage:
                if entry.get(key) is None or payload.get(key) is None:
                    payload[key] = None
                    break
                payload[key] += entry[key]
        if payload["totalTokens"] is None:
            payload.update(coverage="partial", reportedByTransport=False)
        payload["parallelDrafts"] = {
            "calls": len(self.usage), "parts": len(self.plan.parts),
            "visibleTokens": self.visible, "wallMs": self.elapsed, "delivered": False,
        }

    async def execute(self, selected, current):
        from . import neyvia_metal as metal
        from .neyvia_dflash import timing

        _require(not self.consumed)
        self.consumed = True
        started = time.monotonic()
        salt = secrets.token_hex(24)
        seed = secrets.randbelow(2**30)

        def live():
            _require(current() and _enabled() and metal.socket_path(selected) == self.path)

        async def run(index, part):
            live()
            entry = {"requests": 1, "model": selected.model, "at": datetime.now(timezone.utc).isoformat()}
            self.usage.append(entry)
            body = {
                "model": selected.model,
                "messages": [{"role": "system", "content": _INSTRUCTIONS},
                             {"role": "user", "content": self.plan.shared + "\n\n" + part}],
                "max_tokens": self.limit, "temperature": 1, "top_p": .95, "top_k": 20,
                "seed": seed + 53 * index, "stream": False,
                "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": "none",
                "cache_prompt": True, "cache_salt": salt,
            }
            response = await client.post(metal.BASE + "/chat/completions", json=body)
            response.raise_for_status()
            reply = response.json()
            stats = timing(reply, selected.model, metal.WINDOW)
            _require(stats and 0 < stats["generated"] <= self.limit)
            usage = reply["usage"]
            entry.update(inputTokens=usage["prompt_tokens"], outputTokens=usage["completion_tokens"],
                         totalTokens=usage["total_tokens"], cachedInputTokens=stats["cached"])
            choice = reply["choices"][0]
            message = choice["message"]
            _require(choice.get("finish_reason") == "stop" and message.get("role") == "assistant"
                     and not message.get("tool_calls") and not message.get("reasoning_content"))
            live()
            return _format(message.get("content"), self.plan.shared)

        live()
        try:
            async with metal.client_options(self.path)["http_client"] as client:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(run(i, part)) for i, part in enumerate(self.plan.parts)]
                live()
                text = "\n\n".join(task.result() for task in tasks)
                _require(len(text.encode()) <= 65536)
                response = await client.post(metal.BASE.removesuffix("/v1") + "/tokenize",
                                             json={"content": text, "add_special": False})
                response.raise_for_status()
                ids = response.json()["tokens"]
                _require(isinstance(ids, list) and 1 <= len(ids) <= self.limit * len(tasks) + 32
                         and all(type(token) is int and token >= 0 for token in ids))
                live()
                self.visible = len(ids)
                return text
        finally:
            self.elapsed = max(1, round(1000 * (time.monotonic() - started)))


def bind(action, selected, gateway, ready, other):
    """The user chose the operation explicitly. Run it after the required needs call."""
    from agents import ToolsToFinalOutputResult
    from .agent_questions import list_questions, question_root
    from .needs_ladder import NATIVE_NEEDS_TOOL

    def current():
        return (ready() and bool(gateway.needs_written) and gateway.permission_mode == "read-only"
                and not gateway.allow_mutations and not asyncio.current_task().cancelling())

    def pending():
        return list_questions(question_root(selected.control_root or selected.root), selected.session_id)

    async def finish(context, results):
        if not ready() or action.consumed:
            return other(context, results)
        _require(len(results) == 1 and results[0].tool.name == NATIVE_NEEDS_TOOL
                 and results[0].output == NEED and current() and not pending())
        try:
            text = await action.execute(selected, current)
        except (ValueError, ExceptionGroup) as error:
            if isinstance(error, ExceptionGroup) and error.split(ValueError)[1] is not None:
                raise
            if not current() or pending():
                return other(context, results)
            return ToolsToFinalOutputResult(is_final_output=True, final_output=(
                "I couldn’t finish every draft safely. Try shorter tasks in a new chat. No partial reply was used."))
        if not current() or pending():
            return other(context, results)
        gateway.pasted_reply = text
        return ToolsToFinalOutputResult(is_final_output=True, final_output=text)

    return finish


def needs_view(action, task, turn, render_brief):
    """Offer the exact operation only on a fresh chat, retaining the complete original for replay."""
    envelope = (f"Write {len(action.plan.parts)} independent drafts. "
                "The local parallel writer has all instructions and will return each reply in order. "
                "Call neyvia_needs once to request the drafts in this chat. No other actions.")

    def render(items):
        visible = render_brief(items) if render_brief else items
        if action.consumed:
            return visible
        # The prompt contract can insert ephemeral host messages before the
        # exact turn. The archive observer independently enforces a fresh chat.
        if (not isinstance(items, list) or not items or items[-1] != {"role": "user", "content": turn}
                or not isinstance(visible, list) or len(visible) != len(items)
                or any(not isinstance(row, dict) or row.get("role") != "user" for row in visible)):
            raise ValueError("Parallel drafts require a fresh chat with only the original request.")
        view = visible[-1]["content"]
        if not isinstance(view, str) or view.count(task) != 1:
            raise ValueError(USAGE)
        return [*visible[:-1], {**visible[-1], "content": view.replace(task, envelope, 1)}]

    return render

