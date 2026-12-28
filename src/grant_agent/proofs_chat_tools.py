"""Contract conn.chat.tools-reachable: every way Neyvia starts an agent chat can call the tools its instructions name.

For each chat kind (Neyvia's own agent, connected Codex start and resume, Night Shift workers, connected Claude Code) the
launch is captured from the real code path, the Neyvia MCP server starts with the captured command, arguments, cwd and approvals,
with isolated homes and scoped installed-library/public-tokenizer dependencies, and every tool the instructions name (the CL primer, dotted neyvia.* names, mcp__ and neyvia_ names,
plus the server's own initialize instructions, which the model also sees) must be listed or found through the chat's
own discovery route, and callable without a per-call approval under that chat's approval policy. One read tool and one
CL read then really run through the server. A primer that names a tool the chat cannot reach fails.

Approval rules, from real receipts (D:\\NeyviaRuns\\d19\\gateway-proof, codex 0.163.0): Codex runs an MCP tool marked
readOnlyHint without asking and declines (approval "never") or asks about (approval "on-request") any other tool that
the server config does not pre-approve; Claude Code asks about every MCP tool that --allowedTools does not name unless
the chat runs with bypassPermissions.
"""
from __future__ import annotations

import json
import hashlib
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path

CONTRACT = "conn.chat.tools-reachable"
REPO = Path(__file__).resolve().parents[2]
PRIMER_HEAD = "CL 1.1 - reading and acting in Neyvia"
READ_TOOL = ("neyvia.manual.load", {"id": "intent", "chapter": "brief", "maxChars": 600})
CL_READ = 'help("notes")'
MULTI_ASK = "1. Read the notes in this folder.\n2. Also list what changed today."
CLAUDE_SERVER = "plugin_neyvia_neyvia"
# Codex starts stdio MCP servers with only these variables of its own environment plus the server's configured env.
CODEX_ENV = ("PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "USERNAME", "USERDOMAIN", "USERPROFILE",
             "HOMEDRIVE", "HOMEPATH", "HOME", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA",
             "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "LANG", "LOGNAME", "SHELL", "USER", "TZ")


class Failure(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Failure(f"Contract {CONTRACT}: {message}")


# ---------------------------------------------------------------- what the instructions name

def named(text):
    """Tool names a model is told to use, as written: dotted neyvia.* names, mcp__<server>__<tool>, bare neyvia_<tool>."""
    dotted = {m.group(0) for m in re.finditer(r"(?<![\w/\\.-])neyvia(?:\.[a-z][a-z0-9_]*(?:-[a-z0-9_]+)*)+", text)}
    # A trailing underscore is a placeholder such as mcp__neyvia__neyvia_<name>, not a name.
    mcp = {(server, tool) for server, tool in re.findall(r"\bmcp__([A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*)__([A-Za-z0-9_-]+)", text)
           if not tool.endswith("_")}
    bare = set(re.findall(r"(?<!\w)neyvia_[a-z][a-z0-9]*(?:_[a-z0-9]+)*(?![\w<])", text))
    deferred = set(re.findall(r'\btools_describe\(name="([\w.-]+)"\)', text))
    return {"primer": PRIMER_HEAD in text, "dotted": sorted(dotted), "mcp": sorted(mcp), "bare": sorted(bare),
            "deferred": sorted(deferred)}


def sanitize(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


# ---------------------------------------------------------------- a stdio MCP client for the real server

@contextmanager
def _database_scope(root):
    """Keep real scratch databases attached while children read the catalog.

    Production handlers retain their own connections, transactions and fresh
    reads. Only repeated last-connection WAL checkpoints are avoided.
    """
    from .ui_command_bus import bus_for
    from .lesson_evolver import service_for
    with bus_for(root).connection_scope():
        lessons = sqlite3.connect(service_for(root).path)
        try:
            lessons.execute("SELECT COUNT(*) FROM lessons").fetchone()
            yield
        finally:
            lessons.close()


def _token_cache(cwd):
    """The token table that ships with the app, under the name tiktoken looks for in the isolated fixture."""
    key = "fb374d419588a4632f3f557e76b4b70aebbca790"
    digest = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    shipped = Path(__file__).resolve().parents[1] / "neyvia_cl/o200k_base.tiktoken"
    data = shipped.read_bytes() if shipped.is_file() else b""
    if hashlib.sha256(data).hexdigest() != digest:
        raise Failure("The token table that ships with Neyvia is missing or changed: " + str(shipped))
    target = Path(cwd) / "token-cache"
    target.mkdir(parents=True, exist_ok=True)
    cached = target / key
    if not cached.is_file() or hashlib.sha256(cached.read_bytes()).hexdigest() != digest:
        # Concurrent launch checks may share cwd: publish complete
        # bytes atomically so tiktoken never sees a truncated cache.
        from uuid import uuid4
        pending = target / (key + "." + uuid4().hex + ".tmp")
        pending.write_bytes(data)
        pending.replace(cached)
    return str(target)


class Stdio:
    def __init__(self, command, args, env, cwd):
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        self.argv = [command, *args]
        # The proof worker hides account directories. Restore only its already
        # imported Python library locations to this MCP child, not to Chromium
        # or the worker, and never restore HOME/APPDATA or credential paths.
        packages = [path for path in sys.path if path and Path(path).is_dir()
                    and Path(path).name.lower() in {"site-packages", "dist-packages"}]
        child_env = {**env, "PYTHONPATH": os.pathsep.join(dict.fromkeys(
            [path for path in str(env.get("PYTHONPATH") or "").split(os.pathsep) if path] + packages))}
        require(all(child_env.get(key) == env.get(key) for key in
                    ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")),
                "MCP library resolution changed the worker's account isolation")
        child_env["TIKTOKEN_CACHE_DIR"] = _token_cache(cwd)
        self._connection = None
        if "--root" in args:
            root = Path(args[args.index("--root") + 1]).resolve()
            root.relative_to(Path(cwd).resolve())  # Only this disposable chat folder.
            self._connection = _database_scope(root)
            self._connection.__enter__()
        try:
            self.process = subprocess.Popen(self.argv, cwd=cwd, env=child_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, **hidden_windows_subprocess_kwargs())
        except BaseException:
            if self._connection:
                self._connection.__exit__(*sys.exc_info())
            raise
        self.trace = Path(cwd) / "mcp-proof-trace.jsonl"
        self.lines, self.errors, self.next_id = queue.Queue(), [], 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _read(self):
        for raw in self.process.stdout:
            self.lines.put(raw.decode("utf-8", "replace"))
        self.lines.put(None)

    def _drain(self):
        for raw in self.process.stderr:
            self.errors.append(raw.decode("utf-8", "replace"))
            del self.errors[:-40]

    def send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def request(self, method, params=None, timeout=180.0):
        self.next_id += 1
        identity = self.next_id
        with self.trace.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": time.time(), "pid": self.process.pid, "method": method,
                "tool": (params or {}).get("name"), "state": "sent"}) + "\n")
        self.send({"jsonrpc": "2.0", "id": identity, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                raise Failure(f"Contract {CONTRACT}: {self.argv[1:3]} gave no answer to {method} in {timeout:.0f} s; "
                              f"stderr: {''.join(self.errors)[-600:]}") from None
            if line is None:
                raise Failure(f"Contract {CONTRACT}: the MCP server exited (code {self.process.poll()}) during {method}; "
                              f"stderr: {''.join(self.errors)[-900:]}")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if message.get("id") == identity:
                with self.trace.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"at": time.time(), "pid": self.process.pid, "method": method,
                        "tool": (params or {}).get("name"), "state": "answered"}) + "\n")
                return message

    def call(self, name, arguments):
        answer = self.request("tools/call", {"name": name, "arguments": arguments})
        result = answer.get("result") if isinstance(answer.get("result"), dict) else {}
        text = "".join(part.get("text", "") for part in result.get("content") or [] if isinstance(part, dict))
        return {"ok": "error" not in answer and not result.get("isError"), "text": text or json.dumps(answer.get("error")),
                "structuredContent": result.get("structuredContent")}

    def close(self):
        # Only the process this check started.
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(10)
        finally:
            if self._connection:
                self._connection.__exit__(None, None, None)
                self._connection = None


def start_server(spec, cwd, env):
    client = Stdio(spec["command"], spec.get("args") or [], env, cwd)
    initialized = client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                "clientInfo": {"name": "neyvia-chat-tools-contract", "version": "1"}})
    require("result" in initialized, f"initialize failed: {initialized.get('error')}")
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listed = client.request("tools/list")
    require("result" in listed, f"tools/list failed: {listed.get('error')}")
    return client, initialized["result"].get("instructions") or "", listed["result"].get("tools") or []


# ---------------------------------------------------------------- reachability under each harness's approval rules

def codex_reach(client, tools, spec, names):
    """Codex: listed and (readOnlyHint or pre-approved), directly or through neyvia.tools.describe's call target."""
    rows = {row["name"]: row for row in tools}
    approved = {name for name, rule in (spec.get("tools") or {}).items() if (rule or {}).get("approval_mode") == "approve"}

    def callable_(name):
        return name in rows and (name in approved or bool((rows[name].get("annotations") or {}).get("readOnlyHint")))

    def why(name):
        return "not listed" if name not in rows else "listed but needs a per-call approval (not readOnlyHint, not pre-approved)"

    by_mcp = {sanitize(name): name for name in rows}
    found, missing = [], []
    wanted = set(names["dotted"]) | ({"neyvia.cl"} if names["primer"] else set())
    for name in sorted(wanted):
        if name in rows:
            (found if callable_(name) else missing).append({"tool": name, "route": "listed", **({} if callable_(name) else {"why": why(name)})})
            continue
        if not callable_("neyvia.tools.describe"):
            missing.append({"tool": name, "why": "not listed and neyvia.tools.describe is not callable: " + why("neyvia.tools.describe")})
            continue
        described = client.call("neyvia.tools.describe", {"name": name})
        try:
            row = (described.get("structuredContent") or json.loads(described["text"])) if described["ok"] else {}
        except json.JSONDecodeError:
            row = {}
        target = row.get("callTarget")
        if target and callable_(target) and row.get("allowedInRun") is not False:
            found.append({"tool": name, "route": target})
        else:
            missing.append({"tool": name, "why": ("discovery does not know it" if not target else
                            f"its call target {target} is not callable" if not callable_(target) else "not allowed in this run")})
    for server, tool in names["mcp"]:
        if server != "neyvia":
            continue
        name = by_mcp.get(tool)
        (found if name and callable_(name) else missing).append(
            {"tool": f"mcp__{server}__{tool}", "route": name or "", **({} if name and callable_(name) else {"why": why(name or tool)})})
    for tool in names["bare"]:
        name = by_mcp.get(tool)
        (found if name and callable_(name) else missing).append(
            {"tool": tool, "route": name or "", **({} if name and callable_(name) else {"why": why(name or tool)})})
    return found, missing, callable_


def claude_reach(client, tools, mode, allowed, names, mutability):
    """Claude Code: listed (or known to tools_describe) and allowed without asking (--allowedTools or bypassPermissions).
    In an ask-first mode (plan, manual) a tool that can change things may ask, as that mode promises; reads and
    discovery may not. `mutability` maps neyvia.* names to the catalog's mutability class."""
    from .claude_code_mods import UNASKED_MODES
    rows = {row["name"]: row for row in tools}
    ask_first = mode not in UNASKED_MODES
    changes = {"cl", "tools_call"} | {sanitize(name.removeprefix("neyvia.")) for name, kind in mutability.items()
                                     if kind not in {"read", "none"}}

    def callable_(short):
        return short in rows and (mode == "bypassPermissions" or f"mcp__{CLAUDE_SERVER}__{short}" in allowed
                                  or f"mcp__{CLAUDE_SERVER}" in allowed)

    def why(short):
        return "not listed" if short not in rows else f"listed but Claude Code asks the person before every call (mode {mode or 'default'}, not in --allowedTools)"

    found, missing, asks = [], [], []

    def place(tool, short, route):
        if callable_(short):
            found.append({"tool": tool, "route": route})
        elif ask_first and short in rows and short in changes:
            asks.append({"tool": tool, "route": route, "why": f"can change things; asks first in mode {mode or 'default'}"})
        else:
            missing.append({"tool": tool, "route": route, "why": why(short)})

    wanted = set(names["dotted"]) | ({"neyvia.cl"} if names["primer"] else set())
    for name in sorted(wanted):
        short = sanitize(name.removeprefix("neyvia."))
        if short in rows:
            place(name, short, short)
            continue
        if not callable_("tools_describe"):
            missing.append({"tool": name, "why": "not listed, and tools_describe: " + why("tools_describe")})
            continue
        described = client.call("tools_describe", {"name": name})
        if not described["ok"]:
            missing.append({"tool": name, "why": described["text"][:200]})
        elif mutability.get(name) in {"read", "none"} or not ask_first:
            place(name, "tools_call", "tools_call") if callable_("tools_call") else missing.append(
                {"tool": name, "route": "tools_call", "why": "a read reachable only through tools_call, which " + why("tools_call")})
        else:
            place(name, "tools_call", "tools_call")
    # For instructions that explicitly request a gated operation, discovery
    # must work immediately. Verify the real catalog and the returned route.
    for short in names.get("deferred", []):
        name = "neyvia." + short
        if not callable_("tools_describe"):
            missing.append({"tool": name, "why": why("tools_describe")})
            continue
        description = client.call("tools_describe", {"name": short})
        details = json.loads(description["text"]) if description["ok"] else {}
        if (details.get("name") != name or details.get("callTarget") != "tools_call"
                or details.get("callArguments", {}).get("tool") != name):
            missing.append({"tool": name, "why": "discovery returned no matching call route"})
        else:
            place(name, "tools_call", "tools_describe -> tools_call")
    for server, tool in names["mcp"]:
        if server == CLAUDE_SERVER:
            place(f"mcp__{server}__{tool}", tool, tool)
    for tool in names["bare"]:
        missing.append({"tool": tool, "why": "Codex-style name; Claude Code chats name Neyvia tools mcp__plugin_neyvia_neyvia__*"})
    for short in ("tools_search", "tools_describe", "cl_describe"):
        if short in rows and not callable_(short):
            missing.append({"tool": short, "why": "discovery " + why(short)})
    return found, missing, asks, callable_


def verdict(kind, names, found, missing, ran):
    row = {"kind": kind, "named": names, "reachable": found, "unreachable": missing, "ran": ran}
    row["ok"] = not missing and all(call["ok"] for call in ran)
    return row


# ---------------------------------------------------------------- Codex-family launches

def toml_value(text):
    return tomllib.loads("v = " + text)["v"]


def codex_cli_config(args):
    """`--config key=value` overrides (Neyvia's own agent) into the nested config Codex builds from them."""
    config = {}
    for flag, item in zip(args, args[1:]):
        if flag != "--config":
            continue
        key, _, value = item.partition("=")
        node = config
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = toml_value(value)
    return config


def codex_env(spec):
    return {**{key: os.environ[key] for key in CODEX_ENV if key in os.environ}, **(spec.get("env") or {})}


def check_codex(kind, spec, instructions, cwd, policy):
    require(spec, f"{kind}: no Neyvia MCP server in the launch config")
    require(spec.get("enabled", True) is not False, f"{kind}: the Neyvia MCP server is configured but disabled")
    client, server_instructions, tools = start_server(spec, cwd, codex_env(spec))
    try:
        names = named(instructions + "\n" + server_instructions)
        found, missing, callable_ = codex_reach(client, tools, spec, names)
        ran = []
        if callable_("neyvia.native.call"):
            tool, arguments = READ_TOOL
            result = client.call("neyvia.native.call", {"toolId": tool, "arguments": arguments})
            ran.append({"call": f"neyvia.native.call({tool})", "ok": result["ok"] and len(result["text"]) > 40, "text": result["text"][:160]})
        else:
            ran.append({"call": "neyvia.native.call", "ok": False, "text": "not callable under approval " + policy})
        if names["primer"] and callable_("neyvia.cl"):
            result = client.call("neyvia.cl", {"lines": CL_READ})
            ran.append({"call": f"neyvia.cl({CL_READ})", "ok": result["ok"], "text": result["text"][:160]})
        row = verdict(kind, names, found, missing, ran)
        row.update(approvalPolicy=policy, listed=sorted(t["name"] for t in tools),
                   preApproved=sorted((spec.get("tools") or {})), server=[spec["command"], *spec.get("args", [])])
        return row
    finally:
        client.close()


def launches_connected_codex(base):
    """thread/start (a new chat), thread/resume (no folder passed, as the chat list does) and a Night Shift attempt, from the
    real CodexAdapter against the finite fake app server; returns the recorded params of each."""
    from .connected_sessions import codex_items as ci
    from .connected_sessions.model import TurnOptions
    from .proofs_a_providers import _CodexWorld, _start
    folders = {kind: base / kind for kind in ("codex-connected-start", "codex-connected-start-ask",
               "codex-connected-resume", "nightshift-worker")}
    for folder in folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    folder = folders["codex-connected-resume"]
    thread = {"id": "chat", "name": "chat", "cwd": str(folder), "updatedAt": int(time.time()) - 7200, "createdAt": 1790000000,
              "model": "scratch-model", "source": "vscode"}
    world = _CodexWorld(base / "codex-world", {"threads": [thread], "turns": {"chat": []}, "config": {}})
    previous_home = os.environ.get("CODEX_HOME")
    os.environ["CODEX_HOME"] = str(world.root / "codex-home")
    control = world.root / ".agent_control"
    control.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(control / "nightshift.sqlite3") as db:
        db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, run_id TEXT, status TEXT, body TEXT, folder TEXT)")
        db.execute("INSERT INTO tasks VALUES(?,?,?,?,?)", ("proof-task", "nightshift-run", "running",
                                                         json.dumps({"permissionMode": "auto"}), str(folders["nightshift-worker"].resolve())))
    try:
        made = world.adapter()
        launches = {}
        for kind, session, options, cwd, run in (
                ("codex-connected-start", None, TurnOptions(permission_mode="auto"), str(folders["codex-connected-start"]), "chat-start"),
                ("codex-connected-start-ask", None, TurnOptions(permission_mode="ask"), str(folders["codex-connected-start-ask"]), "chat-start-ask"),
                ("codex-connected-resume", ci.session_id_for("chat", "proofcodex01"), TurnOptions(permission_mode="auto"), None, "chat-resume"),
                ("nightshift-worker", None, TurnOptions(permission_mode="auto"), str(folders["nightshift-worker"]), "nightshift-run")):
            _, _, finish = _start(made, session, "hello", options=options, cwd=cwd, name=run)
            finish()
            method = "thread/resume" if session else "thread/start"
            params = world.records(method)[-1]["params"]
            policy = params.get("approvalPolicy") or ci.PERMISSION_MODES[options.permission_mode]["approvalPolicy"]
            launches[kind] = {"params": params, "approvalPolicy": policy, "cwd": str(folders[kind])}
        return launches
    finally:
        world.close()
        if previous_home is None:
            os.environ.pop("CODEX_HOME", None)
        else:
            os.environ["CODEX_HOME"] = previous_home


def _check_batch(operation, arguments):
    """Captured launches are independent; preserve every route and verdict within the worker deadline."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = [pool.submit(operation, *args) for args in arguments]
        return [future.result() for future in pending]


def check_connected_codex(base, *, capture=False):
    arguments = []
    for kind, launch in launches_connected_codex(base).items():
        params = launch["params"]
        spec = (params.get("config") or {}).get("mcp_servers.neyvia") or {}
        arguments.append((kind, spec, params.get("developerInstructions") or "", launch["cwd"], launch["approvalPolicy"]))
    return arguments if capture else _check_batch(check_codex, arguments)


def check_neyvia_agent(base, *, capture=False):
    """Neyvia's own agent: `codex exec` / supervised app server (approval "never") with _codex_neyvia_mcp_args."""
    from .neyvia_agent import NeyviaAgentConfig, _codex_neyvia_mcp_args, _codex_tools_note, _role_instructions
    arguments = []
    for kind, role, mutations, mode in (("neyvia-agent-chat", "chat", True, "workspace"),
                                         ("neyvia-agent-reader", "reader", False, "read-only")):
        folder = base / kind
        folder.mkdir(parents=True, exist_ok=True)
        config = NeyviaAgentConfig(root=folder, session_id="proof-" + role, agent_role=role, allow_mutations=mutations,
                                   permission_mode=mode)
        # Same arguments as _run_codex_supervised passes on both of its launch routes.
        args = _codex_neyvia_mcp_args(config.root, read_only=not config.allow_mutations, session_id=config.session_id,
                                      situation_interface=config.situation_interface, permission_mode=config.permission_mode,
                                      cl_task_id="", task_goal_root=config.root, task_text="hello")
        spec = codex_cli_config(args).get("mcp_servers", {}).get("neyvia") or {}
        instructions = _role_instructions(config, codex=True) + _codex_tools_note(config.session_id)
        arguments.append((kind, spec, instructions, str(folder), "never"))
    return arguments if capture else _check_batch(check_codex, arguments)


# ---------------------------------------------------------------- connected Claude Code

CLAUDE_FALSIFIED = {}


class _Backend(BaseHTTPRequestHandler):
    """The three routes the plugin MCP uses, answered by the same handlers the Neyvia service runs after sign-in."""
    root = None
    workspace = None

    def log_message(self, *args):
        pass

    def _send(self, payload, status=200):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        from .claude_code_host import _tools
        if self.path.startswith("/api/ui/claude-code/mod/catalog"):
            return self._send({"ok": True, "data": {"tools": _tools(self.root)}})
        self._send({"ok": False, "error": "Unknown route"}, 404)

    def do_POST(self):
        from .claude_code_host import call_tool
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        auth = {"username": "proof", "sessionId": "proof-claude"}
        if self.path == "/api/auth/local-session":
            return self._send({"ok": True})
        if self.path == "/api/ui/tools/call":
            result = call_tool(self.workspace, self.root, {"session": "proof-claude", "tool": body.get("tool"), "args": body.get("arguments") or {}},
                               auth=auth, owner="proof")
            return self._send({"ok": result.get("ok") is not False, "data": {"result": result.get("result")}})
        if self.path == "/api/ui/claude-code/mod/tool":
            # Use the actual signed launch credential, not an unbound mock
            # account. The production dispatcher still checks the run record.
            from .claude_code_host import TOKEN_HEADER, verify
            run = verify(self.root, self.headers.get(TOKEN_HEADER))
            if not run:
                return self._send({"ok": False, "error": "No active test launch"}, 401)
            auth = {"username": "proof", "sessionId": "modtoken:" + run, "modToken": True}
            return self._send(call_tool(self.workspace, self.root, body, auth=auth, owner="proof"))
        self._send({"ok": False, "error": "Unknown route"}, 404)


def launches_claude(base, url, *, mods, lifetime):
    """Record argv and env of real connected Claude Code turns (print mode) without starting Claude Code."""
    from types import SimpleNamespace
    from .connected_sessions import claude_stream
    from .connected_sessions.claude import ClaudeAdapter
    from .connected_sessions.model import TurnOptions
    from .ui_command_bus import bus_for
    from . import claude_code_mods
    root = base / ("claude-state" if mods else "claude-state-off")
    folder = base / "claude-folder"
    folder.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    bus_for(root).put(claude_code_mods.SETTING, {"enabled": mods})
    fake_cli = base / "claude-not-started.py"
    fake_cli.write_text("raise SystemExit('never started')\n", encoding="utf-8")
    # The adapter revokes its scoped token in start_turn's finally block.
    # Stand in for the CLI's lifetime, not just its launch. Capture one argv
    # at a time, then release all pending launches after the MCP checks.
    finished = threading.Event()
    launches_pool = lifetime.enter_context(ThreadPoolExecutor(max_workers=4))
    lifetime.callback(finished.set)
    recorded = queue.Queue()

    def capture(argv, cwd, env):
        recorded.put({"argv": list(argv), "env": dict(env), "cwd": cwd})
        finished.wait()
        raise OSError("recorded by the chat-tools contract; Claude Code is not started")

    saved = {key: os.environ.get(key) for key in ("NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL")}
    os.environ.update(NEYVIA_UI_STATE_ROOT=str(root), NEYVIA_UI_BACKEND_URL=url)
    original = claude_stream.start_process
    claude_stream.start_process = capture
    launches = {}
    try:
        adapter = ClaudeAdapter(state_root=root, config_dir=base / "claude-config", cli_path=[sys.executable, str(fake_cli)], context_probe=False)
        def launch(mode):
            try:
                adapter.start_turn(None, MULTI_ASK, TurnOptions(permission_mode=mode), cwd=str(folder),
                                   run_id=("claude-" if mods else "off-") + mode, emit=lambda event: None)
            except Exception as exc:
                if not finished.is_set():
                    recorded.put(exc)

        for mode in ("plan", "default", "acceptEdits", "bypassPermissions"):
            launches_pool.submit(launch, mode)
            record = recorded.get(timeout=45)
            if isinstance(record, Exception):
                raise record
            launches[mode] = {**record, "folder": str(folder)}
    finally:
        claude_stream.start_process = original
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return launches


def flag_values(argv, flag):
    return [value for name, value in zip(argv, argv[1:]) if name == flag]


def plugin_servers(env):
    """MCP servers Claude Code loads from CLAUDE_CODE_PLUGIN_DIRS, each as its .mcp.json declares it."""
    servers = []
    for folder in (part for part in str(env.get("CLAUDE_CODE_PLUGIN_DIRS") or "").split(os.pathsep) if part.strip()):
        manifest = Path(folder) / ".mcp.json"
        if not manifest.is_file():
            continue
        for name, spec in (json.loads(manifest.read_text(encoding="utf-8")).get("mcpServers") or {}).items():
            def expand(text):
                text = re.sub(r"\$\{([A-Z_]+):-([^}]*)\}", lambda m: env.get(m.group(1)) or m.group(2), text)
                return text.replace("${CLAUDE_PLUGIN_ROOT}", str(Path(folder).resolve()))
            servers.append({"name": f"plugin:{Path(folder).name}:{name}", "command": expand(spec["command"]),
                            "args": [expand(arg) for arg in spec.get("args") or []], "root": str(Path(folder).resolve())})
    return servers


def check_claude_launch(kind, launch, mutability):
    argv, env = launch["argv"], launch["env"]
    instructions = "\n".join(flag_values(argv, "--append-system-prompt"))
    mode = (flag_values(argv, "--permission-mode") or [""])[-1]
    allowed = {item for value in flag_values(argv, "--allowedTools") for item in re.split(r"[,\s]+", value) if item}
    servers = [row for row in plugin_servers(env) if row["name"] == "plugin:neyvia:neyvia"]
    names = named(instructions)
    if not servers:
        wanted = names["dotted"] + [f"mcp__{s}__{t}" for s, t in names["mcp"]] + names["bare"] + (["neyvia.cl (CL primer)"] if names["primer"] else [])
        row = verdict(kind, names, [], [{"tool": name, "why": "no Neyvia MCP server is attached to this chat"} for name in wanted], [])
        row.update(permissionMode=mode, allowedTools=sorted(allowed), servers=[])
        return row
    spec = servers[0]
    client, server_instructions, tools = start_server(spec, launch["folder"], {**env, "CLAUDE_PLUGIN_ROOT": spec["root"]})
    try:
        names = named(instructions + "\n" + server_instructions)
        found, missing, asks, callable_ = claude_reach(client, tools, mode, allowed, names, mutability)
        ran = []
        tool, arguments = READ_TOOL
        short = sanitize(tool.removeprefix("neyvia."))
        if callable_(short):
            result = client.call(short, arguments)
        elif callable_("tools_call"):
            result = client.call("tools_call", {"tool": tool, "arguments": arguments})
        else:
            result = {"ok": False, "text": f"neither {short} nor tools_call runs without asking (mode {mode or 'default'})"}
        ran.append({"call": tool, "ok": result["ok"] and len(result["text"]) > 40, "text": result["text"][:160]})
        if names["primer"] and callable_("cl"):
            result = client.call("cl", {"lines": CL_READ})
            ran.append({"call": f"cl({CL_READ})", "ok": result["ok"], "text": result["text"][:160]})
        row = verdict(kind, names, found, missing, ran)
        row.update(permissionMode=mode, allowedTools=sorted(allowed), asksFirst=asks, listed=len(tools),
                   server=[spec["command"], *spec["args"]])
        return row
    finally:
        client.close()


def check_connected_claude(base, codex_jobs=None):
    from .proof_ports import proof_port
    from .neyvia_workspace_tools import workspace_for
    from types import SimpleNamespace
    from .connected_sessions.claude_items import session_identity
    state = base / "claude-state"
    state.mkdir(parents=True, exist_ok=True)
    workspace = workspace_for(state, SimpleNamespace(root=state, _provider_env=lambda: {}))
    handler = type("Backend", (_Backend,), {"root": state, "workspace": workspace})
    server = ThreadingHTTPServer(("127.0.0.1", proof_port(48481)), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    # HTTP handlers still open/commit their own connections. This real keeper
    # prevents a checkpoint after every manual revision read in CL help().
    connection = _database_scope(state)
    connection.__enter__()
    lifetime = ExitStack()
    try:
        from .claude_code_host import _tools
        mutability = {row["neyviaName"]: row.get("mutability") for row in _tools(state)}
        # Capture all adapters before launching children: capture changes parent
        # environment/hooks, while checking the captured launches does not.
        launches = launches_claude(base, url, mods=True, lifetime=lifetime)
        off = launches_claude(base, url, mods=False, lifetime=lifetime)["default"]
        # A normal launch is recorded by the broker before reaching the
        # adapter. These fixture turns start at the adapter, so register each
        # synthetic session in the actual disposable run store.
        store = workspace.broker().store
        for mode, launch in launches.items():
            run = launch["env"]["NEYVIA_RUN_ID"]
            record = {"runId": run, "sessionId": session_identity("proof-" + mode),
                      "app": "claude-code", "state": "running", "workspaceRoot": launch["folder"]}
            store.claim(record, run, None, is_free=lambda _: False,
                        register=lambda: None, unregister=lambda: None)
        positive = [(check_codex, args) for args in codex_jobs or []]
        positive += [(check_claude_launch, ("claude-connected-" + mode, launch, mutability))
                     for mode, launch in launches.items()]
        positive += [(check_claude_launch, ("claude-connected-mods-off", off, mutability))]
        # Capture first, then check every independent server (including the
        # negative cases) in one bounded pool. No capture patches overlap RPC.
        plan = launches["plan"]
        ghost = {**plan, "argv": [*plan["argv"], "--append-system-prompt", "Use neyvia.ghost.tool(x=1) for this."]}
        bare_args = [*plan["argv"], "--append-system-prompt", "Use neyvia.manual.load to read the manual."]
        for index, flag in enumerate(bare_args[:-1]):
            if flag == "--allowedTools":
                bare_args[index + 1] = ",".join(name for name in re.split(r"[,\s]+", bare_args[index + 1])
                                                 if not name.startswith("mcp__" + CLAUDE_SERVER))
        bare = {**plan, "argv": bare_args}
        negative = [(check_claude_launch, ("falsify-claude-ghost-tool", ghost, mutability)),
                    (check_claude_launch, ("falsify-claude-no-allow-list", bare, mutability))]
        if codex_jobs is not None:
            negative += [(check_codex, args) for args in _falsification_jobs(base)]
        results = _check_batch(lambda operation, args: operation(*args), positive + negative)
        rows = results[:len(positive)]
        ghosted, unlisted = results[len(positive):len(positive) + 2]
        require(not ghosted["ok"] and any(row["tool"] == "neyvia.ghost.tool" for row in ghosted["unreachable"]),
                "a Claude chat told to use a tool nobody serves passed")
        require(not unlisted["ok"] and any(row["tool"] == "neyvia.manual.load" for row in unlisted["unreachable"]),
                "a Claude chat whose Neyvia reads all ask first passed")
        CLAUDE_FALSIFIED.update(claudeGhostTool=ghosted["unreachable"], claudeNoAllowList=unlisted["unreachable"])
        return (rows, _check_falsification(*results[-2:])) if codex_jobs is not None else rows
    finally:
        lifetime.close()
        server.shutdown()
        server.server_close()
        connection.__exit__(None, None, None)
        handler.workspace.closed.set()


# ---------------------------------------------------------------- falsification and the contract

def _falsification_jobs(base):
    from .neyvia_missions import chat_gateway_config
    jobs = []
    for kind, instructions, policy in (
            ("falsify-ghost-tool", PRIMER_HEAD + "\nUse neyvia.ghost.tool(x=1) for this.", "on-request"),
            ("falsify-no-approvals", PRIMER_HEAD, "never")):
        folder = base / kind
        folder.mkdir(parents=True, exist_ok=True)
        spec = chat_gateway_config(str(folder), "auto", "proof-" + kind)["mcp_servers.neyvia"]
        if kind == "falsify-no-approvals":
            spec = {**spec, "tools": {}}
        jobs.append((kind, spec, instructions, str(folder), policy))
    return jobs


def _check_falsification(ghost, unapproved):
    require(not ghost["ok"] and any(row["tool"] == "neyvia.ghost.tool" for row in ghost["unreachable"]),
            "a primer naming a tool the chat cannot reach passed")
    require(not unapproved["ok"] and any(row["tool"] == "neyvia.cl" for row in unapproved["unreachable"]),
            "a gateway whose neyvia.cl needs a per-call approval passed under approval never")
    return {"ghostTool": ghost["unreachable"], "unapprovedGateway": unapproved["unreachable"]}


def falsified(base):
    """Run both real negative routes, with the same rejection assertions."""
    return _check_falsification(*_check_batch(check_codex, _falsification_jobs(base)))


def _report_slow_threads(finished):
    # The native delayed traceback dumper can walk a transient frame without
    # the GIL and crash this multithreaded worker on Windows. Take a Python
    # snapshot instead. Log only frame locations, never arguments or locals.
    while not finished.wait(45):
        lines = ["Chat tool reachability is still running. Worker stacks:"]
        for ident, frame in sys._current_frames().items():
            lines.append(f"Thread {ident}:")
            while frame is not None:
                lines.append(f"  {frame.f_code.co_filename}:{frame.f_lineno} in {frame.f_code.co_name}")
                frame = frame.f_back
        print("\n".join(lines), file=sys.stderr, flush=True)


def check(base):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    from unittest.mock import patch
    # Launch capture also measures the real CL primer with this tokenizer.
    # Keep the isolated worker offline instead of waiting on a hidden TEMP cache.
    finished = threading.Event()
    diagnostic = threading.Thread(target=_report_slow_threads, args=(finished,), daemon=True)
    diagnostic.start()
    try:
        with patch.dict(os.environ, {"TIKTOKEN_CACHE_DIR": _token_cache(base)}):
            codex_jobs = [*check_neyvia_agent(base, capture=True), *check_connected_codex(base, capture=True)]
            rows, codex_falsified = check_connected_claude(base, codex_jobs)
            failing = [row for row in rows if not row["ok"]]
            if failing:
                # The area receipt bounds long errors. Keep the exact failed
                # routes separately, without argv, environment or tool payloads.
                failures = [{"chat": row["kind"], "unreachable": row["unreachable"],
                             "failedCalls": [call["call"] for call in row["ran"] if not call["ok"]]} for row in failing]
                (base / "unreachable.json").write_text(json.dumps(failures, indent=2), encoding="utf-8")
            require(not failing, "; ".join(
                f"{row['kind']}: " + ", ".join(f"{item['tool']} ({item.get('why')})" for item in row["unreachable"])
                + "".join(f", ran {call['call']} -> {call['text'][:120]}" for call in row["ran"] if not call["ok"]) for row in failing))
            return {"chats": [{key: row[key] for key in ("kind", "ok", "reachable", "ran") if key in row}
                              | {"policy": row.get("approvalPolicy") or row.get("permissionMode")} for row in rows],
                    "falsified": {**codex_falsified, **CLAUDE_FALSIFIED},
                    "dependencyBoundary": "Only MCP children receive installed Python libraries and checksum-verified public tokenizer data; account and temporary directories remain isolated."}
    finally:
        finished.set()
        diagnostic.join()


def report(base):
    """Every chat kind with its verdict, without stopping at the first failure (for people reading the gap list)."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    rows = []
    for part in (check_neyvia_agent, check_connected_codex, check_connected_claude):
        try:
            rows.extend(part(base))
        except Exception as exc:  # noqa: BLE001 - the report names every broken part
            rows.append({"kind": part.__name__, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return rows


if __name__ == "__main__":
    import tempfile
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="chat-tools-"))
    print(json.dumps(report(target), indent=1, default=str))
