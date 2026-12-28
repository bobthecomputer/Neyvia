"""Public message kinds are turn boundaries, independent of task verification."""
from __future__ import annotations

import json
import os
import uuid

MID_REPORT = "mid_report"
FINAL_ANSWER = "final_answer"

TURN_INSTRUCTIONS = (
    "Message kinds: use neyvia_mid_report(text) for a progress note, then keep working without "
    "waiting for a reply. Your ordinary assistant answer is final: it ends this turn and waits "
    "for the user, even if a goal or CL check is still open. Finish authorized work and checks "
    "before answering finally. For a necessary question use neyvia_ask_user, then stop. "
    "Never put an open question in a final answer and continue as if it were answered."
)


def message_kind(value, default=FINAL_ANSWER):
    """Map provider phases and our persisted vocabulary; never guess from prose."""
    if value in (MID_REPORT, "commentary"):
        return MID_REPORT
    if value in (FINAL_ANSWER, "final"):
        return FINAL_ANSWER
    return default


def sdk_message_kind(result, *, batch_limit=False):
    """A tool batch has no final answer. A completed unphased reply is final."""
    if batch_limit:
        return None
    for item in reversed(result.new_items):
        if getattr(item, "type", "") == "message_output_item":
            raw = item.raw_item
            phase = raw.get("phase") if isinstance(raw, dict) else getattr(raw, "phase", None)
            return message_kind(phase)
    return FINAL_ANSWER if str(getattr(result, "final_output", "") or "").strip() else None


def sdk_answer_end_events(response, response_id=""):
    items = getattr(response, "output", []) or []
    has_tools = any(getattr(item, "type", "") not in {"message", "reasoning"} for item in items)
    for index, item in enumerate(items):
        if getattr(item, "type", "") == "message":
            provider_data = getattr(item, "provider_data", None)
            provider_data = provider_data if isinstance(provider_data, dict) else {}
            # Chat Completions uses a synthetic response.id on response.completed.
            # Retain the actual id used by its preceding start/delta frames.
            identity = provider_data.get("response_id") or response_id or getattr(response, "id", "")
            yield {"kind": "runtime.answer_end", "message": "", "data": {
                "responseId": str(identity or ""), "itemId": str(getattr(item, "id", "") or ""), "outputIndex": index,
                "messageKind": message_kind(getattr(item, "phase", None), MID_REPORT if has_tools else FINAL_ANSWER),
            }}


def mid_report_tool(function_tool):
    @function_tool(name_override="neyvia_mid_report", description_override=(
        "Post a progress note to the chat and keep working immediately. Does not wait for the user "
        "or finish the turn. Use a normal final answer when you are ready to stop."
    ))
    def report(text: str) -> str:
        if not text.strip() or len(text) > 8000:
            raise ValueError("A mid-report needs 1 to 8000 characters")
        data = {"messageKind": MID_REPORT, "itemId": "report-" + uuid.uuid4().hex}
        if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
            print("FLUXIO_EVENT:" + json.dumps({"kind": "runtime.mid_report", "message": text, "data": data}), flush=True)
        return json.dumps({"ok": True, "messageKind": MID_REPORT, "text": text, "continues": True})
    return report
