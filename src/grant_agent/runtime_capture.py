"""Process-owned capture: an exited runtime, not descendants' pipe EOF, ends a call."""
from __future__ import annotations

import codecs
import io
import json
import os
import subprocess
import time
from contextlib import contextmanager


@contextmanager
def capture_input(text):
    """Pre-fed input cannot deadlock against a runtime filling its output pipes."""
    if text is None:
        yield subprocess.DEVNULL
        return
    import tempfile
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stream:
        stream.write(text)
        stream.seek(0)
        yield stream


class _Pipe:
    def __init__(self, pipe):
        self.pipe = pipe
        self.fd = pipe.fileno()
        self.decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), True)
        self.pending = ""
        self.chunks = []
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes
            self.handle = msvcrt.get_osfhandle(self.fd)
            self.peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
            self.peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                 wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD]
            self.peek.restype = wintypes.BOOL
        else:
            os.set_blocking(self.fd, False)

    def available(self):
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            count = wintypes.DWORD()
            if not self.peek(self.handle, None, 0, None, ctypes.byref(count), None):
                error = ctypes.get_last_error()
                if error == 109:  # ERROR_BROKEN_PIPE: all writers have closed
                    return 0
                raise ctypes.WinError(error)
            return count.value
        import array
        import fcntl
        import termios
        count = array.array("i", [0])
        fcntl.ioctl(self.fd, termios.FIONREAD, count, True)
        return count[0]

    def drain(self, *, final=False):
        # Freeze the byte count. A chatty surviving descendant cannot extend the
        # final drain indefinitely. Only this owner reads the handle, so reads
        # of bytes already present cannot wait for EOF (also on Python 3.11/Win).
        remaining = self.available()
        had_data = bool(remaining)
        while remaining:
            data = os.read(self.fd, min(remaining, 65536))
            if not data:
                break
            remaining -= len(data)
            self.pending += self.decoder.decode(data)
        if final:
            self.pending += self.decoder.decode(b"", final=True)
        parts = self.pending.split("\n")
        lines = [part + "\n" for part in parts[:-1]]
        self.pending = parts[-1]
        if final and self.pending:
            lines.append(self.pending)
            self.pending = ""
        self.chunks.extend(lines)
        return lines, had_data


def _event(line, event_format, process_id, runtime_session):
    from .web_backend import STRUCTURED_EVENT_PREFIX
    if not line.startswith(STRUCTURED_EVENT_PREFIX) and event_format != "codex":
        return None, runtime_session
    try:
        event = json.loads(line[len(STRUCTURED_EVENT_PREFIX):] if line.startswith(STRUCTURED_EVENT_PREFIX) else line)
    except json.JSONDecodeError:
        return None, runtime_session
    if not isinstance(event, dict) or event_format != "codex":
        return event if isinstance(event, dict) else None, runtime_session
    runtime_session = str(event.get("thread_id") or runtime_session)
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    event_type = str(event.get("type") or "")
    if event_type not in {"thread.started", "turn.started", "turn.completed", "turn.failed", "error", "item.started", "item.updated", "item.completed"}:
        return None, runtime_session
    error = event.get("error") or {}
    message = (error.get("message") if isinstance(error, dict) else str(error)) or event.get("message")
    message = message or ("Reasoning" if item.get("type") == "reasoning" else item.get("text")) or item.get("command") or item.get("tool") or event_type
    data = {"sourceKind": "real-runtime-output", "runtime": "codex", "processId": process_id,
            "externalRuntimeSessionId": runtime_session, "eventType": event_type,
            "tool": item.get("type"), "toolStatus": item.get("status")}
    # Preserve the runtime's actual result for turn-end receipts, including failures.
    # A completed protocol event alone does not imply a successful command.
    for source, target in (("command", "command"), ("aggregated_output", "output"), ("changes", "changes")):
        if source in item:
            data[target] = item[source]
    if type(item.get("exit_code")) is int:
        data["exitCode"] = item["exit_code"]
    if isinstance(item.get("id"), str):
        data["callId"] = item["id"]
    usage = event.get("usage")
    if isinstance(usage, dict):
        data["usage"] = {"source": "provider-reported", **{target: usage[source]
            for source, target in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens"), ("cached_input_tokens", "cacheReadTokens"))
            if isinstance(usage.get(source), (int, float)) and not isinstance(usage.get(source), bool)}}
    return {"kind": "runtime.error" if event_type in {"error", "turn.failed"} else "runtime.progress",
            "message": str(message)[:500], "data": data}, runtime_session


def communicate_runtime_events(process, *, timeout, on_event, stdin_text=None, event_format="fluxio"):
    """Drain available bytes and final fragments without blocking reader threads.

    The runtime may be unbounded while alive. Once it exits, take one finite
    snapshot of each pipe and close our read ends, even if another writer lives.
    """
    from .chat_run_control import chat_cancellation_requested, ChatRunCancelled
    from .chat_stream import StreamCoalescer
    from .web_backend import _terminate_process_tree
    pipes = {}
    relay = StreamCoalescer(on_event) if on_event is not None else None
    runtime_session = ""
    deadline = time.monotonic() + timeout if timeout is not None else None
    try:
        pipes = {name: _Pipe(getattr(process, name)) for name in ("stdout", "stderr")}
        if stdin_text is not None:
            try:
                process.stdin.write(stdin_text)
                process.stdin.close()
            except BrokenPipeError:
                pass  # a runtime may exit without consuming input; preserve its result
        while True:
            if chat_cancellation_requested():
                raise ChatRunCancelled()
            final = process.poll() is not None
            if not final and deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(process.args, timeout)
            had_data = False
            for name, pipe in pipes.items():
                lines, read = pipe.drain(final=final)
                had_data |= read
                if name == "stdout":
                    for line in lines:
                        event, runtime_session = _event(line, event_format, process.pid, runtime_session)
                        if event is not None:
                            data = event.get("data") or {}
                            if deadline is not None and data.get("eventType") == "turn.capacity_wait":
                                from .model_capacity import capacity_budget
                                seconds = data.get("waitSeconds")
                                if isinstance(seconds, (int, float)) and 0 < seconds <= capacity_budget():
                                    deadline += seconds
                            if relay is not None:
                                relay.push(event)
            if relay is not None:
                relay.flush_due()
            if final:
                break
            if not had_data:
                # Responsiveness only, not an idle/run timeout. No pipe read is
                # left blocking while this worker waits for more bytes or exit.
                time.sleep(0.025)
        if relay is not None:
            relay.flush()
    except BaseException as exc:
        tree_stopped = _terminate_process_tree(process)
        if relay is not None:
            try:
                relay.flush()
            except Exception:
                pass  # retain the original failure
        if isinstance(exc, (subprocess.TimeoutExpired, ChatRunCancelled)):
            for pipe in pipes.values():
                pipe.drain(final=True)
            exc.output = "".join(pipes["stdout"].chunks)
            exc.stderr = "".join(pipes["stderr"].chunks)
        if isinstance(exc, ChatRunCancelled):
            exc.process_tree_stopped = tree_stopped
            exc.process_reaped = process.poll() is not None
        raise
    finally:
        # There are no reader threads holding TextIOWrapper locks. Closing is
        # local cleanup, never a wait for an inherited writer's EOF.
        for name in ("stdin", "stdout", "stderr"):
            pipe = getattr(process, name, None)
            if pipe is not None and not pipe.closed:
                try:
                    pipe.close()
                except BrokenPipeError:
                    pass
    return "".join(pipes["stdout"].chunks), "".join(pipes["stderr"].chunks)
