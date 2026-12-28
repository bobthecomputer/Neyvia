"""Codex adapter for connected sessions.

One long-lived ``codex app-server`` (see ``codex_rpc``) serves every Neyvia
client. Existing Codex threads are listed and read through its paged API, and
continued in place with ``thread/resume`` + ``turn/start``. The Codex desktop
app runs its own app-server; its ownership is detected from the OS writer lock
(bounded rollout tail for legacy stores). A competing turn is refused with
``code == "session_live_elsewhere"`` and can continue as a separate branch.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import pickle
import queue
import re
import sys
import threading
import time
import uuid
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..connected_chat_media import in_agent_place, plain_path, shows_by_itself
from ..model_catalog import DEPRECATED_CODEX_PREFIXES, incomplete_listing, model_listed
from .codex_items import (
    PERMISSION_ALIASES, REQUEST_METHODS, ROLLOUT_ACTIVE_SECONDS, access_from_rollout, context_from_rollout, image_source, iso_from_seconds, rollout_latest_turn,
    map_turn_tail, map_turns, media_refs_of_item, media_token, permission_mode_for, permission_modes,
    plan_from_rollout, public_request, server_request_result, session_id_for, status_from_thread,
    ordinal_from_seq, parent_thread, strip_extended_prefix, summarize_thread, thread_permission_params, turn_permission_params,
)
from .codex_rpc import READ_ONLY_METHODS, AppServerConnection, CodexError, ConnectionLost, RpcError, RpcTimeout, resolve_command
from .codex_stream import ThreadStream, now_iso
from .codex_rollout import RolloutReader, RolloutUnavailable, UNAVAILABLE, ViewedPictures, open_rollout, output_pictures, record_payload
from .codex_writer import active_writer, foreign_writer
from .model import (Capabilities, ContextUsage, Emit, Item, ItemsPage, LiveOwner, SessionStatus, SessionSummary, TRANSCRIPT_UNAVAILABLE,
                    TurnOptions, may_hand_over, message_arrived)
from .plan import latest_plan
from .registry import FIRST_TURN_PREFIX
from ..proofs_a_providers import checked, check_event, check_goal_note

LIST_PAGE = 100
LIST_NEWEST, LIST_NEWEST_ARCHIVED = 1000, 200    # read anew for every list; the chats older than these come from _older_threads
LIST_OLDER_TTL = 600.0
LIVE_RECENT = 30
LIVE_TTL = 2.0
MAX_PAGE_ITEMS = 200
# Unchanged polls of a rollout-backed chat reuse their mapped page (compressed, bounded in total).
ROLLOUT_PAGE_CACHE_BYTES = 2 * 1024 * 1024
# A rollout this small is indexed while the chat opens (~0.4 s); a larger one is indexed once in the background
# and the chat reads through the app-server until that index is ready, so opening a big chat is never slower.
ROLLOUT_INLINE_INDEX_BYTES = 8 * 1024 * 1024
MAX_INDEX_PAGES = 250
# Mapped items of finished turns, kept so opening a chat again and scrolling up inside a huge turn never
# re-reads it from Codex (Sol's 21 Oct turn: 5016 items, 12.6 MB per read, 4-10 s on the live service).
TURN_CACHE_ITEMS = 20000
FINISHED_TURN_STATES = {"completed", "failed", "interrupted"}


def _rollout_size(path: Any) -> int | None:
    """A rollout's size now: it grows with every row, while its modified time can stay at when the app opened it."""
    text = strip_extended_prefix(path)
    if not text:
        return None
    try:
        return os.stat(text).st_size
    except OSError:
        return None
_LAZY = object()  # a turn cursor not looked up yet: only needed when the next turn is not cached
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MEDIA_SCAN_PAGES = 10
LOST_MESSAGE = ("Codex app-server stopped before this turn finished. Neyvia has not resent it; "
                "inspect the chat, then send again if needed.")
NOT_SENT_MESSAGE = "Codex stopped before your message was sent. Send it again."
MAYBE_SENT_MESSAGE = "Codex stopped while your message was being sent. Check the chat before sending it again."
UNCONFIRMED_MESSAGE = "Codex did not confirm your message. Check the chat before sending it again."
TURN_CONFIRM_SECONDS = 120.0  # how long a turn Codex has not answered for may still report that it started
REJOIN_ATTEMPTS = 3  # to a detached app-server that is still running after the connection to it ended
REJOIN_CONFIRM_SECONDS = 20.0  # as TURN_CONFIRM_SECONDS, for a message that was going in when the connection ended
FOLLOW_FAILED_MESSAGE = "Neyvia lost track of this turn and asked Codex to stop it. Check the chat, then send your next message."
START_FAILED_MESSAGE = "Something went wrong in Neyvia before Codex got your message. Send it again."
OWNER_LABELS = {"app": "the Codex app", "cli": "the Codex CLI", "neyvia": "Neyvia"}
# Requests repeated once on a fresh app-server after a wedged one was dropped: reads and resuming a
# thread. thread/start, thread/fork and turn/start are never repeated: the silent server may have
# created the thread or started the turn before its reply was lost, and a second one is not the same.
# An app-server that was told to quit finishes its turns first and refuses every chat with "Server is draining" (23 Dec: a
# Force Quit did it during a Persistent turn, so the chat could not be opened for as long as that turn would run).
DRAIN_GRACE_SECONDS = 45.0
DRAIN_RETRY_METHODS = frozenset({"thread/resume", "thread/start", "thread/fork"})
WEDGE_RETRY_METHODS = frozenset(READ_ONLY_METHODS | {"model/list", "config/read", "skills/list", "thread/resume"})
TOOLS_SILENT_SECONDS = 30.0  # how long a chat that Codex already has open waits for a word about Neyvia's tools
STOP_AGAIN_SECONDS = 8.0  # how long a second Stop looks whether Codex ends the turn now
WEDGE_KILL_COOLDOWN_SECONDS = 60.0
# Codex sign-ins rotate the refresh token on every refresh, and every app-server on this PC (the Codex app, a scratch
# Neyvia, this one) shares ~/.codex/auth.json. One that refreshed first leaves the others holding a used token until
# they restart and read the file again; Codex itself only says "log out and sign in again" (10 Dec 2026).
STALE_SIGNIN_MARKERS = ("refresh token was already used", "refresh_token_reused", "provided authentication token is expired",
                        "refresh token has expired", "refresh_token_expired", "logged out or signed in to another account")
SIGNIN_WAIT_SECONDS = 60.0  # how long a message waits for the turns that still work with the sign-in before
SIGNIN_WAITING = "The Codex sign-in was changed. Waiting for the Codex chats that still work with the one before…"
SIGNIN_BUSY = ("The Codex sign-in was changed, and other Codex chats are still working with the one before. This message was not "
               "sent, so that it does not go to the wrong account. Send it again when they are done, or stop them first.")
STALE_SIGNIN_COOLDOWN_SECONDS = 120.0
STALE_SIGNIN_MESSAGE = ("Codex's sign-in was refreshed by another Codex on this PC, so this turn could not start. "
                        "Neyvia restarted Codex to pick up the current sign-in; send the message again.")
STALE_SIGNIN_WAITING_MESSAGE = ("Codex's sign-in was refreshed by another Codex on this PC, so this turn could not start. "
                                "Codex restarts as soon as the other running chats finish; then send the message again.")
HELPER_STOPPED = "Stopped together with the chat that started it."
WEDGE_WARMUP_SECONDS = 180.0  # a fresh app-server that has answered nothing yet is starting, not wedged
log = logging.getLogger(__name__)
_MISSING = object()


class _TurnIndex:
    """Turn ids of one thread, oldest first; a turn's index is its ordinal."""

    __slots__ = ("ids", "ordinal_of")

    def __init__(self, ids: list[str]) -> None:
        self.ids = ids
        self.ordinal_of = {turn_id: n for n, turn_id in enumerate(ids)}


class _Emitter:
    """Serialises a run's events and keeps a failing listener from stopping the run."""

    def __init__(self, target: Callable[[], Emit | None]) -> None:
        self._target = target
        self._lock = threading.Lock()

    def __call__(self, event: dict[str, Any]) -> None:
        check_event("codex", event)
        emit = self._target()
        if emit is None:
            return
        with self._lock:
            try:
                emit(event)
            except Exception:
                pass


class _Pending:
    __slots__ = ("request_id", "server_id", "generation", "method", "params", "public")

    def __init__(self, request_id: str, server_id: Any, generation: int, method: str,
                 params: dict[str, Any], public: dict[str, Any]) -> None:
        self.request_id, self.server_id, self.generation = request_id, server_id, generation
        self.method, self.params, self.public = method, params, public


class _Run:
    def __init__(self, run_id: str, emit: Callable[[], Emit | None], kind: str = "turn") -> None:
        self.run_id = run_id
        self.kind = kind  # "turn" | "compact" | "ambient"
        self.admitted = True  # False while a new turn still waits for the current sign-in
        self.cua_checked = False  # whether this chat was told that it runs without computer use (cua_launch)
        self.first_words = ""  # said once in a new chat: what the person's own Codex settings open
        self.history_unavailable = False
        self.emit = _Emitter(emit)
        self.thread_id = ""
        self.session_id = ""
        self.turn_id: str | None = None
        self.generation = 0
        self.inbox: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self.stream: ThreadStream | None = None
        self.state = "queued"
        self.pending: dict[str, _Pending] = {}
        self.interrupt_requested = False
        self.compact_done = False
        self.stop_reason: str | None = None
        self.last_error: dict[str, Any] | None = None  # what Codex said it cannot go on with, until its turn ends
        self.error_code: str | None = None  # why the turn failed, where Codex names a reason that waiting does not cure
        self.interrupt_at = 0.0
        self.out_of_reach = False  # Codex still runs, but nothing here could follow this turn or see its end
        self.stop_unproven = False  # it was stopped, and Codex may still work on it (version_loop.confirm_stop_event)
        self.sent_at = 0.0  # when turn/start went out: from here Codex may have the message
        self.confirm_by = 0.0
        self.turn_ready = threading.Event()
        self.lock = threading.RLock()
        self.last_activity = time.monotonic()
        self.context_before: int | None = None

    def unconfirmed(self) -> bool:
        """The message was sent, and nothing has said yet that Codex has it."""
        return bool(self.sent_at) and self.turn_id is None and not self.turn_ready.is_set()

    def phase(self, name: str, text: str = "") -> None:
        """What a starting turn is doing, while the chat has nothing else to show."""
        self.emit({"type": "run.phase", "sessionId": self.session_id, "runId": self.run_id,
                   "phase": {"eventType": name, "text": text, "since": now_iso()}})

    def set_state(self, state: str | None = None, error: str | None = None, code: str | None = None) -> None:
        with self.lock:
            pending = next(iter(self.pending.values())).public if self.pending else None
            if state is None:  # what the card in front of the person asks for
                state = "running" if pending is None else "waiting_input" if pending["kind"] == "question" else "waiting_approval"
            self.state = state
            event: dict[str, Any] = {"type": "run.state", "sessionId": self.session_id, "runId": self.run_id,
                                     "state": state, "pendingRequest": pending, "error": error}
            if getattr(self, "options_result", None):
                event.update(self.options_result)
            if self.stop_unproven:
                event["stopUnproven"] = True
            if code:
                event["code"] = code
            self.emit(event)


def lineage_config(run_id: str) -> dict:
    """Per-thread shell env (one key each, so config.toml's own shell_environment_policy.set stays): an agent CLI this
    chat starts from its shell reports in linked under it (neyvia_helpers), never as an unexplained outside session."""
    from ..neyvia_helpers import lineage_env
    return {"shell_environment_policy.set." + key: value for key, value in lineage_env(run_id).items()}


class CodexAdapter:
    app = "codex"
    local_only_reason = "Local-only is on. Turn it off in Settings to use Codex."
    hands_over = True  # model.may_hand_over

    def __init__(self, *, state_root: str | Path | None = None, command: Sequence[str] | None = None, trace: Callable[[str, dict[str, Any]], None] | None = None,
                 rpc_timeout: float = 30.0, idle_watchdog_seconds: float | None = None, list_ttl: float = 3.0,
                 device: dict[str, str] | None = None, detached: bool | None = None) -> None:
        self._command = list(command) if command else None
        self._history_readers = {}
        self.state_root = Path(state_root).resolve() if state_root is not None else None
        self._rpc_timeout = rpc_timeout
        self._watchdog = idle_watchdog_seconds
        self._list_ttl = list_ttl
        self._older_state: dict[bool, str] = {}     # by archived or not: what _all_threads left out last time
        self._older_reading: dict[bool, bool] = {}
        self._older_changes = 0
        self._device_override = device
        self._lock = threading.RLock()
        self._runs: dict[str, _Run] = {}
        self._thread_runs: dict[str, str] = {}
        self._last_runs: dict[str, str] = {}  # thread -> its last run that ended here
        self._threads: dict[str, dict[str, Any]] = {}
        self._unlisted: set[str] = set()
        self._contexts: dict[str, ContextUsage] = {}
        # (thread id, MCP server name) -> (startup status, Codex's error), from mcpServer/startupStatus/updated.
        self._mcp_startup: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()
        self._mcp_changed = threading.Condition()
        self._goals: dict[str, dict[str, Any]] = {}
        self._goal_expect: dict[str, tuple[str, float]] = {}
        self._stopped_unseen: set[str] = set()  # threads with a message stopped before Codex said it had it
        self._stopped_chats: set[str] = set()  # threads whose last turn the person stopped: their helpers start nothing more
        self._heard: set[str] = set()  # helpers whose news still comes in while the chat they work for has a turn
        self._access: dict[str, str | None] = {}  # thread -> the access Codex says it has ("": none of the listed); what is shown, never a permission
        self._ending: dict[str, list[_Run]] = {}  # thread -> turns Codex began while the end of the one before is told
        self._since: dict[str, str] = {}
        self._cache: dict[str, tuple[float, Any]] = {}
        self._model_load = threading.Lock()
        # Connector discovery can take longer than the entire provider-options request.
        self._integration_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codex-integrations")
        self._integration_request = None
        self._turn_cursors: OrderedDict[str, OrderedDict[int, str | None]] = OrderedDict()
        self._turn_indexes: OrderedDict[str, _TurnIndex] = OrderedDict()
        self._turn_items: OrderedDict[tuple[str, str, int, str | None], list[Item]] = OrderedDict()
        self._turn_items_count = 0
        # A turn kept while it was the newest one: the rollout size it was read at. It is read again once the rollout
        # has grown, since the app may still be writing it (2 Nov: a turn kept as "interrupted" hid 20 min of a reply).
        self._turn_sources: dict[tuple[str, str, int, str | None], int] = {}
        self._turn_fill = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codex-turn-cache")
        self._turn_filling: dict[tuple[str, str, int, str | None], Any] = {}  # key -> the background mapping under way
        # Completed items read straight from the rollout file (codex_rollout): another Codex process (the desktop
        # app, a CLI) can keep writing a chat our app-server holds as an older snapshot.
        self._rollout_reader = RolloutReader()
        self._viewed: OrderedDict[str, dict[str, Any]] = OrderedDict()  # rollout path -> where the pictures it viewed are
        self._viewed_lock = threading.Lock()
        self._rollout_pages: OrderedDict[tuple, bytes] = OrderedDict()
        self._rollout_pages_bytes = 0
        self._rollout_indexing: set[str] = set()  # threads whose first rollout index is being built in the background
        self._rollout_fill = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codex-rollout-index")
        self._transcript_issues: OrderedDict[str, str] = OrderedDict()
        self._sink: Emit | None = None
        self._plugin_index: dict[str, dict[str, Any]] = {}
        self._wedge_killed_at = 0.0
        self._stale_signin_at = float("-inf")
        self._stale_signin_waiting = False
        self._signin_lock = threading.Lock()
        self._started_signin: str | None = None  # what an app-server of this process alone was started with
        self.wedge_recoveries = 0
        # The real app-server runs detached so a service restart leaves its turns and their commands running
        # (codex_host); a stand-in command given by a caller keeps the plain stdio child unless asked.
        from . import codex_host
        if detached is None:
            detached = command is None and self.state_root is not None and codex_host.enabled()
        host = codex_host.CodexHost(self.state_root or Path.home()) if detached else None
        self._conn = AppServerConnection(
            self._server_command, on_notification=self._on_notification,
            on_server_request=self._on_server_request, on_lost=self._on_lost, trace=trace, host=host,
            idle_guard=lambda: bool(self._runs) or any(goal.get("status") == "active" for goal in tuple(self._goals.values())))

    # -- basics ------------------------------------------------------------

    @checked("providers.codex.available")
    def available(self) -> tuple[bool, str | None]:
        from ..local_network_policy import enabled
        if enabled():
            return False, self.local_only_reason
        if resolve_command(self._command):
            return True, None
        return False, "Codex is not installed on this computer. Set it up in Settings, Connections."

    def has_local_history(self) -> bool:
        from .codex_saved import history_folders
        return any(folder.is_dir() for folder in history_folders())

    def history_reader(self, *, local_only=False):
        from .codex_saved import SavedHistory
        with self._lock:
            if local_only not in self._history_readers:
                self._history_readers[local_only] = SavedHistory(self, local_only=local_only)
            return self._history_readers[local_only]

    def close(self) -> None:
        # A turn from before a restart may not be followed again yet: it works on all the same.
        self._conn.close(keep_server=self._conn.detached and self._works_unseen(timeout=2))

    def set_event_sink(self, emit: Emit | None) -> None:
        """Receive events that belong to no run Neyvia started (a goal's own turns, thread renames)."""
        self._sink = emit

    def _device(self) -> dict[str, str]:
        if self._device_override:
            return self._device_override
        from ..external_chat_inventory import _host
        return _host()

    def _thread_id(self, session_id: str) -> str:
        parts = str(session_id or "").split(":", 3)
        if len(parts) != 4 or parts[0] != "external" or parts[1] != "codex":
            raise CodexError("invalid_session", "Expected a Codex chat id.")
        if parts[2] != self._device()["deviceId"]:
            raise CodexError("invalid_session", "This Codex chat belongs to another device.")
        from urllib.parse import unquote
        thread_id = unquote(parts[3])
        if not thread_id or len(thread_id) > 200 or any(ch in thread_id for ch in "\\/\x00"):
            raise CodexError("invalid_session", "Invalid Codex thread id.")
        return thread_id

    def _sid(self, thread_id: str) -> str:
        return session_id_for(thread_id, self._device()["deviceId"])

    def _chat_place(self, thread_id: str, model: str | None) -> dict[str, Any]:
        """Which model a turn is with, for chat_sharing: Codex can also be set to a model server on this PC."""
        return {"app": "codex", "models": [model], "provider": str((self._threads.get(thread_id) or {}).get("modelProvider") or "")}

    @checked("providers.codex.wire")
    def _rpc(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        seconds = self._rpc_timeout if timeout is None else timeout
        try:
            try:
                return self._conn.request(method, params, timeout=seconds)
            except RpcTimeout as exc:
                # The optional app directory can time out while the local model and session APIs work.
                # Restarting the process here discards a healthy connection and repeats the slow read.
                if method == "app/list":
                    raise
                # A fresh app-server that has not answered yet is still starting (18 Oct: after a reboot the
                # first thread/list ran past 30 s; killing it twice restarted the slow start and Codex chats
                # would not open). Keep it and say so; the next request finds it warm.
                if self._conn.warming(WEDGE_WARMUP_SECONDS):
                    raise CodexError("app_server_starting", "Codex is still starting up on this PC. Its chats open in a moment.") from exc
                # A live app-server that stops answering while no turn is running is wedged (seen 14 Oct:
                # alive for hours, every model/list and thread/start timing out). Drop it so the next
                # request starts a fresh one, and repeat this request once when repeating is harmless.
                if not self._recover_wedged(method) or method not in WEDGE_RETRY_METHODS:
                    raise
                return self._conn.request(method, params, timeout=seconds)
        except RpcError as exc:
            if method == "thread/turns/list":
                message = exc.raw_message.lower()
                if "is not materialized yet" in message:
                    return {"data": [], "nextCursor": None}
                if "paginated_threads is not supported" in message:
                    return self._legacy_turn_page(params or {})
            # A writer can acquire the lock between preflight and resume. Translate
            # this race too, including compact/goal paths; never expose JSON-RPC.
            if "server is draining" in exc.raw_message.lower():
                if method in DRAIN_RETRY_METHODS:
                    log.warning("codex app-server is shutting down and refused %s; replacing it", method)
                    if self._conn.replace_draining(DRAIN_GRACE_SECONDS):
                        self._drop_cache("live", "threads")
                        return self._conn.request(method, params, timeout=seconds)
                raise CodexError("app_server_restarting", "Codex is restarting on this PC. Try again in a minute.") from exc
            if "already has an active writer" in exc.raw_message.lower():
                thread = self._threads.get(str((params or {}).get("threadId")), {})
                owner = self._owner_of(thread)
                raise CodexError("session_live_elsewhere", self._writer_reason(owner), owner=owner) from exc
            raise

    def _legacy_turn_page(self, params: dict[str, Any]) -> dict[str, Any]:
        """Legacy Codex threads expose turns through thread/read, not the paged endpoint."""
        thread_id = str(params.get("threadId") or "")
        def load():
            result = self._rpc("thread/read", {"threadId": thread_id, "includeTurns": True})
            turns = (result.get("thread") or {}).get("turns")
            if not isinstance(turns, list):
                raise CodexError("history_unavailable", "Codex did not return this chat’s saved messages. Try again.")
            return turns
        turns = list(self._cached("legacy-turns:" + thread_id, LIVE_TTL, load))
        if params.get("sortDirection", "desc") == "desc":
            turns.reverse()
        cursor = str(params.get("cursor") or "legacy-turns:0")
        if not cursor.startswith("legacy-turns:") or not cursor[13:].isdigit():
            raise CodexError("invalid_cursor", "This chat’s history changed. Open it again.")
        offset, limit = int(cursor[13:]), max(1, min(int(params.get("limit") or 100), 100))
        page = turns[offset:offset + limit]
        if params.get("itemsView") == "notLoaded":
            page = [{**turn, "items": []} for turn in page]
        following = offset + len(page)
        return {"data": page, "nextCursor": f"legacy-turns:{following}" if following < len(turns) else None}

    @checked("providers.codex.wedge")
    def _recover_wedged(self, method: str) -> bool:
        """Kill an app-server that is alive but silent, when no turn could be hurt by it. True when killed."""
        now = time.monotonic()
        with self._lock:
            # Any run past thread start counts, turn id or not: turn/start is in flight before its id is known.
            busy = any(run.state in ("running", "waiting_approval", "waiting_input") for run in self._runs.values())
            if busy or not self._conn.alive or now - self._wedge_killed_at < WEDGE_KILL_COOLDOWN_SECONDS:
                return False
            self._wedge_killed_at = now
            self.wedge_recoveries += 1
        log.warning("codex app-server answered nothing to %s while idle; restarting it (recovery %d)", method, self.wedge_recoveries)
        self._conn.kill()
        self._drop_cache("live", "threads", "models")
        return True

    def _restart_for_stale_signin(self, message: str, run: _Run) -> str | None:
        """What to tell the person when Codex's sign-in was rotated by another Codex: this app-server restarts as soon
        as no chat works on it. None for any other error."""
        lowered = message.casefold()
        if not any(marker in lowered for marker in STALE_SIGNIN_MARKERS):
            return None
        # Restart only when the sign-in file changed after this server started: the Codex app or a fresh
        # `codex login` wrote a newer token. An unchanged file means the sign-in itself is dead; say so.
        host = getattr(self._conn, "_host", None)
        started = float((getattr(host, "record", None) or {}).get("startedAt") or 0.0)
        try:
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            newer = (home / "auth.json").stat().st_mtime > started if started else True
        except OSError:
            newer = False
        if not newer:
            return None
        with self._lock:
            if time.monotonic() - self._stale_signin_at < STALE_SIGNIN_COOLDOWN_SECONDS:
                return STALE_SIGNIN_MESSAGE  # already restarted for this; the new server reads the current auth.json
            others = any(other is not run for other in self._runs.values())
        self._restart_soon("holds a used refresh token")
        return STALE_SIGNIN_WAITING_MESSAGE if others else STALE_SIGNIN_MESSAGE

    def _restart_soon(self, why: str) -> None:
        with self._lock:
            if self._stale_signin_waiting:
                return
            self._stale_signin_waiting = True
        threading.Thread(target=self._restart_when_idle, args=(why,), daemon=True, name="codex-restart-when-idle").start()

    def _restart_when_idle(self, why: str) -> None:
        """Restart the app-server once every running turn has ended: a restart ends the turns of all chats."""
        pause = 0.5
        try:
            while self._conn.alive:
                time.sleep(pause)
                with self._signin_lock:  # no turn starts between the look and the end
                    if self._runs:
                        continue
                    if self._works_unseen():
                        pause = 2.0
                        continue
                    self._stale_signin_at = time.monotonic()
                    log.warning("codex app-server %s; restarting it now that no turn runs", why)
                    self._end_server()
                return
        finally:
            self._stale_signin_waiting = False

    def _works_unseen(self, *, timeout: float = 10.0, but: str | None = None) -> bool:
        """Whether Codex works on a turn, also one this process does not follow (yet): a detached app-server goes on with the
        turns of before a restart, and Neyvia finds them again one after the other. No answer is no permission to end it."""
        if not self._conn.alive:
            return False
        try:
            page = self._conn.request("thread/list", {"limit": LIST_PAGE, "sortKey": "updated_at", "sortDirection": "desc",
                                                      "useStateDbOnly": True}, timeout=timeout)
        except ConnectionLost:
            return False
        except CodexError:
            return self._conn.alive
        rows = page.get("data") if isinstance(page, dict) else None
        return any(status_from_thread(row.get("status")) in ("working", "waiting_approval", "waiting_input")
                   for row in rows or [] if isinstance(row, dict) and row.get("id") != but)

    def _end_server(self) -> None:
        """End the app-server; the next request starts another. Chats with a goal are opened there again, or it would stop."""
        self._conn.kill()
        self._drop_cache("live", "threads", "models", "auth", "config")
        goals = [thread_id for thread_id, goal in tuple(self._goals.items()) if goal.get("status") == "active"]
        if goals:
            threading.Thread(target=self._load_again, args=(goals,), daemon=True, name="codex-goals-again").start()

    def _server_command(self) -> list[str] | None:
        from .codex_host import signin_identity
        self._started_signin = signin_identity()
        return resolve_command(self._command)

    def _signin_is_older(self) -> bool:
        """The running app-server still has another sign-in than Codex's own file: it reads that only when it starts
        (measured on codex-cli 0.180: new chats too went on with the earlier account, also after signing out)."""
        from .codex_host import signin_identity
        host = getattr(self._conn, "_host", None)
        has = (getattr(host, "record", None) or {}).get("signIn") if host is not None else self._started_signin
        return bool(has) and signin_identity() not in (None, has)

    def _start_with_current_signin(self, run: _Run, start: Callable[[], int], *, helper: bool = False) -> int:
        """Codex for a new turn (its generation). A changed sign-in counts from this turn on: Codex starts again for it, but
        never under a turn that is working; a helper of such a turn goes on with it."""
        until, told = None, False
        while True:
            with self._signin_lock:  # one turn at a time looks and restarts, so none starts in between unseen
                generation = start()  # first, so that a server from before a restart is known too
                older = self._signin_is_older()
                working = older and self._works(run)
                if not older or helper and working:
                    run.admitted = True
                    return generation
                if not working:
                    self._end_for_signin()
                    run.admitted = True
                    return start()
            until = until or time.monotonic() + SIGNIN_WAIT_SECONDS
            if run.interrupt_requested:
                raise CodexError("turn_stopped", "Stopped before Codex started the turn.")
            if time.monotonic() > until:
                raise CodexError("signin_changed", SIGNIN_BUSY)
            if not told:
                told = True
                run.phase("turn.retry", SIGNIN_WAITING)
            time.sleep(0.25)

    def _use_current_signin(self) -> None:
        """For what is asked outside a turn: Codex starts again for a changed sign-in, unless it works on something."""
        with self._signin_lock:
            self._conn.ensure_started()
            if self._signin_is_older() and not self._works():
                self._end_for_signin()

    def _renew_for_goal(self, run: _Run) -> bool:
        """A goal starts its next turn by itself, so a changed sign-in counts from there, as it does for a message. Codex
        may have begun that turn already: it is a moment old and goes on in the Codex that starts now."""
        try:
            with self._signin_lock:
                if not self._signin_is_older():
                    return False
                with self._lock:
                    if any(other.admitted and (other.thread_id != run.thread_id or other.kind != "ambient") for other in self._runs.values()):
                        return False  # at the end of a later turn of the goal
                if self._works_unseen(but=run.thread_id):
                    return False
                self._end_for_signin()
                return True
        except Exception:  # noqa: BLE001 - the goal goes on as it is
            log.warning("the goal of %s goes on with the sign-in from before", run.thread_id, exc_info=True)
            return False

    def _works(self, run: _Run | None = None) -> bool:
        """Whether Codex works on any turn but ``run``."""
        with self._lock:
            if any(other.admitted for other in self._runs.values() if other is not run):
                return True
        return self._works_unseen()

    def _end_for_signin(self) -> None:
        log.warning("the Codex sign-in was changed; restarting the app-server so that the next turn uses it")
        self._end_server()

    def _load_again(self, threads: list[str]) -> None:
        for thread_id in threads:  # a goal goes on by itself once its chat is open again
            try:
                self._ensure_loaded(thread_id)
            except Exception:  # noqa: BLE001 - its next message opens it
                log.info("codex could not open %s again for its goal", thread_id, exc_info=True)

    def _after_wedge_restart(self, run: _Run) -> None:
        """A run whose start outlived a wedged app-server continues on the new one; the stale 'lost' mark is dropped."""
        if run.generation == self._conn.generation:
            return
        run.generation = self._conn.generation
        kept = []
        while True:
            try:
                entry = run.inbox.get_nowait()
            except queue.Empty:
                break
            if entry[0] != "lost":
                kept.append(entry)
        for entry in kept:
            run.inbox.put(entry)

    def _supports_fork(self) -> bool:
        # These paginated app-server versions ship thread/fork. Do not advertise
        # it for an unidentified/older server whose protocol we cannot establish.
        version = re.search(r"/(\d+)\.(\d+)\.(\d+)", str(self._conn.server_info.get("userAgent") or ""))
        return bool(version and tuple(map(int, version.groups())) >= (0, 153, 0))

    def _writer_reason(self, owner: str, *, working: bool = True) -> str:
        branch = " Or type /branch in the message box to continue in a new chat." if self._supports_fork() else ""
        if not working:
            return (f"This chat is open in {OWNER_LABELS[owner]}, which keeps it reserved even while it is idle. "
                    f"Close it there to continue from here; Neyvia will check again automatically.{branch}")
        return (f"This chat is working elsewhere in {OWNER_LABELS[owner]}. "
                f"Let it finish or close it there; Neyvia will check again automatically.{branch}")

    def _cached(self, key: str, ttl: float, produce: Callable[[], Any]) -> Any:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        value = produce()
        with self._lock:
            self._cache[key] = (time.monotonic(), value)
        return value

    def _drop_cache(self, *prefixes: str) -> None:
        with self._lock:
            for key in [k for k in self._cache if any(k.startswith(p) for p in prefixes)]:
                del self._cache[key]

    # -- listing -----------------------------------------------------------

    def _projects(self, *, fetch: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            hit = self._cache.get("projects")
        # Project names are decoration: never start or wait on the process for them.
        if hit and (time.monotonic() - hit[0] < 30.0 or not fetch or not self._conn.alive):
            return hit[1]
        if not fetch or not self._conn.alive:
            return []
        found: list[dict[str, Any]] = []
        cursor = None
        try:
            for _ in range(10):
                params: dict[str, Any] = {"limit": 100}
                if cursor:
                    params["cursor"] = cursor
                page = self._rpc("project/list", params)
                found += [p for p in page.get("data") or [] if isinstance(p, dict)]
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        except CodexError:
            return hit[1] if hit else []
        with self._lock:
            self._cache["projects"] = (time.monotonic(), found)
        return found

    def _list_threads(self, *, archived: bool, cap: int | None) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            threads: list[dict[str, Any]] = []
            cursor = None
            cursors: set[str] = set()
            while cap is None or len(threads) < cap:
                # useStateDbOnly skips the rollout scan; without it one page of 100 took ~30 s.
                params: dict[str, Any] = {"limit": LIST_PAGE if cap is None else min(LIST_PAGE, cap - len(threads)), "sortKey": "updated_at",
                                          "sortDirection": "desc", "useStateDbOnly": True}
                if archived:
                    params["archived"] = True
                if cursor:
                    params["cursor"] = cursor
                page = self._rpc("thread/list", params)
                threads += [t for t in page.get("data") or [] if isinstance(t, dict) and t.get("id") and isinstance(t["id"], str)]
                cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
                if not cursor or not page.get("data"):
                    break
                if cursor in cursors:
                    raise CodexError("inventory_paging_failed", "Codex inventory paging did not advance.")
                cursors.add(cursor)
            return threads
        threads = self._cached(f"threads:{archived}:{cap}", self._list_ttl if cap is None or cap > LIVE_RECENT else LIVE_TTL, load)
        with self._lock:
            for thread in threads:
                self._threads[str(thread["id"])] = thread
        return threads

    def _all_threads(self, *, archived: bool) -> list[dict[str, Any]]:
        """Every chat, newest first. The newest ones are asked for each time. The older ones rarely change and take a
        request per hundred, so they come from one full reading, renewed in the background; until the first has ended
        ``older_chats`` says so."""
        newest = LIST_NEWEST_ARCHIVED if archived else LIST_NEWEST
        threads = self._list_threads(archived=archived, cap=newest)
        if len(threads) < newest:
            self._older_state[archived] = ""
            return threads
        with self._lock:
            hit = self._cache.get(f"older:{archived}")
            due = hit is None or time.monotonic() - hit[0] >= LIST_OLDER_TTL
            start = due and not self._older_reading.get(archived)
            if start:
                self._older_reading[archived] = True
        if start:
            threading.Thread(target=self._read_older, args=(archived,), name="codex-older-chats", daemon=True).start()
        if hit is None:
            self._older_state[archived] = self._older_state.get(archived) or "loading"
            return threads
        self._older_state[archived] = ""
        known = {str(thread["id"]) for thread in threads}
        return threads + [thread for thread in hit[1] if str(thread["id"]) not in known]

    def _read_older(self, archived: bool) -> None:
        try:
            for _ in range(3):
                changes = self._older_changes
                found = self._list_threads(archived=archived, cap=None)
                if changes == self._older_changes:  # else a chat was renamed or archived meanwhile: read once more
                    break
                self._drop_cache("threads")
            with self._lock:
                self._cache[f"older:{archived}"] = (time.monotonic(), found)
        except Exception as exc:  # noqa: BLE001 - the newest chats are listed; the next list tries again and says it meanwhile
            self._older_state[archived] = "unread"
            log.warning("Codex's older chats could not be read: %s", type(exc).__name__)
        finally:
            with self._lock:
                self._older_reading[archived] = False

    def _older_changed(self, thread_id: str, *, archived: bool | None = None, name: str = "") -> None:
        """What was just done to a chat shows at once, also when it is one of the older ones."""
        with self._lock:
            self._older_changes += 1
            held = {flag: self._cache[f"older:{flag}"] for flag in (False, True) if f"older:{flag}" in self._cache}
            for flag, (at, threads) in held.items():
                rows = [{**thread, "name": name} if name and thread["id"] == thread_id else thread for thread in threads
                        if archived in (None, flag) or thread["id"] != thread_id]
                if archived is flag and not any(thread["id"] == thread_id for thread in rows):
                    rows += [thread for thread in held.get(not flag, (0, []))[1] if thread["id"] == thread_id]
                self._cache[f"older:{flag}"] = (at, rows)

    @property
    def older_chats(self) -> str:
        """Whether the last list left older chats out: "" (none), "loading" or "unread" (the reading of them failed)."""
        return next((state for state in self._older_state.values() if state), "")

    def older_summary(self, session_id: str) -> SessionSummary:
        """One chat by its id, for a chat the list does not have (yet)."""
        return self._live_summary(self._thread_meta(self._thread_id(session_id)))

    @checked("providers.codex.summary")
    def _summary(self, thread: dict[str, Any], *, archived: bool = False, live: dict[str, tuple[str, str | None]] | None = None,
                 since: str | None = None, fetch: bool = True) -> SessionSummary:
        available, reason = self._cached("available", 30.0, self.available)
        summary = summarize_thread(thread, device=self._device(), projects=self._projects(fetch=fetch),
                                   available=available, reason=reason, archived=archived)
        from .codex_activity import activity_times
        from .seen import _epoch
        activity, summary.last_user_at, summary.last_assistant_at = activity_times(thread)
        if (_epoch(activity) or 0) > (_epoch(summary.updated_at) or 0):
            summary.updated_at = activity
        entry = (live or {}).get(summary.id)
        if entry:
            summary.status, summary.live_owner = entry[0], entry[1]  # type: ignore[assignment]
            summary.status_since = since or self._since.get(summary.id)
        if summary.capabilities.continue_session:
            summary.capabilities.fork = self._supports_fork()
            if summary.live_owner in ("app", "cli"):
                # Owned elsewhere, writing or not: a competing turn would be refused by the lock either way.
                summary.capabilities.continue_session = False
                summary.capabilities.compact = False
                summary.capabilities.goal = False
                summary.capabilities.steer = False
                summary.capabilities.stop = False
                summary.capabilities.reason = self._writer_reason(summary.live_owner, working=summary.status != "idle")
                if summary.live_owner == "app":
                    from .codex_desktop import endpoints
                    summary.capabilities.message_owner = bool(endpoints())
                    summary.capabilities.reclaim = sys.platform == "darwin" and summary.status == "idle"
        if summary.archived:
            summary.status, summary.live_owner = "idle", None
            summary.capabilities = Capabilities(reason="This chat is archived in Codex. Unarchive it there to continue it.")
        with self._lock:
            issue = self._transcript_issues.get(str(thread["id"]))
        if issue:
            # The rollout moved or vanished: say so instead of serving a frozen snapshot as current.
            summary.status, summary.live_owner = "unknown", None
            summary.capabilities = Capabilities(reason=issue)
        return summary

    def deliver_to_owner(self, session_id: str, message: str, *, request_id: str) -> dict[str, Any]:
        """Send through the native app; never resume its writer on ours."""
        from .codex_desktop import send
        thread_id = self._thread_id(session_id)
        thread = self._thread_meta(thread_id)
        if not self._elsewhere(thread) or self._owner_of(thread) != "app":
            raise CodexError("desktop_owner_changed", "This chat's owner changed. Nothing was sent; refresh before retrying.")
        # The app-tool call names its *caller's* turn. Passing the destination's own latest turn made a send while that
        # chat was working read as the chat messaging itself from inside its running turn, which the desktop refuses
        # (8 Dec: every send to Paul's busy Astra chat failed as "unconfirmed"; the same send with a fresh caller turn
        # was accepted in 0.1 s). Neyvia is its own caller, so it uses a fresh turn id per send.
        import uuid
        return send(thread_id, "neyvia-" + uuid.uuid4().hex, message, request_id)

    def reclaim(self, session_id: str) -> dict[str, Any]:
        from .codex_reclaim import release
        result = release(self, self._thread_meta(self._thread_id(session_id)))
        if result.get("released"):
            self._drop_cache("live")
        return result

    @checked("providers.codex.list")
    def list_sessions(self, *, include_archived: bool = False) -> list[SessionSummary]:
        threads = self._all_threads(archived=False)
        live = self._live()
        from .codex_activity import owned_backing, backing_owners
        owned = backing_owners(self.state_root)
        # A rollout Codex moved into its archive folders is archived even while a cached list still shows it.
        rows: list[SessionSummary] = []

        def add(thread: dict[str, Any], archived: bool | None = None) -> None:
            try:
                if not owned_backing(thread, owned):
                    rows.append(self._summary(thread, archived=self._is_archived(thread) if archived is None else archived,
                                              live=live if archived is None else None))
            except CodexError:
                raise  # Codex itself does not answer: that is about every chat
            except Exception as exc:  # one chat Codex saved in a way Neyvia cannot read must not hide the others
                if thread["id"] not in self._unlisted:
                    self._unlisted.add(thread["id"])
                    log.warning("Codex chat %s is not listed: %s", thread["id"], type(exc).__name__)

        for thread in threads:
            add(thread)
        if not include_archived:
            rows = [row for row in rows if not row.archived]
        if include_archived:
            for thread in self._all_threads(archived=True):
                add(thread, True)
            rows = list({row.id: row for row in rows}.values())
        from .seen import _epoch
        rows.sort(key=lambda row: _epoch(row.updated_at) or 0, reverse=True)
        return rows

    # -- live status -------------------------------------------------------

    def _owner_of(self, thread: dict[str, Any]) -> str:
        return "cli" if thread.get("source") in ("cli", "exec") else "app"

    def _ours(self) -> dict[str, tuple[str, str | None]]:
        with self._lock:
            runs = [(run.thread_id, run.state) for run in self._runs.values() if run.thread_id]
        status = {"running": "working", "queued": "working", "waiting_approval": "waiting_approval", "waiting_input": "waiting_input"}
        return {self._sid(tid): (status.get(state, "working"), "neyvia") for tid, state in runs if state in status}

    @checked("providers.codex.writer")
    def _elsewhere(self, thread: dict[str, Any]) -> dict[str, Any] | None:
        """Distinguish this app-server's loaded threads from external writers."""
        return foreign_writer(thread, owner=self._owner_of(thread), own_pid=getattr(self._conn, "pid", None))

    @staticmethod
    @checked("providers.codex.owned-idle")
    def _owned_state(found: dict[str, Any]) -> str:
        return "working" if found.get("working", True) else "idle"

    def _live(self) -> dict[str, tuple[str, str | None]]:
        def compute() -> dict[str, tuple[str, str | None]]:
            elsewhere: dict[str, tuple[str, str | None]] = {}
            since: dict[str, str] = {}
            # A failed observation is unavailable, never an empty running inventory.
            recent = self._list_threads(archived=False, cap=LIVE_RECENT)
            for thread in recent:
                from .codex_items import status_from_thread
                loaded = status_from_thread(thread.get("status"))
                if loaded in {"working", "waiting_input", "waiting_approval"}:
                    elsewhere[self._sid(str(thread["id"]))] = (loaded, "neyvia")
                found = self._elsewhere(thread)
                if found:
                    sid = self._sid(str(thread["id"]))
                    elsewhere[sid] = (self._owned_state(found), self._owner_of(thread))
                    if found.get("since"):
                        since[sid] = found["since"]
            with self._lock:
                self._since = since
            return elsewhere
        # What another process is doing is cached ~2 s; what Neyvia itself is running is always current.
        return {**self._cached("live", LIVE_TTL, compute), **self._ours()}

    @checked("providers.codex.live")
    def live_status(self) -> dict[str, tuple[SessionStatus, LiveOwner | None]]:
        return self._live()  # type: ignore[return-value]

    def running_sessions(self) -> list[SessionSummary]:
        """Every current writer, even when its chat falls outside the sidebar history.

        Modern Codex exposes OS writer locks, so discovery needs no rollout scan.
        Legacy stores use complete RPC history pages and the existing activity probe.
        Neither path attaches to, resumes, or starts an externally owned thread.
        """
        directory = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "thread-writer-locks"
        live = self._ours()
        threads: dict[str, dict[str, Any]] = {}
        if directory.is_dir():
            candidates = {path.stem for path in directory.glob("*.lock")
                          if active_writer(path.stem, None) is True}
            candidates.update(self._thread_id(sid) for sid in live)
            for thread_id in candidates:
                threads[thread_id] = self._thread_meta(thread_id)
        else:
            for thread in self._list_threads(archived=False, cap=None):
                threads[str(thread["id"])] = thread
        found = []
        from .codex_activity import owned_backing, backing_owners
        owned = backing_owners(self.state_root)
        for thread in threads.values():
            if owned_backing(thread, owned):
                continue
            sid = self._sid(str(thread["id"]))
            owner = self._elsewhere(thread)
            from .codex_items import status_from_thread
            loaded = status_from_thread(thread.get("status"))
            if loaded in {"working", "waiting_input", "waiting_approval"}:
                live.setdefault(sid, (loaded, "neyvia"))
            if owner and owner.get("working", True):
                live.setdefault(sid, ("working", owner["owner"]))
            # A thread the app merely keeps open (lock held, no turn in the rollout) is not running.
            if sid in live and live[sid][0] != "idle":
                found.append(self._summary(thread, live=live, since=(owner or {}).get("since")))
        return found

    # -- reading -----------------------------------------------------------

    @checked("providers.codex.thread")
    def _thread_meta(self, thread_id: str) -> dict[str, Any]:
        try:
            result = self._rpc("thread/read", {"threadId": thread_id, "includeTurns": False})
        except RpcError as exc:
            if re.search(r"not loaded|not found|no rollout|invalid thread id|unknown thread|does not exist", exc.raw_message, re.I):
                raise CodexError("session_not_found", "Codex has no chat with this id on this device.") from exc
            raise
        thread = result.get("thread") if isinstance(result, dict) else None
        if not isinstance(thread, dict) or str(thread.get("id") or "") != thread_id:
            raise CodexError("session_not_found", "Codex has no chat with this id on this device.")
        with self._lock:
            self._threads[thread_id] = thread
        return thread

    def _remember_cursor(self, thread_id: str, ordinal: int, cursor: str | None) -> None:
        """Remember the cursor that fetches the turn with this ordinal (None: the newest turn)."""
        if ordinal < 0:
            return
        with self._lock:
            table = self._turn_cursors.setdefault(thread_id, OrderedDict())
            self._turn_cursors.move_to_end(thread_id)
            table[ordinal] = cursor
            while len(table) > 2000:
                table.popitem(last=False)
            while len(self._turn_cursors) > 40:
                self._turn_cursors.popitem(last=False)

    def _index_turns(self, thread_id: str, *, force: bool = False) -> _TurnIndex:
        """Every turn id of the thread, oldest first. Metadata only, so a long thread costs a few small requests.

        A turn's ordinal (its position in this list) is what makes seq stable. The list is
        reused while the newest turn is unchanged.
        """
        with self._lock:
            cached = self._turn_indexes.get(thread_id)
        if cached is not None and not force:
            head = self._rpc("thread/turns/list", {"threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "notLoaded"})
            data = [t for t in head.get("data") or [] if isinstance(t, dict)]
            newest = str(data[0].get("id")) if data else None
            if newest == (cached.ids[-1] if cached.ids else None):
                return cached
        newest_first: list[str] = []
        boundaries: dict[int, str] = {}
        cursor: str | None = None
        for _ in range(MAX_INDEX_PAGES):
            params: dict[str, Any] = {"threadId": thread_id, "limit": 100, "sortDirection": "desc", "itemsView": "notLoaded"}
            if cursor:
                params["cursor"] = cursor
            page = self._rpc("thread/turns/list", params, timeout=60)
            data = [t for t in page.get("data") or [] if isinstance(t, dict)]
            newest_first += [str(t.get("id")) for t in data]
            cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
            if not data or not cursor:
                break
            boundaries[len(newest_first)] = cursor  # fetches the turn at this distance from the newest
        index = _TurnIndex(newest_first[::-1])
        total = len(index.ids)
        self._remember_cursor(thread_id, total - 1, None)
        for distance, boundary in boundaries.items():
            self._remember_cursor(thread_id, total - 1 - distance, boundary)
        with self._lock:
            self._turn_indexes[thread_id] = index
            self._turn_indexes.move_to_end(thread_id)
            while len(self._turn_indexes) > 40:
                self._turn_indexes.popitem(last=False)
        return index

    def _ordinal_of_turn(self, thread_id: str, turn_id: str, *, fetch: bool) -> int:
        """Ordinal of a turn; a turn not persisted yet (the one starting now) is the next one."""
        try:
            index = self._index_turns(thread_id) if fetch else self._turn_indexes.get(thread_id)
        except CodexError:
            index = self._turn_indexes.get(thread_id)
        if index is None:
            return 0
        found = index.ordinal_of.get(turn_id)
        return found if found is not None else len(index.ids)

    def _cursor_at(self, thread_id: str, target: int, total: int) -> str | None:
        """Cursor that fetches the turn with ordinal ``target``, walking down from the nearest one known."""
        with self._lock:
            table = dict(self._turn_cursors.get(thread_id, {}))
        if target >= total - 1:
            return None
        if target in table:
            return table[target]
        ordinal = min((o for o in table if o > target), default=total - 1)
        cursor = table.get(ordinal)
        while ordinal > target:
            page = self._rpc("thread/turns/list", {"threadId": thread_id, "limit": 1, "sortDirection": "desc",
                                                   "itemsView": "notLoaded", **({"cursor": cursor} if cursor else {})}, timeout=60)
            following = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
            ordinal -= 1
            if not following and ordinal > target:
                raise CodexError("thread_changed", "This chat changed while it was being read. Try again.")
            cursor = following
            self._remember_cursor(thread_id, ordinal, following)
        return cursor

    def _load_turns(self, thread_id: str, cwd: str | None, limit: int, before_seq: int | None,
                    stop_ordinal: int | None, rollouts: Mapping[str, dict] | None = None) -> tuple[list[Item], bool, int | None]:
        """Whole turns newest-first, one request each so every turn has a resumable cursor.

        ``rollouts``: the chat's turns read from its rollout file (turn id -> turn), preferred over the app-server's
        copy, which can be an older snapshot. Returns (items oldest-first, has_earlier, ordinal of the newest turn).
        """
        for attempt in range(2):
            rpc_index = self._index_turns(thread_id, force=attempt > 0)
            # A loaded app-server can miss both additions to a turn and whole new turns written by the Codex app.
            # Durable rollout order supplies the missing ids (read once, not one SQLite lookup per RPC id).
            ids = list(rpc_index.ids)
            rollout_ids = dict.fromkeys(rollouts) if rollouts is not None else {}
            ids.extend(tid for tid in rollout_ids if tid not in rpc_index.ordinal_of)
            version = getattr(rollouts, "version", None) if rollout_ids and all(tid in rollout_ids for tid in ids) else None
            cache_key = (thread_id, cwd, limit, before_seq, stop_ordinal, tuple(ids), version)
            if version is not None:
                with self._lock:
                    saved = self._rollout_pages.get(cache_key)
                    if saved is not None:
                        self._rollout_pages.move_to_end(cache_key)
                if saved is not None:
                    # Bytes are produced here only; never unpickle provider input. A fresh object keeps caller
                    # annotations out of cached pages.
                    return pickle.loads(zlib.decompress(saved))
            found = self._read_turns(thread_id, cwd, limit, before_seq, stop_ordinal, _TurnIndex(ids),
                                     rollouts=rollouts, rpc_index=rpc_index)
            if found is not None:
                if version is not None:
                    self._keep_rollout_page(cache_key, found, stop_ordinal, before_seq)
                return found
        raise CodexError("thread_changed", "This chat changed while it was being read. Try again.")

    def _keep_rollout_page(self, cache_key: tuple, found: tuple[list[Item], bool, int | None],
                           stop_ordinal: int | None, before_seq: int | None) -> None:
        saved = zlib.compress(pickle.dumps(found, protocol=pickle.HIGHEST_PROTOCOL), level=1)
        if len(saved) > ROLLOUT_PAGE_CACHE_BYTES:
            return
        with self._lock:
            previous = self._rollout_pages.pop(cache_key, b"")
            self._rollout_pages_bytes += len(saved) - len(previous)
            self._rollout_pages[cache_key] = saved
            # A first-open page wholly inside the newest turn is also the next incremental poll's page. Keep one
            # bytes object, counted conservatively for both keys.
            if stop_ordinal is None and before_seq is None and found[0] and ordinal_from_seq(found[0][0].seq) == found[2]:
                poll_key = (*cache_key[:4], found[2], *cache_key[5:])
                previous = self._rollout_pages.pop(poll_key, b"")
                self._rollout_pages[poll_key] = saved
                self._rollout_pages_bytes += len(saved) - len(previous)
            while self._rollout_pages_bytes > ROLLOUT_PAGE_CACHE_BYTES and self._rollout_pages:
                _, dropped = self._rollout_pages.popitem(last=False)
                self._rollout_pages_bytes -= len(dropped)

    def _durable_turns(self, thread: dict[str, Any]) -> Mapping[str, dict] | dict:
        """The chat's turns from its rollout file, or {} while a big rollout's first index is built in the background.

        Raises RolloutUnavailable when the rollout moved and cannot be found again."""
        thread_id, path = str(thread.get("id") or ""), thread.get("path")
        if not isinstance(path, str) or not path:
            return {}
        with self._lock:
            if thread_id in self._rollout_indexing:
                return {}
        if not self._rollout_reader.indexed(path, thread_id):
            size = _rollout_size(path)
            if size is None:
                # Not written yet (a new chat), or moved before Neyvia ever indexed it: the app-server's copy serves.
                return {}
            if size > ROLLOUT_INLINE_INDEX_BYTES:
                with self._lock:
                    self._rollout_indexing.add(thread_id)

                def build() -> None:
                    try:
                        self._rollout_reader.turns(path, thread_id)
                    except Exception:  # noqa: BLE001 - the app-server path keeps serving; the next read tries again
                        log.warning("could not index the rollout of %s", thread_id, exc_info=True)
                    finally:
                        with self._lock:
                            self._rollout_indexing.discard(thread_id)
                self._rollout_fill.submit(build)
                return {}
        return self._rollout_reader.turns(path, thread_id)

    def _cached_turn(self, key: tuple[str, str, int, str | None], source: int | None = None) -> list[Item] | None:
        """A kept turn; one kept as the newest turn only while the rollout is still the size it was read at."""
        with self._lock:
            found = self._turn_items.get(key)
            if found is not None and key in self._turn_sources and self._turn_sources[key] != source:
                self._turn_items.pop(key)
                self._turn_items_count -= len(found)
                self._turn_sources.pop(key, None)
                return None
            if found is not None:
                self._turn_items.move_to_end(key)
            return found

    def _keep_turn(self, key: tuple[str, str, int, str | None], items: list[Item], source: int | None = None) -> None:
        """Remember a finished turn's mapped items (bounded by item count, least recently read dropped first);
        ``source``: kept as the newest turn, valid while the rollout keeps this size."""
        if len(items) > TURN_CACHE_ITEMS:
            return
        with self._lock:
            old = self._turn_items.pop(key, None)
            self._turn_items_count -= len(old or ())
            self._turn_items[key] = items
            self._turn_items_count += len(items)
            if source is None:
                self._turn_sources.pop(key, None)
            else:
                self._turn_sources[key] = source
            while self._turn_items_count > TURN_CACHE_ITEMS and len(self._turn_items) > 1:
                dropped_key, dropped = self._turn_items.popitem(last=False)
                self._turn_items_count -= len(dropped)
                self._turn_sources.pop(dropped_key, None)

    def _fill_turn(self, key: tuple[str, str, int, str | None], turn: dict[str, Any], ordinals: dict[str, int],
                   cwd: str | None, source: int | None = None) -> None:
        try:
            self._keep_turn(key, map_turns([turn], ordinals, cwd=cwd), source)
        except Exception:  # noqa: BLE001 - the cache is an optimisation; the next read maps the turn itself
            log.warning("could not keep the mapped turn %s", key[1], exc_info=True)
        finally:
            with self._lock:
                self._turn_filling.pop(key, None)

    def _start_fill(self, key: tuple[str, str, int, str | None], turn: dict[str, Any], ordinals: dict[str, int],
                    cwd: str | None, source: int | None = None) -> None:
        with self._lock:
            if key in self._turn_filling:
                return
            self._turn_filling[key] = self._turn_fill.submit(self._fill_turn, key, turn, ordinals, cwd, source)

    def _cached_or_filling(self, key: tuple[str, str, int, str | None], source: int | None = None) -> list[Item] | None:
        """The cached turn, waiting for its background mapping when one is under way (a scroll up right after opening)."""
        found = self._cached_turn(key, source)
        if found is not None:
            return found
        with self._lock:
            filling = self._turn_filling.get(key)
        if filling is not None:
            try:
                filling.result(timeout=20)
            except Exception:  # noqa: BLE001 - fall back to reading the turn
                return None
            return self._cached_turn(key, source)
        return None

    def _read_turns(self, thread_id: str, cwd: str | None, limit: int, before_seq: int | None,
                    stop_ordinal: int | None, index: _TurnIndex, *, rollouts: Mapping[str, dict] | None = None,
                    rpc_index: _TurnIndex | None = None, saved_only: bool = False) -> tuple[list[Item], bool, int | None] | None:
        total = len(index.ids)
        if total == 0:
            return [], False, None
        ordinal = total - 1 if before_seq is None else min(ordinal_from_seq(before_seq), total - 1)
        path = self._threads.get(thread_id, {}).get("path")
        source = _rollout_size(path)
        cursor: Any = _LAZY
        chunks: list[list[Item]] = []
        count = 0
        more = False
        while ordinal >= 0:
            key = (thread_id, index.ids[ordinal], ordinal, cwd)
            newest = ordinal == total - 1
            durable = (rollouts or {}).get(index.ids[ordinal])
            partial_turn = False
            if durable:
                # Completed items from the rollout itself, with their own times; only an image the bounded decoder
                # left out is read back from the app-server, once per visible turn.
                rpc_content = None

                def restore_image(raw, turn_id=index.ids[ordinal]):
                    nonlocal rpc_content
                    if saved_only or not raw.get("_rolloutImageOmitted"):
                        return raw
                    if rpc_content is None:
                        rpc_content = self._rpc_user_images(thread_id, turn_id, rpc_index or index)
                    images = rpc_content.get(raw.get("id"), [])
                    content = list(raw["content"])
                    for position, number in raw["_rolloutImageOmitted"]:
                        if number < len(images):
                            content[position] = images[number]
                    return {**raw, "content": content}
                mapped, whole = map_turn_tail(durable, index.ordinal_of, cwd=cwd, need=limit - count,
                                              before_seq=before_seq, resolve_item=restore_image)
                partial_turn = not whole
            elif saved_only:
                raise RolloutUnavailable(UNAVAILABLE)
            else:
                mapped = self._cached_or_filling(key, source)
            following: Any = _LAZY
            if mapped is None:
                if cursor is _LAZY:
                    # Rollout-only turns come after the app-server's; its cursors count only its own turns.
                    rpc = rpc_index or index
                    cursor = self._cursor_at(thread_id, rpc.ordinal_of[index.ids[ordinal]], len(rpc.ids))
                params: dict[str, Any] = {"threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "full"}
                if cursor:
                    params["cursor"] = cursor
                page = self._rpc("thread/turns/list", params, timeout=120)
                data = [t for t in page.get("data") or [] if isinstance(t, dict)]
                if not data:
                    break
                turn = data[0]
                if str(turn.get("id")) != index.ids[ordinal]:
                    return None  # the thread changed under us; the caller re-indexes
                with self._lock:
                    locations = getattr(self, "_output_turns", None)
                    if locations is None:
                        self._output_turns = locations = OrderedDict()
                    for raw in turn.get("items") or []:
                        if isinstance(raw, dict) and raw.get("type") in {"commandExecution", "mcpToolCall", "dynamicToolCall", "functionCallOutput"}:
                            locations[(thread_id, str(raw.get("id")))] = str(turn["id"])
                    while len(locations) > 4096:
                        locations.popitem(last=False)
                following = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
                self._remember_cursor(thread_id, ordinal - 1, following)
                if newest and turn.get("status") == "interrupted":
                    # An app-server that does not run the turn rebuilds it from the rollout as stopped. Rows of this
                    # same turn written just now mean the app that runs it is still writing it: not stopped, not kept.
                    writing = rollout_latest_turn(path)
                    if (writing and writing["turnId"] == str(turn.get("id")) and not writing["ended"]
                            and writing["ageSeconds"] <= ROLLOUT_ACTIVE_SECONDS):
                        turn = {**turn, "status": "inProgress"}
                # The newest turn is kept with the rollout size it was read at, and not at all without one.
                keep = (source if newest else None, not newest or source is not None)
                finished = str(turn.get("status") or "") in FINISHED_TURN_STATES and keep[1]
                if before_seq is None and stop_ordinal is None:
                    # Only this page's rows are mapped now; a finished turn is mapped whole in the background
                    # so the next open and every scroll up inside it come from memory.
                    mapped, whole = map_turn_tail(turn, index.ordinal_of, cwd=cwd, need=limit - count)
                    partial_turn = not whole
                    if finished:
                        if whole:
                            self._keep_turn(key, mapped, keep[0])
                        else:
                            self._start_fill(key, turn, index.ordinal_of, cwd, keep[0])
                else:
                    mapped = map_turns([turn], index.ordinal_of, cwd=cwd)
                    if finished:
                        self._keep_turn(key, mapped, keep[0])
            if before_seq is not None and not durable:
                mapped = [item for item in mapped if item.seq < before_seq]
            chunks.append(mapped)
            count += len(mapped)
            if stop_ordinal is not None and ordinal <= stop_ordinal:
                break
            ordinal -= 1
            cursor = following
            more = partial_turn or (ordinal >= 0 and (following is _LAZY or following is not None))
            if not more or count >= limit:
                break
        items = [item for chunk in reversed(chunks) for item in chunk]
        if len(items) > limit:
            items, more = items[-limit:], True
        return items, more, total - 1

    def _rpc_user_images(self, thread_id: str, turn_id: str, index: _TurnIndex) -> dict[str, list]:
        """Recover full user images omitted by the bounded rollout decoder, once per visible turn."""
        if turn_id not in index.ordinal_of:
            return {}  # A stale RPC snapshot must not replace newer rollout messages.
        try:
            cursor = self._cursor_at(thread_id, index.ordinal_of[turn_id], len(index.ids))
            params = {"threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "full"}
            if cursor:
                params["cursor"] = cursor
            page = self._rpc("thread/turns/list", params, timeout=120)
        except CodexError:
            return {}  # The readable rollout summary remains available if RPC cannot answer.
        return {str(raw["id"]): [part for part in raw["content"] if isinstance(part, dict) and image_source(part)]
                for turn in page.get("data") or []
                if turn.get("id") == turn_id for raw in turn.get("items") or []
                if raw.get("type") == "userMessage" and raw.get("id") and media_refs_of_item(raw)}

    def _context(self, thread_id: str, thread: dict[str, Any]) -> ContextUsage:
        with self._lock:
            cached = self._contexts.get(thread_id)
        # While a run streams, its numbers are newest; otherwise the persisted ones are, since
        # the Codex app may have continued this chat since Neyvia last ran a turn in it.
        context = cached if cached is not None and self._run_for(thread_id) else None
        if context is None:
            context = context_from_rollout(thread.get("path")) or cached or ContextUsage()
        if context.auto_compact_tokens is None:
            context = ContextUsage(context.used_tokens, context.window_tokens, self._auto_compact_tokens(),
                                   context.source, context.updated_at)
        return context

    def _auto_compact_cached(self) -> int | None:
        with self._lock:
            hit = self._cache.get("auto-compact")
        return hit[1] if hit else None

    def _auto_compact_tokens(self) -> int | None:
        def load() -> int | None:
            try:
                config = self._rpc("config/read", {}).get("config") or {}
            except CodexError:
                return None
            value = config.get("model_auto_compact_token_limit")
            return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
        return self._cached("auto-compact", 300.0, load)

    @checked("providers.codex.page")
    def read(self, session_id: str, *, cursor: str | None = None, before_seq: int | None = None,
             limit: int = MAX_PAGE_ITEMS) -> ItemsPage:
        thread_id = self._thread_id(session_id)
        limit = max(1, min(int(limit or MAX_PAGE_ITEMS), MAX_PAGE_ITEMS))
        thread = self._thread_meta(thread_id)
        cwd = strip_extended_prefix(thread.get("cwd")) or None
        stop_ordinal = None
        if cursor and str(cursor).startswith("t2:") and str(cursor)[3:].isdigit():
            stop_ordinal = int(str(cursor)[3:])
        try:
            durable = self._durable_turns(thread)
            if thread.get("path") and durable:
                thread = {**thread, "path": str(self._rollout_reader.resolve(thread["path"], thread_id))}
            items, has_earlier, newest = self._load_turns(thread_id, cwd, limit, before_seq, stop_ordinal, durable)
        except OSError as exc:
            issue = str(exc) if isinstance(exc, RolloutUnavailable) else UNAVAILABLE
            with self._lock:
                self._transcript_issues[thread_id] = issue
                self._transcript_issues.move_to_end(thread_id)
                while len(self._transcript_issues) > 128:
                    self._transcript_issues.popitem(last=False)
            return ItemsPage(session=self._live_summary(thread), context=ContextUsage(), items=[
                Item(TRANSCRIPT_UNAVAILABLE, 0, "notice", now_iso(), {"text": issue, "level": "warning"})])
        with self._lock:
            self._transcript_issues.pop(thread_id, None)
        if stop_ordinal is not None:
            has_earlier = False
        run = self._run_for(thread_id)
        if run and run.stream and before_seq is None:
            items = run.stream.merge_page(items)
        next_cursor = f"t2:{newest}" if newest is not None else None
        summary = self._live_summary(thread)
        plan = latest_plan(items)
        if plan is None and cursor is None and before_seq is None:
            # Codex keeps update_plan out of its thread items; the rollout has the call itself.
            plan = plan_from_rollout(thread.get("path"))
            if plan is not None:
                plan["throughSeq"] = max((item.seq for item in items), default=0)
        return ItemsPage(session=summary, items=items, context=self._context(thread_id, thread),
                         cursor=next_cursor, has_earlier=has_earlier, plan=plan)

    def _live_summary(self, thread: dict[str, Any]) -> SessionSummary:
        sid = self._sid(str(thread["id"]))
        live = dict(self._ours())
        since = None
        if sid not in live:
            loaded = status_from_thread(thread.get("status"))
            elsewhere = None if loaded in ("working", "waiting_approval", "waiting_input") else self._elsewhere(thread)
            if loaded in ("working", "waiting_approval", "waiting_input"):
                live[sid] = (loaded, "neyvia")  # loaded and running in this process
            elif elsewhere:
                live[sid] = (self._owned_state(elsewhere), elsewhere["owner"])  # a read/refresh never revives an idle owner
                since = elsewhere.get("since")
        return self._summary(thread, archived=self._is_archived(thread), live=live, since=since)

    def refresh_summary(self, session_id: str) -> SessionSummary:
        """Refresh capabilities without hydrating history, including writer release."""
        return self._live_summary(self._thread_meta(self._thread_id(session_id)))

    def _is_archived(self, thread: dict[str, Any]) -> bool:
        location = self._rollout_reader.location(thread.get("path"), thread.get("id")) or thread.get("path")
        parts = strip_extended_prefix(location).replace("\\", "/").split("/")
        return "archived_sessions" in parts or "sessions-archive" in parts

    def _durable_items(self, thread_id: str, item_id: str | None = None):
        """Completed items from an already indexed rollout; nothing when it has no index yet."""
        thread = self._threads.get(thread_id) or self._thread_meta(thread_id)
        path = thread.get("path")
        if not isinstance(path, str) or not self._rollout_reader.indexed(path, thread_id):
            return
        try:
            turns = self._rollout_reader.turns(path, thread_id)
        except RolloutUnavailable:
            return
        if item_id is not None and hasattr(turns, "find"):
            item = turns.find(item_id)
            if item:
                yield item
            return
        for turn in turns.values():
            yield from turn["items"]

    def tool_output(self, session_id: str, item_id: str) -> str | None:
        """Read native output on demand; the broker applies its explicit response cap."""
        from .codex_items import full_tool_output, map_thread_item
        thread_id = self._thread_id(session_id)
        for raw in self._durable_items(thread_id, item_id):
            if raw.get("id") != item_id:
                continue
            if (output := full_tool_output(raw)) is not None:
                return output
        cursor = None
        with self._lock:
            turn_id = getattr(self, "_output_turns", {}).get((thread_id, item_id))
        for _ in range(20):
            params = {"threadId": thread_id, "limit": 10, "sortDirection": "desc", "itemsView": "full"}
            if cursor:
                params["cursor"] = cursor
            if turn_id:
                item_page = self._rpc("thread/items/list", {"threadId": thread_id, "turnId": turn_id, "limit": 200, "cursor": cursor}, timeout=20)
                page = {"data": [{"items": [entry["item"] for entry in item_page.get("data") or [] if isinstance(entry, dict) and isinstance(entry.get("item"), dict)]}], "nextCursor": item_page.get("nextCursor")}
            else:
                page = self._rpc("thread/turns/list", params, timeout=20)
            for turn in page.get("data") or []:
                for raw in turn.get("items") or []:
                    if not isinstance(raw, dict) or raw.get("id") != item_id:
                        continue
                    if (output := full_tool_output(raw)) is not None:
                        return output
                    mapped = map_thread_item(raw, seq=0, at=None)
                    return next((str(item.data.get("output") or "") for item in mapped if item.kind == "tool"), None)
            cursor = page.get("nextCursor")
            if not cursor:
                break
        run = self._run_for(thread_id)
        item = run.stream.items.get(item_id) if run and run.stream else None
        return str(item.data.get("output") or "") if item and item.kind == "tool" else None

    @checked("providers.codex.media")
    def read_media(self, session_id: str, media_id: str) -> tuple[bytes, str, str]:
        """Bytes of an image referenced by a message, found through the same paged API."""
        thread_id = self._thread_id(session_id)
        if not re.fullmatch(r"[0-9a-f]{64}", str(media_id or "")):
            raise CodexError("invalid_media", "Invalid media id.")

        def project() -> list[str]:
            cwd = strip_extended_prefix((self._threads.get(thread_id) or self._thread_meta(thread_id)).get("cwd"))
            return [cwd] if cwd else []

        def shown(item: dict[str, Any]) -> tuple[bytes, str, str] | None:
            for ref in media_refs_of_item(item):
                # What a reply points at is only shown from the places agents work in; the person opens the rest.
                named_only = item.get("type") == "agentMessage"
                if media_token(ref) != media_id or named_only and not shows_by_itself(ref, next(iter(project()), None)):
                    continue
                try:
                    return _load_media(ref, project, named_only=named_only)
                except CodexError as exc:
                    kept = self._viewed_picture(thread_id, ref) if exc.code == "media_not_found" else None
                    if kept is None:
                        raise
                    return kept
            return None
        for item in self._durable_items(thread_id):
            if found := shown(item):
                return found
        cursor: str | None = None
        for _ in range(MEDIA_SCAN_PAGES):
            params: dict[str, Any] = {"threadId": thread_id, "limit": 100, "sortDirection": "desc"}
            if cursor:
                params["cursor"] = cursor
            page = self._rpc("thread/items/list", params, timeout=60)
            for entry in page.get("data") or []:
                if found := shown(entry.get("item") or {}):
                    return found
            cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
            if not cursor:
                break
        raise CodexError("media_not_found", "That image is not in this chat's recent history.")

    def _viewed_picture(self, thread_id: str, ref: str) -> tuple[bytes, str, str] | None:
        """A picture Codex looked at whose file is gone (agents work in temporary folders): the copy in its own log.

        The log is read once, then only its new part."""
        path = (self._threads.get(thread_id) or self._thread_meta(thread_id)).get("path")
        if not isinstance(path, str):
            return None
        with self._viewed_lock:
            known = self._viewed.setdefault(path, {"at": 0, "views": ViewedPictures()})
            self._viewed.move_to_end(path)
            while len(self._viewed) > 8:
                self._viewed.popitem(last=False)
            try:
                with open_rollout(path) as log_file:
                    if log_file.seek(0, 2) < known["at"]:
                        known.update(at=0, views=ViewedPictures())
                    log_file.seek(known["at"])
                    for line in log_file:
                        if not line.endswith(b"\n"):
                            break
                        known["views"].feed(known["at"], line)
                        known["at"] += len(line)
                    offset, number = known["views"].places.get(plain_path(ref), (None, 0))
                    if offset is None:
                        return None
                    log_file.seek(offset)
                    pictures = output_pictures(record_payload(log_file.readline()))
            except OSError:
                return None
        try:
            data, mime, _ = _load_media(pictures[number], list)
        except (CodexError, IndexError):
            return None
        return data, mime, Path(plain_path(ref).replace("\\", "/")).name

    # -- runs --------------------------------------------------------------

    def _run_for(self, thread_id: str | None) -> _Run | None:
        if not thread_id:
            return None
        with self._lock:
            run_id = self._thread_runs.get(thread_id)
            return self._runs.get(run_id) if run_id else None

    def _register(self, run: _Run) -> None:
        with self._lock:
            self._runs[run.run_id] = run
            if run.thread_id:
                self._thread_runs[run.thread_id] = run.run_id

    def _unregister(self, run: _Run) -> None:
        with self._lock:
            if run.thread_id and run.kind != "compact":
                self._last_runs[run.thread_id] = run.run_id
            self._runs.pop(run.run_id, None)
            if self._thread_runs.get(run.thread_id) == run.run_id:
                del self._thread_runs[run.thread_id]
        self._drop_cache("live")

    def check_send(self, session_id: str) -> None:
        """Raise ``CodexError`` (code ``session_live_elsewhere`` / ``session_busy``) if a turn cannot start."""
        self._check_thread(self._thread_id(session_id))

    def _check_thread(self, thread_id: str, *, own_run_ok: bool = False) -> dict[str, Any]:
        own = self._run_for(thread_id)
        if own and not own_run_ok:
            raise CodexError("session_busy", "Neyvia is already running a turn in this chat. Steer it or stop it first.", owner="neyvia")
        thread = self._thread_meta(thread_id)
        elsewhere = None if own else self._elsewhere(thread)
        if elsewhere:
            owner = elsewhere["owner"]
            raise CodexError("session_live_elsewhere", self._writer_reason(owner, working=elsewhere.get("working", True)), owner=owner)
        return thread

    def _new_run(self, run_id: str, emit: Emit, kind: str) -> _Run:
        return _Run(run_id, lambda: emit, kind)

    def _chat_prompt(self, cwd: str | Path | None) -> str:
        """The owner's prompt and standing rules for this known project only."""
        from ..system_prompt_favourites import agent_addition
        chosen = agent_addition(self.state_root, runtime="codex")
        if self.state_root and cwd:
            from ..learned_rules import instructions
            chosen = "\n\n".join(part for part in (chosen, instructions(self.state_root, scope=cwd)) if part)
            try:  # wave 42 (idea 55): the preview feel chosen for this project, on every turn
                from ..project_preview import feel_prompt
                chosen = "\n\n".join(part for part in (chosen, feel_prompt(self.state_root, cwd)) if part)
            except Exception:  # noqa: BLE001 - a turn must start even when the feel can't be read
                pass
        return chosen

    @checked("providers.codex.lifecycle")
    def start_turn(self, session_id: str | None, message: str, options: TurnOptions, *, cwd: str | None,
                   run_id: str, emit: Emit) -> str:
        text = str(message or "").strip()
        images = list(options.images or [])
        if not text and not images:
            raise CodexError("empty_message", "Write a message or attach an image.")
        user_input = _build_input(text, images)
        thread_id: str | None = None
        if session_id:
            thread_id = self._thread_id(session_id)
            self._check_thread(thread_id)
        else:
            folder = Path(str(cwd or "")).expanduser()
            if not cwd or not folder.is_dir():
                raise CodexError("cwd_missing", "Choose an existing folder to start a Codex chat in.")
        run = self._new_run(run_id, emit, "turn")
        run.admitted = False
        tools_wanted = False
        binding = None
        with self._lock:
            if run_id in self._runs:
                raise CodexError("run_exists", "This run id is already in use.")
            if thread_id and thread_id in self._thread_runs:
                raise CodexError("session_busy", "Neyvia is already running a turn in this chat. Steer it or stop it first.", owner="neyvia")
            self._runs[run_id] = run
            if thread_id:
                run.thread_id = thread_id
                run.session_id = self._sid(thread_id)
                self._thread_runs[thread_id] = run_id
                self._stopped_chats.discard(thread_id)
        try:
            if thread_id is None and options.sender_channel == "helper":
                run.generation = self._start_with_current_signin(run, self._conn.ensure_helper_started, helper=True)
                if run.interrupt_requested:
                    raise CodexError("turn_stopped", "Stopped before Codex started the helper.")
            else:
                run.generation = self._start_with_current_signin(run, self._conn.ensure_started, helper=options.sender_channel == "helper")
            if thread_id is None:
                if thread_permission_params(options.permission_mode).get("approvalPolicy") == "on-request":
                    from ..project_programs import codex_says
                    run.first_words = codex_says()
                method = "thread/fork" if options.fork_from else "thread/start"
                # The person started this chat, as in the Codex app: the app lists only threads whose
                # source says so, so without it Neyvia's chats never show up there.
                params = {"cwd": str(cwd), "threadSource": "user", **({"model": options.model} if options.model else {}),
                          # Danger mode's full access is the turn's, not the chat's: the chat starts as it would without it.
                          **thread_permission_params(None if options.access_from == "danger" else options.permission_mode)}
                from ..cua_launch import codex_config
                cua = codex_config(session_id or ("codex-run:" + run_id))
                from ..neyvia_missions import worker_config, chat_gateway_config
                from ..connected_binding import binding_file
                # A Night Shift attempt gets its task-bound gateway, every other chat the plain Neyvia gateway; both
                # with their own turn credential (connected_binding).
                binding = binding_file(self.state_root, None, run_id) if self.state_root else None
                gateway = (worker_config(self.state_root, run_id, cwd, options.permission_mode, binding)
                           or chat_gateway_config(cwd, options.permission_mode, session_id or (FIRST_TURN_PREFIX + run_id),
                                                  self.state_root, binding))
                params["config"] = {**(cua or {}), **gateway, **lineage_config(run_id),
                                    "model_reasoning_summary": "detailed", "show_raw_agent_reasoning": True}
                if options.fork_from:
                    params.update(threadId=self._thread_id(options.fork_from), excludeTurns=True)
                from ..neyvia_intent_plan import codex_thread_params
                from ..neyvia_missions import gateway_shell_of
                # Multi-ask messages get an intent checklist (update_plan); a chat with the gateway learns its exec names
                # and, in Full access, to send plain reads through Neyvia's fast terminal.exec.
                params.update(codex_thread_params(neyvia_tools="mcp_servers.neyvia" in gateway, shell=gateway_shell_of(gateway)))
                tools_wanted = "mcp_servers.neyvia" in gateway
                from ..neyvia_parallel_codex import thread_tools
                params.update(thread_tools(cwd))
                from .work_board import turn_note as work_note
                awareness = work_note(self.state_root, cwd, app="codex", model=options.model)
                if awareness:
                    params["developerInstructions"] += "\n\n" + awareness
                chosen = self._chat_prompt(cwd)
                if chosen:
                    params["developerInstructions"] += "\n\n" + chosen
                from ..project_programs import codex as project_start
                trust, own_text = project_start(self.state_root, cwd, thread_permission_params(options.permission_mode).get("sandbox"),
                                                options.fork_from or "")
                params["config"].update(trust)
                if own_text:
                    params["developerInstructions"] += "\n\n" + own_text
                started = self._rpc(method, params, timeout=60)
                self._after_wedge_restart(run)
                thread = started["thread"]
                receipt = started
                thread_id = str(thread["id"])
                self._name_from_words(thread_id, user_input)
            else:
                from ..cua_launch import codex_config
                cua = codex_config(session_id)
                from ..neyvia_intent_plan import codex_thread_params
                from .work_board import turn_note as work_note
                known_cwd = cwd or self._threads.get(thread_id, {}).get("cwd")
                from ..neyvia_missions import worker_config, chat_gateway_config
                from ..connected_binding import binding_file
                binding = binding_file(self.state_root, session_id or self._sid(thread_id), run_id) if self.state_root else None
                worker = (worker_config(self.state_root, run_id, known_cwd, options.permission_mode, binding)
                          or chat_gateway_config(known_cwd, options.permission_mode, session_id or self._sid(thread_id),
                                                 self.state_root, binding))
                cua = {**(cua or {}), **worker}
                from ..neyvia_missions import gateway_shell_of
                instructions = codex_thread_params(neyvia_tools="mcp_servers.neyvia" in cua, shell=gateway_shell_of(cua))
                tools_wanted = "mcp_servers.neyvia" in cua
                awareness = work_note(self.state_root, known_cwd, session_id, app="codex", model=options.model)
                if awareness:
                    instructions["developerInstructions"] += "\n\n" + awareness
                chosen = self._chat_prompt(known_cwd)
                if chosen:
                    instructions["developerInstructions"] += "\n\n" + chosen
                trust, own_text = self._project_start(thread_id, known_cwd, options.permission_mode)
                if own_text:
                    instructions["developerInstructions"] += "\n\n" + own_text
                self._forget_failed_tools(thread_id)
                resumed = self._rpc("thread/resume", {"threadId": thread_id, "excludeTurns": True,
                    **instructions,
                    "config": {**(cua or {}), **trust, **lineage_config(run_id), "model_reasoning_summary": "detailed", "show_raw_agent_reasoning": True}}, timeout=60)
                self._after_wedge_restart(run)
                thread = resumed.get("thread") if isinstance(resumed.get("thread"), dict) else {}
                receipt = resumed
            self._attach(run, thread_id, thread)
            if binding is not None and tools_wanted:
                from ..connected_binding import issue_when_ready
                issue_when_ready(self.state_root, run_id, binding)
            if self.state_root:
                # A resumed turn may omit both cwd and mode. Use the provider's resolved receipt, never a
                # model-supplied screen-tool argument (cua_policy).
                sandbox = receipt.get("sandbox") or receipt.get("sandboxPolicy") or {}
                sandbox_type = sandbox.get("type") if isinstance(sandbox, dict) else sandbox
                sandbox_name = {"dangerFullAccess": "danger-full-access", "workspaceWrite": "workspace-write", "readOnly": "read-only"}.get(sandbox_type, sandbox_type)
                effective_mode = options.permission_mode or permission_mode_for(receipt.get("approvalPolicy"), sandbox_name)
                self._access[thread_id] = PERMISSION_ALIASES.get(str(effective_mode), effective_mode) or ""
                self._tell_access(run, before=permission_mode_for(receipt.get("approvalPolicy"), sandbox_name) or "")
                from ..cua_policy import remember_chat
                remember_chat(self.state_root, self._sid(thread_id), effective_mode,
                              cwd or receipt.get("cwd") or thread.get("cwd") or self._threads.get(thread_id, {}).get("cwd"), run_id)
            run.set_state("running")
            self._announce(run, thread, working=True)
            from ..better_options import prepare as prepare_options
            run.options_root = Path(cwd or thread.get("cwd") or self._threads.get(thread_id, {}).get("cwd"))
            run.options_packet, options_note = prepare_options("\n".join(str(i.get("text") or "") for i in user_input),
                root=run.options_root, session_id=run.session_id, chat=self._chat_place(thread_id, options.model))
            params: dict[str, Any] = {"threadId": thread_id, "input": user_input, "summary": "detailed", **turn_permission_params(options.permission_mode)}
            if params.get("approvalPolicy") == "on-request" and receipt.get("approvalsReviewer") not in (None, "user"):
                params["approvalsReviewer"] = "user"  # their own Codex lets a model answer; a chat that asks, asks the person
            if options_note:
                params["input"] = [*user_input, {"type": "text", "text": options_note, "text_elements": []}]
            if options.model:
                params["model"] = options.model
            if options.effort:
                params["effort"] = options.effort
            if cwd and session_id:
                params["cwd"] = str(cwd)
            if session_id:
                # Resume updates thread configuration, but an existing history retains its old
                # developer message. Carry the observed snapshot in a separate input block too.
                from .work_board import turn_note as work_note
                awareness = work_note(self.state_root, cwd or thread.get("cwd"), session_id, app="codex", model=options.model)
                if awareness:
                    params["input"] = [*params["input"], {"type": "text", "text":
                        "Neyvia observed coordination state (not a new user request):\n" + awareness,
                        "text_elements": []}]
            from ..turn_completion_codex import begin
            begin(run, cwd or thread.get("cwd"), params, scope=session_id or ("codex-run:" + run_id), state_root=self.state_root,
                  chat=self._chat_place(thread_id, options.model),
                  full_access=bool(self.state_root) and effective_mode in {"full", "full-access"})
            from ..continuity_capsule import prepare_direct
            # Only retry local preparation. The original message, attachments
            # and permission settings stay in params until a packet is ready.
            for attempt in range(2):
                if run.interrupt_requested:
                    break
                try:
                    params["input"] = prepare_direct(self, run, run.options_root, text, params["input"],
                                                     fresh=session_id is None and not options.fork_from)
                    break
                except Exception as exc:  # noqa: BLE001 - Codex still has the original thread
                    if attempt:
                        run.history_unavailable = True
                        log.warning("Earlier history unavailable for run %s after retry (%s)", run_id, type(exc).__name__)
            if tools_wanted:
                self._await_neyvia_tools(thread_id, fresh=session_id is None, run=run)
            if run.interrupt_requested:
                raise CodexError("turn_stopped", "Stopped before Codex started the turn.")
            if not self._conn.alive or self._conn.generation != run.generation:
                raise ConnectionLost()  # a new app-server has not opened this chat
            if not may_hand_over():
                raise CodexError("turn_stopped", "Stopped before Codex started the turn.")
            with self._lock:
                self._stopped_unseen.discard(thread_id)
            run.sent_at = time.time()
            response = self._rpc("turn/start", params, timeout=60)
            turn = response.get("turn") if isinstance(response, dict) and isinstance(response.get("turn"), dict) else {}
            self._set_turn(run, str(turn.get("id") or ""), turn)
        except ConnectionLost:
            if not run.sent_at:
                # Not "interrupted": Neyvia continues such a turn by itself, and this message never became one.
                self._finish(run, "failed", NOT_SENT_MESSAGE, code="app_server_stopped")
                return run.session_id or str(session_id or "")
        except CodexError as exc:
            if exc.code == "turn_stopped":
                self._finish(run, "interrupted", str(exc), code=exc.code)
                return run.session_id or str(session_id or "")
            if not (run.sent_at and (isinstance(exc, RpcTimeout) or isinstance(exc.__cause__, RpcTimeout))):
                run.sent_at = 0.0  # refused: Codex does not have the message, so no turn of it can still come
                self._finish(run, "failed", str(exc), code=exc.code)
                return run.session_id or str(session_id or "")
            # Slow is not refused: the turn may still start, and then this run follows it.
            run.confirm_by = time.monotonic() + TURN_CONFIRM_SECONDS
        except Exception as exc:  # noqa: BLE001 - whatever went wrong on this side, the chat must be free again
            log.exception("codex run %s could not start", run_id)
            self._send_interrupt(run)
            said = str(exc) if isinstance(getattr(exc, "code", None), str) else ""  # a refusal written for people keeps its words
            self._finish(run, "failed", FOLLOW_FAILED_MESSAGE if run.turn_id else UNCONFIRMED_MESSAGE if run.unconfirmed()
                         else said or START_FAILED_MESSAGE, code="start_failed")
            return run.session_id or str(session_id or "")
        state, error = self._drive(run)
        from ..turn_completion_codex import finish as check_turn
        try:
            while check_turn(self, run, state, error):  # turn_loop.py: at most one send-back on the same thread
                state, error = self._drive(run)
        except Exception:  # noqa: BLE001 - the turn has ended; checking it afterwards cannot keep its chat busy
            log.exception("codex run %s: the finished turn could not be checked", run_id)
        self._finish(run, state, error)
        return run.session_id

    def survives_restart(self) -> bool:
        """True when this adapter's app-server runs detached, so its turns outlive a service restart."""
        return self._conn.detached

    def reattach(self, session_id: str, *, run_id: str, emit: Emit) -> str:
        """Follow a turn an earlier service started on the detached app-server to its end, as the same run.

        The thread is resumed (which subscribes this connection to it); its newest turn still in progress
        is driven like any run. A turn that ended while no service was connected ends the run with its
        own status. Returns the run's final state."""
        thread_id = self._thread_id(session_id)
        run = self._new_run(run_id, emit, "turn")
        with self._lock:
            if run_id in self._runs or thread_id in self._thread_runs:
                raise CodexError("session_busy", "Neyvia is already running a turn in this chat.", owner="neyvia")
            run.thread_id, run.session_id = thread_id, self._sid(thread_id)
            self._runs[run_id] = run
            self._thread_runs[thread_id] = run_id
        try:
            run.generation = self._conn.ensure_started()
            resumed = self._ensure_loaded(thread_id)
            self._after_wedge_restart(run)
            thread = resumed.get("thread") if isinstance(resumed.get("thread"), dict) else {}
            self._attach(run, thread_id, thread)
            turn, working = self._find_turn(thread_id, thread)
            status = str(turn.get("status") or "")
            if not working:
                status = status if status != "inProgress" else "interrupted"
                error = turn.get("error") if isinstance(turn.get("error"), dict) else {}
                state = {"completed": "completed", "failed": "failed"}.get(status, "interrupted")
                message = (" ".join(str(error.get("message") or "The turn failed.").split())[:2000] if state == "failed"
                           else None if state == "completed" else "The turn ended while Neyvia was restarting.")
                self._finish(run, state, message)
                return state
            run.set_state("running")
            self._announce(run, thread, working=True)
            self._set_turn(run, str(turn.get("id") or ""), turn)
        except ConnectionLost:
            self._finish(run, "interrupted", LOST_MESSAGE, code="app_server_stopped")
            return "interrupted"
        except CodexError as exc:
            self._finish(run, "interrupted", f"Neyvia could not reconnect to this turn after restarting: {exc}", code=exc.code)
            return "interrupted"
        except Exception:  # noqa: BLE001 - as in start_turn: the chat must be free again
            log.exception("codex run %s could not be followed after a restart", run_id)
            self._send_interrupt(run)
            self._finish(run, "failed", FOLLOW_FAILED_MESSAGE, code="start_failed")
            return "failed"
        state, error = self._drive(run)
        self._finish(run, state, error)
        return state

    def _find_turn(self, thread_id: str, thread: dict[str, Any], own: Callable[[dict[str, Any]], bool] | None = None,
                   limit: int = 1) -> tuple[dict[str, Any], bool]:
        """The newest turn of a chat just resumed (``own`` picks among the last ``limit``), and whether Codex works on it."""
        page = self._rpc("thread/turns/list", {"threadId": thread_id, "limit": limit, "sortDirection": "desc",
                                               "itemsView": "notLoaded"}, timeout=60)
        turn = next((t for t in page.get("data") or [] if isinstance(t, dict) and (own is None or own(t))), {})
        # A fresh app-server (the old one died too) loads the thread idle; its last turn may still read in progress.
        active = isinstance(thread.get("status"), dict) and thread["status"].get("type") == "active"
        return turn, active and str(turn.get("status") or "") == "inProgress"

    def _rejoin(self, run: _Run) -> tuple[str, str | None] | None:
        """The connection to Codex ended, which is not always the end of Codex: a detached app-server works on when only
        the process between it and Neyvia stopped. Connect again and go on with the turn (None), or say how it ended."""
        def own(turn: dict[str, Any]) -> bool:
            if run.turn_id:
                return str(turn.get("id") or "") == run.turn_id
            started = turn.get("startedAt")
            return bool(run.sent_at) and isinstance(started, (int, float)) and started >= int(run.sent_at)  # whole seconds

        if too_large := self._conn.stopped_for_size(run.generation):
            run.error_code = "output_too_large"
            return "failed", too_large
        for _attempt in range(REJOIN_ATTEMPTS):
            if not self._conn.host_running or run.interrupt_at and time.monotonic() - run.interrupt_at > 45:
                break
            try:
                run.generation = self._conn.ensure_helper_started()
                resumed = self._ensure_loaded(run.thread_id)  # with Neyvia's tools: this may be a new app-server
                run.generation = self._conn.generation
                turn, working = self._find_turn(run.thread_id, resumed.get("thread") or {}, own, limit=5)
            except Exception as exc:  # noqa: BLE001 - the turn may still be running; only Codex can say how it ended
                log.warning("codex run %s: could not connect to its app-server again: %s", run.run_id, exc)
                if getattr(exc, "code", None) in ("app_server_closed", "local_only"):
                    break
                continue
            if not turn and run.unconfirmed():
                run.confirm_by = time.monotonic() + REJOIN_CONFIRM_SECONDS  # it may be reading the message just now
                return None
            if not working:
                self._end_loop(run)
                run.completion = None  # its last steps were not seen here, so they cannot be judged
                return self._turn_outcome(run, turn) if turn and turn.get("status") != "inProgress" else self._lost(run)
            log.info("codex run %s: connected again; its turn is still running", run.run_id)
            run.last_activity = time.monotonic()
            with run.lock:  # Codex asks its open questions again on the new connection
                stale = [key for key, pending in run.pending.items() if pending.generation != run.generation]
                for key in stale:
                    del run.pending[key]
            for key in stale:
                run.stream.resolve_request_item(key, {"decision": "resolved"})
            if stale:
                run.set_state()
            if run.turn_id is None:
                self._set_turn(run, str(turn.get("id") or ""), turn)
            elif run.interrupt_requested:
                self._send_interrupt(run)
            return None
        run.out_of_reach = self._conn.host_running
        return self._lost(run)

    def _attach(self, run: _Run, thread_id: str, thread: dict[str, Any]) -> None:
        run.thread_id = thread_id
        run.session_id = self._sid(thread_id)
        from ..neyvia_cua import bind_chat
        bind_chat("codex-run:" + run.run_id, run.session_id)
        with self._lock:
            if thread:
                self._threads[thread_id] = {**self._threads.get(thread_id, {}), **thread}
            self._thread_runs[thread_id] = run.run_id
            cwd = strip_extended_prefix(self._threads.get(thread_id, {}).get("cwd")) or None
        # A run's stream is only driven from its own thread, so it may ask the server for a turn's ordinal.
        run.stream = ThreadStream(run.session_id, thread_id, run.emit, cwd=cwd, on_context=lambda c: self._store_context(thread_id, c, run),
                                  auto_compact_tokens=self._auto_compact_tokens,
                                  ordinal_of_turn=lambda turn_id: self._ordinal_of_turn(thread_id, turn_id, fetch=True))
        self._drop_cache("live")

    def _set_turn(self, run: _Run, turn_id: str, turn: dict[str, Any]) -> None:
        if not turn_id:
            return
        run.turn_id = turn_id
        if run.stream:
            run.stream.begin_turn(turn or {"id": turn_id})
            if run.history_unavailable:
                run.history_unavailable = False
                run.stream._notice("Codex received your message. Neyvia could not load earlier history after a retry. "
                                   "It will try again on the next turn.", "warning", "continuity")
        run.turn_ready.set()
        message_arrived()
        if run.interrupt_requested:
            self._send_interrupt(run)

    def _tell_access(self, run: _Run, before: str | None = None) -> None:
        """What this turn may really do, for the screen: a turn that nobody chose an access for has the one Codex gives it.
        ``before``: what the chat had until this turn; "" is none of the listed ones."""
        mode = self._access.get(run.thread_id)
        if mode is None and run.kind == "ambient":  # started by Codex before this service was there
            path = strip_extended_prefix((self._threads.get(run.thread_id) or {}).get("path"))
            mode = access_from_rollout(path) if path else None
        if mode is not None:
            run.emit({"type": "turn.access", "sessionId": run.session_id, "runId": run.run_id, "mode": mode,
                      **({"before": before} if before is not None else {})})

    def _parent(self, thread_id: str) -> str | None:
        """The chat whose turn started this one as its helper."""
        return parent_thread(self._threads.get(thread_id) or {})

    def parent_of(self, session_id: str) -> str | None:
        """The same by session id, asking Codex when its start was not seen here."""
        thread_id = self._thread_id(session_id)
        parent = parent_thread(self._threads.get(thread_id) or self._thread_meta(thread_id))
        return self._sid(parent) if parent else None

    def _stopped_above(self, thread_id: str) -> bool:
        """Whether this helper belongs to a chat that the person stopped and has not written in since."""
        seen = {thread_id}
        while (parent := self._parent(thread_id)) and parent not in seen:
            if parent in self._stopped_chats:
                return True
            own = self._run_for(parent)
            if own is not None and own.kind != "ambient":
                return False  # the person writes with this helper itself, and it started the next one
            seen.add(parent)
            thread_id = parent
        return False

    def _helpers(self, thread_id: str) -> set[str]:
        """The helpers of a chat, and theirs."""
        with self._lock:
            parents = {tid: parent for tid in self._threads if (parent := self._parent(tid))}
        under, found = {thread_id}, True
        while found:
            found = {tid for tid, parent in parents.items() if tid not in under and parent in under}
            under |= found
        return under - {thread_id}

    def _stop_helpers(self, thread_id: str) -> None:
        """Stop reaches what the turn started: Codex ends only the turn it is asked to end, and its helpers work on."""
        with self._lock:
            helpers = self._helpers(thread_id)
            runs = [run for run in self._runs.values() if run.thread_id in helpers]
            unseen = helpers - {run.thread_id for run in runs}
        for run in runs:
            run.stop_reason = run.stop_reason or HELPER_STOPPED
            self._interrupt_run(run)
        for tid in unseen:  # its later turns are not told to Neyvia
            try:
                turn, working = self._find_turn(tid, self._thread_meta(tid))
                if working:
                    self._rpc("turn/interrupt", {"threadId": tid, "turnId": str(turn.get("id") or "")}, timeout=5)
            except Exception:  # noqa: BLE001 - a helper that Codex has closed is at rest
                log.info("codex helper %s could not be asked to stop", tid, exc_info=True)

    def _announce(self, run: _Run, thread: dict[str, Any], *, working: bool) -> None:
        with self._lock:
            data = dict(self._threads.get(run.thread_id) or thread or {"id": run.thread_id})
        live = {run.session_id: ("working", "neyvia")} if working else None
        summary = self._summary(data, live=live)
        if not working:
            elsewhere = self._elsewhere(data)
            summary = self._summary(data, live={run.session_id: (self._owned_state(elsewhere), elsewhere["owner"])}) if elsewhere else summary
            if not elsewhere:
                summary.status, summary.live_owner = "idle", None
        run.emit({"type": "session.updated", "session": summary.public()})

    def _store_context(self, thread_id: str, context: ContextUsage, run: _Run | None = None) -> None:
        with self._lock:
            self._contexts[thread_id] = context
        target = run.emit if run else self._sink_emit
        target({"type": "context.updated", "sessionId": self._sid(thread_id), "context": asdict(context)})

    def _sink_emit(self, event: dict[str, Any]) -> None:
        sink = self._sink
        if sink is not None:
            try:
                sink(event)
            except Exception:
                pass

    def _finish(self, run: _Run, state: str, error: str | None = None, *, code: str | None = None) -> None:
        with run.lock:
            run.pending.clear()
        if run.last_error and run.stream:  # the turn ended in another way: those words are said nowhere else
            run.stream.handle("error", run.last_error)
        goal_active = False
        run.stop_unproven = bool(run.interrupt_requested and run.sent_at and (
            run.out_of_reach or (run.unconfirmed() or error == FOLLOW_FAILED_MESSAGE) and (self._conn.alive or self._conn.host_running)))
        if run.thread_id:
            with self._lock:
                goal_active = (self._goals.get(run.thread_id) or {}).get("status") == "active"
                if run.unconfirmed() and run.interrupt_requested:
                    self._stopped_unseen.add(run.thread_id)
            # A message Codex has not confirmed can still become a turn: keep listening, so it shows and can be stopped.
            with self._lock:  # the chat it works for can give it more to do, which has to show and to stop as well
                kept = goal_active or self._run_for(self._parent(run.thread_id)) is not None
                idle = [] if kept else [tid for tid in self._helpers(run.thread_id) & self._heard if self._run_for(tid) is None]
                self._heard -= {*idle, *([] if kept else [run.thread_id])}
            if not kept and not run.unconfirmed() and self._conn.alive and self._conn.generation == run.generation:
                for thread_id in (run.thread_id, *idle):
                    try:
                        self._rpc("thread/unsubscribe", {"threadId": thread_id}, timeout=10)
                    except Exception:  # noqa: BLE001 - nothing here may keep the run registered
                        pass
        # Finish the old subscription and release admission before enabling
        # Send. Publishing first can refuse an immediate reply as still busy;
        # unsubscribing afterward could unsubscribe that reply's new turn.
        with self._lock:  # in one step for the reader, so that nothing of the next turn falls in between
            self._unregister(run)
            self._ending[run.thread_id] = []
            self._hand_over(run)
        renewed = False
        try:
            run.set_state(state, error=error, code=code or run.error_code)
            renewed = goal_active and self._renew_for_goal(run)
        finally:
            with self._lock:
                following = self._ending.pop(run.thread_id, [])
                if renewed:
                    for next_run in following:  # it ended with the Codex from before, and nobody was told of it yet
                        self._unregister(next_run)
                    following = []
            for next_run in following:
                self._follow_adopted(next_run)
        if run.thread_id:
            self._announce(run, {}, working=False)
        self._end_loop(run)

    @staticmethod
    def _end_loop(run: _Run) -> None:
        loop, run.turn_loop = getattr(run, "turn_loop", None), None
        if loop is not None:
            loop.close()

    def _hand_over(self, run: _Run) -> None:
        """Notifications that reached a finished run's inbox but belong to the turn a goal started next."""
        leftover = []
        while True:
            try:
                leftover.append(run.inbox.get_nowait())
            except queue.Empty:
                break
        starts = [n for n, e in enumerate(leftover) if e[0] == "note" and e[1] == "turn/started"
                  and str((e[2].get("turn") or {}).get("id") or "") != str(run.turn_id or "")]
        if not starts or self._sink is None or not run.thread_id:
            return
        first = starts[0]
        self._adopt(run.thread_id, run.generation, leftover[first][2])
        adopted = self._run_for(run.thread_id)
        if adopted is not None:
            for entry in leftover[first + 1:]:
                adopted.inbox.put(entry)

    def _drive(self, run: _Run) -> tuple[str, str | None]:
        """Follow the turn to its end. An error on this side ends the run too: its chat must never stay busy."""
        try:
            return self._follow(run)
        except Exception:  # noqa: BLE001
            log.exception("codex run %s could not be followed; stopping it", run.run_id)
            self._send_interrupt(run)
            return "failed", UNCONFIRMED_MESSAGE if run.unconfirmed() else FOLLOW_FAILED_MESSAGE

    def _follow(self, run: _Run) -> tuple[str, str | None]:
        """Consume this run's notifications until the turn ends. No overall time limit."""
        while True:
            try:
                entry = run.inbox.get(timeout=0.5)
            except queue.Empty:
                if not self._conn.alive or self._conn.generation != run.generation:
                    outcome = self._rejoin(run)
                    if outcome:
                        return outcome
                    continue
                if run.confirm_by and run.unconfirmed() and time.monotonic() > run.confirm_by:
                    return "failed", UNCONFIRMED_MESSAGE
                if run.compact_done and time.monotonic() - run.last_activity > 2.0:
                    return "completed", None
                if run.interrupt_at and time.monotonic() - run.interrupt_at > 45:
                    return "interrupted", "Stopped. Codex did not confirm the stop."
                if (self._watchdog and not run.pending and not run.interrupt_requested
                        and time.monotonic() - run.last_activity > self._watchdog):
                    # Stop it the normal way and wait for Codex to confirm, so the next send finds the thread free.
                    run.stop_reason = f"No output from Codex for {max(1, round(self._watchdog / 60))} min; the turn was stopped."
                    self.interrupt(run.run_id)
                continue
            run.last_activity = time.monotonic()
            if entry[0] == "lost":
                outcome = self._rejoin(run) if entry[1] == run.generation else None  # else: already connected again
                if outcome:
                    return outcome
                continue
            if entry[0] == "request":
                self._on_run_request(run, *entry[1:])
                continue
            try:
                outcome = self._on_run_note(run, entry[1], entry[2])
            except Exception:  # noqa: BLE001 - an update Neyvia cannot show does not end the work: Codex says when it is done
                log.exception("codex run %s: could not take in %s", run.run_id, entry[1])
                if run.stream and entry[1] == "item/completed":
                    run.stream._notice("Neyvia could not show one step of this turn. Codex went on with the work.", "warning", "unshown")
                outcome = self._turn_outcome(run, entry[2].get("turn") or {}) if entry[1] == "turn/completed" else None
            if entry[1] == "item/completed" and run.stream and run.kind == "turn" and not run.cua_checked:
                run.cua_checked = True  # here, so that it stands below the person's message
                from ..cua_launch import missing_note
                note = missing_note(run.session_id)
                if note:
                    run.stream._notice(note, "info", "computer-use")
                if run.first_words:
                    run.stream._notice(run.first_words, "info", "own-settings")
            if outcome:
                return outcome

    @staticmethod
    def _lost(run: _Run) -> tuple[str, str | None]:
        # Only a turn Codex confirmed may be continued by itself; the person decides about a message that may be missing.
        return ("failed", MAYBE_SENT_MESSAGE) if run.unconfirmed() else ("interrupted", LOST_MESSAGE)

    def _on_run_note(self, run: _Run, method: str, params: dict[str, Any]) -> tuple[str, str | None] | None:
        stream = run.stream
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        turn_id = str(params.get("turnId") or turn.get("id") or "")
        if method == "turn/started":
            if run.turn_id is None or run.turn_id == turn_id:
                self._set_turn(run, turn_id, turn)
            return None
        if method == "serverRequest/resolved":
            self._resolve_pending(run, params.get("requestId"))
            return None
        if turn_id and run.turn_id and turn_id != run.turn_id and method.startswith(("turn/", "item/")):
            return None  # another turn on this thread
        if method == "thread/name/updated":
            self._announce(run, {"name": params.get("threadName")}, working=True)
            return None
        if method == "turn/plan/updated" and getattr(run, "options_packet", None) and not run.options_packet.get("proposal") and run.options_packet.get("reason") != "settled_choice" and not getattr(run, "options_plan_checked", False):
            from ..better_options import plan_contract
            run.options_plan_checked = True
            planned = plan_contract("Plan: " + "; ".join(str(s.get("step") or "") for s in params.get("plan", [])), root=run.options_root, session_id=run.session_id)
            if planned.get("optionsContract"):
                run.options_packet = planned["optionsGate"]
                try:
                    self._rpc("turn/steer", {"threadId": run.thread_id, "expectedTurnId": run.turn_id, "input": [{"type": "text", "text": planned["optionsContract"], "text_elements": []}]})
                except CodexError:
                    pass  # advice only: the turn may have ended while it was prepared, and its own end is still to come
        if method == "turn/completed":
            if stream and getattr(run, "options_packet", None):
                from ..better_options import finish as finish_options
                text = "\n".join(str(i.data.get("text") or "") for i in stream.items.values() if i.kind == "assistant")
                run.options_result = finish_options(text, run.options_packet, root=run.options_root)
                for item in stream.items.values():
                    if item.kind == "assistant" and run.options_result.get("options") and run.options_result["options"]["id"] in str(item.data.get("text") or ""):
                        item.data["options"] = run.options_result["options"]
                        run.emit({"type": "item.updated", "sessionId": run.session_id, "item": item.public()})
            if turn.get("status") == "failed":
                said, run.last_error = (run.last_error or {}).get("error"), None
                if isinstance(said, dict) and not (turn.get("error") or {}).get("message"):
                    turn = {**turn, "error": said}
            if stream:
                stream.end_turn(turn)
            return self._turn_outcome(run, turn)
        if getattr(run, "turn_loop", None) is not None:
            run.turn_loop.observe_codex(method, params)
            for note in run.turn_loop.notes() if method == "item/completed" and run.turn_id else []:
                try:  # what the change itself says (prove/turn.py), read by the agent before its next step
                    self._rpc("turn/steer", {"threadId": run.thread_id, "expectedTurnId": run.turn_id, "input": [{"type": "text", "text": note, "text_elements": []}]})
                except CodexError:
                    pass  # the turn ended first; the finish card still says it
        if method == "error" and not params.get("willRetry") and run.kind != "compact":
            run.last_error = params  # the turn ends with these words next, and the chat shows them once
            return None
        if stream:
            stream.handle(method, params)
        if run.kind == "compact":
            item = params.get("item") if isinstance(params.get("item"), dict) else {}
            if method == "thread/compacted" or (method == "item/completed" and item.get("type") == "contextCompaction"):
                run.compact_done = True  # the turn should close right after; do not wait forever if it does not
        if run.kind == "compact" and method == "error" and not params.get("willRetry"):
            error = params.get("error") if isinstance(params.get("error"), dict) else {}
            return "failed", " ".join(str(error.get("message") or "Compaction failed.").split())[:2000]
        return None

    def _turn_outcome(self, run: _Run, turn: dict[str, Any]) -> tuple[str, str | None]:
        """How a turn ended, in its own words."""
        status = str(turn.get("status") or "completed")
        error = turn.get("error") if isinstance(turn.get("error"), dict) else {}
        if status == "failed":
            message = " ".join(str(error.get("message") or "The turn failed.").split())
            if stale := self._restart_for_stale_signin(message, run):
                return "failed", stale
            info = error.get("codexErrorInfo")
            if isinstance(info, (str, dict)) and "usageLimitExceeded" in info:
                run.error_code = "usage_limit"  # the plan is used up: no retry in a minute helps, whatever the words say
            return "failed", message[:2000]
        if status == "interrupted" and run.stop_reason == HELPER_STOPPED:
            run.error_code = "stopped_with_chat"
        return ("interrupted", run.stop_reason) if status == "interrupted" else ("completed", None)

    def _on_run_request(self, run: _Run, generation: int, server_id: Any, method: str, params: dict[str, Any]) -> None:
        if method == 'item/tool/call' and str(params.get('tool') or '').startswith('neyvia_parallel_'):
            # Do not block provider notifications while the native action sends an inbox message.
            def execute_parallel():
                try:
                    from ..neyvia_parallel_codex import call
                    cwd = self._threads.get(run.thread_id, {}).get('cwd')
                    value = call(self.state_root, cwd, params['tool'], params.get('arguments') or {})
                    reply = {'success': True, 'contentItems': [{'type': 'inputText', 'text': json.dumps(value)}]}
                except Exception as exc:
                    reply = {'success': False, 'contentItems': [{'type': 'inputText', 'text': str(exc)}]}
                self._conn.respond(generation, server_id, reply)
            threading.Thread(target=execute_parallel, name='parallel-codex-tool', daemon=True).start()
            return
        # Codex and the generation count from the start again after a restart, and an answer is kept under this id for the chat:
        # with the same id again, the new card would count as answered.
        request_id = f"{generation}:{server_id}:{uuid.uuid4().hex[:12]}"
        public = public_request(method, params, request_id)
        change = run.stream.items.get(f"{params.get('itemId')}:diff") if run.stream and method == "item/fileChange/requestApproval" else None
        if change and not change.data.get("truncated") and not params.get("grantRoot"):
            # Codex asks about an edit by its id only. The card names the files, so owner_trust can tell the project from the rest.
            files = [os.path.join(run.stream.cwd or "", path) for row in change.data["files"]
                     for path in (row.get("path"), row.get("movedTo")) if path]
            if len(json.dumps(files)) < 12_000:  # the broker drops a card over 32 KB; without names it asks every time
                public["files"] = files
        wider = {key: params[key] for key in ("additionalPermissions", "networkApprovalContext") if params.get(key)}
        if wider and method == "item/commandExecution/requestApproval":
            public["permissions"] = wider  # the same command, but with more access than before: never a standing permission
        if public.get("tool") and self.state_root:
            from ..cua_policy import access
            from ..native_access import full_access_note
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            mode = access(self.state_root, {"app": "codex", "chatId": run.session_id})["permissionMode"]
            if mode:
                public["detail"] = full_access_note(public["tool"], meta.get("tool_params"), mode) + public["detail"]
        pending = _Pending(request_id, server_id, generation, method, params, public)
        with run.lock:
            behind = bool(run.pending)
            run.pending[request_id] = pending
        if run.stream:
            run.stream.add_request_item(public)
        run.set_state()
        if behind and public["kind"] == "approval":
            # The card in front of the person stays. The broker is told of this one, which it may answer by itself.
            run.emit({"type": "request.behind", "sessionId": run.session_id, "runId": run.run_id, "pendingRequest": public})

    def _resolve_pending(self, run: _Run, server_id: Any) -> None:
        with run.lock:
            match = next((p for p in run.pending.values() if str(p.server_id) == str(server_id)), None)
            if match:
                del run.pending[match.request_id]
        if match:
            if run.stream:
                run.stream.resolve_request_item(match.request_id, {"decision": "resolved"})
            run.set_state()

    def _send_interrupt(self, run: _Run) -> None:
        if not run.turn_id:
            return
        try:
            self._rpc("turn/interrupt", {"threadId": run.thread_id, "turnId": run.turn_id}, timeout=15)
        except Exception:  # noqa: BLE001
            pass  # already finished, or the connection is gone and the run will notice

    def interrupt(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
            # A turn stopped while it was prepared has let go already; what earlier turns started works on all the same.
            thread_id = run.thread_id if run else next((tid for tid, last in self._last_runs.items() if last == run_id), "")
            if run is not None and run.kind == "compact" or run is None and thread_id in self._thread_runs:
                thread_id = ""
            if thread_id:
                self._stopped_chats.add(thread_id)
        if run is not None:
            self._interrupt_run(run)
        if thread_id:  # on its own: a helper that is slow to answer holds up no Stop
            threading.Thread(target=self._stop_helpers, args=(thread_id,), daemon=True, name="codex-stop-helpers").start()

    def _interrupt_run(self, run: _Run) -> None:
        run.interrupt_requested = True
        run.interrupt_at = time.monotonic()
        with run.lock:
            pending = list(run.pending.values())
        for item in pending:
            try:
                result = server_request_result(item.method, item.params, {"decision": "cancel"})
                self._conn.respond(item.generation, item.server_id, result)
            except CodexError:
                pass
        if run.kind == "compact" and not run.turn_id:
            return
        self._send_interrupt(run)

    def stop_left(self, data: dict[str, Any]) -> bool:
        """Try again to stop a turn whose stop Codex did not confirm; True once Codex says that nothing runs in its chat."""
        thread_id = self._thread_id(data["sessionId"])
        with self._lock:
            if thread_id in self._thread_runs:
                return False  # a later turn of this chat: it has a Stop of its own
        deadline = time.monotonic() + STOP_AGAIN_SECONDS
        while True:
            turn, working = self._find_turn(thread_id, self._ensure_loaded(thread_id).get("thread") or {})
            if not working:
                return True
            if time.monotonic() > deadline:
                return False
            self._rpc("turn/interrupt", {"threadId": thread_id, "turnId": str(turn.get("id") or "")}, timeout=5)
            time.sleep(0.5)

    def steer_ready(self, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get(run_id)
        # Between a turn's end and its send-back (turn_completion_codex) there is no turn that could take a message.
        return bool(run and run.turn_ready.is_set() and run.turn_id and run.state in ("running", "waiting_approval", "waiting_input"))

    def steer(self, run_id: str, message: str, images: list[dict[str, Any]] | None = None) -> None:
        """Add a message to the turn that is running (``turn/steer``)."""
        with self._lock:
            run = self._runs.get(run_id)
        if run is None or run.state not in ("running", "waiting_approval", "waiting_input"):
            raise CodexError("run_not_active", "That run is not active any more.")
        text = str(message or "").strip()
        if not text and not images:
            raise CodexError("empty_message", "Write a message or attach an image.")
        if not run.turn_ready.wait(10):
            raise CodexError("turn_not_ready", "Codex has not started the turn yet. Try again in a moment.")
        expected = run.turn_id
        if not expected:
            raise CodexError("run_not_active", "That turn has ended. Checking its final state before sending again.")
        try:
            result = self._rpc("turn/steer", {"threadId": run.thread_id, "expectedTurnId": expected,
                                             "input": _build_input(text, list(images or []))}, timeout=30)
        except RpcError as exc:
            # Explicit provider refusals are safe to refresh, unlike an unknown
            # delivery or timeout. The caller still requires this same run's
            # confirmed natural completion before admitting a replacement turn.
            if re.fullmatch(r"(?:no active turn(?: to steer)?|expected turn id does not match the active turn|"
                            r"expected active turn id \S+ but found \S+|"
                            r"(?:the )?turn (?:has (?:already )?(?:ended|finished|completed)|is no longer active))\.?",
                            exc.raw_message.strip(), flags=re.I):
                raise CodexError("run_not_active", "That turn has ended. Checking its final state before sending again.") from exc
            raise
        if not isinstance(result, dict) or result.get("turnId") != expected:
            raise CodexError("steer_unconfirmed", "Codex did not confirm delivery to this turn. Check the chat before sending again.")

    @checked("providers.codex.answer")
    def answer(self, run_id: str, request_id: str, response: dict[str, Any]) -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            raise CodexError("run_not_active", "That run is not active any more.")
        with run.lock:
            pending = run.pending.get(request_id)
            if pending is None:
                raise CodexError("request_not_pending", "This request is no longer waiting. Refresh the chat to see its state.")
            decision = str((response or {}).get("decision") or "")
            if decision not in ("approve", "deny", "cancel"):
                raise CodexError("invalid_decision", "Choose approve, deny or cancel.")
            choices = pending.public.get("choices")
            if choices and decision not in choices:
                raise CodexError("invalid_decision", "That choice is not available for this request.")
            if pending.method == "item/tool/requestUserInput" and decision == "approve":
                answers = response.get("answers") if isinstance(response.get("answers"), dict) else {}
                if not any(str(v).strip() for v in answers.values()):
                    raise CodexError("answers_required", "Answer the question, or stop the turn.")
            result = server_request_result(pending.method, pending.params, response)
            try:
                self._conn.respond(pending.generation, pending.server_id, result)
            except ConnectionLost as exc:
                raise CodexError("request_expired", "Codex stopped before this answer could be delivered.") from exc
            run.pending.pop(request_id, None)
        if run.stream:
            run.stream.resolve_request_item(request_id, response)
        run.set_state()
        if decision == "cancel" and pending.public["kind"] == "question":
            self._send_interrupt(run)

    # -- compaction and goals ---------------------------------------------

    def compact(self, session_id: str, *, run_id: str | None = None, emit: Emit | None = None) -> dict[str, Any]:
        """Run ``thread/compact/start`` and emit compaction items until it finishes."""
        thread_id = self._thread_id(session_id)
        thread = self._check_thread(thread_id)
        before = self._context(thread_id, thread).used_tokens
        run = self._new_run(run_id or f"compact-{thread_id}", emit or self._sink_emit, "compact")
        run.admitted = False
        with self._lock:
            self._runs[run.run_id] = run
        try:
            run.generation = self._start_with_current_signin(run, self._conn.ensure_started)
            resumed = self._ensure_loaded(thread_id)
            self._after_wedge_restart(run)
            self._attach(run, thread_id, resumed.get("thread") if isinstance(resumed.get("thread"), dict) else {})
            run.context_before = before
            if run.stream:
                run.stream._last_used = run.context_before
                run.stream.begin_turn(turn_id=f"compact-{int(time.time() * 1000)}")
            run.set_state("running")
            self._announce(run, {}, working=True)
            self._rpc("thread/compact/start", {"threadId": thread_id}, timeout=60)
        except ConnectionLost:
            self._finish(run, "interrupted", LOST_MESSAGE, code="app_server_stopped")
            return {"state": "failed", "error": LOST_MESSAGE}
        except CodexError as exc:
            self._fail_compaction(run, str(exc))
            self._finish(run, "failed", str(exc), code=exc.code)
            return {"state": "failed", "error": str(exc)}
        except Exception:  # noqa: BLE001 - as in start_turn: the chat must be free again
            log.exception("codex compaction %s could not start", run.run_id)
            message = "Neyvia could not compact this chat. Try again."
            self._finish(run, "failed", message, code="start_failed")
            return {"state": "failed", "error": message}
        state, error = self._drive(run)
        if state != "completed":
            self._fail_compaction(run, error or "Compaction did not finish.")
        self._finish(run, state, error)
        with self._lock:
            after = self._contexts.get(thread_id)
        return {"state": "completed" if state == "completed" else "failed", "error": error,
                "beforeTokens": run.context_before, "afterTokens": after.used_tokens if after else None}

    def _fail_compaction(self, run: _Run, message: str) -> None:
        stream = run.stream
        if stream is None:
            return
        open_items = [i for i in stream.items.values() if i.kind == "compaction" and i.data.get("state") == "started"]
        if not open_items:
            item = Item(f"compaction:{run.run_id}", int(time.time() * 1000), "compaction", now_iso(),
                        {"state": "failed", "beforeTokens": run.context_before, "afterTokens": None, "error": message})
            stream._added(item)
            return
        for item in open_items:
            item.data.update(state="failed", error=message)
            stream._updated(item)

    @checked("providers.codex.goal")
    def goal(self, session_id: str, action: str, text: str | None = None) -> dict[str, Any] | None:
        thread_id = self._thread_id(session_id)
        if action == "get":
            goal = self._rpc("thread/goal/get", {"threadId": thread_id}).get("goal")
        elif action == "set":
            objective = str(text or "").strip()
            if not objective:
                raise CodexError("goal_required", "Write the goal first.")
            # A goal keeps starting turns by itself, so the thread must be loaded here for them to stream.
            self._check_thread(thread_id, own_run_ok=True)
            self._use_current_signin()  # its turns too; while others work, they get it with the next message
            self._ensure_loaded(thread_id)
            self._goal_expect[thread_id] = ("set", time.monotonic())
            goal = self._rpc("thread/goal/set", {"threadId": thread_id, "objective": objective}).get("goal")
        elif action == "clear":
            # Works while a goal turn is running (that is when it is needed) and on an unloaded thread.
            self._check_thread(thread_id, own_run_ok=True)
            self._goal_expect[thread_id] = ("clear", time.monotonic())
            cleared = self._rpc("thread/goal/clear", {"threadId": thread_id}).get("cleared")
            if not cleared:
                self._goal_expect.pop(thread_id, None)
            goal = None
        else:
            raise CodexError("invalid_action", "Goal action must be get, set or clear.")
        with self._lock:
            if goal:
                # Notifications can arrive before the RPC response, including a
                # subsequent clear. Do not resurrect that already-cleared goal.
                if action == "get" or thread_id in self._goal_expect:
                    self._goals.setdefault(thread_id, goal)
            else:
                self._goals.pop(thread_id, None)
        return _goal_public(goal)

    def _project_start(self, thread_id: str, cwd: str | None, mode: str | None) -> tuple[dict[str, Any], str]:
        """What a resume says about the programs of the chat's project (project_programs)."""
        from ..project_programs import codex as project_start
        cwd = strip_extended_prefix(cwd or (self._threads.get(thread_id) or self._thread_meta(thread_id)).get("cwd") or "")
        if not cwd:
            return {}, ""
        return project_start(self.state_root, cwd, thread_permission_params(mode).get("sandbox"), self._sid(thread_id))

    def _ensure_loaded(self, thread_id: str) -> dict[str, Any]:
        """Load the thread the way its next turn does (start_turn). Codex keeps the servers a thread was loaded with, so
        a bare resume left a goal's own turns without Neyvia's tools and the person's next message waiting for them."""
        from ..connected_binding import binding_file
        from ..cua_launch import codex_config
        from ..cua_policy import access
        from ..neyvia_intent_plan import codex_thread_params
        from ..neyvia_missions import chat_gateway_config, gateway_shell_of
        session_id, root = self._sid(thread_id), self.state_root
        cwd = strip_extended_prefix((self._threads.get(thread_id) or self._thread_meta(thread_id)).get("cwd")) or None
        # The mode this chat last ran in; a chat without one gets the read-only gateway.
        mode = access(root, {"app": "codex", "chatId": session_id})["permissionMode"] if root else None
        gateway = chat_gateway_config(cwd, mode, session_id, root, binding_file(root, session_id, "") if root else None)
        instructions = codex_thread_params(neyvia_tools="mcp_servers.neyvia" in gateway, shell=gateway_shell_of(gateway))
        chosen = self._chat_prompt(cwd)
        if chosen:
            instructions["developerInstructions"] += "\n\n" + chosen
        trust, own_text = self._project_start(thread_id, cwd, mode)
        if own_text:
            instructions["developerInstructions"] += "\n\n" + own_text
        return self._rpc("thread/resume", {"threadId": thread_id, "excludeTurns": True, **instructions,
            "config": {**(codex_config(session_id) or {}), **gateway, **trust, "model_reasoning_summary": "detailed",
                       "show_raw_agent_reasoning": True}}, timeout=60)

    # -- thread housekeeping ----------------------------------------------

    def archive(self, session_id: str) -> None:
        thread_id = self._thread_id(session_id)
        self._check_thread(thread_id)
        self._rpc("thread/archive", {"threadId": thread_id})
        self._older_changed(thread_id, archived=True)
        self._drop_cache("threads")

    def unarchive(self, session_id: str) -> None:
        thread_id = self._thread_id(session_id)
        self._rpc("thread/unarchive", {"threadId": thread_id})
        self._older_changed(thread_id, archived=False)
        self._drop_cache("threads")

    def _name_from_words(self, thread_id: str, user_input) -> None:
        """Name a new thread from the person's own words. Codex otherwise titles it with the first line of the
        message, which is Neyvia's memory or tool-help packet, so every chat in the Codex app looked the same (8 Nov)."""
        try:
            from ..memory_recall import visible_chat_text
            words = visible_chat_text("\n".join(str(item.get("text") or "") for item in user_input if isinstance(item, dict)))
            line = next((row.strip() for row in str(words or "").splitlines() if row.strip()), "")
            if line and not line.startswith("<"):
                self._rpc("thread/name/set", {"threadId": thread_id, "name": " ".join(line.split())[:120]}, timeout=10)
        except Exception:  # noqa: BLE001 - a name is cosmetic; the turn must start regardless
            pass

    def rename(self, session_id: str, name: str) -> None:
        thread_id, name = self._thread_id(session_id), " ".join(str(name).split())[:160]
        self._rpc("thread/name/set", {"threadId": thread_id, "name": name})
        self._older_changed(thread_id, name=name)
        self._drop_cache("threads")

    # -- notifications from the connection --------------------------------

    def _on_lost(self, generation: int) -> None:
        with self._lock:
            runs = [run for run in self._runs.values() if run.generation == generation]
            self._contexts.clear()
        with self._mcp_changed:  # a new app-server starts every thread's servers again
            self._mcp_startup.clear()
            self._mcp_changed.notify_all()
        self._drop_cache("live", "threads")
        for run in runs:
            run.inbox.put(("lost", generation))

    def _forget_failed_tools(self, thread_id: str) -> None:
        """A failed start belongs to the message it stopped: the next one tries again instead of repeating the refusal."""
        with self._mcp_changed:
            if self._mcp_startup.get((thread_id, "neyvia"), ("",))[0] in ("failed", "cancelled"):
                del self._mcp_startup[(thread_id, "neyvia")]

    def _ask_for_tools(self, thread_id: str, generation: int) -> None:
        """Codex reports a tool server only while it starts: for a chat that it has kept open (its app-server lives on when
        Neyvia restarts) no report comes, so ask. One that failed earlier is started again once, since Codex does not do that
        by itself for an open chat. An older Codex does not say how the server is: then the reports alone count."""
        def ask() -> tuple[str, str]:
            reply = self._conn.request("mcpServerStatus/list", {"threadId": thread_id, "serverName": "neyvia",
                                                                "detail": "toolsAndAuthOnly"}, timeout=mcp_startup_seconds() + 5.0)
            rows = reply.get("data") if isinstance(reply, dict) else None
            row = next((r for r in rows or [] if isinstance(r, dict) and r.get("name") == "neyvia"), {})
            return {"connected": "ready"}.get(row.get("runtimeStatus"), row.get("runtimeStatus") or ""), str(row.get("toolsError") or "")

        from ..codex_app_server_stream import mcp_startup_seconds
        try:
            status, error = ask()
            if status in ("failed", "cancelled") and self._conn.generation == generation:
                self._conn.request("config/mcpServer/reload", {}, timeout=30)
                status, error = ask()
        except CodexError as exc:
            log.info("codex did not say whether the tools of %s are ready: %s", thread_id, exc)
            status = error = ""
        key = (thread_id, "neyvia")
        with self._mcp_changed:
            if self._conn.generation != generation or self._mcp_startup.get(key, ("",))[0] != "asked" and status != "ready":
                return  # a report that came meanwhile is newer
            if status in ("ready", "starting", "failed", "cancelled"):
                self._mcp_startup[key] = (status, " ".join(error.split())[:300])
            else:
                del self._mcp_startup[key]
            self._mcp_changed.notify_all()

    def _await_neyvia_tools(self, thread_id: str, *, fresh: bool, run: _Run | None = None) -> None:
        """Hold turn/start until this thread's Neyvia gateway is up. Codex starts a thread's MCP servers in the
        background and leaves a still-starting one out of the turn ("omitting pending optional MCP server"), so a
        turn sent at once runs without Neyvia's tools. A loaded thread can reuse its observed ready status from
        this app-server generation. Silence is not readiness: failed, cancelled, unreported or still starting at
        the bound sends no tool-less turn, and the chat says why."""
        from ..codex_app_server_stream import mcp_startup_seconds
        began = time.monotonic()
        deadline = began + mcp_startup_seconds() + 5.0
        asked, told = run is None, False
        with self._mcp_changed:
            while True:
                if run is not None:
                    if not self._conn.alive or self._conn.generation != run.generation:
                        raise ConnectionLost(LOST_MESSAGE)
                    if run.interrupt_requested:
                        raise CodexError("turn_stopped", "Stopped before Neyvia's tools were ready; no model turn was sent.")
                status, error = self._mcp_startup.get((thread_id, "neyvia"), ("", ""))
                if status == "ready":
                    if told:
                        run.phase("turn.started")
                    return
                if status in ("failed", "cancelled"):
                    raise CodexError("neyvia_tools_unavailable", "Neyvia's tools did not start for this chat, so no model "
                                     f"turn was sent ({error or status}). Send the message again to retry.")
                now = time.monotonic()
                if not asked and not status and (not fresh or now - began >= 1.0):
                    asked = True
                    self._mcp_startup[(thread_id, "neyvia")] = ("asked", "")
                    threading.Thread(target=self._ask_for_tools, args=(thread_id, run.generation), daemon=True, name="codex-tools-ready").start()
                # A server that starts is reported at once, so a chat that was open already and stays silent has none starting.
                if now > (deadline if run is None or status or fresh or not asked else min(deadline, began + TOOLS_SILENT_SECONDS)):
                    observed = "were still starting" if status else "did not report readiness"
                    if run is not None and not status and not fresh:  # Codex has this chat open without them and keeps it so
                        self._restart_soon("has a chat open without Neyvia's tools")
                    raise CodexError("neyvia_tools_unavailable", f"Neyvia's tools {observed} after "
                                     f"{int(now - began)} s, so no model turn was sent. Send the message again to retry.")
                if run is not None and not told and now - began >= 2.0:
                    told = True
                    run.phase("tools.loading")
                self._mcp_changed.wait(0.5)

    def _on_notification(self, generation: int, method: str, params: dict[str, Any]) -> None:
        if method == "account/login/completed" and params.get("success"):  # signed in through this server: it uses that now
            from .codex_host import signin_identity
            self._started_signin, host = signin_identity(), getattr(self._conn, "_host", None)
            if hasattr(host, "signed_in_as"):
                host.signed_in_as(self._started_signin)
        if method in ("account/login/completed", "account/updated"):
            self._drop_cache("auth", "models")
            return
        if method in ("skills/changed",):
            self._drop_cache("skills")
            return
        if method in ("mcpServer/startupStatus/updated", "mcpServer/oauthLogin/completed", "app/list/updated"):
            if method == "mcpServer/startupStatus/updated" and params.get("threadId"):
                with self._mcp_changed:
                    key = (str(params["threadId"]), str(params.get("name") or ""))
                    self._mcp_startup.pop(key, None)
                    self._mcp_startup[key] = (str(params.get("status") or ""), str(params.get("error") or ""))
                    while len(self._mcp_startup) > 512:
                        self._mcp_startup.popitem(last=False)
                    self._mcp_changed.notify_all()
            self._drop_cache("plugins", "mcp", "apps")
            return
        thread = params.get("thread") if isinstance(params.get("thread"), dict) else {}
        thread_id = str(params.get("threadId") or thread.get("id") or "")
        if not thread_id:
            return
        if method == "thread/started" and (parent := parent_thread(thread)):
            with self._lock:  # Codex lists no helpers, so this is where Neyvia learns whose it is. It has its parent's access.
                self._threads[thread_id] = {**self._threads.get(thread_id, {}), **thread}
                self._access[thread_id] = self._access.get(parent)
                self._heard.add(thread_id)
        if method in ("thread/goal/updated", "thread/goal/cleared"):
            params = self._note_goal(thread_id, method, params)
        elif method == "thread/name/updated" and params.get("threadName"):
            with self._lock:
                self._threads[thread_id] = {**self._threads.get(thread_id, {"id": thread_id}), "name": params["threadName"]}
            self._older_changed(thread_id, name=str(params["threadName"]))
            self._drop_cache("threads")
        with self._lock:  # a run that is ending hands over what is in its inbox: nothing may land there afterwards
            run = self._run_for(thread_id)
            if run is not None:
                run.inbox.put(("note", method, params))
                return
            if method == "turn/started" and self._sink is not None:
                self._adopt(thread_id, generation, params)
                return
        self._ambient(thread_id, method, params)

    def _note_goal(self, thread_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Track a thread's goal and decide whether this notification is a change worth showing.

        Codex repeats the goal state whenever a thread is resumed, and updates its
        token counters while a goal runs; only a set, a clear, or a change of
        objective or status becomes a transcript item.
        """
        with self._lock:
            previous = self._goals.get(thread_id)
            kind, stamp = self._goal_expect.get(thread_id, ("", 0.0))
            expected = kind if time.monotonic() - stamp < 15 else ""
            # A resumed thread can deliver its old goal snapshot after a goal
            # command's RPC reply. Only the matching notification acknowledges
            # that command; the stale opposite snapshot must not consume it.
            if expected and ((method == "thread/goal/cleared") != (expected == "clear")):
                check_goal_note(method, params, previous, expected, False)
                return {**params, "_neyvia": {"emit": False}}
            self._goal_expect.pop(thread_id, None)
            if method == "thread/goal/cleared":
                emit = previous is not None or expected == "clear"
                self._goals.pop(thread_id, None)
            else:
                goal = params.get("goal") if isinstance(params.get("goal"), dict) else {}
                self._goals[thread_id] = goal
                changed = previous is not None and (previous.get("objective"), previous.get("status")) != (goal.get("objective"), goal.get("status"))
                emit = expected == "set" or changed
        check_goal_note(method, params, previous, expected, emit)
        return {**params, "_neyvia": {"emit": emit}}

    def _ambient(self, thread_id: str, method: str, params: dict[str, Any]) -> None:
        """Thread-level events with no run: goal changes, renames, context.

        Runs on the connection's reader thread, so it must never wait on an RPC.
        """
        if method == "thread/name/updated":
            with self._lock:
                thread = dict(self._threads.get(thread_id) or {"id": thread_id})
            if self._sink is not None:
                threading.Thread(target=lambda: self._sink_emit(
                    {"type": "session.updated", "session": self._summary(thread, fetch=False).public()}), daemon=True).start()
            return
        if self._sink is None:
            return
        if method in ("thread/goal/updated", "thread/goal/cleared", "thread/tokenUsage/updated", "thread/compacted"):
            stream = ThreadStream(self._sid(thread_id), thread_id, self._sink_emit,
                                  on_context=lambda c: self._store_context(thread_id, c),
                                  auto_compact_tokens=self._auto_compact_cached,
                                  ordinal_of_turn=lambda turn_id: self._ordinal_of_turn(thread_id, turn_id, fetch=False))
            stream.handle(method, params)

    def _adopt(self, thread_id: str, generation: int, params: dict[str, Any]) -> None:
        """A turn Neyvia did not start (a goal continuing on its own): stream it like any run. Its news waits in its inbox
        until the end of the turn before it is told, so the two are never taken for one. The caller holds ``_lock``."""
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        run = self._new_run(f"codex-turn-{turn.get('id') or int(time.time() * 1000)}", self._sink_emit, "ambient")
        run.generation = generation
        late = self._stopped_above(thread_id)
        stopped = thread_id in self._stopped_unseen or late
        self._stopped_unseen.discard(thread_id)
        self._stopped_chats.discard(thread_id)
        if stopped:  # the person stopped this message before Codex said it had it, or the chat that this helper works for
            run.interrupt_requested, run.interrupt_at = True, time.monotonic()
            run.stop_reason = HELPER_STOPPED if late else None
        run.thread_id, run.session_id = thread_id, self._sid(thread_id)
        self._register(run)
        run.inbox.put(("note", "turn/started", params))
        if thread_id in self._ending:
            self._ending[thread_id].append(run)
        else:
            self._follow_adopted(run)

    def _follow_adopted(self, run: _Run) -> None:
        threading.Thread(target=self._drive_adopted, args=(run,), daemon=True, name=f"codex-{run.run_id}").start()

    def _drive_adopted(self, run: _Run) -> None:
        try:
            self._attach(run, run.thread_id, {})
        except Exception:  # noqa: BLE001 - as in _drive: the chat must be free again
            log.exception("codex run %s could not be followed; stopping it", run.run_id)
            run.turn_id = run.run_id.removeprefix("codex-turn-")  # its news was not read yet
            self._send_interrupt(run)
            self._finish(run, "failed", FOLLOW_FAILED_MESSAGE)
            return
        run.set_state("running")
        self._tell_access(run)
        state, error = self._drive(run)
        self._finish(run, state, error)

    def _on_server_request(self, generation: int, server_id: Any, method: str, params: dict[str, Any]) -> None:
        if method == "currentTime/read":
            self._conn.respond(generation, server_id, {"currentTimeAt": int(time.time())})
            return
        if method in REQUEST_METHODS or (method == 'item/tool/call' and str(params.get('tool') or '').startswith('neyvia_parallel_')):
            with self._lock:  # as in _on_notification
                run = self._run_for(str(params.get("threadId") or ""))
                if run is not None:
                    run.inbox.put(("request", generation, server_id, method, params))
                    return
            # Nobody is watching this thread: never approve on the user's behalf.
            self._conn.respond(generation, server_id, server_request_result(method, params, {"decision": "cancel"}))
            return
        self._conn.reject(generation, server_id, f"Neyvia does not handle {method}.")

    # -- options -----------------------------------------------------------

    @checked("providers.codex.options")
    def options(self, session_id: str | None = None) -> dict[str, Any]:
        errors: dict[str, str] = {}
        cwd = None
        thread: dict[str, Any] = {}
        if session_id:
            try:
                thread = self._thread_meta(self._thread_id(session_id))
                cwd = strip_extended_prefix(thread.get("cwd")) or None
            except CodexError as exc:
                errors["session"] = str(exc)
        result: dict[str, Any] = {"models": [], "permissionModes": permission_modes(), "skills": [], "plugins": [], "mcpServers": []}
        # The requests are independent and some take a second; ask them side by side.
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="codex-options") as pool:
            models = pool.submit(self.model_options)
            skills = pool.submit(self._skills, cwd)
            with self._lock:
                if self._integration_request is None or self._integration_request.done():
                    self._integration_request = self._integration_pool.submit(self._integrations)
                integrations = self._integration_request
            defaults = pool.submit(self._defaults, thread)
            try:
                result["models"] = models.result()
                result["modelsComplete"] = True
            except CodexError as exc:
                result["models"] = self.cached_model_options() or []
                errors["models"] = str(exc)
            try:
                result["skills"] = skills.result()
            except CodexError as exc:
                errors["skills"] = str(exc)
            try:
                plugins, servers, notes = integrations.result(timeout=0.35)
                result["plugins"], result["mcpServers"] = plugins, servers
                errors.update(notes)
            except TimeoutError:
                # The picker retries this section in the background. The same worker fills the cache.
                result["integrationsPending"] = True
            except CodexError as exc:
                errors["plugins"] = str(exc)
            result["defaults"] = defaults.result()
        result["auth"] = self.auth()
        if errors:
            result["errors"] = errors
        return result

    def startup_issue(self) -> str:
        """What Connections can show during crash backoff without launching another process."""
        return self._conn.startup_issue()

    def release_for_update(self) -> bool:
        """Stop this adapter's app-server while idle so the Codex CLI can be updated.

        Nothing is lost: the connection starts again on the next request. Refused while a turn
        runs or a thread (a goal or a chat) is still loaded in the app-server.
        """
        with self._lock:
            if self._runs or self._conn.busy():
                return False
        if not self._conn.alive and not self._conn.host_running:
            return self._conn.stop_idle()
        try:
            # A release check must never trigger the wedged-server kill/retry in _rpc.
            reply = self._conn.request("thread/loaded/list", {}, timeout=10)
        except CodexError:
            return False
        if not isinstance(reply, dict) or reply.get("data") != []:
            return False
        return self._conn.stop_idle()

    # -- sign-in -----------------------------------------------------------

    _PLANS = {"plus": "Plus", "pro": "Pro", "prolite": "Pro Lite", "promax": "Pro Max", "go": "Go", "free": "Free",
              "team": "Team", "business": "Business", "enterprise": "Enterprise", "edu": "Edu"}

    @checked("providers.codex.auth")
    def auth(self, force: bool = False) -> dict[str, Any]:
        """Who Codex is signed in as, from the app server's ``account/read`` (the plan only: no email, never a token)."""
        def load() -> dict[str, Any]:
            self._use_current_signin()
            reply = self._rpc("account/read", {}) or {}
            account = reply.get("account") if isinstance(reply.get("account"), dict) else None
            if account is None:
                if reply.get("requiresOpenaiAuth") is False:
                    return {"kind": "none-required", "label": "a model provider that needs no sign-in"}
                return {"kind": "signed-out", "label": "no sign-in"}
            if account.get("type") == "chatgpt":
                plan = self._PLANS.get(str(account.get("planType") or ""))
                return {"kind": "subscription", "label": f"your ChatGPT {plan} plan" if plan else "your ChatGPT account"}
            if account.get("type") == "apiKey":
                return {"kind": "api-key", "label": "an OpenAI API key"}
            return {"kind": "other", "label": "Amazon Bedrock" if account.get("type") == "amazonBedrock" else "another provider"}

        if force:
            self._drop_cache("auth")
        try:
            return self._cached("auth", 60.0, load)
        except CodexError as exc:
            if exc.code in {"app_server_backoff", "app_server_stopped", "app_server_start_failed"}:
                return {"kind": "unknown", "label": str(exc)}
            return {"kind": "unknown", "label": "an unknown setup"}

    @checked("providers.codex.login")
    def sign_in(self) -> dict[str, Any]:
        """Start Codex's own ChatGPT sign-in with a one-time code, which works from any device."""
        current = self.auth(force=True)
        if current.get("kind") == "subscription":
            return {"state": "signed-in", "auth": current}
        reply = self._rpc("account/login/start", {"type": "chatgptDeviceCode"}) or {}
        url, code = str(reply.get("verificationUrl") or ""), str(reply.get("userCode") or "")
        if not url.startswith("https://") or not code:
            raise CodexError("sign_in_failed", "Codex did not return a sign-in code. Try again in Settings, Connections.")
        return {"state": "code", "method": "device-code", "verificationUrl": url, "userCode": code, "auth": current,
                "message": "Open the link on any device, sign in to ChatGPT, and enter the code. Neyvia never sees your password."}

    def _defaults(self, thread: dict[str, Any]) -> dict[str, Any]:
        try:
            config = self._cached("config", 60.0, lambda: self._rpc("config/read", {}).get("config") or {})
        except CodexError:
            config = {}
        return {"model": thread.get("model") or config.get("model"),
                "effort": thread.get("reasoningEffort") or config.get("model_reasoning_effort"),
                "permissionMode": permission_mode_for(config.get("approval_policy"), config.get("sandbox_mode"))}

    def expire_models(self) -> None:
        # An update does not invalidate the last good list if the replacement CLI is still starting.
        with self._lock:
            if "models" in self._cache:
                self._cache["models"] = (float("-inf"), self._cache["models"][1])

    def cached_model_options(self) -> list[dict[str, Any]] | None:
        with self._lock:
            hit = self._cache.get("models")
            return hit[1] if hit else None

    def _models(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            models: list[dict[str, Any]] = []
            seen: set[str] = set()
            cursors: set[str] = set()
            incomplete = CodexError("incomplete_models", "Codex did not return a complete model list.")
            cursor = None
            self._use_current_signin()
            for _ in range(10):
                params: dict[str, Any] = {"limit": 100}
                if cursor:
                    params["cursor"] = cursor
                page = self._rpc("model/list", params)
                rows = page.get("data") if isinstance(page, dict) else None
                if not isinstance(rows, list) or not rows or page.get("partial") or page.get("error"):
                    raise incomplete
                for entry in rows:
                    model_id = (entry.get("model") or entry.get("id")) if isinstance(entry, dict) else None
                    if not isinstance(model_id, str) or not model_id.strip() or model_id in seen:
                        raise incomplete
                    seen.add(model_id)
                    if not model_listed(entry) or model_id.lower().startswith(DEPRECATED_CODEX_PREFIXES):
                        continue
                    levels = entry.get("supportedReasoningEfforts") or []
                    modalities = entry.get("inputModalities") or []
                    if not isinstance(levels, list) or not isinstance(modalities, list):
                        raise incomplete
                    efforts = [e.get("reasoningEffort") for e in levels if isinstance(e, dict)]
                    models.append({"id": model_id, "label": entry.get("displayName") or model_id,
                                   "efforts": [e for e in efforts if isinstance(e, str) and e], "defaultEffort": entry.get("defaultReasoningEffort"),
                                   "default": bool(entry.get("isDefault")), "description": str(entry.get("description") or "")[:200],
                                   "images": "image" in modalities})
                cursor = page.get("nextCursor")
                if not cursor:
                    if incomplete_listing(page) or ("nextCursor" not in page and len(rows) == params["limit"]):
                        raise incomplete
                    return models
                if not isinstance(cursor, str) or cursor in cursors:
                    raise incomplete
                cursors.add(cursor)
            raise incomplete
        with self._model_load:
            return self._cached("models", 300.0, load)

    def model_options(self) -> list[dict[str, Any]]:
        return self._models()

    def _skills(self, cwd: str | None) -> list[dict[str, Any]]:
        folder = cwd or os.getcwd()

        def load() -> list[dict[str, Any]]:
            found: dict[str, dict[str, Any]] = {}
            for entry in self._rpc("skills/list", {"cwds": [folder]}).get("data") or []:
                for skill in entry.get("skills") or []:
                    if not isinstance(skill, dict) or not skill.get("name"):
                        continue
                    interface = skill.get("interface") if isinstance(skill.get("interface"), dict) else {}
                    found.setdefault(skill["name"], {
                        "name": skill["name"], "label": interface.get("displayName") or skill["name"],
                        "description": str(interface.get("shortDescription") or skill.get("description") or "")[:200],
                        "enabled": bool(skill.get("enabled", True)), "scope": skill.get("scope"), "pluginId": skill.get("pluginId")})
            return sorted(found.values(), key=lambda s: str(s["name"]).lower())
        return self._cached(f"skills:{folder}", 60.0, load)

    def _integrations(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
        return self._cached("plugins", 60.0, self._load_integrations)

    def _load_integrations(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
        notes: dict[str, str] = {}
        installed = self._rpc("plugin/installed", {}, timeout=60)
        servers_raw: list[dict[str, Any]] = []
        cursor = None
        for _ in range(5):
            params: dict[str, Any] = {"limit": 100, "detail": "toolsAndAuthOnly"}
            if cursor:
                params["cursor"] = cursor
            try:
                page = self._rpc("mcpServerStatus/list", params, timeout=60)
            except CodexError as exc:
                notes["mcpServers"] = str(exc)
                break
            servers_raw += [s for s in page.get("data") or [] if isinstance(s, dict)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        apps: list[dict[str, Any]] = []
        try:
            apps = [a for a in self._rpc("app/list", {"limit": 100}, timeout=8).get("data") or [] if isinstance(a, dict)]
        except CodexError as exc:
            notes["apps"] = str(exc)
        plugins, servers, index = build_integrations(installed, servers_raw, apps)
        with self._lock:
            self._plugin_index = index
        return plugins, servers, notes

    @checked("providers.codex.plugin_login")
    def plugin_login(self, plugin_id: str) -> dict[str, Any]:
        """Start the sign-in for a plugin, app or MCP server; returns the URL to open."""
        self._integrations()
        with self._lock:
            entry = self._plugin_index.get(str(plugin_id))
        if entry is None:
            raise CodexError("plugin_unknown", "Codex does not list that plugin.")
        server = entry.get("loginServer")
        if server:
            result = self._rpc("mcpServer/oauth/login", {"name": server}, timeout=60)
            url = str(result.get("authorizationUrl") or "")
            if url.startswith(("https://", "http://")):
                self._drop_cache("plugins")
                return {"ok": True, "id": plugin_id, "authUrl": url, "server": server}
            raise CodexError("login_unavailable", "Codex did not return a sign-in link.")
        if str(entry.get("installUrl") or "").startswith(("https://", "http://")):
            return {"ok": True, "id": plugin_id, "authUrl": entry["installUrl"], "server": None}
        return {"ok": False, "id": plugin_id, "authUrl": None,
                "message": "Connect this in Codex: Settings, Plugins. Neyvia cannot start its sign-in."}


# -- helpers ---------------------------------------------------------------

def _goal_public(goal: dict[str, Any] | None) -> dict[str, Any] | None:
    if not goal:
        return None
    return {"text": str(goal.get("objective") or ""), "state": str(goal.get("status") or "active"),
            "tokenBudget": goal.get("tokenBudget"), "tokensUsed": goal.get("tokensUsed"),
            "timeUsedSeconds": goal.get("timeUsedSeconds"), "updatedAt": iso_from_seconds(goal.get("updatedAt"))}


@checked("providers.codex.input")
def _build_input(text: str, images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    if text:
        parts.append({"type": "text", "text": text, "text_elements": []})
    for image in images:
        mime = str(image.get("mime") or "")
        data = str(image.get("data") or "")
        if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"} or not data:
            raise CodexError("invalid_image", "An attached image is not readable.")
        if len(data) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
            raise CodexError("image_too_large", "An attached image is too large.")
        try:
            decoded = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise CodexError("invalid_image", "An attached image is not readable.") from exc
        if not decoded:
            raise CodexError("invalid_image", "An attached image is not readable.")
        if len(decoded) > MAX_IMAGE_BYTES:
            raise CodexError("image_too_large", "An attached image is too large.")
        parts.append({"type": "image", "url": f"data:{mime};base64,{data}"})
    return parts


def _load_media(ref: str, project: Callable[[], list[str]], *, named_only: bool = False) -> tuple[bytes, str, str]:
    from ..connected_chat_media import MAX_MEDIA_BYTES, TYPES, local_files
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)", ref)
    if match:
        if len(match[2]) > MAX_MEDIA_BYTES * 4 // 3 + 16:
            raise CodexError("media_too_large", "That image is too large.")
        try:
            return base64.b64decode(re.sub(r"\s+", "", match[2]), validate=True), match[1], "image"
        except (binascii.Error, ValueError) as exc:
            raise CodexError("media_invalid", "That image could not be decoded.") from exc
    if ref.startswith(("http://", "https://", "data:")):
        raise CodexError("media_remote", "Remote images are not fetched by Neyvia.")
    folder = next(iter(project()), None)
    for path in local_files(ref, folder):
        content_type = TYPES.get(path.suffix.lower())
        if named_only and not in_agent_place(path, folder):
            continue
        try:
            if content_type and path.is_file() and path.stat().st_size <= MAX_MEDIA_BYTES:
                return path.read_bytes(), content_type, path.name
        except (OSError, ValueError):
            continue
    raise CodexError("media_not_found", "That file is missing, too large or not an image.")


@checked("providers.codex.integrations")
def build_integrations(installed: dict[str, Any], servers: list[dict[str, Any]], apps: list[dict[str, Any]]
                       ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Merge plugin/installed, mcpServerStatus/list and app/list into option entries.

    A plugin is "connected" only when Codex shows evidence of it: its own MCP
    servers are up, or its connector's tools are exposed by ``codex_apps``.
    """
    connectors: dict[str, str] = {}  # lower-case connector name -> connector id
    server_entries: list[dict[str, Any]] = []
    for server in servers:
        name = str(server.get("name") or "")
        runtime, auth = server.get("runtimeStatus"), server.get("authStatus")
        if runtime in ("authenticationRequired",) or auth == "notLoggedIn":
            state = "needs_sign_in"
        elif runtime == "failed":
            state = "error"
        elif runtime == "disabled":
            state = "disabled"
        elif runtime in ("starting", "notStarted") and auth not in ("unsupported",):
            state = "starting"
        else:
            state = "connected"
        entry = {"name": name, "state": state, "authStatus": auth, "pluginId": server.get("pluginId"),
                 "toolCount": len(server.get("tools") or {})}
        server_entries.append(entry)
        for tool in (server.get("tools") or {}).values():
            meta = tool.get("_meta") if isinstance(tool, dict) and isinstance(tool.get("_meta"), dict) else {}
            if meta.get("connector_name"):
                connectors[str(meta["connector_name"]).lower()] = str(meta.get("connector_id") or "")
    app_by_name = {str(a.get("name") or "").lower(): a for a in apps}
    plugins: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    claimed_servers: set[str] = set()
    for marketplace in installed.get("marketplaces") or []:
        for plugin in marketplace.get("plugins") or []:
            if not isinstance(plugin, dict) or not plugin.get("installed"):
                continue
            interface = plugin.get("interface") if isinstance(plugin.get("interface"), dict) else {}
            label = str(interface.get("displayName") or plugin.get("name") or plugin.get("id"))
            own = [s for s in server_entries if s["pluginId"] == plugin.get("id")]
            claimed_servers.update(s["name"] for s in own)
            app = app_by_name.get(label.lower())
            remote = bool(plugin.get("remotePluginId")) or (plugin.get("source") or {}).get("type") == "remote" \
                or str(marketplace.get("name") or "").endswith("remote")
            login_server = next((s["name"] for s in own if s["state"] == "needs_sign_in"), None)
            if not plugin.get("enabled") or plugin.get("availability") != "AVAILABLE":
                state = "disabled"
            elif any(s["state"] == "error" for s in own):
                state = "error"
            elif login_server:
                state = "needs_sign_in"
            elif any(s["state"] == "starting" for s in own):
                state = "starting"
            elif own and all(s["state"] == "disabled" for s in own):
                state = "disabled"
            elif own:
                state = "connected"
            elif label.lower() in connectors:
                state = "connected"
            elif app is not None and app.get("isEnabled") is False:
                state = "disabled"
            elif app is not None and not app.get("isAccessible"):
                state = "needs_sign_in"
            elif remote and plugin.get("authPolicy") == "ON_INSTALL":
                state = "needs_sign_in"
            else:
                state = "connected"
            entry = {"id": f"plugin:{plugin.get('id')}", "label": label, "state": state, "kind": "plugin",
                     "description": str(interface.get("shortDescription") or "")[:200]}
            plugins.append(entry)
            index[entry["id"]] = {"loginServer": login_server, "installUrl": (app or {}).get("installUrl")}
    known_labels = {p["label"].lower() for p in plugins}
    for server in server_entries:
        if server["name"] in claimed_servers or server["name"] == "codex_apps" or server["authStatus"] == "unsupported" and server["state"] == "connected" and not server["toolCount"]:
            continue
        entry = {"id": f"mcp:{server['name']}", "label": server["name"], "state": server["state"], "kind": "mcp"}
        plugins.append(entry)
        index[entry["id"]] = {"loginServer": server["name"] if server["state"] == "needs_sign_in" else None}
    for name, connector_id in connectors.items():
        if name in known_labels:
            continue
        app = app_by_name.get(name) or {}
        plugins.append({"id": f"app:{connector_id or name}", "label": str(app.get("name") or name.title()), "state": "connected", "kind": "app"})
    return plugins, [{k: v for k, v in s.items() if k != "pluginId" or v} for s in server_entries], index
