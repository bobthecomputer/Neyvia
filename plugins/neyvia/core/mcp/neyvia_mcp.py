"""Neyvia's tools for Claude Code: a stdio MCP server that calls the local Neyvia service. Standard library only.

Each tool is a ``neyvia.*`` tool of the running Neyvia backend, named with underscores for MCP
(``neyvia.pdf.open`` is ``pdf_open``). Calls go to ``POST /api/ui/claude-code/mod/tool`` on a loopback address, signed in
with the PC's local session, exactly as Neyvia's own UI does; the backend keeps every approval it already asks for.
Nothing here approves anything, and no Claude credential is read or sent.
"""
from __future__ import annotations

import http.cookiejar
import ipaddress
import json
import os
import re
import runpy
import sys
import threading
import time
import urllib.error
import uuid
import urllib.request
from urllib.parse import urlparse

VERSION = "0.2.0"
# A normal plugin must work even when native hook modules are unsupported.
# A launcher that verified native registration can explicitly select native-only.
MOD_OWNS_TOOLS = os.environ.get("NEYVIA_MCP", "") == "0"
DEFAULT_BACKEND = "http://127.0.0.1:47881"
MAX_TEXT = 60_000
_OUTPUT_LOCK = threading.Lock()


def output(message):
    with _OUTPUT_LOCK:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


# Shared reviewed route manifest, bundled with the plugin (stdlib only).
from pathlib import Path

_PARITY = runpy.run_path(str(Path(__file__).with_name("parity.py")))
POLICY = globals().get("_NEYVIA_ROUTE_POLICY") or _PARITY["policy"]()
PORTED = frozenset(name.removeprefix("neyvia.") for name in POLICY["tools"])
INSTRUCTIONS = _PARITY["INTRO"] + _PARITY["HABITS"] + "For plain questions answer directly; no Neyvia call is needed."


# Tools that drive a hidden engine or renderer and return only when it finishes; 90 s would cut them off mid-run.
LONG_CALLS = {"neyvia.video.review": 220, "neyvia.video.judge": 1830, "neyvia.video.transcribe": 1830, "neyvia.video.contracts": 1830,
              "neyvia.video.contact_sheet": 330, "neyvia.perception.observe": 220, "video.digest": 7230,
              "neyvia.meditation.run": 960, "neyvia.meditation.read": 960, "neyvia.gamedev.unity_change": 1260, "neyvia.gamedev.unity_editor": 330, "neyvia.forge.model3d": 2460,
              "neyvia.forge.test": 3660, "neyvia.forge.gate": 3660, "neyvia.forge.fix": 3660, "neyvia.forge.critic": 1260,
              "neyvia.forge.refine": 1860, "neyvia.gameart.pixel_art": 960, "neyvia.gameart.sprites": 960,
              "neyvia.gameart.cutout": 960, "neyvia.gameart.scan": 960, "neyvia.gameart.check": 330,
              "neyvia.gameart.animate": 960, "neyvia.prove": 1830,
              # Answers in seconds; a cold first call (catalog, chat row, provider start) gets room to finish.
              "neyvia.helper.start": 150, "neyvia.helper.stop": 120,
              # The doors (look, make, check...) run any of the tools above, so they wait as long as their slowest one may take.
              "neyvia.look": 240, "neyvia.find": 120, "neyvia.change": 2460, "neyvia.make": 3660, "neyvia.check": 3660,
              "neyvia.run": 1860, "neyvia.agents": 600, "neyvia.plan": 150, "neyvia.show": 150, "neyvia.apps": 1260}


def long_call(tool: str, arguments: dict) -> float:
    """HTTP wait for one call: a CL program that drives a long tool waits as long as that tool does."""
    if tool == "neyvia.cl":
        lines = str(arguments.get("lines") or "")
        named = [seconds for name, seconds in LONG_CALLS.items() if name.removeprefix("neyvia.") in lines]
        if re.search(r"^\s*run\s", lines, re.M):
            named.append(1860)  # a manual procedure may drive any long tool (a fresh Unity import, a LAYA model)
        return max([90] + named)
    if tool == "neyvia.helper.wait":  # the backend waits up to `seconds` (default 240, at most 540) and then answers done=false
        seconds = arguments.get("seconds")
        return min(540, max(0, int(seconds if isinstance(seconds, (int, float)) else 240))) + 60
    if tool == "neyvia.program.run":  # the program has its own limit (default 60, at most 300): never hang up before it answers
        seconds = arguments.get("timeoutSeconds")
        return max(90, min(300, seconds if isinstance(seconds, (int, float)) else 60) + 30)
    wait = arguments.get("waitSeconds")
    if isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0:
        # A tool that first waits (agents.thread, agents.message, team.board) answers after its wait: give it that long
        # plus room, so a 120 s wait is not reported as unanswered at 90 s (19 Nov: team.board waits above ~90 s failed).
        return max(LONG_CALLS.get(tool, 90), min(1800, wait) + 30)
    return LONG_CALLS.get(tool, 90)


# Lists whose newest rows are at the end (transcripts, logs); every other list keeps its first rows.
_TAIL_LISTS = {"items", "events", "messages", "log", "entries", "history", "lines", "steps", "laps", "turns"}


def fit_json(payload, limit: int = MAX_TEXT) -> str:
    """payload as JSON text of at most limit characters that still parses. A reply that would not fit is shortened, not
    cut: long strings lose their middle-to-end, long lists keep their first (or, for transcripts and logs, newest) rows,
    and a top-level "_trimmed" says what was left out and how to read the rest. Clipping the JSON text itself made
    replies unparseable (3 Dec: agents.thread answered 67k characters cut mid-object)."""
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    original = len(text)
    lists: list[str] = []

    def shrink(value, path, keep, chars):
        if isinstance(value, str):
            return value if len(value) <= chars else value[:chars] + f" …[{len(value) - chars} more characters]"
        if isinstance(value, dict):
            return {key: shrink(inner, f"{path}.{key}" if path else str(key), keep, chars) for key, inner in value.items()}
        if isinstance(value, list):
            rows = value
            if len(value) > keep:
                tail = path.rsplit(".", 1)[-1] in _TAIL_LISTS
                rows = value[-keep:] if tail else value[:keep]
                if path not in lists:
                    lists.append(f"{path or 'reply'}: kept the {'last' if tail else 'first'} {keep} of {len(value)}")
            return [shrink(inner, f"{path}[]", keep, chars) for inner in rows]
        return value

    for keep, chars in ((50, 4000), (25, 2000), (12, 1000), (6, 500), (3, 240), (1, 120)):
        lists.clear()
        short = shrink(payload, "", keep, chars)
        note = {"originalCharacters": original, "lists": lists[:20],
                "stringsLongerThan": chars,
                "how": "This reply was too large for one tool answer (about 60,000 characters), so it was shortened. "
                       "Ask for less: the tool's limit, filters, cursor or beforeSeq arguments, or one id at a time."}
        wrapped = {**short, "_trimmed": note} if isinstance(short, dict) else {"value": short, "_trimmed": note}
        text = json.dumps(wrapped, ensure_ascii=False, default=str)
        if len(text) <= limit:
            return text
    # Still too large (a wide object of many keys): hand back the start of it as one string, still valid JSON.
    head = json.dumps(payload, ensure_ascii=False, default=str)[:max(0, limit - 600)]
    return json.dumps({"_trimmed": {"originalCharacters": original, "how": "Too large for one tool answer even shortened; "
                                    "the text field is the start of the reply. Ask for less (limit, filters, cursor)."},
                       "text": head}, ensure_ascii=False)


def unanswered(tool: str, arguments: dict, exc: Exception) -> str:
    """What a failed HTTP call means. A timeout is not "unreachable": Neyvia took the call and may still be running it."""
    reason = getattr(exc, "reason", exc)
    if not (isinstance(reason, TimeoutError) or "timed out" in str(reason)):
        return "Neyvia is not reachable right now: " + str(exc)[:200]
    text = (f"Neyvia took this call but did not answer within {int(long_call(tool, arguments))} s; it may still be "
            "running there, so do not assume it failed.")
    if tool == "neyvia.helper.start" and arguments.get("requestId"):
        rid = arguments["requestId"]
        text += (f" This helper's requestId is {rid}: helper.list(requestId=\"{rid}\") says whether it started, "
                 f"helper.stop(requestId=\"{rid}\") stops it, and sending the same helper.start again returns it instead of "
                 "starting a second one.")
    return text


def mcp_name(tool: str) -> str:
    if tool in {'history.recall', 'history.zoom'}:
        return tool.replace('.', '_')
    return re.sub(r"[^A-Za-z0-9_-]", "_", tool[7:] if tool.startswith("neyvia.") else "native_" + tool)[:64]


def installed_backend() -> str:
    """The address an installed pack was set up for (its adapter.json); empty in the repository."""
    try:
        return str(json.loads((Path(__file__).resolve().parents[1] / "adapter.json").read_text(encoding="utf-8")).get("backend") or "")
    except (OSError, ValueError):
        return ""


class Backend:
    def __init__(self, base: str | None = None):
        # A Neyvia-run turn (NEYVIA_RUN_ID) talks to the Neyvia that started it (NEYVIA_BACKEND). The Claude Code pack's
        # server in ~/.claude.json pins NEYVIA_UI_BACKEND_URL to the live app, so a chat a preview Neyvia started sent its
        # tool calls, published outputs included, to the live app (11 Dec).
        run_backend = os.environ.get("NEYVIA_BACKEND") if os.environ.get("NEYVIA_RUN_ID") else ""
        self.base = (base or run_backend or os.environ.get("NEYVIA_UI_BACKEND_URL") or installed_backend() or DEFAULT_BACKEND).rstrip("/")
        parsed = urlparse(self.base)
        try:
            loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname or "").is_loopback
        except ValueError:
            loopback = False
        self.refusal = None if parsed.scheme == "http" and loopback else (
            "Neyvia's plugin only talks to a Neyvia service on this PC (http://127.0.0.1:<port>)")
        if os.environ.get("NEYVIA_WALLED") and parsed.port in (47880, 47881, 47926):
            # A test run given no address of its own fell back to the app in use and started a real helper there (15 Dec).
            self.refusal = "A check or a build does not talk to the Neyvia in use. Set NEYVIA_UI_BACKEND_URL to your own service."
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.signed_in = False
        self.mod_token = os.environ.get("NEYVIA_MOD_TOKEN", "")

    def _sign_in(self) -> None:
        request = urllib.request.Request(self.base + "/api/auth/local-session", data=b"{}",
                                         headers={"Content-Type": "application/json"})
        self.opener.open(request, timeout=15).close()
        self.signed_in = True

    def request(self, path: str, body: dict | None = None, timeout: float = 90, headers: dict | None = None) -> dict:
        if self.refusal:
            raise ValueError(self.refusal)
        scoped = bool(self.mod_token) and path.startswith("/api/ui/claude-code/mod/")
        if path == "/api/ui/claude-code/mod/tool":
            body = {"cwd": os.getcwd(), **(body or {})}  # a relative path in a call means this session's folder
        for attempt in (0, 1):
            if not self.signed_in and not scoped:
                self._sign_in()
            data = None if body is None else json.dumps(body).encode()
            sent = {"Content-Type": "application/json", **(headers or {})}
            if scoped:
                sent["X-Neyvia-Mod-Token"] = self.mod_token
            request = urllib.request.Request(self.base + path, data=data, headers=sent)
            try:
                with self.opener.open(request, timeout=timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 0 and not scoped:
                    self.signed_in = False
                    continue
                try:
                    return json.load(exc)
                except ValueError:
                    return {"ok": False, "error": f"Neyvia answered HTTP {exc.code}"}
        return {"ok": False, "error": "Neyvia did not accept the local sign-in"}


class Server:
    def __init__(self, backend: Backend):
        self.backend = backend
        self.names: dict[str, str] = {}  # MCP name -> neyvia.* name
        self.catalog: dict[str, dict] = {}

    def core(self):
        # Keep the distributable plugin stdlib-only: grounded schemas come from
        # its authenticated backend catalog, not a second copy of the contracts.
        # The doors stand in front of every other tool (the host's tool_doors.py): the catalog numbers them in order.
        doors = sorted((row for row in self.catalog.values() if row.get("door")), key=lambda row: row["door"])
        rows = [{"name": mcp_name(row["name"]), "description": row["description"], "inputSchema": row["inputSchema"],
                 **({"annotations": {"readOnlyHint": True}} if row.get("mutability") == "read" else {})}
                for row in [*doors, self.catalog["neyvia.cl"]]]
        text = {"type": "string"}
        for name, description, properties, required in [
            ("tools_search", "Find the tool for a job in plain words: the doors that do it with a call ready to send, then exact tools and when to use each.", {"query": text, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ["query"]),
            ("tools_describe", "One exact tool's inputs and a worked example call. name: the neyvia.* name.", {"name": text, "tool": text}, []),
            ("tools_call", "Run an exact tool by name; the same approvals apply.", {"tool": text, "arguments": {"type": "object"}}, ["tool"])]:
            rows.append({"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
                         "annotations": {"readOnlyHint": name != "tools_call"}})
        return rows

    def host_read(self, tool: str, arguments: dict) -> dict:
        """One discovery read answered by the host; its refusal is raised with its own words."""
        answer = self.backend.request("/api/ui/claude-code/mod/tool", {"session": "mcp-" + str(os.getpid()), "tool": tool, "args": arguments}, timeout=30)
        if not answer.get("ok"):
            raise ValueError(str(answer.get("error") or "Neyvia did not answer"))
        return result_value(answer)

    def local_search(self, query: str) -> dict:
        """The loaded names and descriptions that hold every word asked."""
        terms = query.casefold().split()
        rows = [row for row in self.catalog.values() if all(term in (row["name"] + " " + row.get("description", "")).casefold() for term in terms)]
        return {"tools": [{"name": row["name"], "description": str(row.get("description") or "")[:200]} for row in rows[:8]], "next": "tools_describe"}

    def refresh(self, tool: str) -> None:
        """Reload the reviewed routes and the catalog once when a name is not in them (at most every 30 s).

        8 Dec: this server loaded both at its start and kept them, so a Claude Code session that outlived an Apply
        never saw the tools that Apply added (neyvia.texture.make: "Unknown exact tool name") while a fresh bridge
        process called the same tool fine."""
        global POLICY, PORTED
        if tool in self.catalog or time.monotonic() - getattr(self, "refreshed_at", 0.0) < 30:
            return
        self.refreshed_at = time.monotonic()
        if not globals().get("_NEYVIA_ROUTE_POLICY"):
            try:
                POLICY = _PARITY["policy"]()
                PORTED = frozenset(name.removeprefix("neyvia.") for name in POLICY["tools"])
            except (OSError, ValueError):
                pass
        before = self.names, self.catalog
        try:
            self.tools()
        finally:
            if not self.catalog:  # the app was restarting: the tools this session already knew stay
                self.names, self.catalog = before

    def tools(self, *, compact: bool = False) -> list[dict]:
        if MOD_OWNS_TOOLS:
            return []
        try:
            answer = self.backend.request("/api/ui/claude-code/mod/catalog", timeout=30)
            if answer.get("ok") is False:
                raise ValueError(str(answer.get("error") or "Neyvia mod catalog failed"))
        except (OSError, ValueError) as exc:
            self.names = {}
            self.catalog = {}
            self.catalog_error = str(exc)[:500]
            return [{"name": "status", "description": "Neyvia tools are unavailable right now (" + str(exc)[:120] +
                     "). Call this to check again once the Neyvia app runs.", "inputSchema": {"type": "object", "properties": {}}}]
        self.catalog_error = ""
        rows = (answer.get("data") or {}).get("tools") or []
        listed = []
        self.names = {}
        self.catalog = {}
        for row in rows:
            name = str(row.get("neyviaName") or row.get("name") or "")
            short = name.removeprefix("neyvia.")
            if name not in POLICY["tools"]:
                continue
            if name in {"history.recall", "history.zoom", "neyvia.history.recall", "neyvia.history.zoom"}:
                continue  # use the chat-bound alias schemas below
            if name.startswith("neyvia.memory.history."):
                name = name.replace("neyvia.memory.history.", "history.", 1)
                short = name.removeprefix("neyvia.")
            self.names[mcp_name(name)] = name
            self.catalog[name] = {**row, "name": name}
            schema = row.get("inputSchema") if isinstance(row.get("inputSchema"), dict) else {"type": "object", "properties": {}}
            tool = {"name": mcp_name(name), "description": str(row.get("description") or "")[:1000], "inputSchema": _PARITY["tool_schema"](schema)}
            if row.get("mutability") == "read":
                tool["annotations"] = {"readOnlyHint": True}
            listed.append(tool)
        core = self.core()
        core_names = {row["name"] for row in core}
        if compact and os.environ.get("NEYVIA_MCP_COMPACT", "1") != "0":
            # Claude's plan/manual allow-list names these reads directly.
            # Routing them through tools_call would require a broader grant.
            if globals().get("_NEYVIA_ROUTE_POLICY"):
                for row in listed:
                    if row["name"] in {"manual_load", "pane_show"} and row["name"] not in core_names:
                        metadata = self.catalog[self.names[row["name"]]]
                        if metadata.get("mutability") in {"read", "none"}:
                            core.append(row)
            return core  # The same full catalog remains discoverable through search/describe/call.
        return core +[tool for tool in listed if tool["name"] not in core_names]

    def call(self, name: str, arguments: dict) -> dict:
        motion_action = None
        if name == "status":
            listed = self.tools()
            ok = bool(self.names)
            return text_result(f"Neyvia is reachable; {len(listed)} tools are ready (restart the session to list them)." if ok
                               else "Neyvia tools are unavailable: " + getattr(self, "catalog_error", "the tool catalog did not load"), not ok)
        if not self.names:
            self.tools()
            if not self.names:
                return text_result("Neyvia tools are unavailable: " + getattr(self, "catalog_error", "the tool catalog did not load"), True)
        if name == "tools_search":
            try:  # the host ranks (words, meaning, the map of doors and categories), like in native and Codex chats
                limit = max(1, min(int(arguments.get("limit") or 8), 20))
                found = self.host_read("neyvia.tools.search", {"query": str(arguments.get("query") or ""), "limit": limit})
                own = lambda row: str(row.get("name", "")).replace("neyvia.memory.history.", "history.", 1)  # noqa: E731
                missing = next((own(row) for row in found["tools"] if own(row) not in self.catalog), None)
                if missing:
                    self.refresh(missing)
                found = {**found, "tools": [{**row, "name": own(row)} for row in found["tools"] if own(row) in self.catalog]}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                found = self.local_search(str(arguments.get("query") or ""))  # the host did not answer
            return text_result(json.dumps(found, ensure_ascii=False), False)
        if name == "tools_describe":
            tool = str(arguments.get("name") or arguments.get("tool") or "")  # tools_call names it `tool`
            tool = tool if tool in self.catalog or ("neyvia." + tool) not in self.catalog else "neyvia." + tool
            tool = tool if tool in self.catalog else self.names.get(tool, tool)
            self.refresh(tool)
            route = {"callTarget": "tools_call", "callArguments": {"tool": tool}}
            if tool.startswith("history."):  # its chat-bound schema lives here, not in the host's catalog
                return text_result(json.dumps({**self.catalog[tool], **route}, ensure_ascii=False), False)
            try:  # the host adds when to use it and a worked example, and answers a near name with the nearest real ones
                return text_result(json.dumps({**self.host_read("neyvia.tools.describe", {"name": tool}), **route}, ensure_ascii=False), False)
            except (OSError, KeyError, AttributeError):
                if tool in self.catalog:
                    return text_result(json.dumps({**self.catalog[tool], **route}, ensure_ascii=False), False)
                return text_result("Neyvia did not answer; try again.", True)
            except ValueError as exc:
                return text_result(str(exc), True)
        tool = str(arguments.get("tool") or arguments.get("name") or "") if name == "tools_call" else self.names.get(name)
        if tool is None and name in self.catalog:  # the command bridge names tools as neyvia.<name> (call --tool neyvia.helper.start)
            tool = name
        if name == "tools_call":
            given = arguments.get("arguments", arguments.get("args"))
            if isinstance(given, str) and given.strip().startswith("{"):  # an object sent as its JSON text
                try:
                    given = json.loads(given)
                except ValueError:
                    pass
            if given is None:  # inputs beside `tool` instead of inside `arguments`
                given = {key: value for key, value in arguments.items() if key not in {"tool", "name"}}
            arguments = given
            if not isinstance(arguments,dict):
                return text_result("arguments must be an object, for example {\"tool\": \"neyvia.files.stat\", \"arguments\": {\"path\": \"README.md\"}}.",True)
            if tool not in self.catalog:  # the mod name the instructions use (atlas_scout), or the name without neyvia.
                dotted = "neyvia." + tool.replace("_", ".")
                tool = self.names.get(tool) or next((key for key in ("neyvia." + tool, dotted) if key in self.catalog), tool)
            self.refresh(tool)
            if tool not in self.catalog:
                try:  # the host says which real names are nearest
                    self.host_read("neyvia.tools.describe", {"name": tool})
                except (OSError, ValueError, KeyError, AttributeError) as exc:
                    return text_result(str(exc) if isinstance(exc, ValueError) else f"No tool is named '{tool}'; tools_search finds one.", True)
        if tool is None:
            return text_result(f"{name} is not a Neyvia tool this plugin offers.", True)
        if tool == "neyvia.helper.start" and not (arguments or {}).get("requestId"):
            # Named before sending, so a cut-off call can still be checked, stopped or retried without a second helper.
            arguments = {**(arguments or {}), "requestId": "hlp-" + uuid.uuid4().hex}
        try:
            if tool in {"neyvia.autopilot.start", "neyvia.autopilot.resume"}:
                allowed = set(self.catalog)
                scope = arguments.get("scopeTools")
                if scope is None and tool.endswith(".resume"):
                    retained = self.backend.request("/api/ui/autopilot?runId=" + str(arguments.get("runId", "")))
                    scope = retained["data"]["run"]["scopeTools"]
                if any(t not in allowed for t in scope or []):
                    return text_result("Autopilot needs tools outside this plugin's PORTED scope; use the owning Native harness and its grants.", True)
                arguments = {**arguments, "scopeTools": scope or []}
            if tool in {"neyvia.manual.script.run", "neyvia.manual.recover"}:
                arguments = {**arguments, "scopeTools": sorted(self.catalog)}
            if tool in {"neyvia.manual.run", "neyvia.manual.observe"}:
                # A deterministic procedure must not turn an excluded file,
                # shell or provider tool into a hidden second permission path.
                grounding = self.backend.request("/api/ui/tools/call", {"tool": "neyvia.manual.validate", "arguments": {"id": arguments.get("id")}})
                manuals = result_value(grounding).get("manuals", [])
                entries = [entry for manual in manuals for entry in manual["procedures" if tool.endswith("run") else "observers"]
                           if (not arguments.get("chapter") or entry["chapter"] == arguments["chapter"])
                           and entry["procedure" if tool.endswith("run") else "state"] == arguments.get("procedure" if tool.endswith("run") else "state")]
                if len(entries) != 1 or any(target not in self.catalog for target in entries[0]["tools"]):
                    return text_result("This procedure/observer needs tools outside this plugin's PORTED scope; use the owning harness and its grants.", True)
                arguments = {**arguments, "scopeTools": sorted(self.catalog)}
            if tool in {"neyvia.motion.edit", "neyvia.motion.preview", "neyvia.motion.export"}:
                if not {"neyvia.cl", "neyvia.motion.inspect"}.issubset(self.catalog):
                    return text_result("Motion editing needs the checked CL and inspect routes.", True)
                if any(k not in {"project", "lines", "frames", "output"} for k in arguments):
                    return text_result("Unknown motion argument", True)
                motion_action = tool.removeprefix("neyvia.")
                params = ", ".join(k + "=" + json.dumps(v, allow_nan=False) for k, v in arguments.items())
                project = json.dumps(arguments.get("project", ""))
                lines = f"G: motion.inspect(project={project}).frames >= 0\ndo {tool[7:]}({params})\ndone()"
                arguments = {"lines": lines}
                tool = "neyvia.cl"
            if tool == "neyvia.perception.watch_rules":
                # Both mod transports use the observer-bound edit and its fresh readback.
                needed = {"neyvia.cl", "neyvia.perception.watch_read"}
                if not needed.issubset(self.catalog):
                    return text_result("The checked watch edit requires CL and watch_read in this catalog.", True)
                if set(arguments) != {"watch", "rules"}:
                    return text_result("Pass exactly watch and rules for a checked rule replacement.", True)
                watch = json.dumps(arguments["watch"], allow_nan=False)
                rules = json.dumps(arguments["rules"], allow_nan=False)
                arguments = {"lines": f"run perception.set-reflexes(watch={watch}, rules={rules})"}
                tool = "neyvia.cl"
            if tool == "neyvia.cl":
                arguments = {**arguments, "scopeTools": sorted(self.catalog)}
            if tool in {"history.recall", "history.zoom"}:
                tool = "neyvia.memory." + tool
            body = {"tool": tool, "arguments": arguments or {}}
            if tool.startswith("neyvia.memory."):
                body["project"] = os.getcwd()  # memory is scoped to the folder this Claude Code chat works in
            if tool == "neyvia.suggest" and not (arguments or {}).get("project"):
                body["arguments"] = {**(arguments or {}), "project": os.getcwd()}  # the task belongs in this chat's folder
            credential = agent_binding()
            wait = (min(1800, max(0, float((arguments or {}).get("timeoutSeconds", 1800)))) + 30
                    if tool == "neyvia.attention.wait" else long_call(tool, arguments or {}))
            # Neyvia answers inside this wait: the result, or "still running" and the line that fetches it.
            body["answerWithin"] = max(5, wait - 8)
            if credential:
                # A chat Neyvia started and controls (connected_binding): its own grant through the agent ingress,
                # never the outside-session owner route. The ingress enforces the grant, so no mod catalog scope.
                bound = {key: value for key, value in body["arguments"].items() if key != "scopeTools"}
                answer = self.backend.request("/api/ui/tools/call", {"tool": tool, "arguments": bound, "answerWithin": body["answerWithin"],
                                              **({"project": body["project"]} if "project" in body else {})},
                                              timeout=wait,
                                              headers={"X-Neyvia-Agent-Binding": credential})
            else:
                answer = self.backend.request("/api/ui/claude-code/mod/tool", {"session": "mcp-" + str(os.getpid()), **({"run": os.environ["NEYVIA_RUN_ID"]} if os.environ.get("NEYVIA_RUN_ID") else {}), "tool": tool, "args": body["arguments"], "answerWithin": body["answerWithin"], **({"project": body["project"]} if "project" in body else {})},
                                          timeout=wait)
        except (OSError, ValueError) as exc:
            return text_result(unanswered(tool, arguments or {}, exc), True)
        receipt = answer.get("data") if isinstance(answer.get("data"), dict) else {}
        # Owner CL routes return the value directly; older gateway routes wrap
        # it in a tool receipt. Preserve both, including CL failures and text.
        result = result_value(answer)
        visible = answer.get("whatPersonSees") or receipt.get("whatPersonSees") or (result or {}).get("whatPersonSees")
        def observed(text, is_error, value=None):
            output = text_result(text, is_error)
            if visible:
                output["content"].append({"type": "text", "text": visible})
                # Claude Code shows the model structuredContent INSTEAD of the text when both are present, so the
                # tool's own value must be in it too; a screen-state-only object hid every result (18 Nov A/B).
                whole = isinstance(value, dict) and len(json.dumps(value, ensure_ascii=False, default=str)) <= MAX_TEXT
                own = value if whole else {"text": text}
                if not whole and text.startswith("{"):
                    try:
                        own = json.loads(text)  # the shortened reply (fit_json), never the whole oversized value
                    except ValueError:
                        pass
                output["structuredContent"] = {**own, "whatPersonSees": visible, "uiVisibility": answer.get("uiVisibility") or receipt.get("uiVisibility") or (result or {}).get("uiVisibility")}
            return output
        if tool in {"neyvia.cl", "neyvia.cl.describe"} and isinstance((result or {}).get("text"), str):
            if motion_action:
                lines = result["text"].splitlines()
                action_index = next((i for i,line in enumerate(lines) if line.startswith("R " + motion_action + " ok ")), None)
                done_ok = any(line.startswith("R done ok ") for line in lines)
                if action_index is not None and done_ok:
                    payload = next((line[9:] for line in lines[action_index+1:] if line.startswith("E motion ")), None)
                    if payload:
                        value = json.loads(payload)
                        return observed(payload, False, value)
                return observed(result["text"], True)
            return observed(result["text"], result.get("ok") is False)
        status = receipt.get("status") or ("completed" if answer.get("ok") else "failed")
        if status == "approval_required":
            return observed("Waiting for the person to approve this in Neyvia" +
                               (f" (approval {result.get('approvalId')})" if result and result.get("approvalId") else "") +
                               ". Ask them to press Approve there, then call again with the same arguments.", True)
        if not answer.get("ok") or receipt.get("ok") is False:
            message = receipt.get("error") or answer.get("error") or (result or {}).get("error") or "The tool failed"
            detail = {"error": str(message), "result": result} if result else {"error": str(message)}
            return observed(fit_json(detail), True, detail)
        if tool == "neyvia.perception.observe" and (result or {}).get("localImage"):
            return observed(result["cl"], False)
        payload = result if tool == "neyvia.attention.wait" else {key: value for key, value in (result or {}).items() if key != "event"}
        # A clipped JSON string loses the last events and cannot be parsed. Audio
        # observations already carry an immutable handle and time-keyed deltas.
        if tool == "neyvia.perception.observe" and arguments.get("layer") == "audio":
            return observed(json.dumps(payload, ensure_ascii=False, default=str), False, payload)
        return observed(fit_json(payload), False, payload)

    def handle(self, message: dict) -> dict | None:
        method, identity = message.get("method"), message.get("id")
        if identity is None:
            return None  # a notification (initialized, cancelled): nothing to answer
        params = message.get("params") or {}
        try:
            if method == "initialize" and MOD_OWNS_TOOLS:
                result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "neyvia", "version": VERSION}}
            elif method == "initialize" and os.environ.get("NEYVIA_MCP_COMPACT", "1") != "0":
                result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "neyvia", "version": VERSION},
                          "instructions": INSTRUCTIONS}
            elif method == "initialize":
                context = self.backend.request("/api/ui/tools/call", {"tool":"neyvia.cl.describe", "arguments":{"primer":True}})
                instructions = result_value(context).get("text")
                if not isinstance(instructions, str):
                    raise ValueError("The backend does not expose the approved CL primer; use a matching local build")
                result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "neyvia", "version": VERSION},
                          "instructions": instructions}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools(compact=True)}
            elif method == "tools/call":
                done = threading.Event()
                token = (params.get("_meta") or {}).get("progressToken")
                def heartbeat():
                    elapsed = 0
                    while not done.wait(15):
                        elapsed += 15
                        output({"jsonrpc": "2.0", "method": "notifications/progress",
                                "params": {"progressToken": token, "progress": elapsed, "message": "Waiting for Neyvia attention"}})
                if str(params.get("name")) == "attention_wait" and token is not None:
                    threading.Thread(target=heartbeat, name="attention-wait-progress", daemon=True).start()
                try:
                    result = self.call(str(params.get("name") or ""), params.get("arguments") or {})
                finally:
                    done.set()
            else:
                return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": f"Unknown method {method}"}}
        except Exception as exc:  # one bad call must not end the server
            return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32603, "message": str(exc)[:500]}}
        return {"jsonrpc": "2.0", "id": identity, "result": result}


def agent_binding() -> str | None:
    """This turn's credential when Neyvia started this chat and issued one (NEYVIA_AGENT_BINDING_FILE, read per call);
    None before it is issued or after the turn ended, when the outside-session route applies."""
    path = os.environ.get("NEYVIA_AGENT_BINDING_FILE")
    if not path:
        return None
    try:
        with open(path, encoding="ascii") as stream:
            secret = stream.read().strip()
    except (OSError, UnicodeError):
        return None
    return secret or None


def result_value(answer: dict) -> dict:
    if isinstance(answer.get("result"), dict):
        return answer["result"]
    receipt = answer.get("data") if isinstance(answer.get("data"), dict) else {}
    return receipt["result"] if isinstance(receipt.get("result"), dict) else receipt


def text_result(text: str, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def dispatch(server, message: dict) -> dict | None:
    """Answer one message. A tools/call runs on its own thread and answers when done, so one slow call never holds the
    chat's other calls: on 7 Dec four parallel helper starts were answered one 90 s timeout after another."""
    if message.get("method") == "tools/call" and message.get("id") is not None:
        def run():
            reply = server.handle(message)
            if reply is not None:
                output(reply)
        threading.Thread(target=run, name="neyvia-call", daemon=True).start()
        return None
    return server.handle(message)


def main() -> int:
    server = Server(Backend())
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = dispatch(server, message) if isinstance(message, dict) else None
        if reply is not None:
            output(reply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
