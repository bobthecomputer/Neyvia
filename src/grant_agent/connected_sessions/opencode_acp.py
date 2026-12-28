"""OpenCode's supported ACP transport, with owner-only permission decisions."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import unquote

from .. import tool_discovery
from ..failure_words import CUT_ANSWER
from ..shown_text import cut
from ..state_recovery import database_address
from .codex_rpc import AppServerConnection, CodexError, RpcError
from .broker import ConnectedError
from .model import may_hand_over
from .transparency import bounded_text, normalize_item, reasoning_data, whole_file_mark

MODES = ["read-only", "workspace", "full-access"]


# OpenCode's free-tier models answer only inside OpenCode itself; over ACP the provider refuses them
# ("OpenCode's free tier can only be used from within OpenCode"). Neyvia never swaps a model on its own:
# it says which model to pick instead.
_FREE_TIER_SUFFIXES = ("big-pickle", "cat-jam-free")
PREFERRED_FALLBACKS = ("opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.3-flash", "opencode/deepseek-v4.1-flash",
                       "opencode/glm-5.3-flash", "opencode/gpt-5-nano")


def free_tier(model_id) -> bool:
    text = str(model_id or "").lower()
    return "free" in text.rsplit("/", 1)[-1] or text.endswith(_FREE_TIER_SUFFIXES)


def usable_default(model_ids, current) -> str | None:
    """OpenCode's own default unless it is free-tier; then a preferred Zen model it lists, else its first non-free one."""
    ids = [str(row) for row in model_ids if row]
    if current in ids and not free_tier(current):
        return current
    for candidate in PREFERRED_FALLBACKS:
        if candidate in ids:
            return candidate
    return next((row for row in ids if not free_tier(row)), None)


def free_tier_message(model_id, hint=None) -> str:
    which = f" ({model_id})" if model_id else ""
    suggestion = f", for example {hint}" if hint else ""
    return (f"OpenCode's free model{which} answers only inside OpenCode itself, not from Neyvia. "
            f"Pick a model for this chat in the model picker{suggestion}.")


def is_free_tier_refusal(error) -> bool:
    return "free tier can only be used from within opencode" in str(error or "").lower()


def too_old_message(server_info) -> str:
    """For an OpenCode that offers no settings over ACP at all: neither its models nor its modes can be chosen."""
    version = str((server_info.get("agentInfo") or {}).get("version") or "").strip()
    return f"This OpenCode{f' (version {version})' if version else ''} is too old for Neyvia. Update OpenCode, then try again."


# What OpenCode asks permission for by itself. Any other name is a tool of a connected service (MCP) or of a plugin.
_BUILT_IN = frozenset("bash shell edit write apply_patch patch multiedit read glob grep list webfetch websearch codesearch external_directory "
                      "task todowrite todoread skill lsp doom_loop question plan_enter plan_exit".split())
_BUILT_IN_KINDS = frozenset({"execute", "edit", "read", "fetch", "think"})  # OpenCode gives these to its own tools alone
_HELPERS = frozenset({"task", "agent", "subagent"})  # a tool that hands work to a second agent

# When a turn has sent nothing for so long, the chat says so once: a helper's question cannot reach Neyvia, and a model
# or a used-up plan is waited for without a word.
HELPER_QUIET_SECONDS = 180.0
SILENT_SECONDS = 300.0
QUIET_CHECK_SECONDS = 5.0
INPUT_WAIT_SECONDS = 2.0  # a permission can arrive just before the message that says what its tool is given

_STOPS = {"max_tokens": CUT_ANSWER,
          "max_turn_requests": "The agent took as many steps as it may in one turn, and stopped. Send \"continue\" to go on.",
          "refusal": "The model refused to answer this. Say it in another way, or choose another model."}
_RESETS_IN = re.compile(r"(?:(?P<name>[^\n:.]{1,30}?) )?usage limit reached\. It will reset in (?P<time>less than a minute|\d+ (?:day|hour|minute)s?(?: \d+ (?:hour|minute)s?)?)", re.I)
_KEY_REFUSED = re.compile(r"\bauthentication required\b|\bunauthori[sz]ed[.!]?\s*$|\b(?:invalid|incorrect|missing) (?:x-)?api[ _-]?key\b", re.I)


def plain_failure(error: RpcError) -> ConnectedError | None:
    """OpenCode's refused key or used-up plan as the person needs to read it; None for any other failure."""
    text, data = str(error), error.data if isinstance(error.data, dict) else {}
    limit = _RESETS_IN.search(text)
    if limit:
        from .plan_limits import opens_again
        seconds = sum(int(count) * {"day": 86400, "hour": 3600, "minute": 60}[unit.lower()]
                      for count, unit in re.findall(r"(\d+) (day|hour|minute)", limit["time"], re.I)) or 60
        at, when = opens_again(time.time() + seconds)
        name = (limit["name"] or "").strip().lower()
        return ConnectedError("plan_limit", f"OpenCode's {name + ' ' if name and name != 'the' else ''}usage limit is used up. It resets {when}.",
                              409, resetsAt=at)
    if _KEY_REFUSED.search(text):
        provider = str(data.get("providerId") or data.get("providerID") or "")
        whose = f"for {provider} " if re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,40}", provider) else ""
        return ConnectedError("auth_failed", f"The key or login {whose}in OpenCode was not accepted. "
                              "Renew it in Settings, Connections, then send the message again.", 409)
    return None


_COMMAND = (0.0, None)


def command():
    # Every chat read and every sidebar row asks; a PATH scan per call is ~10 ms of disk on Windows.
    global _COMMAND
    if time.monotonic() - _COMMAND[0] < 60:
        return _COMMAND[1]
    _COMMAND = (time.monotonic(), _find_command())
    return _COMMAND[1]


def _find_command():
    found = tool_discovery.which("opencode.exe", "opencode", "opencode.cmd")
    if found and found.lower().endswith(".cmd"):
        native = Path(found).parent / "node_modules/opencode-ai/bin/opencode.exe"
        if native.is_file():
            return str(native)
        launch = tool_discovery.launch_argv(found)
        return launch[0] if launch and len(launch) == 1 else launch
    return found


def environment(mode):
    from ..saved_keys import without
    env = without(os.environ)
    config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    looks = {"read": "allow", "glob": "allow", "grep": "allow", "list": "allow"}
    config.update(autoupdate=False, permission={"*": "deny" if mode == "read-only" else "ask", **looks})
    if mode != "read-only":
        # OpenCode (seen in 1.19.6) tells nobody over ACP when a helper it started asks for permission: the helper waits for
        # ever. So it starts none that can ask. The one that explores stays, with tools that never ask; OpenCode does
        # everything else in the chat itself, where its questions reach the person. Its own question tool is not passed on either.
        closed = {"task": {"*": "deny", "general": "deny", "explore": "ask"}, "question": "deny"}
        config["permission"].update(closed)
        agents = config.get("agent") if isinstance(config.get("agent"), dict) else {}
        explore = agents.get("explore") if isinstance(agents.get("explore"), dict) else {}
        # By name too: the rules for the whole chat come first, and the last one that fits counts.
        never = dict.fromkeys(("*", "bash", "edit", "task", "webfetch", "websearch", "codesearch", "external_directory", "doom_loop",
                               "skill", "lsp", "todowrite", "question"), "deny")
        # The person's own OpenCode settings can name "task" too, and then stand before the "*" above: said again where it is last.
        build = agents.get("build") if isinstance(agents.get("build"), dict) else {}
        own = build.get("permission")
        own = {"*": own} if isinstance(own, str) else {key: value for key, value in own.items() if key not in closed} if isinstance(own, dict) else {}
        config["agent"] = {**agents, "build": {**build, "permission": {**own, **closed}}, "explore": {**explore, "permission": {**never, **looks}}}
    env.update(OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_CONFIG_CONTENT=json.dumps(config))
    return env


def chat_folder(session_id=None):
    """The data folder OpenCode needs for this saved chat, or for a new one: the folder of Neyvia's OpenCode."""
    from ..external_chat_inventory import opencode_database
    from ..runtimes.base import opencode_data_home, opencode_stores
    if session_id:
        database = opencode_database(session_id)
        for folder in opencode_stores():
            if folder / "opencode" / "opencode.db" == database:
                return folder
    return opencode_data_home()


def chat_environment(mode, root, folder=None, session_id=None):
    """A chat's OpenCode: the sign-ins and history Connections uses, and the key Neyvia saved, for this child only. A saved
    chat (OpenCode's own id) goes on in the folder it is in."""
    env = environment(mode)
    if root and folder and mode == "workspace" and Path(root).resolve().is_relative_to(Path(folder).resolve()):
        # This chat's folder is, or holds, the one with Neyvia's approvals, tool servers and settings: OpenCode's edit tools
        # write nothing there. Everything else still asks the person. The last rule that fits a path counts.
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        config["permission"]["edit"] = {"*": "ask", "*.agent_control/*": "deny", "*.neyvia/*": "deny"}
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    env["XDG_DATA_HOME"] = str(chat_folder(session_id))
    if root:
        from ..meditation import _saved_secrets
        key = str(_saved_secrets(root).get("opencode-go") or "").strip()
        if key:
            from ..opencode_go_key import provider_environment
            env = provider_environment({**env, "OPENCODE_API_KEY": key})
    return env


class AcpTurn:
    def __init__(self, cli, cwd, options, run_id, emit, *, mcp_servers=None,
                 command_argv=None, process_environment=None, agent_label="OpenCode", source_app="opencode",
                 configure=None, permission_policy=None, setup_timeout=30.0, agent="", first_words=""):
        self.cwd, self.options, self.run_id, self.emit = cwd, options, run_id, emit
        self.sid, self.seq, self.pending = None, 0, {}
        self.lock = threading.RLock()
        self.shown, self.card_lock = None, threading.RLock()  # the waiting request whose card the chat shows
        self.cancelled = threading.Event()
        self.loading = False
        self.mcp_servers = list(mcp_servers or [])
        self.label, self.source_app = agent_label, source_app
        self.configure, self.permission_policy, self.setup_timeout = configure, permission_policy, setup_timeout
        # The OpenCode agent whose rules are this chat's (project_programs.opencode_holds), and what a new chat says first.
        self.agent, self.first_words = agent, first_words
        self.items, self.stream = {}, None
        self.tool_started = {}
        self.tool_names, self.tool_inputs = {}, {}  # by call: its tool's own name, and what the tool is given once that is known
        self.working = {}  # the calls that run now: whether each one is a helper
        self.news = time.monotonic()
        self.told = threading.Condition()
        self.rpc = AppServerConnection(lambda: list(command_argv) if command_argv is not None else [*( [cli] if isinstance(cli, str) else cli), "acp", "--cwd", cwd],
            on_notification=self.update, on_server_request=self.request,
            initialize_params={"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
                               "clientInfo": {"name": "neyvia", "version": "1"}},
            initialized_notification=False, jsonrpc=True,
            environment=environment(options.permission_mode or "read-only") if process_environment is None else dict(process_environment),
            agent=agent_label, initialize_timeout=setup_timeout)

    def item(self, kind, data, identity=None):
        key = self.run_id + ":" + identity if identity else None
        old = self.items.get(key)
        if old:
            item = {**old, "data": {**old["data"], **data}}
        else:
            self.seq += 1
            item = {"id": key or f"{self.run_id}:{self.seq}", "seq": self.seq, "kind": kind, "data": data}
        normalize_item(self.source_app, kind, item["data"])
        self.items[item["id"]] = item
        self.emit({"type": "item.updated" if old else "item.added", "sessionId": self.sid, "item": item})
        return item["id"]

    def update(self, generation, method, params):
        if method != "session/update" or self.loading:
            return
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        self.news = time.monotonic()
        if kind in {"agent_message_chunk", "agent_thought_chunk"}:
            content = update.get("content") or {}
            if content.get("type") == "text":
                item_kind = "assistant" if kind == "agent_message_chunk" else "reasoning"
                text = content.get("text", "")
                if self.stream and self.stream[0] == item_kind:
                    identity = self.stream[1]
                    data = self.items[identity]["data"]
                    field = "text" if item_kind == "assistant" else "summary"
                    data[field], data["truncated"] = bounded_text(data.get(field, "") + text)
                    if item_kind == "assistant":
                        self.emit({"type": "item.delta", "sessionId": self.sid, "itemId": identity, "textDelta": text})
                    else:
                        data.update(hidden=False, exposure="thinking", notice=None)
                        self.emit({"type": "item.updated", "sessionId": self.sid, "item": self.items[identity]})
                else:
                    data = {"text": text, "attachments": []} if item_kind == "assistant" else reasoning_data(self.source_app, text, source="acp")
                    self.stream = (item_kind, self.item(item_kind, data))
        elif kind in {"tool_call", "tool_call_update"}:
            self.stream = None
            status = {"completed": "ok", "failed": "error"}.get(update.get("status"), "running")
            tool_id = update.get("toolCallId")
            self.tool_started.setdefault(tool_id, time.monotonic())
            self._note_tool(str(tool_id), update, status)
            data = {}
            if "kind" in update:
                data["category"] = {"execute": "command", "edit": "edit", "read": "read", "search": "search", "fetch": "web"}.get(update.get("kind"), "other")
            if "locations" in update:
                data["files"] = [row["path"] for row in update.get("locations") or [] if row.get("path")]
            if "status" in update:
                data["status"] = status
            if "title" in update:
                data.update(name=update["title"], title=update["title"])
            if "rawInput" in update:
                raw = update["rawInput"]
                data["args"], data["inputTruncated"] = bounded_text(raw)
                data["input"] = data["args"]
                if isinstance(raw, dict) and isinstance(raw.get("command"), str):
                    data["command"], data["inputTruncated"] = bounded_text(raw["command"])
                    data.update(input=data["command"], category="command")
            if "content" in update:
                texts = [str((row.get("content") or {}).get("text") or "") for row in update["content"] if row.get("type") == "content"]
                data["output"], data["outputTruncated"] = bounded_text("\n".join(texts) if texts else update["content"])
            if "rawOutput" in update:
                raw_output = update["rawOutput"]
                data["result"], data["resultTruncated"] = bounded_text(raw_output)
                if isinstance(raw_output, dict):
                    metadata = raw_output.get("metadata") or raw_output
                    exit_code = metadata.get("exit", metadata.get("exitCode"))
                    if isinstance(exit_code, int):
                        data["exitCode"] = exit_code
            if status in {"ok", "error"}:
                data.update(durationMs=round((time.monotonic() - self.tool_started[tool_id]) * 1000), durationSource="transport-observed")
            self.item("tool", data, tool_id)
            if status in {"ok", "error"}:
                self.saved_context()
            for content in update.get("content") or []:
                if content.get("type") == "diff":
                    import difflib
                    patch = "".join(difflib.unified_diff(str(content.get("oldText") or "").splitlines(True),
                        str(content.get("newText") or "").splitlines(True), fromfile=content.get("path") or "before", tofile=content.get("path") or "after"))
                    bounded, truncated = bounded_text(patch)
                    # The protocol leaves oldText out for a file that was not there before.
                    created = {"kind": "add"} if content.get("oldText") is None else {}
                    whole = {"wholeFiles": {content.get("path"): whole_file_mark(str(content.get("newText") or ""))}} if created else {}
                    self.item("diff", {"files": [{"path": content.get("path"), **created}], "patch": bounded,
                                       "truncated": truncated, "source": "acp", **whole}, str(tool_id) + ":diff:" + str(content.get("path")))
        elif kind == "usage_update":
            self.emit({"type": "context.updated", "sessionId": self.sid,
                       "context": {"used_tokens": update.get("used"), "window_tokens": update.get("size"), "source": self.label + " ACP context"}})

    def _note_tool(self, tool_id, update, status):
        """Which tool a call is and what it is given: a later question about the call may hold neither."""
        name = self.tool_names.setdefault(tool_id, str(update.get("title") or ""))
        given = update.get("rawInput")
        with self.told:
            # A call that has not started yet says {} until the model has written all of it.
            if isinstance(given, dict) and (given or update.get("status") not in {None, "pending"}):
                self.tool_inputs[tool_id] = given
                self.told.notify_all()
        if status == "running":
            self.working[tool_id] = (self.working.get(tool_id) or name.lower() in _HELPERS or update.get("kind") == "think"
                                     or isinstance(given, dict) and "subagent_type" in given)
        else:
            self.working.pop(tool_id, None)

    def _helper_news(self):
        """How long ago a helper OpenCode started last wrote anything; None when that is not known."""
        if self.configure is not None or not self.sid:
            return None
        import sqlite3
        from contextlib import closing
        from .opencode import OpenCodeAdapter
        try:
            with closing(sqlite3.connect(database_address(OpenCodeAdapter._database(self.sid).resolve()), uri=True, timeout=0.5)) as conn:
                row = conn.execute("""WITH RECURSIVE helper(id) AS (SELECT id FROM session WHERE parent_id=?
                    UNION SELECT s.id FROM session s JOIN helper h ON s.parent_id=h.id)
                    SELECT MAX(p.time_updated) FROM part p JOIN helper h ON p.session_id=h.id""", (self.sid,)).fetchone()
        except (sqlite3.Error, OSError):
            return None
        return max(0.0, time.time() - row[0] / 1000) if row and isinstance(row[0], (int, float)) else None

    def _watch_quiet(self, done):
        """Say it in the chat when nothing has come for minutes, once for each silence. A command that runs long is not
        one: the chat shows the command."""
        said, count = None, 0
        while not done.wait(QUIET_CHECK_SECONDS):
            if self.cancelled.is_set():
                return
            if self.pending:
                self.news = time.monotonic()  # it waits for the person, who sees the card
                continue
            since, working = self.news, list(self.working.values())
            quiet = time.monotonic() - since
            helper = any(working)
            if since == said or quiet < (HELPER_QUIET_SECONDS if helper else SILENT_SECONDS) or working and not helper:
                continue
            if helper:
                heard = self._helper_news()
                if heard is not None and heard < HELPER_QUIET_SECONDS:
                    continue
                quiet = min(quiet, heard or quiet)
                text = (f"A helper that {self.label} started has reported nothing for {max(1, round(quiet / 60))} minutes. It may still work, or it "
                        f"may wait for a permission that {self.label} does not pass on to Neyvia. You can wait, or press Stop "
                        "and ask for the same work without helpers.")
            else:
                text = (f"{self.label} has sent nothing for {max(1, round(quiet / 60))} minutes. The model may be slow, or your plan's limit may be "
                        "used up. You can wait, or press Stop and choose another model.")
            said, count = since, count + 1
            self.item("notice", {"text": text, "level": "warning"}, f"quiet-{count}")

    def _cut_answer(self):
        """Whether OpenCode's last step ended at the model's length limit. Over ACP that turn looks finished."""
        import sqlite3
        from contextlib import closing
        from .opencode import OpenCodeAdapter
        try:
            with closing(sqlite3.connect(database_address(OpenCodeAdapter._database(self.sid).resolve()), uri=True, timeout=0.5)) as conn:
                row = conn.execute("""SELECT json_extract(data,'$.reason') FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish'
                    AND time_created>=? ORDER BY time_created DESC, id DESC LIMIT 1""", (self.sid, self.began * 1000)).fetchone()
        except (sqlite3.Error, OSError):
            return False
        return bool(row and row[0] == "length")

    def _watch(self, done):
        """OpenCode does not report compaction or context over ACP; its database does (session.time_compacting and
        each step's tokens). Watch it every 1.5 s during the turn so the ring moves and compaction shows as it runs."""
        import sqlite3
        from contextlib import closing
        from .opencode import OpenCodeAdapter
        database = OpenCodeAdapter._database(self.sid)
        last_used, card, count = None, None, 0
        while not done.wait(1.5):
            try:
                with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=0.5)) as conn:
                    row = conn.execute("SELECT time_compacting FROM session WHERE id=?", (self.sid,)).fetchone()
                compacting = bool(row and row[0])
            except (sqlite3.Error, OSError):
                continue
            from .opencode_history import saved_context
            context = saved_context(database, self.sid)
            used = context.used_tokens
            if compacting and card is None:
                count += 1
                card = self.item("compaction", {"state": "started", "beforeTokens": used, "afterTokens": None,
                                                "windowTokens": context.window_tokens, "since": time.time()}, f"compaction-{count}")
            elif card is not None and not compacting and self.items[card]["data"]["state"] == "started":
                self.item("compaction", {"state": "completed"}, f"compaction-{count}")
            elif card is not None and used and used != last_used and self.items[card]["data"]["state"] == "completed":
                self.item("compaction", {"afterTokens": used}, f"compaction-{count}")
                card = None
            if used and used != last_used and not compacting:
                last_used = used
                self.emit({"type": "context.updated", "sessionId": self.sid, "context": __import__("dataclasses").asdict(context)})

    def saved_context(self, force=False):
        """OpenCode saves each step's tokens; send them as the chat's context (the ring) during and after a turn."""
        if self.configure is not None or not self.sid or (not force and time.monotonic() - getattr(self, "_context_at", 0) < 3):
            return
        self._context_at = time.monotonic()
        from dataclasses import asdict
        from .opencode import OpenCodeAdapter
        from .opencode_history import saved_context
        context = saved_context(OpenCodeAdapter._database(self.sid), self.sid)
        if context.used_tokens:
            self.emit({"type": "context.updated", "sessionId": self.sid, "context": asdict(context)})

    def forbidden(self, call):
        from ..neyvia_workspace_tools import WorkspaceTools
        for location in call.get("locations") or []:
            if location.get("path"):
                try:
                    path = Path(location["path"])
                    WorkspaceTools.safe_path(path if path.is_absolute() else Path(self.cwd) / path)
                except ValueError:
                    return True
        raw = call.get("rawInput") or {}
        for field in ("filePath", "path", "directory"):
            if isinstance(raw.get(field), str):
                try:
                    path = Path(raw[field])
                    WorkspaceTools.safe_path(path if path.is_absolute() else Path(self.cwd) / path)
                except ValueError:
                    return True
        text = json.dumps(raw).replace("\\\\", "/").casefold()
        live = (Path.home() / "Projects/Neyvia").as_posix().casefold()
        return f"{live}/" in text or f'"{live}"' in text

    def request(self, generation, identity, method, params):
        if method != "session/request_permission":
            self.rpc.reject(generation, identity, "Unsupported ACP client operation")
            return
        call = params.get("toolCall") or {}
        if (self.permission_policy is None and str(call.get("toolCallId")) in self.tool_names and not self.cancelled.is_set()
                and self._outside_tool(call) and self._given(call) is None):
            # The model's call and OpenCode's question about it take two ways here. The reader goes on reading meanwhile.
            threading.Thread(target=self._ask_when_told, args=(generation, identity, params), name="acp-permission-input", daemon=True).start()
            return
        self._ask(generation, identity, params)

    def _ask_when_told(self, generation, identity, params):
        call = params.get("toolCall") or {}
        with self.told:
            self.told.wait_for(lambda: self._given(call) is not None or self.cancelled.is_set(), INPUT_WAIT_SECONDS)
        if not self.rpc.alive:
            return  # the turn ended meanwhile: no card for a question that nobody waits on
        try:
            self._ask(generation, identity, params)
        except (ConnectedError, CodexError, OSError):
            pass  # its process is gone: nobody waits for this answer any more

    def _outside_tool(self, call):
        """The name of a connected service's or a plugin's tool that this permission is for, "" for OpenCode's own."""
        asked, own = str(call.get("title") or ""), self.tool_names.get(str(call.get("toolCallId")))
        if asked in _BUILT_IN or call.get("kind") in _BUILT_IN_KINDS or call.get("rawInput") and (own is None or own in _BUILT_IN):
            return ""  # its card says what it is about: a command, a file, an address
        return asked

    def _given(self, call):
        """What the tool of this permission is given; None when nothing said so. OpenCode asks for a connected service's
        tool with {}, which says nothing: the call itself, sent apart from it, has the input."""
        given = call.get("rawInput")
        if isinstance(given, dict) and given:
            return given
        tool_id = str(call.get("toolCallId"))
        same = call.get("title") in (None, self.tool_names.get(tool_id))  # one program tool can ask for another tool's sake
        return self.tool_inputs.get(tool_id) if same else None

    def _tool_name(self, name):
        """The tool with its service, the way Claude Code writes it, so that the rules for one read the other too."""
        server = next((row["name"] for row in self.mcp_servers if name.startswith(row["name"] + "_")), None) or name.partition("_")[0]
        tool = re.sub(r"_+", "_", name[len(server):]).strip("_")
        if not tool:  # a plugin's tool, which has no service in front
            server, tool = self.source_app, name
        while server == "neyvia" and tool.startswith("neyvia_"):
            tool = tool[len("neyvia_"):]
        if re.search(r"_{3}|__$", name):  # signs OpenCode could not write: many tools can share this name, so none is learned by it
            tool += "\u2026"
        return f"mcp__{server}__{tool}"

    def _ask(self, generation, identity, params):
        call = params.get("toolCall") or {}
        cached = self.items.get(self.run_id + ":" + str(call.get("toolCallId")), {}).get("data", {})
        if "rawInput" not in call and cached.get("input"):
            try:
                call = {**call, "rawInput": json.loads(cached["input"])}
            except ValueError:
                pass
        call = {"title": cached.get("title"), **call}
        outside = self._outside_tool(call) if self.permission_policy is None else ""
        given = self._given(call)
        if given and not call.get("rawInput") and self.permission_policy is None and call.get("title") != "todowrite":  # a list of steps is no action to judge
            call["rawInput"] = given
        choices = {row["kind"]: row["optionId"] for row in params.get("options") or []}
        if self.permission_policy is not None:
            decision = None
            if not self.cancelled.is_set() and not self.forbidden(call):
                decision = self.permission_policy(call, choices, params)
            outcome = ({"outcome": "selected", "optionId": choices[decision]}
                       if decision in {"allow_once", "reject_once"} and decision in choices else {"outcome": "cancelled"})
            self.rpc.respond(generation, identity, {"outcome": outcome})
            return
        if self.cancelled.is_set() or self.options.permission_mode in {None, "read-only"} or self.forbidden(call):
            self.rpc.respond(generation, identity, {"outcome": {"outcome": "cancelled"}})
            return
        # Never the program's own number: each turn starts a new program that counts from 0 again, and an answer is kept
        # under this id for the chat. The next turn's question counted as answered, and its card never came up.
        key = uuid.uuid4().hex
        pending = {"requestId": key, "title": call.get("title") or "OpenCode permission", "detail": cut(json.dumps(call.get("rawInput") or {}, ensure_ascii=False), 8000),
                   "cwd": self.cwd, "choices": [decision for decision, kind in (("approve", "allow_once"), ("deny", "reject_once")) if kind in choices]}
        if outside:
            named = re.search(r"[A-Za-z]{2}", outside)  # OpenCode writes a name in another script as underscores
            if named:
                pending.update(tool=self._tool_name(outside), title=f"Use {outside}?")
            if given is None or not named:
                pending["inputUnknown"] = True  # owner_trust: asked each time, and nothing is learned from the answer
        elif not call.get("title") and given is None:
            pending["inputUnknown"] = True
        if outside and given and pending["detail"] != json.dumps(given, ensure_ascii=False):
            from ..owner_trust import STILL_ASKS, asks_beyond_card
            if asks := asks_beyond_card(pending, given, self.cwd):
                pending.update(stillAsks=asks, detail=f"Too long to show in full. Neyvia asks because of this: {STILL_ASKS[asks]}.\n{pending['detail']}")
        if pending.get("tool"):
            from ..native_access import full_access_note
            pending["detail"] = full_access_note(pending["tool"], given, self.options.permission_mode) + pending["detail"]
        if given is None and pending.get("inputUnknown"):
            pending["detail"] = f"{self.label} does not say what this tool is given, so Neyvia cannot show it."
        self.item("approval", pending)
        with self.lock:
            self.pending[key] = (generation, identity, choices, pending)
        self.show_oldest_request(key)

    def show_oldest_request(self, new=None):
        """One card at a time: a request that arrives while another waits comes after it, and an answer brings up the
        next one. Before this the newest card replaced the others, and those were never shown again. ``new``: the one
        that just came; behind another card it is still told to the broker, which may answer it."""
        with self.card_lock:
            with self.lock:
                card = next((entry[3] for entry in self.pending.values()), None)
                behind = self.pending.get(new) if card is not None and card["requestId"] != new else None
            if card is None or self.cancelled.is_set():
                self.shown = None
                self.emit({"type": "run.state", "sessionId": self.sid, "runId": self.run_id, "state": "running"})
            elif card["requestId"] != self.shown:
                self.shown = card["requestId"]
                self.emit({"type": "run.state", "sessionId": self.sid, "runId": self.run_id, "state": "waiting_approval", "pendingRequest": card})
            if behind is not None and not self.cancelled.is_set():
                self.emit({"type": "request.behind", "sessionId": self.sid, "runId": self.run_id, "pendingRequest": behind[3]})

    def answer(self, key, response):
        with self.lock:
            entry = self.pending.get(key)
            if not entry:
                raise ConnectedError("stale_request", "That OpenCode permission is no longer pending", 409)
            generation, identity, choices, _ = entry
            kind = {"approve": "allow_once", "deny": "reject_once"}.get(response.get("decision"))
            if kind and kind not in choices:
                raise ConnectedError("invalid_response", "That OpenCode decision is unavailable", 400)
            result = {"outcome": "selected", "optionId": choices[kind]} if kind else {"outcome": "cancelled"}
            self.rpc.respond(generation, identity, {"outcome": result})
            self.pending.pop(key)
            self.news = time.monotonic()
        self.show_oldest_request()

    def interrupt(self):
        if self.cancelled.is_set():  # asked again: no more waiting for the program to end the turn itself
            self.rpc.kill()
            return
        self.cancelled.set()
        timer = threading.Timer(5, self.rpc.kill)
        timer.daemon = True
        timer.start()
        with self.lock:
            keys = list(self.pending)
        for key in keys:
            try:
                self.answer(key, {"decision": "cancel"})
            except (ConnectedError, CodexError):
                pass  # just answered by the person, or its process is gone: the turn is stopped either way
        self._cancel()
        for later in (0.5, 1.5):  # the first can reach the program just before the message it is to cancel
            again = threading.Timer(later, self._cancel)
            again.daemon = True
            again.start()

    def _cancel(self):
        if self.sid and self.rpc.alive:
            try:
                self.rpc.notify("session/cancel", {"sessionId": self.sid})
            except (ConnectedError, CodexError, OSError):
                pass  # its process is gone: the turn is stopped either way

    def reopen(self, session_id):
        """Open a saved chat the way this agent offers it; what it replays of the old chat is not shown again."""
        capabilities = self.rpc.server_info.get("agentCapabilities") or {}
        method = "session/resume" if "resume" in (capabilities.get("sessionCapabilities") or {}) else "session/load"
        self.loading = True
        try:
            params = {"sessionId": session_id, "cwd": self.cwd, "mcpServers": self.mcp_servers}
            try:
                return self.rpc.request(method, params, timeout=self.setup_timeout)
            except RpcError:
                # Antigravity says of a session it no longer has only "retry, or load it with session/load".
                if self.configure is None or method == "session/load" or capabilities.get("loadSession") is not True:
                    raise
                return self.rpc.request("session/load", params, timeout=self.setup_timeout)
        finally:
            self.loading = False

    def run(self, session_id, message):
        if self.configure is None and free_tier(self.options.model):
            # Chosen explicitly, still refused by the provider over ACP: say so before any process starts.
            raise ConnectedError("model_unavailable", free_tier_message(self.options.model, PREFERRED_FALLBACKS[0]), 409)
        self.rpc.ensure_started()
        from .claude_stream import process_event
        self.emit(process_event(self.rpc.pid))
        if self.cancelled.is_set():
            raise ConnectedError("cancelled", self.label + " turn cancelled before submission", 409)
        if session_id:
            self.sid = unquote(session_id.split(":", 3)[-1])
            setup = self.reopen(self.sid)
        else:
            setup = self.rpc.request("session/new", {"cwd": self.cwd, "mcpServers": self.mcp_servers}, timeout=self.setup_timeout)
            self.sid = setup["sessionId"]
        self.emit({"type": "session.updated", "sessionId": self.sid})
        if self.configure is not None:
            self.configure(self, setup)
        else:
            self._configure_opencode(setup)
            if self.first_words and not session_id:
                self.item("notice", {"text": self.first_words, "level": "info"}, "own-settings")
        prompt = [{"type": "text", "text": message}] if message else []
        prompt += [{"type": "image", "data": image["data"], "mimeType": image["mime"]} for image in self.options.images]
        if self.cancelled.is_set() or not may_hand_over():
            raise ConnectedError("cancelled", f"{self.label} turn cancelled before submission", 409)
        watching = threading.Event()
        self.began, self.news = time.time(), time.monotonic()
        threading.Thread(target=self._watch_quiet, args=(watching,), name="acp-quiet-watch", daemon=True).start()
        if self.configure is None:
            threading.Thread(target=self._watch, args=(watching,), name="opencode-context-watch", daemon=True).start()
        try:
            result = self.rpc.request("session/prompt", {"sessionId": self.sid, "prompt": prompt}, timeout=None)
        except RpcError as exc:
            if self.configure is None and is_free_tier_refusal(exc):
                raise ConnectedError("model_unavailable", free_tier_message(self.options.model, PREFERRED_FALLBACKS[0]), 409) from exc
            if self.configure is None and (known := plain_failure(exc)):
                raise known from exc
            raise
        finally:
            watching.set()
        if result.get("stopReason") != "end_turn":
            raise ConnectedError("opencode_stopped" if self.configure is None else "harness_stopped",
                                 _STOPS.get(result.get("stopReason")) or self.label + " stopped: " + str(result.get("stopReason")), 409)
        if self.configure is None and self._cut_answer():
            self.item("notice", {"text": CUT_ANSWER, "level": "warning"}, "answer-cut")
        self.saved_context(force=True)
        if not any(item["kind"] == "reasoning" for item in self.items.values()):
            self.item("reasoning", reasoning_data(self.source_app, None, source="acp"), "reasoning-unreported")
        return self.sid

    def _configure_opencode(self, setup):
        if (setup or {}).get("configOptions") is None:
            raise ConnectedError("update_required", too_old_message(self.rpc.server_info), 409)
        configs = {row["id"]: row for row in setup.get("configOptions") or []}
        reading = self.options.permission_mode in {None, "read-only"}
        requested = {"mode": self.agent or ("plan" if reading else "build")}
        if self.options.model:
            requested["model"] = self.options.model
        else:
            model_config = configs.get("model") or {}
            current = model_config.get("currentValue")
            if free_tier(current):
                hint = usable_default([row.get("value") for row in model_config.get("options") or []], current)
                raise ConnectedError("model_unavailable", free_tier_message(current, hint), 409)
        for key, value in requested.items():
            config = configs.get(key) or {}
            if value not in {row.get("value") for row in config.get("options") or []}:
                if key == "mode" and value.startswith("neyvia-"):
                    raise ConnectedError("own_settings", "Your own OpenCode settings give its agents permissions of their own, and this version "
                                         f"of OpenCode does not take Neyvia's instead, so {'Read only' if reading else 'Ask before acting'} would "
                                         "not hold. Update OpenCode in Settings, Connections, or choose Full access.", 409)
                raise ConnectedError("invalid_option", f"OpenCode does not expose {key}={value}", 400)
            self.rpc.request("session/set_config_option", {"sessionId": self.sid, "configId": key, "value": value})
