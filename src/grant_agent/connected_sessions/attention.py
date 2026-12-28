"""Evidence for an actionable request, shared by inventory, chat and overview.

Age alone never answers a question. A later user turn, a replaced run or
an ended asking run does make its old request irrelevant.
"""
from __future__ import annotations

from typing import Any
from .seen import _epoch


def request_attention(question: dict[str, Any] | None, run: dict[str, Any] | None = None,
                      last_user_at: str | None = None, *, session_status: str | None = None, last_message_at: str | None = None) -> dict[str, Any]:
    run = run or {}
    request = run.get("pendingRequest")
    if isinstance(request, dict) and run.get("state") in {"waiting_input", "waiting_approval"}:
        return {"kind": request.get("kind") or "approval", "requestId": request.get("requestId"),
                "relevant": True, "reason": None}
    if not question:
        return {"relevant": False, "reason": None}
    reason = None
    asked = _epoch(question.get("createdAt"))
    user = _epoch(last_user_at)
    started = _epoch(run.get("startedAt"))
    ended = _epoch(run.get("updatedAt"))
    if question.get("status", "pending") != "pending":
        reason = "This question was already answered or withdrawn."
    elif asked and user and user > asked:
        reason = "The chat continued after this question."
    elif question.get("resumeChat") and asked and started and started > asked:
        reason = "A newer turn replaced this request."
    elif (question.get("resumeChat") and run.get("state") in {"interrupted", "cancelled", "failed", "stopped"}
          and (not asked or not ended or ended >= asked)):
        reason = "The turn that asked did not finish."
    elif question.get("acrossTurns"):
        # Asked by Neyvia for an agent told to end its turn and continue on the answer (the browser's site and
        # Send / Pay stops): the agent's own reply and its ended run are expected, not the chat moving on
        # (11 Dec: the Send card was retired 6 s after it was asked). Only Paul's next message or answer ends it.
        reason = None
    elif asked and (_epoch(last_message_at) or 0) > asked:
        reason = "The chat moved on after this question."
    elif asked and started and started > asked:
        reason = "A newer turn replaced this request."
    elif run.get("state") in {"completed", "interrupted", "cancelled", "failed", "stopped"} and (
            not asked or not ended or asked <= ended or session_status != "working"):
        reason = "The run that asked has ended."
    elif session_status is not None and (session_status not in {"working", "waiting_input", "waiting_approval"}
                                         or not run and session_status != "working"):
        reason = "This chat is no longer waiting for an answer."
    return {"kind": "question", "requestId": question.get("questionId"), "createdAt": question.get("createdAt"),
            "text": question.get("question"), **({"acrossTurns": True} if question.get("acrossTurns") else {}),
            "relevant": reason is None, "reason": reason}


def current_run_reading(session: dict[str, Any], run: dict[str, Any], attention: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Resolve a cached inventory/tail against this read's authoritative run.

    A later observation clock is not a new turn. Only an authored message or
    actual turn start after the run can supersede that run's terminal state.
    """
    state = run.get("state")
    ended = _epoch(run.get("updatedAt")) or 0
    newer = (_epoch(session.get("last_user_at")) or 0) > ended or (
        session.get("status") == "working" and (_epoch(session.get("status_since")) or 0) > ended)
    if state in {"completed", "failed", "interrupted", "cancelled"} and not newer:
        if attention.get("acrossTurns"):
            return state, attention  # asked for after the turn: the ended run is expected
        return state, {"relevant": False, "reason": "The run that asked has ended."} if attention.get("relevant") else attention
    if state in {"queued", "running", "waiting_input", "waiting_approval"}:
        if run.get("pendingRequest"):
            attention = request_attention(None, run)
        return state, attention
    return session.get("status") or state, attention
