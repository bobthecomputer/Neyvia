"""Outbound MCP broker MVP: discover → describe → call with auth + approval receipts.

Matrix gap #3. Inbound host remains NeyviaMCPServer; this module brokers *external*
MCP servers. Schemas stay cached and off the model hot path by default.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.error import HTTPError, URLError

from .mcp_http_transport import StreamableHttpTransport
from .mcp_protocol import AnsweredWithError, JsonRpcFrameDecoder, NotificationDispatcher, answer_to_server, list_all_tools
from .model_tool_intelligence import validate_json_schema_value
from .neyvia_version import NEYVIA_AGENT_VERSION
from .progressive_tools import ProgressiveToolSpec
from .subprocess_utils import hidden_windows_subprocess_kwargs


TOOL_RECEIPT_SCHEMA = "fluxio.native_tool_receipt.v1"
BROKER_SCHEMA = "neyvia.mcp_outbound_broker.v1"
BROKER_CONFIG_SCHEMA = "neyvia.mcp_broker_config.v1"
PROVIDER = "neyvia-mcp-broker"
AUTH_STATES = frozenset({"unknown", "unauthenticated", "authenticated", "expired", "error"})

ENV_CONFIG = "NEYVIA_MCP_BROKER_CONFIG"
RETRY_SECONDS = 60  # how long a search over all servers leaves out one that did not answer


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _slug(value: object) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", str(value or "").strip().lower()).strip("-")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def _object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


class McpTransport(Protocol):
    def list_tools(self) -> list[dict[str, Any]]:
        ...

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        ...


@dataclass
class StubTransport:
    """In-process fake MCP server — no network required for CI."""

    tools: list[dict[str, Any]] = field(default_factory=list)
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = field(default_factory=dict)
    fail_auth: bool = False

    def list_tools(self) -> list[dict[str, Any]]:
        if self.fail_auth:
            raise RuntimeError("stub transport auth failed")
        return [dict(tool) for tool in self.tools]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self.fail_auth:
            raise RuntimeError("stub transport auth failed")
        tool_name = str(name or "").strip()
        if tool_name not in {str(t.get("name") or "") for t in self.tools}:
            raise KeyError(f"Unknown stub MCP tool: {tool_name}")
        handler = self.handlers.get(tool_name)
        if handler is not None:
            payload = handler(dict(arguments or {}))
        else:
            payload = {"echo": dict(arguments or {}), "tool": tool_name}
        if isinstance(payload, dict):
            return {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "structuredContent": payload,
                "isError": bool(payload.get("isError", False)),
            }
        return {
            "content": [{"type": "text", "text": str(payload)}],
            "structuredContent": {"value": payload},
            "isError": False,
        }


_OLD_FORMAT = object()  # in the reader's queue: from here on the server writes Content-Length headers


@dataclass
class StdioJsonRpcTransport:
    """Minimal MCP stdio client: one JSON message on each line, as MCP defines it. ``framing`` "content_length" is the older
    format with headers; "auto" (nothing said) starts with lines and turns to the older one when the server writes that.

    Incoming notifications are dispatched from the reader, including while idle.
    """

    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    protocol_version: str = "2024-11-05"
    startup_timeout_s: float = 60.0  # the first start of "npx -y ..." or "uvx ..." downloads the server
    request_timeout_s: float = 30.0
    framing: str = "auto"
    process_factory: Any = field(default=None, repr=False, compare=False)
    _proc: subprocess.Popen[bytes] | None = field(default=None, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _write_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _next_id: int = field(default=0, repr=False, compare=False)
    _initialized: bool = field(default=False, repr=False, compare=False)
    _hello: int | None = field(default=None, repr=False, compare=False)  # the initialize request still without an answer
    _wire: str = field(default="newline", repr=False, compare=False)
    _said: bytearray = field(default_factory=bytearray, repr=False, compare=False)  # the end of what it wrote to stderr
    notifications: NotificationDispatcher = field(default_factory=NotificationDispatcher, repr=False, compare=False)
    _reader_queue: queue.Queue[Any] = field(default_factory=queue.Queue, repr=False, compare=False)
    _reader_thread: threading.Thread | None = field(default=None, repr=False, compare=False)

    @property
    def ended(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is not None

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        """MCP's own order: close its input, which every ordinary server ends at, also one behind npx; then end it."""
        proc = self._proc
        self._proc = None
        self._initialized = False
        self._hello = None
        self._reader_queue = queue.Queue()
        self._reader_thread = None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except (AttributeError, OSError, ValueError):
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            try:
                if self.process_factory is None:
                    from .subprocess_utils import stop_owned_process
                    stop_owned_process(proc)
                else:
                    proc.terminate()
                    proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for stream_name in ("stdout", "stderr"):
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        try:
            proc.wait(timeout=1)
        except Exception:
            pass

    def _launch(self) -> tuple[list[str], dict[str, str]]:
        """The program and its environment. "npx" and "uvx" are in folders that a program opened from the Dock or the Start
        menu does not know, and on Windows they are .cmd files, which only start under their full name."""
        env = dict(os.environ)
        env.update({str(k).upper() if os.name == "nt" else str(k): str(v) for k, v in self.env.items()})
        if self.process_factory is not None:
            return self.command, env
        from .tool_discovery import installed, launch_argv, which
        name = self.command[0]
        found = installed(name, env.get("PATH"))
        if not found and "PATH" not in {str(k).upper() for k in self.env}:
            found = which(name)
            env["PATH"] = os.environ.get("PATH", "")  # looking may have added the folder where it is
        if not found:
            return self.command, env
        return [*((launch_argv(found) if os.name == "nt" else None) or [found]), *self.command[1:]], env

    def _ensure_started(self) -> subprocess.Popen[bytes]:
        if self._proc is not None and self._proc.poll() is None:
            if not self._initialized:
                self._handshake()
            return self._proc
        if not self.command:
            raise RuntimeError("stdio MCP transport requires a command")
        self._stop()
        command, env = self._launch()
        try:
            self._proc = (self.process_factory or subprocess.Popen)(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=env,
                bufsize=0,
                **hidden_windows_subprocess_kwargs(),
            )
        except OSError as exc:
            raise RuntimeError(self._not_started(exc)) from exc
        self._wire = "content_length" if self.framing == "content_length" else "newline"
        self._said = bytearray()
        self._reader_thread = threading.Thread(target=self._pump_stdout, args=(self._proc,), daemon=True)
        self._reader_thread.start()
        threading.Thread(target=self._drain_stderr, args=(self._proc, self._said), daemon=True).start()
        self._handshake()
        return self._proc

    def _not_started(self, exc: OSError) -> str:
        name = self.command[0]
        if self.cwd and not os.path.isdir(self.cwd):
            return f"It could not be started, because its folder {self.cwd} does not exist."
        if isinstance(exc, FileNotFoundError):
            if len(self.command) == 1 and " " in name:
                return (f"There is no program named \"{name}\". In \"command\" goes only the program, such as npx; "
                        "what follows it goes in \"args\".")
            return f"The program {name} was not found on this computer. Install it, or give its full path."
        return f"The program {name} could not be started: {exc.strerror or exc}."

    @staticmethod
    def _drain_stderr(proc: subprocess.Popen[bytes], said: bytearray) -> None:
        """Most servers log to stderr. Unread, that pipe is full after about 64 KB, and the server then waits at its
        own log line for ever: every later call timed out. The end is kept: it says why a server stopped."""
        try:
            while chunk := proc.stderr.read(4096):
                said += chunk
                del said[:-4096]
        except (AttributeError, OSError, ValueError):
            pass  # no such pipe, or it was closed with the transport

    def _pump_stdout(self, proc: subprocess.Popen[bytes]) -> None:
        """Frame messages off-thread and deliver idle notifications immediately."""
        reader_queue = self._reader_queue
        try:
            decoder = JsonRpcFrameDecoder(self.framing)
            if proc.stdout is not None:
                while True:
                    chunk = proc.stdout.read(4096)
                    if not chunk:
                        break
                    messages = decoder.feed(chunk)
                    if self.framing == "auto" and self._wire != "content_length" and decoder.framing == "content_length":
                        self._wire = "content_length"
                        reader_queue.put(_OLD_FORMAT)
                    for message in messages:
                        self.notifications.dispatch(message)
                        # A server may number its own questions from 1 too, so none of them is taken for an answer.
                        answer = answer_to_server(message)
                        if answer is not None:
                            self._write_message(answer, proc)
                        reader_queue.put({} if "method" in message else message)
        except Exception as exc:
            reader_queue.put(exc)
        finally:
            reader_queue.put(None)

    def _write_message(self, payload: dict[str, Any], proc: subprocess.Popen[bytes] | None = None) -> None:
        proc = proc or self._proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("stdio MCP process is not running")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        wire = body + b"\n" if self._wire == "newline" else f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        try:
            with self._write_lock:
                proc.stdin.write(wire)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise RuntimeError(self._ended(proc)) from exc

    def _ended(self, proc: subprocess.Popen[bytes] | None) -> str:
        """Why nothing more comes from this program, with the last line it wrote itself."""
        code = None
        try:
            code = proc.wait(timeout=1)
            time.sleep(0.05)  # its last words may still be on their way
        except Exception:
            pass
        words = bytes(self._said).decode("utf-8", "replace").strip()
        last = next((line.strip() for line in reversed(words.splitlines())
                     if line.strip() and not line.strip().startswith(("at ", "Node.js v"))), "")
        return "It stopped" + (f" with code {code}" if code else " by itself") + (f". Its last message: {last[:300]}" if last else ".")

    def _read_message(self, *, timeout_s: float) -> Any:
        message = self._reader_queue.get(timeout=max(0.05, float(timeout_s)))
        if message is None:
            self._reader_queue.put(None)  # also for the next one who asks
            raise RuntimeError(self._ended(self._proc))
        if isinstance(message, Exception):
            raise message
        return message

    def _answer(self, req_id: int, method: str, timeout_s: float, repeat: Callable[[], None] | None = None) -> Any:
        """Wait for the answer to one request. ``repeat`` sends it once more, when a server that writes the older format
        has shown with another message that it did not read the first."""
        deadline = time.monotonic() + timeout_s
        old_format = False
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                message = self._read_message(timeout_s=remaining)
            except queue.Empty:
                raise TimeoutError(f"It did not answer within {timeout_s:g} seconds"
                                   + (" after it was started." if method == "initialize" else f" ({method}).")) from None
            if message is _OLD_FORMAT:
                old_format = repeat is not None
            elif message.get("id") == req_id:
                if "error" in message:
                    error = message["error"]
                    if method == "initialize":
                        raise RuntimeError(f"It refused to start: {error.get('message') if isinstance(error, dict) else error}")
                    raise AnsweredWithError(f"stdio MCP {method} error: {error}")
                return message.get("result")
            elif old_format:
                old_format = False
                repeat()

    def _request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        with self._lock:
            self._ensure_started()
            self._next_id += 1
            req_id = self._next_id
            self._write_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            return self._answer(req_id, method, self.request_timeout_s)

    def _handshake(self) -> None:
        if self._initialized:
            return
        first = self._hello is None
        if first:
            self._next_id += 1
            self._hello = self._next_id
        hello = {
            "jsonrpc": "2.0",
            "id": self._hello,
            "method": "initialize",
            "params": {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "neyvia-mcp-broker", "version": NEYVIA_AGENT_VERSION},
            },
        }
        try:
            if first:
                self._write_message(hello)
            result = self._answer(self._hello, "initialize", self.startup_timeout_s, lambda: self._write_message(hello))
            if not isinstance(result, dict) or not result.get("protocolVersion"):
                raise RuntimeError("MCP returned an invalid initialize result")
            self._write_message({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        except TimeoutError:
            raise  # it may still be downloading: the next try goes on waiting for the same answer
        except Exception:
            self._stop()
            raise
        self._initialized = True

    def connect(self) -> None:
        """Complete the protocol handshake before catalog discovery."""
        with self._lock:
            self._ensure_started()

    def list_tools(self) -> list[dict[str, Any]]:
        return list_all_tools(self._request)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self._request(
            "tools/call",
            {"name": str(name or "").strip(), "arguments": dict(arguments or {})},
        )
        if isinstance(result, dict):
            return dict(result)
        return {
            "content": [{"type": "text", "text": str(result)}],
            "structuredContent": {"value": result},
            "isError": False,
        }


class SseTransportStub:
    """Honest SSE stub — not implemented in this MVP."""

    def list_tools(self) -> list[dict[str, Any]]:
        raise RuntimeError("MCP SSE transport is not wired in MVP; use stdio `command` servers")

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("MCP SSE transport is not wired in MVP; use stdio `command` servers")


def _normalize_command(raw: dict[str, Any]) -> list[str]:
    command = raw.get("command")
    args = raw.get("args") or raw.get("arguments") or []
    if isinstance(command, list):
        parts = [str(item) for item in command if str(item).strip()]
    else:
        parts = [str(command or "").strip()] if str(command or "").strip() else []
    if isinstance(args, list):
        parts.extend(str(item) for item in args if str(item).strip())
    elif isinstance(args, str) and args.strip():
        parts.append(args.strip())
    return parts


def _transport_kind(raw: dict[str, Any]) -> str:
    """How this entry is reached. What it says itself counts first, also when it names both a command and an address."""
    explicit_transport = str(raw.get("transport") or raw.get("type") or "").strip().lower()
    if explicit_transport in {"inprocess", "fake", "mock", "local"}:
        return "stub"
    if explicit_transport in {"http", "streamable_http", "streamable-http"}:
        return "streamable-http"
    if explicit_transport:
        return explicit_transport
    if raw.get("url"):
        return "streamable-http"
    if raw.get("command"):
        # Codex-style mcp_servers rows: configured command, not yet a stub catalog.
        return "stdio"
    if isinstance(raw.get("tools"), list) and raw.get("tools"):
        return "stub"
    return "unknown"


def _build_stdio_transport(server_cfg: dict[str, Any], *, root: Path) -> StdioJsonRpcTransport:
    command = _normalize_command(server_cfg)
    if not command:
        raise ValueError("stdio MCP server requires command")
    env_raw = server_cfg.get("env") if isinstance(server_cfg.get("env"), dict) else {}
    cwd = str(server_cfg.get("cwd") or server_cfg.get("workingDirectory") or root)
    return StdioJsonRpcTransport(
        command=command,
        env={str(k): str(v) for k, v in env_raw.items()},
        cwd=cwd,
        protocol_version=str(server_cfg.get("protocolVersion") or "2024-11-05"),
        startup_timeout_s=float(server_cfg.get("startupTimeoutS") or 60),
        request_timeout_s=float(server_cfg.get("requestTimeoutS") or 30),
        framing=str(server_cfg.get("framing") or "auto").strip().lower(),
    )


@dataclass
class McpServerState:
    name: str
    transport: str = "stub"
    auth_state: str = "unknown"
    configured: bool = True
    callable: bool = False
    has_environment: bool = False
    requires_approval_default: bool = False
    asks_first: bool = False  # nobody decided about its tools that don't say what they do: the person does, once per tool
    notes: list[str] = field(default_factory=list)
    command: str = ""
    url: str = ""
    entry: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)  # what it was made from: a yes is for this
    _transport_impl: McpTransport | None = field(default=None, repr=False, compare=False)
    _schema_cache: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False, compare=False)
    _catalog_cached: bool = field(default=False, repr=False, compare=False)
    catalog_revision: int = 0
    resource_revision: int = 0
    notification_count: int = 0
    readiness: str = "configured"
    connected: bool = False
    discovered: bool = False
    verified: bool = False
    last_error: str = ""
    verification_receipt: str = ""
    observations: list[dict[str, Any]] = field(default_factory=list)
    missing_keys: list[str] = field(default_factory=list)
    failed_at: float | None = None  # when it last did not answer

    def standing(self) -> str:
        """How it stands, in words. Only a server that answered is "ready"."""
        if self.transport == "stub":
            return "a simulation"
        if self.auth_state != "authenticated":
            return "sign in again" if self.auth_state == "expired" else "cannot be used" if self._transport_impl is None else "not signed in"
        if self.missing_keys:
            return "needs a key"
        if "waits_for_approval" in self.notes:
            return "you said no" if self.last_error.startswith("You declined") else "waits for your yes"
        if self._transport_impl is None or not self.callable:
            return "not answering"
        if self.connected and getattr(self._transport_impl, "ended", False):
            return "ended, starts again when it is used"
        return "ready" if self.connected else "not started yet"

    def reason(self) -> str:
        """Why it cannot be used now; empty when nothing is known against it."""
        if self.callable or self.transport == "stub":
            return ""
        return self.last_error or {
            "sse": "It uses MCP's older web format (SSE), which Neyvia does not speak. Many such servers also have an address that ends in /mcp.",
            "unknown": "The list names neither a command nor an address for it."}.get(self.transport, "")

    def compact(self, *, include_observations: bool = False) -> dict[str, Any]:
        row = {
            "name": self.name,
            "transport": self.transport,
            "authState": self.auth_state,
            "configured": self.configured,
            "callable": self.callable,
            "hasEnvironment": self.has_environment,
            "requiresApprovalDefault": self.requires_approval_default,
            "toolCountCached": len(self._schema_cache) if self._catalog_cached else None,
            "notes": list(self.notes),
            "notificationCount": self.notification_count,
            "catalogRevision": self.catalog_revision,
            "resourceRevision": self.resource_revision,
            "readiness": self.readiness,
            "connected": self.connected,
            "discovered": self.discovered,
            "verified": self.verified,
            "lastError": self.last_error or None,
            "standing": self.standing(),
            "reason": self.reason() or None,
            "missingKeys": list(self.missing_keys),
            "verificationReceipt": self.verification_receipt or None,
            "readinessObservation": dict(self.observations[-1]) if self.observations else None,
        }
        if include_observations:
            row["observations"] = list(self.observations)
        from .proofs_c_runtime import check_mcp_compact
        check_mcp_compact(self, row)
        return row


@dataclass
class BrokerReceipt:
    """Compatible with fluxio.native_tool_receipt.v1 (NAS NativeToolReceipt)."""

    tool: str
    ok: bool
    status: str
    duration_ms: int
    result: dict[str, Any] = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    error: str = ""
    provider: str = PROVIDER
    schema: str = TOOL_RECEIPT_SCHEMA
    receipt_id: str = field(default_factory=lambda: f"tool_{uuid.uuid4().hex[:12]}")
    created_at: str = field(default_factory=_utc_now)
    receipt_path: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_auth_state(value: object) -> str:
    state = str(value or "unknown").strip().lower() or "unknown"
    return state if state in AUTH_STATES else "unknown"


def _tool_requires_approval(tool: dict[str, Any], *, server_default: bool = False) -> bool:
    annotations = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
    if "requiresApproval" in annotations:
        return bool(annotations.get("requiresApproval"))
    if bool(annotations.get("destructiveHint")):
        return True
    if "readOnlyHint" in annotations:
        return not bool(annotations.get("readOnlyHint"))
    mutability = str(tool.get("mutability_class") or tool.get("mutabilityClass") or "").strip().lower()
    if mutability in {"write", "mutate", "destructive", "external_write"}:
        return True
    return bool(server_default)


def _says_nothing(tool: dict[str, Any]) -> bool:
    """The server does not tell whether this tool only reads or also changes something (hints are optional in MCP)."""
    return _tool_requires_approval(tool, server_default=True) and not _tool_requires_approval(tool, server_default=False)


def _remote_error_text(remote: dict[str, Any]) -> str:
    """Error from an isError result that carries it in content text (JSON ``error.code/message`` or plain)."""
    for block in remote.get("content") or []:
        text = str(block.get("text") or "").strip() if isinstance(block, dict) else ""
        if not text:
            continue
        try:
            error = json.loads(text).get("error")
        except (ValueError, AttributeError):
            error = None
        if isinstance(error, dict) and error.get("message"):
            return f"{error.get('code') or 'error'}: {error['message']}"[:500]
        return text[:500]
    return ""


def _compact_tool_row(server: str, tool: dict[str, Any], *, requires_approval: bool) -> dict[str, Any]:
    name = str(tool.get("name") or "").strip()
    return {
        "name": name,
        "qualifiedName": f"mcp.{server}.{name}",
        "server": server,
        "description": str(tool.get("description") or ""),
        "category": "mcp-brokered",
        "available": True,
        "requiresApproval": requires_approval,
        "annotations": dict(tool.get("annotations") or {}),
    }


def default_demo_config() -> dict[str, Any]:
    """Small built-in stub catalog used when no config file is present."""
    return {
        "schema": BROKER_CONFIG_SCHEMA,
        "servers": {
            "demo": {
                "transport": "stub",
                "authState": "authenticated",
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo normalized arguments (read-only stub).",
                        "inputSchema": _object_schema(
                            {"text": {"type": "string"}},
                            ["text"],
                        ),
                        "annotations": {"readOnlyHint": True},
                    },
                    {
                        "name": "write_note",
                        "description": "Mutating stub that requires operator approval.",
                        "inputSchema": _object_schema(
                            {"note": {"type": "string"}},
                            ["note"],
                        ),
                        "annotations": {
                            "readOnlyHint": False,
                            "destructiveHint": False,
                            "requiresApproval": True,
                        },
                    },
                ],
            }
        },
    }


def load_broker_config(
    root: str | Path | None = None,
    *,
    config: dict[str, Any] | None = None,
    config_path: str | Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Load broker config from explicit dict, path, env, or default demo stub."""
    if config is not None:
        return dict(config), "explicit"
    from .mcp_own_servers import read
    for candidate in _config_places(root, config_path):
        if candidate.is_file():
            return read(candidate), str(candidate)
    return default_demo_config(), "default_demo"


def _config_places(root: str | Path | None, config_path: str | Path | None = None) -> list[Path]:
    """Where a list of servers can lie; the first file that exists counts."""
    named = [Path(place).expanduser() for place in (config_path, str(os.environ.get(ENV_CONFIG) or "").strip()) if place]
    return named + ([] if root is None else [Path(root).resolve() / ".agent_control" / name for name in ("mcp_broker.json", "mcp_servers.json")])


def _servers_from_config(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if isinstance(payload.get("servers"), dict):
        return {str(k): dict(v) for k, v in payload["servers"].items() if isinstance(v, dict)}
    # Codex-style mcp_servers / mcpServers name-index upgrade path
    for key in ("mcp_servers", "mcpServers"):
        raw = payload.get(key)
        if isinstance(raw, dict):
            return {str(k): dict(v) if isinstance(v, dict) else {"configured": True} for k, v in raw.items()}
        if isinstance(raw, list):
            out: dict[str, dict[str, Any]] = {}
            for item in raw:
                if isinstance(item, dict) and item.get("name"):
                    out[str(item["name"])] = dict(item)
                elif isinstance(item, str) and item.strip():
                    out[item.strip()] = {"configured": True, "transport": "unknown"}
            return out
    return {}


def _build_stub_transport(server_cfg: dict[str, Any]) -> StubTransport:
    tools = list(server_cfg.get("tools") or [])
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
    for tool in tools:
        name = str(tool.get("name") or "")
        if name == "echo":

            def _echo(args: dict[str, Any], *, _n: str = name) -> dict[str, Any]:
                return {"ok": True, "text": str(args.get("text") or ""), "tool": _n}

            handlers[name] = _echo
        elif name == "write_note":

            def _write(args: dict[str, Any], *, _n: str = name) -> dict[str, Any]:
                return {"ok": True, "written": True, "note": str(args.get("note") or ""), "tool": _n}

            handlers[name] = _write
    return StubTransport(tools=tools, handlers=handlers)


class UnknownMcp(KeyError, ValueError):
    """A server or tool with this name is not there. Its text is a plain sentence on every route: a KeyError alone shows it in
    quotes, and some routes hand on only a ValueError."""

    __str__ = ValueError.__str__


def _those(said: str, names: Any) -> str:
    """The names that would have been right, for whoever called with a wrong one."""
    names = sorted(map(str, names))
    more = f" and {len(names) - 12} more" if len(names) > 12 else ""
    return f" {said}: " + ", ".join(name[:80] for name in names[:12]) + more + "." if names else ""


class McpOutboundBroker:
    """Callable outbound MCP gateway with auth-state and approval receipts."""

    def __init__(
        self,
        root: str | Path,
        *,
        config: dict[str, Any] | None = None,
        config_path: str | Path | None = None,
        include_default_demo: bool = True,
    ) -> None:
        self.root = Path(root).resolve()
        self.receipt_root = (
            self.root / ".agent_control" / "mission_artifacts" / "context_microkernel" / "mcp_broker"
        )
        self.receipt_root.mkdir(parents=True, exist_ok=True)
        self._config, self._config_path, self._include_default_demo = config, config_path, include_default_demo
        self._servers: dict[str, McpServerState] = {}
        self._project_servers: set[str] = set()  # named by the project's own files, not by the person
        self._own_servers: set[str] = set()  # in the person's own list, which counts in every project
        self.config_error = ""  # why the list cannot be read
        self._seen: Any = None  # what the files held when they were read
        self._reading = threading.RLock()
        self.config: dict[str, Any] = {"schema": BROKER_CONFIG_SCHEMA, "servers": {}}
        self.config_source = "empty"
        self._refresh()

    def _refresh(self) -> None:
        """Read the lists again when a file changed. A server whose entry stayed the same keeps running."""
        if self._config is not None and self._seen is not None:
            return
        with self._reading:
            places: list[Path] = []
            if self._config is None:
                from .mcp_own_servers import home_for
                self._home = home_for(self.root)
                places = [*_config_places(self.root, self._config_path), *_config_places(self._home)]
            seen = []
            for path in places:
                try:
                    seen.append((str(path), path.read_bytes()))
                except OSError:
                    seen.append((str(path), None))
            if self._seen == seen:
                return
            whose = (self._project_servers, self._own_servers)
            try:
                payload = self._read_config()
                self.config_error = ""
            except (OSError, ValueError) as exc:  # half-written, or a slip of the pen: what ran before goes on
                self.config_error, self._seen = str(exc), seen
                return
            self._seen = seen
            before, self.config = _servers_from_config(self.config), payload
            entries, now_whose = _servers_from_config(payload), (self._project_servers, self._own_servers)
            kept = {name for name, raw in entries.items() if name in self._servers and before.get(name) == raw
                    and [name in names for names in whose] == [name in names for names in now_whose]}
            gone = [state for name, state in self._servers.items() if name not in kept]
            old = {name: self._servers[name] for name in kept}
            made = self._make_servers({name: raw for name, raw in entries.items() if name not in kept})
            self._servers = {name: old.get(name) or made[name] for name in sorted(entries)}
            for state in gone:
                if hasattr(state._transport_impl, "close"):
                    threading.Thread(target=state._transport_impl.close, daemon=True).start()  # it may be in the middle of a call

    def _read_config(self) -> dict[str, Any]:
        payload, source = load_broker_config(self.root, config=self._config, config_path=self._config_path)
        project: set[str] = set()
        mine: set[str] = set()
        if source == "default_demo" and not self._include_default_demo:
            payload = {"schema": BROKER_CONFIG_SCHEMA, "servers": {}}
            source = "empty"
        if self._config is None:
            from .mcp_own_servers import file_of, read
            from .native_access import is_program_folder, state_from_project
            from .project_commands import brought_along
            from .rea_mcp import REA_SERVER, rea_home, with_rea_server
            theirs = brought_along(self.root) or state_from_project(self.root)
            own = set(_servers_from_config(payload))
            home_list = file_of(self._home)
            if self._home != self.root:
                # The person's own servers are there in every project. A server of the project with the same name does not
                # take the place of theirs.
                listed = _servers_from_config(read(home_list)) if home_list.is_file() else {}
                if listed:
                    payload = {"schema": BROKER_CONFIG_SCHEMA, "servers": {**_servers_from_config(payload), **listed}}
                    source = str(home_list) if source in {"empty", "default_demo"} else source
                mine = set(listed)
                own -= mine
            elif source == str(home_list):
                mine = set(own)
            payload = with_rea_server(payload, self.root)
            if theirs or not is_program_folder(self.root):
                def in_project(path: Path) -> bool:  # also a link there that points somewhere else
                    return any(place.is_relative_to(self.root) for place in (Path(os.path.abspath(path)), path.resolve()))

                if theirs and Path(source).is_absolute() and in_project(Path(source)):
                    project |= own
                if REA_SERVER not in own | mine and in_project(rea_home(self.root)):
                    project.add(REA_SERVER)
        self._project_servers, self._own_servers, self.config_source = project, mine, source
        return payload

    def _make_servers(self, entries: dict[str, dict[str, Any]]) -> dict[str, McpServerState]:
        made: dict[str, McpServerState] = {}
        for name, raw in sorted(entries.items()):
            transport_kind = _transport_kind(raw)
            auth_state = _normalize_auth_state(raw.get("authState") or raw.get("auth_state"))
            has_env = bool(raw.get("env") or raw.get("hasEnvironment") or raw.get("has_environment"))
            said = [raw[key] for key in ("requiresApprovalDefault", "requires_approval_default") if key in raw]
            # An installation that already had tool servers keeps running what it let the person trust.
            asks_first = not said and transport_kind in {"stdio", "streamable-http"} and not self._trusted_before()
            requires_approval_default = any(map(bool, said)) or asks_first
            notes: list[str] = []
            transport_impl: McpTransport | None = None
            callable_now = False
            if transport_kind == "stub":
                if not isinstance(raw.get("tools"), list) or not raw.get("tools"):
                    notes.append("configured_name_only_no_stub_tools")
                    if auth_state == "unknown":
                        auth_state = "unauthenticated"
                else:
                    transport_impl = _build_stub_transport(raw)
                    callable_now = auth_state == "authenticated"
                    if auth_state != "authenticated":
                        notes.append("auth_blocks_callable")
            elif transport_kind == "stdio":
                try:
                    transport_impl = _build_stdio_transport(raw, root=self._home if name in self._own_servers else self.root)
                    # Stdio servers are treated as authenticated once the command is configured;
                    # operators can still force auth_state to block calls.
                    if auth_state == "unknown":
                        auth_state = "authenticated"
                    callable_now = auth_state == "authenticated"
                    notes.append("stdio_jsonrpc_mvp")
                    if auth_state != "authenticated":
                        notes.append("auth_blocks_callable")
                except Exception as exc:
                    notes.append(f"stdio_transport_build_failed:{exc}")
                    if auth_state == "unknown":
                        auth_state = "unauthenticated"
            elif transport_kind == "streamable-http":
                try:
                    headers_raw = raw.get("headers") or raw.get("http_headers") or {}
                    if not isinstance(headers_raw, dict):
                        raise ValueError("HTTP headers must be an object")
                    transport_impl = StreamableHttpTransport(
                        str(raw.get("url") or ""),
                        headers={str(k): str(v) for k, v in headers_raw.items()},
                        protocol_version=str(raw.get("protocolVersion") or "2025-03-26"),
                        request_timeout_s=float(raw.get("requestTimeoutS") or 30),
                    )
                    if auth_state == "unknown":
                        auth_state = "authenticated"
                    callable_now = auth_state == "authenticated"
                    if not callable_now:
                        notes.append("auth_blocks_callable")
                except Exception as exc:
                    notes.append(f"http_transport_build_failed:{exc}")
                    if auth_state == "unknown":
                        auth_state = "unauthenticated"
            elif transport_kind == "sse":
                notes.append("transport_sse_not_wired_in_mvp")
                notes.append("use_stdio_command_servers_instead")
                if auth_state == "unknown":
                    auth_state = "unauthenticated"
            else:
                notes.append(f"transport_{transport_kind}_not_wired_in_mvp")
                if auth_state == "unknown":
                    auth_state = "unauthenticated"
            state = McpServerState(
                name=name,
                transport=transport_kind,
                auth_state=auth_state,
                configured=True,
                callable=callable_now,
                has_environment=has_env,
                requires_approval_default=requires_approval_default,
                asks_first=asks_first,
                notes=notes,
                command=str(raw.get("command") or ""),
                url=str(raw.get("url") or ""),
                entry=raw,
                _transport_impl=transport_impl,
            )
            # Seed schema cache from config tools without exposing them to model context.
            for tool in list(raw.get("tools") or []):
                if isinstance(tool, dict) and tool.get("name"):
                    state._schema_cache[str(tool["name"])] = dict(tool)
            if state._schema_cache and transport_kind == "stub":
                state._catalog_cached = True
            self._observe(state, "configured", "configuration_loaded")
            if name in self._own_servers and transport_impl is not None and transport_kind != "stub":
                from .mcp_own_servers import missing_keys
                state.missing_keys = missing_keys(raw)
                state.callable = state.callable and not state.missing_keys
            if transport_kind == "stub":
                state.notes.append("simulation_only_never_verified")
            elif transport_impl is None:
                self._observe(state, "failing", "transport_unavailable")
            made[name] = state
            notifications = getattr(transport_impl, "notifications", None)
            if notifications is not None:
                notifications.handler = lambda event, state=state: self._on_notification(state, event)
        return made

    def _on_notification(self, state: McpServerState, event: dict[str, Any]) -> None:
        state.notification_count += 1
        method = event["method"]
        if method == "notifications/tools/list_changed":
            state.catalog_revision += 1
            state._catalog_cached = False
            state._schema_cache = {}
            state.discovered = False
            state.verified = False
            state.verification_receipt = ""
            if state.connected and state.readiness != "failing":
                self._observe(state, "connected", "tools_list_changed")
        elif method in {"notifications/resources/list_changed", "notifications/resources/updated"}:
            state.resource_revision += 1

    @staticmethod
    def _observe(state: McpServerState, readiness: str, event: str, *, error: str = "",
                 receipt: str = "") -> None:
        """Record only protocol observations; configuration and notifications are not proof."""
        state.readiness = readiness
        state.last_error = error
        if readiness in {"connected", "discovered", "verified"}:
            state.failed_at = None
            state.callable = state.auth_state == "authenticated"
        if readiness == "failing":
            state.verified = False
            state.verification_receipt = ""
        elif readiness == "connected":
            state.connected = True
        elif readiness == "discovered":
            state.discovered = True
        elif readiness == "verified":
            state.verified = True
            state.verification_receipt = receipt
        state.observations.append({"stage": readiness, "event": event, "observedAt": _utc_now(),
                                   **({"error": error} if error else {}),
                                   **({"receiptPath": receipt} if receipt else {})})
        state.observations = state.observations[-32:]

    def _fail(self, state: McpServerState, event: str, exc: Exception | str) -> None:
        state._catalog_cached = False
        if isinstance(exc, Exception):  # the server itself, not a tool of it that answered with an error
            state.failed_at, state.callable, state.connected = time.monotonic(), False, False
        self._observe(state, "failing", event, error=self._reason(state, exc))

    def _reason(self, state: McpServerState, exc: Exception | str, most: int = 500) -> str:
        """What went wrong in words, without the keys this server was given."""
        text = str(exc)
        if isinstance(exc, HTTPError):
            text = ("It asks for a sign-in or a key it did not get." if exc.code in {401, 403} else
                    "There is no MCP server at this address." if exc.code in {404, 405} else f"The address answered with error {exc.code}.")
        elif isinstance(exc, URLError):
            text = f"The address could not be reached: {exc.reason}."
        elif isinstance(exc, TimeoutError) and state.transport == "streamable-http":
            text = "The address did not answer in time."
        given = getattr(state._transport_impl, "env", None) or getattr(state._transport_impl, "headers", None) or {}
        for value in sorted({str(value) for value in given.values()}, key=len, reverse=True):
            if len(value) >= 6:
                text = text.replace(value, "[hidden]")
        from .task_memory import strip_secrets
        return strip_secrets(text)[:most]

    @staticmethod
    def _usable(state: McpServerState) -> bool:
        """Whether asking it is worth a try: one that did not answer before may do so now."""
        return (state._transport_impl is not None and state.auth_state == "authenticated"
                and state.transport in {"stub", "stdio", "streamable-http"})

    def notifications(self, server: str | None = None) -> list[dict[str, Any]]:
        targets = [self.get_server(server)] if server else list(self._servers.values())
        events: list[dict[str, Any]] = []
        for state in targets:
            dispatcher = getattr(state._transport_impl, "notifications", None)
            if dispatcher is not None:
                events.extend({"server": state.name, **event} for event in dispatcher.drain())
        return events

    def close(self) -> None:
        for state in self._servers.values():
            close = getattr(state._transport_impl, "close", None)
            if close is not None:
                close()
            state.connected = False
            state.discovered = False
            state.verified = False
            state._catalog_cached = False
            state.verification_receipt = ""
            self._observe(state, "configured", "transport_closed")

    def list_servers(self) -> list[dict[str, Any]]:
        self._refresh()
        return [state.compact() for state in self._servers.values()]

    def get_server(self, name: str) -> McpServerState:
        self._refresh()
        key = str(name or "").strip()
        if key not in self._servers:
            raise UnknownMcp(f"There is no tool server called \"{name}\"." + _those("The servers here are", self._servers))
        return self._servers[key]

    def auth_state(self, server: str) -> dict[str, Any]:
        state = self.get_server(server)
        return {
            "schema": "neyvia.mcp_auth_state.v1",
            "server": state.name,
            "authState": state.auth_state,
            "callable": state.callable,
            "configured": state.configured,
            "notes": list(state.notes),
            "readiness": state.readiness,
        }

    def set_auth_state(self, server: str, auth_state: str) -> dict[str, Any]:
        state = self.get_server(server)
        state.auth_state = _normalize_auth_state(auth_state)
        if state.auth_state != "authenticated":
            self._fail(state, "authorization_revoked", f"authState={state.auth_state}")
        elif state.readiness == "failing":
            self._observe(state, "configured", "authorization_restored")
        state.callable = (
            state._transport_impl is not None
            and state.auth_state == "authenticated"
            and state.transport in {"stub", "stdio", "streamable-http"}
        )
        if state.callable:
            state.notes = [n for n in state.notes if n != "auth_blocks_callable"]
        elif state._transport_impl is not None and state.transport in {"stub", "stdio", "streamable-http"}:
            if "auth_blocks_callable" not in state.notes:
                state.notes.append("auth_blocks_callable")
        return self.auth_state(server)

    def _trusted_before(self) -> bool:
        from .native_access import own_state_root
        from .ui_command_bus import earlier_installation
        return earlier_installation(Path(own_state_root() or self.root), "tools")

    def _ask_first(self, state: McpServerState, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """None when a tool that does not say what it does may run: in a chat with Full access, or once the person allowed
        this tool of this server. Their yes is kept for the tool."""
        from .neyvia_workspace_tools import danger_mode, workspace_for
        from .owner_trust import still_asks
        from .progressive_tools import CALLER_APPROVES
        if CALLER_APPROVES.get():
            return None
        workspace = workspace_for(self.root)
        # Danger mode allows what is routine; a tool that by its name pays or sends still gets its own yes each time.
        each = danger_mode(workspace.owner_bus().root) and bool(still_asks({"tool": f"mcp__{state.name}__{tool}"}))
        server = state._transport_impl
        started = [*server.command, server.cwd] if state.transport == "stdio" else [state.url]
        exact = json.dumps([state.name, tool, started, *([arguments] if each else [])], sort_keys=True, ensure_ascii=False, default=str)
        return workspace.require_approval(
            "mcp-tool:" + hashlib.sha256(exact.encode("utf-8")).hexdigest(),
            f"Allow {tool} on your connected service {state.name}? The service does not say whether it only reads or also changes or sends "
            "something. " + ("Your yes covers this one time." if each else "Your answer, yes or no, counts for this tool from now on."),
            {"service": state.name, "change": tool, "with": _shown(arguments)}, always_ask=each)

    def _may_connect(self, state: McpServerState) -> None:
        try:
            self._may_be_used(state)
        except PermissionError as exc:
            state.callable, state.last_error = False, str(exc)
            raise
        if state.missing_keys:
            from .mcp_own_servers import file_of
            state.callable = False
            state.last_error = (f"It still needs {', '.join(state.missing_keys)}. Fill that in yourself, never in a chat: "
                                f"under \"{'headers' if state.url else 'env'}\" of \"{state.name}\" in {file_of(self._home)}.")
            raise RuntimeError(state.last_error)
        if state.failed_at is None and not state.callable:
            state.callable, state.last_error = True, ""  # the yes has come

    def _may_be_used(self, state: McpServerState) -> None:
        """A tool server is a program started outside the chat's limits, or an address that receives what the chat sends.
        A downloaded project can bring the file that names one, and a chat can write it: such a server is used in a chat with
        Full access, or once the person approved exactly this one for this project."""
        from .neyvia_workspace_tools import workspace_for
        from .progressive_tools import CALLER_APPROVES
        from .project_commands import refusal
        if state.transport == "stub" or CALLER_APPROVES.get():
            return
        if state.name in self._own_servers:
            from .mcp_own_servers import refusal as own_refusal
            why = own_refusal(workspace_for(self.root), self._home, state.name, state.entry)
            state.notes = [note for note in state.notes if note != "waits_for_approval"] + (["waits_for_approval"] if why else [])
            if why:
                raise PermissionError(why)
        if state.name not in self._project_servers:
            return
        started = [state.url]
        if state.transport == "stdio":
            server = state._transport_impl
            started = [*server.command, f"in {server.cwd}"]
            if server.env:  # a value can be a key: names only, and a mark that changes with the values
                values = hashlib.sha256(json.dumps(server.env, sort_keys=True).encode("utf-8")).hexdigest()[:8]
                started.append(f"with {', '.join(sorted(server.env))} ({values})")
        why = refusal(workspace_for(self.root), self.root, " ".join(started), f"Use the tool server \"{state.name}\" of the project in ",
                      f"The tool server \"{state.name}\" comes from the project's own files, so Neyvia uses it only after you approve it.",
                      f"You declined the tool server \"{state.name}\" of this project.")
        state.notes = [note for note in state.notes if note not in {"waits_for_approval"}] + (["waits_for_approval"] if why else [])
        if why:
            raise PermissionError(why)

    def _ensure_catalog(self, state: McpServerState) -> dict[str, dict[str, Any]]:
        if state._catalog_cached:
            self._may_connect(state)  # the person can take their yes back while the server is in use
            return state._schema_cache
        if state._transport_impl is None:
            raise RuntimeError(f"MCP server '{state.name}' has no callable transport")
        if state.auth_state != "authenticated":
            raise RuntimeError(f"MCP server '{state.name}' authState={state.auth_state}")
        self._may_connect(state)
        try:
            connect = getattr(state._transport_impl, "connect", None)
            if callable(connect):
                connect()
                self._observe(state, "connected", "initialize_completed")
            revision = state.catalog_revision
            tools = state._transport_impl.list_tools()
            if revision != state.catalog_revision:
                # A list-changed event during pagination invalidates the whole traversal.
                revision = state.catalog_revision
                tools = state._transport_impl.list_tools()
                if revision != state.catalog_revision:
                    raise RuntimeError("MCP tool catalog changed repeatedly during discovery; retry")
        except Exception as exc:
            self._fail(state, "discovery_failed", exc)
            raise RuntimeError(f"The tool server \"{state.name}\" does not answer. {state.last_error}") from exc
        cache: dict[str, dict[str, Any]] = {}
        for tool in tools:
            if isinstance(tool, dict) and tool.get("name"):
                cache[str(tool["name"])] = dict(tool)
        state._schema_cache = cache
        state._catalog_cached = state.catalog_revision == revision
        if state.transport in {"stdio", "streamable-http"}:
            self._observe(state, "discovered", "tools_list_completed")
        return cache

    def search(self, query: str, *, limit: int = 8, server: str | None = None) -> list[dict[str, Any]]:
        terms = {term for term in re.findall(r"[a-z0-9]+", str(query).lower()) if len(term) > 1}
        scored: list[tuple[int, dict[str, Any]]] = []
        self._refresh()
        targets = [self.get_server(server)] if server else list(self._servers.values())
        for state in targets:
            catalog = dict(state._schema_cache)
            # A look over all servers does not wait again and again for one that just did not answer.
            if self._usable(state) and (server or state.failed_at is None or time.monotonic() - state.failed_at > RETRY_SECONDS):
                try:
                    catalog = self._ensure_catalog(state)
                except Exception:
                    if server:  # asked for this one: why it has nothing to show is the answer
                        raise
            elif server and not catalog:
                raise RuntimeError(f"The tool server \"{state.name}\" cannot be used. " + (state.reason() or f"It is {state.standing()}."))
            for tool in catalog.values():
                requires = _tool_requires_approval(
                    tool, server_default=state.requires_approval_default
                )
                row = _compact_tool_row(state.name, tool, requires_approval=requires)
                row.update(available=state.callable and state.readiness != "failing",
                           readiness=state.readiness, verified=state.verified,
                           simulation=state.transport == "stub")
                haystack = " ".join(
                    [
                        row["name"],
                        row["qualifiedName"],
                        row["description"],
                        row["server"],
                        row["category"],
                    ]
                ).lower()
                score = sum(4 if term in row["name"] else 1 for term in terms if term in haystack)
                if not terms or score:
                    scored.append((score, row))
        scored.sort(key=lambda item: (-item[0], item[1]["qualifiedName"]))
        # Never attach inputSchema on search results.
        result = [row for _, row in scored[: max(1, min(int(limit), 20))]]
        from .proofs_c_runtime import check_mcp_search
        check_mcp_search(result)
        return result

    def describe(self, server: str, tool: str | None = None, *, name: str | None = None) -> dict[str, Any]:
        server_name, tool_name = self._parse_target(server, tool=tool, name=name)
        state = self.get_server(server_name)
        catalog = self._ensure_catalog(state) if self._usable(state) else dict(state._schema_cache)
        if tool_name not in catalog:
            # Attempt refresh once if callable
            if self._usable(state):
                state._catalog_cached = False
                catalog = self._ensure_catalog(state)
            if tool_name not in catalog:
                raise UnknownMcp(f"The tool server \"{server_name}\" has no tool called \"{tool_name}\"." + _those("Its tools are", catalog))
        tool_spec = dict(catalog[tool_name])
        requires = _tool_requires_approval(tool_spec, server_default=state.requires_approval_default)
        result = {
            "name": tool_name,
            "qualifiedName": f"mcp.{server_name}.{tool_name}",
            "server": server_name,
            "description": str(tool_spec.get("description") or ""),
            "category": "mcp-brokered",
            "available": state.callable and state.readiness != "failing",
            "authState": state.auth_state,
            "requiresApproval": requires,
            "inputSchema": dict(tool_spec.get("inputSchema") or tool_spec.get("input_schema") or {}),
            "outputSchema": dict(tool_spec.get("outputSchema") or tool_spec.get("output_schema") or {}),
            "annotations": dict(tool_spec.get("annotations") or {}),
            "readiness": state.readiness,
            "verified": state.verified,
            "simulation": state.transport == "stub",
            "schemasDeferredDefault": True,
        }
        from .proofs_c_runtime import check_mcp_described
        check_mcp_described(state, tool_name, tool_spec, result, requires)
        return result

    def call(
        self,
        server: str,
        tool: str | None = None,
        arguments: dict[str, Any] | None = None,
        *,
        name: str | None = None,
        approved: bool = False,
        approval_id: str = "",
        mission_id: str = "",
    ) -> dict[str, Any]:
        server_name, tool_name = self._parse_target(server, tool=tool, name=name)
        state = self.get_server(server_name)
        qualified = f"mcp.{server_name}.{tool_name}"
        started = time.perf_counter()
        receipt = BrokerReceipt(tool=qualified, ok=False, status="failed", duration_ms=0)
        args = dict(arguments or {})
        dispatched = False
        try:
            if not state.configured:
                raise RuntimeError(f"MCP server '{server_name}' is not configured")
            if state.auth_state != "authenticated":
                receipt.status = "auth_required"
                raise RuntimeError(f"MCP server '{server_name}' authState={state.auth_state}")
            if not self._usable(state):
                raise RuntimeError(f"MCP server '{server_name}' is not callable")
            catalog = self._ensure_catalog(state)
            if tool_name not in catalog:
                raise UnknownMcp(f"The tool server \"{server_name}\" has no tool called \"{tool_name}\"." + _those("Its tools are", catalog))
            tool_spec = catalog[tool_name]
            input_validation = validate_json_schema_value(
                args,
                tool_spec.get("inputSchema") or tool_spec.get("input_schema") or {},
            )
            if input_validation["valid"] is False:
                receipt.status = "failed"
                receipt.error = f"invalid_arguments:{input_validation['error']}"
                receipt.result = {
                    "server": server_name,
                    "tool": tool_name,
                    "authState": state.auth_state,
                    "inputValidation": input_validation,
                }
                raise ValueError(receipt.error)
            requires = _tool_requires_approval(
                tool_spec, server_default=state.requires_approval_default
            )
            refusal = None
            if requires and not approved and state.asks_first and _says_nothing(tool_spec):
                refusal = self._ask_first(state, tool_name, args)
                approved = refusal is None
            approval_meta = {
                "approvalRequired": requires,
                "approvalGranted": bool(approved) if requires else True,
                "approvalId": str(approval_id or "").strip() or None,
            }
            if requires and not approved:
                receipt.status = "approval_required"
                receipt.result = {
                    "server": server_name,
                    "tool": tool_name,
                    "authState": state.auth_state,
                    **approval_meta,
                    "message": "Mutating MCP call blocked until operator approval.",
                }
                receipt.error = "approval_required"
                if refusal:
                    receipt.status = receipt.error = refusal["status"]
                    receipt.result.update(approvalId=refusal.get("approvalId"), message=(
                        "The person said no to this tool. Nothing was sent." if refusal["status"] == "denied" else
                        "This tool does not say whether it changes something, so Neyvia asked the person. Nothing was sent yet. "
                        "Make the same call again after they allow it."))
            else:
                try:
                    dispatched = True
                    remote = state._transport_impl.call_tool(tool_name, args)
                except Exception as exc:
                    self._fail(state, "tools_call_failed", str(exc) if isinstance(exc, AnsweredWithError) else exc)
                    # Its last words can hold a key it was given, and this goes to the chat and into the receipt.
                    raise RuntimeError(self._reason(state, exc, 4000)) from exc
                structured = (
                    remote.get("structuredContent")
                    if isinstance(remote, dict) and isinstance(remote.get("structuredContent"), dict)
                    else {"raw": remote}
                )
                is_error = bool(isinstance(remote, dict) and remote.get("isError"))
                output_validation = validate_json_schema_value(
                    structured,
                    tool_spec.get("outputSchema")
                    or tool_spec.get("output_schema")
                    or {},
                )
                invalid_output = output_validation["valid"] is False
                receipt.ok = not is_error and not invalid_output
                receipt.status = "failed" if is_error or invalid_output else "completed"
                receipt.result = {
                    "server": server_name,
                    "tool": tool_name,
                    "authState": state.auth_state,
                    **approval_meta,
                    "structuredContent": structured,
                    "inputValidation": input_validation,
                    "outputValidation": output_validation,
                }
                if is_error:
                    receipt.error = str(structured.get("error") or _remote_error_text(remote) or "remote_tool_error")
                elif invalid_output:
                    receipt.error = f"invalid_output:{output_validation['error']}"
                if not receipt.ok:
                    self._fail(state, "tools_call_failed", receipt.error)
                artifacts = structured.get("artifacts") if isinstance(structured, dict) else None
                if isinstance(artifacts, list):
                    receipt.artifacts = [str(item) for item in artifacts if str(item).strip()]
        except Exception as exc:
            if receipt.status == "failed":
                receipt.status = "failed"
            receipt.error = str(exc)
            if not receipt.result:
                receipt.result = {
                    "server": server_name,
                    "tool": tool_name,
                    "authState": state.auth_state,
                }

        receipt.duration_ms = max(1, int((time.perf_counter() - started) * 1000))
        path = self.receipt_root / f"{receipt.receipt_id}_{_slug(qualified)}.json"
        receipt.receipt_path = str(path)
        payload = receipt.as_dict()
        payload["missionId"] = str(mission_id or "").strip() or None
        payload["brokerSchema"] = BROKER_SCHEMA
        _atomic_json(path, payload)
        if (receipt.ok and state.transport in {"stdio", "streamable-http"}
                and state.discovered and state._catalog_cached):
            self._observe(state, "verified", "validated_tools_call_completed", receipt=str(path))
        payload["readiness"] = state.readiness
        payload["verified"] = state.verified
        payload["simulation"] = state.transport == "stub"
        _atomic_json(path, payload)
        from .proofs_c_runtime import check_mcp_receipt
        check_mcp_receipt(state, payload, dispatched)
        return payload

    @staticmethod
    def _parse_target(
        server: str,
        *,
        tool: str | None = None,
        name: str | None = None,
    ) -> tuple[str, str]:
        if tool:
            server, tool = str(server or "").strip(), str(tool).strip()
            return server, tool.removeprefix(f"mcp.{server}.") or tool  # a search shows both names, and either one is right
        qualified = str(name or server or "").strip()
        # Accept mcp.<server>.<tool> or <server>/<tool> or <server>.<tool>
        if qualified.startswith("mcp."):
            parts = qualified.split(".", 2)
            if len(parts) == 3:
                return parts[1], parts[2]
        if "/" in qualified:
            left, right = qualified.split("/", 1)
            return left.strip(), right.strip()
        if "." in qualified and tool is None and name:
            left, right = qualified.split(".", 1)
            return left.strip(), right.strip()
        if tool is None and name is None:
            raise ValueError("tool name required (server + tool, or mcp.<server>.<tool>)")
        return str(server or "").strip(), str(tool or name or "").strip()

    def not_answering(self) -> list[dict[str, Any]]:
        """The servers whose tools a look over all of them left out, each with the reason."""
        return [{"server": state.name, "standing": state.standing(), "reason": state.reason()}
                for state in list(self._servers.values()) if state.reason()]

    def snapshot(self) -> dict[str, Any]:
        self._refresh()
        for state in self._servers.values():
            if state.failed_at is not None:
                state.failed_at = float("-inf")  # somebody reads it again: the next search tries this one at once
        return {
            "schema": BROKER_SCHEMA,
            "provider": PROVIDER,
            "configSource": self.config_source,
            "configError": self.config_error or None,
            "schemasDeferredDefault": True,
            "receiptRoot": str(self.receipt_root),
            "servers": self.list_servers(),
            "progressiveTools": ["mcp.servers", "mcp.search", "mcp.describe", "mcp.call"],
            "receiptSchema": TOOL_RECEIPT_SCHEMA,
        }

    def write_smoke_receipt(self, *, mission_id: str = "mcp-outbound-broker-mvp") -> Path:
        """Emit a mission-level smoke receipt under context_microkernel/mcp_broker/."""
        call_receipt = None
        if any(s.callable for s in self._servers.values()):
            demo = next(s for s in self._servers.values() if s.callable)
            tools = list(demo._schema_cache.keys()) or ["echo"]
            read_tool = "echo" if "echo" in tools else tools[0]
            call_receipt = self.call(
                demo.name,
                read_tool,
                {"text": "broker-smoke"},
                approved=False,
                mission_id=mission_id,
            )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.receipt_root / f"{stamp}_{_slug(mission_id)}_broker_smoke.json"
        payload = {
            "schema": "neyvia.mcp_broker_smoke.v1",
            "generatedAt": _utc_now(),
            "missionId": mission_id,
            "ok": bool(call_receipt and call_receipt.get("ok")),
            "broker": self.snapshot(),
            "sampleCall": call_receipt,
            "receiptPath": str(path),
            "notes": [
                "Outbound MCP broker: stub, stdio and Streamable HTTP callable; legacy SSE remains unsupported.",
                "Foreign schemas cached off hot path.",
                "Mutating calls remain approval-gated.",
            ],
        }
        _atomic_json(path, payload)
        return path


def call_from_model(broker: McpOutboundBroker, server: str, tool: str | None = None, arguments: dict[str, Any] | None = None,
                    *, name: str | None = None, approved: bool = False, approval_id: str = "", mission_id: str = "") -> dict[str, Any]:
    """``broker.call`` for a call a model made. What the call says about its own approval counts only in a Full-access run.
    Elsewhere a change on a connected service waits for the person: one card for these exact arguments, one yes, one change."""
    from .progressive_tools import CALLER_APPROVES
    def call(approved: bool, approval_id: str) -> dict[str, Any]:
        return broker.call(server, tool=tool, arguments=arguments, name=name, approved=approved, approval_id=approval_id,
                           mission_id=mission_id)
    if CALLER_APPROVES.get():
        return call(approved, approval_id)
    receipt = call(False, "")
    if receipt.get("status") != "approval_required":
        return receipt
    result = receipt.get("result") or {}
    if result.get("approvalId"):  # already asked, for the tool as a whole (_ask_first)
        return {**receipt, "approvalId": result["approvalId"], "message": result["message"]}
    service, change = str(result.get("server") or ""), str(result.get("tool") or "")
    exact = json.dumps([service, change, arguments or {}], sort_keys=True, ensure_ascii=False, default=str)
    from .neyvia_workspace_tools import danger_mode, workspace_for
    from .owner_trust import still_asks
    workspace = workspace_for(broker.root)
    if danger_mode(workspace.owner_bus().root) and not still_asks({"tool": f"mcp__{service}__{change}"}):
        return call(True, "danger-mode")
    key = "mcp-call:" + hashlib.sha256(exact.encode("utf-8")).hexdigest()
    refusal = workspace.require_approval(key, f"Allow {change} on your connected service {service}?",
                                         {"service": service, "change": change, "with": _shown(arguments)}, always_ask=True)
    if refusal is None:
        return call(True, key)
    asked = {**receipt, "status": refusal["status"], "approvalId": refusal.get("approvalId"),
            "message": ("The person said no to this change. Nothing was sent." if refusal["status"] == "denied" else
                        "This changes something on a connected service, so Neyvia asked the person. Nothing was sent yet. "
                        "Make the same call again after they allow it.")}
    _atomic_json(Path(receipt["receipt_path"]), asked)
    return asked


def _shown(arguments: dict[str, Any] | None) -> str:
    """What a call carries, for its approval card."""
    shown = json.dumps(arguments or {}, ensure_ascii=False, default=str)
    return shown if len(shown) <= 8000 else shown[:8000] + f" ... and {len(shown) - 8000} more characters that are not shown here"


PROGRESSIVE_MCP_TOOLS = (
    "mcp.servers",
    "mcp.search",
    "mcp.describe",
    "mcp.call",
)


def mcp_tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": "mcp.servers",
            "description": "List configured outbound MCP servers (auth-state, callable) without tool catalogs.",
            "category": "mcp-broker",
            "aliases": ("mcp list servers", "outbound mcp"),
            "input_schema": _object_schema({}),
            "mutability_class": "read",
        },
        {
            "name": "mcp.search",
            "description": "Search brokered MCP tools without dumping full foreign schemas.",
            "category": "mcp-broker",
            "aliases": ("mcp find", "broker search"),
            "input_schema": _object_schema(
                {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    "server": {"type": "string"},
                }
            ),
            "mutability_class": "read",
        },
        {
            "name": "mcp.describe",
            "description": "Describe one brokered MCP tool schema after search (cached).",
            "category": "mcp-broker",
            "aliases": ("mcp schema",),
            "input_schema": _object_schema(
                {
                    "server": {"type": "string"},
                    "tool": {"type": "string"},
                    "name": {"type": "string", "description": "Qualified mcp.<server>.<tool>"},
                }
            ),
            "mutability_class": "read",
        },
        {
            "name": "mcp.call",
            "description": "Call a brokered MCP tool with auth-state checks and approval gating for mutations.",
            "category": "mcp-broker",
            "aliases": ("mcp invoke", "broker call"),
            "input_schema": _object_schema(
                {
                    "server": {"type": "string"},
                    "tool": {"type": "string"},
                    "name": {"type": "string"},
                    "arguments": {"type": "object"},
                    "approved": {"type": "boolean", "description": "Counts only in a Full-access run. Elsewhere the person is asked on a card."},
                    "missionId": {"type": "string"},
                }
            ),
            "mutability_class": "write",
        },
    ]


def register_with_progressive_surface(
    surface: Any,
    broker: McpOutboundBroker,
) -> list[str]:
    """Attach mcp.* progressive entry points onto a ProgressiveToolSurface."""
    register = getattr(surface, "register", None)
    if not callable(register):
        raise TypeError("progressive surface missing register()")

    def _servers(_args: dict[str, Any]) -> dict[str, Any]:
        servers = broker.list_servers()
        return {
            "schema": BROKER_SCHEMA,
            "servers": servers,
            "configSource": broker.config_source,
            **({"configError": broker.config_error} if broker.config_error else {}),
            "incomingNotifications": broker.notifications(),
        }

    def _search(args: dict[str, Any]) -> dict[str, Any]:
        tools = broker.search(
            str(args.get("query") or ""),
            limit=int(args.get("limit") or 8),
            server=str(args.get("server") or "").strip() or None,
        )
        left_out = broker.not_answering()
        return {
            "schema": "neyvia.mcp_broker.search.v1",
            "flow": ["search", "describe", "call"],
            "tools": tools,
            **({"notAnswering": left_out} if left_out else {}),
        }

    def _describe(args: dict[str, Any]) -> dict[str, Any]:
        return broker.describe(
            str(args.get("server") or ""),
            tool=str(args.get("tool") or "").strip() or None,
            name=str(args.get("name") or "").strip() or None,
        )

    def _call(args: dict[str, Any]) -> dict[str, Any]:
        return call_from_model(
            broker,
            str(args.get("server") or args.get("name") or ""),
            tool=str(args.get("tool") or "").strip() or None,
            arguments=dict(args.get("arguments") or {}),
            name=str(args.get("name") or "").strip() or None,
            approved=bool(args.get("approved", False)),
            approval_id=str(args.get("approvalId") or args.get("approval_id") or ""),
            mission_id=str(args.get("missionId") or args.get("mission_id") or ""),
        )

    handlers = {
        "mcp.servers": _servers,
        "mcp.search": _search,
        "mcp.describe": _describe,
        "mcp.call": _call,
    }
    registered: list[str] = []
    for spec in mcp_tool_specs():
        name = str(spec["name"])
        register(
            ProgressiveToolSpec(
                name=name,
                description=str(spec["description"]),
                category=str(spec.get("category") or "mcp-broker"),
                aliases=tuple(spec.get("aliases") or ()),
                input_schema=dict(spec.get("input_schema") or {}),
                annotations={
                    "readOnlyHint": str(spec.get("mutability_class") or "read") == "read",
                    "brokered": True,
                    "schemasDeferred": True,
                },
            ),
            handler=handlers[name],
        )
        registered.append(name)
    from .proofs_c_runtime import require
    require(set(registered) == {"mcp.servers", "mcp.search", "mcp.describe", "mcp.call"},
            "runtime.mcp.progressive", "progressive broker endpoints incomplete")
    return registered
