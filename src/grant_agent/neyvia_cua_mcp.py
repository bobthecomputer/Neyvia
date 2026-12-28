"""MCP agent adapter to the PC-owned Cua session, approvals and shared preview log."""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import threading
import secrets
from typing import Any, BinaryIO
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .cua_launch import valid_backend_url


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = (), *, read_only: bool = False) -> dict:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False, "idempotentHint": read_only, "openWorldHint": False}}


PREVIEW_TOOLS = [
    _tool("cua_state", "First call: check agentDesktop.available, its guard and input capabilities, then start_session(app=...). "
          "Sessions run only on the private agent desktop; full access or the saved project choice also authorizes consequential "
          "local actions there. Never use the owner's desktop.", {}, read_only=True),
    _tool("register_window", "Register one window launched by this session on the private agent desktop in Agent view. Use launch_app "
          "then list_windows first. Other sessions' windows and the owner's desktop refuse.",
          {"window_id": {"type": "integer"}}, ("window_id",)),
    _tool("preview_log", "Read this chat's Cua session's shared action log, including the person's actions.",
          {"since_seq": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, read_only=True),
    _tool("preview_wait", "Wait while the person holds control. Resume only after Give back; read their note and actions.",
          {"timeout_ms": {"type": "integer", "minimum": 0, "maximum": 600000}}, read_only=True),
    _tool("request_app", "Add another application to this session (allowed at once on the agent desktop; Neyvia and the driver are never targets).",
          {"app": {"type": "string", "minLength": 1}, "reason": {"type": "string", "minLength": 1}}, ("app", "reason")),
    _tool("preview_note", "Add an agent note to the shared preview log.",
          {"text": {"type": "string", "maxLength": 500}}, ("text",)),
    _tool("preview_show", "Show this session's interactive computer-use preview to the person.", {}),
    _tool("preview_offer", "Hand the person live control to try something themselves, hidden on the agent desktop: a window of this session "
          "(window_id) or this chat's PLAYABLE.json build (build: true). They get a Take control card and use it inside Neyvia at "
          "up to 60 fps with mouse, keyboard or controller; nothing opens on their screen. You pause on it: preview_wait, then read their note.",
          {"window_id": {"type": "integer"}, "build": {"type": "boolean"}, "note": {"type": "string", "maxLength": 300}}),
]
from .neyvia_cua import TARGET, STEP, TASK_PROPERTIES
PREVIEW_TOOLS += [
    _tool("task_run", "LAYA drives this granted agent-desktop app with independent postchecks; unseen/irreversible steps escalate. learnOnly records verified agent CUA actions.",
          TASK_PROPERTIES, ("window_id", "goal", "expect")),
    _tool("adapt_app", "Read-only first-use app exploration and quarantined CL manual; visual fallback is explicit.",
          {**TARGET, "visual": {"type": "boolean"}}, ("window_id",)),
    _tool("run_flow", "Execute a verified background flow, promote successful scoped learning and compile repeated grounded runs.",
          {**TARGET, "steps": {"type": "array", "items": STEP, "minItems": 1, "maxItems": 16}}, ("window_id", "steps")),
]


def agent_tools(service):
    """Keep upstream action schemas while describing the actual private-desktop policy. Tools that read the owner's
    desktop (its state, screen size, cursor) are not offered: the driver refuses them anyway."""
    import copy
    tools = []
    for original in service.upstream.list_tools():
        if original["name"] in {"get_desktop_state", "get_cursor_position", "get_screen_size"}:
            continue
        tool = copy.deepcopy(original)
        # The PC facade returns its own verified ActionResult/session shapes;
        # the upstream direct-desktop output contract does not describe them.
        tool.pop("outputSchema", None)
        schema = tool.setdefault("inputSchema", {"type": "object", "properties": {}})
        schema.setdefault("properties", {})
        if tool["name"] == "start_session":
            tool["description"] = ("After cua_state reports agentDesktop.available, start one explicit app on the private agent desktop. "
                "A project set to Ask each time returns approval_pending promptly with the session in _meta; the owner answers from the "
                "desktop or phone bell and the request never expires. Poll get_session or cua_state, then retry start_session. No owner-desktop access.")
            schema["properties"]["app"] = {"type": "string", "minLength": 1}
            schema["required"] = ["app"]
        elif tool["name"] == "launch_app":
            tool["description"] = ("Launch an allowed absolute executable on Neyvia's private agent desktop in this session's own job. "
                "Use additional_arguments for arguments. Without full access the person is asked first unless it is the installed app, "
                "opened on documents. Brokered, singleton or unsupported apps refuse without opening on the owner's desktop. "
                "Observe list_windows and get_window_state before acting; start_minimized does not create isolation.")
            schema["properties"]["disposable_target"] = {"type": "object", "properties": {"path": {"type": "string"}, "token": {"type": "string"}}, "required": ["path", "token"]}
        tools.append(tool)
    return tools + PREVIEW_TOOLS


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("The local Cua backend must not redirect requests")


class CuaMCPServer:
    def __init__(self, backend_url: str | None = None) -> None:
        self.url = (backend_url or os.environ.get("NEYVIA_UI_BACKEND_URL", "http://127.0.0.1:48171")).rstrip("/")
        if not valid_backend_url(self.url):
            raise ValueError("Computer use needs the address of the Neyvia service on this PC, such as http://127.0.0.1:47880")
        self._opener = build_opener(ProxyHandler({}), _NoRedirect(), HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._authenticated = False
        self._initialized = False
        self.session_id = ""
        self.connection_id = secrets.token_hex(12)
        self.client = {"chatId": os.environ.get("NEYVIA_CHAT_ID", ""),
                       "app": os.environ.get("NEYVIA_APP", ""), "title": os.environ.get("NEYVIA_CHAT_TITLE", "")}

    def _http(self, path: str, body: dict | None = None, *, timeout: float = 130) -> Any:
        request = Request(self.url + path, data=None if body is None else json.dumps(body).encode("utf-8"),
                          headers={"Content-Type": "application/json", "Origin": self.url})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                value = json.load(response)
        except HTTPError as exc:
            if exc.code == 401:
                self._authenticated = False
            # Keep the backend's reason (session_pending, app_not_allowed...): a bare status left agents guessing.
            try:
                reason = json.loads(exc.read() or b"{}").get("error")
            except (ValueError, AttributeError, OSError):
                reason = None
            raise RuntimeError("Cua backend HTTP " + str(exc.code) + (": " + str(reason)[:300] if reason else "")) from exc
        if not isinstance(value, dict) or value.get("ok") is not True:
            raise RuntimeError(str(value.get("error", "Invalid Cua backend response")) if isinstance(value, dict) else "Invalid Cua backend response")
        return value.get("data", value)

    def _authenticate(self) -> None:
        if not self._authenticated:
            self._http("/api/auth/local-session", {})
            self._authenticated = True

    def handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        identity = request.get("id")
        method = request.get("method")
        if "id" not in request:
            return None
        try:
            params = request.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("MCP params must be an object")
            if method == "initialize":
                if not self._initialized:
                    name = str((params.get("clientInfo") or {}).get("name") or "cua-agent")
                    self.client["chatId"] = self.client["chatId"] or name
                    self.client["app"] = self.client["app"] or name
                    self._initialized = True
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "neyvia-cua", "version": "1.0.0"},
                          "instructions": "For visual work on games or apps, open the build on your private agent desktop and inspect it; the owner "
                          "watches it in the chat's Live view and can take over. Start with cua_state, then start_session(app=...), launch_app, "
                          "list_windows, register_window(window_id=...), inspect, act and capture. Check agentDesktop.input before game guard tests: "
                          "this backend uses UI Automation and window messages, not SendInput. Registration accepts only this session's own private "
                          "window. Consequential local actions follow the saved chat mode and project choice; outbound actions keep their approvals. "
                          "Never open, capture or control the owner's desktop as a fallback."}
            elif method == "ping":
                result = {}
            elif not self._initialized:
                raise ValueError("Initialize the MCP connection before using tools")
            elif method == "tools/list":
                self._authenticate()
                value = self._http("/api/ui/cua/tools")
                tools = value if isinstance(value, list) else value.get("tools")
                if not isinstance(tools, list):
                    raise RuntimeError("Cua backend returned an invalid tool inventory")
                result = {"tools": tools}
            elif method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments", {})
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    raise ValueError("A tool name and arguments object are required")
                self._authenticate()
                result = self._http("/api/ui/cua", {"op": "driver", "args": {
                    "tool": name, "arguments": arguments, "client": dict(self.client),
                    "sessionId": self.session_id, "connectionId": self.connection_id, "requestId": identity, "requestMeta": params.get("_meta") or {}}},
                    timeout=610 if name == "preview_wait" else 130)
                if not isinstance(result, dict) or not isinstance(result.get("content"), list):
                    raise RuntimeError("Cua backend did not return an MCP ToolResult")
                preview = (result.get("_meta") or {}).get("neyvia/preview") or {}
                selected = preview.get("session")
                if isinstance(selected, dict):
                    selected = selected.get("id")
                if not selected and name == "start_session" and not result.get("isError"):
                    selected = (result.get("structuredContent") or {}).get("session")
                if selected:
                    if self.session_id and str(selected) != self.session_id:
                        raise RuntimeError("Cua backend changed this connection's bound session")
                    self.session_id = str(selected)
                if name == "end_session" and not result.get("isError"):
                    self.session_id = ""
            else:
                return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": "Unknown MCP method"}}
            return {"jsonrpc": "2.0", "id": identity, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32000, "message": str(exc)}}


def _read_message(source: BinaryIO) -> tuple[dict, str] | None:
    line = source.readline()
    while line and not line.strip():
        line = source.readline()
    if not line:
        return None
    if line.lower().startswith(b"content-length:"):
        length = int(line.split(b":", 1)[1].strip())
        if length < 0 or length > 16 * 1024 * 1024:
            raise ValueError("MCP message exceeds the 16 MB limit")
        while True:
            header = source.readline()
            if header in {b"\r\n", b"\n"}:
                break
            if not header:
                raise EOFError("Incomplete MCP header")
        body = source.read(length)
        if len(body) != length:
            raise EOFError("Incomplete MCP body")
        framing = "content_length"
    else:
        body, framing = line, "newline"
    value = json.loads(body.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("MCP request must be an object")
    return value, framing


def main() -> int:
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    server = CuaMCPServer()
    write_lock = threading.Lock()
    while True:
        try:
            item = _read_message(sys.stdin.buffer)
            if item is None:
                return 0
            request, framing = item
            response = server.handle(request)
            if response is not None:
                body = json.dumps(response, ensure_ascii=False).encode("utf-8")
                wire = (f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
                        if framing == "content_length" else body + b"\n")
                with write_lock:
                    sys.stdout.buffer.write(wire)
                    sys.stdout.buffer.flush()
        except (ValueError, EOFError) as exc:
            print("Invalid MCP input: " + str(exc), file=sys.stderr)
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
