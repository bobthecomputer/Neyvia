"""Reject incomplete Splash chat completions before the SDK can finish a tool call."""

from __future__ import annotations

import json
import math

import httpx
from agents.exceptions import ModelBehaviorError

from . import neyvia_metal as metal
from .neyvia_dflash import timing


def _require(ok):
    if not ok:
        raise ModelBehaviorError("Invalid or incomplete final response from the local Q6 worker.")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _finite(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("nonfinite value")
    return number


def _object(raw, *, arguments=False):
    try:
        item = json.loads(raw, object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)
        if isinstance(item, dict):
            return item
    except (ValueError, RecursionError, OverflowError):
        pass
    if arguments:
        raise ModelBehaviorError("Invalid JSON input for tool in the local Q6 response.")
    raise ModelBehaviorError("Invalid final response from the local Q6 worker.")


class _Reply:
    """Splash emits each call in order. Never derive a call from visible text."""

    def __init__(self, path):
        self.path = path
        self.request_id = None
        self.ids = set()
        self.parts = []
        self.finished = self.done = self.limited = False
        self.stats = None
        self.trailer = False

    def _end_arguments(self):
        if self.ids:
            _object("".join(self.parts), arguments=True)
            self.parts.clear()

    def _tool(self, call, stream):
        _require(isinstance(call, dict) and isinstance(call.get("function"), dict))
        fn = call["function"]
        index = call.get("index") if stream else len(self.ids)
        _require(type(index) is int)
        if not stream or "id" in call or "name" in fn:
            self._end_arguments()
            ident, name = call.get("id"), fn.get("name")
            _require(index == len(self.ids) and call.get("type") == "function"
                     and isinstance(ident, str) and ident.strip() and ident not in self.ids
                     and isinstance(name, str) and name.strip())
            self.ids.add(ident)
        else:
            _require(self.ids and index == len(self.ids) - 1 and "arguments" in fn)
        if "arguments" in fn:
            _require(isinstance(fn["arguments"], str))
            self.parts.append(fn["arguments"])

    def read(self, raw, *, stream):
        obj = _object(raw)
        if obj.get("error"):
            metal._compute_error(obj, self.path)
            self.finished = True  # Preserve the SDK's own provider error.
            return
        ident = obj.get("id")
        _require(not self.done and obj.get("model") == metal.MODEL and isinstance(ident, str)
                 and ident and (self.request_id is None or self.request_id == ident))
        self.request_id = ident
        if obj.get("choices") == []:
            _require(stream and self.finished and "usage" in obj and not self.trailer)
            self.trailer = True
        else:
            choices = obj.get("choices")
            _require(not self.finished and isinstance(choices, list) and len(choices) == 1
                     and isinstance(choices[0], dict) and choices[0].get("index") == 0)
            choice = choices[0]
            reason = choice.get("finish_reason")
            if reason == "length":
                # Never finish an incomplete tool call. The streaming dialect
                # puts final usage in a separate frame just before [DONE].
                self.limited = self.finished = True
                self.parts.clear()
                if not stream:
                    self.stats = timing(obj, metal.MODEL, metal.WINDOW)
                return
            part = choice.get("delta" if stream else "message")
            _require(isinstance(part, dict) and isinstance(part.get("tool_calls", []), list))
            for call in part.get("tool_calls", []):
                self._tool(call, stream)
            if reason is not None or not stream:
                _require(reason == ("tool_calls" if self.ids else "stop"))
                self._end_arguments()
                self.finished = True
        if self.finished and "metrics" in obj:
            self.stats = timing(obj, metal.MODEL, metal.WINDOW)

    def commit(self, calls):
        if calls is not None and self.stats is not None:
            if self.limited:
                self.stats["outputLimit"] = True
            calls.append(self.stats)
            self.stats = None
        if self.limited:
            raise metal.MetalOutputLimit("The local model reached its output limit. The reply is incomplete.")

    def event(self, frame):
        _require(not self.done)
        if frame == b": splash-keepalive":
            return  # Keepalives emitted while waiting for the first token.
        _require(frame.startswith(b"data: ") and b"\n" not in frame and b"\r" not in frame)
        if frame == b"data: [DONE]":
            _require(self.finished)
            self.done = True
        else:
            self.read(frame[6:], stream=True)


async def observe(response, path, calls):
    reply = _Reply(path)
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media == "application/json":
        reply.read(await response.aread(), stream=False)
        reply.commit(calls)
        return
    _require(media == "text/event-stream")
    original = response.stream

    class CheckedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            # Splash 1.9 writes one UTF-8 data line per LF-delimited event.
            # The SDK stops consuming at [DONE], so validate before yielding.
            pending = bytearray()
            async for chunk in original:
                scan = max(0, len(pending) - 1)
                pending.extend(chunk)
                begin = 0
                while (end := pending.find(b"\n\n", scan)) >= 0:
                    reply.event(pending[begin:end])
                    begin = scan = end + 2
                if reply.done:
                    reply.commit(calls)
                # Send only complete, validated frames. A transport chunk
                # may already contain the start of the cut-off event.
                if begin:
                    if not reply.limited:
                        yield bytes(pending[:begin])
                    del pending[:begin]
            # A close-delimited HTTP body can end cleanly between tool deltas.
            if reply.limited and not reply.done:
                # The trailer was incomplete. Keep the error, discard usage.
                reply.commit(None)
            _require(reply.done)

        async def aclose(self):
            await original.aclose()

    response.stream = CheckedStream()
