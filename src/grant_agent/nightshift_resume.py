"""Night Shift keeps going through "model is at capacity": the same session is resumed later, never abandoned.

A harness run that fails or is interrupted because the provider is at capacity (``capacity_error``) does not block
its task. ``schedule`` puts the task back to waiting (still armed), records the session to continue and when the
next attempt is due, and releases the folder lock; the board shows "Waiting for model capacity". The dispatcher
leaves the task alone until ``due`` (``blocked_until``), then ``launch`` continues the saved session with a short
"continue from the saved progress" message (``resume_run``) instead of starting the task from the beginning. When
the session cannot be continued (the app forgot it), the task starts fresh and the receipt says so.

Backoff: 60 s, then doubling to a 15 min ceiling with jitter. Every retry is a new ledger attempt, so the morning
recap shows how many times capacity got in the way.

Ceiling (B24, 15 Oct): the same shared budget every other provider path uses (``model_capacity.capacity_budget``,
4 h, ``NEYVIA_CAPACITY_WAIT_SECONDS``) bounds each task's capacity wait, measured in wall time from its first capacity
failure. When the next retry would fall past it, the task is *held*: blocked, disarmed, its session kept, with a
reason naming the hold (``HOLD_PREFIX``). The owner's Start resumes it: the same session continues and the budget
and backoff start again from the owner's resume. The night's own budgets still apply on top.
"""
from __future__ import annotations

import json
import random
import re
from datetime import datetime, timedelta, timezone

from .model_capacity import NOT_CAPACITY_PATTERN, capacity_budget, is_capacity
from .ui_command_bus import now

# Night Shift reads a finished run's error text (no status or code), so it adds the provider's bare error codes and
# the HTTP 529 wording to the shared matcher; the shared refusals (billing, quota, auth, invalid request) still win.
_RUN_ERROR_WORDS = re.compile(r"\b(?:selected model is at capacity|model.{0,60}(?:at capacity|overloaded)|overloaded_error|"
                       r"server overloaded; retry later|at capacity|capacity_exceeded|rate_limit_exceeded|"
                       r"529 overloaded|HTTP 529)\b", re.I)
FIRST_DELAY_S = 60
MAX_DELAY_S = 900
CONTINUE_MESSAGE = ("Continue the existing task from the progress already saved in this thread. The preceding attempt "
                    "was interrupted by temporary model capacity. Do not repeat completed tool calls or other completed "
                    "actions; finish what is left and report the result.")
RESUME_KEYS = ("sessionId", "attempts", "due", "lastError", "lastRunId", "fresh", "budgetFrom", "budgetAttempts", "held")
HOLD_PREFIX = "Held at model capacity"


def _plan_limit(run) -> dict | None:
    """What a run says when it ended on a used-up plan that opens again at a known time (the broker's hold), or None."""
    held = run.get("held") if isinstance(run, dict) else None
    return held if isinstance(held, dict) and held.get("reason") == "plan_limit" and held.get("resetsAt") else None


def capacity_error(value) -> bool:
    """True when a run's error (or any text) says the model/provider is at capacity or overloaded."""
    if _plan_limit(value):
        return True
    text = value if isinstance(value, str) else (str((value or {}).get("error") or "") if isinstance(value, dict) else "")
    if not text:
        return False
    if is_capacity(text):
        return True
    return not NOT_CAPACITY_PATTERN.search(text) and bool(_RUN_ERROR_WORDS.search(text))


def delay_seconds(attempt: int) -> float:
    """Attempt 1 waits a minute; each further attempt doubles, up to 15 minutes, with up to 20 % jitter."""
    base = min(MAX_DELAY_S, FIRST_DELAY_S * (2 ** max(0, int(attempt) - 1)))
    return base * (1 + random.uniform(0, 0.2))


def _timestamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def blocked_until(task) -> datetime | None:
    """The time before which a capacity-waiting task must not be dispatched, or None."""
    resume = task.get("resume") or {}
    if not resume.get("due"):
        return None
    try:
        due = _timestamp(resume["due"])
    except ValueError:
        return None
    return due if due > datetime.now(timezone.utc) else None


def _minutes(seconds) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 3600} h {(seconds % 3600) // 60:02d} min" if seconds >= 3600 else f"{round(seconds / 60)} min"


def hold(service, task, resume, waited, budget, plan=None) -> dict:
    """The capacity budget is spent: block the task with a reason naming the hold, keep its session for the owner's Start."""
    resume = {**resume, "due": None, "held": {"at": now(), "reason": "capacity_budget", "waitedSeconds": round(waited),
                                             "budgetSeconds": round(budget), "attempts": resume["attempts"]}}
    reason = (f"{HOLD_PREFIX}: " + (f"{plan['lastAnswer']} " if plan else
              f"still at capacity after {resume['attempts']} retr{'ies' if resume['attempts'] != 1 else 'y'} over "
              f"{_minutes(waited)} (the capacity wait budget is {_minutes(budget)}, NEYVIA_CAPACITY_WAIT_SECONDS). ")
              + ("Its session is kept: Start resumes it." if resume.get("sessionId") else "Start runs it again."))
    body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
    body["resume"] = resume
    with service.connect() as db:
        db.execute("UPDATE tasks SET body=?,status='blocked',armed=0,reason=?,updated=? WHERE id=?",
                   (json.dumps(body), reason, now(), task["id"]))
        db.execute("DELETE FROM locks WHERE task=?", (task["id"],))
    service.resources.release(task["id"])
    service.resources.release("capacity:" + task["id"])
    service.emit(task["id"])
    return resume


def schedule(service, task, run) -> dict:
    """Put the task back to waiting with its session to continue and the next due time; wake the dispatcher then.

    Past the shared capacity budget (wall time since the first capacity failure, or since the owner resumed a hold)
    the task is held instead (``hold``)."""
    previous = task.get("resume") or {}
    attempts = int(previous.get("attempts") or 0) + 1
    current = datetime.now(timezone.utc)
    restarted = bool(previous.get("held")) or not previous.get("budgetFrom")  # a first failure, or the owner's Start after a hold
    budget_from = current if restarted else _timestamp(previous["budgetFrom"])
    budget_attempts = 1 if restarted else int(previous.get("budgetAttempts") or 0) + 1
    delay = delay_seconds(budget_attempts)
    waited = max(0.0, (current - budget_from).total_seconds())
    resume = {"sessionId": run.get("sessionId") or previous.get("sessionId"), "attempts": attempts,
              "lastError": str(run.get("error") or "")[:300], "lastRunId": run.get("runId"), "fresh": False,
              "budgetFrom": budget_from.isoformat().replace("+00:00", "Z"), "budgetAttempts": budget_attempts, "held": None}
    budget = capacity_budget()
    plan = _plan_limit(run)
    if plan:  # the run did not wait for the reset, so the board may wait its share too: one retry, just after it
        budget *= 2
        delay += max(0.0, (_timestamp(plan["resetsAt"]) - current).total_seconds())
    if waited + delay > budget:
        return hold(service, task, resume, waited, budget, plan)
    due = current + timedelta(seconds=delay)
    resume["due"] = due.isoformat().replace("+00:00", "Z")
    local = due.astimezone().strftime("%H:%M")
    reason = f"Waiting for model capacity: retry {attempts} at {local} (same session)" if resume["sessionId"] else \
             f"Waiting for model capacity: retry {attempts} at {local}"
    body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
    body["resume"] = resume
    with service.connect() as db:
        db.execute("UPDATE tasks SET body=?,status='waiting',armed=1,reason=?,updated=? WHERE id=?",
                   (json.dumps(body), reason, now(), task["id"]))
        db.execute("DELETE FROM locks WHERE task=?", (task["id"],))
    service.resources.release(task["id"])
    service.resources.wake_at(due, "capacity:" + task["id"])
    service.emit(task["id"])
    return resume


def clear(service, task_id) -> None:
    """A finished attempt (completed, blocked by the owner, or stopped) forgets its capacity resume state; the count of
    capacity retries stays on the task (``capacityRetries``) for the recap."""
    task = service.get(task_id)
    if not task or not task.get("resume"):
        return
    body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt", "resume"}}
    body["capacityRetries"] = retries_of(task)
    with service.connect() as db:
        db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), task_id))


def resume_run(service, task, options, notes=()) -> dict:
    """Continue the saved session; when the app no longer has it, start fresh and say so in the task."""
    from .connected_sessions.authors import automation
    from .connected_sessions.titles import task_creation
    from .autonomous_policy import prompt
    sender = automation("nightshift", task["id"])
    resume = task.get("resume") or {}
    session = resume.get("sessionId")
    restarted = resume.get("why") == "restart"
    from .connected_sessions.runs import is_pending
    never_began = service.broker.never_began(session) if is_pending(session) else None
    if never_began is False:
        from .nightshift import RESTART_BLOCKED
        clear(service, task["id"])  # the person's Start is their yes to begin it over; it must not end here again
        raise ValueError(RESTART_BLOCKED)
    if session and not never_began:  # a chat whose agent never got the task has nothing to continue: it starts below
        if restarted:
            from .nightshift import RESTART_CONTINUE_MESSAGE, RESTART_STOP
        try:
            return service.broker.send(session, prompt(task, RESTART_CONTINUE_MESSAGE if restarted else CONTINUE_MESSAGE, notes),
                                       task["runId"], options, sender=sender)
        except Exception as exc:  # noqa: BLE001 - only a forgotten session falls back; anything else is the real failure
            code = getattr(exc, "code", "")
            if code not in {"session_not_found", "cannot_continue", "memory_context_revoked", "invalid_session"}:
                raise
            if restarted:  # cut off mid-task: starting it over in the same folder is the owner's call, not ours
                clear(service, task["id"])
                raise ValueError(RESTART_STOP + ", and its chat cannot go on: " + str(exc).rstrip(".")
                                 + ". Look at what is there, then press Start to begin the task again from the beginning.") from exc
            body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
            body["resume"] = {**resume, "fresh": True, "freshBecause": str(exc)[:200]}
            with service.connect() as db:
                db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), task["id"]))
    return service.broker.new(task["harness"], task["folder"], prompt(task, notes=notes), task["runId"],
                              {**options, "parentSessionId": task.get("parentSessionId")}, sender=sender,
                              creation=task_creation(task.get("title"), task["prompt"], task["folder"]))


def retries_of(task) -> int:
    """How many capacity retries a task has had: the ones still pending plus the ones a finished attempt kept."""
    task = task or {}
    pending = int(((task.get("resume") or {}).get("attempts")) or 0)
    return max(pending, int(task.get("capacityRetries") or 0))


def retries(service, task_id) -> int:
    """How many capacity retries a task has had this night (for the recap)."""
    return retries_of(service.get(task_id))
