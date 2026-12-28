"""Neyvia's own conversations (Native and Hybrid) as connected sessions.

The adapter reads the conversation store and sends turns through the same backend commands the
classic UI uses, so a Neyvia chat looks and streams like a Claude Code or Codex session in the
redesigned UI. It is built by ``create_adapter(backend)``, which the broker calls with the web
backend (``broker._build`` passes ``backend=``).

Category rule (``conversation_runtime`` and ``classify``). The runtime is the first of: the runtime
recorded on the conversation's latest turn (``runtimeId``), the conversation's route metadata, its
agent nodes' runtimes (orchestrations only). Then:

* ``neyvia-agent`` (also ``neyvia``, ``own``) is native;
* any other runtime (Codex, Claude Code, Hermes, ``fluxio-hybrid``, ...) is hybrid, and disagreeing
  routes are hybrid with no single runtime;
* a conversation that recorded no runtime anywhere is native with ``runtime=None``, so it always
  appears. (The classic UI files such a conversation under "unknown"; that is why Native chats
  without route metadata were missing from the browser.)

Session ids are ``external:neyvia:<deviceId>:<conversationId>``, the shape the broker routes on;
``neyvia:<conversationId>`` is accepted as an alias. Item ids and sequence numbers are described in
``neyvia_items``. Orchestration conversations are listed and readable, not continuable here.
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import binascii
import hashlib
import json
import logging
import os
import re
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..chat_stream import read_chat_stream, wait_chat_stream
from ..external_chat_inventory import _host
from ..shown_text import shown_request
from .broker import ConnectedError, make_session_id, parse_session_id
from .model import Capabilities, ContextUsage, Emit, Item, ItemsPage, SessionSummary, TurnOptions, may_hand_over, turn_stopped
from .neyvia_items import LiveTurn, TEXT_SLOT, _attachments as shown_attachments, hidden_activity, ordinal_of, seq_for, turn_items
from .neyvia_options import (DEFAULT_PERMISSION_MODE, NATIVE_RUNTIME, is_native, native_default, normalize_runtime,
                             parse_route_id, permission_mode_rows, refresh_loaded_models, route_id, route_rows, runtime_permission_modes,
                             runtime_rows, setup_state, start_route)
from .registry import APP_LABELS
from .. import proofs_a_sessions as _proofs
from .. import proofs_a_native_sessions as _native_proofs

ORCHESTRATION_REASON = ("Orchestration plans run from Neyvia's orchestration workspace. "
                        "Here they can be read but not continued.")
_POLL_SECONDS = 0.25
_TURNS_PER_PAGE = 40
_HISTORY_TURNS = 8
_FOREIGN_WINDOW_SECONDS = 300.0  # clock skew allowed between a saved user turn and its chat run
_RECENT_RUN_SECONDS = 24 * 3600
_HARNESS_SOURCES = frozenset({"neyvia-harness", "harness", "proof"})
_TERMINAL_STATUS = {"failed": "failed", "stopped": "interrupted", "cancelled": "interrupted",
                    "canceled": "interrupted", "incomplete": "interrupted", "interrupted": "interrupted"}
_DEFAULT_PROVIDERS = {"claude-code": "claude-code", "kimi-code": "kimi-code", "grok-build": "grok-build"}
# A turn's saved status that no longer changes; only these are kept across a restart ("running" may still turn into
# "completed" or "failed" on the same turn).
_ENDED_STATUS = frozenset({"completed", "failed", "cancelled", "canceled", "incomplete", "interrupted", "stopped",
                           "input_required", "stop_unconfirmed"})
_IMAGE_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _epoch(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# -- operator questions ------------------------------------------------------------------------


def pending_request_for(row: dict[str, Any]) -> dict[str, Any]:
    """A waiting Neyvia question in the shape ``PendingCard`` renders for every connected app.

    The question's durable id is the request id, so answering names the exact question. Options
    become buttons; the question's context (when it has one) is the card's detail line.
    """
    question: dict[str, Any] = {"id": str(row.get("questionId") or ""), "question": str(row.get("question") or "")}
    options = [{"label": str(option)} for option in (row.get("options") or []) if str(option).strip()]
    if options:
        question["options"] = options
    request: dict[str, Any] = {"requestId": str(row.get("questionId") or ""), "kind": "question", "questions": [question]}
    detail = str(row.get("context") or "").strip()
    if detail:
        from ..agent_questions import resume_context
        context = resume_context(row)
        if context:
            request["context"] = context
        else:
            request["detail"] = detail
    if row.get("title"):
        request["title"] = str(row["title"])
    if row.get("acrossTurns"):
        request["acrossTurns"] = True
        if row.get("createdAt"):
            request["createdAt"] = row["createdAt"]
        # Neyvia's own stop: its detail line is the why, not the agent's last words. An agent's own question says "agent".
        request["askedBy"] = row.get("askedBy") or "neyvia"
    leaves = [{"label": str(item.get("label") or "")[:40], "value": str(item.get("value") or "")[:1400]}
              for item in row.get("leaves") or [] if isinstance(item, dict) and item.get("value")]
    if leaves:
        request["leaves"] = leaves[:4]  # a send / pay stop: exactly what would leave, so Paul decides from the card
    return shown_request(request)


# -- category ----------------------------------------------------------------------------------


def _ids_of(routes: Any) -> list[str]:
    rows = routes if isinstance(routes, list) else list(routes.values()) if isinstance(routes, dict) else []
    found: list[str] = []
    for row in rows:
        value = next((row.get(key) for key in ("runtimeId", "runtime_id", "runtime", "harnessId", "harness_id")
                      if isinstance(row, dict) and row.get(key)), "")
        if value and normalize_runtime(value) not in found:
            found.append(normalize_runtime(value))
    return found


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_runtime(args[0], result))
def conversation_runtime(row: dict[str, Any]) -> str:
    """The runtime a conversation used; '' when nothing recorded one, 'mixed-routes' when they disagree."""
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    route = next((item for item in (metadata.get("routeSelection"), metadata.get("route")) if isinstance(item, dict)), {})
    for source in (row, metadata, route):
        for key in ("runtimeId", "runtime_id", "runtime", "harnessId", "harness_id"):
            if source.get(key) and isinstance(source.get(key), str):
                return normalize_runtime(source[key])
    ids = _ids_of(metadata.get("routeSnapshot"))
    return ids[0] if len(ids) == 1 else "mixed-routes" if ids else ""


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_category(args[0], result))
def classify(runtime: str) -> tuple[str, str | None]:
    """(category, runtime) for a conversation's runtime; see the module docstring."""
    if not runtime:
        return "native", None
    if is_native(runtime):
        return "native", NATIVE_RUNTIME
    return "hybrid", None if runtime == "mixed-routes" else normalize_runtime(runtime)


# -- runs --------------------------------------------------------------------------------------


@dataclass
class _Run:
    run_id: str
    conversation_id: str
    turn_id: str  # the assistant turn id: it names the chat stream and the chat run
    live: LiveTurn
    stop: bool = False
    cancel_sent: float = 0.0
    cancel_ok: bool = False
    stop_source: str = "user"
    stop_reason: str = ""
    abandoned: bool = False  # its agent process is gone and the broker ended the run: stop following it
    agent_error: str | None = None  # the last error the agent reported on its stream
    finalizing: bool = False  # The backend returned; this host is reconciling its result.
    author: str = "person"  # who wrote this turn's message
    words: str | None = None  # and what they wrote of it (authors.TURN_WORDS)


@dataclass
class _Context:
    active: dict[str, str] = field(default_factory=dict)  # conversation id -> live owner
    pending: set[str] = field(default_factory=set)  # conversations with a question waiting for an answer
    workspaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    latest_status: dict[str, str] = field(default_factory=dict)
    last_user: dict[str, str] = field(default_factory=dict)
    last_assistant: dict[str, str] = field(default_factory=dict)
    # Outside-agent chats' reported state, read once per listing: each read parses the whole bus value, and a list of
    # 1000 chats did it twice per chat (plus again in its summary check), two thirds of the live service's CPU (8 Dec).
    harness_observed: dict[str, Any] | None = None
    harness_agents: dict[str, Any] | None = None


@dataclass
class _ListingContext:
    lock: Any = field(default_factory=threading.Lock)
    value: _Context | None = None
    stamp: tuple = ()
    refreshed_at: float = 0.0
    computations: int = 0
    hits: int = 0


# Harness adapters inherit NeyviaAdapter but have separate instances. Only the historical
# SQL projection is shared; live owners, questions and action-scoped reads stay fresh.
_LISTING_CONTEXT_TTL = 3.0
_LISTING_CONTEXTS: OrderedDict[str, _ListingContext] = OrderedDict()
_LISTING_CONTEXTS_LOCK = threading.Lock()


class NeyviaAdapter:
    app = "neyvia"
    hands_over = True  # model.may_hand_over

    def __init__(self, backend: Any):
        self._backend = backend
        self._runs: dict[str, _Run] = {}
        self._unproven: dict[str, str] = {}  # run id -> turn id of stops that could not be confirmed (stop_left)
        self._lock = threading.RLock()
        # conversation_id -> (latest dialogue turn_id, its status). A turn's metadata can be megabytes, so its
        # status is read once per turn instead of on every listing refresh (11 Nov: 23 s per cold refresh).
        self._status_by_turn: dict[str, tuple[str, Any]] = {}

    # -- backend access -------------------------------------------------------------------------

    def _root(self) -> Path:
        return Path(self._backend.root)

    def _store(self) -> Any:
        if hasattr(type(self._backend), "conversation_store"):
            return self._backend.conversation_store
        return self._backend.neyvia_mcp.conversations

    def _dispatch(self, command: str, payload: dict[str, Any]) -> Any:
        return self._backend.dispatch(command, payload)

    def available(self) -> tuple[bool, str | None]:
        if not callable(getattr(self._backend, "dispatch", None)):
            return False, "The Neyvia adapter is not attached to the Neyvia backend on this PC."
        try:
            self._store()
        except Exception as exc:  # noqa: BLE001 - reported as the reason the source is unavailable
            return False, f"Neyvia conversations could not be opened: {str(exc)[:200]}"
        return True, None

    @staticmethod
    def _sid(conversation_id: str) -> str:
        return make_session_id("neyvia", _host()["deviceId"], conversation_id)

    @staticmethod
    def _conversation_id(session_id: str) -> str:
        parsed = parse_session_id(session_id)
        if parsed and parsed[0] == "neyvia":
            return parsed[2]
        if str(session_id).startswith("neyvia:") and len(str(session_id)) > 7:
            return str(session_id)[7:]
        raise FileNotFoundError(str(session_id))

    def _query(self, sql: str, args: tuple = ()) -> list[Any]:
        # The store offers no call for these narrow reads, and loading whole turns (their metadata
        # can be megabytes) to answer them would make every list and send slow.
        with self._store()._connection() as connection:
            return connection.execute(sql, args).fetchall()

    def _turn_ids(self, conversation_id: str) -> list[str]:
        return [row[0] for row in self._query(
            "SELECT turn_id FROM conversation_turns WHERE conversation_id = ? ORDER BY created_at, turn_id", (conversation_id,))]

    def _last_route(self, conversation_id: str) -> tuple[str, str, str, str] | None:
        rows = self._query(
            "SELECT json_extract(metadata_json, '$.runtimeResult.runtime', '$.runtimeResult.route.provider', "
            "'$.runtimeResult.route.model', '$.runtimeResult.route.effort') FROM conversation_turns "
            "WHERE conversation_id = ? AND json_extract(metadata_json, '$.runtimeResult.runtime') IS NOT NULL "
            "ORDER BY created_at DESC, turn_id DESC LIMIT 1", (conversation_id,))
        values = json.loads(rows[0][0]) if rows and rows[0][0] else None
        return tuple(str(value or "") for value in values) if values else None  # type: ignore[return-value]

    def _connected_since(self, conversation_id: str, last: tuple[str, ...] | None, rows: Any = None,
                         setup: Any = None) -> tuple[str, str, str] | None:
        """The agent a chat takes that was opened before any was connected: it never got an answer, nobody chose its model,
        and the one it was given cannot answer here now. None for every other chat, which keeps its own."""
        if not last or self._query("SELECT 1 FROM conversation_turns WHERE conversation_id = ? AND role = 'assistant' "
                                   "AND source <> 'backend-runtime-error' LIMIT 1", (conversation_id,)):
            return None
        setup = setup or setup_state(self._root(), self._backend)
        if tuple(last[:2]) not in setup[0]:
            return None
        route = start_route(self._root(), self._backend, rows, setup)
        if route[:2] == tuple(last[:2]) or route[:2] in setup[0]:
            return None
        from .broker import loaded_broker
        broker = loaded_broker(self._root())
        runs = broker.store.session_runs(self._sid(conversation_id)) if broker else []
        # A run from before the choice was kept says nothing about it: only Neyvia's own default counts as not chosen then.
        own = tuple(last[:3]) == (NATIVE_RUNTIME, "openai-codex", native_default(self._root()))
        return None if not runs or any(run.get("modelPicked", not own) for run in runs) else route

    def connected_since(self, session_id: str) -> tuple[str, str, str] | None:
        """``_connected_since`` for the broker, which otherwise repeats the chat's last model."""
        conversation_id = self._conversation_id(session_id)
        return self._connected_since(conversation_id, self._last_route(conversation_id))

    def _history(self, conversation_id: str) -> list[dict[str, str]]:
        rows = self._query(
            "SELECT role, content FROM conversation_turns WHERE conversation_id = ? AND meaningful = 1 "
            "AND role IN ('user', 'assistant') AND turn_kind = 'dialogue' ORDER BY created_at DESC, turn_id DESC LIMIT ?",
            (conversation_id, _HISTORY_TURNS))
        from ..memory_recall import visible_chat_text
        return [{"role": role, "text": visible_chat_text(content) if role == "user" else content}
                for role, content in reversed(rows) if str(content).strip()]

    def _workspaces(self) -> dict[str, dict[str, Any]]:
        from .answers import _unchanged
        path = self._root() / ".agent_control" / "workspaces.json"
        try:
            rows = _unchanged(path, lambda: json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}
        return {str(row["workspace_id"]): row for row in rows if isinstance(row, dict) and row.get("workspace_id")}

    # -- list -----------------------------------------------------------------------------------

    def _pending_questions(self) -> set[str]:
        from ..agent_questions import list_questions

        try:
            rows = list_questions(self._root())
        except (OSError, ValueError):
            return set()
        return {str(row.get(key)) for row in rows for key in ("conversationId", "sessionId") if row.get(key)}

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_foreign(kwargs, result))
    def _foreign_runs(self) -> dict[str, str]:
        """Chat runs started elsewhere (the classic UI, a phone), attributed to their conversation.

        A chat run records its turn id and start time, not its conversation, so a running run is
        matched to the conversation whose newest saved turn is a user turn awaiting its reply and
        whose request time is closest to the run's start (within ``_FOREIGN_WINDOW_SECONDS``).
        """
        from .foreign_live import running

        folder = self._root() / ".agent_control" / "chat_runs"
        with self._lock:
            own = {run.turn_id for run in self._runs.values()}
        runs: list[tuple[str, float]] = []
        # One directory listing gives every file's clock on Windows (DirEntry.stat reads the listing), so the
        # hundreds of finished run files cost nothing; glob + Path.stat paid one system call each on every read
        # and listing (10 Dec: 662 files, the busiest leaf of the idle service).
        import os
        try:
            entries = [entry for entry in os.scandir(folder) if entry.name.endswith(".json")]
        except OSError:
            entries = []
        cutoff = time.time() - _RECENT_RUN_SECONDS
        for entry in entries:
            path = Path(entry.path)
            if path.stem in own:
                continue
            try:
                if entry.stat().st_mtime <= cutoff:
                    continue
                state = json.loads(path.read_text(encoding="utf-8"))
                if state.get("state") == "running" and running(self._root(), path.stem):
                    runs.append((path.stem, float(state.get("startedAt") or 0)))
            except (OSError, ValueError, TypeError):
                continue
        if not runs:
            return {}
        waiting = self._query(
            "SELECT c.conversation_id, t.created_at FROM conversations c JOIN conversation_turns t ON t.turn_id = "
            "(SELECT turn_id FROM conversation_turns WHERE conversation_id = c.conversation_id AND meaningful = 1 "
            "ORDER BY created_at DESC, turn_id DESC LIMIT 1) WHERE c.deleted_at IS NULL AND c.kind = 'chat' "
            "AND t.role = 'user' AND c.last_meaningful_activity_at >= ?",
            (datetime.fromtimestamp(time.time() - _RECENT_RUN_SECONDS * 2, timezone.utc).isoformat(),))
        pairs = sorted((abs((_epoch(created) or 0) - started), turn, cid) for turn, started in runs for cid, created in waiting
                       if _epoch(created) and abs((_epoch(created) or 0) - started) <= _FOREIGN_WINDOW_SECONDS)
        matched: dict[str, str] = {}
        used: set[str] = set()
        for _, turn, cid in pairs:
            if turn not in used and cid not in matched:
                matched[cid] = turn
                used.add(turn)
        return matched

    def _listing_context(self) -> _Context:
        database = Path(getattr(self._store(), "database_path", self._root() / ".agent_control" / "crashproof.sqlite3")).resolve()
        key = str(database)
        with _LISTING_CONTEXTS_LOCK:
            entry = _LISTING_CONTEXTS.setdefault(key, _ListingContext())
            _LISTING_CONTEXTS.move_to_end(key)
            while len(_LISTING_CONTEXTS) > 16:
                _LISTING_CONTEXTS.popitem(last=False)
        # One flight per database, including across all the source-harness instances.
        # A file/WAL change invalidates immediately; the TTL also bounds unseen writes.
        def read_stamp() -> tuple:
            stamp = []
            for path in (database, Path(str(database) + "-wal")):
                try:
                    stat = path.stat()
                    stamp.append((stat.st_mtime_ns, stat.st_size))
                except FileNotFoundError:
                    stamp.append(None)
            return tuple(stamp)

        with entry.lock:
            stamp = read_stamp()
            if entry.value is None or entry.stamp != stamp or time.monotonic() - entry.refreshed_at >= _LISTING_CONTEXT_TTL:
                started = time.monotonic()
                value = self._read_context()
                # Closing the last SQLite reader can checkpoint/remove the WAL. Keep
                # the post-read stamp so that maintenance does not trigger a second flight.
                entry.value, entry.stamp, entry.refreshed_at = value, read_stamp(), time.monotonic()
                entry.computations += 1
                logging.getLogger(__name__).debug("listing context refresh=%s seconds=%.4f", entry.computations, entry.refreshed_at - started)
            else:
                entry.hits += 1
            return entry.value

    def _context(self, conversation_ids: list[str] | None = None) -> _Context:
        saved = self._listing_context() if conversation_ids is None else self._read_context(conversation_ids)
        with self._lock:
            active = {run.conversation_id: "neyvia" for run in self._runs.values()}
        for cid in self._foreign_runs():
            active.setdefault(cid, "app")
        # The broker projects waiting questions for list rows in one bulk read. Only
        # scoped transcript/child reads need this adapter-level question lookup.
        return _Context(active=active, pending=self._pending_questions() if conversation_ids is not None else set(),
                        workspaces=self._workspaces(),
                        latest_status=dict(saved.latest_status), last_user=dict(saved.last_user),
                        last_assistant=dict(saved.last_assistant))

    def _latest_status(self, scope: str, args: tuple) -> dict[str, Any]:
        """Each chat's latest meaningful dialogue status. The turn ids come from the covering index alone; only
        turns not seen before have their (possibly megabyte) metadata read."""
        self._load_memos()
        latest_turn = dict(self._query(
            "SELECT c.conversation_id, (SELECT t.turn_id FROM conversation_turns t "
            "WHERE t.conversation_id = c.conversation_id AND t.meaningful = 1 AND t.turn_kind = 'dialogue' "
            "ORDER BY t.created_at DESC, t.turn_id DESC LIMIT 1) "
            "FROM conversations c WHERE c.deleted_at IS NULL" + scope, args))
        with self._lock:
            known = dict(self._status_by_turn)
        missing = [turn for cid, turn in latest_turn.items() if turn and known.get(cid, ("",))[0] != turn]
        fresh: dict[str, Any] = {}
        for start in range(0, len(missing), 400):
            chunk = missing[start:start + 400]
            fresh.update(dict(self._query(
                "SELECT turn_id, CASE WHEN role = 'assistant' THEN json_extract(metadata_json, '$.runtimeResult.status') END "
                "FROM conversation_turns WHERE turn_id IN (" + ",".join("?" for _ in chunk) + ")", tuple(chunk))))
        result: dict[str, Any] = {}
        with self._lock:
            for cid, turn in latest_turn.items():
                if not turn:
                    result[cid] = None
                elif turn in fresh:
                    self._status_by_turn[cid] = (turn, fresh[turn])
                    self._memo_dirty = True
                    result[cid] = fresh[turn]
                else:
                    result[cid] = known.get(cid, (turn, None))[1]
        return result

    def _read_context(self, conversation_ids: list[str] | None = None) -> _Context:
        # The conversation lifecycle can remain 'active' after its runtime failed. Read only
        # each chat's latest meaningful dialogue receipt, never an older failed task.
        # Keep the latest-turn lookup inside a scalar subquery. The equivalent join
        # lets SQLite pull historical receipt JSON into the outer loop (50 s on
        # the 4 Nov live store). A chat read also needs only its own status.
        scope = ""
        args: tuple = ()
        if conversation_ids is not None:
            scope = " AND c.conversation_id IN (" + ",".join("?" for _ in conversation_ids) + ")"
            args = tuple(conversation_ids)
        latest = self._latest_status(scope, args) if conversation_ids != [] else {}
        last_user = dict(self._query("SELECT c.conversation_id, (SELECT MAX(t.created_at) FROM conversation_turns t INDEXED BY idx_conversation_turns_status "
                                    "WHERE t.conversation_id=c.conversation_id AND t.role='user' AND t.meaningful=1) "
                                    "FROM conversations c WHERE c.deleted_at IS NULL" + scope, args)) if conversation_ids != [] else {}
        last_assistant = dict(self._query("SELECT c.conversation_id, (SELECT MAX(t.created_at) FROM conversation_turns t INDEXED BY idx_conversation_turns_status "
                                         "WHERE t.conversation_id=c.conversation_id AND t.role='assistant' AND t.meaningful=1) "
                                         "FROM conversations c WHERE c.deleted_at IS NULL" + scope, args)) if conversation_ids != [] else {}
        return _Context(latest_status=latest, last_user=last_user, last_assistant=last_assistant)

    def _node_runtimes(self, conversation_ids: list[str]) -> dict[str, str]:
        if not conversation_ids:
            return {}
        marks = ",".join("?" for _ in conversation_ids)
        found: dict[str, list[str]] = {}
        for cid, runtime in self._query(
                f"SELECT conversation_id, runtime FROM agent_nodes WHERE runtime != '' AND conversation_id IN ({marks})",
                tuple(conversation_ids)):
            found.setdefault(cid, [])
            if normalize_runtime(runtime) not in found[cid]:
                found[cid].append(normalize_runtime(runtime))
        return {cid: ids[0] if len(ids) == 1 else "mixed-routes" for cid, ids in found.items()}

    def _status(self, row: dict[str, Any], context: _Context) -> tuple[str, str | None]:
        cid = row["conversationId"]
        if (row.get("metadata") or {}).get("externalPack"):
            from ..harness_mod_sessions import working_until
            if context.harness_observed is None:
                from ..ui_command_bus import bus_for
                bus = bus_for(self._root())
                context.harness_observed = bus.get("harnessModSessions", {}) or {}
                context.harness_agents = bus.get("harnessModAgents", {}) or {}
            observed = context.harness_observed.get(cid, {})
            # Five minutes after a working report, longer while its own reported sub-agents or a wait are live.
            until = working_until(observed, (context.harness_agents or {}).get(cid))
            if until is not None and time.time() < until: return "working", "app"
            return ("failed" if observed.get("state") == "error" else "idle"), None
        if cid in context.active:
            return "working", context.active[cid]
        if row.get("settledAt"):
            return "idle", None  # a settled conversation is done, whatever it once asked
        # Persisted attention flags describe history, not an answerable card.
        # The broker projects actual durable requests with their relevance.
        saved = str(context.latest_status.get(cid) or "").lower()
        return _TERMINAL_STATUS.get(saved, _TERMINAL_STATUS.get(str(row.get("status") or "").lower(), "idle")), None

    def _capabilities(self, row: dict[str, Any], category: str, runtime: str | None) -> Capabilities:
        if (row.get("metadata") or {}).get("externalPack"):
            return Capabilities(continue_session=True, reason="Replies wait in the outside agent's inbox until it checks. This chat does not start or stop its harness.")
        if row["kind"] != "chat":
            return Capabilities(reason=ORCHESTRATION_REASON)
        return Capabilities(continue_session=True, new_session=True, stop=True, images=True,
                            steer=category == "native" and is_native(runtime or NATIVE_RUNTIME),
                            goal=category == "native" and is_native(runtime or NATIVE_RUNTIME),
                            compact=category == "native" and is_native(runtime or NATIVE_RUNTIME)
                                    and self._native_compact_supported(str(row.get("conversationId") or ""),
                                                                       (row.get("updatedAt"), row.get("lastMeaningfulActivityAt"))),
                            model_choice=True, effort_choice=True, permission_choice=True)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_summary(args[0], args[1], args[2], args[3], result))
    def _summary(self, row: dict[str, Any], context: _Context, node_runtime: str = "") -> SessionSummary:
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        category, runtime = classify(conversation_runtime(row) or node_runtime)
        workspace = context.workspaces.get(str(row.get("workspaceId") or ""), {})
        cwd = next((str(value) for value in (metadata.get("workspacePath"), metadata.get("executionRoot"), workspace.get("root_path"))
                    if isinstance(value, str) and value.strip()), None)
        project = row.get("projectId") or workspace.get("name") or (Path(cwd).name if cwd else None) or None
        status, owner = self._status(row, context)
        host = _host()
        origin = "neyvia-harness" if metadata.get("origin") == "neyvia-harness" or metadata.get("harness") is True \
            or metadata.get("source") in _HARNESS_SOURCES else "user"
        outside = None
        if metadata.get("externalPack"):
            own = (context.harness_agents or {}).get(row["conversationId"]) or {}
            outside = {"key": str(metadata["externalPack"].get("session") or ""),
                       "busy": bool(own.get("waitingOn")) or any(agent.get("state") in ("working", "waiting")
                                                                 for agent in own.get("agents") or [])}
            if metadata.get("parentSessionId"):
                outside["parent"] = str(metadata["parentSessionId"])
        # Reuse the stamp-checked route used by the Compact control. A native
        # chat's last selected local model is meaningful even without a live run.
        capabilities = self._capabilities(row, category, runtime)
        saved_model = None
        if category == "native" and capabilities.model_choice:
            route = self._route_for_stamp(row["conversationId"], (row.get("updatedAt"), row.get("lastMeaningfulActivityAt")))
            from ..local_models import PROVIDER, REMOTE, true_route
            if route and len(route) >= 3 and route[1] in {PROVIDER, *REMOTE} and route[2]:
                saved_model = true_route(self._root(), route_id(*route[:3]), look=False)  # the id the model menu has for it
        return SessionSummary(
            id=self._sid(row["conversationId"]), app="neyvia", title=self._title(row), model=saved_model,
            updated_at=row.get("lastMeaningfulActivityAt") or row.get("updatedAt"), created_at=row.get("createdAt"),
            last_user_at=context.last_user.get(row["conversationId"]),
            last_assistant_at=context.last_assistant.get(row["conversationId"]),
            cwd=cwd, project=project, git_branch=row.get("branch") or None, status=status,  # type: ignore[arg-type]
            status_since=row.get("updatedAt") if status != "idle" else None, live_owner=owner,  # type: ignore[arg-type]
            origin=origin, host_device_id=host["deviceId"], host_device_name=host["deviceName"],  # type: ignore[arg-type]
            archived=bool(row.get("archivedAt")), capabilities=capabilities,
            category=category, runtime=runtime, outside=outside)  # type: ignore[arg-type]

    def _title(self, row: dict[str, Any]) -> str:
        title = str(row.get("title") or "Conversation")
        from ..memory_recall import visible_chat_text
        visible = visible_chat_text(title).strip()
        if visible != title or not title.startswith("<neyvia-memory>"):
            return visible.splitlines()[0][:160] if visible else "Conversation"
        # Chats saved between 13 and 14 Oct stored the model's recall packet in the first turn and the title.
        from ..memory_recall import visible_chat_text
        first = self._query("SELECT content FROM conversation_turns WHERE conversation_id = ? AND role = 'user' "
                            "ORDER BY created_at, turn_id LIMIT 1", (row["conversationId"],))
        text = visible_chat_text(str(first[0][0])).strip() if first else ""
        return text.splitlines()[0][:160] if text else "Conversation"

    def list_sessions(self, *, include_archived: bool = False) -> list[SessionSummary]:
        rows = self._store().list_conversations(include_archived=True, limit=None)
        rows = [row for row in rows if not (row.get("metadata") or {}).get("sourceHarness")]
        if not include_archived:
            rows = [row for row in rows if not row.get("archivedAt")]
        context = self._context()
        unlabeled = [row["conversationId"] for row in rows if row["kind"] == "orchestration" and not conversation_runtime(row)]
        nodes = self._node_runtimes(unlabeled)
        summaries = [self._summary(row, context, nodes.get(row["conversationId"], "")) for row in rows]
        if self.__dict__.get("_memo_dirty"):
            threading.Thread(target=self._save_memos, name="neyvia-list-memo", daemon=True).start()
        return summaries

    # The listing's two memos (each chat's latest status by turn, its last model route by stamp) were empty after every
    # restart: the first list read every chat's latest turn metadata again (about 1.7 s of the 2.4 s, 18 Dec). They are
    # kept in one small file and every entry is still checked against its turn id or the chat's stamp before use.
    # Off: NEYVIA_LIST_MEMO=0.
    def _memo_path(self) -> Path:
        return self._root() / ".agent_control" / "neyvia_list_memo.json"

    def _load_memos(self) -> None:
        with self._lock:
            if self.__dict__.get("_memos_loaded") or os.environ.get("NEYVIA_LIST_MEMO", "1") == "0":
                return
            self._memos_loaded = True
            try:
                saved = json.loads(self._memo_path().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if not isinstance(saved, dict):
                return
            for cid, value in (saved.get("status") or {}).items():
                if isinstance(value, list) and len(value) == 2 and value[1] in _ENDED_STATUS:
                    self._status_by_turn.setdefault(str(cid), (str(value[0]), value[1]))
            memo = self.__dict__.setdefault("_route_memo", {})
            for cid, value in (saved.get("route") or {}).items():
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], list) and (value[1] is None or isinstance(value[1], list)):
                    memo.setdefault(str(cid), (tuple(value[0]), tuple(str(part) for part in value[1]) if value[1] else None))

    def _save_memos(self) -> None:
        if os.environ.get("NEYVIA_LIST_MEMO", "1") == "0":
            return
        with self.__dict__.setdefault("_memo_write", threading.Lock()):
            with self._lock:
                self._memo_dirty = False
                status = {cid: list(entry) for cid, entry in self._status_by_turn.items() if entry[1] in _ENDED_STATUS}
                route = {cid: [list(stamp), list(found) if found else None]
                         for cid, (stamp, found) in self.__dict__.get("_route_memo", {}).items() if stamp is not None}
            path = self._memo_path()
            temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
            try:
                temporary.write_text(json.dumps({"status": status, "route": route}, separators=(",", ":")), encoding="utf-8")
                os.replace(temporary, path)
            except OSError:
                temporary.unlink(missing_ok=True)  # a cache: the next listing writes it again

    def turn_activity(self, session_id: str, turn_id: str, start: int = 0) -> list[Item]:
        """The rows one turn folded into its "more activity" notice: a running turn's from memory, a saved one's
        rebuilt from its receipt (KeyError when the turn is not in this conversation)."""
        cid = self._conversation_id(session_id)
        with self._lock:
            live = next((run.live for run in self._runs.values() if run.conversation_id == cid and run.turn_id == turn_id), None)
        if live is not None:
            return live.hidden_items()
        turn = self._store().get_turn(turn_id, hydrate=False)
        if str(turn.get("conversationId") or cid) != cid:
            raise KeyError(turn_id)
        return hidden_activity(turn, start, self._commands(turn))

    def _commands(self, turn: dict[str, Any]) -> Any:
        """The turn's command lines, exit codes and durations from its stream, read only if a saved command call lacks one,
        and then once for the whole turn: every old command row lacks its exit code, and a look per row made a long chat's
        page about a second slower to open (991 rows, 2 Nov)."""
        from ..chat_stream import stream_command_facts
        root, turn_id, read = self._root(), turn.get("turnId"), []
        def facts() -> dict[str, Any]:
            if not read:
                read.append(stream_command_facts(root, turn_id))
            return read[0]
        return facts

    def _compactions(self, turn: dict[str, Any]) -> Any:
        """The turn's measured compactions from its stream, read only for a turn whose receipt shows one."""
        from ..chat_stream import stream_compactions
        return lambda: stream_compactions(self._root(), turn.get("turnId"))

    def session_summary(self, session_id: str) -> SessionSummary:
        """One conversation by its id, without listing the others (KeyError when it does not exist): right after a
        restart the first list requests are still running."""
        row = self._row(self._conversation_id(session_id))
        unlabeled = [row["conversationId"]] if row["kind"] == "orchestration" and not conversation_runtime(row) else []
        return self._summary(row, self._context([row["conversationId"]]), self._node_runtimes(unlabeled).get(row["conversationId"], ""))

    def live_status(self) -> dict[str, tuple[str, str | None]]:
        return {self._sid(cid): ("working", owner) for cid, owner in self._context([]).active.items()}

    def running_sessions(self) -> list[SessionSummary]:
        """Active and waiting conversations only."""
        context = self._context()
        store = self._store()
        # Read the light conversation records, never their transcript or semantic payloads.
        rows = [store._conversation_from_row(row) for row in self._query(
            "SELECT * FROM conversations WHERE deleted_at IS NULL "
            "ORDER BY last_meaningful_activity_at DESC, conversation_id")]
        active = [row for row in rows if self._status(row, context)[0] in
                  ("working", "waiting_approval", "waiting_input")]
        unlabeled = [row["conversationId"] for row in active if row["kind"] == "orchestration"
                     and not conversation_runtime(row)]
        nodes = self._node_runtimes(unlabeled)
        found = []
        for row in active:
            if (row.get("metadata") or {}).get("sourceHarness"):
                continue
            route = self._last_route(row["conversationId"])
            if route:
                row["runtimeId"] = route[0]
            found.append(self._summary(row, context, nodes.get(row["conversationId"], "")))
        return found

    # -- read -----------------------------------------------------------------------------------

    def _row(self, conversation_id: str) -> dict[str, Any]:
        # Chat reads poll this: the semantic projection (mission + up to 100 workspace objects, often MBs of JSON)
        # is not used here, and decoding it on every poll kept the service at 1-2 cores (2 Nov).
        row = self._store().get_conversation(conversation_id, include_semantic=False)  # KeyError when it does not exist
        if row.get("deletedAt"):
            raise KeyError(conversation_id)
        route = self._last_route(conversation_id)
        row["runtimeId"] = route[0] if route else ""
        return row

    def _window(self, conversation_id: str, ids: list[str], upper: int, count: int) -> tuple[list[dict[str, Any]], int]:
        """The ``count`` turns before ordinal ``upper`` (plus one earlier, as a route baseline) and their first ordinal."""
        boundary = ids[upper] if upper < len(ids) else ""
        page = self._store().get_conversation_page(conversation_id, turn_limit=count + 1, before_turn_id=boundary)
        turns = page["turns"]
        return turns, upper - len(turns)

    def read_for_search(self, session_id: str, *, before_seq: int | None = None, limit: int = 200):
        # Search the same bounded, public tool/output projection as the chat.
        # An explicit upper cursor avoids read()'s initial runtime warm-up.
        return self.read(session_id, before_seq=before_seq if before_seq is not None else 2**63 - 1, limit=limit)

    def _read_dialogue_for_search(self, session_id: str, *, before_seq: int | None = None, limit: int = 200):
        """Visible saved text only: no runtime warming, workspace or child scan.

        Search pagination uses database insertion IDs internally, independently
        of the conversation's public display sequence and live cursor.
        """
        from types import SimpleNamespace
        from ..memory_recall import visible_chat_text
        cid = self._conversation_id(session_id)
        budget = max(1, min(int(limit), 200))
        rows = self._query(
            "SELECT rowid, role, substr(content, 1, 256001) FROM conversation_turns "
            "WHERE conversation_id = ? AND meaningful = 1 AND turn_kind = 'dialogue' "
            "AND role IN ('user', 'assistant') AND (? IS NULL OR rowid < ?) "
            "ORDER BY rowid DESC LIMIT ?", (cid, before_seq, before_seq, budget + 1))
        items = [Item(id=f"search:{seq}", seq=seq, kind=role,
                      data={"text": visible_chat_text(text) if role == "user" else text})
                 for seq, role, text in rows[:budget]]
        return SimpleNamespace(items=items, has_earlier=len(rows) > budget)

    def find_saved(self, session_ids: list[str], text: str, literal: bool, also: re.Pattern[str] | None = None) -> dict[str, str]:
        """Which of these chats say this, from the word index saved with them, each with an excerpt: for the chats the
        search in memory has no room for. Only what a person sees in the chat counts, as in _read_dialogue_for_search."""
        from ..memory_recall import visible_chat_text

        from ..search_words import indexed, plain as spelled, quoted, readable, terms, unspaced

        def plain(value: str) -> str:  # as the saved index reads words: without accents and capitals
            return "".join(sign for sign in unicodedata.normalize("NFKD", value) if not unicodedata.combining(sign)).casefold()
        asked = terms(text)
        inside = [word for word in asked if unspaced(word)]  # writing without spaces: found anywhere in the text, as it is spelled
        words = [part for word in asked if word not in inside for part in re.findall(r"[^\W_]+", plain(word))]
        if not asked or len(asked) > 16 or not self._store().fts_available:
            return {}
        chats = {self._conversation_id(sid): sid for sid in session_ids}
        starts = [re.compile(r"(?<![^\W_])" + re.escape(word)) for word in words]
        found: dict[str, str] = {}
        until = time.monotonic() + 1.0  # the person is typing: what is found by then is shown, and the coverage says it is not all
        with self._store()._connection() as connection:
            for number, (cid, role, content) in enumerate(connection.execute(
                    "SELECT t.conversation_id, t.role, t.content FROM conversation_search_fts f "
                    "CROSS JOIN conversation_turns t ON t.turn_id = f.source_id WHERE conversation_search_fts MATCH ? "
                    "AND t.conversation_id IN (SELECT value FROM json_each(?)) AND t.meaningful = 1 "
                    "AND t.turn_kind = 'dialogue' AND t.role IN ('user', 'assistant') ORDER BY f.rowid DESC",
                    ("content : (" + " AND ".join([*(f'"{word}"*' for word in words), *map(quoted, inside)]) + ")", json.dumps(list(chats))))):
                if number >= 20_000 or len(found) == len(chats) or time.monotonic() > until:
                    break
                if chats[cid] in found:
                    continue
                shown = visible_chat_text(content) if role == "user" else content
                read = spelled(shown)
                at = read.find(spelled(text))
                if literal and at < 0:
                    continue
                folded = "" if literal else plain(indexed(shown))
                if not literal and not (all(word.search(folded) for word in starts) and all(word in read for word in inside)) or also and not also.search(shown):
                    continue
                if at < 0:  # the words stand apart: around the first of them
                    at = min(read.find(inside[0]) if inside else len(readable(folded[:starts[0].search(folded).start()])), len(shown))
                found[chats[cid]] = shown[max(0, at - 80):max(0, at - 80) + 320]
        return found

    def read(self, session_id: str, *, cursor: str | None = None, before_seq: int | None = None,
             limit: int = 200) -> ItemsPage:
        cid = self._conversation_id(session_id)
        try:
            row = self._row(cid)
        except KeyError as exc:
            raise FileNotFoundError(session_id) from exc
        if cursor is None and before_seq is None:
            self._warm_project(row)
        ids = self._turn_ids(cid)
        if before_seq is None and self._run_for(cid) is None and self._keep_interrupted_reply(cid, ids):
            ids = self._turn_ids(cid)
        budget = max(1, min(int(limit or 200), 200))
        after = None
        cursor_turn = ""
        if cursor not in (None, ""):
            try:
                parts = str(cursor).split(":")
                if len(parts) == 3 and parts[0] == "native-live-v1":
                    after, cursor_turn = max(0, int(parts[1])), parts[2]
                else:
                    after = int(cursor)
            except ValueError:
                after = 0
        upper = len(ids) if before_seq is None else min(len(ids), ordinal_of(int(before_seq)) + 1)
        floor = max(0, ordinal_of(after)) if after is not None else 0
        items: list[Item] = []
        first_ordinal = upper
        again = 5
        while upper > floor and not items:
            count = min(_TURNS_PER_PAGE, upper - floor)
            turns, first_ordinal = self._window(cid, ids, upper, count)
            if not turns:
                break
            if upper == len(ids) and turns[-1]["turnId"] != ids[-1] and again:
                again -= 1  # a turn was saved since the ids were read: each place counts from them, so they are read again
                ids = self._turn_ids(cid)
                upper = len(ids) if before_seq is None else min(len(ids), ordinal_of(int(before_seq)) + 1)
                first_ordinal = upper
                continue
            baseline = len(turns) > count  # the extra earliest turn only tells us what route came before
            previous = None
            for offset, turn in enumerate(turns):
                if not turn.get("meaningful", True):
                    continue
                built, previous = turn_items(turn, first_ordinal + offset, previous, self._commands(turn), self._compactions(turn))
                if not (baseline and offset == 0):
                    items.extend(built)
            if before_seq is not None:
                items = [item for item in items if item.seq < int(before_seq)]
            if after is not None:
                items = [item for item in items if item.seq > after]
            upper = first_ordinal + (1 if baseline else 0)
        trimmed = len(items) > budget
        items = items[-budget:]
        run = self._run_for(cid) if before_seq is None else None
        if run is not None and run.turn_id in ids:
            run = None  # its reply is saved already, and the rows of the two do not have the same places
        foreign = None
        association = None
        if run is None and before_seq is None:
            from .foreign_live import binding, project, running
            association = binding(self._root(), cid)
            # The assistant is not stored until completion. Its exact user
            # turn, written before dispatch, must still be this chat's latest.
            if association and ids and ids[-1] == association['userTurnId'] and running(self._root(), association['turnId']):
                foreign = project(self._root(), cid, association['turnId'], len(ids), self._sid(cid))
        live = run.live if run is not None else foreign
        if live is not None:
            seen = {item.id for item in items}
            items += [item for item in list(live.items.values())
                      if item.id not in seen and (after is None or item.seq > after)]
            items.sort(key=lambda item: item.seq)
        items.extend(self._child_items(cid, ids, items))
        items = list({item.id: item for item in items}.values())
        items = [item for item in items if (after is None or item.seq > after)
                 and (before_seq is None or item.seq < int(before_seq))]
        items.sort(key=lambda item: item.seq)
        trimmed = trimmed or len(items) > budget
        items = items[-budget:]
        earliest = ordinal_of(items[0].seq) if items else first_ordinal
        newest = max([item.seq for item in items] + ([after] if after is not None else []), default=0)
        context = (live.context or ContextUsage()) if live is not None else self._last_context_usage(cid)
        summary = self._summary(row, self._context([cid]))
        page = ItemsPage(session=summary, items=items, context=context, cursor=str(newest),
                         has_earlier=trimmed or earliest > 0)
        # The native plan owner also publishes directly to the existing UI bus,
        # without creating a provider tool item. A current connected read must
        # project that explicit owner state just as it projects recorded items.
        if before_seq is None:
            from ..ui_command_bus import bus_for
            missing = object()
            bus = bus_for(self._root())
            published = bus.get('plan:' + summary.id, missing)
            if published is missing and session_id != summary.id:
                published = bus.get('plan:' + session_id, missing)
            if published is not missing:
                # An explicit clear must not resurrect a historical item plan
                # through the broker's fallback for an absent page.plan.
                page.plan = published if published is not None else {
                    'items': [], 'source': 'neyvia-intent', 'explanation': None,
                    'updatedAt': None, 'throughSeq': None}
        _proofs.check_native_page(page, after=after, before=before_seq, budget=budget, earliest=earliest, trimmed=trimmed)
        read_binding = association or ({'turnId': run.turn_id} if run is not None else None)
        if live is not None:
            # Chronological rows keep the existing strict cursor contract;
            # updates are a separate channel for previously delivered slots.
            from .broker import ConnectedBroker, TOOL_OUTPUT_PAGE_CHARS
            updates = [item for item in live.items.values() if after is not None and item.seq <= after]
            updates.sort(key=lambda item: item.seq)
            for item in updates[-budget:]:
                public = item.public()
                ConnectedBroker._tidy_item(session_id, public, TOOL_OUTPUT_PAGE_CHARS)
                page.updated_items.append(Item(**public))
            page.cursor = f"native-live-v1:{newest}:{read_binding['turnId']}"
        if (cursor_turn and cursor_turn in ids
                and (live is None or cursor_turn != read_binding['turnId'])):
            # Completion persisted this exact assistant turn. Replace every
            # provisional row from it with its canonical saved representation.
            turn = self._store().get_turn(cursor_turn, hydrate=False)
            if turn.get('role') == 'assistant' and turn.get('conversationId', cid) == cid:
                saved, _ = turn_items(turn, ids.index(cursor_turn), None, self._commands(turn), self._compactions(turn))
                from .broker import ConnectedBroker, TOOL_OUTPUT_PAGE_CHARS
                for item in saved[-budget:]:
                    public = item.public()
                    ConnectedBroker._tidy_item(session_id, public, TOOL_OUTPUT_PAGE_CHARS)
                    page.updated_items.append(Item(**public))
                page.replace_turn_id = cursor_turn
        elif (foreign is None and cursor_turn and association and cursor_turn == association['turnId']
              and ids and ids[-1] == association['userTurnId']):
            # The owner may have finished but not saved its assistant row yet.
            page.cursor = f"native-live-v1:{newest}:{cursor_turn}"
        _native_proofs.check_foreign_page(page, after=after, association=read_binding, live=live)
        return page

    def _warm_project(self, row: dict[str, Any]) -> None:
        """Warm imports in parallel with the open; never connect or run a model."""
        metadata = row.get("metadata") or {}
        workspace = self._workspaces().get(str(row.get("workspaceId") or ""), {})
        path = metadata.get("workspacePath") or metadata.get("executionRoot") or workspace.get("root_path")
        if not path:
            return

        def warm() -> None:
            from ..warm_sessions import prewarm
            # The process inherits only this service's environment. Every send
            # supplies its own complete provider/grant/task env before execution.
            if Path(path).is_dir():
                prewarm(path)
        # Beside the read, not before it: looking at free memory and starting an interpreter took 25 ms to 0.4 s of it.
        threading.Thread(target=warm, name="neyvia-warm-project", daemon=True).start()

    def _child_items(self, conversation_id: str, turn_ids: list[str], source_items=()) -> list[Item]:
        """Project durable child chats with their actual latest run, not the dispatch tool's status."""
        from .broker import broker_for
        from .neyvia_items import seq_for

        rows = self._query(
            "SELECT conversation_id, metadata_json FROM conversations WHERE deleted_at IS NULL "
            "AND json_extract(metadata_json, '$.parentSessionId') = ? ORDER BY created_at, conversation_id",
            (self._sid(conversation_id),))
        broker = broker_for(self._root(), self._backend)
        children = {self._sid(child): {**json.loads(raw or "{}"), "app": "neyvia", "conversationId": child}
                    for child, raw in rows}
        with broker.store.connect() as db:
            launches = db.execute(
                "SELECT data FROM connected_session_runs WHERE json_extract(data, '$.parentSessionId') = ? "
                "ORDER BY started, rowid", (self._sid(conversation_id),)).fetchall()
        for (raw,) in launches:
            launch = json.loads(raw)
            if launch.get("sessionId"):
                children.setdefault(launch["sessionId"], launch)
        sessions = list(children)
        latest = broker.store.latest_many(sessions)
        counts: dict[str, int] = {}
        from ..orchestration_planner import plan_items, placed_plans
        items = plan_items(self._root(), self._sid(conversation_id), turn_ids, source_items)
        managed = {child for item in items for child in item.data.get('workerSessionIds', [])}
        managed |= {worker.get('sessionId') for row, _ in placed_plans(self._root(), self._sid(conversation_id)) for worker in row['workers']}
        if not children:
            return items
        context = self._context([data["conversationId"] for data in children.values() if data.get("conversationId")])
        ordinals = {turn_id: index for index, turn_id in enumerate(turn_ids)}
        live = self._run_for(conversation_id)
        if live is not None:
            ordinals[live.turn_id] = live.live.ordinal
        for sid, metadata in children.items():
            if sid in managed:
                continue  # already shown once in this turn's inline worker map
            parent_turn = metadata.get("parentTurnId")
            if parent_turn not in ordinals:
                continue
            counts[parent_turn] = counts.get(parent_turn, 0) + 1
            # Reserve the tail before the turn's final message: stable ids and seqs across reloads.
            slot = TEXT_SLOT - 1_000_000 + counts[parent_turn]
            run = latest.get(sid) or {}
            child = metadata.get("conversationId")
            row = self._store().get_conversation(child, include_semantic=False) if child else {}  # its title and state only
            title = self._title(row) if row else str(metadata.get("taskText") or "Child task").splitlines()[0][:160]
            app = metadata.get("app") or "neyvia"
            state = "waiting_input" if child in context.pending else run.get("state") or self._status(row, context)[0]
            status = {"completed": "ok", "failed": "error", "cancelled": "interrupted",
                      "idle": "unknown", "working": "running", "queued": "running"}.get(state, state)
            agent = {"app": app, "childId": sid, "sessionId": sid, "description": title,
                     "status": status, "model": run.get("model"), "startedAt": run.get("startedAt"),
                     "endedAt": run.get("updatedAt") if state in {"completed", "failed", "cancelled", "interrupted"} else None}
            items.append(Item(id="spawn:" + sid, seq=seq_for(ordinals[parent_turn], slot), kind="tool",
                              at=run.get("startedAt") or row.get("createdAt"),
                              data={"name": "neyvia.session.new", "category": "agent", "title": title,
                                    "status": "error" if status == "error" else "ok" if status == "ok" else "running",
                                    "input": "", "output": run.get("error") or "", "agentThreadIds": [sid],
                                    "agent": agent, "childId": sid, "app": app, "runId": run.get("runId")}))
        return items

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_context(kwargs, result))
    def _last_context_usage(self, conversation_id: str) -> ContextUsage:
        """The last provider-reported prompt size, from the newest turns' recorded streams."""
        from ..chat_stream import last_stream_event

        with self._store()._connection() as connection:
            turn_ids = [row[0] for row in connection.execute(
                "SELECT turn_id FROM conversation_turns WHERE conversation_id = ? AND role = 'assistant' "
                "ORDER BY created_at DESC, turn_id DESC LIMIT 3", (conversation_id,))]
        for turn_id in turn_ids:
            # From the end of the stream: a long turn's last round is its context now.
            try:
                event = last_stream_event(self._root(), turn_id, "context.usage")
            except (OSError, ValueError):
                continue
            if event is not None:
                data = event["data"]
                used = data.get("inputTokens")
                if isinstance(used, int) and not isinstance(used, bool):
                    from .neyvia_items import native_context
                    # An assumed window (windowSource "unknown") stays unknown; see native_context.
                    context = native_context(data)
                    context.updated_at = str(event.get("at") or "") or None
                    return context
        return ContextUsage()

    def _run_for(self, conversation_id: str) -> _Run | None:
        with self._lock:
            return next((run for run in self._runs.values() if run.conversation_id == conversation_id), None)

    def _keep_interrupted_reply(self, conversation_id: str, ids: list[str]) -> bool:
        """Save the reply of a turn whose worker or service died before it saved one, rebuilt from its stream.

        10 Nov (plans/41/keep-replies.md): a Native turn answered, was sent back by CL, and the PC shut down while it
        verified. After the restart the chat showed only "Neyvia closed while this response was running": the answer
        lived only in the stream. Now the latest user turn's bound assistant turn, when its run is over (finished,
        failed, stopped, or its owner process is gone) and nothing was saved, is saved from the stream: every answer
        already streamed, a short line saying why it stopped, and its activity. True when it saved one."""
        from ..chat_message_events import stopped_reply
        from ..chat_run_control import _owner_alive, _read_json, _run_path, chat_run_status
        from ..chat_stream import stream_turn_record
        from .foreign_live import binding
        root = self._root()
        association = binding(root, conversation_id)
        if not association or not ids or ids[-1] != association["userTurnId"]:
            return False
        turn_id = association["turnId"]
        settled = self.__dict__.setdefault("_kept_settled", set())
        if turn_id in settled:
            return False
        try:
            state = _read_json(_run_path(root, turn_id))
        except ValueError:
            return False
        if state is None:
            return False
        if state.get("state") == "running":
            if _owner_alive(state):
                return False  # running, or saving its own reply right now
            chat_run_status(root, turn_id)  # records it as interrupted and closes its stream
            state = _read_json(_run_path(root, turn_id)) or state
        store = self._store()
        try:
            store.get_turn(turn_id, hydrate=False)
            settled.add(turn_id)
            return False
        except KeyError:
            pass
        record = stream_turn_record(root, turn_id, segments=True)
        if not record["parts"] and not record["segments"]:
            settled.add(turn_id)
            return False  # nothing arrived; the run's own notice says what happened
        ended = str(state.get("state") or "interrupted")
        reason = {"cancelled": "Stopped by you.", "failed": "the run failed before it saved its reply.",
                  "finished": "the reply could not be saved."}.get(ended) or (
            "the agent process ended without a result." if state.get("interruptedReason") == "runtime_process_exited"
            else "Neyvia closed while this response was running.")
        status = {"cancelled": "cancelled", "failed": "failed"}.get(ended, "interrupted")
        kept, line = stopped_reply(record["parts"], reason)
        # The answer was complete and only the work after it was cut off: the run counts as finished (runs.reconcile_cut_off),
        # so its answer is a finished one too, and says nothing about a stop.
        whole = status == "interrupted" and record["replied"] and bool(kept)
        if whole:
            status = "completed"
        try:
            user = store.get_turn(ids[-1], hydrate=False)
        except KeyError:
            user = {}
        runtime = str(((user.get("metadata") or {}).get("runtime")) or "")
        result = {"status": status, "runtime": runtime, **({} if whole else {"error": reason, "stopLine": line}), "recoveredFromStream": True,
                  "answerParts": record["parts"],
                  "compartment": {"turnReceipt": {"schema": "neyvia.recovered-turn.v1", "status": status,
                                                  "activitySegments": record["segments"]}}}
        if kept and not whole:
            result["keptAnswer"] = kept
        try:
            store.append_turn(conversation_id, role="assistant", content=kept if whole else (kept + "\n\n" + line) if kept else line,
                              source="backend-runtime-reply" if kept else "chat-interrupted",
                              metadata={"runtimeResult": result}, turn_id=turn_id, idempotent=True)
        except (KeyError, ValueError, RuntimeError):
            logging.getLogger("neyvia.connected_sessions").warning("could not keep the streamed reply of %s", turn_id, exc_info=True)
            return False
        return True

    # -- options --------------------------------------------------------------------------------

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_options(kwargs, result))
    def options(self, session_id: str | None = None) -> dict[str, Any]:
        refresh_loaded_models(self._root())
        rows = route_rows(self._root())  # a runtime without a model list is still selectable, on its own default
        runtimes = runtime_rows()
        setup = setup_state(self._root(), self._backend)
        for row in rows:
            if reason := setup[0].get((row["runtime"], row["provider"])):
                row.update(available=False, reason=reason)
        preferred = start_route(self._root(), self._backend, rows, setup)
        try:
            last = self._last_route(self._conversation_id(session_id)) if session_id else None
        except FileNotFoundError:
            last = None  # an unknown session gets the defaults
        if last:
            preferred = self._connected_since(self._conversation_id(session_id), last, rows, setup) or (last[0], last[1], last[2])
        # The session's last route may name a provider the picker lists differently, so fall back to
        # the same model, then the same runtime, then Neyvia Native.
        chosen = (next((row for row in rows if (row["runtime"], row["provider"], row["model"]) == preferred), None)
                  or next((row for row in rows if (row["runtime"], row["model"]) == (preferred[0], preferred[2])), None)
                  or next((row for row in rows if row["runtime"] == preferred[0]), None)
                  or next((row for row in rows if row["runtime"] == NATIVE_RUNTIME), rows[0] if rows else None))
        if chosen is not None:
            chosen["default"] = True
        return {"models": rows, "runtimes": runtimes, "permissionModes": permission_mode_rows(),
                "defaultPermissionMode": DEFAULT_PERMISSION_MODE, "skills": [], "plugins": [], "mcpServers": []}

    def can_start_new(self) -> tuple[bool, str | None]:
        ok, reason = self.available()
        return ok, reason

    # -- turns ----------------------------------------------------------------------------------

    @staticmethod
    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_attachments(args[0], result))
    def _attachments(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from ..web_backend import ChatAttachmentValidationError, _decode_chat_attachments

        rows = []
        for number, image in enumerate(images, 1):
            encoded = str(image.get("data") or "")
            # The shared decoder checks the encoded bound before allocating bytes.
            size = len(encoded) // 4 * 3 - len(encoded) + len(encoded.rstrip("="))
            mime = str(image.get("mime") or "application/octet-stream")
            rows.append({"name": str(image.get("name") or f"image-{number}{_IMAGE_EXTENSIONS.get(mime, '.bin')}"),
                         "mime": mime, "size": size, "dataBase64": encoded})
        try:
            _decode_chat_attachments(rows)
        except ChatAttachmentValidationError as exc:
            raise ConnectedError("invalid_image", str(exc)) from exc
        _native_proofs.admitted_attachments()
        return rows

    def media(self, session_id: str, media_id: str) -> tuple[bytes, str, str]:
        """A picture the person sent in this chat, from the message as it went out (a run keeps it to send it once more)."""
        from .broker import broker_for
        found = broker_for(self._root(), self._backend).store.sent_image(session_id, media_id)
        if found and found[1] in _IMAGE_EXTENSIONS:
            return found
        raise FileNotFoundError("That picture is not kept.")

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_route(kwargs, result))
    def _route(self, conversation_id: str, options: TurnOptions) -> tuple[str, str, str, str]:
        """(runtime, provider, model, effort): the picked route, else the conversation's last one, else Native's default."""
        last = self._last_route(conversation_id) if conversation_id else None
        picked = parse_route_id(options.model)
        if not picked and not options.model and (since := self._connected_since(conversation_id, last)):
            last = (*since, "")
        if picked:
            runtime, provider, model = picked
        else:
            runtime, provider, model = ((last[0], last[1], options.model or last[2]) if last else
                                        (NATIVE_RUNTIME, "", options.model) if options.model else start_route(self._root(), self._backend))
        runtime = normalize_runtime(runtime) or NATIVE_RUNTIME
        if not provider:
            provider = (last[1] if last and last[0] == runtime else "") or _DEFAULT_PROVIDERS.get(runtime, "openai-codex")
        if not model and runtime == NATIVE_RUNTIME and provider == "openai-codex":
            model = native_default(self._root())
        if model in {"provider-selected", "profile-selected"}:
            model = ""  # A named picker default is not an upstream model identifier.
        return runtime, provider, model, options.effort or "default"

    def resolve_options(self, session_id: str | None, options: TurnOptions) -> TurnOptions:
        """Resolve the actual default before the broker records/adopts a turn."""
        from dataclasses import replace
        from ..neyvia_workspace_tools import danger_mode
        existing = self._conversation_id(session_id) if session_id else ""
        runtime, provider, model, effort = self._route(existing, options)
        mode = options.permission_mode
        if not mode:
            mode = "full-access" if "full-access" in runtime_permission_modes(runtime) and danger_mode(self._root()) else DEFAULT_PERMISSION_MODE
        resolved = replace(options, permission_mode=mode, model=route_id(runtime, provider, model), effort=effort)
        self._permission_mode(resolved, runtime)
        return resolved

    @staticmethod
    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_permission(kwargs, result))
    def _permission_mode(options: TurnOptions, runtime: str) -> str:
        from ..native_access import PERMISSION_MODES

        mode = options.permission_mode or DEFAULT_PERMISSION_MODE
        if mode not in PERMISSION_MODES:
            raise ConnectedError("invalid_permission_mode", "Choose read-only, workspace or full-access.")
        allowed = runtime_permission_modes(runtime)
        if mode not in allowed:
            names = {row["id"]: row["label"] for row in permission_mode_rows()}
            raise ConnectedError("permission_not_supported",
                                 f"{APP_LABELS.get(runtime, 'This agent')} cannot run with {names[mode]} in Neyvia. "
                                 f"Choose {' or '.join(names[name] for name in allowed)} and send the message again.")
        return mode

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_payload(kwargs, result))
    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_native_payload(kwargs, result))
    def _payload(self, conversation_id: str, message: str, mode: str, attachments: list[dict[str, Any]],
                 route: tuple[str, str, str, str], cwd: str | None, row: dict[str, Any],
                 ids: tuple[str, str], started: str) -> dict[str, Any]:
        """The ``send_agent_chat_command`` payload, with the fields the classic composer sends."""
        runtime, provider, model, effort = route
        metadata = row.get("metadata") or {}
        workspace = self._workspaces().get(str(row.get("workspaceId") or ""), {})
        path = cwd or metadata.get("workspacePath") or metadata.get("executionRoot") or workspace.get("root_path") or ""
        context = [line for line in (f"Workspace: {workspace['name']}." if workspace.get("name") else "",
                                     f"Workspace path: {path}." if path else "") if line]
        from ..chat_work import MAIN_CHAT_GUIDANCE
        context.append(MAIN_CHAT_GUIDANCE)
        from ..orchestration_planner import TURN_POLICY, execution_guidance
        policy = TURN_POLICY.get() or {}
        approval_available = bool(policy.get('approvalAvailable')) and not metadata.get('parentSessionId')
        if is_native(runtime):
            context.extend([f'Current chat id: {self._sid(conversation_id)}.', execution_guidance(message, approval_available)])
        # The picker's default lives in the service's prompt library. A new
        # workspace without authored instructions must not silently lose it.
        from ..agent_prompt_library import compiled_role_prompt, has_authored_prompt
        prompt_scope = {"runtime": runtime, "provider": provider, "model": model}
        prompt_root = Path(path) if path else self._root()
        if not has_authored_prompt(prompt_root, "chat", **prompt_scope):
            prompt_root = self._root()
        return {
            "message": message, "attachments": attachments, "permissionMode": mode, "_approvalAvailable": approval_available,
            "workspaceToolsAllowed": mode != "read-only", "runtime": runtime,
            "route": {"runtimeId": runtime, "provider": provider, "model": model, "effort": effort, "role": "executor"},
            "workspaceId": str(row.get("workspaceId") or ""), "workspacePath": str(path),
            "history": self._history(conversation_id), "sessionId": conversation_id, "conversationId": conversation_id,
            "userTurnId": ids[0], "assistantTurnId": ids[1], "systemContext": "\n".join(context),
            "requestStartedAt": started,
            "_systemInstructions": compiled_role_prompt(prompt_root, "chat", **prompt_scope),
        }

    def _create(self, cwd: str | None, parent_session_id: str | None = None) -> dict[str, Any]:
        _native_proofs.before_conversation_mutation()
        workspace_id = ""
        if cwd:
            same = str(Path(cwd).resolve()).casefold()
            workspace_id = next((key for key, row in self._workspaces().items()
                                 if str(Path(str(row.get("root_path") or "-")).resolve()).casefold() == same), "")
        parent_turn = ""
        if parent_session_id:
            try:
                parent = self._conversation_id(parent_session_id)
            except FileNotFoundError:
                pass  # An external parent still retains its canonical parentSessionId.
            else:
                live = self._run_for(parent)
                ids = self._turn_ids(parent)
                parent_turn = live.turn_id if live else (ids[-1] if ids else "")
        return self._dispatch("create_neyvia_conversation_command", {
            "workspaceId": workspace_id, "kind": "chat", "title": "", "titleMode": "automatic",
            "metadata": {"source": "connected-sessions", **({"workspacePath": cwd} if cwd else {}),
                         **({"parentSessionId": parent_session_id, "parentTurnId": parent_turn} if parent_session_id else {})}})

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_cancel(kwargs, result))
    def _cancel(self, run: _Run) -> None:
        result = self._dispatch("cancel_agent_chat_command", {"turnId": run.turn_id, "source": run.stop_source, "reason": run.stop_reason}) or {}
        run.cancel_sent = time.monotonic()
        run.cancel_ok = result.get("status") in ("stop_requested", "already_finished", "interrupted")
        _native_proofs.check_cancel_result(run, result)

    @_native_proofs.turn_contract
    def start_turn(self, session_id: str | None, message: str, options: TurnOptions, *, cwd: str | None,
                   run_id: str, emit: Emit) -> str:
        ok, reason = self.available()
        if not ok:
            raise ConnectedError("adapter_unavailable", reason or "Neyvia is not available.", 503)
        store = self._store()
        existing = ""
        if session_id is not None:
            try:
                existing = self._conversation_id(session_id)
                row = self._row(existing)
            except (FileNotFoundError, KeyError) as exc:
                raise ConnectedError("session_not_found", "That conversation was not found.", 404) from exc
            if row["kind"] != "chat":
                raise ConnectedError("cannot_continue", ORCHESTRATION_REASON, 409)
        if existing and (row.get("metadata") or {}).get("externalPack"):
            if options.images:
                raise ConnectedError("unsupported_attachment", "Outside-session steering accepts text. Send files in the harness itself.", 400)
            from ..memory_recall import visible_chat_text
            from ..neyvia_comments import places
            exact, message = places(message), visible_chat_text(message)
            ordinal = len(self._turn_ids(existing))
            turn = store.append_turn(existing, role="user", content=message, source="harness-pack-inbox",
                                     metadata={"commentPlaces": exact} if exact else None)
            sid = self._sid(existing)
            item = Item(id=turn["turnId"], seq=seq_for(ordinal, TEXT_SLOT), kind="user", at=turn["createdAt"], data={"text": message})
            emit({"type": "item.added", "sessionId": sid, "item": item.public()})
            emit({"type": "session.updated", "session": self._summary(self._row(existing), self._context([existing])).public()})
            return sid
        # Refuse a bad request before anything is created or restored.
        route = self._route(existing, options)
        if route[3] == "persistent":
            from .neyvia_options import _codex_models
            if (route[0] not in {NATIVE_RUNTIME, "codex"} or route[1] != "openai-codex"
                    or not any(row["model"] == route[2] and "persistent" in row["efforts"]
                               for row in _codex_models(self._root()))):
                raise ConnectedError("invalid_option", "This model does not offer Persistent on this account.")
        if not options.permission_mode and "full-access" in runtime_permission_modes(route[0]):
            from dataclasses import replace
            from ..neyvia_workspace_tools import danger_mode
            if danger_mode(self._root()):
                options = replace(options, permission_mode="full-access")  # Danger mode: an unpicked mode means full access
        mode = self._permission_mode(options, route[0])
        if message.startswith("/parallel"):
            from .. import neyvia_metal, neyvia_drafts
            if neyvia_metal.enabled() and neyvia_drafts.requested(message) and (
                    session_id is not None or route != (NATIVE_RUNTIME, "local", neyvia_metal.MODEL, "low")
                    or mode != "read-only" or options.images or options.parent_session_id
                    or not neyvia_metal.worker.wide):
                raise ConnectedError("invalid_option", neyvia_drafts.USAGE)
        attachments = self._attachments(options.images)
        if turn_stopped():
            raise ConnectedError("turn_stopped", "Stopped before the turn started.", 409)
        if session_id is None:
            cid = str(self._create(cwd, options.parent_session_id)["conversationId"])
        else:
            cid = existing
            if row.get("archivedAt"):
                _native_proofs.before_conversation_mutation()
                store.restore_conversation(cid)  # sending is the request to bring it back
        row = self._row(cid)
        sid = self._sid(cid)
        previous = self._last_route(cid)
        stamp = int(time.time() * 1000)
        ids = (f"chat-turn-{stamp}-{uuid.uuid4().hex[:6]}", f"chat-turn-{stamp}-{uuid.uuid4().hex[:6]}")
        from .foreign_live import bind
        bind(self._root(), cid, ids[0], ids[1])
        started = _now()
        payload = self._payload(cid, message, mode, attachments, route, cwd, row, ids, started)
        from ..cua_policy import remember_chat
        remember_chat(self._root(), sid, mode, payload["workspacePath"], run_id)  # screen control's saved access (cua_policy)
        if options.max_turns is not None:
            payload["maxTurns"] = options.max_turns
        ordinal = len(self._turn_ids(cid))
        from .authors import TURN_WORDS
        run = _Run(run_id, cid, ids[1], LiveTurn(sid, ids[1], ordinal + 1), author=options.author, words=TURN_WORDS.get())
        with self._lock:
            self._runs[run_id] = run
        try:
            if session_id is None:
                emit({"type": "session.updated", "session": self._summary(row, self._context([cid])).public()})
            if run.stop or not may_hand_over():
                raise ConnectedError("turn_stopped", "Stopped before the turn started.", 409)
            from ..memory_recall import visible_chat_text
            shown = shown_attachments({"attachments": [{**a, "sha256": hashlib.sha256(base64.b64decode(a["dataBase64"])).hexdigest()}
                                                       for a in attachments]})
            user = Item(id=ids[0], seq=seq_for(ordinal, TEXT_SLOT), kind="user", at=started,
                        data={"text": visible_chat_text(message), "attachments": shown})
            emit({"type": "item.added", "sessionId": sid, "item": user.public()})
            outcome = self._follow(run, payload, emit)
            if run.abandoned and getattr(outcome.get("error"), "code", None) == "agent_gone":
                # The service call is stuck after its agent exited; reading the store could wait on the same lock.
                raise outcome["error"]
            self._reconcile(run, ids[1], ordinal + 1, previous, emit)
            if str((outcome.get("result") or {}).get("status") or "").lower() == "stop_unconfirmed":
                self._unproven[run_id] = run.turn_id  # a second Stop looks for it again (stop_left)
                while len(self._unproven) > 64:
                    self._unproven.pop(next(iter(self._unproven)))
            failure = self._finish(run, outcome, emit)
            with self._lock:
                self._runs.pop(run_id, None)
            emit({"type": "session.updated", "session": self._summary(self._row(cid), self._context([cid])).public()})
            if failure is not None:
                raise failure
        finally:
            with self._lock:
                self._runs.pop(run_id, None)
        # A turn that ended by asking the operator a question finishes like any other turn: no run,
        # thread, lock or process waits for the answer (so a restart or an update never strands or
        # blocks on it). The question waits in the durable store; ``pending_request`` shows it as the
        # chat's card and ``answer_pending`` records the answer and starts the next turn with it.
        return sid

    def _native_compact_supported(self, conversation_id, stamp=None):
        import os
        if os.environ.get("NEYVIA_NATIVE_COMPACT_NOW", "1") == "0":
            return False
        if not conversation_id:
            return False
        route = self._route_for_stamp(conversation_id, stamp)
        return bool(route and route[1] != "openai-codex")

    def _route_for_stamp(self, conversation_id, stamp):
        # Listing asks for every chat on every pass; the last route only changes when the chat does (its stamp).
        self._load_memos()
        memo = self.__dict__.setdefault("_route_memo", {})
        cached = memo.get(conversation_id) if stamp is not None else None
        if cached is not None and cached[0] == stamp:
            route = cached[1]
        else:
            route = self._last_route(conversation_id)
            if stamp is not None:
                memo[conversation_id] = (stamp, route)
                self._memo_dirty = True
        return route

    def compact(self, session_id: str, *, run_id: str, emit: Emit):
        """Use the ordinary native launch/profile/stream path, with an explicit compact command."""
        cid = self._conversation_id(session_id)
        row = self._row(cid)
        category, runtime = classify(conversation_runtime(row))
        if row["kind"] != "chat" or category != "native" or (row.get("metadata") or {}).get("externalPack"):
            raise ConnectedError("not_supported", "Compact now is available for Neyvia's own model chats.", 409)
        if not self._native_compact_supported(cid):
            raise ConnectedError("not_supported", "Compact this chat in the app that owns its model history.", 409)
        return self.start_turn(session_id, "/compact", TurnOptions(), cwd=None, run_id=run_id, emit=emit)

    # -- operator questions ---------------------------------------------------------------------

    def _pending_question_row(self, conversation_id: str) -> dict[str, Any] | None:
        """The newest operator question this chat is waiting on, read from the durable store."""
        from ..agent_questions import list_questions, conversation_question_roots, belongs_to_conversation

        try:
            roots = conversation_question_roots(self._root(), self._row(conversation_id), self._workspaces())
            from .attention import request_attention
            from ..agent_questions import supersede_question
            user = self._query("SELECT MAX(created_at) FROM conversation_turns WHERE conversation_id=? "
                               "AND role='user' AND meaningful=1", (conversation_id,))[0][0]
            rows = []
            for root in roots:
                if not (root / '.agent_control' / 'agent_questions.json').is_file():
                    continue
                for row in list_questions(root):
                    if belongs_to_conversation(row, conversation_id):
                        from .broker import broker_for
                        latest = broker_for(self._root(), backend=self._backend).store.latest(self._sid(conversation_id))
                        attention = request_attention(row, latest, last_user_at=user,
                                                      session_status="working" if (latest or {}).get("state") in {"queued", "running", "waiting_input", "waiting_approval"} else "idle")
                        if attention["relevant"]:
                            rows.append(row)
                        else:
                            supersede_question(root, row["questionId"], attention["reason"])
        except (OSError, ValueError, KeyError):
            return None
        return max(rows, key=lambda row: str(row.get('createdAt') or '')) if rows else None

    def pending_request(self, session_id: str) -> dict[str, Any] | None:
        """The current run's still-relevant question as its card request, or None."""
        try:
            cid = self._conversation_id(session_id)
        except (FileNotFoundError, KeyError):  # a history-only chat (e.g. Hermes native history) has no Neyvia record
            return None
        row = self._pending_question_row(cid)
        return pending_request_for(row) if row else None

    def answer_pending(self, session_id: str, request_id: str, response: dict[str, Any]) -> str | None:
        """Record the operator's answer to this chat's waiting question; returns the answer text.

        Works with no live run (after a reload or a service restart): the question's durable store is
        the only state. Returns None when this chat has no such question; repeating the same answer
        returns it again so a retried click starts the same continuation.
        """
        from ..agent_questions import answer_question, list_questions, conversation_question_roots, belongs_to_conversation

        cid = self._conversation_id(session_id)
        try:
            roots = conversation_question_roots(self._root(), self._row(cid), self._workspaces())
            matches = [(root, row) for root in roots if (root / '.agent_control' / 'agent_questions.json').is_file()
                       for row in list_questions(root, pending_only=False)
                       if row.get('questionId') == request_id and belongs_to_conversation(row, cid)]
        except (OSError, ValueError, KeyError):
            return None
        if len(matches) != 1:
            return None
        root, row = matches[0]
        if row.get("status") == "pending" and row.get("acrossTurns"):
            # A user turn or a newer question can arrive between display and click.
            current = self._pending_question_row(cid)
            if not current or current.get("questionId") != request_id:
                return None
        text = self._answer_text(request_id, response if isinstance(response, dict) else {})
        if not text:
            raise ConnectedError("invalid_response", "Type an answer to send.")
        if row.get("status") == "answered" and row.get("answer") != text:
            raise ConnectedError("request_already_answered", "This question already has an answer.", 409)
        answer_question(root, request_id, text, conversation_id=cid, allowed_sessions=[cid])
        return text

    def _follow(self, run: _Run, payload: dict[str, Any], emit: Emit) -> dict[str, Any]:
        """Run ``send_agent_chat_command`` on a worker thread and relay its chat stream until the run ends."""
        box: dict[str, Any] = {}

        def work() -> None:
            try:
                from ..neyvia_notify import ANNOUNCED_BY_BROKER
                ANNOUNCED_BY_BROKER.set(True)  # this thread's turn is one of the broker's runs
                from .authors import TURN_AUTHOR, TURN_WORDS
                TURN_AUTHOR.set(run.author)
                TURN_WORDS.set(run.words)
                from ..warm_sessions import bind_run_memory
                with bind_run_memory(self._root(), self._backend, run.run_id, str(payload.get("message") or ""),
                                     session_id=run.live.session_id):
                    box["result"] = self._dispatch("send_agent_chat_command", payload)
            except BaseException as exc:  # noqa: BLE001 - handed to the calling thread
                box["error"] = exc

        worker = threading.Thread(target=work, name=f"neyvia-chat-{run.turn_id}", daemon=True)
        worker.start()
        cursor = 0
        while True:
            if run.abandoned:
                return {"error": ConnectedError("agent_gone", "The agent process running this turn ended without a result.", 502)}
            finished = not worker.is_alive()
            snapshot = read_chat_stream(self._root(), run.turn_id, cursor)
            events = snapshot.get("events") or []
            cursor = int(snapshot.get("cursor") or cursor)
            for event in events:
                if isinstance(event, dict) and event.get("kind") in ("runtime.error", "runtime.failed") and event.get("message"):
                    run.agent_error = str(event["message"])[:500]
            relayed = run.live.apply(events)
            for event in relayed:
                emit(event)
            if events and not relayed:
                # Work that adds no new row (a delta for a row already shown) is still output for the idle watchdog.
                emit({"type": "run.activity", "sessionId": run.live.session_id})
            if run.stop and not run.cancel_ok and not finished and time.monotonic() - run.cancel_sent >= 0.2:
                self._cancel(run)  # the run may not have registered when the first request came
            if finished and not events:
                # Child liveness ceases to describe this phase. The backend
                # already returned a real outcome; saved-row reconciliation
                # may still take time and must not be mistaken for agent loss.
                run.finalizing = True
                emit({"type": "run.activity", "sessionId": run.live.session_id})
                return box
            if not events:
                wait_chat_stream(self._root(), run.turn_id, cursor, _POLL_SECONDS)

    def _reconcile(self, run: _Run, turn_id: str, ordinal: int, previous: Any, emit: Emit) -> None:
        """Replace the live rows with the saved turn's, so the client shows exactly what a later read would."""
        try:
            turn = self._store().get_turn(turn_id, hydrate=False)
        except KeyError:
            # The run failed before it saved a reply: keep what it already streamed (plans/41/keep-replies.md).
            if not self._keep_interrupted_reply(run.conversation_id, self._turn_ids(run.conversation_id)):
                return
            try:
                turn = self._store().get_turn(turn_id, hydrate=False)
            except KeyError:
                return
        from .neyvia_items import receipt_of
        receipt = receipt_of(turn.get("metadata")) or {}
        result = (turn.get("metadata") or {}).get("runtimeResult") or {}
        completion = result.get("clCompletion") or (result.get("raw") or {}).get("clCompletion")
        # The plan-act-check-repair receipt (turn_loop.py): its observed proof reaches the finish card through the run.
        loop = result.get("turnCompletion") or (result.get("raw") or {}).get("turnCompletion")
        loop = loop if isinstance(loop, dict) else {}
        if isinstance(completion, dict) or loop:
            completion = completion if isinstance(completion, dict) else {}
            emit({"type": "completion.receipt", "sessionId": run.live.session_id,
                  "doneStatus": completion.get("doneStatus") or loop.get("doneStatus"), "skillReceipts": completion.get("skillReceipts") or {},
                  "outputPaths": completion.get("outputPaths", []), "proof": loop.get("proof"), "turnLoop": loop.get("turnLoop"),
                  "verifiedOutcome": loop.get("verifiedOutcome")})
        usage = (result.get("raw") or {}).get("usage") or receipt.get("usage")
        if isinstance(usage, dict):
            emit({"type": "usage.updated", "sessionId": run.live.session_id, "usage": usage})
        if not turn.get("meaningful", True):
            return
        items, _ = turn_items(turn, ordinal, tuple(previous[:3]) if previous else None, self._commands(turn), self._compactions(turn))
        from ..orchestration_planner import plan_items
        items.extend(plan_items(self._root(), run.live.session_id, self._turn_ids(run.conversation_id), items))
        items = list({item.id: item for item in items}.values())
        for item in items:
            kind = "item.updated" if item.id in run.live.items else "item.added"
            emit({"type": kind, "sessionId": run.live.session_id, "item": item.public()})
        # The final answer streams as "#message-N" but is saved as the turn's own row: drop live rows the
        # saved turn does not have, so the thread never shows the answer twice or out of order.
        saved = {item.id for item in items}
        for item_id in [key for key in run.live.items if key not in saved]:
            run.live.items.pop(item_id, None)
            emit({"type": "item.removed", "sessionId": run.live.session_id, "itemId": item_id})

    @staticmethod
    @_native_proofs.finish_contract
    def _finish(run: _Run, outcome: dict[str, Any], emit: Emit) -> ConnectedError | None:
        """Report how the run ended; returns the error the broker should record, if the run itself failed."""
        error = outcome.get("error")
        if error is not None:
            return error if isinstance(error, ConnectedError) else ConnectedError(
                "send_failed", str(error)[:2000] or type(error).__name__, 502)
        result = outcome.get("result") if isinstance(outcome.get("result"), dict) else {}
        status = str(result.get("status") or "completed").lower()
        recovery_result = result.get("recovery")
        retirement = recovery_result.get("completedRetirement") if isinstance(recovery_result, dict) else None
        if (status == "completed" and not run.stop and not run.abandoned
                and isinstance(retirement, dict)
                and retirement.get("processTreeStopped") is True
                and retirement.get("processTreeVerified") is True
                and retirement.get("sourceMethod") == "codex_app_server.release_codex.stop_owned_process"
                and retirement.get("processId") and retirement.get("processStartedAt")
                and retirement.get("externalRuntimeTurnId")
                and retirement.get("externalRuntimeSessionId") == result.get("externalRuntimeSessionId")
                and retirement.get("externalRuntimeSessionId") and retirement.get("agentReceiptRunId")):
            emit({"type": "run.recovery_evidence", "recovery": {
                **retirement, "runId": run.run_id, "turnId": run.turn_id,
                "receiptPath": str(result.get("receiptPath") or "")[:2000],
            }})
        if status in ("failed", "error", "timeout") and isinstance(result.get("recovery"), dict):
            recovery = result["recovery"]
            emit({"type": "run.recovery_evidence", "recovery": {
                "code": str(recovery.get("code") or "")[:100],
                "stage": str(recovery.get("stage") or "")[:100],
                "processTreeStopped": recovery.get("processTreeStopped"),
                "processTreeVerified": recovery.get("processTreeVerified"),
                "partialOutput": recovery.get("partialOutput"),
                "observedToolLabels": recovery.get("observedToolLabels"),
                "receiptPath": str(result.get("receiptPath") or "")[:2000],
                "externalRuntimeSessionId": result.get("externalRuntimeSessionId"),
                "transportTiming": result.get("transportTiming"),
            }})
        state, text = None, None
        if status == "stop_unconfirmed":  # a stop nobody could confirm is never shown as a clean cancel
            state, text = "interrupted", result.get("error") or "Stop was requested, but the runtime could not be confirmed stopped."
        elif status in ("cancelled", "canceled", "stopped", "interrupted") or run.stop:
            state = "cancelled"
        elif status == "incomplete":
            state = "interrupted"
            text = "The Native turn ended incomplete; its outcome is unverified. Inspect the reply and receipt before continuing."
        elif status in ("failed", "error", "timeout") or result.get("ok") is False:
            state, text = "failed", result.get("error") or result.get("reply") or run.agent_error or "The runtime failed before a readable reply."
        if state is None:
            state = "completed"
        if state:
            emit({"type": "run.state", "sessionId": run.live.session_id, "runId": run.run_id, "state": state,
                  "pendingRequest": None, "error": str(text)[:2000] if text else None})
        return None

    def interrupt(self, run_id: str) -> None:
        self.interrupt_with_reason(run_id)

    def interrupt_with_reason(self, run_id: str, *, source: str = "user", reason: str = "") -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            return
        run.stop = True
        run.stop_source, run.stop_reason = source, reason
        self._cancel(run)

    def stop_left(self, data: dict[str, Any]) -> bool:
        """Try again to end what a turn left running when its stop could not be confirmed; True once nothing of it runs.
        Only programs the turn's own record names, by process and start time, are ended (chat_run_control)."""
        from ..chat_run_control import runtime_processes, stop_recorded_processes
        turn_id = self._unproven.get(data["runId"])
        if not turn_id or not stop_recorded_processes(self._root(), turn_id):
            return False
        found = runtime_processes(self._root(), turn_id)
        if found is not None and found["alive"]:
            return False
        self._unproven.pop(data["runId"], None)
        return True

    def child_status(self, run_id: str) -> dict[str, Any] | None:
        """The agent process of a running turn, from the service's record of it (chat_runs/<turn>.json).

        None while the turn has started no agent process yet. Otherwise ``alive`` is False once every agent
        process the turn started has exited (a reused pid with another start time counts as exited), and
        ``error`` is the last error the agent reported on its stream. The broker ends a run whose agent stays
        gone (ConnectedBroker._reap_agentless): on 22 Oct two turns stayed running for good after their agent
        CLI exited, because the service call that ran it never returned."""
        from ..chat_run_control import runtime_processes

        with self._lock:
            run = self._runs.get(run_id)
        if run is None or run.abandoned:
            return None
        try:
            found = runtime_processes(self._root(), run.turn_id)
        except ValueError:
            return None
        if found is None:
            return None
        latest = found["processes"][-1]
        return {"pid": int(latest["processId"]), "startedAt": latest.get("processStartedAt"), "alive": found["alive"],
                "finalizing": run.finalizing,
                "error": None if found["alive"] else run.agent_error}

    def abandon(self, run_id: str) -> None:
        """Stop following a turn whose agent process is gone (the broker has ended its run). The service's record
        of the turn ends too, so the chat takes new messages instead of holding them as busy elsewhere; a stop
        request is left for the service call, so it ends the turn itself if it ever wakes."""
        from ..chat_run_control import interrupt_runtime_gone

        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            return
        run.abandoned = run.stop = True
        try:
            self._cancel(run)
            interrupt_runtime_gone(self._root(), run.turn_id)
        except Exception:  # noqa: BLE001 - the run is already ended; this only tidies the service's side
            logging.getLogger("neyvia.connected_sessions").warning(
                "could not end the service's record of abandoned turn %s", run.turn_id, exc_info=True)

    def steer(self, run_id: str, message: str, images: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Deliver to the active runtime: live turn/steer or the SDK's next model boundary."""
        from ..chat_stream import chat_steer_paths

        with self._lock:
            run = self._runs.get(run_id)
        if run is None or run.stop:
            raise ConnectedError("run_not_active", "That turn is not running any more.", 409)
        text = str(message or "").strip()
        if not text and not images:
            raise ConnectedError("invalid_message", "Write a message or attach an image.")
        # Validate before adding anything to the runtime inbox. Use the same
        # Codex input contract as ordinary connected turns.
        from .codex import _build_input
        _build_input(text, list(images or []))
        paths = chat_steer_paths(self._root(), run.turn_id)
        if paths is None:
            raise ConnectedError("not_supported", "This turn cannot take messages.", 409)
        inbox, acknowledgements = paths

        def state() -> tuple[str, dict[str, dict[str, Any]]]:
            try:
                lines = acknowledgements.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return "", {}
            phase, answers = "", {}
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("ready"):
                    phase = "ready"
                elif row.get("closed"):
                    phase = "closed"
                elif row.get("id"):
                    answers[str(row["id"])] = row
            return phase, answers

        phase = state()[0]
        if phase == "closed":
            raise ConnectedError("run_not_active", "That turn has finished taking messages.", 409)
        # Admission goes into the turn's durable inbox now. A starting runtime
        # reads it from the beginning; the SDK applies it at its next model step.
        # A correction left unapplied follows only a confirmed natural finish.
        message_id = uuid.uuid4().hex
        inbox.parent.mkdir(parents=True, exist_ok=True)
        with inbox.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": message_id, "text": text, "images": list(images or [])}) + "\n")
        # Persist admission immediately. The watcher reports actual model-step
        # delivery; an idle or starting runtime must not hold the composer.
        from .authors import current_sender
        threading.Thread(target=self._deliver_after, args=(run, message_id, text, list(images or []), state, current_sender()),
                         name=f"neyvia-steer-{message_id[:8]}", daemon=True).start()
        return {"delivery": "queued", "id": message_id}

    def _deliver_after(self, run: _Run, message_id: str, text: str, images: list[dict[str, Any]], state: Any, sender: Any) -> None:
        """Watch a queued steer until the model's next step takes it, then tell the chat (the receipt changes from
        queued to delivered); if its turn ends without taking it, send it as the chat's next message."""
        log = logging.getLogger("neyvia.connected_sessions")

        def applied() -> None:
            try:
                from .broker import broker_for
                broker_for(self._root(), self._backend).steer_applied(run.run_id, message_id)
            except Exception:  # noqa: BLE001 - the receipt is cosmetic; the model already has the message
                log.exception("steer %s applied but its receipt could not be updated", message_id)

        admitted = False
        while True:
            phase, answers = state()
            answer = answers.get(message_id)
            if answer is not None:
                if answer.get("ok") is not True:
                    log.warning("steer %s refused by the runtime: %s", message_id, answer.get("error"))
                    break  # a refused message was never applied: hand it on as the next turn
                if answer.get("delivery") != "queued":
                    applied()
                    return
                admitted = True
            with self._lock:
                running = self._runs.get(run.run_id) is run
            if phase == "closed" or not running:
                break
            time.sleep(0.2)
        # The runtime may confirm right as it closes; read once more before resending.
        time.sleep(0.5)
        answer = state()[1].get(message_id)
        if answer is not None and answer.get("ok") is True and answer.get("delivery") != "queued":
            applied()
            return
        if admitted and answer is None:
            return  # the finished turn already collected its steer files, and with them this message's outcome
        from .broker import broker_for
        broker = broker_for(self._root(), self._backend)
        session_id = run.live.session_id
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            latest = broker.store.latest(session_id) or {}
            if latest.get("runId") == run.run_id and latest.get("state") in ("completed", "failed", "interrupted"):
                # 8 Dec: after a failed or restart-interrupted turn the correction stayed "queued" on the run for good
                # and never arrived. Nothing reached the model, so it goes in as the chat's next message, as after a
                # natural finish. Only the owner's Stop (cancelled) drops it.
                break
            if latest.get("runId") == run.run_id and latest.get("state") == "cancelled":
                log.info("steer %s not resent: its turn was stopped", message_id)
                return
            if latest.get("runId") not in (None, run.run_id):
                break  # a newer turn already runs in this chat: queue behind it the same way
            time.sleep(0.25)
        options = {"images": images} if images else None
        for _ in range(240):
            try:
                broker.send(session_id, text, f"steer-{message_id}", options, sender=sender)
                return
            except ConnectedError as exc:
                if exc.status != 409:
                    log.warning("steer %s could not be sent as the next message: %s", message_id, exc.message)
                    return
                time.sleep(0.5)  # the chat is still finishing its turn
            except Exception:  # noqa: BLE001 - logged; the person still has the composer
                log.exception("steer %s could not be sent as the next message", message_id)
                return

    @staticmethod
    def _answer_text(request_id: str, response: dict[str, Any]) -> str:
        """The operator's answer from a broker answer response ({"decision","answers": {id: text}})."""
        answers = response.get("answers") if isinstance(response.get("answers"), dict) else {}
        value = answers.get(request_id)
        if not (isinstance(value, str) and value.strip()):
            value = next((item for item in answers.values() if isinstance(item, str) and item.strip()), "")
        return str(value).strip()

    @_native_proofs.unsupported_contract
    def answer(self, run_id: str, request_id: str, response: dict[str, Any]) -> None:
        # No Neyvia run ever stays open waiting for an answer; the broker answers a chat's stored
        # question through ``answer_pending`` and starts the next turn with it.
        raise ConnectedError("not_supported", "Neyvia asks a question at the end of a turn. Answer it from the question card or by sending your reply.", 409)

    @_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_goal(kwargs, result))
    @_native_proofs.goal_contract
    @_native_proofs.unsupported_contract
    def goal(self, session_id: str, action: str, text: str | None = None) -> dict[str, Any] | None:
        """Goal mode is a per-chat switch that makes Native keep working against its goal; ``text`` is not stored."""
        cid = self._conversation_id(session_id)
        row = self._row(cid)
        category, runtime = classify(conversation_runtime(row))
        if row["kind"] != "chat" or category != "native":
            raise ConnectedError("not_supported", "Goal mode is a Neyvia Native chat feature.", 409)
        if action in ("set", "clear"):
            row = self._store().set_goal_mode(cid, action == "set")
        enabled = (row.get("metadata") or {}).get("goalMode") is True
        return {"state": "set", "text": None, "goalMode": True} if enabled else None


@_proofs.checked_result(lambda args, kwargs, result: _native_proofs.check_factory(kwargs, result))
def create_adapter(backend: Any = None) -> NeyviaAdapter:
    return NeyviaAdapter(backend)
