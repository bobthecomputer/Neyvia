"""One long-lived ``codex app-server`` JSON-RPC connection over stdio.

The connection starts lazily, runs with no visible window, and restarts with a
short backoff after a crash. A reader thread routes responses to the waiting
caller by id, notifications to ``on_notification`` and server-initiated
requests to ``on_server_request``. Nothing here knows about sessions or runs:
the adapter owns that. A request that was in flight when the process died is
failed with ``ConnectionLost`` and is never sent again.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from .. import tool_discovery
from ..subprocess_utils import cli_error_line, hidden_windows_subprocess_kwargs
from ..cli_user_config import preserve_user_cli_config
from ..proofs_a_providers import checked, check_process
from .codex_host import MESSAGE_BYTES, MessageTooLong, whole_lines

Trace = Callable[[str, dict[str, Any]], None]

MAX_ERROR_CHARS = 300
READ_ONLY_METHODS = frozenset({"thread/list", "thread/read", "thread/loaded/list", "account/read",
                               "config/read", "model/list", "skills/list", "plugin/installed",
                               "mcpServerStatus/list", "app/list"})


class CodexError(RuntimeError):
    """A Codex operation failed. ``code`` is stable; ``str()`` is safe to show."""

    def __init__(self, code: str, message: str, *, owner: str | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.owner = owner
        self.data = data


class RpcTimeout(CodexError):
    def __init__(self, method: str, seconds: float, agent: str = "Codex"):
        super().__init__("rpc_timeout", f"{agent} did not answer {method} within {seconds:g}s.")


class ConnectionLost(CodexError):
    def __init__(self, message: str | None = None, agent: str = "Codex app-server"):
        super().__init__("app_server_stopped", message or f"{agent} stopped before confirming this request. It was not resent.")


class OutputTooLarge(ConnectionLost):
    """As for Claude Code: said in the chat, and not a turn Neyvia continues by itself."""

    def __init__(self, agent: str = "Codex"):
        super().__init__(f"{agent} sent one message of more than {MESSAGE_BYTES >> 20} MB, so Neyvia stopped it "
                         "to keep this computer usable. Check the chat, then try again.")
        self.code = "output_too_large"


class RpcError(CodexError):
    def __init__(self, method: str, error: Any, agent: str = "Codex"):
        rpc_code = error.get("code") if isinstance(error, dict) else None
        raw = str(error.get("message") if isinstance(error, dict) else error or "")
        # Some failures embed a whole HTML error page; never relay that.
        def cleaned(text: str) -> str:
            return " ".join(re.split(r"<\s*(?:!doctype|html|head|body)", text, maxsplit=1, flags=re.I)[0].split())[:MAX_ERROR_CHARS]
        message = cleaned(raw) or "request failed"
        data = error.get("data") if isinstance(error, dict) else None
        if message.rstrip(".").casefold() in {"internal error", "request failed"}:
            # Agents over ACP put a general word here and what went wrong in ``data``.
            told = next((data[key] for key in ("details", "message") if isinstance(data.get(key), str) and data[key].strip()),
                        "") if isinstance(data, dict) else data if isinstance(data, str) else ""
            if told.strip(" .\r\n").casefold() not in {"", "internal error", "request failed"}:
                from ..task_memory import strip_secrets
                message = f"{message.rstrip('.')}: {cleaned(strip_secrets(told))}".rstrip(": ")
        super().__init__("rpc_error", f"{agent} {method} failed: {message}", data=data)
        self.rpc_code = rpc_code
        self.method = method
        self.raw_message = raw


# When the detached app-server could not listen (monotonic time): later connections go straight to stdio
# instead of paying a failed detached start each, until a retry after DETACHED_RETRY_SECONDS (a Codex update).
_detached_failed_at: float | None = None
DETACHED_RETRY_SECONDS = 3600.0

_RESOLVED: dict[tuple[Any, ...], tuple[float, list[str] | None]] = {}
RESOLVE_TTL_SECONDS = 600.0
RESOLVE_MISSING_TTL_SECONDS = 30.0


def resolve_command(override: Sequence[str] | None = None) -> list[str] | None:
    """The argv that starts app-server, or None when Codex is not installed.

    Remembered for ten minutes while the files it names still exist: finding it walks every PATH entry
    (about 2 s on this PC, 21 Oct) and every chat read asks through ``available()``.
    """
    key = (tuple(override or ()), os.environ.get("NEYVIA_CODEX_APP_SERVER_COMMAND"), os.environ.get("PATH"))
    hit = _RESOLVED.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < (RESOLVE_TTL_SECONDS if hit[1] else RESOLVE_MISSING_TTL_SECONDS):
        if hit[1] is None or all(os.path.isfile(part) for part in hit[1][:2] if os.path.isabs(part)):
            return list(hit[1]) if hit[1] else None
    found = _resolve_command(override)
    _RESOLVED[key] = (now, list(found) if found else None)
    return found


def _resolve_command(override: Sequence[str] | None = None) -> list[str] | None:
    if override:
        command = list(override)
        return command if shutil.which(command[0]) else None
    configured = str(os.environ.get("NEYVIA_CODEX_APP_SERVER_COMMAND") or "").strip()
    if configured:
        return [configured, "app-server", "--stdio"] if shutil.which(configured) else None
    found = tool_discovery.which("codex.exe", "codex.cmd", "codex")
    if found and Path(found).suffix.lower() in {'.cmd', '.bat', '.ps1'}:
        # Use the same installed npm entry as bounded Codex judgements. Batch
        # shims are not executable images for hidden CreateProcess launches.
        launch = tool_discovery.launch_argv(found)
        if launch:
            return [*launch, 'app-server', '--stdio']
        entry = Path(found).parent / 'node_modules/@openai/codex/bin/codex.js'
        node = shutil.which('node')
        if node and entry.is_file():
            return [node, str(entry), 'app-server', '--stdio']
    return [found, "app-server", "--stdio"] if found else None


def kill_process_tree(process: subprocess.Popen) -> None:
    """Stop the process and its children (the npm shim spawns node, which spawns codex)."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                           timeout=10, check=False, **hidden_windows_subprocess_kwargs())
        else:
            from ..process_tree import stop_tree
            stop_tree(process.pid, process)
    except (OSError, subprocess.SubprocessError):
        pass
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=2)  # a signal only asks: outside Windows the process is still there until it is collected
    except (OSError, subprocess.TimeoutExpired):
        pass


class _Pending:
    __slots__ = ("method", "event", "result", "error")

    def __init__(self, method: str) -> None:
        self.method = method
        self.event = threading.Event()
        self.result: Any = None
        self.error: CodexError | None = None


class AppServerConnection:
    """Thread-safe JSON-RPC client for one supervised app-server process."""

    def __init__(
        self,
        command: Callable[[], Sequence[str] | None],
        *,
        on_notification: Callable[[int, str, dict[str, Any]], None],
        on_server_request: Callable[[int, Any, str, dict[str, Any]], None],
        on_lost: Callable[[int], None] | None = None,
        trace: Trace | None = None,
        client_name: str = "neyvia-connected-sessions",
        client_version: str = "1.0",
        initialize_timeout: float = 30.0,
        backoff: Sequence[float] = (0.5, 1.0, 2.0, 4.0, 8.0, 15.0),
        max_start_wait: float = 2.5,
        initialize_params: dict[str, Any] | None = None,
        initialized_notification: bool = True,
        jsonrpc: bool = False,
        environment: dict[str, str] | None = None,
        idle_guard: Callable[[], bool] | None = None,
        host: Any = None,
        agent: str = "Codex",
    ) -> None:
        self._agent = agent  # the program's name in errors: OpenCode speaks through this connection too
        self._command = command
        self._on_notification = on_notification
        self._on_server_request = on_server_request
        self._on_lost = on_lost
        self._trace = trace
        self._client = (client_name, client_version)
        self._initialize_timeout = initialize_timeout
        self._backoff = tuple(backoff)
        self._max_start_wait = max_start_wait
        self._initialize_params = initialize_params
        self._initialized_notification = initialized_notification
        self._jsonrpc, self._environment = jsonrpc, environment
        self._idle_guard = idle_guard
        self._host = host  # codex_host.CodexHost: the app-server outlives this process; we connect through a proxy
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending: dict[str, _Pending] = {}
        self._process: subprocess.Popen[str] | None = None
        self._generation = 0
        self._alive = False
        self._closing = threading.Event()
        self._failures = 0
        self._started_at = 0.0
        self._too_long_generation = 0  # the last one that was stopped for a message without an end
        self._answered_generation = 0  # the last generation that answered a request after initialize
        self._next_start_at = 0.0
        self._stderr: list[str] = []
        self.server_info: dict[str, Any] = {}

    # -- lifecycle ---------------------------------------------------------

    @property
    def alive(self) -> bool:
        with self._lock:
            return self._alive and self._process is not None and self._process.poll() is None

    @property
    def pid(self) -> int | None:
        """The app-server's process (a detached one's, not its proxy's): its tree holds the threads' writer locks."""
        process = self._process
        return getattr(process, "server_pid", process.pid) if process is not None and self._alive else None

    @property
    def detached(self) -> bool:
        return self._host is not None

    @property
    def host_running(self) -> bool:
        return self._host is not None and self._host.alive()

    @property
    def generation(self) -> int:
        return self._generation

    def last_stderr(self) -> list[str]:
        with self._lock:
            return list(self._stderr)

    def _startup_message(self) -> str:
        detail = cli_error_line("\n".join(self.last_stderr()))
        return f"{self._agent} can't start. {detail}" if detail else f"{self._agent} stopped during startup. Try again shortly."

    def stopped_for_size(self, generation: int) -> str:
        """Why Neyvia stopped this app-server, when it was for a message too long to keep."""
        return str(OutputTooLarge(self._agent)) if generation and generation == self._too_long_generation else ""

    def _lost(self) -> ConnectionLost:
        if self._generation and self._generation == self._too_long_generation:
            return OutputTooLarge(self._agent)
        return ConnectionLost() if self._agent == "Codex" else ConnectionLost(agent=self._agent)

    def startup_issue(self) -> str:
        with self._lock:
            if self._alive or self._next_start_at <= time.monotonic():
                return ""
            return self._startup_message()

    def ensure_helper_started(self) -> int:
        """Retry only connection startup, before submitting the helper's first thread or turn."""
        try:
            return self.ensure_started()
        except CodexError as exc:
            if exc.code != "app_server_backoff":
                raise
            if self._closing.wait(exc.data["retryAfterSeconds"]):
                raise CodexError("app_server_closed", f"The {self._agent} connection was closed.") from exc
        return self.ensure_started()

    def warming(self, seconds: float) -> bool:
        """True while a fresh process has answered nothing past initialize for less than ``seconds``.

        After a reboot the first thread/list can take well over 30 s (cold disk, state database); such a
        process is starting, not wedged."""
        with self._lock:
            return (self._alive and self._answered_generation != self._generation
                    and time.monotonic() - self._started_at < seconds)

    def ensure_started(self) -> int:
        """Start (or restart) the process if needed and return its generation."""
        from ..local_network_policy import enabled, LocalOnlyError, register_idle_child
        if enabled():
            raise CodexError("local_only", f"Local-only is on. Turn it off in Settings to use {self._agent}.")
        if self.alive:
            return self._generation
        with self._start_lock:
            if self.alive:
                return self._generation
            # The reader may have died before observing EOF. Retire that
            # generation ourselves, including its pending requests and backoff.
            with self._lock:
                process, generation = self._process, self._generation
            if process is not None or self._alive:
                self._handle_exit(generation, process)
            if self._closing.is_set():
                raise CodexError("app_server_closed", f"The {self._agent} connection was closed.")
            wait = self._next_start_at - time.monotonic()
            if wait > self._max_start_wait:
                raise CodexError("app_server_backoff", self._startup_message(), data={"retryAfterSeconds": wait})
            if wait > 0 and self._closing.wait(wait):
                raise CodexError("app_server_closed", f"The {self._agent} connection was closed.")
            argv = self._command()
            if not argv:
                raise CodexError("codex_unavailable", "Codex is not installed on this computer. Set it up in Settings, Connections.")
            options: dict[str, Any] = {
                "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1,
                "start_new_session": os.name != "nt",
            }
            options.update(hidden_windows_subprocess_kwargs(new_process_group=True))
            check_process(options)
            environment = dict(self._environment if self._environment is not None else os.environ)
            preserve_user_cli_config(environment)
            environment = tool_discovery.agent_env(argv[0], environment)
            global _detached_failed_at
            if (self._host is not None and _detached_failed_at is not None
                    and time.monotonic() - _detached_failed_at < DETACHED_RETRY_SECONDS):
                self._host = None
            try:
                if self._host is not None:
                    try:
                        process = self._host.connect(list(argv), environment, options)
                    except LocalOnlyError:
                        raise
                    except OSError as exc:
                        if isinstance(exc, PermissionError) and "Proof authority refuses" in str(exc):
                            raise
                        # A Codex that cannot listen on its socket (codex 0.164 refuses every folder on Windows)
                        # still serves over stdio: keep chatting, without surviving a Neyvia restart.
                        _detached_failed_at = time.monotonic()
                        reason = ([line for line in str(exc).splitlines() if line.strip()] or [""])[-1].strip()
                        import logging
                        logging.getLogger(__name__).warning("detached Codex app-server unavailable, using stdio: %s", reason)
                        self._host = None
                if self._host is None:
                    process = subprocess.Popen(list(argv), env=environment, **options)
            except LocalOnlyError as exc:
                raise CodexError("local_only", f"Local-only is on. Turn it off in Settings to use {self._agent}.") from exc
            except OSError as exc:
                if isinstance(exc, PermissionError) and "Proof authority refuses" in str(exc):
                    raise CodexError("proof_scope_refused", "Codex is disabled by this isolated workspace's process guard.") from exc
                self._register_failure()
                raise CodexError("app_server_start_failed", f"{self._agent} can't start. {exc}") from exc
            with self._lock:
                self._generation += 1
                generation = self._generation
                self._process = process
                self._stderr.clear()
                self._started_at = time.monotonic()
            if self._idle_guard is not None:
                register_idle_child(process, kind="Codex app server", busy=self.busy,
                                    stop=self.stop_idle)
                # The server as well, not only our line to it: where the system refuses to start it apart it is a program
                # of this service, and it runs on when that line breaks.
                server = getattr(process, "hosted", None)
                if server is not None:
                    register_idle_child(server, kind="Codex app server", busy=self.busy, stop=self.stop_idle)
            threading.Thread(target=self._read_stdout, args=(generation, process), daemon=True,
                             name=f"codex-app-server-out-{generation}").start()
            stderr_reader = threading.Thread(target=self._read_stderr, args=(generation, process), daemon=True,
                                             name=f"codex-app-server-err-{generation}")
            stderr_reader.start()
            try:
                info = self._request_on(generation, "initialize", self._initialize_params if self._initialize_params is not None else {
                    "clientInfo": {"name": self._client[0], "title": None, "version": self._client[1]},
                    "capabilities": {"experimentalApi": True, "requestAttestation": False},
                }, self._initialize_timeout)
                if self._initialized_notification:
                    self._write(generation, {"method": "initialized", "params": {}})
                with self._lock:
                    if self._process is not process or process.poll() is not None:
                        raise self._lost()
                    self._alive = True
                    self.server_info = info if isinstance(info, dict) else {}
            except CodexError as exc:
                kill_process_tree(process)
                stderr_reader.join(timeout=0.25)
                # Start the delay after teardown; a slow taskkill must not use
                # up the next retry's backoff while this start is still failing.
                self._register_failure()
                if isinstance(exc, ConnectionLost) and self.last_stderr():
                    raise CodexError(exc.code, self._startup_message()) from exc
                raise
            return generation

    def busy(self) -> bool:
        return (bool(self._process is not None and not self._alive)
                or any(p.method not in READ_ONLY_METHODS for p in tuple(self._pending.values()))
                or bool(self._idle_guard and self._idle_guard()))

    def stop_idle(self) -> bool:
        # A concurrent start either owns the connection already or waits until this tree is gone.
        if not self._start_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self.busy():
                    return False
                process, self._process = self._process, None
                self._alive = False
            if process is None:
                if self._host is not None:
                    self._host.stop()
                return not self.host_running
            from ..local_network_policy import stop_child
            stopped = stop_child(process)
            if self._host is not None:
                self._host.stop()
            self._fail_pending(ConnectionLost(f"The idle {self._agent} connection was stopped."))
            return stopped
        finally:
            self._start_lock.release()

    def close(self, *, keep_server: bool = False) -> None:
        # A detached app-server keeps running the turns in flight for the next service; an idle one stops.
        keep_server = self._host is not None and (keep_server or self.busy())
        self._closing.set()
        with self._lock:
            process, self._process = self._process, None
            self._alive = False
        if self._host is not None and not keep_server:
            self._host.stop()
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
        kill_process_tree(process)
        self._fail_pending(ConnectionLost(f"The {self._agent} connection was closed."))

    def replace_draining(self, grace: float) -> bool:
        """Let go of an app-server that is shutting down; the next request starts a new one. False: not ours to replace."""
        with self._lock:
            process, generation = self._process, self._generation
        pid = getattr(process, "server_pid", None)
        if self._host is None or not pid:
            return not self._alive  # it went away meanwhile: a new request starts another
        self._host.retire_draining(int(pid), grace)
        kill_process_tree(process)
        self._handle_exit(generation, process)
        with self._lock:
            if self._generation == generation:  # an expected end, not a failed start to back off from
                self._failures, self._next_start_at = 0, 0.0
        return True

    def kill(self) -> None:
        """Drop a wedged process; the next request restarts it."""
        with self._lock:
            process = self._process
        if process is not None:
            kill_process_tree(process)
        if self._host is not None:
            self._host.stop()

    @checked("providers.rpc.backoff")
    def _register_failure(self) -> None:
        self._failures += 1
        delay = self._backoff[min(self._failures - 1, len(self._backoff) - 1)] if self._backoff else 0.0
        self._next_start_at = time.monotonic() + delay

    # -- requests ----------------------------------------------------------

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = 30.0) -> Any:
        generation = self.ensure_started()
        return self._request_on(generation, method, params or {}, timeout)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write(self.ensure_started(), {"method": method, "params": params or {}})

    @checked("providers.rpc.response")
    def respond(self, generation: int, request_id: Any, result: dict[str, Any]) -> None:
        self._write(generation, {"id": request_id, "result": result})

    def reject(self, generation: int, request_id: Any, message: str, code: int = -32601) -> None:
        self._write(generation, {"id": request_id, "error": {"code": code, "message": message}})

    def _request_on(self, generation: int, method: str, params: dict[str, Any], timeout: float | None) -> Any:
        # Client ids are strings so they can never collide with the numeric
        # ids the server uses for its own requests.
        request_id = f"nv-{next(self._ids)}"
        pending = _Pending(method)
        from ..local_network_policy import transition
        with transition(False):
            with self._lock:
                if generation != self._generation or self._process is None or self._process.poll() is not None:
                    raise self._lost()
                self._pending[request_id] = pending
        try:
            self._write(generation, {"id": request_id, "method": method, "params": params})
        except CodexError:
            with self._lock:
                self._pending.pop(request_id, None)
            raise
        if not pending.event.wait(timeout):
            with self._lock:
                self._pending.pop(request_id, None)
            raise RpcTimeout(method, timeout or 0, self._agent)
        if pending.error is not None:
            raise pending.error
        return pending.result

    def _write(self, generation: int, message: dict[str, Any]) -> None:
        with self._lock:
            process = self._process
            current = self._generation
        if process is None or generation != current or process.poll() is not None or process.stdin is None:
            raise self._lost()
        line = json.dumps({"jsonrpc": "2.0", **message} if self._jsonrpc else message)
        if self._trace:
            self._trace("out", message)
        try:
            with self._write_lock:
                process.stdin.write(line + "\n")
                process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise self._lost() from exc

    # -- reader ------------------------------------------------------------

    def _read_stdout(self, generation: int, process: subprocess.Popen) -> None:
        try:
            for raw in whole_lines(process.stdout):
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                raw = ""
                if isinstance(message, dict):
                    self._route(generation, message)
                message = None  # the wait for the next message holds nothing of this one
        except MessageTooLong:
            raw = message = None
            with self._lock:
                self._too_long_generation = generation
            kill_process_tree(process)  # it does not read, so asking it to end has no use
            if self._host is not None:
                self._host.stop()
        except (OSError, ValueError, MemoryError):
            pass
        finally:
            self._handle_exit(generation, process)
            # Readers own their pipes. A stopped server can remain in the
            # process inventory while other chats still need file handles.
            for pipe in (process.stdout, process.stdin):
                try:
                    if pipe:
                        pipe.close()
                except (OSError, ValueError):
                    pass

    def _read_stderr(self, generation: int, process: subprocess.Popen) -> None:
        try:
            for raw in iter(lambda: process.stderr.readline(1 << 20), "") if process.stderr else ():
                text = raw.strip()
                if text:
                    with self._lock:
                        if generation != self._generation:
                            return
                        self._stderr.append(text[:MAX_ERROR_CHARS])
                        del self._stderr[:-20]
        except (OSError, ValueError):
            pass
        finally:
            if process.stderr:
                process.stderr.close()

    def _route(self, generation: int, message: dict[str, Any]) -> None:
        if self._trace:
            self._trace("in", message)
        method = message.get("method")
        message_id = message.get("id")
        if method is None and message_id is not None:
            with self._lock:
                pending = self._pending.get(str(message_id))
                if pending is None:
                    return
                # Leave the waiter registered if decoding its error/result runs
                # out of memory; reader cleanup must still be able to wake it.
                if "error" in message:
                    pending.error = RpcError(pending.method, message["error"], self._agent)
                else:
                    pending.result = message.get("result")
                self._pending.pop(str(message_id), None)
                if pending.method != "initialize":
                    self._answered_generation = generation
                pending.event.set()
            return
        if not isinstance(method, str):
            return
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        try:
            if message_id is not None:
                self._on_server_request(generation, message_id, method, params)
            else:
                self._on_notification(generation, method, params)
        except Exception:  # a bad handler must not kill the reader
            if message_id is not None:
                try:
                    self.reject(generation, message_id, "Neyvia could not handle this request.", -32603)
                except CodexError:
                    pass

    def _handle_exit(self, generation: int, process: subprocess.Popen | None) -> None:
        # Invalidate before waiting/killing: cleanup itself can fail under memory
        # pressure. Process identity also makes retirement idempotent and keeps a
        # late old reader from failing the replacement's pending requests.
        with self._lock:
            if generation != self._generation or process is not self._process:
                return
            was_alive = self._alive
            if process is None and not was_alive:
                return
            self._alive = False
            self._process = None
            try:
                # A failed start is accounted for by ensure_started itself.
                if was_alive and not self._closing.is_set():
                    if time.monotonic() - self._started_at >= 60:
                        self._failures = 0
                        self._next_start_at = 0.0
                    else:
                        self._register_failure()
            finally:
                self._fail_pending(self._lost())
        try:
            if process is not None:
                try:
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired, MemoryError):
                    kill_process_tree(process)
        except MemoryError:
            # State and waiters are already retired; a later request can retry.
            if process is not None:
                try:
                    process.kill()  # no taskkill helper allocation under OOM
                except (OSError, MemoryError):
                    pass
        finally:
            if was_alive and self._on_lost and not self._closing.is_set():
                try:
                    self._on_lost(generation)
                except Exception:
                    pass

    def _fail_pending(self, error: CodexError) -> None:
        with self._lock:
            # Avoid allocating a second list of all waiters during OOM cleanup.
            while self._pending:
                _, item = self._pending.popitem()
                item.error = error
                item.event.set()
