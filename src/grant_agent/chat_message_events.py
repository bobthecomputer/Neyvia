"""Coalesce public assistant deltas into durable messages, preserving event order."""
from __future__ import annotations

import json
import re


def message_events(events):
    buffered = None
    identity = ""
    number = 0
    for event in events:
        kind = str(event.get("type") or event.get("kind") or "").lower()
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if kind == "runtime.mid_report":
            # Stream framing may split a long note. Its identity keeps those
            # pieces together, exactly as the live chat projection does.
            kind = "runtime.answer_delta"
            data = {**data, "messageKind": "mid_report"}
        if kind == "runtime.answer_end":
            supplied = any(key in data for key in ("responseId", "itemId", "outputIndex"))
            end_identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")]) if supplied else identity
            if buffered and end_identity == identity and data.get("messageKind"):
                buffered["data"]["messageKind"] = data["messageKind"]
            continue
        if kind in {"runtime.answer_start", "runtime.answer_delta"}:
            supplied = any(key in data for key in ("responseId", "itemId", "outputIndex"))
            next_identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")]) if supplied else identity
            if next_identity != identity:
                if buffered:
                    yield buffered
                    buffered = None
                identity = next_identity
            if kind == "runtime.answer_start":
                yield event
                continue
            if not buffered:
                number += 1
                buffered = {"kind": "runtime.assistant_message", "message": "", "data": {"messageNumber": number,
                            "messageKind": data.get("messageKind") or "mid_report"}}
            if data.get("messageKind"):
                buffered["data"]["messageKind"] = data["messageKind"]
            buffered["message"] += str(event.get("message") or "")
            continue
        if buffered:
            yield buffered
            buffered = None
        yield event
    if buffered:
        yield buffered


# -- replies the model already gave (10 Nov, plans/41/keep-replies.md) -----------------------------------------------
# A turn can run several rounds: the goal loop, the CL "task remains unfinished" send-back, the turn-loop send-back
# and steering continue it after the model already answered. Each earlier answer is kept as its own part of the reply
# (a mid-report), and a turn that fails, times out, is stopped or loses its worker keeps every answer already streamed,
# with one plain line saying why it stopped. Never just an error.

MID_REPORT_SEPARATOR = "\n\n---\n\n"
STOPPED_PREFIX = "The run stopped before it finished: "
_CONTINUE_EVENT_TYPES = frozenset({"turn.continue", "turn.loop_sendback", "turn.steer_applied"})


def is_continuation(event: dict) -> bool:
    """True for the stream event that starts another round of the same turn after the model replied."""
    kind = str(event.get("type") or event.get("kind") or "").lower()
    if kind == "runtime.user_steer":
        return True
    if kind != "runtime.progress":
        return False
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    return data.get("eventType") in _CONTINUE_EVENT_TYPES or isinstance(data.get("goalLoop"), dict)


class AnswerParts:
    """The answers of one turn, fed its stream events in order.

    A message the model followed with a tool call was commentary ("Let me check"), not an answer. At each continuation
    the latest answer becomes a mid-report; ``parts()`` adds the current round's answer. The same rule serves the
    saved reply, a failed turn's kept text and the restart recovery, so they always agree.
    """

    def __init__(self) -> None:
        self.mid_reports: list[str] = []
        self._identity = ""
        self._current = ""      # the message streaming now
        self._answer = ""       # the latest message no tool call followed
        self._last_message = ""  # the latest message at all

    def _close(self) -> None:
        if self._current.strip():
            self._answer = self._last_message = self._current
        self._current = ""

    def feed(self, event: dict) -> None:
        kind = str(event.get("type") or event.get("kind") or "").lower()
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if kind in {"runtime.answer_start", "runtime.answer_delta", "runtime.assistant_message"}:
            supplied = any(key in data for key in ("responseId", "itemId", "outputIndex"))
            identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")]) if supplied else self._identity
            if identity != self._identity or kind == "runtime.assistant_message":
                self._close()
                self._identity = identity
            if kind != "runtime.answer_start":
                self._current += str(event.get("message") or "")
            if kind == "runtime.assistant_message":
                self._close()
        elif kind == "runtime.tool":
            self._close()
            self._answer = ""  # what came before a tool call was commentary
        elif is_continuation(event):
            self._close()
            answer = self._answer.strip()
            if answer and (not self.mid_reports or self.mid_reports[-1] != answer):
                self.mid_reports.append(answer)
            self._answer = ""

    def parts(self) -> list[str]:
        """Every answer of the turn in order: the mid-reports, then this round's answer when it has one."""
        latest = (self._current if self._current.strip() else self._answer).strip()
        found = list(self.mid_reports)
        if latest and (not found or found[-1] != latest):
            found.append(latest)
        if not found and self._last_message.strip():
            found.append(self._last_message.strip())  # only commentary arrived: keep it rather than nothing
        return found


def reply_finished(before: bool, kind: str, data: dict) -> bool:
    """Whether the turn's final reply has fully arrived and no work followed it, after this event of its stream."""
    if kind == "runtime.answer_end" and data.get("messageKind") == "final_answer":
        return True
    if kind in ("runtime.answer_start", "runtime.mid_report") or kind == "runtime.tool" and str(
            data.get("toolStatus") or data.get("status") or (
                "completed" if re.search("output", str(data.get("eventType") or ""), re.I) else "started")).lower() in (
                    "started", "running", "in_progress"):
        return False
    return before


def answer_parts(events) -> list[str]:
    reader = AnswerParts()
    for event in events:
        if isinstance(event, dict):
            reader.feed(event)
    return reader.parts()


def with_mid_reports(parts: list[str], reply: str) -> str:
    """A finished reply with the earlier rounds' answers it does not already contain in front of it."""
    text = str(reply or "").strip()
    if not text or len(parts) < 2:
        return str(reply or "")
    earlier = [part for part in parts[:-1] if part.strip() and part.strip() not in text]
    return MID_REPORT_SEPARATOR.join([*earlier, text]) if earlier else str(reply or "")


def stopped_reply(parts: list[str], reason: str) -> tuple[str, str]:
    """``(kept answer, stop line)`` for a turn that ended early; the kept answer is '' when nothing was streamed."""
    why = " ".join(str(reason or "").split())[:400] or "it ended without a result."
    if why[-1] not in ".!?":
        why += "."
    return MID_REPORT_SEPARATOR.join(part.strip() for part in parts if part.strip()), STOPPED_PREFIX + why
