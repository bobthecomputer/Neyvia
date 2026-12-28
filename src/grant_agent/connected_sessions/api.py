"""HTTP and command surface of the connected-sessions broker.

``handle_connected_command`` is what ``FluxioWebBackend.dispatch`` delegates to. The HTTP
helpers write the JSON responses, the live event stream (SSE) and the media route for
``web_backend``'s request handler, so ``web_backend`` only carries small hooks. Imports of the
broker and ``web_backend`` are lazy: ``desktop_bridge`` imports this module for the command
names alone.
"""
from __future__ import annotations

import json
import logging
import os
import select
import socket
import ssl
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs
from .. import proofs_a_sessions as _proofs

log = logging.getLogger("neyvia.connected_sessions")
from contextvars import ContextVar

# Set only after HTTP session authentication; payload attribution is not authority.
_owner_control = ContextVar("connected_owner_control", default=False)

from ..neyvia_conductor import COMMANDS as CONDUCTOR_COMMANDS, MUTATIONS as CONDUCTOR_MUTATIONS
from ..task_feedback import COMMANDS as FEEDBACK_COMMANDS
from ..prompt_amplifier import COMMANDS as PROMPT_COMMANDS
from ..second_look.commands import COMMANDS as SECOND_LOOK_COMMANDS
from ..trajectory_judge import COMMANDS as JUDGE_COMMANDS

from ..cloud_sessions import COMMAND as CLOUD_COMMAND

CONNECTED_COMMANDS = frozenset({CLOUD_COMMAND}) | JUDGE_COMMANDS | SECOND_LOOK_COMMANDS | CONDUCTOR_COMMANDS | FEEDBACK_COMMANDS | PROMPT_COMMANDS | frozenset({
    "connected_sessions_list_command",
    "connected_session_read_command",
    "connected_session_tool_output_command",
    "connected_session_turn_activity_command",
    "connected_session_options_command",
    "connected_session_report_cards_command",
    "connected_session_send_command",
    "connected_session_new_command",
    "connected_session_stop_command",
    "connected_session_checkpoint_command",
    "connected_session_recover_command",
    "connected_session_steer_command",
    "connected_session_answer_command",
    "connected_session_compact_command",
    "connected_session_goal_command",
    "connected_subagent_read_command",
    "connected_subagent_message_command",
    "connected_session_run_view_command",
    "connected_session_story_command",
    "connected_main_chat_command",
    "connected_playable_command",
    "connected_live_command",
    "connected_provider_options_command",
    "connected_session_workspace_command",
    "connected_session_context_command",
    "connected_session_file_diff_command",
    "connected_session_git_action_command",
    "connected_session_mark_seen_command",
    "connected_session_prepare_command",
    "connected_events_poll_command",
    "connected_folders_command",
    "connected_github_repos_command",
    "connected_folder_clone_command",
    "connected_folder_worktree_command",
    "connected_app_auth_command",
    "connected_app_sign_in_command",
    "connected_session_media_command",
    "connected_app_sign_in_code_command",
    "connected_agents_dashboard_command",
    "connected_limits_command",
    "connected_network_chats_command",
})

# The desktop app has no session cookie for the media route, so it reads an image through
# this command instead; larger files stay a "not available here" chip.
MAX_MEDIA_COMMAND_BYTES = 12 * 1024 * 1024

# Commands that act with the PC's own sign-ins (Claude, Codex, GitHub) or change
# files. Only the PC owner's account may run them: another Neyvia user must never
# drive this PC's Claude or Codex subscription.
OWNER_COMMANDS = frozenset({CLOUD_COMMAND}) | JUDGE_COMMANDS | SECOND_LOOK_COMMANDS | CONDUCTOR_MUTATIONS | FEEDBACK_COMMANDS | PROMPT_COMMANDS | frozenset({
    "connected_session_options_command",
    "connected_session_report_cards_command",
    # Typing pauses keep the owner's project warm and read its named files (typing_prepare.py).
    "connected_session_prepare_command",
    "connected_limits_command",
    "connected_session_send_command",
    "connected_session_new_command",
    "connected_main_chat_command",
    "connected_playable_command",
    "connected_live_command",
    "connected_session_stop_command",
    "connected_session_checkpoint_command",
    "connected_session_recover_command",
    "connected_session_steer_command",
    "connected_session_answer_command",
    "connected_session_compact_command",
    "connected_session_goal_command",
    "connected_subagent_message_command",
    "connected_session_git_action_command",
    "connected_github_repos_command",
    "connected_folder_clone_command",
    "connected_folder_worktree_command",
    "connected_app_sign_in_command",
    "connected_app_sign_in_code_command",
    # The chats on the owner's other PCs (one network, cross-pc manual).
    "connected_network_chats_command",
})

# C5: authenticated owner transport; all repair logic stays in its owned module.
CONNECTED_COMMANDS = CONNECTED_COMMANDS | {"connected_harness_loop_command"}
OWNER_COMMANDS = OWNER_COMMANDS | {"connected_harness_loop_command"}
CONNECTED_COMMANDS = CONNECTED_COMMANDS | {"connected_folder_route_command"}
OWNER_COMMANDS = OWNER_COMMANDS | {"connected_folder_route_command"}
CONNECTED_COMMANDS = CONNECTED_COMMANDS | {"connected_session_folder_command"}
OWNER_COMMANDS = OWNER_COMMANDS | {"connected_session_folder_command"}
CONNECTED_COMMANDS = CONNECTED_COMMANDS | {"connected_session_reclaim_command"}
OWNER_COMMANDS = OWNER_COMMANDS | {"connected_session_reclaim_command"}

HEARTBEAT_SECONDS = 15.0
FENCE_REFRESH_SECONDS = 2.0  # an open event stream re-reads the private-memory fence at most this often
MAX_POLL_SECONDS = 20.0


def _int(payload: dict[str, Any], key: str, default: int | None = None) -> int | None:
    from .broker import ConnectedError

    value = payload.get(key)
    if value in (None, ""):
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConnectedError("invalid_request", f"{key} must be a number.") from exc


def _check_state_root(backend: Any, payload: dict[str, Any]) -> None:
    from .broker import ConnectedError

    expected = payload.get("_expectedStateRoot")
    if not expected:
        return
    try:
        same = Path(str(expected)).samefile(backend.root)
    except OSError:
        same = False
    if not same:
        raise ConnectedError("wrong_state_root", "The host service is using a different Neyvia state folder.", 409)


def handle_connected_command(backend: Any, command: str, payload: Any) -> Any:
    """Run one connected-sessions command; raises ``ConnectedError`` for a refusal."""
    from .broker import ConnectedError, broker_for
    from .workspace import WorkspaceError, file_diff, git_action, last_shown, list_shown, workspace_state

    _proofs.check_connected_allowlist()
    if command == "connected_harness_loop_command":
        if not _owner_control.get():
            raise ConnectedError("owner_required", "Only the authenticated PC owner may change the harness", 403)
        from ..evolver_cycle import harness_request
        from ..nightshift import nightshift_for
        _check_state_root(backend, payload if isinstance(payload, dict) else {})
        try:
            return harness_request(nightshift_for(backend.root, backend), payload or {})
        except (ValueError, KeyError, FileExistsError) as exc:
            raise ConnectedError("invalid_request", str(exc), 400) from exc
    body = payload if isinstance(payload, dict) else {}
    opts = body.get("options")
    recovery_opt_in = command in {"connected_session_new_command", "connected_session_send_command"} and isinstance(opts, dict) and opts.get("recoveryPolicy") is not None
    if (command in {"connected_session_recover_command", "connected_session_checkpoint_command"} or recovery_opt_in) and not _owner_control.get():
        raise ConnectedError("owner_required", "Authenticated owner control is required for recovery.", 403)
    _check_state_root(backend, body)
    if command == 'connected_session_checkpoint_command':
        from ..owner_pause_checkpoint import update_checkpoint_command
        return update_checkpoint_command(backend, body)
    from ..neyvia_devices import remote_chat
    if command == "connected_network_chats_command" and not body.get("continuity"):
        from ..neyvia_devices import devices_for
        return devices_for(backend.root).network_chats(depths=body.get("depths"))
    other_pc = remote_chat(body)
    if other_pc:
        # A chat on another PC of the owner's network (pc:<that PC>:<chat>): that PC runs the command.
        from ..neyvia_devices import PeerError, devices_for
        try:
            return devices_for(backend.root).chat_call(other_pc, command, body)
        except PeerError as exc:
            raise ConnectedError(exc.code or "other_pc", str(exc), exc.status if 400 <= int(exc.status or 0) < 600 else 502) from None
        except OSError:
            raise ConnectedError("pc_offline", "That PC didn't answer. It may be asleep or offline.", 503) from None
    from .registry import parse_session_id as parsed
    from ..external_chat_inventory import _host
    earlier = {key: body[key] for key in ("id", "sessionId", "childId") if (chat := parsed(body.get(key))) and chat[1] != _host(backend.root)["deviceId"]}
    if earlier:  # a link or a window from before this computer's id was fixed
        broker = broker_for(backend.root, backend if callable(getattr(backend, "dispatch", None)) else None)
        body = {**body, **{key: broker.id_here(identity) for key, identity in earlier.items()}}
    from ..connected_device_bridge import continuity_dispatch
    handled, result = continuity_dispatch(backend, command, body, lambda: handle_connected_command(backend, command, body))
    if handled:
        return result
    if command == CLOUD_COMMAND:
        from ..cloud_sessions import call
        try:
            return call(backend.root, str(body.get("action", "state")), body)
        except (ValueError, KeyError, StopIteration, OSError) as exc:
            raise ConnectedError("cloud_session", str(exc), 400) from exc
    if command in JUDGE_COMMANDS:
        from ..trajectory_judge import handle_command as handle_judge
        return handle_judge(backend, command, body)
    if command in SECOND_LOOK_COMMANDS:
        from ..second_look.commands import handle
        return handle(backend, body)
    if command in FEEDBACK_COMMANDS:
        from ..task_feedback import handle_command
        return handle_command(backend, command, body)
    if command in PROMPT_COMMANDS:
        from ..prompt_amplifier import handle_command
        return handle_command(backend, command, body)
    if command == "connected_limits_command":
        from .live_limits import service_for
        for key in ("refresh", "wait"):
            if key in body and type(body[key]) is not bool:
                raise ConnectedError("invalid_request", f"{key} must be boolean")
        live = service_for(backend.root)
        return live.refresh(wait=body.get("wait", False)) if body.get("refresh") else live.snapshot()
    if command in CONDUCTOR_COMMANDS:
        from ..neyvia_conductor import handle_command
        return handle_command(backend, command, body)
    if command in {"connected_session_answer_command", "connected_session_stop_command"}:
        from ..neyvia_conductor import control_turn
        try:
            forwarded = control_turn(backend.root, command, body)
        except ValueError as exc:
            raise ConnectedError("invalid_request", str(exc), 400) from exc
        if forwarded is not None:
            return forwarded
    broker = broker_for(backend.root, backend)
    text = lambda key: str(body.get(key) or "")  # noqa: E731
    try:
        if command == "connected_sessions_list_command":
            return broker.list_sessions(
                query=text("query"), app=text("app"), category=text("category"), include_archived=bool(body.get("includeArchived")),
                include_harness=bool(body.get("includeHarness")), limit=_int(body, "limit", 100), offset=_int(body, "offset", 0),
                quick=body.get("quick") is True)
        if command == "connected_session_report_cards_command":
            from ..report_cards import handle_command
            return handle_command(backend, body)
        if command == "connected_session_options_command":
            from ..better_options import choose, _path
            root = broker.session_cwd(text("id"))
            if not root:
                raise ConnectedError("workspace_missing", "This chat has no workspace.", 409)
            if body.get("choice"):
                return choose(root, text("optionsId"), text("choice"), operator=body.get("_operatorIdentity"), state_root=backend.root)
            saved = json.loads(_path(root, text("optionsId")).read_text(encoding="utf-8"))
            try:
                from ..options_engine.outcomes import schedule_follow_up
                schedule_follow_up(root)
            except Exception:
                pass
            adviser = _path(root, text("optionsId")).with_suffix(".adviser.json")
            try:
                proposer_status = json.loads(adviser.read_text(encoding="utf-8")).get("status")
            except (OSError, ValueError):
                proposer_status = None
            return {"id": saved["id"], "choice": saved.get("choice"), "engine": saved.get("engine"), "options": saved.get("options"), "proposer": {"status": proposer_status}}
        if command == "connected_session_read_command":
            if body.get("runOnly") is True:
                # Completion handoff needs only the admitted run state. Reading
                # the provider transcript here competes with its terminal event.
                return {"run": broker._latest_runs([text("id")], recover=False).get(text("id"))}
            # ``opened`` false: a window only warms up a chat the pointer rests on.
            return broker.read(text("id"), cursor=body.get("cursor"), before_seq=body.get("beforeSeq"),
                               limit=_int(body, "limit", 200), recent=bool(body.get("recent")), cards=True,
                               opened=body.get("opened") is not False)
        if command == "connected_session_tool_output_command":
            return broker.tool_output(text("id"), body.get("itemId"))
        if command == "connected_session_turn_activity_command":
            return broker.turn_activity(text("id"), body.get("turnId"), body.get("from", 0))
        if command == "connected_subagent_read_command":
            from ..agents_subthread import read as read_subagent
            return read_subagent(broker, text("id"), text("toolId"), agent_hint=body.get("agentId"), cursor=body.get("cursor"),
                                 before_seq=_int(body, "beforeSeq"), limit=_int(body, "limit", 80))
        if command == "connected_subagent_message_command":
            from ..agents_message import message_subagent
            return message_subagent(backend, body)
        if command == "connected_main_chat_command":
            # The main chat: the one chat that never ends and is fed every other chat's runs (main_chat.py).
            from ..main_chat import command as main_chat_command
            return main_chat_command(broker, body)
        if command == "connected_playable_command":
            # "Play this build": the chat folder's PLAYABLE.json, its newest frame, and play / back to normal (playable_build.py).
            from ..playable_build import command as playable_command
            return playable_command(broker, body)
        if command == "connected_live_command":
            # Take control of anything with a live view (a browser tab, an app window, a build): input, status, hand back.
            from ..live_view import command as live_command
            return live_command(body)
        if command == "connected_session_run_view_command":
            # The chat screen's run view: every sub-agent (any harness), its images, the newest viewable output, LAYA use.
            from ..connected_run_view import run_view
            return run_view(broker, backend.root, text("id"))
        if command == "connected_session_story_command":
            from ..connected_story_store import read
            return read(broker, backend.root, text("id"), body)
        if command == "connected_session_media_command":
            import base64

            data, mime, name = broker.media(text("id"), text("mediaRef"))
            from ..connected_run_view import MAX_VIDEO_BYTES
            if len(data) > (MAX_VIDEO_BYTES if mime.startswith("video/") else MAX_MEDIA_COMMAND_BYTES):
                raise ConnectedError("media_too_large", "That image is too large to show here.", 413)
            return {"mime": mime, "name": name, "data": base64.b64encode(data).decode("ascii")}
        if command == "connected_session_send_command":
            return broker.send(text("id"), body.get("message"), body.get("requestId"), body.get("options"), memory_owner=body.get('_memoryUser'),
                               quiet=body.get('_quiet') is True)
        if command == "connected_session_new_command":
            from .titles import api_creation
            creation = api_creation(body.get("title"), body.get("message"), body.get("cwd"))
            return broker.new(body.get("app"), body.get("cwd"), body.get("message"), body.get("requestId"), body.get("options"), memory_owner=body.get('_memoryUser'),
                              quiet=body.get('_quiet') is True, creation=creation)
        if command == "connected_folder_route_command":
            from .folder_policy import preview
            from .registry import normalize_app
            return preview(broker, normalize_app(body.get("app")), text("message"), text("requestId"),
                           cwd=body.get("cwd"), mode=body.get("mode"))
        if command == "connected_session_folder_command":
            from .folder_policy import choose_folder
            return choose_folder(broker, text("id"), body.get("path"))
        if command == "connected_session_stop_command":
            # pause: the same stop, kept as a pause (the chat says Paused and offers Resume, which continues the work).
            return broker.stop(text("runId"), pause=body.get("pause") is True)
        if command == "connected_session_recover_command":
            return broker.recover_authorized_run(text("runId"), body.get("requestId"), memory_owner=body.get('_memoryUser'))
        if command == "connected_session_steer_command":
            return broker.steer(text("runId"), body.get("message"), body.get("options"))
        if command == "connected_session_answer_command":
            return broker.answer(text("runId"), text("requestId"), body.get("response"), session_id=text("sessionId") or None)
        if command == "connected_session_compact_command":
            return broker.compact(text("id"), body.get("options"), body.get("instructions"))
        if command == "connected_session_reclaim_command":
            return broker.reclaim(text("id"))
        if command == "connected_session_goal_command":
            return broker.goal(text("id"), body.get("action") or "get", body.get("text"))
        if command == "connected_provider_options_command":
            return broker.provider_options(body.get("app"), body.get("id"))
        if command == "connected_app_auth_command":
            return broker.app_auth(body.get("app"))
        if command == "connected_app_sign_in_command":
            return broker.app_auth(body.get("app"), sign_in=True)
        if command == "connected_app_sign_in_code_command":
            return broker.app_sign_in_code(body.get("app"), body.get("code"))
        if command == "connected_agents_dashboard_command":
            from ..neyvia_workspace_tools import workspace_for
            from .dashboard import build
            return build(broker, service=workspace_for(backend.root, backend), limit=_int(body, "limit", 16), offset=_int(body, "offset", 0))
        if command == "connected_session_mark_seen_command":
            return broker.mark_seen(text("id"), body.get("seq"))
        if command == "connected_session_prepare_command":
            from ..typing_prepare import prepare, stop
            session_id = text("id")
            if body.get("stop") is True:
                return stop(session_id)
            draft, generation = body.get("draft"), body.get("generation")
            if not isinstance(draft, str) or type(generation) is not int or generation < 0:
                raise ConnectedError("invalid_request", "A draft text and a whole-number generation are needed.")
            # The chat names its own project; a client-supplied folder is never read.
            from .registry import parse_session_id
            native = (parse_session_id(session_id) or ("",))[0] == "neyvia"
            folder = broker.session_cwd(session_id)
            if not folder and native:
                folder = str(backend.root)  # a Native chat with no folder runs its turns in the service's own root
            return prepare(session_id, folder, draft, generation, native=native)
        if command == "connected_events_poll_command":
            try:
                wait = min(MAX_POLL_SECONDS, max(0.0, float(body.get("waitSeconds") or 0)))
            except (TypeError, ValueError) as exc:
                raise ConnectedError("invalid_request", "waitSeconds must be a number.") from exc
            cursor = _int(body, "cursor")
            with broker.subscription():
                events, head, resync = broker.wait_events(cursor, wait)
            result = {"events": events, "cursor": head, **({"resync": True} if resync else {})}
            _proofs.check_poll(body, wait, result, (events, head, resync))
            return result
        if command == "connected_session_workspace_command":
            state = workspace_state(broker.session_cwd(text("id")))
            list_shown(text("id"), state)
            return state
        if command == "connected_session_context_command":
            # The chat's Context card: its runs' tokens, compaction summary and fading history (read only).
            from .chat_context import chat_context
            identity = text("id")
            return chat_context(identity, cwd=broker.session_cwd(identity), runs=broker.store.session_runs(identity), fallback_root=backend.root)
        if command == "connected_session_file_diff_command":
            return file_diff(broker.session_cwd(text("id")), text("path"))
        if command == "connected_session_git_action_command":
            return git_action(broker.session_cwd(text("id")), text("action"), message=body.get("message"),
                              title=body.get("title"), body=body.get("body"), confirm=body.get("confirm"),
                              new_files=body.get("newFiles"), seen=text("listId") or last_shown(text("id")))
        if command in {"connected_folders_command", "connected_github_repos_command",
                       "connected_folder_clone_command", "connected_folder_worktree_command"}:
            return _folder_command(command, body, state_root=backend.root)
    except WorkspaceError as exc:
        raise ConnectedError(exc.code, exc.message, exc.status) from exc
    raise ConnectedError("unknown_command", f"Unknown connected sessions command: {command}", 404)


def _folder_command(command: str, body: dict[str, Any], *, state_root: Path | None = None) -> Any:
    from . import folders
    from .broker import ConnectedError

    try:
        if command == "connected_folders_command":
            recent = [
                {"path": str(row.get("path")), "name": str(row.get("name") or ""), "branch": row.get("branch")}
                for row in (body.get("recent") if isinstance(body.get("recent"), list) else [])[:20]
                if isinstance(row, dict) and isinstance(row.get("path"), str)
            ]
            return folders.candidates(recent=recent, query=str(body.get("query") or ""))
        if command == "connected_github_repos_command":
            return folders.github_candidates(query=str(body.get("query") or ""))
        if command == "connected_folder_clone_command":
            return folders.clone(str(body.get("repo") or ""), confirm=body.get("confirm") is True)
        if body.get("jobId"):
            if state_root is None:
                raise ValueError("The worktree service state folder is unavailable.")
            from .folder_jobs import status
            return status(state_root, str(body["jobId"]))
        return folders.create_worktree(str(body.get("path") or ""), str(body.get("branch") or ""),
            confirm=body.get("confirm") is True, state_root=state_root)
    except ValueError as exc:
        raise ConnectedError("invalid_request", str(exc), 400) from exc


# -- HTTP ---------------------------------------------------------------------------------

def _private_memory_event(event: dict[str, Any], bindings: set[str]) -> bool:
    # A new provider turn can emit before its final session ID is assigned.
    from .registry import chat_names
    row = event.get('session') if isinstance(event.get('session'), dict) else {}  # session.updated carries the chat itself
    return bool(bindings) and ('pending:' + str(event.get('runId') or '') in bindings
                               or not bindings.isdisjoint(chat_names(event.get('sessionId')) | chat_names(row.get('id'))))


def private_check(backend: Any, private: set[str]) -> Callable[[Any], bool]:
    """``private_chat`` for every id in one answer."""
    if not private:
        return lambda session_id: False
    from .broker import broker_for
    broker = broker_for(backend.root, backend)

    def check(session_id: Any) -> bool:
        if not isinstance(session_id, str) or not session_id:
            return False
        session_id = session_id.removeprefix("chat:")  # how a mission's timeline names a chat
        if ":" not in session_id and not session_id.startswith("conversation_"):
            return session_id in private  # not written like a chat's id, so it has no other names to look up
        return session_id in private or broker.is_private(session_id, private)
    return check


def private_chat(backend: Any, session_id: Any, private: set[str]) -> bool:
    """Whether this chat, under whichever of its ids it is asked for, received another account's private memory."""
    return private_check(backend, private)(session_id)


# How a record names its own chat.
_CHAT_KEYS = ("sessionId", "id", "chatId", "conversationId", "chat", "session", "ownerChat", "missionId")


def names_private_chat(check: Callable[[Any], bool], record: Any) -> bool:
    """Whether this record is about a chat ``check`` keeps back, by the chat it names or by the run it came from."""
    from .registry import FIRST_TURN_PREFIX
    if not isinstance(record, dict):
        return False
    run = record.get("runId")
    return any(check(record.get(key)) for key in _CHAT_KEYS) or names_private_chat(check, record.get("main")) \
        or isinstance(run, str) and bool(run) and check(FIRST_TURN_PREFIX + run)


def without_private_chats(backend: Any, account: str, value: Any) -> Any:
    """An overview (agents, the come-back brief, the sidebar's names) for this account: what is about a chat that is kept
    from it is left out, whether the overview lists its chats or keeps them by id."""
    from ..cue_memory import private_sessions
    private = private_sessions(backend.root, account)
    if not private:
        return value
    check = private_check(backend, private)

    def clean(part: Any) -> Any:
        if isinstance(part, dict):
            return {key: clean(entry) for key, entry in part.items() if not (check(key) or names_private_chat(check, entry))}
        if isinstance(part, list):
            return [clean(row) for row in part if not (check(row) or names_private_chat(check, row))]
        return part

    return clean(value)


def _know_folder(backend: Any, session_id: Any, *, visited: bool) -> None:
    """The person's window shows this chat, so the file view and the Terminal beside it may use its project folder, as they
    may after a message sent from here. A chat begun in Claude Code or Codex in a folder outside Home was shown, but its
    own files were refused. ``visited``: this request already looked into the folder. Otherwise one on another server is
    left alone, as reading a chat never contacts it."""
    from ..caller_paths import _holds_home, on_other_server
    from ..neyvia_files_tools import places, remember_opened
    from .broker import broker_for
    from .projectless import owns
    try:
        cwd = broker_for(backend.root, backend).session_cwd(str(session_id or ""))
        if not cwd or not Path(cwd).is_absolute() or owns(backend.root, cwd):
            return
        known = [Path(place["path"]) for place in places(backend.root)]
        if not visited and on_other_server(cwd, lambda: known):
            return
        folder = Path(cwd).resolve()
        if not folder.is_dir() or _holds_home(folder):  # never a whole disk
            return
        if any(folder == base or base in folder.parents for base in known):
            return
        remember_opened(backend.root, str(folder))
    except Exception as exc:  # noqa: BLE001 - the chat itself was read, and is shown whatever happened here
        log.info("the folder of an opened chat was not added: %s", exc)


def _more_rights(backend: Any, command: str, body: dict[str, Any]) -> int:
    """How much a program's message may do (program_rights.rank), asked before its command makes a chat or a folder.

    Refuses one that would run with more rights than its chat has, until the person allowed that. A message that names no
    mode, or the chat's own, goes in as always; every run is looked at once more where it starts."""
    from .broker import broker_for
    from .program_rights import ask, own_rank, rank
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    # Read as the broker reads it (_turn_options): the first name that holds words counts.
    mode = next((options[key].strip() for key in ("permissionMode", "permission_mode")
                 if isinstance(options.get(key), str) and options[key].strip()), "")
    if not rank(mode):
        return 0
    broker, folder, owner = broker_for(backend.root, backend), "", str(body.get("id") or "")
    if command == "connected_session_new_command":
        from .folder_policy import preview
        folder = preview(broker, body.get("app"), body.get("message"), str(body.get("requestId") or ""),
                         cwd=body.get("cwd"), mode=options.get("folderMode"))["path"]
    elif command == "connected_main_chat_command":
        from ..main_chat import main_id
        if body.get("action") not in {"start", "lesson"}:
            return 0
        folder, owner = str(backend.root), main_id(backend.root) or ""
    if owner and command != "connected_session_new_command":
        try:
            own = own_rank(broker._own_turn(owner))
        except Exception:  # noqa: BLE001 - a chat whose last turn cannot be read has no rights to go by
            own = 0
        if rank(mode) <= own:
            return rank(mode)
        if not folder:
            try:
                folder = broker.session_cwd(owner) or ""
            except Exception:  # noqa: BLE001 - another PC's chat, or one the app has not listed yet
                folder = ""
    return ask(backend.root, backend, mode, folder, body.get("message"), owner)


def respond_connected_command(handler: Any, backend: Any, command: str, payload: Any) -> None:
    """Answer ``POST /api/backend`` for a connected command; refusals carry ``code``."""
    from ..storage_trouble import said_plainly
    from ..web_backend import CommandArguments, _json_response
    from .broker import ConnectedError
    from ..cue_memory import private_sessions
    account = str((backend.authenticated_session(handler) or {}).get('username') or '')
    try:
        private = private_sessions(backend.root, account)
    except Exception:  # A missing ownership fence must not expose private chats.
        _json_response(handler, 503, {'ok': False, 'code': 'memory_store_unavailable',
            'error': 'Private chat ownership is temporarily unavailable.'})
        return
    target = (payload or {}).get('id') if isinstance(payload, dict) else None
    if command in JUDGE_COMMANDS and isinstance(payload, dict):
        target = target or payload.get('sessionId')
        if not target and payload.get('runId'):
            from .broker import broker_for
            binding = broker_for(backend.root, backend).store.run_binding(str(payload['runId'])) or {}
            target = binding.get('sessionId')
    if private_chat(backend, target, private):
        _json_response(handler, 403, {'ok': False, 'code': 'memory_owner_required',
            'error': 'This chat received another account’s private memory.'})
        return

    from ..neyvia_devices import remote_chat
    if command in OWNER_COMMANDS or remote_chat(payload if isinstance(payload, dict) else {}):
        # A chat on another PC (pc:...) is the owner's too: no other account reads or drives it from here.
        session = backend.authenticated_session(handler) or {}
        owner = str(backend.username or "").casefold()
        account = str(session.get("username") or "").casefold()
        opts = (payload or {}).get("options") if isinstance(payload, dict) else None
        recovery_opt_in = command in {"connected_session_send_command", "connected_session_new_command"} and isinstance(opts, dict) and opts.get("recoveryPolicy") is not None
        if account != owner or (command in FEEDBACK_COMMANDS | {"connected_session_options_command", "connected_session_recover_command"} or recovery_opt_in) and (not owner or not account):
            _json_response(handler, 403, {"ok": False, "code": "owner_required",
                                          "error": "Only the PC owner's Neyvia account can run agents or change files on this PC.",
                                          "message": "Only the PC owner's Neyvia account can run agents or change files on this PC."})
            return
    if command == 'connected_session_options_command':
        # The owner check above is the authority boundary; never trust a client identity.
        payload = {**(payload if isinstance(payload, dict) else {}), '_operatorIdentity': account}
    # Browsers and the desktop WebView always send Origin or Sec-Fetch-Site on a POST; a script or agent
    # calling the API sends neither.
    headers = getattr(handler, 'headers', None)
    scripted, may = headers is not None and not (headers.get('Origin') or headers.get('Sec-Fetch-Site')), 0
    if command in {'connected_session_new_command', 'connected_session_send_command', 'connected_main_chat_command', 'connected_session_recover_command'}:
        # A script's runs stay in the sidebar but raise no desktop or phone notice
        # (21 Oct: agent lanes failing overnight popped notices on the owner's screen). Always set here, so a
        # client cannot carry its own value in.
        payload = {**(payload if isinstance(payload, dict) else {}),
                   '_memoryUser': str((backend.authenticated_session(handler) or {}).get('username') or ''),
                   '_quiet': scripted}
        if scripted:
            try:
                may = _more_rights(backend, command, payload)
            except ConnectedError as exc:
                _json_response(handler, exc.status, exc.public())
                return
    result, caught = None, None
    try:
        from .authors import http_sender, sender_scope
        from .content_search import search_access
        from .program_rights import asked_by_program
        from ..connected_device_bridge import _continuity_account
        owner_token = _owner_control.set(bool(account and owner and account == owner)) if command in OWNER_COMMANDS else None
        account_token = _continuity_account.set(account)  # devices on the same account never block each other
        try:
            with sender_scope(http_sender(getattr(handler, "headers", None), account, command, payload)), search_access(account, private), \
                    asked_by_program(scripted, may):
                # Exactly the arguments checked above, with the names added there: never a second "payload" inside them.
                result = backend.dispatch(command, CommandArguments(payload) if isinstance(payload, dict) else payload)
        finally:
            _continuity_account.reset(account_token)
            if owner_token is not None:
                _owner_control.reset(owner_token)
        if command in {'connected_session_read_command', 'connected_session_workspace_command'} and isinstance(payload, dict):
            from ..local_caller import ASKED_BY_PERSON
            if (ASKED_BY_PERSON.get() is True and account and account.casefold() == str(backend.username or '').casefold()
                    and payload.get('runOnly') is not True and not remote_chat(payload)):
                _know_folder(backend, payload.get('id'), visited=command == 'connected_session_workspace_command')
        if command == 'connected_events_poll_command':
            private = private_sessions(backend.root, account)
            result['events'] = [event for event in result['events'] if not _private_memory_event(event, private)]
        elif command in {'connected_sessions_list_command', 'connected_agents_dashboard_command'}:
            refreshed_private = private_sessions(backend.root, account)
            if command == 'connected_sessions_list_command' and refreshed_private != private:
                raise ConnectedError("memory_owner_changed", "Chat ownership changed while loading. Try again.", 503)
            result['sessions'] = [row for row in result['sessions'] if not private_chat(backend, row.get('id'), refreshed_private)]
        elif command == 'connected_folders_command' and account.casefold() != str(backend.username or '').casefold():
            result['direct'] = None  # whether some other folder exists on this PC is for the owner to ask
    except ConnectedError as exc:
        caught = exc
        status, body = exc.status, exc.public()
    except ValueError as exc:
        if command != 'connected_session_checkpoint_command':
            log.exception("connected command %s failed", command)
            status, body = 500, {"ok": False, "code": "internal_error", "error": str(exc)[:300], "message": str(exc)[:300]}
        else:  # "not yet": Apply asks this every few seconds while it waits for a turn; an answer, not a crash
            status, body = 409, {"ok": False, "code": "checkpoint_not_ready", "error": str(exc)[:300], "message": str(exc)[:300]}
    except Exception as exc:  # noqa: BLE001 - never leak a traceback to a client
        log.exception("connected command %s failed", command)
        status, body = said_plainly(handler, 500, {"ok": False, "code": "internal_error", "error": str(exc)[:300], "message": str(exc)[:300]})
    else:
        status, body = 200, {"ok": True, "data": result}
    _proofs.check_http_response(status, body, result=result, error=caught)
    try:
        _json_response(handler, status, body)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        return


def serve_connected_get(backend: Any, handler: Any, parsed: Any) -> None:
    """GET routes under ``/api/connected/``: the event stream and attachment media."""
    from ..web_backend import PRODUCT_NAME, _json_response

    from ..connected_media_tickets import lookup, mint, TTL_SECONDS
    query = parse_qs(parsed.query)
    target = (query.get("session") or [""])[0]
    media = (query.get("media") or [""])[0]
    origin = handler.headers.get("Origin") or ""
    auth = backend.authenticated_session(handler)
    # This capability is accepted only here, on this one media route. It cannot
    # authenticate a backend command, another chat, or another media reference.
    if parsed.path == "/api/connected/media" and "mediaToken" in query:
        auth = lookup(backend.root, target, media, query["mediaToken"][0], origin)
    if not auth:
        _json_response(handler, 401, {"ok": False, "error": f"{PRODUCT_NAME} login is required.", "loginRequired": True})
        return
    if parsed.path in {'/api/connected/media', '/api/connected/media-ticket'}:
        from ..cue_memory import private_sessions
        user = str(auth.get('username') or '')
        if private_chat(backend, target, private_sessions(backend.root, user)):
            _json_response(handler, 403, {'ok': False, 'code': 'memory_owner_required', 'error': 'This chat received private memory for another account.'})
            return
    if parsed.path == "/api/connected/media-ticket":
        from ..web_backend import DESKTOP_SHELL_ORIGINS
        from .broker import broker_for, ConnectedError
        if origin not in DESKTOP_SHELL_ORIGINS:
            _json_response(handler, 403, {"ok": False, "error": "A desktop app origin is required."})
            return
        try:
            if not target or not media:
                raise ConnectedError("invalid_request", "A chat and media item are required.", 400)
            # Resolve authorization and existence before issuing a capability.
            broker = broker_for(backend.root, backend)
            if not broker.media_file(target, media) and not broker.media(target, media):  # a clip an agent sent
                raise ConnectedError("media_not_found", "That media item is unavailable.", 404)
        except ConnectedError as exc:
            _json_response(handler, exc.status, exc.public())
            return
        _json_response(handler, 200, {"ok": True, "data": {
            "mediaToken": mint(backend.root, target, media, user, origin, str(auth.get("sessionId") or "")), "expiresIn": TTL_SECONDS}})
        return
    if parsed.path in {"/api/connected/judge/settings", "/api/connected/judge/ledger"}:
        from ..trajectory_judge import service_for
        from .broker import broker_for
        from ..cue_memory import private_sessions
        if str(auth.get("username") or "").casefold() != str(backend.username or "").casefold():
            _json_response(handler, 403, {"ok": False, "error": "The PC owner is required."})
            return
        service = service_for(backend.root, broker_for(backend.root, backend))
        session = (query.get("sessionId") or [""])[0]
        run_id = (query.get("runId") or [""])[0]
        binding = service._broker().store.run_binding(run_id) if run_id else None
        target = session or (binding or {}).get("sessionId")
        if private_chat(backend, target, private_sessions(backend.root, str(auth.get("username") or ""))):
            _json_response(handler, 403, {"ok": False, "error": "This chat belongs to another account."})
            return
        result = {"settings": service.settings(session)} if parsed.path.endswith("/settings") else service.ledger(run_id=run_id, session_id=session)
        _json_response(handler, 200, {"ok": True, "data": result})
    elif parsed.path == "/api/connected/events":
        _serve_events(backend, handler, parsed)
    elif parsed.path == "/api/connected/media":
        _serve_media(backend, handler, parsed)
    elif parsed.path == "/api/connected/live-stream":
        _serve_live(backend, handler, parsed)
    else:
        _json_response(handler, 404, {"ok": False, "error": "Unknown API route"})


def _client_gone(handler: Any) -> bool:
    """True when an open stream should end: its sign-in is over, or the peer has closed its side of a plain socket."""
    backend = (getattr(handler, "_neyvia_request_auth", None) or (None,))[0]
    if backend is not None and backend.sign_in_ended(handler):
        handler.close_connection = True
        return True
    try:
        sock = handler.connection
        if isinstance(sock, ssl.SSLSocket):
            return False
        readable, _, _ = select.select([sock], [], [], 0)
        return bool(readable) and sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


def _serve_events(backend: Any, handler: Any, parsed: Any) -> None:
    from ..web_backend import _apply_security_headers, _json_response, _send_cors_headers
    from .broker import ConnectedError, broker_for

    broker = broker_for(backend.root, backend)
    raw = (handler.headers.get("Last-Event-ID") or "").strip() or (parse_qs(parsed.query).get("cursor") or [""])[0]
    try:
        cursor: int | None = int(raw) if str(raw).strip() else None
    except ValueError:
        cursor = None

    def write(text: str) -> None:
        handler.wfile.write(text.encode("utf-8"))
        handler.wfile.flush()

    # The account fence is computed once per stream and read again at most every FENCE_REFRESH_SECONDS, and at once
    # when this process binds a chat to private memory or an event names a chat or run this stream has not seen yet.
    fence: dict[str, Any] = {'at': None, 'private': set(), 'seen': set(), 'version': None}

    def private_now(event: dict[str, Any]) -> set[str]:
        from ..cue_memory import bindings_version, private_sessions
        pair = (event.get('sessionId'), event.get('runId'))
        now, version = time.monotonic(), bindings_version()
        if fence['at'] is None or now - fence['at'] >= FENCE_REFRESH_SECONDS or pair not in fence['seen'] \
                or version != fence['version']:
            user = str((backend.authenticated_session(handler) or {}).get('username') or '')
            fence.update(at=now, version=version, private=private_sessions(backend.root, user))
            if len(fence['seen']) > 4096:
                fence['seen'].clear()
            fence['seen'].add(pair)
        return fence['private']

    def send(event: dict[str, Any]) -> None:
        if _private_memory_event(event, private_now(event)):
            return
        # Escaped like every other answer (_json_response): half an emoji cannot be written as UTF-8, and a line separator
        # inside a message looks like the end of the line. Either one ended the stream, again at every reconnect.
        frame = f"id: {event['cursor']}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"
        _proofs.check_sse(event, frame)
        write(frame)

    try:
        with broker.subscription():
            events, head, resync = broker.events_since(cursor)  # before the answer: what happens from then on is delivered
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("X-Accel-Buffering", "no")
            _apply_security_headers(handler, cache_control="no-cache, no-transform")
            _send_cors_headers(handler)
            handler.end_headers()
            write(": connected\nretry: 3000\n\n")
            if resync:
                send({"type": "resync", "cursor": head})
            cursor = head if cursor is None or resync else cursor
            last_write = time.monotonic()
            while not broker.closed:
                events, head, resync = broker.wait_events(cursor, min(1.0, HEARTBEAT_SECONDS))
                if resync:
                    send({"type": "resync", "cursor": head})
                    cursor = head
                for event in events:
                    send(event)
                    cursor = event["cursor"]
                now = time.monotonic()
                if events or resync:
                    last_write = now
                elif now - last_write >= HEARTBEAT_SECONDS:
                    write(": heartbeat\n\n")
                    last_write = now
                if _client_gone(handler):
                    break
    except ConnectedError as exc:
        _json_response(handler, exc.status, exc.public())
    except (OSError, ssl.SSLError):
        return  # the client went away


def _serve_live(backend: Any, handler: Any, parsed: Any) -> None:
    """A chat's live view (live_view.py): NXLF frames, newest only, ~60 a second while the target sends them."""
    from .. import live_view
    from ..web_backend import _apply_security_headers, _json_response, _send_cors_headers

    session = backend.authenticated_session(handler) or {}
    if str(session.get("username") or "").casefold() != str(backend.username or "").casefold():
        _json_response(handler, 403, {"ok": False, "code": "owner_required", "error": "Only the PC owner can watch what runs on this PC."})
        return
    key = (parse_qs(parsed.query).get("id") or [""])[0]
    recent = bool((parse_qs(parsed.query).get("recent") or [""])[0])  # the play card's "last run" strip (play_recent.py)
    relay = None if recent else live_view.get(key)
    if relay is None and not recent:
        _json_response(handler, 404, {"ok": False, "code": "live_off", "error": "Take control first."})
        return

    def write(data: bytes) -> None:
        handler.wfile.write(data)
        handler.wfile.flush()

    if recent:
        from ..play_recent import serve as serve_recent
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-neyvia-live")
            _apply_security_headers(handler, cache_control="no-store, no-transform")
            _send_cors_headers(handler)
            handler.end_headers()
            serve_recent(backend, key, write)
        except (OSError, ssl.SSLError):
            return  # the viewer went away
        except Exception:  # noqa: BLE001 - headers are out: end the stream; the card keeps its still
            log.exception("play strip for %s failed", key)
        return

    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-neyvia-live")
        handler.send_header("X-Accel-Buffering", "no")
        _apply_security_headers(handler, cache_control="no-store, no-transform")
        _send_cors_headers(handler)
        handler.end_headers()
        handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        live_view.stream(relay, write, lambda: _client_gone(handler))
    except (OSError, ssl.SSLError):
        return  # the viewer went away


def _serve_media(backend: Any, handler: Any, parsed: Any) -> None:
    from urllib.parse import quote

    from ..connected_chat_media import TYPES
    from ..web_backend import _json_response, _write_response_body, _send_cors_headers
    from .broker import ConnectedError, broker_for

    query = parse_qs(parsed.query)
    try:
        broker = broker_for(backend.root, backend)
        session_id, media_id = (query.get("session") or [""])[0], (query.get("media") or [""])[0]
        found = broker.media_file(session_id, media_id)
        file = found[0] if found else None
        if found:
            _, mime, name = found
            body = None
        else:
            body, mime, name = broker.media(session_id, media_id)
    except ConnectedError as exc:
        _json_response(handler, exc.status, exc.public())
        return
    from ..connected_run_view import MEDIA_TYPES
    safe = mime if mime in set(TYPES.values()) | set(MEDIA_TYPES.values()) else "application/octet-stream"
    total = file.stat().st_size if file else len(body)
    start, end, partial = 0, total - 1, False
    byte_range = handler.headers.get("Range", "") if safe.startswith("video/") else ""
    if byte_range:
        from ..story_media import byte_range as parse_range
        selected = parse_range(byte_range, total)
        if selected is None:
            handler.send_response(416)
            _send_cors_headers(handler)
            handler.send_header("Content-Range", f"bytes */{total}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        start, end = selected
        partial = True
    try:
        handler.send_response(206 if partial else 200)
        _send_cors_headers(handler)
        if safe.startswith("video/"):
            handler.send_header("Accept-Ranges", "bytes")
        if partial:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        handler.send_header("Content-Type", safe)
        handler.send_header("Content-Length", str(end - start + 1))
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Cache-Control", "private, no-store")
        handler.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        if not safe.startswith(("image/", "video/")):
            handler.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(str(name), safe=""))
        handler.end_headers()
        if file:
            from ..story_media import stream_range
            with file.open("rb") as source:
                stream_range(source, lambda chunk: _write_response_body(handler, chunk), start, end)
        else:
            _write_response_body(handler, body[start:end + 1])
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        return
