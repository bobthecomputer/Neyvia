"""One reading of "the model is at capacity", shared by every provider path.

Codex says "Selected model is at capacity. Please try a different model."; Anthropic answers 529
overloaded_error (and 429 when a concurrency window is full); OpenAI-compatible gateways answer
429/503 with "overloaded", "server is busy" or "try again later". None of them is a reason to end
a turn: the thread, model and completed work stay, the request waits and goes again.

The waits start at 15 s, double up to a minute (five minutes for a usage window that reset at a
known time), carry jitter so parallel workers do not retry in lockstep, and never run out:
capacity alone must not abandon an unattended task. The person can always stop the run.

A used-up plan that names its reset is not polled at all: the turn waits once until then (``plan_limit_wait``), or ends
at once and says when, if that is too far away.

A connection or timeout failure with no capacity wording (a dead proxy, a certificate error, a
network cut) is *transport*, not capacity: it is retried a few times on a short backoff within a
finite budget (``transport_wait``), and when that budget is spent the turn fails with the real
reason (``TransportRetryExhausted``). No retry path here is unbounded except confirmed capacity.
"""

from __future__ import annotations

import math
import os
import random
import re
import time
from typing import Any, Callable

CAPACITY_PATTERN = re.compile(
    r"(?:selected model is at capacity|\bat capacity\b|overloaded_error|\boverloaded\b|server overloaded"
    r"|server is busy|servers? (?:is|are) (?:currently )?(?:busy|experiencing high|under heavy)"
    r"|\brate[ _-]?limit(?:ed|_error)?\b|too many requests|usage limit reached"
    r"|temporarily unavailable|service unavailable|try again (?:later|in a (?:few|moment))"
    r"|capacity (?:constraints?|limits?|exceeded)|insufficient capacity|high (?:demand|load|traffic))",
    re.I,
)
CAPACITY_CODES = {"overloaded", "rate_limited", "rate_limit", "server_error", "capacity", "overloaded_error"}
CAPACITY_HTTP_STATUSES = {429, 500, 502, 503, 529}
DEFAULT_DELAY_SECONDS = 15.0
MAX_DELAY_SECONDS = 60.0
MAX_RATE_LIMIT_DELAY_SECONDS = 300.0

CONTINUE_TEXT = (
    "Continue the existing task from the progress already saved in this conversation. "
    "The preceding request was interrupted by temporary model capacity. "
    "Do not repeat completed tool calls or other completed actions; if nothing was started, do the task now."
)


NOT_CAPACITY_PATTERN = re.compile(
    r"\b(?:unauthori[sz]ed|authentication|invalid api key|not signed in|billing|insufficient_quota|insufficient quota|"
    r"quota exceeded|payment required|credit balance|plan limit|spending (?:cap|limit)"
    # an invalid request, an unknown model or a permission refusal stays wrong however often it is sent, even behind a 5xx
    r"|unknown model|model not found|model .{1,60}(?:does not exist|not found|is not available|unavailable for)"
    r"|unsupported[ _](?:parameter|model|value)|invalid[ _](?:request|parameter|argument|value|model)|not supported"
    r"|permission denied|forbidden|access denied|not permitted|no access to)\b", re.I)
NOT_CAPACITY_CODES = {"plan_limit", "insufficient_quota", "billing", "auth_failed", "authentication_error", "permission_error",
                      "invalid_api_key", "payment_required", "invalid_request_error", "invalid_request", "model_not_found",
                      "not_found_error", "not_found", "unsupported_parameter", "invalid_parameter", "unknown_model",
                      "unsupported_model", "permission_denied", "forbidden", "usage_limit",
                      "prompt_blocked", "account_changed", "cli_too_old", "terms"}
CAPACITY_MAX_WAIT_SECONDS = 4 * 3600.0  # total time one turn may spend waiting for capacity before it is held, resumable
PLAN_WINDOW_WAIT_SECONDS = 5 * 3600.0 + 600.0  # a used-up 5-hour plan window always opens again within this


class CapacityBudgetExhausted(RuntimeError):
    """Capacity waits reached the total budget: the turn is held, its session and model kept, for the person or
    Night Shift to resume; nothing was lost and no request was resent."""

    def __init__(self, reason: str, *, attempts: int, waited: float, named: float | None = None):
        self.reason = str(reason or "")[:600]
        self.attempts = int(attempts)
        self.waited = float(waited)
        if named is not None and named > capacity_budget():  # "send it again in a moment" would be wrong for days
            hours = round(named / 3600) if math.isfinite(named) else 0
            super().__init__("The provider's rate limit for your key lasts " + (f"about {hours} more hours" if hours else "too long to wait for")
                             + ". Choose another model, or send the message again after that; this chat is held and can be resumed.")
            return
        super().__init__(f"Still at capacity after {self.attempts} attempt{'s' if self.attempts != 1 else ''} over "
                         f"{round(self.waited / 60)} min; this chat is held and can be resumed (its session and model are kept). "
                         f"Last answer: {self.reason}")


def capacity_budget() -> float:
    """Total seconds one turn may wait for capacity (NEYVIA_CAPACITY_WAIT_SECONDS); finite, never extended."""
    try:
        seconds = float(os.environ.get("NEYVIA_CAPACITY_WAIT_SECONDS", str(CAPACITY_MAX_WAIT_SECONDS)))
    except ValueError:
        seconds = CAPACITY_MAX_WAIT_SECONDS
    return seconds if math.isfinite(seconds) and seconds > 0 else CAPACITY_MAX_WAIT_SECONDS


def capacity_wait(attempt: int, waited: float = 0.0, *, rate_limited: bool = False, base: float | None = None,
                  named: float | None = None) -> float | None:
    """Seconds to wait before capacity attempt ``attempt``, or None when the total wait budget is spent.

    Inside the budget capacity never gives up (a held run is the bound, not a count); the budget itself is never
    extended by the waiting it measures. ``named`` is the time the provider itself gave: earlier tries only fail."""
    seconds = wait_seconds(attempt, base=base, rate_limited=rate_limited)
    if named is not None and (attempt <= 3 or named > seconds):  # after three such waits the usual, longer ones count too
        seconds = round(named + random.uniform(0.5, 2.5), 3)
    if waited + seconds > capacity_budget():
        return None
    return seconds


def plan_limit_wait(resets_at: float, waited: float = 0.0) -> float | None:
    """Seconds until a used-up plan window opens again, or None when that is further away than one turn may wait.

    The provider named the time, so this is one wait, not many tries. It may last as long as a 5-hour window, a little more
    than the usual budget; a budget set with NEYVIA_CAPACITY_WAIT_SECONDS stays the limit here too."""
    budget = capacity_budget() if os.environ.get("NEYVIA_CAPACITY_WAIT_SECONDS") else PLAN_WINDOW_WAIT_SECONDS
    seconds = round(max(0.0, resets_at - time.time()) + random.uniform(5, 45), 3)  # waiting chats do not all start at once
    return None if waited + seconds > budget else seconds


def is_capacity(message: Any = "", code: Any = None, status: Any = None) -> bool:
    """True when a failure means the provider could not serve the request right now, not that it refused it.

    A credential or billing problem looks urgent (often a 429 or a rate-limit class), but waiting changes nothing:
    those exclusions win over every status and code.
    """
    text = str(message or "")
    code_text = str(code or "").strip().lower()
    if code_text in NOT_CAPACITY_CODES or NOT_CAPACITY_PATTERN.search(text) or NOT_CAPACITY_PATTERN.search(code_text):
        return False
    if isinstance(status, int) and not isinstance(status, bool) and status in CAPACITY_HTTP_STATUSES:
        return True
    if code_text in CAPACITY_CODES:
        return True
    return bool(CAPACITY_PATTERN.search(text))


def provider_error(exc: Any) -> dict[str, Any]:
    """The provider's own error object, or {}. Google's OpenAI-compatible address wraps it in a list."""
    body = getattr(exc, "body", None)
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error", body) if isinstance(body, dict) else {}
    return error if isinstance(error, dict) else {"message": str(error or "")}


_NAMED_WAIT = re.compile(r"(?:retry|try again) in\s+((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)\w*\s*)+)", re.I)
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def _span(text: Any) -> float | None:
    """'27s', '6m0s' or '1h2m3.5s' in seconds."""
    parts = re.findall(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", str(text or ""), re.I)
    return sum(float(number) * _UNITS[unit.lower()] for number, unit in parts) if parts else None


def _details(exc: Any, kind: str) -> list[dict[str, Any]]:
    details = provider_error(exc).get("details")
    return [row for row in details if isinstance(row, dict) and str(row.get("@type") or "").endswith(kind)] if isinstance(details, list) else []


def named_wait(exc: Any) -> float | None:
    """Seconds the provider itself asked to wait: the Retry-After header, Google's RetryInfo, or "try again in 6m0s"."""
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        if value := headers.get("retry-after-ms"):
            return max(0.0, float(value) / 1000)
        if value := headers.get("retry-after"):
            try:
                return max(0.0, float(value))
            except ValueError:
                from email.utils import parsedate_to_datetime
                return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    for row in _details(exc, "RetryInfo"):
        if (seconds := _span(row.get("retryDelay"))) is not None:
            return seconds
    said = _NAMED_WAIT.search(str(provider_error(exc).get("message") or ""))
    return _span(said[1]) if said else None


def google_quota(exc: Any) -> str:
    """Which of a Gemini key's limits a refusal names. All read "You exceeded your current quota, please check your plan and
    billing details": "minute" opens again by itself, "day" at midnight Pacific time, "none" is a model the free tier leaves out."""
    error = provider_error(exc)
    if error.get("status") != "RESOURCE_EXHAUSTED":
        return ""
    message = str(error.get("message") or "")
    limits = [row for detail in _details(exc, "QuotaFailure") for row in detail.get("violations") or [] if isinstance(row, dict)]
    if re.search(r"\blimit: 0\b", message):
        return "none"
    if any("perday" in str(row.get("quotaId") or "").lower() for row in limits) or re.search(r"per[ _]?day", message, re.I):
        return "day"
    return "minute" if named_wait(exc) is not None else ""


def minute_limit(exc: Any) -> tuple[int, int] | None:
    """(tokens a minute the key may use, tokens this request needs) where one request alone is over the key's limit, or None.
    OpenAI and Groq refuse it like a passing rate limit, but no wait helps: only a smaller request does."""
    said = str(provider_error(exc).get("message") or "")
    if getattr(exc, "status_code", None) not in (413, 429, None) or not re.search(r"\brequest too large\b", said, re.I):
        return None
    numbers = re.search(r"\bLimit:?\s*([\d,]+).{0,20}?\bRequested:?\s*([\d,]+)", said, re.I | re.S)
    limit, needed = (int(number.replace(",", "") or 0) for number in numbers.groups()) if numbers else (0, 0)
    return (limit, needed) if needed > limit > 0 else None


QUICK_WAIT_SECONDS = 5.0


def quick_retry(answer: Any, *, local: bool = False) -> bool:
    """May the client send a refused request again within a second or two, before the person is told anything? Not when the
    next answer is known already (no credit, a model server's own failure), nor when the provider asked for a longer wait."""
    if local and getattr(answer, "status_code", None) == 500:
        return False
    return exception_capacity(answer) and (named_wait(answer) or 0.0) <= QUICK_WAIT_SECONDS


class AnswerBrokeOff(RuntimeError):
    """The provider began to answer and broke off, several times in a row. Every such try can cost money, so it ends."""

    def __init__(self, reason: str, *, attempts: int):
        self.reason, self.attempts = str(reason or "")[:600], int(attempts)
        super().__init__(f"The model's answer broke off {self.attempts} times in a row. Neyvia stopped asking, because every try "
                         "can cost money. Send the message again later, or choose another model.")


BROKEN_ANSWER_LIMIT = 4


def exception_capacity(exc: BaseException) -> bool:
    """The openai / httpx exception families, without importing them: status codes and provider bodies."""
    if type(exc).__name__ in {"CapacityBudgetExhausted", "TransportRetryExhausted", "AnswerBrokeOff", "StuckOnOneCall"}:
        return False  # a spent budget is the end of retrying, whatever wording it quotes
    status = getattr(exc, "status_code", None)
    body_error = provider_error(exc)
    body_message = str(body_error.get("message") or "")
    body_type = str(body_error.get("type") or body_error.get("code") or "")
    name = type(exc).__name__
    if status == 429 and (quota := google_quota(exc)):
        return quota == "minute"  # its words speak of billing, but the same answer names the seconds after which it counts again
    if minute_limit(exc):
        return False
    if is_capacity(body_message or str(exc), body_type, status if isinstance(status, int) else None):
        return True
    if NOT_CAPACITY_PATTERN.search(body_message or str(exc)) or body_type.lower() in NOT_CAPACITY_CODES:
        return False  # e.g. a RateLimitError carrying insufficient_quota is a billing problem
    # A connection or timeout error is transport (see exception_transport), never confirmed capacity.
    return name in {"RateLimitError", "InternalServerError"}


TRANSPORT_EXCEPTIONS = {"APITimeoutError", "APIConnectionError", "APIConnectError", "ConnectError", "ConnectTimeout",
                        "ReadTimeout", "WriteTimeout", "PoolTimeout", "RemoteProtocolError", "ReadError", "WriteError", "ProxyError"}
TRANSPORT_MAX_ATTEMPTS = 12  # 21 Nov: was 5 / 180 s, so a few minutes of bad Wi-Fi failed the turn
TRANSPORT_MAX_WAIT_SECONDS = 900.0
TRANSPORT_BASE_DELAY_SECONDS = 5.0


class TransportRetryExhausted(RuntimeError):
    """The model could not be reached within the finite transport budget; carries the last real reason."""

    def __init__(self, reason: str, *, attempts: int, waited: float, exception_type: str = ""):
        self.reason = str(reason or "")[:600]
        self.attempts = int(attempts)
        self.waited = float(waited)
        self.exception_type = exception_type
        if self.attempts <= 1 and self.reason:  # nothing was worth a second try
            super().__init__(f"The model could not be reached. {self.reason}")
            return
        super().__init__(f"The model could not be reached after {self.attempts} attempt{'s' if self.attempts != 1 else ''} "
                         f"over {round(self.waited)}s; last failure: {self.reason or exception_type or 'connection failed'}")


def exception_transport(exc: BaseException) -> bool:
    """A connection or timeout failure without capacity, credential or billing wording.

    These are retried a few times (the proxy may be restarting, a socket may have dropped), never for ever:
    a persistent certificate, proxy or connectivity failure must surface as itself."""
    if exception_capacity(exc):
        return False
    if isinstance(exc.__cause__, (TypeError, AttributeError, NameError, LookupError, AssertionError)):
        return False  # a fault in this program, wrapped as "Connection error.": the answer may have arrived, and was paid for
    text = str(exc)
    body_error = provider_error(exc)
    body_type = str(body_error.get("type") or body_error.get("code") or "")
    if NOT_CAPACITY_PATTERN.search(text) or body_type.lower() in NOT_CAPACITY_CODES:
        return False
    if isinstance(exc, (asyncio_cancelled_type(), KeyboardInterrupt)):
        return False
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return False  # the server answered: that is a provider decision, not a transport failure
    name = type(exc).__name__
    if name in TRANSPORT_EXCEPTIONS:
        return True
    return isinstance(exc, (ConnectionError, TimeoutError)) and name not in {"TransportRetryExhausted"}


def asyncio_cancelled_type():
    import asyncio
    return asyncio.CancelledError


def retry_kind(exc: BaseException) -> str:
    """'capacity' (wait without limit), 'transport' (finite budget) or '' (fail now with the real reason).

    A certificate this computer does not trust and a proxy that said no give the same answer at every try."""
    if exception_capacity(exc):
        return "capacity"
    if exception_transport(exc):
        from .outgoing import will_not_pass
        return "" if will_not_pass(exc) else "transport"
    return ""


def transport_budget() -> tuple[int, float]:
    """(max attempts, max total wait seconds) for transport retries; both finite, both overridable."""
    try:
        attempts = int(os.environ.get("NEYVIA_TRANSPORT_RETRY_ATTEMPTS", str(TRANSPORT_MAX_ATTEMPTS)))
    except ValueError:
        attempts = TRANSPORT_MAX_ATTEMPTS
    try:
        seconds = float(os.environ.get("NEYVIA_TRANSPORT_RETRY_SECONDS", str(TRANSPORT_MAX_WAIT_SECONDS)))
    except ValueError:
        seconds = TRANSPORT_MAX_WAIT_SECONDS
    attempts = max(0, min(attempts, 20))
    seconds = seconds if math.isfinite(seconds) and seconds >= 0 else TRANSPORT_MAX_WAIT_SECONDS
    return attempts, min(seconds, 1800.0)


def transport_wait(attempt: int, waited: float = 0.0) -> float | None:
    """Seconds to wait before transport retry ``attempt`` (1-based), or None when the finite budget is spent.

    The budget is both a count and a total time, so a retry can never be scheduled past either."""
    max_attempts, max_seconds = transport_budget()
    if attempt < 1 or attempt > max_attempts:
        return None
    seconds = wait_seconds(attempt, base=min(initial_delay(), TRANSPORT_BASE_DELAY_SECONDS))
    if waited + seconds > max_seconds:
        return None
    return seconds


def transport_progress_text(seconds: float, attempt: int, reason: str, *, model: str = "") -> str:
    which = f" ({model})" if model else ""
    max_attempts, _max_seconds = transport_budget()
    return (f"Could not reach the model{which}: {str(reason or 'connection failed')[:160].rstrip(' .')}. Retrying in {max(1, round(seconds))}s "
            f"(attempt {attempt} of {max_attempts}). Stop ends the wait; the thread and model stay the same.")


def initial_delay() -> float:
    try:
        delay = float(os.environ.get("NEYVIA_CAPACITY_RETRY_DELAY_SECONDS", str(DEFAULT_DELAY_SECONDS)))
    except ValueError:
        delay = DEFAULT_DELAY_SECONDS
    return delay if math.isfinite(delay) and delay > 0 else DEFAULT_DELAY_SECONDS


def wait_seconds(attempt: int, *, base: float | None = None, rate_limited: bool = False) -> float:
    """Attempt 1 waits about ``base``; each later attempt doubles, capped, with +/-15 % jitter."""
    base = initial_delay() if base is None else base
    ceiling = max(MAX_RATE_LIMIT_DELAY_SECONDS if rate_limited else MAX_DELAY_SECONDS, base)
    wait = base * (2 ** min(max(attempt - 1, 0), 10)) * random.uniform(0.85, 1.15)
    return round(min(wait, ceiling), 3)


def progress_text(seconds: float, attempt: int, *, model: str = "") -> str:
    """What the person sees while the run waits; the same words on every provider path."""
    which = f" ({model})" if model else ""
    return (f"Waiting for capacity{which}, retrying in {max(1, round(seconds))}s"
            f" (attempt {attempt}). Stop ends the wait; the thread and model stay the same.")


def wait_for_cli_capacity(reason: str, attempts: list[dict], *, model: str, session_id: str, emit: Callable) -> bool:
    """One CLI's same-session capacity wait; the owning capture handles Stop and its process tree."""
    from .chat_run_control import chat_cancellation_requested
    waited = sum(float(row["delaySeconds"]) for row in attempts)
    number = len(attempts) + 1
    seconds = capacity_wait(number, waited, rate_limited="rate" in reason.lower())
    if seconds is None:
        raise CapacityBudgetExhausted(reason, attempts=number, waited=waited)
    record = attempt_record(number, seconds, reason, sessionId=session_id)
    attempts.append(record)
    data = {"eventType": "turn.capacity_wait", "model": model, "waitSeconds": seconds,
            "externalRuntimeSessionId": session_id, **record}
    emit(kind="runtime.progress", message=progress_text(seconds, number, model=model), status="running", data=data)
    if not wait_until(seconds, chat_cancellation_requested):
        return False
    emit(kind="runtime.progress", message="Retrying the same model", status="running",
         data={**data, "eventType": "turn.capacity_retry"})
    return True


def wait_until(seconds: float, cancelled: Callable[[], bool], *, tick: float = 0.25) -> bool:
    """Sleep in short slices so Stop lands within a tick; False when cancelled before the wait ended."""
    due = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < due:
        if cancelled():
            return False
        time.sleep(min(tick, max(0.0, due - time.monotonic())))
    return not cancelled()


def attempt_record(attempt: int, seconds: float, reason: str, **extra: Any) -> dict[str, Any]:
    return {"attempt": attempt, "delaySeconds": seconds, "reason": str(reason or "")[:300], "at": time.time(), **extra}
