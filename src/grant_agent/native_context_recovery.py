"""Finite retries at the native provider boundary; completed tools are never retried."""
from __future__ import annotations

import inspect
import os
from dataclasses import replace

from .model_capacity import minute_limit

SHRINK_RATIOS = (.85, .70, .50, .35)
# Local servers' own wordings, read from llama.cpp's llama-server and LM Studio's engines. Each only ever means the
# prompt did not fit, so it counts whatever HTTP status the server chose. Ollama trims chat history silently and
# mlx_lm.server never checks the prompt size, so neither has one.
LOCAL_OVERFLOW_TERMS = (
    "exceeds the available context size",  # llama-server and LM Studio: "request (N tokens) exceeds the available ..."
    "exceed_context_size_error",  # llama-server's error type
    "trying to keep the first",  # older LM Studio: "Trying to keep the first N tokens when context the overflows"
    "tokens to keep from the initial prompt is greater than the context length",  # LM Studio
    "exceeds model context length",  # LM Studio: "Number of tokens in input string (N) exceeds model context length"
    "is larger than the context size",  # LM Studio with overflow policy None: "the prompt (size: N) is larger than ..."
)


_BEFORE_THE_ANSWER = {"response.created", "response.queued", "response.in_progress"}  # nothing to read, and nothing was run


class ContextOverflowExhausted(RuntimeError):
    def __init__(self, attempts, a_minute=0):
        self.attempts = attempts
        if a_minute:
            super().__init__(f"Your key may use {a_minute:,} tokens a minute with this model, and this message needs more. Choose another "
                             "model, or raise the limit at the provider. Your full chat is saved.")
            return
        super().__init__(("This chat is still too large for the selected model after trying smaller history. " if attempts else
                          "This message and what every request carries do not fit the selected model. ") +
                         "Your full chat is saved. Shorten the latest request or use a model with more room, then continue.")


class ProviderStreamError(RuntimeError):
    """The provider broke its own answer off and said why. The agents package turns that into "the model did something
    unexpected"; body keeps the provider's words, as in a refused request (model_capacity decides what helps)."""

    def __init__(self, said):
        self.body = {"error": {key: str(value) for key in ("code", "type", "message") if (value := _read(said, key)) and value != "error"}}
        super().__init__(self.body["error"].get("message") or self.body["error"].get("code") or "The provider broke its answer off without a reason.")


class AnswerCutShort(RuntimeError):
    def __init__(self):
        super().__init__("The model reached its length limit before it wrote an answer. Ask for less at once or choose a lower "
                         "thinking level, then send the message again.")


def _read(value, name):
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def _ended(event):
    """How the Responses stream's last event reads for the agent: the same event, a finished answer that was only cut at the
    length limit (it was paid for, and the person was reading it), or the provider's own error."""
    kind = str(getattr(event, "type", "") or "")
    if kind in {"error", "response.error"}:
        raise ProviderStreamError(getattr(event, "error", None) or event)
    response = getattr(event, "response", None)
    if kind == "response.failed":
        raise ProviderStreamError(getattr(response, "error", None))
    if kind == "response.incomplete" and _read(getattr(response, "incomplete_details", None), "reason") == "max_output_tokens":
        from openai.types.responses import ResponseCompletedEvent
        # A tool call that was cut has no usable arguments; it was never started.
        kept = [item for item in response.output if getattr(item, "type", "") != "function_call" or getattr(item, "status", "") == "completed"]
        if not any(getattr(item, "type", "") in {"message", "function_call"} for item in kept):
            raise AnswerCutShort()
        response.output = kept
        return ResponseCompletedEvent.model_construct(type="response.completed", response=response, sequence_number=event.sequence_number)
    return event


def is_context_overflow(exc):
    """Recognize the existing native mapping, structured OpenAI/Anthropic size codes and local servers' wordings."""
    status = getattr(exc, "status_code", None)
    from .model_capacity import provider_error
    if minute_limit(exc):
        return True
    error = provider_error(exc)
    code, message = error.get("code", ""), error.get("message", "")
    text = (str(code) + " " + str(message) + " " + str(exc)).lower()
    if any(term in text for term in LOCAL_OVERFLOW_TERMS):
        return True
    if status is not None and status not in (400, 413, 422):
        return False
    return any(term in text for term in ("prompt is too long", "maximum context length", "context_length_exceeded",
                                        "input is too long", "context window exceeded", "request_too_large",
                                        "exceeds the maximum number of tokens allowed"))  # Google


def overflow_provider(provider, contract, *, emit=None):
    from agents.models.interface import Model
    emit = emit or (lambda event: None)
    minutes = {}  # model: what the key may use in one minute, once the provider refused a request for being larger

    class Provider:
        def get_model(self, model_name):
            actual = provider.get_model(model_name)

            class OverflowModel(Model):
                def __getattr__(self, name):
                    return getattr(actual, name)

                def _request(self, method, args, kwargs):
                    signature = inspect.signature(method)
                    # Anthropic's streaming adapter forwards *args/**kwargs to get_response.
                    if "input" not in signature.parameters:
                        signature = inspect.signature(actual.get_response)
                    bound = signature.bind(*args, **kwargs)
                    bound.apply_defaults()
                    self._within_the_minute(bound)
                    return bound

                def _within_the_minute(self, bound):
                    """The room asked for the answer counts against the minute as well, used or not."""
                    settings = bound.arguments.get("model_settings")
                    a_minute = minutes.get(model_name, 0)
                    if a_minute and (getattr(settings, "max_tokens", None) or 0) > (most := max(2_048, a_minute // 4)):
                        bound.arguments["model_settings"] = replace(settings, max_tokens=most)

                def _shrink(self, bound, rejected_size, attempt, exc):
                    target = int(rejected_size * SHRINK_RATIOS[attempt])
                    if over := minute_limit(exc):
                        a_minute = minutes[model_name] = over[0]
                        self._within_the_minute(bound)
                        most = getattr(bound.arguments.get("model_settings"), "max_tokens", None) or 0
                        target = int(max(1, a_minute - most) * (.9, .75, .6, .45)[attempt])
                        if rejected_size <= target:
                            return  # the smaller room for the answer is enough
                    smaller = contract.recover_input(bound.arguments["input"], target)
                    if smaller is None:
                        raise ContextOverflowExhausted(attempt, over[0] if over else 0) from exc
                    bound.arguments["input"] = smaller
                    emit({"kind": "runtime.progress", "message": "This chat is too large; retrying with less older history",
                          "data": {"eventType": "context.compaction.overflow_retry", "attempt": attempt + 1,
                                   "maxAttempts": 4, "targetTokens": target, "ratio": SHRINK_RATIOS[attempt]}})

                def _size(self, bound):
                    from .compaction_policy import estimate_tokens
                    meter = getattr(getattr(contract, "compactor", None), "meter", None)
                    return meter.measure(bound.arguments["input"]) if meter else estimate_tokens(bound.arguments["input"])

                async def get_response(self, *args, **kwargs):
                    bound = self._request(actual.get_response, args, kwargs)
                    rejected_size = self._size(bound)
                    for attempt in range(5):
                        try:
                            return await actual.get_response(*bound.args, **bound.kwargs)
                        except Exception as exc:
                            if os.environ.get("NEYVIA_CONTEXT_OVERFLOW_RECOVERY", "1") == "0" or not is_context_overflow(exc):
                                raise
                            if attempt == 4:
                                raise ContextOverflowExhausted(4, (minute_limit(exc) or (0,))[0]) from exc
                            self._shrink(bound, rejected_size, attempt, exc)

                async def stream_response(self, *args, **kwargs):
                    bound = self._request(actual.stream_response, args, kwargs)
                    rejected_size = self._size(bound)
                    for attempt in range(5):
                        started = False
                        try:
                            async for event in actual.stream_response(*bound.args, **bound.kwargs):
                                last = _ended(event)
                                started = started or getattr(event, "type", "") not in _BEFORE_THE_ANSWER
                                yield last
                                if last is not event:
                                    return  # the model's own stream would call the cut answer an error next
                            return
                        except Exception as exc:
                            # Once anything streamed, preserve uncertainty and the original failure.
                            if started or os.environ.get("NEYVIA_CONTEXT_OVERFLOW_RECOVERY", "1") == "0" or not is_context_overflow(exc):
                                raise
                            if attempt == 4:
                                raise ContextOverflowExhausted(4, (minute_limit(exc) or (0,))[0]) from exc
                            self._shrink(bound, rejected_size, attempt, exc)

            return OverflowModel()

    return Provider()
