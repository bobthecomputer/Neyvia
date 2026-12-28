"""Capacity recovery within an existing Codex thread, never a replay of its tools."""

from __future__ import annotations

from typing import Any

from .model_capacity import CONTINUE_TEXT, CapacityBudgetExhausted, attempt_record, capacity_wait, initial_delay, is_capacity


def turn_failure(method: str, turn: dict[str, Any], provider_error: str) -> dict[str, Any] | None:
    """Keep the provider's actual failure, not a generic empty-answer error."""
    if method != "turn/failed" and str(turn.get("status") or "") in {"completed", ""}:
        return None
    error = turn.get("error") if isinstance(turn.get("error"), dict) else {}
    message = str(error.get("message") or provider_error)[:1000]
    return {"code": "executor_failed", "stage": "turn", "status": turn.get("status"),
            **({"message": message} if message else {})}


def safe_fresh_retry(streamed: dict[str, Any]) -> bool:
    """A fresh executor is safe only before it produced text, tools or steering.

    Initialize can stall on a cold Windows start. Once that owned process has
    been stopped, no thread or model input exists to replay. An unconfirmed
    stop, tool startup error or any accepted work stays fail-closed.
    """
    failure = streamed.get("failure") or {}
    untouched = not (streamed.get("capacityRetry", {}).get("attempts")
                     or streamed.get("toolEvents") or failure.get("partialOutput")
                     or streamed.get("steered"))
    return bool(untouched and (
        failure.get("stage") == "turn"
        or (failure.get("stage") == "initialize"
            and failure.get("processTreeStopped") is True
            and not streamed.get("externalSessionId"))
    ))


class CapacityRetry:
    """Back off until capacity returns or the user stops.

    The same thread and model are kept; completed tool calls, usage and steering
    acknowledgements stay in place. Waits follow ``model_capacity.wait_seconds``
    (15 s, doubling to a minute, jitter; ``NEYVIA_CAPACITY_RETRY_DELAY_SECONDS``
    overrides the start). No attempt cap: capacity alone must not abandon an
    unattended task. Time spent waiting is not charged to the turn's own deadline,
    but the total wait is bounded by ``model_capacity.capacity_budget`` (4 h,
    ``NEYVIA_CAPACITY_WAIT_SECONDS``): past it the turn ends held, its failure
    saying so in the words Night Shift's capacity resume continues from, on the
    same thread.
    """

    def __init__(self) -> None:
        self.delay = initial_delay()
        self.attempts: list[dict[str, Any]] = []
        self.due: float | None = None
        self.pending: dict[str, Any] | None = None
        self.active_tools: set[str] = set()
        self.turn_accepted = False
        self.last_params: dict[str, Any] = {}
        self.waited_seconds = 0.0

    def observe_tool(self, method: str, item: dict[str, Any]) -> None:
        key = str(item.get("id") or item.get("callId") or "unknown")
        if method == "item/started":
            self.active_tools.add(key)
        else:
            self.active_tools.discard(key)

    def schedule(self, failure: dict[str, Any], *, now: float, thread_id: str,
                 turn_id: str, asked_user: bool) -> dict[str, Any] | None:
        reason = str(failure.get("message") or failure.get("detail") or "")
        if not thread_id or asked_user or not is_capacity(reason, failure.get("code")):
            return None
        wait = capacity_wait(len(self.attempts) + 1, self.waited_seconds, base=self.delay, rate_limited="rate" in reason.lower())
        if wait is None:  # the wait budget is spent: end the turn held instead of waiting forever
            held = CapacityBudgetExhausted(reason, attempts=len(self.attempts) + 1, waited=self.waited_seconds)
            failure.update(message=str(held), capacityHeld=True, attempts=held.attempts, waitedSeconds=round(held.waited))
            return None
        # Only the failed model request is continued. Tools stay in the same
        # thread. If turn/start itself was rejected, resend its unaccepted input.
        self.pending = {**self.last_params, "threadId": thread_id}
        unresolved = sorted(self.active_tools)
        if self.turn_accepted:
            text = CONTINUE_TEXT
            if unresolved:
                text += (" Tool calls without a completion receipt: " + ", ".join(unresolved)
                         + ". Reconcile their process status and saved output first. They may still be running; "
                         "do not launch replacements or repeat their side effects.")
            self.pending["input"] = [{"type": "text", "text": text}]
        self.due = now + wait
        self.waited_seconds += wait
        record = attempt_record(len(self.attempts) + 1, wait, reason, threadId=thread_id, failedTurnId=turn_id)
        if unresolved:
            record["unresolvedToolIds"] = unresolved
        self.attempts.append(record)
        return record

    def take(self, now: float) -> dict[str, Any] | None:
        if self.due is None or now < self.due:
            return None
        params = self.pending
        self.due, self.pending = None, None
        self.turn_accepted = False
        return params
