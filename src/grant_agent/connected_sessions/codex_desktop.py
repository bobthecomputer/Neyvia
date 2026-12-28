"""Use the running Codex desktop's app tools, without acquiring its thread writer.

The local Windows endpoint belongs to the logged-in app. Nothing launches Codex,
changes its permissions, or falls back to a competing app-server for a send.
"""
from __future__ import annotations

import json
import os
import struct
import time
import uuid

from .registry import AdapterError

MAX_FRAME = 8 * 1024 * 1024
_endpoints: tuple[float, list[str]] = (0, [])


def endpoints() -> list[str]:
    global _endpoints
    if os.name != "nt":
        return []
    if time.monotonic() - _endpoints[0] < 2:
        return list(_endpoints[1])
    try:
        found = sorted("\\\\.\\pipe\\" + name for name in os.listdir(r"\\.\pipe")
                       if name.startswith("codex-app-tools-"))
    except OSError:
        found = []
    _endpoints = (time.monotonic(), found)
    return list(found)


def rpc(pipe: str, method: str, params: dict, *, timeout: float = 15) -> dict:
    """One framed request. Overlapped I/O bounds both writing and reading."""
    import pywintypes
    import win32event
    import win32file

    request_id = uuid.uuid4().hex
    raw = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode()
    if len(raw) > MAX_FRAME:
        raise AdapterError("desktop_request_large", "This message is too large for the Codex desktop channel.")
    deadline = time.monotonic() + timeout
    handle = win32file.CreateFile(pipe, 0xC0000000, 0, None, 3, 0x40000000, None)
    try:
        def transfer(data=None, size=0):
            operation = pywintypes.OVERLAPPED()
            operation.hEvent = win32event.CreateEvent(None, True, False, None)
            try:
                if data is None:
                    _, buffer = win32file.ReadFile(handle, size, operation)
                else:
                    win32file.WriteFile(handle, data, operation)
                milliseconds = max(0, int((deadline - time.monotonic()) * 1000))
                if win32event.WaitForSingleObject(operation.hEvent, milliseconds) != win32event.WAIT_OBJECT_0:
                    win32file.CancelIoEx(handle, operation)
                    # Settle the cancellation before freeing its buffer/OVERLAPPED.
                    try:
                        win32file.GetOverlappedResult(handle, operation, True)
                    except pywintypes.error:
                        pass
                    raise TimeoutError("Codex desktop did not acknowledge the request in time.")
                count = win32file.GetOverlappedResult(handle, operation, False)
                return bytes(buffer[:count]) if data is None else count
            finally:
                win32file.CloseHandle(operation.hEvent)

        frame = struct.pack("<I", len(raw)) + raw
        position = 0
        while position < len(frame):
            count = transfer(frame[position:])
            if not count:
                raise EOFError("Codex desktop closed the channel.")
            position += count

        def exact(size):
            parts = bytearray()
            while len(parts) < size:
                part = transfer(size=size - len(parts))
                if not part:
                    raise EOFError("Codex desktop closed the channel.")
                parts.extend(part)
            return parts

        length = struct.unpack("<I", exact(4))[0]
        if length > MAX_FRAME:
            raise ValueError("Codex desktop response exceeds the frame limit.")
        response = json.loads(exact(length))
        if response.get("id") != request_id or "error" in response:
            raise AdapterError("desktop_request_failed", "Codex desktop refused the app-tool request.")
        return response.get("result") or {}
    finally:
        win32file.CloseHandle(handle)


def call(pipe: str, tool: str, arguments: dict, *, thread_id: str, turn_id: str, call_id: str) -> dict:
    result = rpc(pipe, "tools/call", {"namespace": "codex_app", "tool": tool, "arguments": arguments,
                 "callerSource": "codex", "callId": call_id, "threadId": thread_id, "turnId": turn_id,
                 "hostId": "local"})
    if result.get("success") is not True:
        raise AdapterError("desktop_request_refused", "Codex desktop did not accept the message. Check the chat before retrying.")
    texts = [item.get("text", "") for item in result.get("contentItems", []) if item.get("type") == "inputText"]
    if not texts:  # Desktop versions also use `text` without a content-item discriminator.
        texts = [item["text"] for item in result.get("contentItems", []) if isinstance(item.get("text"), str)]
    for text in texts:
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            return value
    raise AdapterError("desktop_reply_unknown", "Codex replied without a readable delivery receipt. Check the chat before retrying.")


def route(thread_id: str, turn_id: str) -> str:
    """Resolve a verified local app endpoint using reads only."""
    for pipe in endpoints():
        try:
            catalog = rpc(pipe, "tools/list", {"threadStartKind": "all"}, timeout=3)
            tools = {(row.get("namespace"), row.get("name")) for row in catalog.get("tools", [])}
            if not {("codex_app", "read_thread"), ("codex_app", "send_message_to_thread")} <= tools:
                continue
            read = call(pipe, "read_thread", {"threadId": thread_id, "hostId": "local", "turnLimit": 1,
                        "includeOutputs": False, "maxOutputCharsPerItem": 0},
                        thread_id=thread_id, turn_id=turn_id, call_id=uuid.uuid4().hex)
            if (read.get("thread") or {}).get("id") == thread_id:
                return pipe
        except (OSError, ValueError, TimeoutError, AdapterError):
            continue
    raise AdapterError("desktop_unavailable", "Open this chat in the Codex desktop app to send to it. Nothing was sent.")


def send(thread_id: str, turn_id: str, message: str, request_id: str) -> dict:
    pipe = route(thread_id, turn_id)  # all routing failures precede the mutating call
    try:
        receipt = call(pipe, "send_message_to_thread", {"threadId": thread_id, "hostId": "local", "prompt": message},
                       thread_id=thread_id, turn_id=turn_id, call_id=request_id)
    except Exception as exc:
        # Never select another endpoint or resend after a mutating call has begun.
        raise AdapterError("desktop_delivery_unconfirmed", "Delivery to Codex is unconfirmed. Inspect the chat before sending again; Neyvia has not resent it.") from exc
    return {"status": "accepted", "via": "codex-desktop", "threadId": thread_id, "receipt": receipt}
