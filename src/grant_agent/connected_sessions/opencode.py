"""Native inventory plus supervised OpenCode ACP turns; no extra server port."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .broker import ConnectedError
from .model import Capabilities, ContextUsage, Item, ItemsPage, SessionSummary, TurnOptions, turn_stopped

from .. import proofs_a_sessions as _proofs

LOG = logging.getLogger("neyvia.connected_sessions")
REASON = "Install the native OpenCode CLI to continue or control sessions."
# The picker's provider order: OpenCode's own plans, then the big labs, then the rest by name; aggregators that list
# hundreds of models (OpenRouter) go last so they never bury the others.
_PROVIDER_FIRST = ("opencode-go", "opencode", "openai", "anthropic", "google", "xai", "deepseek", "mistral")
_PROVIDER_LAST = ("openrouter", "togetherai", "fireworks-ai", "groq", "cerebras")


def ordered_models(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OpenCode's model rows ("provider/model", named "Provider name/Model name") grouped by provider in picker order:
    the default model's provider first, then _PROVIDER_FIRST, the others by name, then _PROVIDER_LAST. Each row gets
    ``group`` (the provider's own name) and ``provider``, and its label loses the provider prefix the group now shows.
    OpenCode's order is kept inside a provider."""
    default = next((str(row["id"]).split("/", 1)[0] for row in rows if row.get("default")), "")
    named: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        provider, _, model = str(row["id"]).partition("/")
        label = str(row.get("label") or row["id"])
        group, slash, short = label.partition("/")
        named.append({**row, "provider": provider if model else "", "group": group if slash else None,
                      "label": short if slash and short else label, "_index": index})

    def rank(row: dict[str, Any]) -> tuple[Any, ...]:
        provider = row["provider"]
        later = row.get("available") is False, row["_index"]  # a model Neyvia cannot run stays last in its provider
        if provider and provider == default:
            return (0, 0, "", *later)
        if provider in _PROVIDER_FIRST:
            return (1, _PROVIDER_FIRST.index(provider), "", *later)
        if provider in _PROVIDER_LAST:
            return (3, _PROVIDER_LAST.index(provider), "", *later)
        return (2, 0, str(row["group"] or provider).lower(), *later)

    return [{key: value for key, value in row.items() if key != "_index"} for row in sorted(named, key=rank)]


_MODE_LABELS = {
    "read-only": ("Read only", "Reads and searches in the folder. Changes nothing and runs no commands."),
    "workspace": ("Ask before acting", "Asks before file edits, shell commands and files with keys or passwords."),
    "full-access": ("Full access", "Can run commands without asking, with access to this computer, its files and the network."),
}


class OpenCodeAdapter:
    app = "opencode"
    hands_over = True  # model.may_hand_over

    def __init__(self, root: Path | None = None):
        self._root = root
        self._runs = {}
        self._lock = threading.RLock()
        self._options_cache, self._asked = None, 0

    @staticmethod
    def _database(native_id: str = "") -> Path:
        """The database Neyvia's OpenCode chats use, or the one that holds the chat with this id of OpenCode's own."""
        from ..external_chat_inventory import opencode_database

        return opencode_database(native_id)

    def expire_models(self) -> None:
        self._asked, self._options_cache = self._asked + 1, None  # an answer on its way belongs to the earlier sign-ins

    def available(self) -> tuple[bool, str | None]:
        from .opencode_acp import command
        from ..external_chat_inventory import opencode_databases
        if any(database.is_file() for database in opencode_databases()) or command():
            return True, None
        return False, "OpenCode has no local sessions on this PC."

    def _summary(self, row: dict[str, Any], capabilities=None) -> SessionSummary:
        directory = str(row.get("project") or "")
        cwd = directory if os.path.isabs(directory) else None
        return SessionSummary(
            id=row["id"], app="opencode", title=row.get("title") or "Untitled conversation",
            updated_at=row.get("updatedAt") or None, cwd=cwd,
            project=Path(directory).name if cwd else (directory or None),
            model=row.get("model"),
            host_device_id=row.get("deviceId"), host_device_name=row.get("deviceName"),
            capabilities=capabilities or self.capabilities(),
        )

    def list_sessions(self, *, include_archived: bool = False) -> list[SessionSummary]:
        from ..external_chat_inventory import opencode_chats, opencode_databases
        rows = opencode_chats()
        capabilities = self.capabilities()  # one PATH lookup per listing, not one per chat
        from .opencode_history import activity_times
        times = {}
        for database in reversed(opencode_databases()):  # the first one counts for a chat that is in two, as in the listing
            times.update(activity_times(database))
        result = []
        for row in rows:
            summary = self._summary(row, capabilities)
            clocks = times.get(unquote(row["id"].rsplit(":", 1)[-1]))  # the listing gives no private "_sessionId"
            if clocks and clocks[0]:
                summary.updated_at, summary.last_user_at, summary.last_assistant_at = clocks
            result.append(summary)
        return result

    def live_status(self) -> dict[str, Any]:
        from .broker import make_session_id
        from ..external_chat_inventory import _host
        with self._lock:
            return {make_session_id(self.app, _host()["deviceId"], run.sid):
                    ("waiting_approval" if run.pending else "working", "neyvia") for run in self._runs.values() if run.sid}

    def capabilities(self):
        from .opencode_acp import command
        ready = bool(command())
        result = Capabilities(continue_session=ready, new_session=ready, stop=ready, approvals=ready,
                            images=ready, model_choice=ready, permission_choice=ready,
                            billing="OpenCode configured provider", reason=None if ready else REASON)
        _proofs.check_opencode_capabilities(ready, result)
        return result

    def read(self, session_id: str, *, cursor: str | None = None, before_seq: int | None = None,
             limit: int = 200) -> ItemsPage:
        from ..external_chat_inventory import _opencode_messages, resolve_external_chat

        try:
            row = resolve_external_chat(session_id)
        except (ValueError, FileNotFoundError) as exc:
            raise FileNotFoundError(str(exc)) from exc
        from .opencode_history import read_items
        database = self._database(row["_sessionId"])
        items = read_items(database, row["_sessionId"], session_id)
        if items is None:
            messages = _opencode_messages(database, row["_sessionId"])
            items = [Item(id=f"{session_id}#{number}", seq=number, kind=message["role"], at=message.get("timestamp") or None,
                          data={"text": message["text"], "attachments": []})
                     for number, message in enumerate(messages, 1) if message.get("role") in ("user", "assistant")]
        observed = list(items)
        newest = items[-1].seq if items else 0
        has_earlier = False
        if cursor not in (None, ""):
            try:
                after = int(cursor)
            except ValueError:
                after = 0
            items = [item for item in items if item.seq > after]
        else:
            if before_seq is not None:
                items = [item for item in items if item.seq < before_seq]
            has_earlier = len(items) > limit
            items = items[-limit:]
        from .opencode_history import latest_model, saved_context
        result = ItemsPage(session=self._summary({**row, "id": session_id, "model": latest_model(database, row["_sessionId"])}), items=items,
                         context=saved_context(database, row["_sessionId"]),
                         cursor=str(newest), has_earlier=has_earlier)
        _proofs.check_opencode_page(observed, result, cursor, before_seq, limit, newest)
        return result

    def options(self, session_id: str | None = None) -> dict[str, Any]:
        from .codex_rpc import RpcError
        from .opencode_acp import AcpTurn, chat_environment, command, too_old_message, MODES
        with self._lock:
            if self._options_cache and time.monotonic() - self._options_cache[0] < 300:
                return self._options_cache[1]
            cli = command()
            if not cli:
                return {"models": [], "permissionModes": [], "reason": REASON}
            asked = self._asked
            folder = Path(self._root or Path.cwd()) / ".agent_control" / "opencode-probe"
            folder.mkdir(parents=True, exist_ok=True)
            run = AcpTurn(cli, str(folder.resolve()), TurnOptions(permission_mode="read-only"), "options", lambda event: None,
                          process_environment=chat_environment("read-only", self._root))
            try:
                marker = folder / "session-id.txt"
                run.rpc.ensure_started()  # its answer says how a saved chat is opened again
                saved = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
                if saved:
                    try:
                        setup = run.reopen(saved) or {}
                    except RpcError:
                        LOG.info("OpenCode no longer opens the chat its models were read from; making a new one")
                        saved = ""
                if not saved:
                    setup = run.rpc.request("session/new", {"cwd": str(folder.resolve()), "mcpServers": []})
                    marker.write_text(setup["sessionId"], encoding="utf-8")
                if setup.get("configOptions") is None:
                    result = {"models": [], "permissionModes": [], "reason": too_old_message(run.rpc.server_info),
                              "version": (run.rpc.server_info.get("agentInfo") or {}).get("version")}
                    self._options_cache = (time.monotonic() - 270, result)  # kept for 30 s: every look starts the program
                    return result
                model = next((row for row in setup.get("configOptions") or [] if row.get("id") == "model"), {})
                from .opencode_acp import free_tier, free_tier_message, usable_default
                default_model = usable_default([row.get("value") for row in model.get("options") or []], model.get("currentValue"))
                result = {"models": ordered_models([{"id": row["value"], "label": row.get("name") or row["value"], "default": row["value"] == default_model, "efforts": [],
                                      **({"available": False, "reason": free_tier_message(row["value"])} if free_tier(row["value"]) else {})}
                                     for row in model.get("options") or []]),
                          "permissionModes": [{"id": mode, "label": _MODE_LABELS[mode][0], "description": _MODE_LABELS[mode][1]} for mode in MODES], "skills": [], "plugins": [], "mcpServers": [],
                          "transport": "acp-stdio", "version": (run.rpc.server_info.get("agentInfo") or {}).get("version"),
                          "billing": "OpenCode configured provider", "usage": "context only; execution tokens unknown"}
                if asked == self._asked:
                    self._options_cache = (time.monotonic(), result)
                return result
            finally:
                run.rpc.close()

    def tool_output(self, session_id: str, item_id: str) -> str | None:
        from urllib.parse import unquote
        from .opencode_history import tool_output
        native_id = unquote(session_id.split(":", 3)[-1])
        saved = tool_output(self._database(native_id), native_id, item_id)
        if saved is not None:
            return saved
        with self._lock:
            runs = list(self._runs.values())
        for run in runs:
            if run.sid == native_id:
                item = run.items.get(item_id)
                if item and item.get("kind") == "tool":
                    return str(item["data"].get("output") or "")
        return None

    def can_start_new(self) -> tuple[bool, str | None]:
        from .opencode_acp import command
        return (True, None) if command() else (False, REASON)

    def own_command(self, message: str, options: TurnOptions, cwd: str | None) -> bool:
        """Whether this message is a command OpenCode runs itself: /init, or one the person wrote. It knows one only when
        nothing stands before it, so the broker then sends the words exactly as typed."""
        from ..project_programs import opencode_knows_command
        return opencode_knows_command(dict(os.environ), options.permission_mode, message)

    def start_turn(self, session_id: str | None, message: str, options: TurnOptions, *,
                   cwd: str | None, run_id: str, emit: Any) -> str:
        from .opencode_acp import AcpTurn, chat_environment, chat_folder, command, MODES
        from ..neyvia_workspace_tools import WorkspaceTools
        if options.effort or options.transport not in {None, "print"}:
            raise ConnectedError("invalid_option", "OpenCode ACP exposes no effort or terminal transport option", 400)
        if options.permission_mode not in {None, *MODES}:
            raise ConnectedError("invalid_option", "Unsupported OpenCode permission mode", 400)
        if not cwd and session_id:
            from ..external_chat_inventory import resolve_external_chat
            cwd = resolve_external_chat(session_id).get("project")
        folder = WorkspaceTools.safe_path(cwd or self._root or Path.cwd())
        if not folder.is_dir() or not command():
            raise ConnectedError("unavailable", "OpenCode needs an installed CLI and existing working folder", 409)
        if not options.model:
            # The model the picker shows as selected (OpenCode's own default unless that is a free-tier model, which
            # answers only inside OpenCode); never a different model than the one on screen.
            import dataclasses
            shown = next((row["id"] for row in self.options().get("models") or [] if row.get("default")), None)
            if shown:
                options = dataclasses.replace(options, model=shown)
                emit({"type": "turn.model", "runId": run_id, "model": shown})  # the broker pins it for a capacity retry
        emit({"type": "turn.access", "runId": run_id, "mode": options.permission_mode or "read-only"})
        from ..external_chat_inventory import invalidate_external_chats
        def emit_fresh(event):
            if event.get("type") == "session.updated":
                invalidate_external_chats(self.app)
            emit(event)
        # Neyvia's tool gateway (the one Codex chats get) and this turn's own grant (connected_binding): an OpenCode
        # chat Neyvia starts and controls works with Neyvia's tools under its own permission mode.
        from ..project_programs import OwnRights, ProgramsWaiting, opencode as project_start, opencode_command_allowed, opencode_holds
        native_id = unquote(session_id.split(":", 3)[-1]) if session_id else None
        try:
            process_environment = project_start(self._root, folder, chat_environment(options.permission_mode or "read-only", self._root, folder, native_id),
                                                command(), session_id or "")
            process_environment, agent, first_words = opencode_holds(process_environment, folder, options.permission_mode)
            opencode_command_allowed(process_environment, options.permission_mode, message, agent)
        except ProgramsWaiting as why:
            raise ConnectedError("project_programs", str(why), 409) from None
        except OwnRights as why:
            raise ConnectedError("own_settings", str(why), 409) from None
        servers, grant_path = [], None
        if self._root:
            from ..connected_binding import binding_file
            from ..neyvia_missions import chat_gateway_config
            grant_path = binding_file(self._root, session_id, run_id)
            gateway = chat_gateway_config(str(folder), options.permission_mode, session_id or ("opencode-run:" + run_id),
                                          self._root, grant_path).get("mcp_servers.neyvia")
            if gateway:
                servers = [{"name": "neyvia", "command": gateway["command"], "args": list(gateway["args"]),
                            "env": [{"name": key, "value": str(value)} for key, value in gateway["env"].items()]}]
        run = AcpTurn(command(), str(folder), options, run_id, emit_fresh, mcp_servers=servers, process_environment=process_environment,
                      agent=agent, first_words=first_words)
        if grant_path is not None and servers:
            from ..connected_binding import issue_when_ready
            issue_when_ready(self._root, run_id, grant_path)
        with self._lock:
            self._runs[run_id] = run
        try:
            if turn_stopped():
                raise ConnectedError("cancelled", "Stopped before OpenCode started.", 409)
            return run.run(session_id, message)
        except ConnectedError as error:
            from ..runtimes.base import opencode_data_home
            kept = chat_folder(native_id)
            if error.code != "invalid_option" or f"model={options.model}" not in error.message or kept == opencode_data_home():
                raise
            raise ConnectedError("model_unavailable", f"This OpenCode chat is kept in {kept / 'opencode'}, apart from the sign-ins that "
                                 f"Neyvia's OpenCode uses, and {options.model} is not signed in there. Start a new OpenCode chat to use "
                                 "that model. This chat stays here to read.", 409) from error
        finally:
            run.rpc.close()
            invalidate_external_chats(self.app)
            with self._lock:
                self._runs.pop(run_id, None)

    def interrupt(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if run:
            run.interrupt()

    def answer(self, run_id: str, request_id: str, response: dict[str, Any]) -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if not run:
            raise ConnectedError("stale_request", "OpenCode turn has ended", 409)
        run.answer(request_id, response)

    def close(self):
        with self._lock:
            runs = list(self._runs.values())
        for run in runs:
            run.interrupt()


def create_adapter(root: Path | None = None) -> OpenCodeAdapter:
    return OpenCodeAdapter(root)
