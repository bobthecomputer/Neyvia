"""Shared MCP catalog pagination and incoming notification dispatch."""

from __future__ import annotations

from collections import deque
import json
import re
import threading
from typing import Any, Callable

from .neyvia_version import NEYVIA_AGENT_VERSION


def text_tool_result(payload: Any, *, is_error: bool = False, compact_receipt: bool = False) -> dict[str, Any]:
    structured = payload if isinstance(payload, dict) else {"value": payload}
    display = structured
    if compact_receipt:
        from .model_view import RECEIPT_SCHEMA, model_view
        if structured.get("schema") == RECEIPT_SCHEMA:
            display = model_view(structured)
            inner = display.get("result")
            if display is not structured and isinstance(inner, dict):
                # Strip an identical copy from the envelope only. The actual
                # result, including warning/error details, is kept verbatim.
                for field in ("whatPersonSees", "uiVisibility", "resultStamp"):
                    if field in inner and display.get(field) == inner[field]:
                        display.pop(field, None)
    text = json.dumps(display, ensure_ascii=False, separators=(",", ":") if compact_receipt else None)
    return {"content": [{"type": "text", "text": text}], "structuredContent": structured, "isError": is_error}


class NotificationDispatcher:
    """Keep a bounded observable history while delivering notifications immediately."""

    def __init__(self) -> None:
        self.handler: Callable[[dict[str, Any]], None] | None = None
        self._events: deque[dict[str, Any]] = deque(maxlen=128)
        self._lock = threading.Lock()

    def dispatch(self, message: dict[str, Any]) -> bool:
        if "id" in message or not isinstance(message.get("method"), str):
            return False
        event = {"method": message["method"], "params": message.get("params") or {}}
        with self._lock:
            self._events.append(event)
        if self.handler is not None:
            self.handler(event)
        return True

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            events = list(self._events)
            self._events.clear()
            return events


def list_all_tools(request: Callable[..., Any]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    params: dict[str, Any] = {}
    seen: set[str] = set()
    while True:
        result = request("tools/list", params)
        if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
            raise RuntimeError("MCP tools/list returned an invalid catalog")
        tools.extend(dict(tool) for tool in result["tools"] if isinstance(tool, dict))
        cursor = result.get("nextCursor")
        if cursor is None:
            return tools
        if not isinstance(cursor, str) or cursor in seen:
            raise RuntimeError("MCP tools/list returned an invalid or repeated cursor")
        seen.add(cursor)
        params = {"cursor": cursor}


_OLD_HEADER = re.compile(rb"Content-Length:\s*\d+\s*$", re.IGNORECASE | re.MULTILINE)


class JsonRpcFrameDecoder:
    """Reads a stdio server's messages: one JSON message on each line ("newline", what MCP defines), or the older
    Content-Length headers. "auto" reads lines, and turns to the older format when the server itself writes its header."""

    def __init__(self, framing: str) -> None:
        if framing not in {"auto", "newline", "content_length"}:
            raise ValueError(f"unsupported stdio MCP framing: {framing}")
        self.framing = framing
        self.buffer = bytearray()

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        self.buffer.extend(chunk)
        messages: list[dict[str, Any]] = []
        while True:
            if self.framing != "content_length":
                end = self.buffer.find(b"\n")
                if end < 0:
                    break
                if self.framing == "auto" and _OLD_HEADER.match(self.buffer):
                    self.framing = "content_length"
                    continue
                body = bytes(self.buffer[:end])
                del self.buffer[:end + 1]
                try:
                    payload = json.loads(body.decode("utf-8-sig"))
                except ValueError:
                    continue  # a greeting or a log line, which many servers print between their messages
                messages.extend(item for item in (payload if isinstance(payload, list) else [payload]) if isinstance(item, dict))
                continue
            end = self.buffer.find(b"\r\n\r\n")
            if end < 0:
                break
            header = bytes(self.buffer[:end]).decode("ascii", errors="replace")
            match = re.search(r"Content-Length:\s*(\d+)", header, re.IGNORECASE)
            if not match:
                raise RuntimeError("stdio MCP missing Content-Length")
            length = int(match.group(1))
            start = end + 4
            if len(self.buffer) < start + length:
                break
            body = bytes(self.buffer[start:start + length])
            del self.buffer[:start + length]
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise RuntimeError("stdio MCP returned non-object JSON")
            messages.append(payload)
        return messages


class AnsweredWithError(RuntimeError):
    """The server is there and answered this one request with an error."""


def answer_to_server(message: dict[str, Any]) -> dict[str, Any] | None:
    """What a server that asks something itself hears: a ping is answered, everything else is not offered. None for a
    message that asks nothing."""
    if "id" not in message or not isinstance(message.get("method"), str):
        return None
    if message["method"] == "ping":
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}
    return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "Client method not supported"}}


# Neyvia's crash-proof MCP server identity. It lives here, not in neyvia_mcp, so the compact stdio server can answer
# initialize before it builds the full catalog (that build takes seconds and every chat turn waits for initialize).
MCP_PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "neyvia-crash-proof"
SERVER_VERSION = NEYVIA_AGENT_VERSION


def crash_proof_initialize(params: dict[str, Any]) -> dict[str, Any]:
    requested = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
    result = {
        "protocolVersion": requested,
        "capabilities": {
            "tools": {"listChanged": False},
            "tasks": {
                "list": {},
                "cancel": {},
                "requests": {"tools": {"call": {}}},
            },
        },
        "serverInfo": {
            "name": SERVER_NAME,
            "title": "N-E-Y-V-I-A Crash-Proof Runtime",
            "version": SERVER_VERSION,
            "description": "Durable sparse tasks, time budgets, results, and scoped autonomy.",
        },
    }
    from .proofs_d_neyvia import mcp_initialize
    mcp_initialize(requested, result)
    return result
