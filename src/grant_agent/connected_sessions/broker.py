"""The live service behind connected sessions.

It hosts the app adapters (Claude Code, Codex, OpenCode), runs one worker thread per turn,
stamps every adapter event with a monotonic cursor into a bounded ring buffer, and serves the
same state to every Neyvia client (desktop, browser, phone) through ``wait_events``. Runs are
durable in ``.agent_control/connected_chats.sqlite3``: a send is idempotent by request id, a
session has at most one active run, and a run whose owner process died is marked
``interrupted`` and never resent.

Adapters are imported lazily; a missing or failing adapter becomes an unavailable source with
a reason, never a crash. Adapters must be thread safe: the broker calls ``interrupt``,
``answer``, ``read`` and ``live_status`` from request threads while ``start_turn`` runs.
"""
from __future__ import annotations

import atexit
import dataclasses
import functools
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from ..chat_run_control import process_started_at
from .events import EventBuffer, bound_event
from .model import HANDOVER, Capabilities, SessionSummary, TurnOptions, slept
from .plan import latest_plan
from .registry import (  # AdapterError, FACTORIES and register_adapter are re-exported for adapters and tests
    APP_LABELS, APPS, CATEGORIES, FACTORIES, FIRST_TURN_PREFIX, AdapterError, ConnectedError, Registry, as_connected,
    bounded, chat_names, describe,
    jsonable, make_session_id, normalize_app, parallel, parse_session_id, register_adapter,
)
from .runs import (ACTIVE_STATES, AGENT_GONE, AGENT_GONE_STOPPED, AGENT_LEFT, GOES_ON_WHEN_ASKED, KEPT_BY_ITS_WORK, NOT_DELIVERED, is_pending,
                   RESUME_FAILED, RESUME_MIN_WORK_SECONDS, RESUME_NOTE, RESUME_PREFIX, RESUME_WINDOW_SECONDS, RESUMED_AFTER_RESTART, TERMINAL_STATES, RunStore, agent_exited, iso,
                   never_sent, only_reads, persistent_fields, person_stop, public_run, reports_error, request_fingerprint, restart_interrupted, resume_request_id,
                   unconfirmed)
from .jobs import CHECK_SECONDS as JOB_CHECK_SECONDS, NUDGE, NUDGE_PREFIX, JobStore, waiting_reply, watch as watch_jobs
from .seen import SeenStore, _epoch
from .runs import mode_kept as _mode_kept
from .. import chat_changes, proofs_a_sessions as _proofs
from ..failure_words import chat_failure
from ..neyvia_devices import this_pc as _this_pc
from ..neyvia_impact import warm_for as warm_impact
from ..owner_update_text import tail
from ..shown_text import answers_as_asked, shown, shown_detail, shown_notice, shown_request
from ..state_recovery import reads_again

log = logging.getLogger("neyvia.connected_sessions")
_PLAN_SCOPE = ContextVar("connected_plan_recovery_scope", default=None)

_RUN_STATES = ACTIVE_STATES | TERMINAL_STATES
# Refusals that mean a session has no history to read (never created, or created but its first message never went in).
_NO_HISTORY_CODES = frozenset({"session_unavailable", "session_not_found"})
_STATUS_FOR_RUN = {"queued": "working", "running": "working",
                   "waiting_approval": "waiting_approval", "waiting_input": "waiting_input"}

MAX_MESSAGE_CHARS = 1_000_000  # 21 Nov: 100k refused pasted logs and files
MOST_STEERS = 50  # what the person sent into one running turn, kept until the agent has worked through it
MAX_IMAGES = 6
MAX_IMAGE_BASE64_CHARS = 12 * 1024 * 1024
MAX_IMAGES_TOTAL_CHARS = 24 * 1024 * 1024
NEW_SESSION_WAIT_SECONDS = 15.0
HELD_SEND_POLL_SECONDS = 3.0  # how often a held message checks whether the other app let go of its chat
HELD_SEND_MAX_SECONDS = 12 * 3600
PAGE_LIMIT = 200
TOOL_OUTPUT_PAGE_CHARS = 8 * 1024
TOOL_OUTPUT_FULL_CHARS = 256 * 1024  # bound for an item carried by a live event
FULL_TOOL_OUTPUT_CHARS = 1_000_000  # bound for "full output on demand"
MAX_SUBSCRIBERS = 64
_OVERLAY_TTL = 10.0
_QUESTION_RETRY_SECONDS = 3.0  # a first-turn question waits this long for its run to name the chat
_ADOPT_QUESTIONS_SECONDS = 60.0  # how often a chat listing looks in chat folders for a question left there
_DEFAULT_IDLE_WATCHDOG_SECONDS = 30 * 60
CHAT_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")  # as Codex and Claude Code name a chat
LISTING_PAGES_SECONDS = 60.0  # how long the later pages of a chat list come from the reading its first page made
# What a chat list row takes from its chat's newest run: its state and times, and a question it waits on (_decorate,
# attention.request_attention). The rest of a run record (about 37 KB) is not read for a list.
LISTED_RUN_FIELDS = ("state", "startedAt", "updatedAt", "lastActivityAt", "pendingRequest")
LIST_PATIENCE = 0.35  # a quick list waits this long for an app whose chats are already known
FIRST_LIST_PATIENCE = 2.5  # and this long when an app has not answered since the start
LIST_FLIGHT_JOIN_SECONDS = 30.0  # a source's list read older than this is taken as stuck: it is not waited for
FIRST_LIST_JOIN_SECONDS = 900.0  # but the chat list waits so long for an app's first answer (a large history after an update)
LEASE_SWEEP_SECONDS = 5.0  # how often the tick looks for resource leases whose turn has ended
_AGENT_CHECK_SECONDS = 5.0  # how often the tick looks at the agent process of each live turn that has one
_AGENT_GONE_GRACE_SECONDS = 45.0  # a turn still running this long after its agent exited, with no output, is ended
_RESUME_WAIT_SECONDS = 120.0  # how long a restart's resume waits for the app and its chat to load again
STOP_AGAIN_SECONDS = 1.0  # a Stop this long after the first one means: it has not stopped, try harder
STOPPED_PROGRAM_SECONDS = 60.0  # after this only the app itself says whether a stopped turn still keeps its chat
_RECEIPT_LOOK_SECONDS = 3.0  # how long a restart looks in the agent's own chat for a message nobody confirmed
START_NOT_SAVED = ("Neyvia could not save that this was starting, so your message was not sent. Look if the disk is full, "
                   "then try again.")
# How a window's Resume and Restart begin (web nxStore). To an agent that never had the message they would say nothing.
_ALSO_WROTE = "I also wrote this while you were working, and you have not seen it yet:"
_GO_ON_WORDS = ("Resume: continue the work exactly where you were paused.", "Restart: your last turn in this chat was cut off")
CLOSING_TURN_SECONDS = 10.0  # how long a message waits for a turn that is over in the chat but whose program is still ending
_RAN_ELSEWHERE = ("It began on another computer or under an earlier name of this one. If that was another computer, it may have gone "
                  "on there.")
_RESUME_RETRY_CODES = frozenset({"adapter_unavailable", "adapter_busy", "session_busy", "session_not_found"})


# -- the broker ---------------------------------------------------------------------------


# Why a source's chats can't be listed right now, in words a person reads. The raw
# error stays in "detail" for the tooltip and logs; the code drives the sidebar's state.
_SOURCE_WORDS = {
    "adapter_busy": ("loading", "{label} is still loading its chats."),
    "adapter_timeout": ("loading", "{label} is still loading its chats."),
    "rpc_timeout": ("loading", "{label} is still loading its chats."),
    "app_server_starting": ("loading", "{label} is still starting up; its chats appear in a moment."),
    "app_server_stopped": ("offline", "{label} isn't responding right now."),
    "app_server_backoff": ("offline", "{label} isn't responding right now."),
    "app_server_start_failed": ("offline", "{label} couldn't start on this PC."),
    "app_server_closed": ("offline", "{label} isn't responding right now."),
    "codex_unavailable": ("missing", "{label} isn't installed on this PC."),
    "proof_scope_refused": ("off", "{label} is off in this isolated workspace."),
    "local_only": ("off", "{label} is off while Local-only is on."),
}


def source_problem(app: str, error: BaseException | Any) -> dict[str, str]:
    code = str(getattr(error, "code", "") or "error")
    state, words = _SOURCE_WORDS.get(code, ("offline", "{label} couldn't be read right now."))
    detail = describe(error)
    reason = words.format(label=APP_LABELS.get(app, app))
    if code in {"app_server_backoff", "app_server_stopped", "app_server_start_failed"} and "can't start." in detail:
        reason = detail
    return {"code": code, "state": state, "reason": reason, "detail": detail}


# An adapter whose list has only its newest chats says why in ``older_chats``; the chat list passes it on in these words.
_OLDER_WORDS = {
    "loading": "Older {label} chats exist and are still being read. They join the list in a moment.",
    "unread": "Older {label} chats exist but couldn't be read right now. Neyvia tries again with the next list.",
    "not-listed": "{label} has older chats that are not in this list or in search. Open {label} to see them.",
}

# What an adapter says when its program is not on this PC (claude, codex, opencode and harness ``available``).
_NOT_INSTALLED = re.compile(r"is not installed on this computer|^Install .+ first\.|has no local sessions on this PC")

# Waits that are not silence: the turn has not started yet and says so (start sweep and idle watchdog).
_WAITING_NOT_SILENT = frozenset({"resources", "capacity", "elsewhere"})

def _says(text: Any, words: str) -> bool:
    """Whether a message in a chat is the one that was sent, whole lines of it: "go" is not in "a good logo"."""
    start = words.strip()[:10_000]
    if len(start) == 10_000 and start in str(text or "").replace("\r\n", "\n"):
        return True  # of a very long one, such as a pasted log, the page shows only the beginning (codex_items.clip)
    shown, sent = ([line.strip() for line in str(value or "").strip().splitlines()] for value in (text, words))
    return bool(sent) and any(shown[at:at + len(sent)] == sent for at in range(len(shown) - len(sent) + 1))


class _Handover:
    """One turn's message on its way to its program (model.HANDOVER): a Stop until the last moment keeps it back, and the
    run's row says before it goes that it went, so a restart knows whether the agent can have it."""

    def __init__(self, broker: "ConnectedBroker", run: "_LiveRun"):
        self.broker, self.run = broker, run
        self.first = run.data.get("handedOver") is False  # later rounds of a turn change nothing about its own message

    def stopped(self) -> bool:
        return self.run.stop_requested or self.run.terminal or self.broker._stop.is_set()

    def may_go(self) -> bool:
        data = self.run.data
        if self.first and not self.stopped() and data.get("handedOver") is False:
            data.update(handedOver=True, handedOverAt=iso(time.time()))
            if self.broker._persist(self.run) is False and self.broker._persist(self.run) is False and not self.run.terminal:
                data["handedOver"] = False
                raise ConnectedError("start_not_saved", START_NOT_SAVED, 503)
        if not self.stopped():
            return True
        if self.first and data.get("handedOver") is True:
            data["handedOver"] = False
            self.broker._persist(self.run)
        return False

    def arrived(self) -> None:
        if self.run.data.get("handedOver") is True and not self.run.data.get("receivedAt"):
            self.run.data["receivedAt"] = iso(time.time())
            self.broker._persist(self.run)


_INSTALLS = re.compile(r"\b(?:install\w*|setup|msiexec|quit|p?kill|killall|taskkill|ditto|open|osascript|launchctl|restart\w*|apply_update)\b", re.I)


def _installs_neyvia(pid: Any) -> bool:
    """Whether a command of this agent is installing, closing or opening Neyvia right now. Stopped halfway it would leave
    this computer with half a program, so it goes on; the next service ends what is left of that agent, as before."""
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        import psutil
        lines = []
        for child in psutil.Process(pid).children(recursive=True):
            try:
                # A helper's own folder (.neyvia-worktrees) is no sign of it: "npm install" there is ordinary work.
                lines.append(" ".join(child.cmdline()).replace(".neyvia-worktrees", ""))
            except psutil.Error:
                continue
    except Exception:  # noqa: BLE001 - not known: it ends like every other agent
        return False
    # Neyvia's own helper beside each agent (its tools) names Neyvia too, but installs nothing.
    return any("neyvia" in line.lower() and _INSTALLS.search(line) and "grant_agent" not in line and "client.py" not in line for line in lines)


class _LiveRun:
    """In-memory side of a run this process owns; ``data`` is the RunRecord being served."""

    def __init__(self, data: dict[str, Any], adapter: Any, kind: str):
        self.data, self.adapter, self.kind = data, adapter, kind
        self._stop_requested = False
        self.on_stop: Callable[[], None] | None = None  # set while an agent can work on it (ConnectedBroker._worker)
        self.stop_unproven = False  # the program could not say that a stop ended its work
        self.cut_off = False  # Neyvia ended before this turn did: how it goes on is for the next start to find out
        self.stopped_at = 0.0
        self.at_work = 0  # programs that work on this turn right now (ConnectedBroker._working)
        self.terminal = False
        self.limit_timer: threading.Timer | None = None
        self.last_output = time.monotonic()
        self.io_lock = threading.Lock()
        self.answered: set[str] = set()
        self.asked: dict[str, Any] | None = None  # the open request as the app sent it; data["pendingRequest"] is how it is shown
        self.behind: set[str] = set()  # approvals that were asked while another card was in front of the person
        self.edited_files: set[str] = set()
        self.reply_item: Any = None  # the assistant item the turn is ending on, and its text (a job's watch reads it)
        self.last_reply = ""
        self.work_claim_ids: set[str] = set()
        self.cwd: str | None = None
        self.intent = "Connected session turn"
        self.words = ""  # what the sender wrote, until it has gone out
        self.capacity_wait: dict[str, Any] | None = None  # the hold set when the provider was at capacity
        self.capacity_attempts: list[dict[str, Any]] = []
        self.agent_gone_since: float | None = None  # when the agent check first found its agent process gone
        self.reply_id: str | None = None  # this turn's latest assistant item, bound before a follow-up can change the transcript
        self.reply_text = ""
        self.heard = False  # its agent has said or done something
        self.approval_since = 0.0  # when the approval now open was first asked
        self.lesson_lines: list[str] = []
        self.steers: list[dict[str, Any]] = []  # what was sent into this turn, and by whom, until its agent began on it
        self.steers_taken: set[str] = set()

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    @stop_requested.setter
    def stop_requested(self, value: bool) -> None:
        told, self._stop_requested = self._stop_requested, bool(value)
        if value and not told and self.on_stop is not None:
            self.on_stop()


def _access_name(mode: Any) -> str:
    """Another PC's Neyvia before 25 Dec put its name for this PC in front of the choice, and the turn was saved so."""
    return re.sub(r"^pc:[0-9A-Za-z_-]{1,64}:", "", str(mode or ""))


class ConnectedBroker:
    def __init__(self, root: Path, *, backend: Any = None, adapters: dict[str, Any] | None = None,
                 load_defaults: bool | None = None,
                 ring_events: int = 5000, ring_bytes: int = 24 * 1024 * 1024, max_event_bytes: int = 64 * 1024,
                 list_ttl: float = 3.0, live_poll_seconds: float = 2.0, idle_watchdog_seconds: float | None = None,
                 start_cursor: int | None = None, autostart: bool = True, auto_resume: bool | None = None):
        from ..external_chat_inventory import _host

        self.root = Path(root)
        self.db_path = self.root / ".agent_control" / "connected_chats.sqlite3"
        self.host = _host(self.root)
        self.token = uuid.uuid4().hex
        self.registry = Registry(self.root, backend, adapters, adapters is None if load_defaults is None else load_defaults)
        self.registry.on_ready = self._adapter_ready
        for name, ready in (adapters or {}).items():
            self._adapter_ready(name, ready)
        self.seen = SeenStore(self.root)
        self.list_ttl, self.live_poll_seconds = list_ttl, live_poll_seconds
        self.events = EventBuffer(self.host["deviceId"], max_events=ring_events, max_bytes=ring_bytes,
                                  max_event_bytes=max_event_bytes, start_cursor=start_cursor)
        if idle_watchdog_seconds is None:
            try:
                configured = float(os.environ.get("NEYVIA_CONNECTED_IDLE_SECONDS") or 0)
            except ValueError:
                configured = 0.0
            idle_watchdog_seconds = max(_DEFAULT_IDLE_WATCHDOG_SECONDS, configured)
        self.idle_watchdog_seconds = idle_watchdog_seconds
        self._autostart = autostart
        # Continue a turn cut off by a restart once (runs.RESUME_NOTE); off with autostart (tests) unless asked.
        self.auto_resume = autostart if auto_resume is None else auto_resume
        self._resumes_seen: set[str] = set()  # cut-off runs this process already picked for a resume
        # Turns that a restart cut off or left waiting and that go on in a moment, each until its chat works again: the row, and
        # until when it counts (folder_taken). Neyvia's own work lets them go first in their folder.
        self._goes_on: dict[str, tuple[dict[str, Any], float]] = {}
        self._folder_keys: dict[str, str] = {}
        self.works_for: dict[str, str] = {}  # request id of a turn about to start -> the chat that asked for it (resource_admission.works_for)
        self._resume_priority: dict[str, str] = {}  # request id of a continuation -> the priority of the turn it goes on with
        self._lock = threading.RLock()
        self._stopping: dict[str, _LiveRun] = {}  # stopped turns whose program has not been seen to end yet
        from .content_search import ContentSearch
        def content_allowed(scope, sid):
            if scope == "internal":
                return True
            from ..cue_memory import private_sessions
            return sid not in private_sessions(self.root, scope.removeprefix("account:"))
        # A saved chat searchable from this account does not need a running
        # agent. Use the same read-only adapter as opening its transcript.
        self.content_search = ContentSearch(lambda app: self._adapter(app, history=True), content_allowed)
        self._event_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._live: dict[str, _LiveRun] = {}
        self._self_started: dict[str, _LiveRun] = {}  # chat -> the turn its app started by itself, until the app ends it
        # chat -> such a turn that began while the run before it was still ending here; it is taken on after that run
        # (run id -> its app and what it said of its state: that it began, and how it ended if it has).
        self._self_started_next: dict[str, dict[str, tuple[str, list[dict[str, Any]]]]] = {}
        self._self_started_lock = threading.RLock()  # taken before _lock, never while holding it
        self._subscribers: set[str] = set()
        self._last_subscriber = float("-inf")
        self._list_cache: dict[str, tuple[float, list[SessionSummary]]] = {}
        # One list read in flight per source. After a restart the start warm-up and the page's first list read every
        # source side by side, twice, and a second read the guard caught gave no chats at all (18 Dec).
        self._list_flights: dict[str, dict[str, Any]] = {}
        self._listing_flights: dict[tuple, dict[str, Any]] = {}  # and one merged listing per identical question
        self._list_invalidated_at = 0.0
        self._list_problems: dict[str, dict[str, str]] = {}
        self._listing: tuple | None = None  # (what was asked, when, its rows) for the pages after the first
        self._summaries: dict[str, SessionSummary] = {}
        self._summary_at: dict[str, float] = {}
        # Pack report chats by the session name they report under, so the app's own chat can carry them (one row).
        self._outside: dict[str, SessionSummary] = {}
        self._outside_named: dict[str, list[str]] | None = None  # chat id -> the names above that end with it
        self._live_snapshot: dict[str, dict[str, tuple[str, str | None]]] = {}
        self._live_overlay: dict[str, tuple[str, str | None, str, float]] = {}
        self._latest_seq: dict[str, int] = {}
        # Identical reads of one chat that arrive together share one adapter read (the shell and a pane open it at
        # once); before, the second answered adapter_busy and the chat waited for a retry (21 Oct).
        self._read_flights: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._pending_reads: dict[tuple[int, str], dict[str, Any]] = {}
        # neyvia.ask_user questions: (store file stamp, waiting question by chat id, question ids already noticed).
        self._question_lock = threading.Lock()
        self._question_cache: tuple[int | None, dict[str, dict[str, Any]], frozenset[Any]] = (None, {}, frozenset())
        # Chat folders already checked for a question left there: folder -> (its store stamp, this store's stamp).
        self._adopted: dict[str, tuple[int, int | str | None]] = {}
        self._question_retry_at = float("inf")
        self._last_adopt = float("-inf")
        # (app, its own chat id) -> the ids this computer's chats had before, with something saved under them.
        self._earlier: dict[tuple[str, str], list[str]] | None = None
        self._adopt_running = False
        self._last_poll = 0.0
        self._last_agent_check = float("-inf")
        self._stop = threading.Event()
        # The main chat's feed of chats that ran outside Neyvia: first sweep a minute after start, then every 5 min.
        self._last_outside = time.monotonic() - 240.0
        self._outside_running = False
        self._fed_at: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._auto_recovery_running = False
        self._last_auto_recovery = float("-inf")
        self._auto_recovery_cursor = 0
        from ..state_recovery import RECENT_TURNS_LOST, open_or_replace
        from .runs import whole_records
        self.store, self.jobs = open_or_replace(
            self.db_path, self._open_stores, RECENT_TURNS_LOST, check=self._check_stores, fill=whole_records, after=self._make_tables)
        self.store.leaves_waiting = self.auto_resume  # the service begins those again (begin_waiting); nobody else ends them
        self._last_job_check = float("-inf")
        self._job_watch_running = False
        self._last_lease_sweep = float("-inf")
        from ..database_changes import DatabaseChanges
        self._store_changes = DatabaseChanges(self.db_path)
        self._nothing_to_recover = self._no_open_job = None  # the store version at which the last look found none
        from .authors import RECEIPTS_LOST, _path as receipts_path, hold_receipts, make_table, note_lost
        self._author_anchor = open_or_replace(
            receipts_path(self.root), lambda: hold_receipts(self.root), RECEIPTS_LOST, fill=note_lost,
            after=lambda: make_table(self.root))
        if self.auto_resume:
            for data in self.store.waiting_to_begin():
                self._goes_on[data["runId"]] = (data, time.monotonic() + _RESUME_WAIT_SECONDS)
        self._adopt_survivors()
        self.recover()
        self.limits = None
        if autostart and adapters is None:
            from .live_limits import service_for
            self.limits = service_for(self.root)
        self._ensure_thread()  # also reconciles opted-in terminal runs after a service restart

    def _open_stores(self) -> tuple[RunStore, JobStore]:
        from ..connected_app_chats import create_runs
        store = RunStore(self.db_path, self.token, self._is_live)
        try:
            create_runs(self.db_path)  # the same file: a new one needs this table too
            return store, JobStore(self.db_path)
        except BaseException:
            store.close()
            raise

    def _make_tables(self) -> None:
        self._open_stores()[0].close()

    @staticmethod
    def _check_stores(opened: tuple[RunStore, JobStore]) -> None:
        try:
            opened[0].survivors()
        except BaseException:
            opened[0].close()  # Windows cannot rename a file that is still open
            raise

    def register_adapter(self, app: str, factory: Callable[[Any], Any]) -> None:
        """Register ``factory(backend) -> Adapter`` for one app on this broker."""
        self.registry.register(app, factory)

    def _adapter_ready(self, app: str, adapter: Any) -> None:
        """Give an adapter that has events of its own (goal turns, renames) a way to publish them."""
        hook = getattr(adapter, "set_event_sink", None)
        if callable(hook):
            hook(lambda event, app=app: self._ambient(app, event))

    def _ambient(self, app: str, event: Any) -> None:
        """Take an event that belongs to no run this broker started: a turn of the app's own, or news to publish."""
        try:
            if not isinstance(event, dict) or not event.get("type"):
                return
            stamped = dict(event)
            session = stamped.get("session") if isinstance(stamped.get("session"), dict) else {}
            given = self._normalize_session(app, stamped.get("sessionId"))
            if given:
                stamped["sessionId"] = given
                if stamped["type"] != "session.updated" and self._own_turn_event(app, given, stamped):
                    return
            if isinstance(stamped.get("item"), dict):
                item = jsonable(stamped["item"])
                self._tidy_item(str(stamped.get("sessionId") or session.get("id") or ""), item, TOOL_OUTPUT_FULL_CHARS)
                stamped["item"] = item
                if isinstance(item.get("seq"), int) and stamped.get("sessionId"):
                    with self._lock:
                        self._remember_seq(stamped["sessionId"], item["seq"])
            self._publish(stamped)
            if stamped["type"] == "session.updated":
                self._invalidate_lists()
        except Exception:  # noqa: BLE001 - an adapter's stray event must not break it
            log.exception("dropped a malformed %s event", app)

    def _own_turn_event(self, app: str, session_id: str, event: dict[str, Any]) -> bool:
        """A turn the app started by itself (a Codex goal going on, a message Codex confirmed late) becomes a run like
        any other, so the person can see it, answer it and stop it. True when the event was part of such a turn."""
        if event["type"] != "run.state" or not event.get("runId"):  # may come from the app's reader, which must not wait
            with self._lock:
                run = self._self_started.get(session_id)
            if run is None:
                return False
            self._on_event(run, event)
            return True
        with self._self_started_lock:
            return self._own_turn_state(app, session_id, event)

    def _own_turn_state(self, app: str, session_id: str, event: dict[str, Any]) -> bool:
        with self._lock:
            run = self._self_started.get(session_id)
            noted = (self._self_started_next.get(session_id) or {}).get(event["runId"])
        if run is None or run.data["runId"] != event["runId"]:
            if self.store.load(event["runId"]) is not None:
                self._forget_next(session_id, event["runId"])
                return True  # this turn has ended here; late news of it changes nothing
            run = None
            if event.get("state") in ACTIVE_STATES:
                with self._lock:  # noted before asking: the run in the way may be ending right now, and looks here then
                    self._self_started_next.setdefault(session_id, {})[event["runId"]] = (app, [event])
                run = self._take_on(app, session_id, event["runId"])
                if run is not None:
                    self._forget_next(session_id, event["runId"])
            elif noted:  # it ended while the run before it is still ending here: its own run is made once that one is over
                with self._lock:
                    self._self_started_next[session_id][event["runId"]] = (app, [noted[1][0], event])
        if run is None:
            return False
        try:
            self._on_event(run, event)
        finally:
            if event.get("state") in TERMINAL_STATES:
                with self._lock:
                    self._self_started.pop(session_id, None)
                    live = self._live.get(run.data["runId"]) is run
                if live:
                    if not self._set_state(run, event["state"], error=event.get("error")):
                        self._persist(run)  # it has ended already; its row says so before the run is let go
                    self._retire(run)
        return True

    def _forget_next(self, session_id: str, run_id: str) -> None:
        with self._lock:
            waiting = self._self_started_next.get(session_id) or {}
            waiting.pop(run_id, None)
            if not waiting:
                self._self_started_next.pop(session_id, None)

    def _take_on_next(self, session_id: str | None) -> None:
        """A run of this chat has ended: a turn its app started meanwhile gets its own run now, so it can be stopped, or
        is written down if it has ended too. The end of such a run calls this again for the turn after it."""
        with self._lock:
            if session_id not in self._self_started_next:
                return
        try:
            with self._self_started_lock:
                with self._lock:
                    app, events = next(iter((self._self_started_next.get(session_id) or {}).values()), ("", []))
                for event in list(events):
                    self._own_turn_state(app, session_id, event)
        except Exception:  # noqa: BLE001 - the run that ended is over either way
            log.exception("could not take on the turn that %s started by itself", session_id)

    def _take_on(self, app: str, session_id: str, run_id: str) -> _LiveRun | None:
        """The run record of a turn the app started by itself; None while another run of this chat is still active."""
        adapter, _ = self.registry.get(app)
        from ..danger_access import kept_marks
        last = self._marked(self.store.latest(session_id)) or {}
        parent = None
        try:  # a helper of another chat: the screens put it there, and a narrower choice of that chat holds for it
            parent = self._parent_of(app, session_id)
        except Exception:  # noqa: BLE001 - the turn runs either way
            log.info("could not ask whose helper %s is", session_id, exc_info=True)
        # A helper has the access its chat had as it was started, so it has it from Danger mode when that one does.
        source = last or (parent and self._own_turn(parent)) or {}
        try:
            summary = self.find_summary(session_id, refresh=False) or self.find_summary(session_id)
        except Exception:  # noqa: BLE001 - the turn runs either way; the last run's folder stands in
            summary = None
        started = process_started_at(os.getpid())
        now = iso(time.time())
        run = _LiveRun({"runId": run_id, "sessionId": session_id, "app": app, "state": "queued", "startedAt": now, "updatedAt": now,
                        "pendingRequest": None, "error": None, "canStop": True, "canSteer": callable(getattr(adapter, "steer", None)),
                        "_ownerStartedAt": started, "adapterStarted": True, "selfStarted": True, "quiet": True, "kind": "turn",
                        "model": last.get("model") or getattr(summary, "model", None), "effort": last.get("effort"),
                        "permissionMode": None if last.get("toolScope") else _mode_kept(last),
                        "accessFrom": "chat", **({} if last.get("toolScope") else kept_marks(source)), "promptCharacters": 0, "taskText": "", "taskAuthor": None,
                        "workspaceRoot": getattr(summary, "cwd", None) or last.get("workspaceRoot")}, adapter, "turn")
        if parent:
            run.data["parentSessionId"] = parent
        survives = getattr(adapter, "survives_restart", None)
        if callable(survives) and survives():
            run.data["detachedHost"] = True
        from ..model_usage import CodexUsage
        run.usage_tracker = CodexUsage(None)
        run.memory_context, run.held_by, run.steer_after = None, None, run.data["canSteer"]
        run.cwd = run.data["workspaceRoot"]
        try:
            claimed = self.store.claim(run.data, hashlib.sha256(f"self-started\0{run_id}".encode()).hexdigest(), started,
                                       is_free=self._run_is_over,
                                       register=lambda: self._live.__setitem__(run_id, run),
                                       unregister=lambda: self._live.pop(run_id, None))
        except ConnectedError as exc:
            log.warning("turn %s, which %s started by itself, has no run of its own yet: %s", run_id, app, exc.message)
            return None
        if not claimed:
            return None
        with self._lock:
            self._self_started[session_id] = run
        self._ensure_thread()
        self._not_after_danger(run)
        return run

    def _not_after_danger(self, run: _LiveRun) -> None:
        """Codex starts a goal's turns by itself, with the access of the last message. When that was Danger mode's and
        Danger mode is off, such a turn is ended at once: only a message can give the chat its own access back. A helper of
        a turn that still works belongs to that turn."""
        from ..danger_access import after, given, label, over
        if not over(self.root, run.data):
            return
        with self._lock:
            if any(not live.terminal and given(live.data) and live.data.get("sessionId") == run.data.get("parentSessionId")
                   for live in self._live.values() if live is not run):
                return
        self._notice(run, "danger-over", f"Neyvia ended this turn, which {APP_LABELS.get(run.data['app'], run.data['app'])} started by itself. It would "
                     "have gone on with the full access from Danger mode, which is off now. Send a message here to go on: the chat then "
                     f"has {label(run.data['app'], after(run.data['app'], run.data))} again.")

        def end() -> None:
            try:
                run.adapter.interrupt(run.data["runId"])
            except Exception:  # noqa: BLE001 - it says so itself, and Stop is there
                log.exception("turn %s, started after Danger mode was off, could not be ended", run.data["runId"])
        threading.Thread(target=end, daemon=True, name="connected-after-danger").start()

    def _notice(self, run: _LiveRun, name: str, text: str) -> None:
        session_id = run.data.get("sessionId")
        if session_id:
            self._on_event(run, {"type": "item.added", "sessionId": session_id, "item": {
                "id": f"{name}:{run.data['runId']}", "seq": self._latest_seq.get(session_id, 0) + 1, "kind": "notice",
                "at": iso(time.time()), "data": {"text": text, "level": "warning"}}})

    def danger_switched(self, enabled: bool) -> list[dict[str, Any]]:
        """Danger mode was switched on or off. The windows read their lists again, and a turn that works with the full access
        it gave says in its chat what holds from now on. Returns those turns."""
        from ..danger_access import after, given, label, mode_now
        self._publish({"type": "danger.changed", "enabled": enabled})
        self._publish({"type": "provider.models.changed", "apps": sorted(APPS)})
        if enabled:
            return []
        with self._lock:
            working = [run for run in self._live.values() if not run.terminal and given(run.data) and run.data.get("adapterStarted")]
        found = []
        for run in working:
            app = run.data["app"]
            own, narrow, narrowed = label(app, after(app, run.data)), getattr(run.adapter, "narrow_access", None), False
            if callable(narrow):
                try:
                    narrowed = bounded(lambda run=run: narrow(run.data["runId"], mode_now(self.root, run.data)), 5, "narrow") is True
                except Exception:  # noqa: BLE001 - it is said below that this turn keeps it
                    log.info("run %s keeps its access until it ends", run.data["runId"], exc_info=True)
            if narrowed:
                with self._lock:
                    run.data["accessNarrowed"] = True
                self._persist(run)
            self._notice(run, "danger-off", (
                f"Danger mode is off. This turn goes on with {own}; what it began before still finishes." if narrowed else
                f"Danger mode is off. {APP_LABELS.get(app, app)} finishes this turn with the full access it started with; Neyvia's own tools have "
                f"stopped giving it. Your next message has {own} again. To end the full access now, press Stop."))
            found.append({"runId": run.data["runId"], "sessionId": run.data.get("sessionId") or run.data.get("pendingSessionId"), "app": app,
                          "fullAccessUntilItEnds": not narrowed})
        return found

    # -- runs -----------------------------------------------------------------------------

    def _is_live(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._live

    def recover(self, *, session_key: str | None = None, run_id: str | None = None,
                session_keys: list[str] | None = None) -> list[dict[str, Any]]:
        """End active runs whose owner is gone; they are never resent. A turn whose final reply had arrived ends
        ``completed`` with a note (only its after-turn work was cut off); any other ends ``interrupted``."""
        if self._stop.is_set():
            return []  # the turns this service lets go of as it ends are the next one's to judge
        filters = {"session_key": session_key, "run_id": run_id}
        if session_keys is not None:
            filters["session_keys"] = session_keys
        recovered = self.store.recover(**filters, ending=self._stop_left_agents)
        for data in recovered:
            from ..neyvia_awareness import release_owner
            try:
                release_owner(self.root, run_id=data["runId"], session=data.get("sessionId"))
            except (OSError, TimeoutError, ValueError):  # the start does not fail over it: a claim of a run that ended expires
                log.exception("could not release run claims %s", data["runId"])
            self._publish({"type": "run.state", "sessionId": data.get("sessionId"), "runId": data["runId"],
                           "state": data["state"], "pendingRequest": None, "error": data["error"],
                           **({"note": data["note"]} if data.get("note") else {}),
                           **({"neverSent": True} if data["state"] == "interrupted" and never_sent(data) else {}),
                           "recovered": True,  # found after a restart: kept in the bell, never a pop-up or phone push
                           **({"quiet": True} if data.get("quiet") else {})})
        if recovered:
            self._invalidate_lists()
        _proofs.check_recovered_runs(recovered)
        self._resume_later(recovered)
        return recovered

    @staticmethod
    def _stop_left_agents(records: list[dict[str, Any]]) -> dict[str, int]:
        """End the agents that a crashed or force-quit service left working on these turns, before their chats go on:
        two agents in one folder mix their edits and commands. Only a process whose saved start time still matches is
        Neyvia's own; any other is left alone. Returns the ones that would not end: {run id: process}."""
        from ..chat_run_control import _stop_process_tree, process_replaced
        from ..process_tree import runs_under
        left: dict[str, int] = {}

        def stop(run_id: str, process: dict[str, Any]) -> None:
            pid = process["pid"]
            if process_replaced(pid, process["startedAt"]) is not False:
                return  # it has ended, or its number belongs to another program now
            if runs_under(os.getpid(), pid):
                left[run_id] = pid  # this agent started Neyvia again itself: ending its tree would end this service too
                return
            log.warning("run %s: its agent process %s outlived the service; stopping it", run_id, pid)
            if not _stop_process_tree(pid) and process_replaced(pid, process["startedAt"]) is False:
                left[run_id] = pid

        found = [(data["runId"], process) for data in records if isinstance(process := data.get("cliProcess"), dict)
                 and isinstance(process.get("pid"), int) and process["pid"] not in (0, 1, os.getpid()) and process.get("startedAt")]
        threads = [threading.Thread(target=stop, args=item, daemon=True, name="connected-left-agent") for item in found]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return left

    # -- resume after a restart -------------------------------------------------------------

    def _resume_later(self, records: list[dict[str, Any]]) -> None:
        """Continue, once and in the same chat, each turn a service or app-server restart (or its own agent process
        exiting mid-turn) cut off."""
        if not self.auto_resume:
            return
        now = time.time()
        picked, unsure = [], []
        for data in records:
            active_at = float(data.get("lastActiveAt") or _epoch(data.get("updatedAt")) or 0)
            worked = active_at - float(_epoch(data.get("startedAt")) or active_at)
            cut_off = restart_interrupted(data) or (agent_exited(data) and worked >= RESUME_MIN_WORK_SECONDS)
            interruption = data.get("interruption") if isinstance(data.get("interruption"), dict) else {}
            # Never continued:
            # - a scoped turn (the resume would run without its scope);
            # - a turn whose message never reached the agent (queued, held for another app, adapter never started);
            # - a turn that was waiting on the person's approval or answer (continuing would act without it);
            # - a turn whose work has a keeper of its own (Night Shift, plans, routines, shared goals, Autopilot, opted-in
            #   recovery): it goes on from there, or its card says that it stopped, so it is never at work twice.
            if not (cut_off and data.get("sessionId") and data.get("kind", "turn") == "turn"
                    and not data.get("toolScope") and data.get("adapterStarted") is not False and not never_sent(data)
                    and not data.get("selfStarted")  # the app goes on with its goal by itself
                    and interruption.get("previousState") not in ("queued", "waiting_approval", "waiting_input")
                    and data.get("senderChannel") not in KEPT_BY_ITS_WORK
                    and not data.get("planRecoveryScope") and not data.get("recoveryPolicy")
                    and not data.get("recoveryParentRunId") and not data.get("persistentMinutes")
                    and resume_request_id(data["runId"]) and not data.get("autoResume")
                    and now - active_at < RESUME_WINDOW_SECONDS):
                if (unconfirmed(data) and data.get("sessionId") and restart_interrupted(data) and not data.get("autoResume")
                        and data.get("senderChannel") not in KEPT_BY_ITS_WORK):
                    unsure.append(data)
                continue
            with self._lock:
                if data["runId"] in self._resumes_seen:
                    continue
                self._resumes_seen.add(data["runId"])
            picked.append(data)
        if picked:
            self._goes_on.update((data["runId"], (data, float("inf"))) for data in picked)
            threading.Thread(target=self._resume, args=(picked,), daemon=True, name="connected-session-resume").start()
        if unsure:  # not continued by itself, but its chat says so when the message never got there
            threading.Thread(target=lambda: [self._not_delivered(data["runId"]) for data in unsure if not self._arrived(data)],
                             daemon=True, name="connected-session-unsure").start()

    def at_work(self, session_id: str) -> bool:
        """Whether a turn of this chat runs or waits, or goes on in a moment, cut off by a restart."""
        if any(time.monotonic() < until and session_id in {data.get("sessionId"), data.get("pendingSessionId")}
               for data, until in list(self._goes_on.values())):
            return True
        return (self.latest_run(session_id) or {}).get("state") in ACTIVE_STATES

    def folder_key(self, folder: Any) -> str:
        """What a folder is called when two pieces of work are compared (one checkout is one folder); "" for no folder."""
        folder = str(folder or "")
        if folder and folder not in self._folder_keys:
            from ..nightshift import folder_lock_key
            if len(self._folder_keys) > 1024:
                self._folder_keys = {}
            try:
                self._folder_keys[folder] = folder_lock_key(folder)
            except (OSError, RuntimeError, ValueError):
                return os.path.normcase(folder)
        return self._folder_keys.get(folder, "")

    def folder_taken(self, folder: str, *, leads=(), but: str = "") -> str | None:
        """Why work that Neyvia starts by itself does not begin in this folder (a ``folder_key``) now, in words for the person:
        an agent changes files there, or goes on there in a moment, cut off by a restart. None when the folder is free.
        ``leads``: the chats this work is for. What waits for room itself, or only for the person, is not in the way."""
        def ids(data):  # a chat may be known by the name it had before its agent gave it one
            return {data.get("sessionId"), data.get("pendingSessionId")}

        for data, until in list(self._goes_on.values()):  # looked at before _live: a turn that goes on is there before it leaves here
            if (data["runId"] != but and time.monotonic() < until and not only_reads(data) and not ids(data) & set(leads)
                    and self.folder_key(data.get("workspaceRoot")) == folder):
                return self.folder_words(data, data.get("taskAuthor") in (None, "person"), goes_on=True)
        from ..resource_admission import waits_for
        for run in list(self._live.values()):
            data, person = run.data, run.data.get("resourcePriority") == "interactive"
            if (data["runId"] == but or run.terminal or only_reads(data) or ids(data) & set(leads)
                    or (data.get("waiting") or {}).get("reason") == "resources"
                    or person and waits_for(run) and data.get("effort") != "persistent"
                    or self.folder_key(data.get("workspaceRoot")) != folder):
                continue
            return self.folder_words(data, person)
        return None

    def folder_words(self, data: dict[str, Any], person: bool, *, goes_on: bool = False) -> str:
        title = (data.get("chatCreation") or {}).get("title")
        try:
            title = getattr(self.find_summary(data["sessionId"], refresh=False), "title", None) or title
        except Exception:  # noqa: BLE001 - a name is a courtesy; the wait is the same without it
            pass
        title = " ".join(str(title or "").split())
        who = (("your chat " if person else "") + "\u201c" + (title if len(title) <= 80 else title[:79].rstrip() + "\u2026") + "\u201d" if title
               else "one of your chats" if person else "another agent")
        return f"Waits its turn: {who} " + ("goes on first" if goes_on else "works") + " in the same folder. This starts by itself after that."

    def _resume(self, records: list[dict[str, Any]]) -> None:
        try:
            self._resume_each(records)
        finally:
            for data in records:
                self._goes_on.pop(data["runId"], None)

    def _resume_each(self, records: list[dict[str, Any]]) -> None:
        from .authors import automation
        for before, data in zip([None, *records], records):
            if before is not None:
                self._goes_on.pop(before["runId"], None)
            run_id = data["runId"]
            options = self.same_settings(data)
            deadline = time.monotonic() + _RESUME_WAIT_SECONDS
            if unconfirmed(data) and not self._arrived(data):
                self._not_delivered(run_id)  # nothing to go on with, and not certain enough to send it again by itself
                continue
            self._resume_priority[resume_request_id(run_id)] = data.get("resourcePriority")  # an answer the person waits for stays one
            try:
                while True:
                    if self._gone_on(data):
                        outcome = None
                        break
                    if (parse_session_id(data["sessionId"]) or ("", self.host["deviceId"]))[1] != self.host["deviceId"]:
                        outcome = {"state": "failed", "reason": _RAN_ELSEWHERE, "at": iso(time.time())}
                        break
                    try:
                        # A new run with its own request id: the original message is never resent, and a second
                        # restart replays this request instead of continuing again.
                        resumed = self.send(data["sessionId"], RESUME_NOTE, resume_request_id(run_id), options,
                                            quiet=bool(data.get("quiet")), sender=automation("supervisor"))
                        outcome = {"state": "started", "runId": resumed["runId"], "at": iso(time.time())}
                        break
                    except ConnectedError as exc:
                        if exc.code not in _RESUME_RETRY_CODES or time.monotonic() > deadline or self._stop.is_set():
                            outcome = {"state": "failed", "reason": exc.message, "at": iso(time.time())}
                            break
                    self._stop.wait(3.0)  # the app or its chat list is still loading after the restart
            except Exception as exc:  # noqa: BLE001 - a failed resume is reported on the interrupted run
                outcome = {"state": "failed", "reason": describe(exc), "at": iso(time.time())}
            finally:
                self._resume_priority.pop(resume_request_id(run_id), None)
            if outcome is None:
                log.info("run %s: its chat went on in a later turn, so it is not continued", run_id)
                continue
            started = outcome["state"] == "started"
            error = RESUMED_AFTER_RESTART if started else RESUME_FAILED.format(reason=outcome["reason"])
            noted = self.store.note(run_id, autoResume=outcome, error=error)
            log.info("run %s: %s after it was cut off %s", run_id, "continued" if started else "not continued",
                     outcome.get("runId") or outcome.get("reason"))
            if noted is not None:
                self._publish({"type": "run.state", "sessionId": noted.get("sessionId"), "runId": run_id,
                               "state": noted["state"], "pendingRequest": None, "error": error, "autoResume": outcome,
                               **({"quiet": True} if noted.get("quiet") else {})})

    def _gone_on(self, data: dict[str, Any]) -> bool:
        """Whether somebody already went on in this chat after the turn that was cut off: the person's Restart, or the work
        that turn belongs to. One more turn that continues it would then only follow theirs."""
        latest = self.store.latest(data["sessionId"])
        return bool(latest) and latest["runId"] not in (data["runId"], resume_request_id(data["runId"]))

    def _arrived(self, data: dict[str, Any]) -> bool:
        """Whether the agent's own chat shows anything of a turn whose message was sent but never confirmed."""
        since = _epoch(data.get("handedOverAt") or data.get("startedAt")) or 0  # a message that waited follows an earlier turn's work
        asked, words = _epoch(data.get("startedAt")) or since, str(data.get("taskText") or "")

        def shows(item: Any) -> bool:
            at = _epoch(getattr(item, "at", None)) or 0  # an app may date the message itself from when it began to prepare
            return at >= since - (item.kind == "user") or (item.kind == "user" and at >= asked - 1 and _says(item.data.get("text"), words))

        deadline, look = time.monotonic() + _RESUME_WAIT_SECONDS, None
        while True:
            try:
                page = self._shared_read(self._adapter(data["app"]), data["sessionId"], None, None, 50, recent=False)
                if any(shows(item) for item in page.items):
                    return True
                look = look or time.monotonic() + _RECEIPT_LOOK_SECONDS  # what the program wrote last may take a moment to show
                if time.monotonic() >= look:
                    return False
            except Exception as exc:  # noqa: BLE001 - the app may still be loading after the restart
                if getattr(exc, "code", None) not in _RESUME_RETRY_CODES or time.monotonic() > deadline:
                    log.warning("run %s: the agent's chat could not be read: %s", data["runId"], describe(exc))
                    return False
            if self._stop.wait(0.5):
                return True  # Neyvia ends again: the next start looks

    def _not_delivered(self, run_id: str) -> None:
        noted = self.store.note(run_id, undelivered=True, error=NOT_DELIVERED)
        log.info("run %s: its message was not confirmed before Neyvia ended; it is left to the person", run_id)
        if noted is not None:
            self._publish({"type": "run.state", "sessionId": noted.get("sessionId"), "runId": run_id, "state": noted["state"],
                           "pendingRequest": None, "error": NOT_DELIVERED, "undelivered": True,
                           **({"quiet": True} if noted.get("quiet") else {})})

    def never_began(self, session_id: str | None) -> bool | None:
        """Whether a chat that has only the id it started under ever reached its agent: True, certainly not; False, it may
        have; None, there is nothing to ask, as the chat has an id of its own or is still starting."""
        pending = self._pending_record(session_id) if session_id else None
        if not pending or pending["state"] in ACTIVE_STATES or self._pending_target(pending):
            return None
        return never_sent(pending)

    def started_again(self, session_id: str | None) -> dict[str, Any] | None:
        """The run that took the place of a chat that never started, when somebody started it again from there."""
        run = self._pending_record(session_id) if session_id else None
        found, seen = None, set()
        while run and run.get("startedAgainAs") and run["runId"] not in seen:
            seen.add(run["runId"])
            run = self.store.load(run["startedAgainAs"])
            found = run or found
        return self.get_run(found["runId"]) if found else None

    def begin_waiting(self) -> None:
        """Begin the turns again that an earlier service had taken but not yet handed to their agents. Each goes on as the
        same run in the same chat, so whoever waits for it (its window, the chat or the parallel run that started it) sees it
        go on. Called by the service when it is up; work with a keeper of its own is left to that (runs.KEPT_BY_ITS_WORK)."""
        if self.auto_resume:
            threading.Thread(target=self._begin_waiting, daemon=True, name="connected-session-begin-again").start()

    def _with_undelivered(self, session_id: str, items: list[dict[str, Any]], before: int | None, *, earlier: bool) -> list[dict[str, Any]]:
        """The page with the messages that never reached the agent, each where it was written. The agent's own chat, which
        the page is made of, does not know them, so they used to disappear from the chat."""
        try:
            rows = self.store.not_delivered(session_id)
            untaken = [row for run in self.store.not_taken(session_id) for row in run["notTaken"] if self._kept_back(row)]
        except sqlite3.Error:
            return items
        # A missing receipt is not proof of failure. Keep that distinction and
        # the count of pictures to reattach, without copying their bytes.
        sent = []  # id, when, words, latest possible receipt time, message details
        for run in rows:
            if (run.get("taskAuthor") in (None, "person") and not run.get("startedAgainAs")
                    and run.get("senderChannel") not in KEPT_BY_ITS_WORK and (never_sent(run) or unconfirmed(run))):
                ended = _epoch(run.get("updatedAt")) or _epoch(run.get("startedAt")) or 0
                details = {"deliveryUnconfirmed": True} if unconfirmed(run) else {}
                images = (run.get("startOptions") or {}).get("images")
                if isinstance(images, list) and images:
                    details["missingImages"] = len(images)
                sent.append((run["runId"], run.get("startedAt"), run.get("taskText"),
                             ended if unconfirmed(run) and not run.get("undelivered") else 0, details))
                if never_sent(run):  # what the person added while it waited; "sent" marks what somebody else wrote
                    sent += [(f"{run['runId']}-{index}", row.get("at"), row.get("text"), 0, {})
                             for index, row in enumerate(run.get("correctionsBeforeStart") or []) if not row.get("sent")]
            sent += [(row.get("id"), row.get("at"), row.get("text"), 0, {}) for row in run.get("steers") or []]
        sent += [(row.get("id"), row.get("at"), row.get("text"), 0,
                  {"missingImages": row["images"]} if isinstance(row.get("images"), int) and row["images"] > 0 else {})
                 for row in untaken]
        for name, written, words, ended, details in sent:
            words, at = str(words or ""), _epoch(written)
            if at is None or not words.strip() or words == RESUME_NOTE:
                continue
            if any(item.get("id") == f"undelivered-{name}" for item in items):
                continue  # the live event or a previous history page already supplied this row
            dated = [(index, _epoch(item.get("at"))) for index, item in enumerate(items)]
            if any(when is not None and when >= at - 1 and items[index].get("kind") == "user"
                   and not (items[index].get("data") or {}).get("notDelivered")
                   and (items[index].get("data") or {}).get("author") in (None, "person")
                   and (when <= ended or _says((items[index].get("data") or {}).get("text"), words))
                   for index, when in dated):
                continue  # it arrived after all, or was sent again
            above = [index for index, when in dated if when is not None and when <= at]
            below = [index for index, when in dated if when is not None and when > at]
            if (not above and (earlier or before is not None)) or (before is not None and not below):
                continue  # it stands on another page
            place = above[-1] + 1 if above else 0
            seq = (items[place - 1].get("seq") if place else items[0].get("seq") if items else 1) or 0
            items = [*items[:place], {"id": f"undelivered-{name}", "seq": seq, "kind": "user", "at": written,
                                      "data": {"text": words, "attachments": [], "notDelivered": True, **details}}, *items[place:]]
        return items

    def _kept_back(self, row: dict[str, Any]) -> bool:
        """Whether a message of the person that a turn never took (its notTaken) stays with them: it is not on its way as
        the chat's next message."""
        if row.get("author") != "person":
            return False
        if not row.get("next"):
            return True
        from ..ui_command_bus import bus_for
        return (bus_for(self.root).get(row["next"]) or {}).get("status") in (None, "failed")

    def _begin_waiting(self) -> None:
        # The earlier service may still be going, and this one's apps still loading: it looks for a while. After that a
        # waiting turn whose program is gone ends as one that never started, and says so.
        deadline, waiting = time.monotonic() + _RESUME_WAIT_SECONDS, []
        try:
            while not self._stop.is_set() and time.monotonic() < deadline:
                found = self.store.waiting_to_begin()
                self.store.adopting.update(data["runId"] for data in found)
                waiting += found
                for data in list(waiting):
                    try:
                        self._begin_again(data)
                    except Exception as exc:  # noqa: BLE001 - it ends as one that never started
                        if getattr(exc, "code", "") in _RESUME_RETRY_CODES:
                            continue
                        log.warning("run %s could not begin again after the restart: %s", data["runId"], describe(exc))
                        self.store.not_again.add(data["runId"])
                    waiting.remove(data)
                    self._goes_on.pop(data["runId"], None)
                    self.store.adopting.discard(data["runId"])
                    self.recover(run_id=data["runId"])
                self._stop.wait(2.0)
        except sqlite3.Error:
            log.exception("could not look for turns that wait to begin again")
        finally:
            self.store.adopting.difference_update(data["runId"] for data in waiting)
        if not self._stop.is_set():
            self.store.leaves_waiting = False
            self.recover()

    def _begin_again(self, data: dict[str, Any]) -> None:
        run_id, app, session_id, message = data["runId"], data["app"], data.get("sessionId"), data["taskText"]
        asked, chosen, cwd = data["beginAgain"], data.get("startOptions") or {}, data.get("workspaceRoot")
        self._host_check(session_id or data["pendingSessionId"])  # data that came from another PC: that PC may be working on it
        if cwd and not os.path.isdir(cwd):
            raise ConnectedError("invalid_cwd", "The folder of this chat is not there any more.")
        options = TurnOptions(
            model=chosen.get("model"), effort=chosen.get("effort"), permission_mode=chosen.get("permissionMode"),
            images=chosen.get("images") or [], transport=chosen.get("transport"), fork_from=chosen.get("forkFrom"),
            author=data.get("taskAuthor") or "person", sender_identity=asked.get("senderIdentity") or "",
            sender_channel=data.get("senderChannel") or "", sender_name=asked.get("senderName") or "",
            parent_session_id=data.get("parentSessionId"), max_turns=asked.get("maxTurns"), routing=data.get("requestedRouting"),
            model_picked=bool(data.get("modelPicked")), attempts=chosen.get("attempts"), persistent_minutes=chosen.get("persistentMinutes"),
            access_from="danger" if chosen.get("accessFrom") == "danger" else None, chat_access=chosen.get("chatAccess"),
            danger_since=chosen.get("dangerSince"))
        if left := self._stop_left_agents([data]):  # started for this message, which it never got
            raise ConnectedError("agent_left", f"The program from before the restart (process {left[run_id]}) would not end.", 409)
        adapter = self._adapter(app, for_start=not session_id)
        memory_context, held, effort_policy, context = None, None, {}, None
        if session_id:
            summary = self.require_summary(session_id)
            if summary.capabilities.message_owner:
                raise ConnectedError("cannot_continue", "This chat is open in its own app now.", 409)
            from ..neyvia_runtime import enforce
            enforce(self.root, app, options)
            from ..permission_scopes import require_supported_runtime
            require_supported_runtime(self.root, cwd or self.root, session_id, app, options.model)
            memory_context, held = self._ready_for_turn(adapter, session_id, summary, message, options, asked.get("memoryOwner"), run_id)
            from ..model_routing import prepare_broker_effort
            options, effort_policy = prepare_broker_effort(self, "turn", adapter, options, message, session_id, asked.get("effort"))
        else:
            context = {"memoryOwner": asked.get("memoryOwner"), "folderRoute": data.get("folderRoute")}
        saved = self.store.begin_again(run_id, process_started_at(os.getpid()))
        if saved is None:
            return
        run = _LiveRun(saved, adapter, "turn")
        from ..model_usage import CodexUsage, ZERO
        run.usage_tracker = CodexUsage(None if session_id else ZERO)
        run.memory_context, run.held_by, run.start_context = memory_context, held, context
        run.effort_policy, run.requested_effort = effort_policy, asked.get("effort")
        run.steer_after = callable(getattr(adapter, "steer", None)) and bool(getattr(adapter, "supports_steering", True))
        run.pre_start = [(row.get("sent") or row["text"], []) for row in saved.get("correctionsBeforeStart") or []]
        if held:
            run.data.update(canSteer=False, waiting={"reason": "elsewhere", "message": self._held_words(app, held), "since": iso(time.time())})
        run.admission_setup = lambda: self._prepare_admitted(run, message, options, cwd)
        with self._lock:
            self._live[run_id] = run
            self._publish_run_state(run)
        try:
            threading.Thread(target=self._worker, args=(run, message, options, cwd), daemon=True,
                             name=f"connected-session-run-{run_id}").start()
        except RuntimeError:
            self._set_state(run, "interrupted", error="Neyvia could not start this turn. It was not sent.")
            self._retire(run)
        self._invalidate_lists()
        self._ensure_thread()
        log.info("run %s: begun again after the service restarted; its agent had got nothing", run_id)

    def _adopt_survivors(self) -> None:
        """Take over the turns an earlier service left running on a detached app-server (codex_host).

        They are held out of ``recover`` until this process follows each one again as the same run; a run
        that cannot be followed (the app-server is gone too) is then interrupted as before."""
        survivors = [data for data in self.store.survivors() if data.get("app") == "codex"]
        if not survivors:
            return
        self.store.adopting.update(data["runId"] for data in survivors)
        self._goes_on.update((data["runId"], (data, float("inf"))) for data in survivors)
        threading.Thread(target=self._adopt, args=(survivors,), daemon=True, name="connected-session-adopt").start()

    def _adopt(self, survivors: list[dict[str, Any]]) -> None:
        adapter, reason = None, None
        deadline = time.monotonic() + 120
        while adapter is None and time.monotonic() < deadline and not self._stop.is_set():
            adapter, reason = self.registry.get("codex")
            if adapter is None:
                time.sleep(2)
        started = process_started_at(os.getpid())
        for data in survivors:
            run_id = data["runId"]
            if data.get("senderChannel") in GOES_ON_WHEN_ASKED - {"workflow"}:  # a routine takes its turn up again itself
                self._end_left(data)
                self.store.adopting.discard(run_id)
                self._goes_on.pop(run_id, None)
                continue
            try:
                if adapter is None or not callable(getattr(adapter, "reattach", None)):
                    raise ConnectedError("adapter_unavailable", reason or "Codex is not available.", 503)
                run = _LiveRun(data, adapter, "turn")
                from ..model_usage import CodexUsage
                run.usage_tracker = CodexUsage(None)
                run.memory_context, run.held_by, run.steer_after = None, None, bool(data.get("canSteer"))
                run.cwd = data.get("workspaceRoot")
                run.intent = next((line.strip()[:300] for line in str(data.get("taskText") or "").splitlines() if line.strip()),
                                  run.intent)
                with self._lock:
                    self._live[run_id] = run
                if not self.store.take_over(run_id, started):
                    with self._lock:
                        self._live.pop(run_id, None)
                    continue
                run.data["_ownerStartedAt"] = started
                threading.Thread(target=self._reattach_worker, args=(run,), daemon=True,
                                 name=f"connected-session-reattach-{run_id}").start()
                log.info("run %s: following its turn again after the service restarted", run_id)
            except Exception:  # noqa: BLE001 - the run is interrupted below, as it was before detached hosts
                log.warning("run %s could not be followed after the restart", run_id, exc_info=True)
            finally:
                self.store.adopting.discard(run_id)
                self._goes_on.pop(run_id, None)
        self.recover()
        self._ensure_thread()

    def _end_left(self, data: dict[str, Any]) -> bool:
        """Stop what still works on a turn that Neyvia no longer follows. False: it may still be at work."""
        if self._stop_left_agents([data]):
            return False
        if not data.get("detachedHost") or never_sent(data):
            return True
        try:
            adapter = self._adapter(data["app"])
            left = getattr(adapter, "stop_left", None)
            return not callable(left) or bounded(lambda: left(dict(data)), 15, "stop") is True
        except Exception as exc:  # noqa: BLE001 - what cannot be asked is not said to have ended
            log.warning("run %s: what was left of it could not be stopped: %s", data["runId"], describe(exc))
            if getattr(exc, "code", None) == "adapter_unavailable":  # Codex cannot be asked: its own server may work on
                from .codex_host import servers_at_work
                return not servers_at_work()
            return "not_found" in str(getattr(exc, "code", ""))

    def end_left_turn(self, run_id: str) -> bool:
        """Make sure that nothing works on this turn any more, before the work it belongs to gives its task to an agent
        again. False: it is still at work and could not be stopped, so a second agent must not start beside it."""
        self.recover(run_id=run_id)
        data = self.store.load(run_id)
        if data is None:
            return True
        unproven = lambda: "unconfirmed" in str(data.get("error") or "") and not data.get("stopConfirmedAt")  # noqa: E731
        if unproven() and not data.get("cliProcess") and not data.get("detachedHost") and self.store.stopped_before(run_id):
            return True  # the Neyvia that stopped it ended, and with it all that it ran inside
        if data["state"] in ACTIVE_STATES or unproven():
            self.stop(run_id)  # also the second Stop, for a program that did not confirm the first
            data = self._ended(run_id)
            return data["state"] not in ACTIVE_STATES and not unproven()
        if not (restart_interrupted(data) or str(data.get("error") or "").startswith(AGENT_LEFT.split("{")[0])):
            return True
        latest = self.store.latest(data["sessionId"]) if data.get("sessionId") else None
        if latest and latest["runId"] != run_id and latest["state"] in ACTIVE_STATES:
            return True  # its chat went on in a later turn, which has a keeper of its own
        return self._end_left(data)

    def _ended(self, run_id: str, seconds: float = 20.0) -> dict[str, Any]:
        """The turn once its program confirmed the stop, or as it is after a while."""
        until = time.monotonic() + seconds
        while True:
            data = self.store.load(run_id)
            if (data["state"] not in ACTIVE_STATES and (data.get("stopConfirmedAt") or "unconfirmed" not in str(data.get("error") or ""))
                    or time.monotonic() > until or self._stop.wait(.1)):
                return data

    def _reattach_worker(self, run: _LiveRun) -> None:
        final, error = "completed", None

        def emit(event: dict[str, Any]) -> None:
            try:
                if event.get("type") == "turn.model":
                    return
                # A followed turn that hits "the model is at capacity" waits and continues like any other run
                # (21 Oct: Sol's chat, adopted after a service restart, ended on it twice and nothing resumed it).
                if self._capacity_hold(run, event):
                    return
                self._on_event(run, event)
            except Exception:  # noqa: BLE001 - a bad event must not break the adapter's turn
                log.exception("dropped a malformed event from %s", run.data["app"])

        try:
            self._publish_run_state(run)
            if unconfirmed(run.data) and not self._arrived(run.data):  # the newest turn there would be an earlier one
                final, error = "interrupted", NOT_DELIVERED
                run.data["undelivered"] = True
                return
            with self._working(run):
                final = run.adapter.reattach(run.data["sessionId"], run_id=run.data["runId"], emit=emit) or final
            if run.capacity_wait is not None and not run.stop_requested and not run.terminal:
                from ..model_capacity import CONTINUE_TEXT
                options = TurnOptions(model=run.data.get("model") or self._session_model(run.data["sessionId"]),
                                      effort=run.data.get("effort"), permission_mode=_mode_kept(run.data),
                                      access_from="danger" if run.data.get("accessFrom") == "danger" else None,
                                      chat_access=run.data.get("chatAccess"), danger_since=run.data.get("dangerSince"))
                if options.model:
                    run.data["model"] = options.model  # the retry pins the chat's own model, never another
                self._turn_with_capacity(run, CONTINUE_TEXT, options, run.cwd, emit, held=True)
                final = "completed"  # the continued turn reports its own end through emit
        except Exception as exc:  # noqa: BLE001 - report it on the run
            final, error = "interrupted", describe(exc)
        finally:
            try:
                self._set_state(run, "cancelled" if run.stop_requested and final == "completed" else final, error=error)
            finally:
                self._retire(run)
                if not run.stop_requested:
                    self._resume_later([dict(run.data, lastActiveAt=time.time())])

    def _persist(self, run: _LiveRun) -> bool | None:
        """Whether the row was written; None when that was left to a short thread."""
        # The lock order is io_lock, then _lock. A caller that already holds _lock (the per-turn credential binding,
        # warm launches) must never wait for io_lock: its holder is waiting for _lock, and on 7 Dec that cycle froze
        # every chat in the service (lists, starts, events). Such a caller hands the write to a short thread instead;
        # the io_lock holder snapshots after _lock is released, so the row still ends on the latest state.
        if self._lock._is_owned():
            if not run.io_lock.acquire(blocking=False):
                threading.Thread(target=self._persist, args=(run,), daemon=True, name="connected-persist-later").start()
                return None
        else:
            run.io_lock.acquire()
        try:  # snapshots are taken and written in order, so the row ends on the latest state
            with self._lock:
                data = json.loads(json.dumps(run.data))
            saved = self.store.save(data)
            from ..agent_maturity import observe_run
            import sqlite3
            try:
                observe_run(self.root, self.store.load(data["runId"]) or {})
            except (OSError, ValueError, sqlite3.Error):
                log.exception("Could not record measured maturity for %s", data.get("runId"))
            return saved
        finally:
            run.io_lock.release()

    def _record_start(self, run: _LiveRun) -> None:
        """Written before the agent gets its first word. A turn whose row says it was not started may begin again after a
        restart, so a turn whose start cannot be written is not started."""
        if run.data.get("adapterStarted") is True:
            return
        run.data["adapterStarted"] = True
        if getattr(run.adapter, "hands_over", False) is True and run.kind == "turn":
            run.data["handedOver"] = False  # its program starts now; the message itself goes out later (_Handover)
        if self._persist(run) is False and self._persist(run) is False and not run.terminal:
            run.data["adapterStarted"] = False
            raise ConnectedError("start_not_saved", START_NOT_SAVED, 503)

    def _public_run(self, data: dict[str, Any]) -> dict[str, Any]:
        from ..task_feedback import public_feedback
        data["feedback"] = public_feedback(self.root, data["runId"])
        return public_run(data)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            live = self._live.get(run_id)
            if live is not None:
                return self._public_run(json.loads(json.dumps(live.data)))
        self.recover(run_id=run_id)
        data = self.store.load(run_id)
        if data is None:
            raise ConnectedError("run_not_found", "That run was not found.", 404)
        return self._public_run(data)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def latest_run(self, session_id: str) -> dict[str, Any] | None:
        pending = self._pending_record(session_id)
        if pending:
            # A helper's pending id names its first run; once that run learned its real thread, later turns run there.
            # Their latest is the chat's latest (8 Dec: a lead waiting on the pending id saw "completed" while the
            # helper's next turn ran, sent, and met session_busy).
            real = pending.get("sessionId")
            if real and real != session_id and parse_session_id(real) is not None and not self._pending_record(real):
                newer = self.latest_run(real)
                if newer and newer.get("runId") != pending.get("runId"):
                    return newer
            return self._public_run(pending)
        with self._lock:
            # A finished run stays in _live until it is retired; the next turn may already run beside it. The active
            # one is the chat's latest (8 Dec: a message saw the finished run, called the chat idle and met session_busy).
            matches = [live for live in self._live.values() if live.data.get("sessionId") == session_id]
            found = next((live for live in reversed(matches) if live.data.get("state") in ACTIVE_STATES and not live.terminal),
                         matches[-1] if matches else None)
            if found is not None:
                return self._public_run(json.loads(json.dumps(found.data)))
        self.recover(session_key=session_id)
        data = self.store.latest(session_id)
        return self._public_run(data) if data else None

    def last_turn(self, session_id: str, latest: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """The chat's latest run that was not a compact: what it runs with is the chat's own. A compact asked for before
        25 Dec was saved with the mode its caller named, or with none."""
        latest = latest or self.latest_run(session_id)
        if latest and str(latest.get("runId")).startswith("compact-"):
            runs = self.store.session_runs(latest.get("sessionId") or session_id)
            return next((run for run in reversed(runs) if run.get("kind") != "compact"), None)
        return latest

    def _own_turn(self, session_id: str, before: Any = None) -> dict[str, Any] | None:
        """The newest turn that ran with the chat's own access: neither a compact nor a look-only turn (``toolScope``).
        ``before``: the newest one that had started by then."""
        if before is None and not (latest := self.last_turn(session_id) or {}).get("toolScope"):
            return self._marked(latest) or None
        return self._marked(next((run for run in reversed(self.store.session_runs(session_id))
                                  if run.get("kind") != "compact" and not run.get("toolScope")
                                  and (before is None or (_epoch(run.get("startedAt")) or 0) <= before)), None))

    def _marked(self, run: dict[str, Any] | None) -> dict[str, Any] | None:
        """``run`` with what says whose full access it had, also when it is from before that was written down."""
        from ..danger_access import settled
        return settled(self.root, run, lambda: self.store.session_runs(run.get("sessionId") or run.get("pendingSessionId") or ""))

    def access_now(self, run: dict[str, Any] | None) -> str | None:
        """What this turn may do by now (danger_access.mode_now)."""
        from ..danger_access import mode_now
        return mode_now(self.root, self._marked(run))

    def own_access(self, run: dict[str, Any] | None) -> str | None:
        """The access of the chat itself after this turn, without what only Danger mode gave."""
        from ..danger_access import chat_mode
        return chat_mode(self._marked(run))

    def lent_access(self, session_id: str) -> dict[str, Any] | None:
        """What to keep beside a full access that is taken from this chat for later (danger_access.lent)."""
        from ..danger_access import lent
        return lent(self.root, self._own_turn(session_id))

    def same_settings(self, run: dict[str, Any] | None) -> dict[str, Any]:
        """The options for a message that goes on with what this turn was sent with. Full access that only Danger mode gave
        is not among them: the chat has its own access, or Danger mode's again, by the message itself."""
        from ..danger_access import given
        keys = ("model", "effort") if given(self._marked(run)) else ("model", "effort", "permissionMode")
        settings = {**(run or {}), "permissionMode": _mode_kept(run)}
        return {key: settings[key] for key in keys if settings.get(key)}

    def _latest_runs(self, session_ids: list[str], *, recover: bool = True,
                     fields: tuple[str, ...] | None = None) -> dict[str, dict[str, Any] | None]:
        """Fresh page-scoped run state without one SQLite connection per row. ``fields``: only those keys of each run
        (a sidebar page needs the state alone), instead of the whole record clients see."""
        if not session_ids:
            return {}
        selected = set(session_ids)
        shape = (lambda data: {field: data[field] for field in fields if data.get(field) is not None}) if fields else public_run
        with self._lock:
            live_runs = {}
            for live in self._live.values():
                sid = live.data.get("sessionId")
                if sid in selected and sid not in live_runs:
                    live_runs[sid] = shape(live.data) if fields else public_run(json.loads(json.dumps(live.data)))
        missing = [sid for sid in session_ids if sid not in live_runs]
        if recover:
            self.recover(session_keys=missing)
        stored = self.store.latest_many(missing, fields=fields)
        result = {sid: live_runs.get(sid) or ((stored[sid] if fields else public_run(stored[sid])) if sid in stored else None)
                  for sid in session_ids}
        for sid in session_ids:
            if result[sid] is None:
                pending = self._pending_record(sid)
                if pending:
                    result[sid] = shape(pending)
        if not fields:
            for run in result.values():
                _proofs.check_run_record(run)
        return result

    # -- events ---------------------------------------------------------------------------

    def _publish(self, event: dict[str, Any]) -> dict[str, Any]:
        published = self.events.publish(event)
        if event.get("type") == "run.state" and not event.get("delivery"):
            try:
                from ..neyvia_notify import run_event
                run_event(self.root, event, self)
            except Exception:
                log.exception("could not update choice notification")
            try:
                from ..mission_timeline import turn_changed
                turn_changed(self.root, event.get("sessionId"))
            except Exception:
                log.exception("could not update the chat's goal card")
        for listener in tuple(self._event_listeners):
            try:
                listener(published)
            except Exception:
                log.exception("connected event listener failed")
        return published

    def add_event_listener(self, listener: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if listener not in self._event_listeners:
                self._event_listeners.append(listener)

    def remove_event_listener(self, listener: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if listener in self._event_listeners:
                self._event_listeners.remove(listener)

    def head(self) -> int:
        return self.events.head()

    def events_since(self, cursor: int | None) -> tuple[list[dict[str, Any]], int, bool]:
        """(events after ``cursor``, new cursor, resync). Resync when the cursor left the buffer."""
        return self.events.since(cursor)

    def wait_events(self, cursor: int | None, timeout: float) -> tuple[list[dict[str, Any]], int, bool]:
        """Like ``events_since`` but waits up to ``timeout`` seconds for something to deliver."""
        return self.events.wait(cursor, timeout)

    @contextmanager
    def subscription(self):
        """Count a connected client, so live-status polling runs only while someone listens."""
        token = uuid.uuid4().hex
        with self._lock:
            if len(self._subscribers) >= MAX_SUBSCRIBERS:
                raise ConnectedError("too_many_streams", "Too many live connections. Close one and retry.", 429)
            self._subscribers.add(token)
            self._last_subscriber = time.monotonic()
            _proofs.check_subscription(self, token, True)
        self._ensure_thread()
        try:
            yield
        finally:
            with self._lock:
                self._subscribers.discard(token)
                self._last_subscriber = time.monotonic()
                _proofs.check_subscription(self, token, False)

    @property
    def closed(self) -> bool:
        return self.events.closed

    def close(self) -> None:
        """Stop serving; adapters that own a child process (Codex's app-server) shut it down."""
        self._stop.set()
        # A graceful stop (Apply update) writes each live turn's latest state first: its phase, last activity and
        # whether its final reply arrived, which the phase updates alone never save. The next service then ends a
        # turn that only lost its after-turn work as completed (runs.reconcile_cut_off), not interrupted.
        with self._lock:
            live_runs = [live for live in self._live.values() if not live.terminal]
        for live in live_runs:
            try:
                with live.io_lock:
                    with self._lock:
                        data = json.loads(json.dumps(live.data))
                    if data.get("state") in ACTIVE_STATES:
                        self.store.save(data)
            except Exception:  # noqa: BLE001 - shutting down must finish
                log.exception("could not save run %s before closing", live.data.get("runId"))
        self.events.close()
        self._store_changes.close()
        if self.limits is not None:
            self.limits.close()
        for adapter in self.registry.adapters():
            closer = getattr(adapter, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001
                    log.exception("closing an adapter failed")
        # Only a detached Codex goes on by itself and is followed again. Any other program would work on with nobody to
        # see it, answer it or stop it, so it ends here (Neyvia's own agent in warm_sessions.close); the next start
        # continues its chat.
        self._stop_left_agents([live.data for live in live_runs if not live.data.get("detachedHost") and not live.terminal
                                and not _installs_neyvia((live.data.get("cliProcess") or {}).get("pid"))])
        self.store.close()
        self._author_anchor.close()

    # -- summaries ------------------------------------------------------------------------

    def _invalidate_lists(self) -> None:
        with self._lock:
            self._list_invalidated_at = time.monotonic()

    def stored_questions(self) -> dict[str, dict[str, Any]]:
        """Unanswered neyvia.ask_user questions by chat id, from the one store every surface reads.

        Read again only when the store file changes. A question seen for the first time also raises its
        notice (bell and phone); the notice is keyed by the question, so a repeat read raises nothing."""
        from ..agent_questions import list_questions, store_path
        path = store_path(self.root)
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return {}
        with self._question_lock:
            if self._question_cache[0] == stamp and time.monotonic() < self._question_retry_at:
                return self._question_cache[1]
            try:
                rows = list_questions(self.root)
            except (OSError, ValueError):
                log.warning("agent questions could not be read", exc_info=True)
                return {}
            waiting: dict[str, dict[str, Any]] = {}
            unresolved: set[Any] = set()
            retry = False
            for row in rows:
                for key in ("sessionId", "conversationId"):
                    if row.get(key):
                        waiting[str(row[key])] = row
                        if key == "conversationId" or str(row[key]).startswith("conversation_"):
                            waiting[make_session_id("neyvia", self.host["deviceId"], row[key])] = row
                if str(row.get("sessionId") or "").startswith(FIRST_TURN_PREFIX):
                    chat = self.question_session(row)
                    if chat:
                        waiting[chat] = row
                    else:
                        unresolved.add(row.get("questionId"))
                        retry = retry or self._run_still_naming_chat(row)
            # A first-turn question is noticed once its run names the chat, never as a notice pointing nowhere.
            fresh = [row for row in rows if row.get("questionId") not in self._question_cache[2]
                     and row.get("questionId") not in unresolved]
            # A first-turn question whose run is still starting is looked up again a few seconds later; one whose run
            # is unknown or ended without a chat waits for the next change of the store.
            self._question_retry_at = time.monotonic() + _QUESTION_RETRY_SECONDS if retry else float("inf")
            self._question_cache = (stamp, waiting, self._question_cache[2] | frozenset(row.get("questionId") for row in fresh))
        for row in fresh:
            self._raise_question_notice(row)
        return waiting

    def question_session(self, row: dict[str, Any]) -> str:
        """The sidebar chat a question belongs to. The first turn of a chat Neyvia starts in Codex has no thread id
        yet when its tools start, so they ask as ``codex-run:<run id>``; the run knows the chat it became."""
        session_id = str(row.get("sessionId") or "")
        if not session_id.startswith(FIRST_TURN_PREFIX):
            return session_id
        run_id = session_id[len(FIRST_TURN_PREFIX):]
        live = self._live.get(run_id)  # one atomic read: callers may hold the question lock, never the broker lock
        chat = str((live.data.get("sessionId") if live is not None else None)
                   or (self.store.load(run_id) or {}).get("sessionId") or "")
        return chat if parse_session_id(chat) else ""

    def _run_still_naming_chat(self, row: dict[str, Any]) -> bool:
        """Whether a first-turn question's run may still learn its chat id: it is running here or not finished."""
        run_id = str(row.get("sessionId") or "")[len(FIRST_TURN_PREFIX):]
        if run_id in self._live:
            return True
        run = self.store.load(run_id)
        return bool(run) and run.get("state") not in TERMINAL_STATES

    def _earlier_ids(self, saved: dict[str, Any]) -> tuple[dict[tuple[str, str], list[str]], bool]:
        """What is saved in this folder under an earlier id of this computer. A chat whose first message never went in
        exists nowhere else, so it takes its new id right here: the second answer says whether one did."""
        from ..computer_identity import earlier_id
        from ..ui_command_bus import bus_for
        bus, found, mine = bus_for(self.root), {}, {}
        saved = [key for key, row in saved.items() if not (isinstance(row, dict) and row.get("movedTo"))]
        for identity in dict.fromkeys([*reversed(saved), *(bus.get("floating", {}) or {}), *self.store.chats_of_others(self.host["deviceId"])]):
            parsed = parse_session_id(identity)
            if parsed is None or is_pending(identity) or parsed[1] == self.host["deviceId"]:
                continue
            if parsed[1] not in mine:
                mine[parsed[1]] = earlier_id(self.root, parsed[1])
            if mine[parsed[1]]:
                found.setdefault((parsed[0], parsed[2]), []).append(identity)
        renamed = []
        for data in self.store.pending_chats():
            app, device, native = parse_session_id(data["pendingSessionId"]) or ("", "", "")
            if app and device != self.host["deviceId"] and data.get("state") in TERMINAL_STATES and earlier_id(self.root, device):
                now = make_session_id(app, self.host["deviceId"], native)
                self.store.note(data["runId"], pendingSessionId=now)
                renamed.append((data["pendingSessionId"], now))
        self._keep_values_of(renamed)
        return found, bool(renamed)

    def _take_earlier(self, listed: list[SessionSummary], saved: dict[str, Any]) -> bool:
        """Give the chats of this computer what was saved for them under an earlier id of it: the id was made from the
        computer's network name until 25 Dec. Certain only for a chat that is itself here, and never while another computer
        uses the same folder (computer_identity.earlier_id). True when ``saved`` has to be read again."""
        try:
            with self._lock:
                taken, renamed = [], False
                if self._earlier is None:
                    self._earlier, renamed = self._earlier_ids(saved)
                if not self._earlier:
                    return renamed
                for summary in listed:
                    parsed = parse_session_id(summary.id)
                    if parsed and parsed[1] == self.host["deviceId"]:
                        taken += [(earlier, summary.id) for earlier in self._earlier.pop((parsed[0], parsed[2]), ())]
            for earlier, session_id in taken:
                self.store.move_chat(earlier, session_id)
            self._keep_values_of(taken)
            return renamed or bool(taken)
        except (sqlite3.Error, OSError, ValueError):  # the list still shows; the next start takes what is left
            log.warning("what was saved under an earlier id of this computer could not be taken over", exc_info=True)
            return False

    def _keep_values_of(self, pairs: list[tuple[str, str]]) -> None:
        """``_keep_chat_values`` for many chats: one write, however many there are."""
        from ..trajectory_judge import JudgeService
        from ..ui_command_bus import bus_for
        bus, said = bus_for(self.root), []
        if not pairs:
            return
        with bus.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            kept = {row["key"]: json.loads(row["value"]) or {} for row in
                    db.execute("SELECT key, value FROM state WHERE key IN ('sessions', 'floating')").fetchall()}
            sessions, floating = kept.get("sessions", {}), kept.get("floating", {})
            for earlier, session_id in pairs:
                if row := sessions.get(earlier):
                    before = sessions.get(session_id) or {}
                    sessions[session_id] = {**row, **({"id": session_id} if "id" in row else {}), **before}
                    sessions[earlier] = {**row, "movedTo": session_id}
                    said += [(action, {"id": session_id, key: row[key]}) for key, action in
                             (("title", "session.renamed"), ("pinned", "session.pinned"), ("archived", "session.archived"))
                             if row.get(key) and key not in before]
                if earlier in floating:
                    floating.setdefault(session_id, floating.pop(earlier))
            for key, value in kept.items():
                db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))
        for action, payload in said:
            bus.emit(action, payload)
        from ..main_chat import follow
        follow(self.root, dict(pairs))
        for earlier, session_id in pairs:
            judge = bus.get(JudgeService._settings_key(earlier))
            if judge:
                bus.put(JudgeService._settings_key(session_id), {**judge, **(bus.get(JudgeService._settings_key(session_id)) or {})})

    def id_here(self, session_id: Any) -> Any:
        """The id this computer's chat has now, for a link or a window that still knows an earlier one. Any other id stays
        as it is, and is refused where it is used."""
        parsed = parse_session_id(session_id)
        if parsed is None or parsed[1] == self.host["deviceId"]:
            return session_id
        from ..computer_identity import earlier_id
        now = make_session_id(parsed[0], self.host["deviceId"], parsed[2])
        try:
            here = earlier_id(self.root, parsed[1]) and self.find_summary(now)
        except ConnectedError:
            here = None
        if not here:
            return session_id
        from ..ui_command_bus import bus_for
        self._take_earlier([here], bus_for(self.root).get("sessions", {}) or {})  # before anything runs in it
        return here.id

    def _adopt_stranded_later(self, summaries) -> None:
        """At most once a minute, off the listing's path: move a question a chat left in its own folder."""
        now = time.monotonic()
        with self._question_lock:
            if self._adopt_running or now - self._last_adopt < _ADOPT_QUESTIONS_SECONDS:
                return
            self._adopt_running, self._last_adopt = True, now
        folders: dict[str, list[str]] = {}
        for summary in summaries:
            if summary.cwd and parse_session_id(summary.id):
                folders.setdefault(str(summary.cwd), []).append(summary.id)

        def work():
            try:
                self._adopt_stranded_questions(folders)
            except Exception:  # noqa: BLE001 - the next listing tries again
                log.exception("questions left in chat folders could not be checked")
            finally:
                with self._question_lock:
                    self._adopt_running = False
        threading.Thread(target=work, name="connected-questions-adopt", daemon=True).start()

    def _adopt_stranded_questions(self, by_folder: dict[str, list[str]]) -> None:
        """Before 30 Oct a chat's tools could save its question in the chat's own folder, where nothing Paul looks at
        reads it. Move such a question into this store once per change of that folder's file; nothing is answered."""
        from ..agent_questions import adopt_stranded, store_path

        def target_stamp():
            # A question held back because its chat already waits on another moves once this store changes.
            try:
                return store_path(self.root).stat().st_mtime_ns
            except OSError:
                return None
        for folder, ids in by_folder.items():
            try:
                stamp = store_path(Path(folder)).stat().st_mtime_ns
            except (OSError, ValueError):
                continue
            target = target_stamp()
            with self._question_lock:
                if self._adopted.get(folder) in ((stamp, target), (stamp, "unreadable")):
                    continue
            try:
                moved = adopt_stranded(Path(folder), self.root, ids)
            except (OSError, ValueError) as exc:
                # Said once per change of that file, not on every listing.
                log.warning("a question left in %s could not be moved: %s", folder, exc)
                with self._question_lock:
                    self._adopted[folder] = (stamp, "unreadable")
                continue
            if moved:
                log.info("moved %d question(s) left in %s to the question inbox", len(moved), folder)
            try:
                stamp = store_path(Path(folder)).stat().st_mtime_ns
            except OSError:
                continue
            with self._question_lock:
                self._adopted[folder] = (stamp, target_stamp())

    def _raise_question_notice(self, row: dict[str, Any]) -> None:
        session_id = self.question_session(row)
        if parse_session_id(session_id) is None:
            return  # a Neyvia chat raises its own notice when its turn ends on a question
        if session_id != row.get("sessionId"):
            row = {**row, "sessionId": session_id}  # a first-turn question's notice opens the chat its run became
        try:
            from ..neyvia_notify import question_attention
            from .attention import request_attention
            if not request_attention(row, self.store.latest(session_id))["relevant"]:
                return
            question_attention(self.root, row)
        except Exception:  # noqa: BLE001 - the chat still shows the question when its notice fails
            log.exception("could not raise the notice for question %s", row.get("questionId"))

    def _decorate(self, summary: SessionSummary, saved=None, *, questions=None, firsts=None, runs=None) -> SessionSummary:
        # A listing passes its one read of the questions store and of first runs (``firsts``); a single row reads them.
        changes: dict[str, Any] = {}

        def first_run():
            return firsts[summary.id] if firsts is not None and summary.id in firsts else self.store.first(summary.id)
        from .claude_items import is_harness_cwd
        if is_harness_cwd(summary.cwd) or str(summary.title or "").startswith(("Calm redesign live check", "Please reply with exactly CALM_PORT_OK.")):
            changes["origin"] = "neyvia-harness"
        from .projectless import here, owns
        folder = here(self.root, summary.cwd)
        if owns(self.root, folder):
            changes.update(cwd=folder, origin="user", project=None, background=False)
        if not summary.host_device_id:
            changes.update(host_device_id=self.host["deviceId"], host_device_name=self.host["deviceName"])
        with self._lock:
            active = next((live.data for live in self._live.values()
                           if live.data.get("sessionId") == summary.id and live.data["state"] in ACTIVE_STATES
                           and not live.data.get("delivery")), None)
            known_run = next((live.data for live in reversed(list(self._live.values()))
                              if live.data.get("sessionId") == summary.id and not live.data.get("delivery")), None)
            overlay = self._live_overlay.get(summary.id)
            if active is not None:
                # Working counts from the turn's start (the chat's status line uses the same); a wait from when it began.
                since = active.get("startedAt") if _STATUS_FOR_RUN[active["state"]] == "working" else active.get("updatedAt")
                changes.update(status=_STATUS_FOR_RUN[active["state"]], live_owner="neyvia", status_since=since)
                # The broker owns this writer. A stale adapter inventory may
                # still describe the OS lock as belonging to the external app.
                changes["capabilities"] = dataclasses.replace(summary.capabilities,
                    continue_session=True, stop=active["canStop"], steer=active["canSteer"], reason=None)
            # Codex summaries probe OS ownership; a cached overlay must not
            # overwrite a freshly released/acquired writer's status.
            elif summary.app != "codex" and overlay is not None and time.monotonic() - overlay[3] < _OVERLAY_TTL:
                changes.update(status=overlay[0], live_owner=overlay[1], status_since=overlay[2] or summary.status_since)
        from .attention import request_attention
        question = (self.stored_questions() if questions is None else questions).get(summary.id)
        latest = active or known_run or (runs.get(summary.id) if runs is not None else self.store.latest(summary.id))
        # A terminal event wins over the cached provider list from before Stop.
        # A later authored turn or a fresh external writer can still start new work.
        ended = _sort_key((latest or {}).get("updatedAt"))
        if active is None and latest and latest.get("state") in TERMINAL_STATES and (
                _sort_key(summary.last_user_at) <= ended and
                (known_run is not None or summary.live_owner == "neyvia" or _sort_key(summary.updated_at) <= ended)):
            changes.update(status={"failed": "failed", "interrupted": "interrupted", "cancelled": "interrupted"}.get(latest["state"], "idle"),
                           live_owner=None, status_since=latest.get("updatedAt"))
        attention = request_attention(question, latest, summary.last_user_at,
                                      session_status=changes.get("status", summary.status), last_message_at=summary.last_assistant_at)
        changes["attention"] = attention
        changes["last_run_state"] = (latest or {}).get("state")
        if question and attention.get("reason"):
            from ..agent_questions import supersede_question
            supersede_question(self.root, question["questionId"], attention["reason"])
        if latest:
            activity = max((latest.get("updatedAt"), latest.get("lastActivityAt")), key=_sort_key)
            if _sort_key(activity) > _sort_key(summary.updated_at):
                changes["updated_at"] = activity
        if active is None:
            # Only a relevant request can keep a chat in Needs you; historical flags are not live requests.
            if attention["relevant"] and changes.get("status", summary.status) != "working":
                changes.update(status="waiting_input", status_since=(question or {}).get("createdAt") or (latest or {}).get("updatedAt"))
            elif changes.get("status", summary.status) in ("waiting_input", "waiting_approval") and not attention["relevant"]:
                changes.update(status="idle", status_since=None)
        from ..memory_recall import HOST_HINT_PREFIXES
        if str(summary.title or '').startswith(('<neyvia-memory>',) + HOST_HINT_PREFIXES):
            # The title is the chat's first message, so name it from the first run (never the latest reply).
            from ..memory_recall import visible_chat_text
            source = first_run() or active or self.store.latest(summary.id)
            text = visible_chat_text(source['taskText']).strip() if source and source.get('taskText') else ''
            if not text:
                # No run record (an older chat, a pruned store): the packet itself may still carry the words,
                # else a neutral name. A raw memory block is never shown as a title (15 Oct).
                text = visible_chat_text(str(summary.title)).strip()
                if not text or text.startswith(('<neyvia-memory>',) + HOST_HINT_PREFIXES):
                    place = summary.project or (Path(summary.cwd).name if summary.cwd else '')
                    text = f'Chat in {place}' if place else f'Chat in {APP_LABELS.get(summary.app, summary.app)}'
            changes['title'] = text.splitlines()[0][:160]
        from ..ui_command_bus import bus_for
        from .titles import instruction_title, short_title, clean_brief, projected_title
        if saved is None:
            saved = bus_for(self.root).get("sessions", {}).get(summary.id, {})
        if saved.get("executionFolder"):
            changes.update(cwd=here(self.root, saved["executionFolder"]), project=saved.get("project"), origin="user", background=False)
        original = changes.get("title", summary.title)
        brief = saved.get("creationBrief") or summary.brief or original
        if instruction_title(original) and not saved.get("creationBrief"):
            first = first_run()
            if first and first.get("taskText"):
                brief = clean_brief(first["taskText"])
        changes["brief"] = brief[:2000]
        if (summary.app == "neyvia" and str(original or "").strip() == "/parallel"
                and saved.get("derivedTitle") and saved.get("creationBrief")
                and saved.get("derivedFrom") in (None, "", "New conversation")):
            original = ""  # An explicit saved name still wins in projected_title.
        changes["title"] = projected_title(original, saved, summary.cwd)
        from .titles import visible_title
        changes["title"] = visible_title(changes["title"], brief, summary.cwd)
        if saved.get("title") or saved.get("creationTitle") or saved.get("derivedTitle"):
            changes["suggested_title"] = None
        elif instruction_title(original):
            changes["suggested_title"] = short_title(brief, summary.cwd)
        self._fold_report_chat(summary, changes)
        return dataclasses.replace(summary, **changes) if changes else summary

    def _fold_report_chat(self, summary: SessionSummary, changes: dict[str, Any]) -> None:
        """A Claude Code or Codex chat carries what its pack report chat knows: later activity, and work its own
        sub-agents or a wait keep going while the app itself looks idle. The list then drops the report chat."""
        if summary.app not in ("claude-code", "codex") or not self._outside:
            return
        parsed = parse_session_id(summary.id)
        from ..harness_mod_sessions import show_under
        reports = self._reports_of(summary, parsed[2]) if parsed else []
        if not reports:
            return
        for row in reports:
            show_under(row.id, summary.id)
        report = max(reports, key=lambda row: (row.status == "working", _sort_key(row.updated_at)))
        changes["outside"] = {"chatId": report.id}
        for name in ("updated_at", "last_assistant_at"):
            later = max((getattr(row, name) for row in reports), key=_sort_key)
            if _sort_key(later) > _sort_key(changes.get(name, getattr(summary, name))):
                changes[name] = later
        status = changes.get("status", summary.status)
        if (report.status == "working" and status not in ("working", "waiting_approval", "waiting_input")
                and (report.outside.get("busy") or status == "unknown")):
            changes.update(status="working", live_owner=report.live_owner, status_since=report.status_since)

    def _reports_of(self, summary: SessionSummary, native: str) -> list[SessionSummary]:
        """The report chats of an app's own chat. A chat reports under its hashed name, but an agent that chose its own
        session name uses the chat's id, alone or after the app's name ("codex-mac-<id>"). A helper the chat started may
        carry that id too; it stays a chat of its own."""
        from ..harness_mod_sessions import pack_key
        rows = [self._outside.get(pack_key(summary.app, native))]
        if CHAT_ID.fullmatch(native):
            with self._lock:
                if self._outside_named is None:
                    self._outside_named = {}
                    for key in self._outside:
                        if CHAT_ID.fullmatch(key[-36:]):
                            self._outside_named.setdefault(key[-36:].lower(), []).append(key)
                named = [self._outside.get(key) for key in self._outside_named.get(native.lower(), ())]
            words = ("", "codex", "neyvia") if summary.app == "codex" else ("", "claude", "cc", "neyvia")
            for row in named:
                parent = parse_session_id(str(row.outside.get("parent") or "")) if row else None
                if row and row.runtime in (None, summary.app) and re.split(r"[-_]", row.outside["key"][:-36])[0].lower() in words \
                        and not (parent and parent[2] == native):
                    rows.append(row)
        return [row for row in rows if row is not None]

    def _fetch_lists(self, apps: list[str], *, ttl: float, include_running: bool = False,
                     behind: set[str] | None = None, for_list: bool = False,
                     history_modes: dict[str, str] | None = None) -> tuple[dict[str, list[SessionSummary]], dict[str, str]]:
        """Per-app session lists, reusing any taken less than ``ttl`` seconds ago.

        With ``behind`` one slow app no longer holds back all the others (Codex took 4 to 6 s of one list on 17 Dec):
        an app that does not answer within LIST_PATIENCE gives its last reading, its name goes into ``behind``, and its
        answer is kept when it comes, for the list asked for next."""
        now, lists, problems, calls = time.monotonic(), {}, {}, {}
        suffix = ":running" if include_running else ""
        # A live list and a read-only list can have different rows and permissions.
        # Neither the cached list nor a pending request can stand in for the other.
        modes = history_modes or {}
        keys = {app: app + suffix + (":" + modes[app] if app in modes else "") for app in apps}
        joined: dict[str, dict[str, Any]] = {}  # reads already under way that this list takes the answer of
        owned: dict[str, dict[str, Any]] = {}  # reads this list starts, which others may join
        for app in apps:
            with self._lock:
                cached = self._list_cache.get(keys[app])
            if cached and cached[0] >= self._list_invalidated_at and now - cached[0] < ttl:
                lists[app] = cached[1]
                with self._lock:
                    if keys[app] in self._list_problems:
                        problems[app] = self._list_problems[keys[app]]
                continue
            with self._lock:
                flight = self._list_flights.get(keys[app])
                if flight is not None:
                    # Joined only when its answer is as fresh as this list needs: begun after the list was last
                    # changed, not stuck, and (for a forced read) begun after this one was asked.
                    # The chat list also takes an app's first answer since the start however long ago it was asked for.
                    first = for_list and not cached and now - flight["at"] < FIRST_LIST_JOIN_SECONDS
                    if ((first or flight["at"] >= self._list_invalidated_at and now - flight["at"] < LIST_FLIGHT_JOIN_SECONDS)
                            and (ttl > 0 or flight["at"] >= now)):
                        joined[app] = flight
                        continue
                else:
                    flight = owned[app] = self._list_flights[keys[app]] = {"at": now, "done": threading.Event(), "ok": False, "value": None}
            adapter = self.registry.get(app)[0]
            def inventory(app=app, adapter=adapter, flight=owned.get(app)):
                started = time.monotonic()
                try:
                    reader = self._adapter(app, history=True) if hasattr(adapter, "history_reader") else adapter
                    rows = reader.list_sessions(include_archived=True)
                    extra = getattr(reader, "running_sessions", None)
                    if include_running and callable(extra):
                        rows = list({row.id: row for row in [*rows, *extra()]}.values())
                    rows = list(rows or [])
                    with self._lock:  # kept here, so an answer nobody waited for any more still counts
                        taken = started if self._list_invalidated_at > started else time.monotonic()
                        self._list_cache[keys[app]] = (taken, rows)
                        self._list_problems.pop(keys[app], None)
                        if app == "neyvia":  # rebuilt each read, so a deleted report chat leaves it
                            self._outside = {row.outside["key"]: row for row in rows if (row.outside or {}).get("key")}
                            self._outside_named = None
                    for summary in rows:
                        self._remember(summary)
                    if flight is not None:
                        flight["ok"], flight["value"] = True, rows
                    return rows
                except BaseException as exc:
                    if flight is not None:
                        flight["value"] = exc
                    raise
                finally:
                    if flight is not None:
                        self._land(keys[app], flight)
            calls[app] = inventory
        if calls or joined:
            patience = 20.0
            if behind is not None:
                with self._lock:
                    known = all(keys[app] in self._list_cache for app in [*calls, *joined])
                patience = LIST_PATIENCE if known else FIRST_LIST_PATIENCE
            deadline = time.monotonic() + patience
            results = parallel(calls, patience, guard="list") if calls else {}
            for app, (ok, value) in results.items():
                if not ok and app in owned and getattr(value, "code", None) == "adapter_busy":
                    owned[app]["value"] = value  # never started: a stuck earlier read holds the guard
                    self._land(keys[app], owned[app])
            for app, flight in joined.items():
                results[app] = ((flight["ok"], flight["value"]) if flight["done"].wait(max(0.0, deadline - time.monotonic()))
                                else (False, ConnectedError("adapter_timeout", "The app did not answer in time.", 504)))
            for app, (ok, value) in results.items():
                if ok:
                    lists[app] = value
                elif behind is not None and getattr(value, "code", None) in ("adapter_timeout", "adapter_busy"):
                    behind.add(app)
                    with self._lock:
                        last = self._list_cache.get(keys[app])
                    lists[app] = last[1] if last else []
                else:
                    problems[app] = source_problem(app, value)
                    with self._lock:
                        self._list_problems[keys[app]] = problems[app]
                        stale = self._list_cache.get(keys[app])
                    if stale:
                        lists[app] = stale[1]
        return lists, problems

    def _land(self, key: str, flight: dict[str, Any]) -> None:
        """A list read ended: whoever waits on it gets its answer, and the next list reads again."""
        with self._lock:
            if self._list_flights.get(key) is flight:
                del self._list_flights[key]
        flight["done"].set()

    def _remember(self, summary: SessionSummary) -> None:
        """Index a summary for lookups, never replacing one the app updated more recently."""
        with self._lock:
            known = self._summaries.get(summary.id)
            if known is None or _sort_key(summary.updated_at) >= _sort_key(known.updated_at):
                self._summaries[summary.id] = summary
                self._summary_at[summary.id] = time.monotonic()
                if (summary.outside or {}).get("key"):
                    self._outside[summary.outside["key"]] = summary
                    self._outside_named = None

    def find_summary(self, session_id: str, *, refresh: bool = True) -> SessionSummary | None:
        """The session's current summary; an index entry older than the list cache is refreshed first."""
        return self._lookup_summary(session_id, refresh=refresh)[0]

    def require_summary(self, session_id: str) -> SessionSummary:
        """The summary an action needs. A chat the app could not be asked about yet (still starting, or its first
        list requests still running after a restart) is "still loading", never "not found"."""
        summary, problem = self._lookup_summary(session_id)
        if summary is not None:
            return summary
        if problem is not None:
            raise problem
        raise ConnectedError("session_not_found", "That session was not found on this PC.", 404)

    def _pending_record(self, session_id):
        parsed = parse_session_id(session_id)
        if not parsed or parsed[1] != self.host["deviceId"] or not parsed[2].startswith("pending:"):
            return None
        run_id = parsed[2][8:]
        with self._lock:
            live = self._live.get(run_id)
            data = json.loads(json.dumps(live.data)) if live else None
        data = data or self.store.load(run_id)
        return data if data and data.get("pendingSessionId") == session_id else None

    def _pending_summary(self, data):
        creation = data.get("chatCreation") or {}
        return SessionSummary(id=data["pendingSessionId"], app=data["app"],
                              title=creation.get("title") or str(data.get("taskText") or "New chat").splitlines()[0][:100],
                              cwd=data.get("workspaceRoot"), created_at=data.get("startedAt"), updated_at=data.get("updatedAt"),
                              status=_STATUS_FOR_RUN.get(data["state"], "failed" if data["state"] == "failed" else "idle"),
                              model=data.get("model"), live_owner="neyvia" if data["state"] in ACTIVE_STATES else None,
                              # A chat that failed to start takes a new message: send() starts it again with it
                              # (16 Nov: the composer said "can't be continued from this device" under Try again).
                              capabilities=Capabilities(stop=data["state"] in ACTIVE_STATES,
                                                        continue_session=data["state"] not in ACTIVE_STATES))

    def _pending_target(self, pending, *, fresh: bool = True) -> str | None:
        """The provider session a pending chat now stands for, or None when the failed new chat stands in for itself.

        16-17 Nov: a first turn that failed before Claude Code took its message leaves a session id with no transcript.
        Try again and the composer sent into that id, whose summary only the app's full chat list could answer; while
        that list was loading the answer was "still loading" (adapter_busy), so Try again never started a run. The
        adapter now says directly whether the session has history, and a failed chat without one starts again.
        fresh=False lets the chat list reuse the adapter's recent listing instead of rescanning per row."""
        target = pending.get("sessionId")
        if not target or pending["state"] in ACTIVE_STATES:
            return target or None
        adapter, ok, _ = self.registry.availability(pending["app"])
        known = getattr(adapter, "has_history", None) if adapter is not None and ok else None
        if callable(known):
            try:
                try:
                    has = known(target, fresh=fresh)
                except TypeError:
                    has = known(target)
                if not has:
                    return None
            except Exception:  # noqa: BLE001 - an unanswerable check keeps the provider session
                pass
        return target

    def settled_id(self, session_id: str) -> str:
        """The id a chat's own values are kept under. The id it had while it was starting stands for its real one as soon
        as that is known, as it does for messages."""
        pending = self._pending_record(session_id)
        return (self._pending_target(pending) if pending else None) or session_id

    def _keep_chat_values(self, first: str | None, session_id: str, *, leave: tuple[str, ...] = (), moved: bool = False) -> None:
        """What was saved for a chat while it was starting (its name, pin, archive, project, folder, floating window and
        judge settings) belongs to it under ``session_id`` too. What is already saved there wins, and the first id keeps
        its copy: a chat whose first message never went in is still shown under it. ``moved``: the project it was moved to
        also replaces the one ``session_id`` was given by its folder."""
        from ..ui_command_bus import bus_for
        bus = bus_for(self.root)
        if not first or first == session_id:
            return
        kept = {key: value for key, value in ((bus.get("sessions", {}) or {}).get(first) or {}).items() if key not in leave}
        if kept:
            if "id" in kept:
                kept["id"] = session_id
            placed = {"project": kept["project"]} if moved and "project" in kept else {}
            row = bus.update_row("sessions", session_id, placed, kept)
            if placed:
                bus.emit("session.moved", {"id": session_id, **placed})
            for key, action, usable in (("title", "session.renamed", bool), ("pinned", "session.pinned", lambda value: value is not None),
                                        ("archived", "session.archived", lambda value: value is not None)):
                if key in kept and usable(row[key]):
                    bus.emit(action, {"id": session_id, key: row[key]})
        floating = bus.get("floating", {}) or {}
        if first in floating and session_id not in floating:
            bus.update("floating", {session_id: floating[first]})
        from ..trajectory_judge import JudgeService
        judge = bus.get(JudgeService._settings_key(first))
        if judge:
            bus.put(JudgeService._settings_key(session_id), {**judge, **(bus.get(JudgeService._settings_key(session_id)) or {})})

    def _lookup_summary(self, session_id: str, *, refresh: bool = True) -> tuple[SessionSummary | None, ConnectedError | None]:
        pending = self._pending_record(session_id)
        if pending:
            if self._pending_target(pending):
                summary, problem = self._lookup_summary(pending["sessionId"], refresh=refresh)
                if summary is not None or pending["state"] in ACTIVE_STATES:
                    return summary, problem
                # Its session never got history (the first message did not go in): the failed new chat stands in.
            return self._pending_summary(pending), None
        parsed = parse_session_id(session_id)
        if parsed is None:
            return None, None
        app, problem, direct = parsed[0], None, False
        if refresh:
            with self._lock:
                known = self._summaries.get(session_id)
                age = time.monotonic() - self._summary_at.get(session_id, 0.0)
            if known is None or age >= self.list_ttl:
                adapter, ok, why = self.registry.availability(app)
                lookup = getattr(adapter, "session_summary", None) if ok and (known is None or app == "neyvia") else None
                mode = self._history_mode(adapter, why) if not ok else None
                if adapter is None or not (ok or mode):
                    problem = ConnectedError("adapter_unavailable", why or f"{APP_LABELS[app]} is not available.", 503)
                elif callable(lookup):
                    # One chat by its id: the restart's first list requests (busy) cannot hide it.
                    direct = True
                    try:
                        self._remember(bounded(lambda: lookup(session_id), 10, "summary", guard=f"summary:{session_id}"))
                    except (FileNotFoundError, KeyError):
                        pass
                    except Exception as exc:  # noqa: BLE001 - reported to an action as "still loading"
                        if getattr(exc, "code", None) != "session_not_found":
                            problem = self._still_loading(app, exc)
                else:
                    # A session the cache has never heard of may just have been created.
                    _, problems = self._fetch_lists([app], ttl=1.0 if known is None else self.list_ttl,
                                                    history_modes={app: mode} if mode else None)
                    if app in problems:
                        problem = self._still_loading(app, problems[app])
                    older = getattr(adapter, "older_summary", None) if ok else None
                    if known is None and problem is None and callable(older) and session_id not in self._summaries:
                        try:  # a chat older than the ones listed so far
                            self._remember(bounded(lambda: older(session_id), 10, "summary", guard=f"summary:{session_id}"))
                        except Exception as exc:  # noqa: BLE001 - reported to an action as "still loading"
                            if getattr(exc, "code", None) != "session_not_found":
                                problem = self._still_loading(app, exc)
        with self._lock:
            summary = self._summaries.get(session_id)
        if refresh and summary and not direct:
            adapter = self._adapter(app, history=True)
            hook = getattr(adapter, "refresh_summary", None)
            if callable(hook):
                summary = hook(session_id)
                self._remember(summary)
        return (self._decorate(summary), None) if summary else (None, problem)

    @staticmethod
    def _still_loading(app: str, cause: Any) -> ConnectedError:
        """The app could not be asked about this chat. The code is the one callers try again on; the words say what
        happened: every failure used to read "still loading its chats", hours after the start."""
        failed = cause if isinstance(cause, dict) else source_problem(app, cause)
        words = [failed["reason"], *([describe(cause)] if isinstance(cause, MemoryError) else []), "Try again in a moment."]
        error = ConnectedError("adapter_busy", " ".join(words), 503, detail=failed["detail"])
        error.__cause__ = cause if isinstance(cause, BaseException) else None
        return error

    @reads_again
    def list_sessions(self, *, query: str = "", app: str = "", category: str = "", include_archived: bool = False,
                      include_harness: bool = False, limit: int | None = 100, offset: int = 0,
                      force: bool = False, observe: bool = True, include_running: bool = False, quick: bool = False) -> dict[str, Any]:
        """One page of the chats, newest first (``limit=None``: every one). The page at 0 reads them all; the pages
        after it come from that same reading, so a chat that moves meanwhile is neither missed nor listed twice.

        ``quick`` is for a screen that asks again: a slow app's chats come from its last reading and its source says
        ``refreshing``, instead of every chat waiting for that app."""
        from .content_search import current_access
        key = (query, app, category, include_archived, include_harness, include_running, current_access())
        held = self._listing
        if offset and not force and held and held[0] == key and time.monotonic() - held[1] < LISTING_PAGES_SECONDS:
            listing = held[2]
        else:
            listing = self._shared_listing((key, quick), force, lambda: self._listing_rows(
                query=query, app=app, category=category, include_archived=include_archived,
                include_harness=include_harness, force=force, include_running=include_running, quick=quick))
            self._listing = (key, time.monotonic(), listing)
        result = self._listing_page(*listing, query=query, category=category, include_archived=include_archived,
                                    include_harness=include_harness, limit=limit, offset=offset, observe=observe)
        if result["nextOffset"] is None and self._listing and self._listing[2] is listing:
            self._listing = None  # the last page was read: nothing more to keep it for
        return result

    def _shared_listing(self, key: tuple, force: bool, read: Callable[[], tuple]) -> tuple:
        """One merged listing in flight per identical question. The start warm-up and the page's first list asked the
        same thing at once, and each merged and decorated every chat (about 1 s of Python each, 18 Dec). A listing
        is only read here, so whoever asked the same question meanwhile takes it; a forced read always reads."""
        if force:
            return read()
        now = time.monotonic()
        with self._lock:
            flight = self._listing_flights.get(key)
            if flight is None or flight["at"] < self._list_invalidated_at or now - flight["at"] >= LIST_FLIGHT_JOIN_SECONDS:
                flight, mine = {"at": now, "done": threading.Event(), "value": None}, True
                self._listing_flights[key] = flight
            else:
                mine = False
        if not mine:
            if flight["done"].wait(LIST_FLIGHT_JOIN_SECONDS) and flight["value"] is not None:
                return flight["value"]
            return read()  # it failed or stalled: this list reads for itself
        try:
            flight["value"] = read()
            return flight["value"]
        finally:
            with self._lock:
                if self._listing_flights.get(key) is flight:
                    del self._listing_flights[key]
            flight["done"].set()

    def _listing_rows(self, *, query: str, app: str, category: str, include_archived: bool, include_harness: bool,
                      force: bool, include_running: bool, quick: bool = False) -> tuple:
        selected = normalize_app(app)
        if selected and selected not in APPS:
            raise ConnectedError("invalid_app", "Choose one of: " + ", ".join(APPS) + ".")
        wanted = str(category or "").strip().lower()
        if wanted and wanted not in CATEGORIES:
            raise ConnectedError("invalid_category", "Choose one of: " + ", ".join(CATEGORIES) + ".")
        sources, usable, not_here, history_modes = [], [], set(), {}
        from ..harness_connections import source_observations
        backend = self.registry._backend
        observations = source_observations(self.root, backend) if getattr(backend, "root", None) else {}
        for name in APPS:
            adapter, ok, reason = self.registry.availability(name)
            if not ok and _NOT_INSTALLED.search(str(reason or "")):
                not_here.add(name)
            sources.append({"app": name, "label": APP_LABELS[name], "available": ok, "canStart": ok, "reason": reason, **observations.get(name, {}),
                            **({} if ok else {"state": "offline" if "could not be checked" in str(reason or "") else "missing"})})
            if sources[-1].get("connectionState") in {"not-installed", "needs-signin", "signed-out", "missing", "not-accepted"}:
                sources[-1].update(canStart=False, reason=sources[-1].get("connectionNote") or reason)
            readable = self._history_mode(adapter, reason) if not ok else None
            if readable:
                history_modes[name] = readable
                sources[-1].update(available=True, canStart=False, state="history-only")
            if adapter is not None and (ok or readable) and selected in ("", name):
                usable.append(name)
        behind: set[str] = set()
        starting = self.store.pending_chats()  # before the apps' lists: a chat that gets its real id meanwhile is in neither otherwise
        lists, problems = self._fetch_lists(usable, ttl=0.0 if force else self.list_ttl, include_running=include_running,
                                            behind=behind if quick and not force else None, for_list=True, history_modes=history_modes)
        stale_apps = set(problems)
        for source in sources:
            name = source["app"]
            if name in behind:
                source["refreshing"] = True
            if name in problems:
                ready, startable = source["available"], source["canStart"]
                source.update(problems[name])
                source["available"] = False
                source["canStart"] = False
                if source.get("state") == "loading" and ready:
                    # A slow chat-list read says nothing about whether the agent can start a new chat. Marking every
                    # agent unavailable while lists reload made the new-chat picker flip between available and
                    # unavailable after each restart (Paul, 24 Nov).
                    source["available"], source["canStart"] = True, startable
                    if source.get("code") == "adapter_timeout" and name not in lists:
                        # It has not listed its chats once since the start (a large history right after an update). No chats
                        # is not its answer: the window goes on asking, as for an app a quick list did not wait for.
                        source["refreshing"] = True
            if (not source["available"] or name in problems) and selected in ("", name):
                # Availability can fail before _fetch_lists is called. Keep the
                # last good inventory here too, including chats learned by id.
                with self._lock:
                    suffix = ":" + history_modes[name] if name in history_modes else ""
                    cached = self._list_cache.get(name + (":running" if include_running else "") + suffix)
                    if cached is None:
                        cached = self._list_cache.get(name + suffix)
                    known = [row for row in self._summaries.values() if row.app == name
                             and (cached is None or self._summary_at.get(row.id, 0.0) > cached[0])]
                retained = {row.id: row for row in (cached[1] if cached else [])}
                for row in known:
                    if row.id not in retained or _sort_key(row.updated_at) >= _sort_key(retained[row.id].updated_at):
                        retained[row.id] = row
                if cached is not None or retained:
                    lists[name] = list(retained.values())
                    stale_apps.add(name)
                    if cached is not None:
                        # How old that reading is: a list read a few seconds ago while the app answers slowly is not
                        # "delayed" to the person; one from minutes ago is.
                        source["readSecondsAgo"] = max(0, round(time.monotonic() - cached[0]))
            if name in stale_apps and name in lists:
                source["stale"] = True
                source["reason"] = str(source.get("reason") or "Updates are delayed.") + " Showing chats from the last good reading."
        older = {}
        for source in sources:
            if source["app"] in lists and (state := getattr(self.registry.get(source["app"])[0], "older_chats", "")) in _OLDER_WORDS:
                older[source["app"]] = source["olderChats"] = {"state": state, "reason": _OLDER_WORDS[state].format(label=source["label"])}
        from ..ui_command_bus import bus_for
        saved = bus_for(self.root).get("sessions", {}) or {}
        listed = [summary for name in APPS if selected in ("", name) for summary in lists.get(name, [])]
        if self._take_earlier(listed, saved):
            saved = bus_for(self.root).get("sessions", {}) or {}
        pending = self.store.pending_chats()
        listed.extend(self._pending_summary(data) for data in pending
                      if selected in ("", data["app"]) and not self._pending_target(data, fresh=False))
        there, waiting = {summary.id for summary in listed}, {data["pendingSessionId"] for data in pending}
        for data in starting:
            if data["pendingSessionId"] in waiting or selected not in ("", data["app"]):
                continue
            now = self._pending_record(data["pendingSessionId"]) or {}
            if now.get("sessionId") and now["sessionId"] not in there:
                listed.append(self.find_summary(now["sessionId"], refresh=False)
                              or dataclasses.replace(self._pending_summary(now), id=now["sessionId"]))
        # One read of the questions store and one of the first runs a title needs, not one per row (2 Nov: a chat
        # list stat-ed the questions file and opened the runs database once per row, every inventory page).
        from .titles import instruction_title
        wanted_first = [summary.id for summary in listed if str(summary.title or '').startswith('<neyvia-memory>')
                        or instruction_title(summary.title) and not (saved.get(summary.id) or {}).get('creationBrief')]
        found_first = self.store.first_many(wanted_first) if wanted_first else {}
        firsts = {key: found_first.get(key) for key in wanted_first}
        self._adopt_stranded_later(listed)
        questions = self.stored_questions()
        attention_runs = self.store.latest_many([summary.id for summary in listed], fields=LISTED_RUN_FIELDS)
        rows = [self._decorate(summary, saved.get(summary.id, {}), questions=questions, firsts=firsts, runs=attention_runs) for summary in listed]
        if include_running:
            # Detached conductor workers own separate brokers. Their active rows
            # are authoritative even if a native inventory caps old history.
            self.recover()
            indexed = {row.id: row for row in rows}
            for run in self.store.active():
                sid = run.get("sessionId")
                parsed = parse_session_id(sid)
                if not parsed or parsed[1] != self.host["deviceId"] or selected and parsed[0] != selected:
                    continue
                row = indexed.get(sid) or self.find_summary(sid, refresh=False)
                if row is None:
                    row = SessionSummary(id=sid, app=parsed[0], title="Running " + APP_LABELS[parsed[0]],
                                         updated_at=run.get("updatedAt"), model=run.get("model"))
                indexed[sid] = dataclasses.replace(row, status=_STATUS_FOR_RUN[run["state"]], live_owner="neyvia",
                                                  status_since=run.get("startedAt"))
            rows = list(indexed.values())
        # Release QA M17: archiving from the sidebar writes the reversible overlay (session.archive) and leaves the
        # provider's chat untouched, so the list reads the overlay too; otherwise an archived chat said archived: false.
        from ..ui_command_bus import bus_for
        rows = [dataclasses.replace(row, archived=bool(saved[row.id]["archived"]))
                if isinstance(saved.get(row.id), dict) and "archived" in saved[row.id] and bool(saved[row.id]["archived"]) != bool(row.archived)
                else row for row in rows]
        from .content_search import current_access
        access = current_access()
        scope, denied = ("account:" + access[0], access[1]) if access is not None else ("internal", frozenset())
        # A chat that just got its real id may still be marked private under its first one only.
        denied = frozenset(denied).union(*(self.chat_ids(data["pendingSessionId"]) for data in starting
                                           if self.is_private(data["pendingSessionId"], denied)))
        rows = [row for row in rows if not self.is_private(row.id, denied)]
        # One row per chat: a report chat folded into its Claude Code or Codex chat is not listed again. Its reports
        # stay searchable; a match in them shows the chat they belong to.
        from ..harness_mod_sessions import shown_id
        present = {row.id for row in rows}
        folded = {row.id: shown_id(row.id) for row in rows
                  if row.app == "neyvia" and shown_id(row.id) != row.id
                  and (shown_id(row.id) in present or selected == "neyvia")}
        self.content_search.reconcile(list(rows), set(usable) - stale_apps - behind, scope, denied)
        reports = [row for row in rows if row.id in folded]
        rows = [row for row in rows if row.id not in folded]
        observed_rows = list(rows)
        self.seen.baseline((summary.id, summary.updated_at) for summary in rows)
        if not include_archived:
            rows = [row for row in rows if not row.archived]
        if not include_harness:
            rows = [row for row in rows if row.origin != "neyvia-harness"]
        if wanted:
            rows = [row for row in rows if row.category == wanted]
        needle = " ".join(str(query or "").casefold().split())
        content_matches, search_coverage, locations = {}, None, {}
        if needle:
            from .titles import search_text
            content_matches, search_coverage = self.content_search.search(
                rows + reports, query, set(usable) - stale_apps, scope, locations=locations)
            for row in reports:
                if row.id in content_matches:
                    content_matches.setdefault(folded[row.id], content_matches[row.id])
            # An app that is not on this PC and has no chats in the list has none to miss; one that is here and did not
            # answer has.
            unavailable_sources = [source["app"] for source in sources if selected in ("", source["app"]) and not source["available"]
                                   and (source["app"] in lists or source["app"] not in not_here)]
            search_coverage["unavailableSources"] = unavailable_sources
            search_coverage["olderNotSearched"] = sorted(older)
            search_coverage["complete"] = search_coverage["complete"] and not unavailable_sources and not older
            from .content_search import title_match
            rows = [row for row in rows if row.id in content_matches or title_match(query, needle, search_text(row, saved.get(row.id)) + " " + APP_LABELS.get(row.app, "").casefold())]
        rows.sort(key=lambda row: (_sort_key(row.updated_at), row.id), reverse=True)
        return rows, observed_rows, sources, stale_apps, content_matches, search_coverage, locations

    def _listing_page(self, rows, observed_rows, sources, stale_apps, content_matches, search_coverage, locations, *, query: str, category: str,
                      include_archived: bool, include_harness: bool, limit: int | None, offset: int, observe: bool) -> dict[str, Any]:
        bounded = max(1, len(rows)) if limit is None else max(1, min(int(limit or 100), 500))
        start = max(0, int(offset or 0))
        page = rows[start:start + bounded]
        with self._lock:
            latest = dict(self._latest_seq)
        sessions = []
        from .sidebar_cleanup import SidebarSafetyObserver
        from ..ui_command_bus import bus_for
        observer = SidebarSafetyObserver(bus_for(self.root).get("projects", {}).values())
        runs = self._latest_runs([row.id for row in page], fields=("state",)) if observe else None
        for row in page:
            item = row.public()
            item["search_excerpt"] = content_matches.get(row.id)
            # A folded report may supply the excerpt, but its ids belong to a different transcript.
            if row.id in locations:
                item["search_item"] = locations[row.id]
            item["inventory_stale"] = row.app in stale_apps
            if observe:  # a bulk caller (sidebar tidy) observes only the rows it needs
                item.update(self.sidebar_observation(row, observer=observer, cached=True, runs=runs))
            item["unread"] = self.seen.unread(row.id, row.updated_at, latest.get(row.id))
            sessions.append(item)
        result = {"sessions": sessions, "sources": sources,
                "host": self.public_host(),
                "total": len(rows), "nextOffset": start + bounded if start + bounded < len(rows) else None,
                "cursor": self.head()}
        if search_coverage is not None:
            result["searchCoverage"] = search_coverage
        _proofs.check_broker_list(self, observed_rows, sources, result, query=query, category=str(category or "").strip().lower(),
                                  archived=include_archived, harness=include_harness, limit=limit, offset=offset, content_matches=content_matches)
        return result

    def public_host(self) -> dict[str, Any]:
        """This PC as the PCs list names it (Release QA H5): the devices id, plus the prefix inside this PC's chat ids."""
        try:
            pc = _this_pc(self.root)
        except Exception:  # noqa: BLE001 - nothing in the devices folder may take the chat list down
            # No devices folder, no Windows file lock, or a devices file it can't use: the chat list still lists,
            # naming this PC as its chats do.
            pc = {"id": self.host["deviceId"], "name": self.host["deviceName"]}
        return {"deviceId": pc["id"], "deviceName": self.host["deviceName"], "sessionsHostId": self.host["deviceId"]}

    def sidebar_observation(self, summary: SessionSummary, *, observer=None, cached: bool = False,
                            runs: dict[str, dict[str, Any] | None] | None = None) -> dict[str, Any]:
        """Display snapshots or fresh archive safety; no adapter-provided guesses."""
        from .sidebar_cleanup import SidebarSafetyObserver
        from ..ui_command_bus import bus_for
        observer = observer or SidebarSafetyObserver(bus_for(self.root).get("projects", {}).values())
        run = runs.get(summary.id) if cached and runs is not None else self.latest_run(summary.id)
        active = bool(summary.status in {"working", "waiting_approval", "waiting_input"} or run and run.get("state") in ACTIVE_STATES)
        observation = observer.observe_cached(summary.cwd, active=active) if cached else observer.observe(summary.cwd)
        if active:
            observation["has_running_jobs"] = True
        return observation

    def session_cwd(self, session_id: str) -> str | None:
        self._host_check(session_id)
        summary = self.require_summary(session_id)
        return summary.cwd

    def _own_chat(self, session_id: str) -> str | None:
        """The conversation behind a chat of Neyvia's own agent; None for a chat of another app."""
        if parse_session_id(session_id) is None and re.fullmatch(r"conversation_[0-9a-f]{32}", str(session_id or "")):
            session_id = make_session_id("neyvia", self.host["deviceId"], session_id)
        app, native = self._host_check(self.settled_id(session_id))
        return native if app == "neyvia" else None

    def recorded_changes(self, session_id: str, since: float | None = None) -> list[dict[str, Any]]:
        """The files that a chat of Neyvia's own agent changed, as ``diff`` items. Other apps keep them in their history."""
        chat = self._own_chat(session_id)
        return chat_changes.items(self.root, chat, since) if chat else []

    def recorded_stamp(self, session_id: str) -> Any:
        chat = self._own_chat(session_id)
        return chat_changes.stamp(self.root, chat) if chat else None

    def changes_not_recorded(self, session_id: str) -> str:
        """What to say when nothing is written down for a Neyvia chat; "" for a chat of another app."""
        if not self._own_chat(session_id):
            return ""
        summary = self.find_summary(self.settled_id(session_id))
        if summary is None or summary.category != "hybrid":
            return ("No file changes of this chat are recorded for that time. What a command changes outside the chat's folder, or in "
                    "files that Git ignores, may be missing here.")
        return "Neyvia does not record which files this chat's agent changes, so it cannot list or undo them here."

    def mark_seen(self, session_id: str, seq: Any) -> dict[str, Any]:
        if parse_session_id(session_id) is None:
            raise ConnectedError("invalid_session", "That is not a connected session id.")
        try:
            number = int(seq)
        except (TypeError, ValueError) as exc:
            raise ConnectedError("invalid_request", "seq must be a number.") from exc
        session_id = self.settled_id(session_id)
        summary = self.find_summary(session_id)
        self.seen.mark(session_id, number, summary.updated_at if summary else None)
        return {"ok": True}

    def opened_here(self, session_id: str) -> bool:
        """Whether somebody ever read this chat in a window or wrote in it here."""
        return (self.seen.get(session_id) or {}).get("seq") is not None or self.store.latest(session_id) is not None

    # -- live status ----------------------------------------------------------------------

    def _ensure_thread(self) -> None:
        if not self._autostart or self.events.closed:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._tick_loop, name="connected-sessions-tick", daemon=True)
            self._thread.start()

    def _tick_loop(self) -> None:
        checked = time.monotonic()
        while not self._stop.wait(1.0):
            try:
                now = time.monotonic()
                gap, checked = slept(checked, now), now
                if gap:
                    self._after_sleep(gap, now)
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must survive one bad tick
                log.exception("connected sessions tick failed")

    def _after_sleep(self, gap: float, now: float) -> None:
        """The PC slept: that time was not silence, so a turn goes on instead of being stopped for no output."""
        with self._lock:
            for live in self._live.values():
                live.last_output = min(now, live.last_output + gap)
                if live.agent_gone_since is not None:
                    live.agent_gone_since = min(now, live.agent_gone_since + gap)

    def tick(self, now: float | None = None) -> None:
        """One maintenance pass: idle watchdog, and live-status polling while clients listen."""
        now = time.monotonic() if now is None else now
        self._sweep_starts(now)
        self.content_search.rest(now)
        held = self._listing
        if held and now - held[1] > LISTING_PAGES_SECONDS:
            self._listing = None
        if now - self._last_lease_sweep >= LEASE_SWEEP_SECONDS:
            self._last_lease_sweep = now
            from ..resource_admission import sweep_runs
            sweep_runs(self.root)
        self._watchdog(now)
        self._reap_agentless(now)
        # Both looks below read rows that only a commit to the run store can change, so one that found nothing is not
        # repeated until somebody writes there.
        with self._lock:
            jobs_due = (self.auto_resume and not self._job_watch_running
                        and now - self._last_job_check >= JOB_CHECK_SECONDS)
            recover_due = self._autostart and not self._auto_recovery_running and now - self._last_auto_recovery >= 15.0
            if jobs_due:
                self._last_job_check = now
            if recover_due:
                self._last_auto_recovery = now
        version = self._store_changes.version() if self._autostart and (jobs_due or recover_due) else None
        if version is not None:
            jobs_due = jobs_due and version != self._no_open_job
            recover_due = recover_due and version != self._nothing_to_recover
        with self._lock:
            self._job_watch_running = self._job_watch_running or jobs_due
            self._auto_recovery_running = self._auto_recovery_running or recover_due
        if jobs_due:
            threading.Thread(target=self._watch_jobs, args=(version,), name="connected-job-watch", daemon=True).start()
        if recover_due:
            threading.Thread(target=self._reconcile_automatic_recovery, args=(version,), name="connected-auto-recovery",
                             daemon=True).start()
        if self._autostart and not getattr(self, "_queued_messages_resumed", False):
            # Messages an agent queued behind a busy turn are followed by a thread; after a restart those threads are
            # gone, so the first pass picks every still-queued one up again (agents_message.resume_queued).
            self._queued_messages_resumed = True
            try:
                from ..agents_message import resume_queued
                resume_queued(self, self.root)
            except Exception:  # noqa: BLE001 - a later read of each receipt still dispatches it
                log.exception("queued agent messages could not be resumed")
        with self._lock:
            listening = bool(self._subscribers) or now - self._last_subscriber < 5.0
            due = now - self._last_poll >= self.live_poll_seconds
        if listening and due:
            self.poll_live_status(now)
        from ..main_chat import OUTSIDE_SWEEP_SECONDS
        # Waiting on Paul (waiting_agents, replaces Night Shift's separate mode): a question or approval left unanswered
        # while he is away is held for him or, with an evaluator's OK, answered on the low-risk path. Once a minute.
        if self._autostart and now - getattr(self, "_last_waiting_sweep", 0.0) >= 60.0:
            self._last_waiting_sweep = now
            from ..waiting_agents import sweep_later
            sweep_later(self.root, self)
        with self._lock:
            outside = not self._outside_running and now - self._last_outside >= OUTSIDE_SWEEP_SECONDS
            if outside:
                self._outside_running, self._last_outside = True, now
        if outside:
            threading.Thread(target=self._sweep_outside, name="main-chat-outside", daemon=True).start()

    def _reconcile_automatic_recovery(self, version: int | None = None) -> None:
        """Revisit durable candidates; the ordinary admission is the authority gate."""
        try:
            candidates = self.store.automatic_recovery_candidates(self._auto_recovery_cursor)
            if not candidates:
                if not self._auto_recovery_cursor:
                    self._nothing_to_recover = version
                self._auto_recovery_cursor = 0  # wrap; refused rows cannot starve later rows
            for cursor, run_id in candidates:
                if self._stop.is_set():
                    break
                self._auto_recovery_cursor = cursor
                try:
                    import hashlib
                    request_id = "auto-" + hashlib.sha256(run_id.encode("utf-8")).hexdigest()
                    self.recover_authorized_run(run_id, request_id, automatic=True)
                except ConnectedError as exc:
                    log.debug("automatic recovery %s deferred/refused: %s", run_id, exc)
                except Exception:  # one malformed row or transient dependency must not stop reconciliation
                    log.exception("automatic recovery %s could not be reconciled", run_id)
        finally:
            with self._lock:
                self._auto_recovery_running = False

    def _sweep_outside(self) -> None:
        """Feed the main chat the turns that ended in other apps (main_chat.sweep_outside); never blocks the tick."""
        from .. import main_chat
        try:
            rows = self.list_sessions(limit=500, observe=False).get("sessions") or []
            main_chat.sweep_outside(self.root, rows, lambda sid: self.read(sid, limit=40).get("items") or [], dict(self._fed_at))
        except Exception:  # noqa: BLE001 - the feed is a convenience; the next sweep tries again
            log.exception("could not feed outside chats to the main chat")
        finally:
            with self._lock:
                self._outside_running = False

    def poll_live_status(self, now: float | None = None) -> int:
        """Emit ``session.updated`` for sessions the apps report changed; returns the number emitted."""
        from ..local_network_policy import enabled
        if enabled():
            return 0
        now = time.monotonic() if now is None else now
        with self._lock:
            self._last_poll = now
        calls = {}
        for app in APPS:
            adapter, ok, _ = self.registry.availability(app)
            if adapter is not None and ok:
                calls[app] = adapter.live_status
        emitted = 0
        for app, (ok, value) in parallel(calls, 10, guard="live").items():
            if not ok or not isinstance(value, dict):
                continue
            current = {str(key): (str(item[0]), item[1] if len(item) > 1 else None) for key, item in value.items()
                       if isinstance(item, (tuple, list)) and item}
            with self._lock:
                previous = self._live_snapshot.get(app)
                self._live_snapshot[app] = current
            stamp, since = time.monotonic(), iso(time.time())
            with self._lock:
                self._live_overlay = {key: row for key, row in self._live_overlay.items() if stamp - row[3] < 600}
            for sid, (status, owner) in current.items():
                changed = previous is not None and previous.get(sid) != (status, owner)
                with self._lock:
                    old = self._live_overlay.get(sid)
                    # A state first seen at startup began before we looked: leave its start to the app's own summary.
                    self._live_overlay[sid] = (status, owner, since if changed else old[2] if old else None if previous is None else since, stamp)
                if changed:
                    emitted += self._emit_session_updated(sid)
            for sid in (previous or {}):
                if sid not in current:
                    with self._lock:
                        self._live_overlay[sid] = ("idle", None, since, stamp)
                    emitted += self._emit_session_updated(sid)
        return emitted

    def _emit_session_updated(self, session_id: str) -> int:
        with self._lock:
            owned = any(live.data.get("sessionId") == session_id for live in self._live.values())
            summary = self._summaries.get(session_id)
        if owned or summary is None:
            return 0
        adapter = self._adapter(summary.app)
        hook = getattr(adapter, "refresh_summary", None)
        if callable(hook):
            summary = hook(session_id)
            self._remember(summary)
        self._publish({"type": "session.updated", "session": self._decorate(summary).public()})
        return 1

    def _sweep_starts(self, now):
        """Bound pre-session startup, including an adapter/setup thread that never returns."""
        def limit(run):
            # Claude assigns a new session only after its CLI and plugins
            # initialize. Cold starts on a loaded PC can exceed a minute.
            return 180 if run.data.get("app") == "claude-code" and run.data.get("adapterStarted") else 45

        def expired(run):
            return (not run.terminal and not run.stop_requested and not run.data.get("sessionId")
                    and now - run.last_output > limit(run)
                    and (run.data.get("waiting") or {}).get("reason") not in _WAITING_NOT_SILENT)

        with self._lock:
            stalled = [run for run in self._live.values() if expired(run)]
        for run in stalled:
            # An earlier timeout may have taken long enough for this chat to start.
            with self._lock:
                if not expired(run):
                    continue
                run.stop_requested = True
                seconds = limit(run)
            detail = (f"The app did not finish starting this chat within {seconds} seconds. It may have reached the provider. Check before trying again."
                      if run.data.get("adapterStarted") else "This chat could not start within 45 seconds. Your message was kept. Try again.")
            self._set_state(run, "failed", error=detail)
            self._retire(run)
            threading.Thread(target=self._quiet_interrupt, args=(run,), daemon=True, name="chat-start-timeout").start()

    def _watchdog(self, now: float) -> None:
        """Stop a turn that has produced no output for the idle limit; waiting turns are exempt."""
        with self._lock:
            observed = [(live, live.data["state"], live.stop_requested, live.last_output) for live in self._live.values()]
            # A turn still waiting for room on this PC (or for capacity, or for another PC) has not started: it says it is
            # waiting and is never timed out as silent (17 Nov: two queued proof chats ended "No output for 30 minutes").
            idle = [live for live in self._live.values() if live.data["state"] in ("queued", "running")
                    and (live.data.get("waiting") or {}).get("reason") not in _WAITING_NOT_SILENT
                    and not live.stop_requested and now - live.last_output >= self.idle_watchdog_seconds]
        protected = [live for live in idle if (self._agent_status(live) or {}).get("alive") is True or self._turn_alive(live)]
        idle = [live for live in idle if live not in protected]
        with self._lock:
            idle = [live for live in idle if not live.terminal and not live.stop_requested]
            _proofs.check_watchdog_selection(self, observed, now, idle, protected=protected)
            for live in idle:
                live.stop_requested = True
                live.data["stopSource"] = "idle_watchdog"
                live.data["stopReason"] = "No output and no verified live agent process."
        for live in idle:
            duration = (f"{self.idle_watchdog_seconds:g} seconds" if self.idle_watchdog_seconds < 60
                        else f"{int(self.idle_watchdog_seconds // 60)} minutes")
            self._set_state(live, "interrupted", error=f"No output for {duration}, so Neyvia stopped this turn.")
            threading.Thread(target=self._quiet_interrupt, args=(live,), name="connected-idle-stop", daemon=True).start()

    @staticmethod
    def _turn_alive(live: _LiveRun) -> bool:
        """True when the adapter says the turn's own process still runs (``turn_alive``). Such an adapter has its own,
        longer limit for a quiet turn (Claude Code: hours for a long command, a day for background work) and tells the
        person it keeps going, so the idle limit here must not end it. Only this check reads it."""
        probe = getattr(live.adapter, "turn_alive", None)
        if not callable(probe):
            return False
        try:
            return probe(live.data["runId"]) is True
        except Exception:  # noqa: BLE001 - a check that fails says nothing about the turn
            log.warning("could not check whether run %s is still working", live.data["runId"], exc_info=True)
            return False

    @staticmethod
    def _quiet_interrupt(live: _LiveRun) -> None:
        try:
            interrupt = getattr(live.adapter, "interrupt_with_reason", None)
            if callable(interrupt):
                interrupt(live.data["runId"], source="idle_watchdog", reason=live.data.get("error") or "No output and no verified live agent process.")
            else:
                live.adapter.interrupt(live.data["runId"])
        except Exception:  # noqa: BLE001
            log.exception("interrupt after idle watchdog failed")

    def _agent_status(self, live: _LiveRun) -> dict[str, Any] | None:
        """The turn's agent process as its adapter reports it (``child_status``), or None when it has none or
        cannot tell. The process is recorded on the run (``agentProcess``) so Apply update can see it too."""
        probe = getattr(live.adapter, "child_status", None)
        if not callable(probe):
            return None
        try:
            status = probe(live.data["runId"])
        except Exception:  # noqa: BLE001 - an agent check that fails says nothing about the turn
            log.warning("could not check the agent process of run %s", live.data["runId"], exc_info=True)
            return None
        if not isinstance(status, dict) or not status.get("pid"):
            return None
        process = {"pid": int(status["pid"]), "startedAt": status.get("startedAt")}
        with self._lock:
            changed = not live.terminal and live.data.get("agentProcess") != process
            if changed:
                live.data["agentProcess"] = process
        if changed:
            self._persist(live)
        return status

    def _reap_agentless(self, now: float) -> None:
        """End a turn whose agent process exited while the turn never ended.

        22 Oct: two Native turns stayed running for good after their agent CLI exited (the service call that ran
        it never returned), so Stop changed nothing and Apply update waited on them until their rows were fixed
        by hand. A turn whose agent has been gone for the grace period, with no output since, now ends: failed
        with the agent's own last error when it reported one, else interrupted."""
        with self._lock:
            if now - self._last_agent_check < _AGENT_CHECK_SECONDS:
                return
            self._last_agent_check = now
            runs = [live for live in self._live.values() if not live.terminal and live.data["state"] in ACTIVE_STATES]
        for live in runs:
            if getattr(live, 'second_look_reviewing', False):
                continue  # The agent ended; the host is reviewing its draft before the same-session continuation.
            status = self._agent_status(live)
            if status is None or status.get("alive") or status.get("finalizing") is True:
                # The adapter has the actual backend outcome and is settling
                # saved rows. Runtime child exit is expected in this phase;
                # the ordinary idle watchdog and explicit Stop still apply.
                live.agent_gone_since = None
                continue
            if live.agent_gone_since is None:
                live.agent_gone_since = now
            if now - live.agent_gone_since >= _AGENT_GONE_GRACE_SECONDS and now - live.last_output >= _AGENT_GONE_GRACE_SECONDS:
                self._end_agentless(live, status, stopped=False)

    def _end_agentless(self, live: _LiveRun, status: dict[str, Any], *, stopped: bool) -> bool:
        """Settle a run whose agent process is gone, free its chat, and let the adapter stop following it."""
        pid = status.get("pid")
        if stopped:
            state = "cancelled"
            error = "Paused by you. Resume continues from here." if live.data.get("paused") else AGENT_GONE_STOPPED.format(pid=pid)
        elif status.get("error"):
            state, error = "failed", str(status["error"])[:500]
        else:
            state, error = "interrupted", AGENT_GONE.format(pid=pid)
        live.stop_requested = True
        with self._lock:
            self._stopping.pop(live.data["runId"], None)  # its worker may never come back, and there is nothing left to stop
        if not self._set_state(live, state, error=error):
            return False
        log.warning("run %s: its agent process %s is gone; ended the run as %s", live.data["runId"], pid, state)
        abandon = getattr(live.adapter, "abandon", None)
        if callable(abandon):
            threading.Thread(target=abandon, args=(live.data["runId"],), name="connected-agent-gone", daemon=True).start()
        self._retire(live)
        if not stopped:
            # The worker may never return (that is why the run was reaped), so the resume starts here. Its work is
            # measured to the last output, not to now: the grace period is not work.
            last_output = time.time() - (time.monotonic() - live.last_output)
            self._resume_later([dict(live.data, lastActiveAt=last_output)])
        return True

    # -- turns ----------------------------------------------------------------------------

    @staticmethod
    def _history_mode(adapter: Any, reason: str | None) -> str | None:
        # Local only may offer a file reader, never the live adapter. Arbitrary
        # refusals (including similarly worded errors) still block access.
        has_history = getattr(adapter, "has_local_history", None)
        if not (reason and callable(has_history)):
            return None
        if reason == getattr(adapter, "local_only_reason", None) and callable(getattr(adapter, "history_reader", None)):
            return "offline" if has_history() else None
        return "saved" if _NOT_INSTALLED.search(reason) and has_history() else None

    def _adapter(self, app: str, *, for_start: bool = False, history: bool = False) -> Any:
        adapter, ok, reason = self.registry.availability(app, for_start=True) if for_start else self.registry.availability(app)
        mode = self._history_mode(adapter, reason) if not ok and history and not for_start else None
        if adapter is None or not (ok or mode):
            raise ConnectedError("adapter_unavailable", reason or f"{APP_LABELS[app]} is not available.", 503)
        if mode and hasattr(adapter, "history_reader"):
            return adapter.history_reader(local_only=mode == "offline")
        return adapter

    def _host_check(self, session_id: str) -> tuple[str, str]:
        parsed = parse_session_id(session_id)
        if parsed is None:
            raise ConnectedError("invalid_session", "That is not a connected session id.")
        if parsed[1] != self.host["deviceId"]:
            raise ConnectedError("wrong_device", "This session belongs to another device.", 404)
        from .content_search import current_access
        access = current_access()  # set for a request from an account, not for Neyvia's own work
        if access is not None and self.is_private(session_id, access[1]):
            raise ConnectedError("memory_owner_required", "This chat received another account\u2019s private memory.", 403)
        return parsed[0], parsed[2]

    def chat_ids(self, session_id: str) -> set[str]:
        """Every id this chat goes by. A chat keeps answering to the id its first turn started under, to a short id and
        to the id of its report chat, so a rule about who may read it has to hold for each of them."""
        from ..harness_mod_sessions import shown_id
        device = self.host["deviceId"]
        names = chat_names(session_id, device)
        parsed = parse_session_id(session_id)
        if parsed and parsed[1] != device:  # an earlier id of this computer opens the chat too (id_here)
            names |= chat_names(make_session_id(parsed[0], device, parsed[2]), device)
        if str(session_id or "").startswith(FIRST_TURN_PREFIX):  # the tools of a first turn know only its run
            names |= {"pending:" + session_id[len(FIRST_TURN_PREFIX):]}
            names |= chat_names(self.question_session({"sessionId": session_id}), device)
        for name in tuple(names):
            for other in ((self._pending_record(name) or {}).get("sessionId"), shown_id(name)):
                if other and other not in names:
                    names |= chat_names(other, device)
        return names

    def is_private(self, session_id: str, private: Any) -> bool:
        """Whether this chat is one of ``private``: the chats that received another account's private memory."""
        return bool(private) and not private.isdisjoint(self.chat_ids(session_id))

    @staticmethod
    def _validate_send(message: Any, request_id: Any, *, has_images: bool = False) -> tuple[str, str]:
        if not isinstance(message, str) or (not message.strip() and not has_images) or len(message) > MAX_MESSAGE_CHARS:
            raise ConnectedError("invalid_message", f"Send text or attach an image. Text may contain up to {MAX_MESSAGE_CHARS:,} characters.")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 160:
            raise ConnectedError("invalid_request_id", "A stable request ID of 8 to 160 characters is required.")
        return message, request_id

    @staticmethod
    def _with_files(message: Any, options: Any) -> Any:
        """Save attached files on this PC and name them in the message (see ``attachments``)."""
        from .attachments import AttachmentError, save_files, with_files
        from ..chat_context import whole_text

        message = whole_text(message)  # an app refuses the whole message for half an emoji
        raw = options.get("files") if isinstance(options, dict) else None
        if not raw:
            return message
        try:
            paths = save_files(raw)
        except AttachmentError as exc:
            raise ConnectedError(exc.code, exc.message, 413 if "large" in exc.code or "many" in exc.code else 400) from exc
        return with_files(message if isinstance(message, str) else "", paths)

    @staticmethod
    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_turn_options(args[0], result))
    def _turn_options(raw: Any, *, sender=None) -> TurnOptions:
        raw = raw if isinstance(raw, dict) else {}
        images = raw.get("images") if isinstance(raw.get("images"), list) else []
        if len(images) > MAX_IMAGES:
            raise ConnectedError("too_many_images", f"Attach at most {MAX_IMAGES} images.", 413)
        from ..image_budget import upright_base64
        clean = []
        if sum(len(image.get("data") or "") for image in images if isinstance(image, dict)) > MAX_IMAGES_TOTAL_CHARS:
            raise ConnectedError("image_too_large", "The attached images are too large together.", 413)
        for image in images:
            if not isinstance(image, dict) or not isinstance(image.get("data"), str) or not image["data"].strip():
                raise ConnectedError("invalid_image", "Each image needs base64 data.")
            if len(image["data"]) > MAX_IMAGE_BASE64_CHARS:
                raise ConnectedError("image_too_large", "An attached image is too large.", 413)
            mime, data = upright_base64(str(image.get("mime") or "")[:100], image["data"])
            clean.append({"mime": mime, "data": data, "name": str(image.get("name") or "")[:200]})

        def text(*keys: str) -> str | None:
            for key in keys:
                if isinstance(raw.get(key), str) and raw[key].strip():
                    return raw[key].strip()[:200]
            return None

        transport = text("transport")
        if transport not in (None, "print", "terminal"):
            raise ConnectedError("invalid_option", "Choose how the app should run: print or terminal.")
        from .tool_scope import parse as parse_scope
        minutes = raw.get("persistentMinutes")
        if minutes is not None and (text("effort") != "persistent" or type(minutes) is not int or not 1 <= minutes <= 720):
            raise ConnectedError("invalid_option", "Choose Persistent and a time limit from 1 to 720 whole minutes.")
        max_turns = raw.get("maxTurns")
        if max_turns is not None and (type(max_turns) is not int or max_turns < 1):
            raise ConnectedError("invalid_option", "maxTurns must be a positive integer when supplied.")
        from .authors import current_sender
        principal = current_sender(sender)
        routing = text("routing")
        if routing not in (None, "on", "off"):
            raise ConnectedError("invalid_option", "Model routing is on or off.")
        picked = raw["modelPicked"] if isinstance(raw.get("modelPicked"), bool) else bool(text("model"))
        attempts = raw.get("attempts")
        if attempts is not None and (type(attempts) is not int or not 1 <= attempts <= 4):
            raise ConnectedError("invalid_option", "attempts must be an integer between 1 and 4.")
        policy = raw.get("recoveryPolicy")
        if policy is not None:
            if not isinstance(policy, dict) or set(policy) != {"maxAttempts"} or type(policy["maxAttempts"]) is not int or policy["maxAttempts"] != 1:
                raise ConnectedError("invalid_option", "recoveryPolicy must specify maxAttempts of 1.")
            if routing != "off" or attempts != 1:
                raise ConnectedError("invalid_option", "Recovery requires routing off and explicit attempts=1.")
        from ..danger_access import FILLED
        from .program_rights import may_say
        mode, access_from = text("permissionMode", "permission_mode"), text("accessFrom", "access_from")
        if mode == FILLED or access_from == "danger":  # sent only because Danger mode is on: nothing was chosen
            mode, access_from = None, "danger"
        access_from, chat_access = may_say(access_from if access_from in ("person", "danger") else None, text("chatAccess"))
        return TurnOptions(access_from=access_from, chat_access=chat_access, author=principal.author, sender_identity=principal.identity, sender_channel=principal.channel, sender_name=principal.name,
                           routing=routing, model_picked=picked, attempts=attempts, recovery_policy=policy,
                           model=text("model"), effort=text("effort"),
                           permission_mode=mode, images=clean, transport=transport,
                           fork_from=text("forkFrom", "fork_from"), tool_scope=parse_scope(raw.get("toolScope")),
                           parent_session_id=text("parentSessionId", "parent_session_id"), max_turns=max_turns,
                           persistent_minutes=minutes)

    def _preflight(self, adapter: Any, session_id: str | None) -> None:
        """``_preflight_once``, giving the chat's last turn time to close. A stopped (or just ended) turn is over in the
        chat, but its program needs a moment more to end; a message sent in that moment waits for it instead of being
        refused with advice to steer or stop a turn that is no longer there."""
        deadline = time.monotonic() + CLOSING_TURN_SECONDS
        while True:
            try:
                return self._preflight_once(adapter, session_id)
            except ConnectedError as exc:
                if exc.code != "session_busy" or session_id is None:
                    raise
                latest = self.latest_run(session_id)
                if not latest or latest.get("state") in ACTIVE_STATES:
                    raise
                if time.monotonic() >= deadline or self._stop.wait(0.1):
                    raise ConnectedError("session_busy", "The last turn of this chat is still closing, so your message was not "
                                         "sent. Try again in a moment.", exc.status, **exc.extra) from exc

    def _preflight_once(self, adapter: Any, session_id: str | None) -> None:
        """Refuse a turn the app says cannot start (a hook named ``preflight`` or ``check_send``), else use live_status."""
        if session_id is not None:
            with self._lock:  # a stopped turn that still prepares or starts its program is not in the app's own list yet
                if any(run.at_work and run.data.get("sessionId") == session_id
                       and time.monotonic() - run.stopped_at < STOPPED_PROGRAM_SECONDS for run in self._stopping.values()):
                    raise ConnectedError("session_busy", "The last turn of this chat is still closing.", 409)
        check = getattr(adapter, "preflight", None) or (getattr(adapter, "check_send", None) if session_id else None)
        if callable(check):
            try:
                bounded(lambda: check(session_id), 20, "preflight")
                return
            except Exception as exc:  # noqa: BLE001
                refusal = as_connected(exc, "check_failed")
                if refusal.code != "check_failed":
                    raise refusal from exc
        if session_id is None:
            return
        try:
            live = bounded(adapter.live_status, 10, "live_status") or {}
        except Exception:  # noqa: BLE001 - if the app cannot say, do not block the user
            return
        entry = live.get(session_id)
        owner = entry[1] if isinstance(entry, (tuple, list)) and len(entry) > 1 else None
        if owner in ("app", "cli"):
            where = "a terminal (CLI) on this PC" if owner == "cli" else "the app on this PC"
            raise ConnectedError(
                "session_live_elsewhere",
                f"This session is running in {where} right now. Let it finish or stop it there before continuing it here.",
                409, owner=owner)

    def _replay(self, run_id: str, fingerprint: str) -> dict[str, Any] | None:
        return self.get_run(run_id) if self.store.has_request(run_id, fingerprint) else None

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_broker_request(kwargs, result))
    def send(self, session_id: str, message: Any, request_id: Any, options: Any = None, *, memory_owner: str | None = None,
             quiet: bool = False, sender=None, plan_recovery_scope=None) -> dict[str, Any]:
        if plan_recovery_scope is None:
            message, options, sender = self._what_it_never_got(session_id, message, request_id, options, sender)
            message = self._continue_not_repeat(session_id, message, request_id, sender)
        try:
            result = self._send(session_id, message, request_id, options, memory_owner=memory_owner, quiet=quiet,
                                sender=sender, plan_recovery_scope=plan_recovery_scope)
        except ConnectedError as exc:
            raise self._busy_with_run(exc, session_id, sender) from None
        return self._own_answer(result, session_id, request_id)

    def _what_it_never_got(self, session_id: Any, message: Any, request_id: Any, options: Any, sender: Any) -> tuple[Any, Any, Any]:
        """The person's Resume or Restart after a message that never reached the agent sends that message: there is nothing
        to go on with. What another chat had written goes out as that chat's, never as the person's words."""
        from .authors import current_sender
        if not isinstance(message, str) or not message.startswith(_GO_ON_WORDS) or current_sender(sender).author != "person":
            return message, options, sender
        try:
            again = self.store.run_binding(str(request_id).strip()) if request_id else None
            kept = again or self.store.latest(str(session_id))
        except sqlite3.Error:
            return message, options, sender
        if kept and not again and kept.get("state") in TERMINAL_STATES and not (never_sent(kept) or kept.get("undelivered")):
            unseen = [row["text"] for row in kept.get("notTaken") or [] if self._kept_back(row)]
            return ("\n\n".join([message, _ALSO_WROTE, *unseen]) if unseen else message), options, sender
        if again and str(again.get("taskText") or "").startswith(message + "\n\n" + _ALSO_WROTE):
            return again["taskText"], options, sender  # the same Resume once more: answer it as it was sent
        if (not kept or kept.get("senderChannel") in KEPT_BY_ITS_WORK  # that work sends it again itself
                or not (again or kept.get("state") in TERMINAL_STATES and (never_sent(kept) or kept.get("undelivered")))):
            return message, options, sender
        words = str(kept.get("taskText") or "")
        if not again:
            for row in kept.get("correctionsBeforeStart") or []:
                words = self._with_correction(words, row.get("sent") or row["text"])
            if kept.get("taskAuthor") in (None, "person"):  # else it goes out as another chat's words
                for row in kept.get("notTaken") or []:
                    if self._kept_back(row):
                        words = self._with_correction(words, row["text"])
        images = (kept.get("startOptions") or {}).get("images")
        if images and not (options or {}).get("images"):
            options = {**(options or {}), "images": images}
        return words or message, options, self._writer_of(kept, sender) if words else sender

    @staticmethod
    def _writer_of(record: dict[str, Any], sender: Any) -> Any:
        """Who a message that goes out once more is from: the chat or program that wrote it, else who sends it now."""
        from .authors import Sender
        if record.get("taskAuthor") in (None, "person"):
            return sender
        wrote = record.get("beginAgain") or {}
        return Sender(record["taskAuthor"], wrote.get("senderIdentity") or "unknown", record.get("senderChannel") or "agents",
                      wrote.get("senderName") or "")

    def _continue_not_repeat(self, session_id: Any, message: Any, request_id: Any, sender) -> Any:
        """The resume note in place of a message this chat already had, when its last turn was cut off.

        "Try again" sends the last message the chat shows. When what failed was Neyvia's own continuation of a cut-off
        turn, that is one the agent already worked on (23 Dec: a chat's very first message, hours into its research)."""
        if not isinstance(message, str) or not message.strip() or message == RESUME_NOTE:
            return message
        try:
            from .authors import current_sender
            if current_sender(sender).author != "person":
                return message
            again = self.store.run_binding(str(request_id).strip()) if request_id else None
            if again:  # the same request once more: answer it as it was sent
                return RESUME_NOTE if again.get("taskText") == RESUME_NOTE else message
            latest = self.store.latest(str(session_id))
            if not latest or latest.get("state") not in ("failed", "interrupted"):
                return message
            cut_off = latest.get("taskText") == RESUME_NOTE or (
                latest.get("adapterStarted") is not False and (restart_interrupted(latest) or agent_exited(latest)
                    or str(latest.get("error") or "").startswith(RESUME_FAILED.split("{")[0].split(" Neyvia")[0])))
            worked_on = cut_off and any(
                str(row.get("taskText") or "").strip() == message.strip()
                and (row.get("state") == "completed" or row.get("firstAssistantDeltaMs") is not None)
                for row in self.store.session_runs(str(session_id)))
            if worked_on:
                log.info("chat %s: continuing its cut-off turn instead of repeating an earlier message", session_id)
                return RESUME_NOTE
        except Exception:  # noqa: BLE001 - the message goes out as written
            log.warning("could not check whether this message repeats an earlier one", exc_info=True)
        return message

    def _busy_with_run(self, exc: ConnectedError, session_id: Any, sender: Any = None) -> ConnectedError:
        """session_busy names the turn in progress and the two ways on (7 Dec: the Codex and Claude adapters' refusal
        carried no runId, so a caller could not steer the turn it was told to steer)."""
        if exc.code != "session_busy" or exc.extra.get("canSteer") is not None:
            return exc
        try:
            latest = (self.get_run(exc.extra["runId"]) if exc.extra.get("runId") else self.latest_run(str(session_id)))
        except Exception:  # noqa: BLE001 - the refusal stands without the hint
            latest = None
        if not latest or latest.get("state") not in ACTIVE_STATES:
            return exc
        run_id = latest["runId"]
        from .authors import current_sender
        if current_sender(sender).author == "person":  # their window shows this sentence, and has a button for each way on
            return ConnectedError("session_busy", "The agent is still working on another message in this chat, so yours was not sent. "
                                  "Wait until it is done or stop it, then send yours again.", exc.status,
                                  **{**exc.extra, "runId": run_id, "canSteer": bool(latest.get("canSteer"))})
        how = ("steer it with connected_session_steer_command {runId: %s}" % run_id if latest.get("canSteer")
               else "this turn takes no message mid-step: wait for it to end or stop it (connected_session_stop_command "
                    "{runId: %s}), or send through neyvia.message / agents.message, which queues it for the next turn" % run_id)
        return ConnectedError("session_busy", f"{exc.message.rstrip('.')}. Turn {run_id} is running: {how}.", exc.status,
                              **{**exc.extra, "runId": run_id, "canSteer": bool(latest.get("canSteer"))})

    @staticmethod
    def _own_answer(result: dict[str, Any] | None, session_id: Any, request_id: Any) -> dict[str, Any] | None:
        """The run a send started must name the request and the chat it was sent to (or say how it got elsewhere).

        7 Dec: a send to a helper's pending id ran in its real thread, then came back as internal_error ("returned run
        belongs to a different session"), so the caller could not tell that the turn had started. A mismatch is now a
        typed refusal naming both ids and the run to follow; the message was taken, so it must not be sent again."""
        if result is None:
            return result
        run_id, wanted = result.get("runId"), str(request_id).strip()
        if run_id != wanted:
            raise ConnectedError("request_mismatch", f"This message was sent as request {wanted}, but Neyvia answered with run "
                                 f"{run_id}. Follow run {run_id} before sending anything again.", 409,
                                 requestId=wanted, runId=run_id, sessionId=result.get("sessionId"))
        if session_id not in (result.get("sessionId"), result.get("retryOfSessionId"), result.get("resolvedFromSessionId")):
            raise ConnectedError("session_mismatch", f"Run {run_id} went to chat {result.get('sessionId')}, not to chat "
                                 f"{session_id} that this message named. Follow run {run_id}; do not send the message again.",
                                 409, requestId=wanted, runId=run_id, sessionId=result.get("sessionId"), requestedSessionId=session_id)
        return result

    @staticmethod
    def _goes_with(brief: str, text: str) -> bool:
        """Whether the first message of a chat that never started goes out before the person's next words: not when those
        are that message again, corrected, and not around a command, which has to stand alone."""
        from difflib import SequenceMatcher
        first, second = " ".join(brief.split()).lower(), " ".join(text.split()).lower()
        if not first or first in second or first[0] in "/!" or second[0] in "/!" or len(brief) + len(text) + 500 > MAX_MESSAGE_CHARS:
            return False
        return SequenceMatcher(None, first[:2000], second[:2000], autojunk=False).ratio() < 0.6

    def _restart_pending(self, pending: dict[str, Any], session_id: str, message: Any, request_id: Any, options: Any, *,
                         memory_owner: str | None, quiet: bool, sender) -> dict[str, Any]:
        """Start a chat that never got a conversation again: same brief, folder, options and parent chat.

        16 Nov: Try again and the composer of a chat that failed to start send its message here and start it again.
        7 Dec: a helper cut off while still queued (no Codex thread yet) was sent "continue" by its lead; that started a
        parentless chat holding only the follow-up, without the brief. Now the restart keeps the parent chat, and a
        follow-up from an agent or script is refused unless it asks to restart (options.restart), which sends the brief
        with the follow-up after it. A person's own words in the failed chat's composer go out behind that first message,
        unless they are the same message written anew."""
        from .authors import current_sender
        brief = str(pending.get("taskText") or "")
        text = message.strip() if isinstance(message, str) else ""
        restart = isinstance(options, dict) and options.get("restart") is True
        same = bool(text) and text == brief.strip()
        if not (restart or same or current_sender(sender).author == "person"):
            app = APP_LABELS.get(pending["app"], pending["app"])
            previous = (pending.get("interruption") or {}).get("previousState")
            why = ("it was still waiting for room on this PC when it stopped" if previous == "queued"
                   else str(pending.get("error") or "it stopped before it began").rstrip("."))
            raise ConnectedError(
                "chat_not_started",
                f"This chat never started: its first message never reached {app} ({why}), so there is no conversation "
                f"to continue. Restart it: send to {session_id} again with options {{\"restart\": true}}. Neyvia starts it "
                "from its first message, adds yours after it, and keeps its parent chat.", 409,
                sessionId=session_id, runId=pending.get("runId"), state=pending.get("state"),
                parentSessionId=pending.get("parentSessionId"),
                restart={"command": "connected_session_send_command", "id": session_id, "options": {"restart": True}})
        if text.startswith(_GO_ON_WORDS) and brief.strip():
            message, sender = brief, self._writer_of(pending, sender)  # the window's Resume or Restart: there is no work to go on with
        elif restart and brief.strip():
            message = brief if not text or same else f"{brief}\n\n{message}"
        elif text and pending.get("taskAuthor") in (None, "person") and self._goes_with(brief, text):
            # The agent never got the first message, and a follow-up ("also check the tests") means nothing without it.
            # What another chat wrote does not go out as the person's words.
            message = f"{brief}\n\n{message}"
            first, more = (pending.get("startOptions") or {}).get("images"), (options or {}).get("images")
            if first and isinstance(more, list) and len(first) + len(more) <= MAX_IMAGES:
                options = {**options, "images": [*first, *more]}  # each message with its own pictures
        from .program_rights import continuing, merged
        retry_options = merged(pending.get("startOptions"), options)
        retry_options.pop("restart", None)
        if pending.get("parentSessionId") and not retry_options.get("parentSessionId"):
            retry_options["parentSessionId"] = pending["parentSessionId"]
        from .projectless import here
        from ..ui_command_bus import bus_for
        moved = ((bus_for(self.root).get("sessions", {}) or {}).get(session_id) or {}).get("executionFolder")
        with continuing(pending):
            result = self.new(pending["app"], here(self.root, moved or pending["workspaceRoot"]), message, request_id, retry_options,
                              memory_owner=memory_owner, quiet=quiet or bool(pending.get("quiet")), sender=sender,
                              creation=pending.get("chatCreation"))
        self.store.note(pending["runId"], startedAgainAs=result["runId"])  # who waits for that chat follows it (started_again)
        # The chat that takes its place has its name, pin, project and folder. It may know its real id already.
        started = result.get("pendingSessionId")
        if started:
            self._keep_chat_values(session_id, started, leave=("archived",))
            # Asked only now: from here on the chat takes these along itself when it gets its id.
            self._keep_chat_values(session_id, self.settled_id(started), leave=("archived",), moved=True)
        return {**result, "retryOfSessionId": session_id}

    def _send(self, session_id: str, message: Any, request_id: Any, options: Any = None, *, memory_owner: str | None = None,
              quiet: bool = False, sender=None, plan_recovery_scope=None) -> dict[str, Any]:
        if plan_recovery_scope is not None:
            return self._dispatch_plan("send", plan_recovery_scope, session_id, message, request_id, options,
                                       memory_owner=memory_owner, quiet=quiet, sender=sender)
        pending = self._pending_record(session_id)
        options = self._not_danger_again(pending or self.last_turn(session_id, self.store.latest(session_id)), message, options)
        if pending:
            target = self._pending_target(pending)
            if target:
                try:
                    # A pending id whose chat has a real thread stands for that thread: the message continues it, with
                    # its history and parent, and the answer names both ids (7 Dec: this was internal_error).
                    result = self._send(target, message, request_id, options, memory_owner=memory_owner, quiet=quiet, sender=sender)
                    return {**result, "resolvedFromSessionId": session_id} if result.get("sessionId") != session_id else result
                except ConnectedError as exc:
                    # 16 Nov: a first turn that failed before its message went in leaves a session id with no history,
                    # and Try again answered "This Claude Code session is not available on this device" every time.
                    # Such a chat starts again from its message, as one that never got a session does.
                    if exc.code not in _NO_HISTORY_CODES or pending["state"] in ACTIVE_STATES:
                        raise
            if pending["state"] in ACTIVE_STATES:
                raise ConnectedError("chat_starting", "This chat is still starting. Stop it before trying again.", 409)
            return self._restart_pending(pending, session_id, message, request_id, options,
                                         memory_owner=memory_owner, quiet=quiet, sender=sender)
        from ..prompt_amplifier import service_for as amplifier_for
        if isinstance(options, dict) and options.get("amplificationId"):
            message = amplifier_for(self.root).consume(options, message, session_id, emit=self._publish)
        message = self._with_files(message, options)
        turn_options = self._turn_options(options, sender=sender)
        message, request_id = self._validate_send(message, request_id, has_images=bool(turn_options.images))
        app, _ = self._host_check(session_id)
        named = turn_options.permission_mode
        turn_options = self._kept_mode(app, session_id, turn_options)
        if not named:
            turn_options = self._within_parent(app, session_id, turn_options)
        from .tool_scope import apply as apply_scope
        turn_options = apply_scope(app, turn_options)  # a scoped turn runs in the provider's read-only setup, or not at all
        fingerprint = request_fingerprint("send", session_id, message, turn_options)
        replay = self._replay(request_id, fingerprint)
        if replay is not None:
            return replay
        adapter = self._adapter(app)
        if app == "neyvia":
            # Resolve only AFTER the original intent's idempotency lookup. A
            # callback names no new picker choice; it keeps this chat's last
            # unscoped selection rather than silently becoming read-only.
            from ..danger_access import given, on as danger_on, told
            from .program_rights import own_mode
            latest = self._marked(self.last_turn(session_id, self.store.latest(session_id))) or {}
            own = own_mode(latest)
            danger_again = danger_on(self.root) and (given(latest) or turn_options.access_from == "danger")
            if not latest.get("toolScope"):
                replacements = {}
                # "Try again" sends the failed turn's message with its own model: a choice only when that turn's was one.
                again = bool(turn_options.model and turn_options.model == latest.get("model")
                             and message == latest.get("taskText") and latest.get("modelPicked") is not True)
                if again:
                    turn_options = dataclasses.replace(turn_options, model_picked=False)
                # A chat opened before any agent was connected takes the one that is by now, not its last model again.
                since = getattr(adapter, "connected_since", None)
                since = since(session_id) if callable(since) and latest and (again or not turn_options.model) else None
                if since and again:
                    turn_options = dataclasses.replace(turn_options, model=None, effort=None, permission_mode=None)
                    options = {**options, "effort": None}  # it was the other model's level
                if not turn_options.permission_mode and own and not danger_again:
                    from .neyvia_options import runtime_permission_modes
                    kept = not since or own in runtime_permission_modes(since[0])
                    replacements["permission_mode"] = own if kept else "read-only"  # never more than was chosen
                if not turn_options.model and not since:
                    if latest.get("model"):
                        replacements["model"] = latest["model"]
                    if not turn_options.effort and latest.get("effort"):
                        replacements["effort"] = latest["effort"]
                if not turn_options.routing and latest.get("requestedRouting"):
                    replacements["routing"] = latest["requestedRouting"]
                if replacements:
                    turn_options = dataclasses.replace(turn_options, **replacements)
            turn_options = told(self.root, adapter.resolve_options(session_id, turn_options), own)
        summary = self.require_summary(session_id)
        if summary.capabilities.message_owner and callable(getattr(adapter, "deliver_to_owner", None)):
            if turn_options.images or turn_options.tool_scope:
                raise ConnectedError("desktop_text_only", "Send text to this Codex-owned chat. Attachments and scoped turns need the Codex app.", 409)
            from ..neyvia_runtime import enforce
            enforce(self.root, app, turn_options)
            return self._start("delivery", app, adapter, session_id, message, turn_options, summary.cwd,
                               request_id, fingerprint, False, False, quiet=quiet)
        memory_context, held = self._ready_for_turn(adapter, session_id, summary, message, turn_options, memory_owner, request_id)
        return self._start("turn", app, adapter, session_id, message, turn_options, summary.cwd,
                           request_id, fingerprint, True if held else summary.capabilities.stop,
                           bool(getattr(adapter, "supports_steering", True) and callable(getattr(adapter, "steer", None))) if held else summary.capabilities.steer,
                           memory_context=memory_context, held=held, quiet=quiet, requested_effort=(options or {}).get('effort'))

    def _ready_for_turn(self, adapter, session_id, summary, message, options, memory_owner, request_id):
        """What a turn in a chat of its own starts with: (its memory, why it has to wait for another app or None). Refuses a
        chat that cannot go on."""
        from .folder_policy import must_be_there
        must_be_there(self.root, summary.cwd)
        memory_context = self._memory_context(memory_owner, summary.cwd, message, request_id, options.author)
        if memory_context:
            if not self._memory_current(memory_context, session_id):
                from ..cue_memory import CLOSED
                raise ConnectedError('memory_context_revoked', CLOSED, 409)
        # 19 Oct: a chat busy in the Codex or Claude app refused every message ("You can't send from here right
        # now"). The message is taken now and waits in Neyvia until
        # the other app lets go of the chat, then goes in on its own; Stop drops it.
        held = None
        if not summary.capabilities.continue_session:
            if summary.live_owner not in ("app", "cli"):
                raise ConnectedError("cannot_continue", summary.capabilities.reason or "This session cannot be continued from Neyvia.", 409)
            held = summary.capabilities.reason or "This chat is busy in another app."
        from ..neyvia_runtime import enforce
        enforce(self.root, summary.app, options)
        if held is None:
            try:
                self._preflight(adapter, session_id)
            except ConnectedError as exc:
                if exc.code != "session_live_elsewhere":
                    raise
                held = exc.message
        return memory_context, held

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_broker_request(kwargs, result))
    def new(self, app: Any, cwd: Any, message: Any, request_id: Any, options: Any = None, *, memory_owner: str | None = None,
            quiet: bool = False, sender=None, creation=None, plan_recovery_scope=None) -> dict[str, Any]:
        if plan_recovery_scope is not None:
            return self._dispatch_plan("new", plan_recovery_scope, app, cwd, message, request_id, options,
                                       memory_owner=memory_owner, quiet=quiet, sender=sender, creation=creation)
        from ..native_spawn_contracts import native_chat_model, spawn_parent
        app = app or "neyvia"
        options = dict(options or {})
        if normalize_app(app) == "neyvia" and str(options.get("model") or "").strip():
            options["model"] = native_chat_model(options["model"])
        # A Neyvia chat that names no model gets the one the model list shows first (neyvia_options.start_route) when it starts.
        parent = options.get("parentSessionId") or spawn_parent()
        if parent:
            # Gateway scopes carry the native conversation id; HTTP/UI callers use canonical ids.
            if not parse_session_id(parent):
                adapter = self._adapter("neyvia")
                try:
                    adapter._row(str(parent))
                except (KeyError, FileNotFoundError):
                    raise ConnectedError("invalid_parent", "The parent chat was not found.", 404)
                parent = adapter._sid(str(parent))
            self.require_summary(parent)
            options["parentSessionId"] = parent
        from ..prompt_amplifier import service_for as amplifier_for
        if isinstance(options, dict) and options.get("amplificationId"):
            message = amplifier_for(self.root).consume(options, message, emit=self._publish)
        folder_message = str(message or "").strip()
        message = self._with_files(message, options)
        turn_options = self._turn_options(options, sender=sender)
        message, request_id = self._validate_send(message, request_id, has_images=bool(turn_options.images))
        name = normalize_app(app)
        if name not in APPS:
            raise ConnectedError("invalid_app", "Choose one of: " + ", ".join(APPS) + ".")
        from .folder_policy import resolve as resolve_folder
        folder_route = resolve_folder(self, name, folder_message, request_id, cwd=cwd,
                                      mode=options.get("folderMode"), route_id=options.get("folderRouteId"),
                                      expected_path=options.get("folderExpectedPath"))
        cwd = folder_route["path"]
        if name == "neyvia" and folder_message.startswith("/parallel"):
            from .. import neyvia_metal, neyvia_drafts
            if neyvia_metal.enabled() and neyvia_drafts.requested(folder_message):
                try:
                    plan = neyvia_drafts.prepare(folder_message)
                except ValueError as exc:
                    raise ConnectedError("invalid_option", str(exc)) from exc
                if (not folder_route.get("private") or options.get("files") or turn_options.images
                        or turn_options.parent_session_id or turn_options.fork_from or turn_options.routing == "on"
                        or turn_options.model != "neyvia-agent|local|" + neyvia_metal.MODEL
                        or turn_options.permission_mode != "read-only" or turn_options.effort != "low"
                        or not neyvia_metal.worker.wide):
                    raise ConnectedError("invalid_option", neyvia_drafts.USAGE)
                if not creation or creation.get("derived"):
                    from .titles import clean_brief, short_title
                    creation = {"title": short_title(plan.shared, cwd), "derived": True,
                                "brief": clean_brief(folder_message[len("/parallel"):].strip())}
        if not isinstance(cwd, str) or not cwd.strip() or not os.path.isdir(cwd):
            raise ConnectedError("invalid_cwd", "Choose an existing folder on this PC for the new session.")
        if turn_options.fork_from:
            if name not in ("claude-code", "codex"):
                raise ConnectedError("unsupported", "This app cannot continue chats as a branch.", 400)
            self._host_check(turn_options.fork_from)
        turn_options = self._kept_mode(name, turn_options.fork_from, turn_options)
        from .tool_scope import apply as apply_scope
        turn_options = apply_scope(name, turn_options)
        # A request without a model keeps the identity it always had, so one that is sent again after an update is not a new one.
        asked = dataclasses.replace(turn_options, model=native_chat_model()) if name == "neyvia" and not turn_options.model else turn_options
        fingerprint = request_fingerprint("new", [name, os.path.normcase(os.path.abspath(cwd))] + ([creation["title"]] if creation and not creation["derived"] else []), message, asked)
        replay = self._replay(request_id, fingerprint)
        if replay is not None:
            return replay
        # Commit a readable shell before provider startup, preflight, adaptive
        # effort/catalog reads or memory preparation. All of those can fail or
        # block on a cold PC and belong to the watched worker, not the request.
        started = self._start("turn", name, None, None, message, turn_options, os.path.abspath(cwd),
                              request_id, fingerprint, True, False, quiet=quiet, creation=creation,
                              requested_effort=options.get('effort'), new_context={"memoryOwner": memory_owner, "folderRoute": folder_route})
        return started

    def _dispatch_plan(self, kind, scope, *args, **kwargs):
        """Private server call; a descriptor is checked against the saved approved plan."""
        from ..chat_work_recovery import plan_control_fence, validate_scope_locked
        with plan_control_fence(self.root, scope.get("workId")):
            row, worker, dispatch = validate_scope_locked(self.root, scope)
            if kind == "new":
                app, cwd, message, request, options = args
                if app != "neyvia":
                    raise ConnectedError("plan_recovery_refused", "Only the approved Native worker can be dispatched.", 409)
            else:
                session, message, request, options = args
                cwd = dispatch["cwd"]
                if session != worker.get("sessionId") or not session:
                    raise ConnectedError("plan_recovery_refused", "The saved worker session changed.", 409)
            if (request != dispatch["requestId"] or message != dispatch["taskText"] or options != dispatch["options"]
                    or os.path.normcase(os.path.abspath(cwd)) != os.path.normcase(os.path.abspath(dispatch["cwd"]))):
                raise ConnectedError("plan_recovery_refused", "Dispatch differs from the saved approved intent.", 409)
            previous = self.store.run_binding(request)
            if previous and previous.get("planRecoveryScope") != scope:
                raise ConnectedError("request_id_conflict", "This request already belongs to another dispatch.", 409)
            marker = _PLAN_SCOPE.set(json.loads(json.dumps(scope)))
            try:
                # The no-scope implementation retains its original fingerprint and all ordinary gates.
                result = (self.new if kind == "new" else self.send)(*args, **kwargs)
            finally:
                _PLAN_SCOPE.reset(marker)
        # The worker needs the same fence before activation. Never await its session inside it.
        return self._await_session(result["runId"]) if kind == "new" and not result.get("sessionId") else result

    def _plan_runs_locked(self, original_run_id, scope):
        from ..chat_work_recovery import validate_scope_locked
        row, worker, dispatch = validate_scope_locked(self.root, scope, require_running=False)
        if original_run_id != dispatch["requestId"]:
            raise ConnectedError("plan_recovery_refused", "The original dispatch identity changed.", 409)
        parent = self.store.run_binding(original_run_id)
        if parent is None:
            return row, []  # durable intent, not yet admitted; the saved pause fences its admission
        self._check_plan_record(parent, scope, row, dispatch)
        links = parent.get("recoveryAttempts") or []
        if not isinstance(links, list) or len(links) > 1:
            raise ConnectedError("plan_recovery_refused", "Recovery links are ambiguous.", 409)
        records = [parent]
        if links:
            child = self.store.run_binding(links[0].get("runId"))
            if (not child or child.get("recoveryParentRunId") != original_run_id
                    or child.get("recoveryRequestId") != links[0].get("requestId")
                    or child.get("sessionId") != parent.get("sessionId")
                    or child.get("nativeAuthority") != parent.get("nativeAuthority")):
                raise ConnectedError("plan_recovery_refused", "The linked child cannot be verified.", 409)
            self._check_plan_record(child, scope, row, dispatch)
            records.append(child)
        from ..chat_work_recovery import extend_lineage_locked
        records = extend_lineage_locked(self.root, self, row, worker, records)
        return row, records

    @staticmethod
    def _check_plan_record(record, scope, row, dispatch):
        options = dispatch["options"]
        if (record.get("planRecoveryScope") != scope or record.get("app") != "neyvia"
                or record.get("taskText") != dispatch["taskText"]
                or record.get("parentSessionId") != row["mainChatId"]
                or record.get("model") != options["model"] or record.get("effort") != options["effort"]
                or record.get("permissionMode") != options["permissionMode"]
                or record.get("recoveryPolicy") != options["recoveryPolicy"]
                or os.path.normcase(os.path.abspath(record.get("workspaceRoot") or "")) != os.path.normcase(os.path.abspath(dispatch["cwd"]))):
            raise ConnectedError("plan_recovery_refused", "The stored run is outside the frozen plan dispatch.", 409)

    def resolve_plan_recovery(self, original_run_id, scope):
        from ..chat_work_recovery import plan_control_fence
        with plan_control_fence(self.root, scope.get("workId")):
            return self.resolve_plan_recovery_locked(original_run_id, scope)

    def resolve_plan_recovery_locked(self, original_run_id, scope):
        """Read only; caller must already own the plan fence."""
        row, records = self._plan_runs_locked(original_run_id, scope)
        return {"originalRunId": original_run_id, "recoveryRunId": records[-1]["runId"] if len(records) > 1 else None,
                "original": self.get_run(records[0]["runId"]) if records else None,
                "effective": self.get_run(records[-1]["runId"]) if records else None,
                "planStatus": row["status"]}

    def cancel_plan_recovery_locked(self, original_run_id, scope):
        """Persist/revoke exact targets under the plan fence; do not interrupt here."""
        row, records = self._plan_runs_locked(original_run_id, scope)
        stopped_worker = next(w for w in row['workers'] if w['id'] == scope['workerId'])
        if row.get("status") not in {"paused", "stopping", "stopped"} and not stopped_worker.get('stopRequested'):
            raise ConnectedError("plan_recovery_refused", "Save the plan or worker stop before cancelling workers.", 409)
        ids = [record["runId"] for record in records]
        for record in records:
            self.store.cancel_plan_recovery(record['planRecoveryScope'], [record['runId']])
        for run_id in ids:
            # Cancellation is visible to bound tool calls before any slow provider interrupt.
            with self._lock:
                live = self._live.get(run_id)
                if live:
                    live.stop_requested = True
                    live.data["stopSource"] = "person"
        return ids

    def stop_plan_recovery(self, original_run_id, scope):
        from ..chat_work_recovery import plan_control_fence
        from ..owner_pause_checkpoint import prepare_locked, result_record
        requests, observations = [], []
        with plan_control_fence(self.root, scope.get("workId")):
            row, records = self._plan_runs_locked(original_run_id, scope)
            ids = self.cancel_plan_recovery_locked(original_run_id, scope)
            for record in records:
                try:
                    requests.append(prepare_locked(self.root, row, record['runId']))
                except (OSError, ValueError, TypeError, KeyError):
                    pass  # Ordinary Stop/legacy/unknown targets keep immediate cancellation.
        # Only a canonical owner Pause gets this bounded opportunity. Parent
        # warm-worker cancellation is deliberately deferred until the child
        # has retained provider history AND the Native owner has finalized.
        # Concurrent monitor/repeated Pause shares the same persisted deadline.
        for request in requests:
            outcome = None
            while time.time() < request['deadline']:
                try:
                    outcome = result_record(self.root, request)
                except (OSError, ValueError, TypeError, KeyError):
                    break  # Stop/generation change wins; never renew the budget.
                if outcome is not None and outcome['nativeState'] in {'finished','cancelled','failed','interrupted'}:
                    break
                time.sleep(.05)
            observations.append({'runId':request['runId'], 'requestId':request['requestId'],
                'checkpoint':'recorded' if outcome else 'unavailable', 'result':outcome})
        results = []
        for run_id in ids:
            try:
                current = self.stop(run_id)  # bounded existing provider control, outside all plan locks
                from ..agent_host_requests import status as host_request_status
                host_requests = host_request_status(self.root, run_id)
                results.append({"runId": run_id, "state": current["state"], "hostRequests": host_requests,
                                "confirmed": current["state"] not in ACTIVE_STATES
                                             and host_requests['handlersDrained'] is True})
            except Exception as exc:
                results.append({"runId": run_id, "confirmed": False, "error": type(exc).__name__})
        return {"targets": results, "confirmed": all(item["confirmed"] for item in results),
                "pauseCheckpoints":observations}

    def _kept_mode(self, app: str, session_id: str | None, options: TurnOptions) -> TurnOptions:
        """A turn that names no permission mode keeps the chat's own: its last (unscoped) run's mode, else full access
        when Danger mode is on and the app's owner ceiling allows it. That full access is never the chat's own: the first
        turn after Danger mode was switched off has what the chat had before it (danger_access).

        2 Nov audit: follow-ups and Neyvia's own send-back turns reached Claude Code with no mode, so it resumed in its
        'default' mode and Edit/Bash calls waited 12-23 minutes on approval cards in chats that started with full access.
        Native chats settle this in NeyviaAdapter; an explicit mode and a scoped turn's read-only setup still win.
        """
        if normalize_app(app) == "neyvia":
            # Only opted-in new recovery runs pin defaults here. Keep legacy
            # request fingerprints unchanged when recovery is not requested.
            return self._adapter(app).resolve_options(session_id, options) if options.recovery_policy else options
        from ..danger_access import after, allowed, given, told
        from .program_rights import own_mode
        last = {}
        if session_id:
            try:
                last = self._own_turn(session_id) or {}
            except Exception:  # noqa: BLE001 - an unreadable history only means there is no mode to keep
                last = {}
        kept = _access_name(own_mode(last)) or None
        if options.permission_mode:
            return told(self.root, options, kept)
        mode = kept
        if (not kept or given(last) or options.access_from == "danger") and allowed(self.root, normalize_app(app)):
            mode = "full-access"
        elif given(last):
            mode = after(normalize_app(app), {**last, "sessionId": session_id})
        from .registry import HARNESS_APPS
        if normalize_app(app) in HARNESS_APPS:
            # Most of these agents can only read. The run says so before it is given its tools: a missing mode, Danger mode's
            # default, or what an earlier turn failed with, is no mode they can run in.
            from .neyvia_options import DEFAULT_PERMISSION_MODE, runtime_permission_modes
            mode = mode if mode in runtime_permission_modes(normalize_app(app)) else DEFAULT_PERMISSION_MODE
        return told(self.root, dataclasses.replace(options, permission_mode=mode, access_from=None), kept)

    def _not_danger_again(self, last: dict[str, Any] | None, message: Any, options: Any) -> Any:
        """"Try again" sends a failed turn's message with the access that turn had. Full access that only Danger mode gave it is
        no choice of the person's: once Danger mode is off, the message has the chat's own access."""
        from ..danger_access import over
        if (not isinstance(options, dict) or options.get("accessFrom") or not last or last.get("state") == "completed"
                or options.get("permissionMode") != last.get("permissionMode") or message != last.get("taskText")
                or not over(self.root, self._marked(last))):
            return options
        return {**options, "permissionMode": None, "accessFrom": "danger"}

    def _parent_of(self, app: str, session_id: str) -> str | None:
        """The chat this one works for: named when its first turn started, or known to the app that started it by itself."""
        found = self.store.parent_of(session_id)
        hook = getattr(self._adapter(app), "parent_of", None)
        return found or (hook(session_id) if callable(hook) else None)

    def _within_parent(self, app: str, session_id: str, options: TurnOptions) -> TurnOptions:
        """The person gave a chat less access: its helpers have no more than that from their next message, unless that
        message names an access itself. A helper that was allowed more than its chat from the start keeps it."""
        from .program_rights import own_mode, rank
        try:
            parent = self._parent_of(app, session_id)
            now = _access_name(own_mode(self._own_turn(parent))) if parent else None
            if not now:
                return options
            runs = [run for run in self.store.session_runs(session_id) if run.get("kind") != "compact" and not run.get("toolScope")]
            asked = next((run for run in reversed(runs) if not run.get("selfStarted")), None)
            if asked is not None:  # what it runs with was settled then: only what its chat lost since counts
                then = _access_name(own_mode(self._own_turn(parent, before=_epoch(asked.get("startedAt")) or 0)))
                if not then or rank(now) >= rank(then):
                    return options
            last = runs[-1] if runs else {}
            has = options.permission_mode or _access_name(own_mode(self._marked(last))) or last.get("effectiveMode")
            if rank(now) >= (rank(has) if has else 1):  # not known: only the least is certain to be less
                return options
            if parse_session_id(parent)[0] != app:
                from ..neyvia_workspace_tools import harness_mode
                now = harness_mode(app, ("read-only", "workspace")[rank(now)])
        except Exception:  # noqa: BLE001 - the message still goes out, with the access the chat has
            log.exception("could not compare the access of %s with its parent's", session_id)
            return options
        return dataclasses.replace(options, permission_mode=now, access_from=None, chat_access=None, danger_since=None)

    def _say_wider(self, run: _LiveRun, helpers: list[dict[str, Any]]) -> None:
        """A helper at work keeps the access it started with. Its chat says so when that is more than the chat has now."""
        session_id = run.data.get("sessionId")
        for own, end in ((True, "Stop here ends it too."), (False, "To end it now, stop it in its own chat.")):
            ids = [data["runId"] for data in helpers if bool(data.get("selfStarted")) is own]
            if not ids or not session_id:
                continue
            # Not "from your next message": one that is sent while it works goes into the turn that has the wider access.
            text = ("A helper of this chat is still working with the wider access from before. Your new choice counts for it once it "
                    f"has finished and you write to it again. {end}")
            if len(ids) > 1:
                end = end.replace("ends it", "ends them").replace("stop it in its own chat", "stop them in their own chats").replace("end it", "end them")
                text = (f"{len(ids)} helpers of this chat are still working with the wider access from before. Your new choice counts for "
                        f"them once they have finished and you write to them again. {end}")
            self._on_event(run, {"type": "item.added", "sessionId": session_id, "item": {
                "id": f"helpers-access:{run.data['runId']}:{ids[0]}", "seq": self._latest_seq.get(session_id, 0) + 1, "kind": "notice",
                "at": iso(time.time()), "data": {"text": text, "level": "warning"}}})

    def _wider_helpers(self, run: _LiveRun) -> list[dict[str, Any]]:
        """The helpers at work with more access than this turn has, when the turn before it had more too."""
        from .program_rights import own_mode, rank
        session_id, now = run.data.get("sessionId"), own_mode(run.data)
        if not session_id or not now or run.data.get("selfStarted"):
            return []
        with self._lock:
            found = [dict(live.data) for live in self._live.values() if live is not run and not live.terminal and live.data.get("sessionId")]

        def has(data: dict[str, Any]) -> int:  # "": its app's own setting, which is none of the listed ones and may write
            return 1 if not data.get("permissionMode") and data.get("effectiveMode") == "" else rank(data.get("permissionMode") or data.get("effectiveMode"))

        found = [data for data in found if has(data) > rank(now)
                 and session_id == (data.get("parentSessionId") or self.store.parent_of(data["sessionId"]))]
        if found:
            earlier = next((other for other in reversed(self.store.session_runs(session_id)) if other["runId"] != run.data["runId"]
                            and other.get("kind") != "compact" and own_mode(other)), {})
            if rank(own_mode(earlier)) <= rank(now):
                return []
        return found

    def _access_shown(self, app: str, session_id: str | None, result: dict[str, Any]) -> None:
        """Mark the access that a message without a choice really gets, so that no screen shows another one."""
        rows = [dict(row) for row in result.get("permissionModes") or [] if isinstance(row, dict)]
        if app == "neyvia" or not rows:
            result["permissionModes"] = self._with_danger_row(rows)
            return
        options, own = self._kept_mode(app, session_id, TurnOptions()), {}
        if session_id:
            options, own = self._within_parent(app, session_id, options), self._own_turn(session_id) or {}
        mode = options.permission_mode or own.get("effectiveMode")
        if not mode and own.get("effectiveMode") is None:
            mode = self._recorded_access(session_id, own) if own else None
        own_settings = app in ("codex", "claude-code")
        if not mode and own.get("effectiveMode") != "":  # "": the app said it, and it is none of the listed ones
            mode = (result.get("defaults") or {}).get("permissionMode") or next(
                (row.get("id") for row in rows if row.get("default")), None if own_settings else "read-only")
        from ..neyvia_workspace_tools import harness_mode
        names = [mode, {"default": "manual", "manual": "default"}.get(mode)]
        try:  # Danger mode and the shared permission row use Neyvia's names for the app's own
            names.append(harness_mode(app, mode) if mode else None)
        except ValueError:
            pass
        ids = [row.get("id") for row in rows]
        shown = next((name for name in names if name and name in ids), None)
        if shown is None and not own_settings:
            result["permissionModes"] = self._with_danger_row(rows)
            return
        for row in rows:
            row["default"] = row.get("id") == shown
        if shown is None:
            label = APP_LABELS.get(app, app)
            rows.append({"id": "", "label": f"As set in {label}", "default": True,
                         "description": f"No access was chosen here, so {label} follows its own settings. Choose one to be sure what it may do."})
        result["permissionModes"] = self._with_danger_row(rows)

    def _with_danger_row(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The list with the access that means "only because Danger mode is on", before the full access it stands for. A window
        that fills in full access while Danger mode is on takes the first row that names it: this one, which gives nothing
        once Danger mode is off, however long that window has not noticed."""
        from ..danger_access import ROW, lately
        at = next((index for index, row in enumerate(rows) if re.search("full|bypass|danger", str(row.get("id") or ""), re.I)), None)
        return rows if at is None or not lately(self.root) else [*rows[:at], {**ROW, "default": False}, *rows[at:]]

    def _recorded_access(self, session_id: str, own: dict[str, Any]) -> str | None:
        """What the app said about a turn from before runs kept it themselves (cua_policy.remember_chat)."""
        from ..ui_command_bus import bus_for
        saved = bus_for(self.root).get("cua:chat:" + session_id) or {}
        return saved.get("permissionMode") if own and saved.get("runId") == own.get("runId") else None

    def _known_access(self, app: str, adapter: Any, options: TurnOptions) -> TurnOptions:
        """An access level the app does not have is refused before anything starts. Left to the app it could mean "what the
        chat had": Codex went on with Full access when "Ask for approval" came under a name it did not know."""
        if not options.permission_mode:
            return options
        mode = _access_name(options.permission_mode)
        if app == "codex":
            from .codex_items import PERMISSION_ALIASES, PERMISSION_MODES
            known = mode in PERMISSION_MODES or mode in PERMISSION_ALIASES
        elif app == "claude-code":
            from .claude import _MODE_LABELS
            from .claude_stream import _PERMISSION_ALIASES
            listed = getattr(adapter, "_help_choices", None)  # a level Claude Code itself added since
            known = mode in _MODE_LABELS or mode in _PERMISSION_ALIASES or (callable(listed) and mode in listed("permission-mode"))
        else:
            from ..native_access import PERMISSION_MODES
            known = mode in PERMISSION_MODES
        if not known:
            raise ConnectedError("invalid_permission_mode", f"{APP_LABELS[app]} has no access level called {mode[:40]!r}, so nothing "
                                 "was sent. Choose the access again from the list under the message.")
        return options if mode == options.permission_mode else dataclasses.replace(options, permission_mode=mode)

    def _memory_context(self, owner, cwd, message, request_id, author="person"):
        if not owner or not cwd:
            return None
        from ..neyvia_memory_tools import chat_context
        return chat_context(self.root, owner, cwd, message, request_id, author)

    @staticmethod
    def _memory_names(session_id) -> list[str]:
        """What one chat is called where the memories it was given are written down."""
        parsed = parse_session_id(session_id)
        return [session_id] + ([parsed[2]] + {"claude-code": ["claude-code:" + parsed[2]],
                                              "neyvia": ["harness-pack:" + parsed[2]]}.get(parsed[0], []) if parsed else [])

    def _memory_holding(self, session_id, seen=()) -> dict[str, Any]:
        """What is known of the memories a chat was given (CueMemoryStore.outdated, refreshes_for). ``names``: what the
        chat is called where they are written down: itself, its runs and the chat it is a branch of. ``given``: what the
        runs from before 25 Dec say of themselves. ``recorded``: that is everything. ``near``: the chat that started it."""
        holding: dict[str, Any] = {"names": self._memory_names(session_id), "given": [], "recorded": True, "near": []}
        facts = self.store.memory_facts(session_id)
        for at, row in enumerate(facts):
            # A Codex or OpenCode chat's tools keep the name of its first turn (chat_gateway_config).
            holding["names"] += [row["run_id"], *([kind + row["run_id"] for kind in ("pending:", FIRST_TURN_PREFIX, "opencode-run:")] if not at else [])]
            if not row["recorded"]:
                holding["recorded"] = False
                wrote = [row["wrote"]] if row["wrote"].get("operation") != "forget" else []
                holding["given"] += [{"id": item["id"], "revision": item["revision"]} for item in [*row["selected"], *wrote]
                                     if isinstance(item, dict) and type(item.get("revision")) is int and item.get("id")]
        if not facts or not facts[0]["began"] or not holding["recorded"]:
            holding["recorded"] = False  # begun outside Neyvia or before it kept this record
            from ..said_memory import handed
            holding["given"] += handed(self.root, session_id)
        first = facts[0] if facts else {}
        if first.get("forkFrom") and first["forkFrom"] not in seen:
            of = self._memory_holding(first["forkFrom"], (*seen, session_id))
            if first["inherited"]:  # its own rows say what it began with; what the other chat got later is not in it
                of["names"] = []
            holding = {key: holding[key] and of[key] if key == "recorded" else holding[key] + of[key] for key in holding}
        if first.get("parent") and first["parent"] not in seen:
            holding["near"] += self._memory_holding(first["parent"], (*seen, session_id))["names"]
        return holding

    def _memory_current(self, memory_context, session_id) -> bool:
        """False when the person took back a memory this chat received. While another program writes the memory file there
        is no answer; the message is accepted, and its worker asks again before anything goes to the app."""
        from ..cue_memory import CueMemoryStore, WATCH_WAIT_SECONDS, file_busy
        try:
            holding = self._memory_holding(session_id)
            return CueMemoryStore(memory_context, wait=WATCH_WAIT_SECONDS).session_valid(
                session_id, names=holding["names"], given=holding["given"])
        except sqlite3.OperationalError as exc:
            if not file_busy(exc):
                raise
            return True

    def _await_session(self, run_id: str, timeout: float = NEW_SESSION_WAIT_SECONDS) -> dict[str, Any]:
        """Give a new session up to ``timeout`` seconds to be named, so the client can open it."""
        deadline = time.monotonic() + timeout
        while not self.events.closed:
            cursor = self.events.head()
            with self._lock:
                live = self._live.get(run_id)
                ready = live is None or live.data.get("sessionId") or live.data["state"] in TERMINAL_STATES
            remaining = deadline - time.monotonic()
            if ready or remaining <= 0:
                break
            self.events.wait(cursor, remaining)  # wakes on the next event, which is how a session gets named
        return self.get_run(run_id)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def compact(self, session_id: str, options: Any = None, instructions: Any = None) -> dict[str, Any]:
        """Compact a chat. ``options`` (transport, model...) are the ones a message would use; ``instructions`` is what follows ``/compact``.
        It changes nothing about what the chat may do: it runs with, and leaves, the chat's own mode."""
        turn_options = self._turn_options({k: v for k, v in options.items() if k not in (
            "images", "files", "forkFrom", "fork_from", "permissionMode", "permission_mode")}
                                          if isinstance(options, dict) else None)
        extra = " ".join(str(instructions).split())[:2000] if isinstance(instructions, str) else ""
        app, _ = self._host_check(session_id)
        adapter = self._adapter(app)
        summary = self.require_summary(session_id)
        if not callable(getattr(adapter, "compact", None)) and not summary.capabilities.compact:
            raise ConnectedError("not_supported", f"{APP_LABELS[app]} cannot compact this session from Neyvia.", 409)
        self._preflight(adapter, session_id)
        from .program_rights import own_mode
        turn_options = dataclasses.replace(turn_options, permission_mode=own_mode(self._own_turn(session_id)))
        run_id = f"compact-{uuid.uuid4().hex}"
        return self._start("compact", app, adapter, session_id, f"/compact {extra}".strip(), turn_options, summary.cwd, run_id,
                           hashlib.sha256(f"compact\0{session_id}\0{run_id}".encode()).hexdigest(),
                           summary.capabilities.stop, False)

    def reclaim(self, session_id: str) -> dict[str, Any]:
        """Take a chat back from the app that holds it, so it continues here."""
        app, _ = self._host_check(session_id)
        hook = getattr(self._adapter(app), "reclaim", None)
        if not callable(hook):
            raise ConnectedError("not_supported", f"Close this chat in {APP_LABELS[app]} to continue it here.", 409)
        result = hook(session_id)
        if result.get("released"):
            self._invalidate_lists()
        return result

    def goal(self, session_id: str, action: Any, text: Any = None) -> dict[str, Any]:
        app, _ = self._host_check(session_id)
        adapter = self._adapter(app)
        if action not in ("get", "set", "clear"):
            raise ConnectedError("invalid_request", "action must be get, set or clear.")
        hook = getattr(adapter, "goal", None)
        if not callable(hook):
            if action == "get":
                return {"goal": None, "supported": False}
            raise ConnectedError("not_supported", f"{APP_LABELS[app]} does not report goals for Neyvia.", 409)
        if action == "set" and (not isinstance(text, str) or not text.strip() or len(text) > 4000):
            raise ConnectedError("invalid_request", "A goal of 1 to 4,000 characters is required.")
        if action == "set":
            from ..danger_access import after, label, over
            last = self._own_turn(session_id)
            if over(self.root, last):
                raise ConnectedError("message_first", "This chat still has the full access from Danger mode, which is off now, and a goal would "
                                     f"work with it. Send a message here first: the chat then has {label(app, after(app, last))} again. The goal was not set.", 409)
        try:
            result = bounded(lambda: hook(session_id, action, text), 30, "goal")
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "goal_failed", "The app could not change the goal:") from exc
        projected = {"goal": jsonable(result) if result else None, "supported": True}
        _proofs.check_control_projection(result, projected, "goal")
        return projected

    def provider_models(self, app: str) -> list:
        adapter = self._adapter(normalize_app(app))
        get_models = getattr(adapter, "model_options", None)
        if get_models is not None:
            return bounded(get_models, 15, "model catalog")
        return self.provider_options(app).get("models") or []

    def provider_options(self, app: Any, session_id: Any = None) -> dict[str, Any]:
        name = normalize_app(app)
        if name not in APPS:
            raise ConnectedError("invalid_app", "Choose one of: " + ", ".join(APPS) + ".")
        known = str(session_id) if session_id else None  # what the app itself knows: not yet a chat that has only begun
        owner = None
        if known:
            owner, key = self._host_check(known)
            if key.startswith("pending:"):
                known = None
        adapter = self._adapter(name, history=bool(known and owner == name))
        try:
            raw = bounded(lambda: adapter.options(known), 30, "options")
            result = jsonable(raw)
            _proofs.check_control_projection(raw, result, "options")
            self._access_shown(name, str(session_id) if session_id else None, result)
            if not session_id:
                from .projectless import availability
                result["noProject"] = availability(self.root)
                hook = getattr(adapter, "can_start_new", None)
                if callable(hook):
                    allowed, reason = hook()
                    if not allowed:
                        result["noProject"] = {"available": False, "reason": reason or "This app cannot start a new chat here. Choose another app before sending."}
            return result
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "options_failed", "The app could not list its options:") from exc

    def release_for_update(self, app: str) -> bool:
        """Let an app's CLI be updated: a running adapter that holds it open lets go if it is idle.

        True when nothing of this app is held open by Neyvia any more (or never was).
        """
        adapter = self.registry.loaded(app)
        release = getattr(adapter, "release_for_update", None)
        if adapter is None or not callable(release):
            return True
        try:
            return bool(release())
        except Exception:  # noqa: BLE001 - a failed release only postpones the update
            return False

    def app_auth(self, app: Any, *, sign_in: bool = False) -> dict[str, Any]:
        """How an app is signed in on this PC, or start the app's own sign-in (``sign_in``)."""
        name = normalize_app(app)
        if name not in APPS:
            raise ConnectedError("invalid_app", "Choose one of: " + ", ".join(APPS) + ".")
        adapter = self._adapter(name)
        method = getattr(adapter, "sign_in" if sign_in else "auth", None)
        if not callable(method):
            raise ConnectedError("unsupported", "Neyvia can't start a sign-in for this app.", 400)
        try:
            return jsonable(bounded(lambda: method() if sign_in else method(force=True), 30, "auth"))
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "auth_failed", "The app could not report its sign-in:") from exc

    def app_sign_in_code(self, app: Any, code: Any) -> dict[str, Any]:
        """Finish an app's own sign-in with the code its sign-in page showed (Claude Code)."""
        name = normalize_app(app)
        if name not in APPS:
            raise ConnectedError("invalid_app", "Choose one of: " + ", ".join(APPS) + ".")
        method = getattr(self._adapter(name), "finish_sign_in", None)
        if not callable(method):
            raise ConnectedError("unsupported", "This app's sign-in doesn't take a code.", 400)
        try:
            return jsonable(bounded(lambda: method(code), 60, "auth"))
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "sign_in_failed", "The sign-in could not finish:") from exc

    def read(self, session_id: str, *, cursor: Any = None, before_seq: Any = None, limit: Any = PAGE_LIMIT, recent: bool = False,
             cards: bool = False, opened: bool = False) -> dict[str, Any]:
        """One page of a chat. ``cards``: with the cards Neyvia kept in it (briefs, first looks), as a window shows it. They
        look like an answer of the agent, so every other reader, which looks for what the agent said, gets none.
        ``opened``: somebody has the chat open, so Neyvia keeps a copy of its history from now on (connected_recall)."""
        if parse_session_id(session_id) is None and re.fullmatch(r"conversation_[0-9a-f]{32}", str(session_id or "")):
            # A Neyvia chat named by its short conversation id (computer-use notices and agent views keep that form)
            # opens as that chat; 19 Nov it showed "That is not a connected session id."
            full = make_session_id("neyvia", self.host["deviceId"], session_id)
            return {**self.read(full, cursor=cursor, before_seq=before_seq, limit=limit, recent=recent, cards=cards, opened=opened),
                    "redirectSessionId": full}
        app, _ = self._host_check(session_id)
        pending = self._pending_record(session_id)
        if pending:
            if self._pending_target(pending):
                try:
                    return {**self.read(pending["sessionId"], cursor=cursor, before_seq=before_seq, limit=limit, recent=recent, cards=cards, opened=opened),
                            "redirectSessionId": pending["sessionId"]}
                except ConnectedError as exc:
                    # A first turn that failed before its message went in has a session id but no history: show the
                    # sent message and the failure, as for a chat that never got a session (16 Nov: the page said the
                    # session was unavailable and its retry read the same missing history). A first turn still
                    # starting has none either: Claude Code asking whether to trust the folder writes no transcript,
                    # and its page shows the sent message with the question (17 Nov: the page was refused instead).
                    if exc.code not in _NO_HISTORY_CODES:
                        raise
            page = {"session": self._pending_summary(pending).public(), "run": self._public_run(pending),
                    "items": [{"id": "pending-" + pending["runId"], "seq": 1, "kind": "user", "at": pending["startedAt"],
                               "data": {"text": pending.get("taskText", "")}}],
                    "has_earlier": False, "context": None}
            if not cards:
                return page
            from ..intent_brief import decorate_page
            return decorate_page(self.root, session_id, page)
        adapter = self._adapter(app, history=True)
        try:
            count = max(1, min(int(limit or PAGE_LIMIT), PAGE_LIMIT))
            before = int(before_seq) if before_seq not in (None, "") else None
        except (TypeError, ValueError) as exc:
            raise ConnectedError("invalid_request", "limit and beforeSeq must be numbers.") from exc
        try:
            page = self._shared_read(adapter, session_id, str(cursor) if cursor not in (None, "") else None, before, count, recent=recent)
        except (FileNotFoundError, KeyError) as exc:
            raise ConnectedError("session_not_found", "That session was not found on this PC.", 404) from exc
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "read_failed", "The app could not read this session:") from exc
        data = jsonable(dataclasses.asdict(page) if dataclasses.is_dataclass(page) and not isinstance(page, type) else page)
        fresh = getattr(page, "session", None)
        if fresh is not None and getattr(fresh, 'cwd', None) and page.items:
            from ..connected_recall import note_opened, schedule_capture
            if fresh.status in {'idle', 'failed', 'interrupted'}:
                schedule_capture(self.root, adapter, session_id, fresh.cwd, stamp=fresh.updated_at or None, opened=opened,
                                 opened_before=lambda: self.opened_here(session_id))
            elif opened:
                note_opened(self.root, session_id, fresh.cwd)
        if isinstance(fresh, SessionSummary):
            self._remember(fresh)
            data["session"] = jsonable(self._decorate(fresh).public())
        if cards:
            from ..intent_brief import decorate_page
            data = decorate_page(self.root, session_id, data, before, incremental=cursor not in (None, ""), limit=count)
        from ..orchestration_planner import with_placed_plans
        try:
            data = with_placed_plans(self.root, session_id, data, before, incremental=cursor not in (None, ""))
        except Exception:  # noqa: BLE001 - the chat still reads without the card
            log.warning("plan cards unavailable for %s", session_id, exc_info=True)
        for item in [*(data.get("items") or []), *(data.get("updated_items") or [])]:
            self._tidy_item(session_id, item, TOOL_OUTPUT_PAGE_CHARS)
        # The agent's checklist: what the adapter folded over the whole session, else this page's own.
        # An older page or a "what changed" page that found none says nothing, so the client keeps its own.
        if data.get("plan_pending"):
            data.pop("plan", None)
        elif data.get("plan") is None:
            data["plan"] = latest_plan(data.get("items") or [])
        if before is not None or (data.get("plan") is None and cursor not in (None, "")):
            data.pop("plan", None)
        with self._lock:
            seqs = [item.get("seq") for item in data.get("items") or [] if isinstance(item.get("seq"), int)]
            if seqs:
                self._remember_seq(session_id, max(seqs))
        from ..second_look.store import Store as SecondLookStore
        hidden = set()
        with self._lock:
            for live in self._live.values():
                if live.data.get('sessionId') == session_id and getattr(live, 'second_look_review', None):
                    hidden.update(live.second_look_review.hidden)
        try:
            data['items'] = SecondLookStore(self.root).decorate(session_id, data.get('items') or [], hidden)
            if data.get('updated_items'):
                data['updated_items'] = SecondLookStore(self.root).decorate(session_id, data['updated_items'], hidden)
        except Exception:
            log.warning('Second look display details unavailable for %s', session_id)
        if cards and cursor in (None, ""):
            data["items"] = self._with_undelivered(session_id, data.get("items") or [], before,
                                                   earlier=bool(data.get("has_earlier") or data.get("hasEarlier")))
        data["run"] = self.latest_run(session_id)
        # Older records predate the error flag. Attribute only the final
        # assistant item from this run's own time window on the current page.
        current = data.get("run") or {}
        if (not before and not cursor and current.get("effort") == "persistent"
                and current.get("state") == "completed" and not current.get("reportedError")):
            reply = next((item for item in reversed(data.get("items") or [])
                          if item.get("kind") == "assistant" and not (item.get("data") or {}).get("intentReport")), {})
            began, ended, at = (_epoch(stamp) for stamp in
                                (current.get("startedAt"), current.get("updatedAt"), reply.get("at")))
            if (began and ended and at and began <= at <= ended
                    and reports_error(str((reply.get("data") or {}).get("text") or ""))):
                current["reportedError"] = True
        from .answers import answer_receipts
        try:
            data["answeredRequests"] = answer_receipts(self.root, session_id)
        except (OSError, ValueError):
            log.warning("Confirmed answers could not be read for %s", session_id)

        # A chat's stored operator question shows as its card with no live run (after a reload or a
        # service restart); an adapter that keeps questions durably reports it (``pending_request``).
        if before is None and not (data["run"] and data["run"].get("pendingRequest")):
            hook = getattr(adapter, "pending_request", None)
            if callable(hook):
                try:
                    request = self._shared_pending_request(adapter, session_id, hook)
                except Exception:  # noqa: BLE001 - the page still reads without its card
                    log.warning("pending question unavailable for %s", session_id, exc_info=True)
                    request = None
                if isinstance(request, dict) and request.get("requestId"):
                    from .attention import request_attention
                    evidence = {"questionId": request["requestId"], "createdAt": request.get("createdAt")}
                    # A saved Neyvia question can outlive its asking turn. A later user message still wins.
                    if app == "neyvia" and request.get("kind") == "question" and request.get("acrossTurns") is True:
                        evidence["acrossTurns"] = True
                    if request_attention(evidence, data["run"], (data.get("session") or {}).get("last_user_at"),
                                         session_status=(data.get("session") or {}).get("status"))["relevant"]:
                        data["pendingRequest"] = shown_request(jsonable(request))
        if before is None:
            # A durable question is visible during its live asking run too.
            question = None if data.get("pendingRequest") or (data.get("run") or {}).get("pendingRequest") else self.stored_questions().get(session_id)
            if question is not None:
                from .attention import request_attention
                relevant = request_attention(question, data["run"], (data.get("session") or {}).get("last_user_at"))
                if not relevant["relevant"]:
                    from ..agent_questions import supersede_question
                    supersede_question(self.root, question["questionId"], relevant["reason"])
                    question = None
            if question is not None:
                from .neyvia import pending_request_for
                data["pendingRequest"] = jsonable(pending_request_for(question))
        if app == "claude-code":
            from ..claude_code_activity import settle_subagents
            data["items"] = settle_subagents(data.get("items") or [], data["run"] or data.get("session") or {})
        from .transparency import settle_tool_activity
        data["items"] = settle_tool_activity(data.get("items") or [], data.get("session") or {}, data["run"])
        from .authors import decorate as decorate_authors
        data["items"] = decorate_authors(self.root, session_id, data.get("items") or [],
                                         runs=lambda ids: self.store.quiet_run_ids(session_id, ids))
        if data.get("updated_items"):
            data["updated_items"] = decorate_authors(self.root, session_id,
                settle_tool_activity(data["updated_items"], data.get("session") or {}, data["run"]))
        from ..trajectory_judge import service_for as judge_for
        try:
            data["judge"] = judge_for(self.root, self).ledger(session_id=session_id)
        except Exception:
            log.info("Judge ledger unavailable; chat remains readable", exc_info=True)
        _proofs.check_broker_page(session_id, data, data["run"])
        return data

    def _shared_pending_request(self, adapter: Any, session_id: str, hook: Callable[[str], Any]) -> Any:
        """Share only an in-progress question read. Each page still checks relevance and makes its own copy."""
        key = (id(adapter), session_id)
        with self._lock:
            flight = self._pending_reads.get(key)
            leader = flight is None
            if leader:
                flight = self._pending_reads[key] = {"done": threading.Event(), "value": None, "error": None}
        if not leader:
            if not flight["done"].wait(10):
                raise ConnectedError("adapter_timeout", "The app did not answer (pending_request) in time.", 504)
            if flight["error"] is not None:
                raise flight["error"]
            return flight["value"]
        try:
            flight["value"] = bounded(lambda: hook(session_id), 10, "pending_request", guard=f"pending:{session_id}")
            return flight["value"]
        except BaseException as exc:
            flight["error"] = exc
            raise
        finally:
            with self._lock:
                self._pending_reads.pop(key, None)
                flight["done"].set()

    @reads_again
    def _shared_read(self, adapter: Any, session_id: str, cursor: str | None, before: int | None, count: int, recent: bool = False) -> Any:
        """One adapter read per identical request in flight; callers that arrive meanwhile get the same page."""
        key = (session_id, cursor, before, count, recent, id(adapter))
        with self._lock:
            flight = self._read_flights.get(key)
            leader = flight is None
            if leader:
                flight = self._read_flights[key] = {"done": threading.Event(), "page": None, "error": None}
        if not leader:
            if not flight["done"].wait(30):
                raise ConnectedError("adapter_timeout", "The app did not answer (read) in time.", 504)
            if flight["error"] is not None:
                raise flight["error"]
            return flight["page"]
        try:
            # A different read of the same chat (the composer's one-row read, a follow with a cursor) waits for the
            # one in flight instead of being refused as busy: reads of a chat run one at a time, none piles up.
            guard = f"read:{session_id}:{before}"
            deadline = time.monotonic() + 25
            while True:
                with self._lock:
                    others = [other["done"] for other_key, other in self._read_flights.items()
                              if other is not flight and other.get("guard") == guard and other.get("started")]
                    if not others:
                        flight.update(guard=guard, started=True)
                        break
                if not others[0].wait(max(0.0, deadline - time.monotonic())) and time.monotonic() >= deadline:
                    break  # the earlier read is stuck: bounded() answers busy as before
            reader = getattr(adapter, "read_recent", adapter.read) if recent and cursor is None and before is None else adapter.read
            flight["page"] = bounded(lambda: reader(session_id, cursor=cursor, before_seq=before, limit=count), 30, "read",
                                     guard=guard)
            return flight["page"]
        except BaseException as exc:
            flight["error"] = exc
            raise
        finally:
            flight["done"].set()
            with self._lock:
                self._read_flights.pop(key, None)

    def turn_activity(self, session_id: str, turn_id: Any, start: Any = 0) -> dict[str, Any]:
        """The rows a long turn folded into its "more activity" notice, for a person who opens it."""
        app, _ = self._host_check(session_id)
        adapter = self._adapter(app)
        hook = getattr(adapter, "turn_activity", None)
        if not callable(hook):
            raise ConnectedError("not_supported", f"{APP_LABELS[app]} does not keep folded activity for Neyvia.", 409)
        if not isinstance(turn_id, str) or not turn_id or len(turn_id) > 300:
            raise ConnectedError("invalid_request", "turnId is required.")
        try:
            first = max(0, int(start or 0))
        except (TypeError, ValueError) as exc:
            raise ConnectedError("invalid_request", "from must be a number.") from exc
        try:
            rows = bounded(lambda: hook(session_id, turn_id, first), 30, "turn_activity", guard=f"activity:{session_id}:{turn_id}")
        except (FileNotFoundError, KeyError) as exc:
            raise ConnectedError("item_not_found", "That turn was not found in this session.", 404) from exc
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "read_failed", "The app could not read that activity:") from exc
        items = [jsonable(dataclasses.asdict(row) if dataclasses.is_dataclass(row) else row) for row in rows]
        for item in items:
            self._tidy_item(session_id, item, TOOL_OUTPUT_PAGE_CHARS)
        return {"turnId": turn_id, "items": items}

    def tool_output(self, session_id: str, item_id: Any) -> dict[str, Any]:
        """The full output of one tool item; pages carry at most 8 KB of it."""
        app, _ = self._host_check(session_id)
        adapter = self._adapter(app, history=True)
        hook = getattr(adapter, "tool_output", None)
        if not callable(hook):
            raise ConnectedError("not_supported", f"{APP_LABELS[app]} does not keep full tool output for Neyvia.", 409)
        if not isinstance(item_id, str) or not item_id or len(item_id) > 500:
            raise ConnectedError("invalid_request", "itemId is required.")
        try:
            output = bounded(lambda: hook(session_id, item_id), 30, "tool_output", guard=f"output:{session_id}:{item_id}")
        except (FileNotFoundError, KeyError) as exc:
            raise ConnectedError("session_not_found", "That session was not found on this PC.", 404) from exc
        except Exception as exc:  # noqa: BLE001
            raise as_connected(exc, "tool_output_failed", "The app could not read that output:") from exc
        if output is None:
            raise ConnectedError("item_not_found", "That tool call was not found in this session.", 404)
        text = str(output)
        result = {"itemId": item_id, "output": text[:FULL_TOOL_OUTPUT_CHARS], "truncated": len(text) > FULL_TOOL_OUTPUT_CHARS}
        _proofs.check_full_output(item_id, output, result)
        return result

    def _remember_seq(self, session_id: str, seq: int) -> None:
        if seq > self._latest_seq.get(session_id, -1):
            self._latest_seq[session_id] = seq
            while len(self._latest_seq) > 2000:
                self._latest_seq.pop(next(iter(self._latest_seq)))

    @staticmethod
    def _tidy_item(session_id: str, item: dict[str, Any], output_cap: int) -> None:
        """Bound tool output and turn attachment references into safe, served URLs."""
        data = item.get("data") if isinstance(item.get("data"), dict) else None
        if data is None:
            return
        original = {**item, "data": {**data, "attachments": [dict(value) if isinstance(value, dict) else value for value in data.get("attachments") or []]}}
        if item.get('kind') == 'user':
            from ..memory_recall import visible_chat_text
            data.pop("turnReading", None)  # Only the local message receipt can supply a host reading.
            data['text'] = visible_chat_text(data.get('text'))
        if item.get("kind") in ("approval", "question"):
            data.update(shown_request(data))
        elif item.get("kind") == "tool" and data.get("category") not in ("edit", "read"):
            data.update({key: shown_detail(data[key]) for key in ("title", "command", "input", "args") if isinstance(data.get(key), str)})
        elif item.get("kind") in ("tool", "notice"):
            data.update({key: shown_notice(data[key]) for key in ("title", "text") if isinstance(data.get(key), str)})
        output = data.get("output")
        if isinstance(output, str) and len(output) > output_cap:
            data["output"], data["outputTruncated"] = output[:output_cap], True
        for attachment in data.get("attachments") or []:
            if not isinstance(attachment, dict):
                continue
            url = str(attachment.get("url") or "")
            if not url.startswith(("/api/connected/media", "/api/connected-chat-media")):
                ident = attachment.get("id")
                attachment["url"] = (f"/api/connected/media?session={quote(session_id, safe='')}&media={quote(str(ident), safe='')}"
                                     if ident else None)
            label = attachment.get("label")
            if isinstance(label, str) and ("/" in label or "\\" in label):
                attachment["label"] = Path(label.replace("\\", "/")).name
        _proofs.check_tidy_item(session_id, original, item, output_cap)

    def media_file(self, session_id: str, media_id: str):
        self._host_check(session_id)
        from ..connected_run_view import granted_media_file
        try:
            return granted_media_file(self, self.root, session_id, media_id, rebuild=True)
        except OSError as exc:
            raise ConnectedError("media_not_found", "That attachment is not available.", 404) from exc

    def media(self, session_id: str, media_id: str) -> tuple[bytes, str, str]:
        app, _ = self._host_check(session_id)
        adapter = self._adapter(app, history=True)
        hook = getattr(adapter, "media", None) or getattr(adapter, "read_media", None)
        missing = ConnectedError("media_not_found", "That attachment is not available.", 404)
        # Images the chat's run view showed (files the chat or its sub-agents named, and their thumbnails).
        from ..connected_run_view import granted_media
        try:
            shown = granted_media(self, self.root, session_id, media_id)
        except (FileNotFoundError, OSError) as exc:
            raise missing from exc
        if shown:
            return shown
        def after_restart() -> tuple[bytes, str, str] | None:
            try:  # a run-view image asked for before this service read the chat's run view
                return granted_media(self, self.root, session_id, media_id, rebuild=True)
            except (FileNotFoundError, OSError):
                return None
        try:
            if callable(hook):
                found = bounded(lambda: hook(session_id, media_id), 60, "media")
            else:
                from ..connected_chat_media import read_media
                found = read_media(session_id, media_id)
        except (FileNotFoundError, ValueError, KeyError, OSError) as exc:
            found = after_restart()
            if not found:
                raise missing from exc
        except Exception as exc:  # noqa: BLE001
            found = after_restart()
            if not found:
                refusal = as_connected(exc, "media_not_found", "", 404)
                raise (refusal if refusal.status != 502 else missing) from exc
        if not found:
            found = after_restart()
        if not found:
            raise missing
        _proofs.check_media_result(found)
        return found

    def _start(self, kind: str, app: str, adapter: Any, session_id: str | None, message: str, options: TurnOptions,
               cwd: str | None, run_id: str, fingerprint: str, can_stop: Any, can_steer: Any, *, memory_context=None,
               held: str | None = None, quiet: bool = False, creation=None,
               recovery_parent: str | None = None, recovery_request_id: str | None = None,
               recovery_snapshot: dict[str, Any] | None = None,
               recovery_question_scope: tuple[list[Path], set[str]] | None = None, requested_effort=None, new_context=None) -> dict[str, Any]:
        from ..danger_access import marks
        from ..native_spawn_contracts import parent_turn_id
        if options.persistent_minutes and (kind != "turn" or app not in {"codex", "neyvia"}):
            raise ConnectedError("invalid_option", "Persistent time limits are available on Codex turns.")
        options = self._known_access(app, adapter, options)
        if app == "neyvia" and not cwd:
            # The native backend already executes folderless chats in this
            # state root. Record that effective default before issuing a binding.
            cwd = str(self.root.resolve())
        effort_policy = {}
        if new_context is None:
            from ..permission_scopes import require_supported_runtime
            require_supported_runtime(self.root, cwd or self.root, session_id or "", app, options.model)
            from ..model_routing import prepare_broker_effort
            options, effort_policy = prepare_broker_effort(self, kind, adapter, options, message, session_id, requested_effort)
        from .program_rights import check as check_rights
        check_rights(self, session_id, options, cwd, message)
        from .. import situation_lessons
        if kind == "turn" and recovery_parent is None:
            if options.author == "person":
                situation_lessons.person_said(self.root, cwd, message)
            unheard = situation_lessons.before_brief(self.root, app, message, run_id, author=options.author, silent=self._silent_run)
            if unheard:  # not `held`: that name is the chat another app is using
                raise ConnectedError("brief_held", unheard, 409)
        key = session_id or f"new:{run_id}"
        self.recover(session_key=key)
        now = time.time()
        started = process_started_at(os.getpid())
        run = _LiveRun({"runId": run_id, "sessionId": session_id, "app": app, "state": "queued", "startedAt": iso(now),
                        "updatedAt": iso(now), "pendingRequest": None, "error": None,
                        "canStop": True if can_stop is None else bool(can_stop), "canSteer": bool(can_steer),
                        "_ownerStartedAt": started, "adapterStarted": False, "model": options.model, "effort": options.effort,
                        "permissionMode": options.permission_mode, **marks(options), "promptCharacters": len(message),
                        "taskText": message, "taskAuthor": options.author, "workspaceRoot": cwd, "chatCreation": creation,
                        "kind": kind, "senderChannel": options.sender_channel,
                         "requestedRouting": options.routing, "modelPicked": options.model_picked,
                        "startRecorded": True,  # from 25 Dec: adapterStarted is written before the message goes out (_record_start)
                        "memoryGivenRecorded": True,  # from 25 Dec: every memory this turn gets is written down (_memory_holding)
                        "parentSessionId": options.parent_session_id,
                        "parentTurnId": parent_turn_id(self, options.parent_session_id)}, adapter, kind)
        run.data["resourcePriority"] = self._resume_priority.get(run_id) or (
            "interactive" if not quiet and options.author == "person" and not options.parent_session_id else "background")
        run.data["approvalAvailable"] = bool(run.data["resourcePriority"] == "interactive")
        warning = situation_lessons.approval_warning(self.root, message, options.permission_mode or "", run_id,
                                                     persistent=bool(options.persistent_minutes)) if kind == "turn" else None
        if warning:
            run.data["note"] = ("This chat stops at its first approval. Last time one approval waited unanswered for hours: "
                                "answer what it asks before you leave.")
            run.lesson_lines = [situation_lessons.line(warning)]
        run.data["startOptions"] = {"model": options.model, "effort": options.effort, "permissionMode": options.permission_mode, **marks(options),
                                    "images": options.images, "transport": options.transport, "forkFrom": options.fork_from,
                                    "toolScope": options.tool_scope, "routing": options.routing, "attempts": options.attempts}
        # With startOptions, all this turn needs to begin again if Neyvia stops before its agent has it (begin_waiting).
        run.data["beginAgain"] = {"senderIdentity": options.sender_identity, "senderName": options.sender_name,
                                  "maxTurns": options.max_turns, "effort": requested_effort,
                                  "memoryOwner": new_context.get("memoryOwner") if new_context else getattr(memory_context, "owner", None)}
        if options.persistent_minutes:
            run.data["persistentMinutes"] = run.data["startOptions"]["persistentMinutes"] = options.persistent_minutes
        if session_id is None:
            run.data["pendingSessionId"] = make_session_id(app, self.host["deviceId"], "pending:" + run_id)
        run.after_danger = ""
        earlier = self._own_turn(session_id) if session_id and kind == "turn" and not options.tool_scope else None
        if earlier and earlier.get("accessFrom") == "danger":
            from ..danger_access import after, label
            if options.access_from == "danger":  # Codex has the chat's access from that turn: what it had before is known from there alone
                run.data["accessBefore"] = earlier.get("accessBefore") or ""
            elif options.permission_mode == after(app, {**earlier, "sessionId": session_id}):
                run.after_danger = (f"Danger mode is off, so this chat has {label(app, options.permission_mode)} again."
                                    + (" It had full access before. Neyvia did not keep whether you chose that for this chat or Danger mode gave it."
                                       if earlier.get("unmarked") else "")
                                    + " If you want full access here, choose it under the message.")
        run.effort_policy = effort_policy
        run.start_context = new_context
        if new_context and new_context.get("folderRoute"):
            run.data["folderRoute"] = new_context["folderRoute"]
        run.requested_effort = requested_effort
        plan_scope = _PLAN_SCOPE.get()
        if plan_scope is not None:
            from ..chat_work_recovery import validate_scope_locked
            row, worker, dispatch = validate_scope_locked(self.root, plan_scope)
            from ..chat_work_recovery import pin_successor_authority
            pin_successor_authority(self, plan_scope, run.data)
            run.data["planRecoveryScope"] = json.loads(json.dumps(plan_scope))
            self._check_plan_record({**run.data, "recoveryPolicy": options.recovery_policy}, plan_scope, row, dispatch)
        if options.recovery_policy:
            run.data["recoveryPolicy"] = dict(options.recovery_policy)
            run.data["recoveryOptions"] = dataclasses.asdict(options)
            # Absence means an older run whose original memory scope is unknown.
            run.data["recoveryMemoryOwner"] = getattr(memory_context, "owner", None) if memory_context else None
        if recovery_parent:
            run.data.update(recoveryParentRunId=recovery_parent, recoveryRequestId=recovery_request_id)
            # claim() compares this entire snapshot under its write transaction
            # before inserting the child. Never obtain authority from the request.
            import copy
            run.data["nativeAuthority"] = copy.deepcopy(recovery_snapshot["nativeAuthority"])
        if options.tool_scope:
            from .tool_scope import record as scope_record
            run.data["toolScope"] = scope_record(app, options.tool_scope)
        if quiet:
            run.data["quiet"] = True  # started by a script or agent: chatter stays quiet; concrete results, failures and questions reach attention
        survives = getattr(adapter, "survives_restart", None)
        if kind == "turn" and callable(survives) and survives():
            run.data["detachedHost"] = True  # its turn and commands outlive a service restart; the next service follows it
        from ..model_usage import CodexUsage, ZERO
        run.usage_tracker = CodexUsage(ZERO if session_id is None else None)
        run.memory_context = memory_context
        if kind == "delivery":
            run.data["delivery"] = {"status": "admitted", "via": "codex-desktop"}
        run.held_by = held
        run.steer_after = bool(can_steer)
        if kind == "turn":
            run.pre_start = []  # corrections steered in before the turn reaches its app; the worker folds them in once
        if held:
            run.data["canSteer"] = False  # nothing is running yet to take a message; restored when the turn starts
            run.data["waiting"] = {"reason": "elsewhere", "message": self._held_words(app, held), "since": iso(now)}
        # The queued row and live registration are the admission/enqueue
        # linearization point. Release question locks before starting a worker.
        with ExitStack() as stack:
            if recovery_question_scope is not None:
                from ..agent_questions import admission_fence
                roots, aliases = recovery_question_scope
                try:
                    questions = stack.enter_context(admission_fence(roots))
                except (OSError, ValueError, RuntimeError) as exc:
                    raise ConnectedError("recovery_refused", "Pending input could not be fenced and verified.", 409) from exc
                if any(q.get("sessionId") in aliases or q.get("conversationId") in aliases for q in questions):
                    raise ConnectedError("recovery_refused", "This session has pending input.", 409)
            claimed = self.store.claim(
                run.data, fingerprint, started,
                is_free=lambda other: self._run_is_over(other),
                register=lambda: self._live.__setitem__(run_id, run),
                unregister=lambda: self._live.pop(run_id, None), recovery_parent=recovery_parent, recovery_snapshot=recovery_snapshot)
        if not claimed:
            return self.get_run(run_id)
        with self._lock:
            self._publish_run_state(run)
        if run.data.get("pendingSessionId"):
            self._publish({"type": "session.updated", "session": self._pending_summary(run.data).public()})
        run.admission_setup = lambda: self._prepare_admitted(run, message, options, cwd)
        if kind == "delivery":
            self._deliver_worker(run, message, options)
            return self.get_run(run_id)
        if kind == "turn":  # compacting a waiting chat is no message: its question stays open
            self._retire_question(session_id)
        thread = threading.Thread(target=self._worker, args=(run, message, options, cwd), daemon=True,
                                  name=f"connected-session-run-{run_id}")
        try:
            thread.start()
        except RuntimeError:
            self._set_state(run, "interrupted", error="Neyvia could not start this turn. It was not sent.")
            self._retire(run)
        self._invalidate_lists()
        self._ensure_thread()
        return self.get_run(run_id)

    def _prepare_admitted(self, run, message, options, cwd):
        context = getattr(run, "start_context", None)
        if context is not None:
            app = run.data["app"]
            adapter = run.adapter = self._adapter(app, for_start=True)
            from ..danger_access import marks, told
            if app == "neyvia" and not options.recovery_policy:
                options = told(self.root, adapter.resolve_options(None, options), None)
            from ..neyvia_runtime import enforce
            enforce(self.root, app, options)
            hook = getattr(adapter, "can_start_new", None)
            if callable(hook):
                allowed, reason = hook()
                if not allowed:
                    raise ConnectedError("cannot_start", reason or f"{APP_LABELS[app]} cannot start a chat on this PC.", 409)
            self._preflight(adapter, None)
            from ..permission_scopes import require_supported_runtime
            require_supported_runtime(self.root, cwd or self.root, "", app, options.model)
            from ..model_routing import prepare_broker_effort
            options, run.effort_policy = prepare_broker_effort(self, run.kind, adapter, options, message, None, run.requested_effort)
            run.memory_context = self._memory_context(context.get("memoryOwner"), cwd, message, run.data["runId"], options.author)
            run.data.update(model=options.model, effort=options.effort, permissionMode=options.permission_mode, **marks(options),
                            canSteer=bool(getattr(adapter, "supports_steering", True) and callable(getattr(adapter, "steer", None))))
            run.steer_after = run.data["canSteer"]
            run.data["startOptions"].update(model=options.model, effort=options.effort, permissionMode=options.permission_mode, **marks(options))
            if options.recovery_policy:
                run.data["recoveryOptions"] = dataclasses.asdict(options)
                run.data["recoveryMemoryOwner"] = getattr(run.memory_context, "owner", None)
            survives = getattr(adapter, "survives_restart", None)
            if callable(survives) and survives():
                run.data["detachedHost"] = True
            self._persist(run)
            self._publish_run_state(run)
        from .authors import admit as admit_author
        admit_author(self.root, run.data["runId"], run.data["runId"], run.data.get("sessionId"), message, options.author, options.sender_identity, options.sender_channel, options.sender_name)
        if (run.kind == "turn" and options.author != "person" and options.sender_channel not in KEPT_BY_ITS_WORK
                and not run.data.get("planRecoveryScope") and not run.data.get("recoveryParentRunId")
                and not run.data["runId"].startswith((RESUME_PREFIX, NUDGE_PREFIX))):  # Night Shift, a routine watch their own
            # The agent team's work outlives this turn: it is watched until a turn in this chat finishes it.
            try:
                self.jobs.open(session_id=run.data.get("sessionId"), source="turn", run_id=run.data["runId"],
                               title=next((line for line in message.splitlines() if line.strip()), ""))
            except sqlite3.Error:
                log.exception("could not open the job for run %s", run.data["runId"])
        # Replay inputs belong to admission, before a provider can edit them.
        # Unmapped external/native tasks remain honest quarantined frontier.
        try:
            from ..lesson_replay import capture_task_manifest
            from ..lesson_evolver import service_for as lesson_service
            manifest = capture_task_manifest(cwd, message)
            if manifest:
                lesson_service(self.root).register_replay(run.data["runId"], manifest)
        except (ValueError, OSError):
            log.warning("C9 replay inputs unavailable for run %s", run.data["runId"])
        return options

    def recover_authorized_run(self, run_id: str, request_id: str, *, memory_owner: str | None = None,
                               automatic: bool = False) -> dict[str, Any]:
        original = self.store.run_binding(run_id) or {}
        scope = original.get("planRecoveryScope")
        if scope is None:
            return self._recover_authorized_run(run_id, request_id, memory_owner=memory_owner, automatic=automatic)
        from ..chat_work_recovery import plan_control_fence, validate_scope_locked
        with plan_control_fence(self.root, scope.get("workId")):
            row, worker, dispatch = validate_scope_locked(self.root, scope)
            self._check_plan_record(original, scope, row, dispatch)
            if run_id != dispatch["requestId"] or worker.get("runId") not in (None, run_id):
                raise ConnectedError("plan_recovery_refused", "The plan dispatch was superseded.", 409)
            marker = _PLAN_SCOPE.set(scope)
            try:
                return self._recover_authorized_run(run_id, request_id, memory_owner=memory_owner, automatic=automatic)
            finally:
                _PLAN_SCOPE.reset(marker)

    def _recover_authorized_run(self, run_id: str, request_id: str, *, memory_owner: str | None = None,
                                automatic: bool = False) -> dict[str, Any]:
        """Admit only a provably pre-thread Native failure under its original policy."""
        import hashlib
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
            raise ConnectedError("invalid_request", "A recovery requestId is required.")
        retry_id = "recovery-" + hashlib.sha256(request_id.encode("utf-8")).hexdigest()
        original = self.store.run_binding(run_id)
        if not original:
            raise ConnectedError("run_not_found", "That run was not found.", 404)
        policy, saved = original.get("recoveryPolicy"), original.get("recoveryOptions")
        evidence = original.get("runtimeRecovery")
        if not isinstance(policy, dict) or type(policy.get("maxAttempts")) is not int or policy["maxAttempts"] != 1 or not isinstance(saved, dict):
            raise ConnectedError("recovery_refused", "This original run did not opt in to recovery.", 409)
        fingerprint = hashlib.sha256(("recovery\0" + run_id + "\0" + request_id).encode("utf-8")).hexdigest()
        replay = self._replay(retry_id, fingerprint)
        if replay is not None:
            return replay
        timing = evidence.get("transportTiming") if isinstance(evidence, dict) else None
        phases = timing.get("phaseTimingsMs") if isinstance(timing, dict) else None
        interruption = original.get("interruption") or {}
        if (original.get("app") != "neyvia" or original.get("state") not in ("failed", "interrupted")
            or original.get("recoveryParentRunId") or original.get("stopSource") or original.get("recoveryUnsafeWait")
            or not original.get("sessionId") or not original.get("workspaceRoot")
            or original.get("pendingRequest") or original.get("waiting")
            or interruption.get("pendingRequest") or interruption.get("waiting")
            or interruption.get("previousState") in ("waiting_input", "waiting_approval")
            or not isinstance(evidence, dict) or evidence.get("code") != "executor_failed"
            or evidence.get("stage") != "initialize" or evidence.get("processTreeStopped") is not True
            or evidence.get("processTreeVerified") is not True
            or evidence.get("partialOutput") != "" or evidence.get("observedToolLabels") != []
            or not evidence.get("receiptPath") or evidence.get("externalRuntimeSessionId") != ""
            or not isinstance(phases, dict) or any(k in phases for k in ("threadRequested", "threadReady", "turnRequested", "turnStarted", "firstAnswer", "firstReasoningSummary"))):
            raise ConnectedError("recovery_refused", "Trusted pre-thread, no-action infrastructure evidence is missing or the run was stopped or waiting.", 409)
        # A previous admitted attempt may have produced effects even though the original did not.
        # Until that attempt has independently met the same admission rules, never replay the original.
        if original.get("recoveryAttempts"):
            raise ConnectedError("recovery_refused", "A recovery attempt already exists; reconcile it before another attempt.", 409)
        try:
            options = TurnOptions(**saved)
        except (TypeError, ValueError) as exc:
            raise ConnectedError("recovery_refused", "Original turn options are invalid.", 409) from exc
        if not options.model or not options.effort or not options.permission_mode or options.routing != "off" or options.recovery_policy != policy:
            raise ConnectedError("recovery_refused", "The original model, effort and authority must be pinned.", 409)
        if (original.get("model") != options.model or original.get("effort") != options.effort
                or original.get("permissionMode") != options.permission_mode):
            raise ConnectedError("recovery_refused", "The original run and saved options do not match.", 409)
        try:
            from ..warm_sessions import validate_recovery_authority
            validate_recovery_authority(original.get("nativeAuthority"), permission_mode=options.permission_mode,
                                        workspace_root=original.get("workspaceRoot"), tool_scope=original.get("toolScope"))
        except (ValueError, TypeError, OSError) as exc:
            raise ConnectedError("recovery_refused", "Original Native launch authority is missing, invalid or cannot be preserved.", 409) from exc
        session_id, cwd, message = original["sessionId"], original["workspaceRoot"], original.get("taskText")
        if not isinstance(message, str) or not message:
            raise ConnectedError("recovery_refused", "Original message is unavailable.", 409)
        if automatic:
            if original.get("recoveryWorkerFinished") is not True or self._is_live(run_id):
                raise ConnectedError("recovery_refused", "The original worker has not finished retiring.", 409)
            if "recoveryMemoryOwner" not in original:
                raise ConnectedError("recovery_refused", "Original memory scope is unknown.", 409)
            memory_owner = original["recoveryMemoryOwner"]
            if memory_owner is not None and not isinstance(memory_owner, str):
                raise ConnectedError("recovery_refused", "Original memory scope is invalid.", 409)
        # Both the host and the original workspace can contain questions from
        # older runtimes; lock even absent stores to serialize first writes.
        from ..agent_questions import question_root
        parsed = parse_session_id(session_id)
        aliases = {session_id}
        if parsed:
            aliases.add(parsed[2])
        question_scope = ([self.root, question_root(self.root), Path(cwd)], aliases)
        summary = self.require_summary(session_id)
        if not summary.capabilities.continue_session or os.path.normcase(os.path.abspath(summary.cwd or "")) != os.path.normcase(os.path.abspath(cwd)):
            raise ConnectedError("recovery_refused", "The original session is active or its workspace changed.", 409)
        adapter = self._adapter("neyvia")
        self._preflight(adapter, session_id)
        from ..neyvia_runtime import enforce
        enforce(self.root, "neyvia", options)
        memory_context = self._memory_context(memory_owner, cwd, message, retry_id, options.author)
        if memory_context:
            if not self._memory_current(memory_context, session_id):
                raise ConnectedError("recovery_refused", "The original memory context was revoked.", 409)
        return self._start("turn", "neyvia", adapter, session_id, message, options, cwd, retry_id, fingerprint,
                           summary.capabilities.stop, summary.capabilities.steer,
                           memory_context=memory_context,
                           quiet=original.get("quiet") is True, recovery_parent=run_id, recovery_request_id=request_id,
                           recovery_snapshot=original, recovery_question_scope=question_scope)

    @staticmethod
    def _held_words(app: str, reason: str) -> str:
        return "Waiting for this chat to finish. Your message will go in then. Stop cancels it."

    def _wait_for_owner(self, run: _LiveRun) -> None:
        """Hold a message sent to a chat another app is using until that app lets go (checked every few seconds)."""
        from ..model_capacity import wait_until
        session_id = run.data["sessionId"]
        deadline = time.monotonic() + HELD_SEND_MAX_SECONDS
        while not run.stop_requested:
            run.last_output = time.monotonic()  # waiting is activity for the idle watchdog
            try:
                summary = self.find_summary(session_id) if session_id else None
                if summary is not None and not summary.capabilities.continue_session and summary.live_owner in ("app", "cli"):
                    raise ConnectedError("session_live_elsewhere", summary.capabilities.reason or "", 409)
                self._preflight(run.adapter, session_id)
                break
            except ConnectedError as exc:
                if exc.code != "session_live_elsewhere":
                    raise
            if time.monotonic() > deadline:
                raise ConnectedError("session_live_elsewhere", "The other app kept this chat for 12 hours, so the message was not sent.", 409)
            if not wait_until(HELD_SEND_POLL_SECONDS, lambda: run.stop_requested):
                break
        with self._lock:
            run.held_by = None
            run.data.pop("waiting", None)
            run.data["canSteer"] = getattr(run, "steer_after", False)
            run.data["updatedAt"] = iso(time.time())
        log.info("run %s: %s", run.data["runId"], "dropped while waiting" if run.stop_requested else "chat is free, sending")

    def _run_is_over(self, run_id: str) -> bool:
        """A run that just ended in memory frees its session before its row catches up."""
        with self._lock:
            return run_id in self.store.unsaved or run_id in self._live and self._live[run_id].terminal

    def _publish_run_state(self, run: _LiveRun) -> None:
        data = run.data
        self._publish({"type": "run.state", "sessionId": data.get("sessionId") or data.get("pendingSessionId"),
                       "pendingSessionId": data.get("pendingSessionId"), "resourceNote": data.get("resourceNote"),
                       "resourcePriority": data.get("resourcePriority"), "runId": data["runId"],
                       "state": data["state"], "startedAt": data.get("startedAt"), "updatedAt": data.get("updatedAt"),
                       **({"resultText": run.reply_text} if data["state"] == "completed" and run.reply_text else {}),
                       **({"parallelDocument": True} if data["state"] == "completed"
                          and data.get("app") == "neyvia" and data.get("permissionMode") == "read-only"
                          and data.get("model") == "neyvia-agent|local|Qwen4-35B-A3B-Unbound-Q6_K"
                          and isinstance(data.get("usage"), dict)
                          and isinstance(data["usage"].get("parallelDrafts"), dict)
                          and data["usage"]["parallelDrafts"].get("delivered") is True else {}),
                       "pendingRequest": data.get("pendingRequest"), "error": data.get("error"), **person_stop(data),
                       **({"effectiveMode": data["effectiveMode"]} if data.get("effectiveMode") is not None else {}),
                       "impact": data.get("impact"), "waiting": data.get("waiting"), "phase": data.get("phase"),
                       "delivery": data.get("delivery"), **({"held": data["held"]} if data.get("held") else {}),
                       "model": data.get("model"), "effort": data.get("effort"), "modelRouting": data.get("modelRouting"),
                       **persistent_fields(data),
                       **({"note": data["note"]} if data.get("note") else {}),
                       **({"quiet": True} if data.get("quiet") else {})})

    # -- capacity -------------------------------------------------------------------------
    # "The model is at capacity" never ends a turn (plan 33 §1.1). Every app reports it as a failed
    # run state; the broker keeps the run alive, shows the wait, and continues the same session.

    def _capacity_hold(self, run: _LiveRun, event: dict[str, Any]) -> bool:
        """True when a failed run state is a capacity failure the worker will retry: it is not forwarded."""
        from ..model_capacity import attempt_record, capacity_wait, is_capacity, plan_limit_wait
        from ..reading_freshness import epoch
        if event.get("type") != "run.state" or event.get("state") != "failed" or run.stop_requested or run.terminal:
            return False
        reason = str(event.get("error") or "")
        if "this chat is held and can be resumed" in reason.lower():
            return False
        code = event.get("errorCode") or event.get("code")
        resets = epoch(event.get("resetsAt")) if code == "plan_limit" else None
        if resets is None and not is_capacity(reason, code):
            return False
        attempt = len(run.capacity_attempts) + 1
        # The wait for a plan's reset does not use up the time for a busy model: it can be longer than all of that, and
        # the first short refusal after a night's wait would then end the turn.
        waited = sum(float(row.get("delaySeconds") or 0) for row in run.capacity_attempts if resets is not None or not row.get("until"))
        seconds = plan_limit_wait(resets, waited) if resets is not None else \
            capacity_wait(attempt, waited, rate_limited=str(code or "").startswith("rate") or "rate limit" in reason.lower())
        if seconds is None and resets is not None:
            # A used-up plan that opens again too late to wait for: the turn ends now and says when. Trying in between
            # changes nothing, and each try writes a message and a refusal into the person's own session.
            event["error"] = f"{reason} This chat and its work are kept: send a message after that to continue."
            with self._lock:
                run.data["held"] = {"reason": "plan_limit", "attempts": len(run.capacity_attempts), "waitedSeconds": round(waited),
                                    "resumable": True, "sessionId": run.data.get("sessionId"), "resetsAt": event["resetsAt"],
                                    "lastAnswer": reason[:300]}
            log.info("run %s held: the plan limit resets at %s", run.data["runId"], event["resetsAt"])
            return False
        if seconds is None:
            # The total capacity budget (never extended) is spent: the run ends held, resumable on the same session.
            held = {"reason": "capacity_budget", "attempts": len(run.capacity_attempts), "waitedSeconds": round(waited),
                    "resumable": True, "sessionId": run.data.get("sessionId"), "lastAnswer": reason[:300]}
            event["error"] = (f"Still at capacity after {len(run.capacity_attempts)} attempts over {round(waited / 60)} min; "
                              f"this chat is held and can be resumed (its session and model are kept). Last answer: {reason[:200]}")
            with self._lock:
                run.data["held"] = held
                run.data["capacityRetry"] = {"attempts": list(run.capacity_attempts), "sameSession": True, "budgetSpent": True}
            log.info("run %s held: capacity budget spent after %d attempts (%.0fs)", run.data["runId"], len(run.capacity_attempts), waited)
            return False
        record = attempt_record(attempt, seconds, reason, code=str(code or ""), sessionId=run.data.get("sessionId"),
                                **({"until": time.time() + seconds} if resets is not None else {}))
        shown = f"{reason} Neyvia continues this chat by itself then." if resets is not None else reason
        run.capacity_attempts.append(record)
        run.capacity_wait = record
        with self._lock:
            run.data["waiting"] = {"reason": "capacity", "attempt": attempt, "retryInSeconds": seconds,
                                   "message": shown[:300], "since": iso(time.time()),
                                   **({"resetsAt": event["resetsAt"]} if resets is not None else {})}
            run.data["capacityRetry"] = {"attempts": list(run.capacity_attempts), "sameSession": True}
            run.data.update(state="running", updatedAt=iso(time.time()), error=None)
            run.last_output = time.monotonic()  # the hold is activity: the idle watchdog must not end it
            self._publish_run_state(run)
        self._persist(run)
        log.info("run %s waits %.0fs for capacity (attempt %d): %s", run.data["runId"], seconds, attempt, reason[:120])
        return True

    def _session_model(self, session_id: str) -> str | None:
        try:
            summary = self.find_summary(session_id)
        except Exception:  # noqa: BLE001 - no known model: the app keeps the chat's own
            return None
        return getattr(summary, "model", None) or None

    def _arm_persistent_limit(self, run: _LiveRun) -> None:
        """One deadline per run, including tools, approvals, retries and review. Restore it on reattach."""
        minutes = run.data.get("persistentMinutes")
        if not minutes:
            return

        def expire():
            with self._lock:
                if self._live.get(run.data["runId"]) is not run or run.stop_requested or run.terminal:
                    return
                run.stop_requested = True
                run.data.update(limitReached=True, stopSource="time_limit")
            # Keep the run admitted until the provider acknowledges the interrupt.
            # The normal stop button marks a personal cancellation and stops a lineage.
            try:
                if run.data["app"] == "neyvia":
                    run.adapter.interrupt_with_reason(run.data["runId"], source="time_limit",
                                                      reason="Persistent time limit reached.")
                else:
                    run.adapter.interrupt(run.data["runId"])
            except Exception:
                log.exception("Persistent time limit interrupt failed for %s", run.data["runId"])
            self._persist(run)
            self._publish_run_state(run)

        with self._lock:
            if run.limit_timer is not None or run.terminal or run.stop_requested:
                return
            until = run.data.setdefault("persistentDeadlineMs", round((time.time() + minutes * 60) * 1000))
            timer = threading.Timer(max(0, until / 1000 - time.time()), expire)
            timer.daemon = True
            run.limit_timer = timer
            timer.start()
        self._persist(run)
        self._publish_run_state(run)

    @staticmethod
    def _own_command(run: _LiveRun, message: str, options: TurnOptions, cwd: str | None) -> bool:
        """The person typed a command of the app itself (``own_command``, Claude Code's /review or a skill)."""
        probe = getattr(run.adapter, "own_command", None)
        return (callable(probe) and run.data.get("taskAuthor", "person") == "person"
                and probe(message, options, cwd) is True)

    def _over(self, run: _LiveRun) -> bool:
        """Nothing more starts in this turn: it was stopped, it has ended, or Neyvia itself is ending."""
        if self._stop.is_set() and not run.stop_requested and not run.terminal:
            run.cut_off = True  # whatever the worker makes of it, the turn was not finished
        return run.stop_requested or run.terminal or run.cut_off

    def _access_at_start(self, run: _LiveRun, options: TurnOptions) -> TurnOptions:
        """A turn that waited (for room, for its plan, through a restart) while Danger mode was switched off does not start
        with the full access it was accepted with: it has the chat's own."""
        from ..danger_access import after, over
        if not over(self.root, run.data):
            return options
        mode = after(run.data.get("app"), run.data)
        with self._lock:
            run.data.update(permissionMode=mode, accessFrom="chat")
            run.data["startOptions"] = {**(run.data.get("startOptions") or {}), "permissionMode": mode, "accessFrom": "chat"}
            for saved in (run.data, run.data["startOptions"]):
                saved.pop("chatAccess", None)
                saved.pop("dangerSince", None)
            # The grants Neyvia's tools had for the wider start; the ones for this access are made as the turn starts.
            if (run.data.get("nativeAuthority") or {}).get("permissionMode") == "full-access" and not run.data.get("planRecoveryScope"):
                run.data.pop("nativeAuthority")
            self._publish_run_state(run)
        self._persist(run)
        return dataclasses.replace(options, permission_mode=mode, access_from=None, chat_access=None, danger_since=None)

    def _turn_with_capacity(self, run: _LiveRun, message: str, options: TurnOptions, cwd: str | None, emit: Any,
                            *, held: bool = False) -> Any:
        """Start the turn; while the provider is at capacity, wait (Stop ends it) and continue the same session.

        ``held``: the turn already ran and its capacity failure is held (a run followed after a restart);
        start with the wait instead of a new turn."""
        from ..model_capacity import CONTINUE_TEXT, wait_until
        result = run.data.get("sessionId") if held else None
        words, run.words = run.words, ""  # said once: whatever goes out later in this run is Neyvia's own

        def ended_early() -> bool:
            run.last_output = time.monotonic()  # waiting is activity for the idle watchdog
            return self._over(run)

        while True:
            if not held:
                run.capacity_wait = None
                if self._over(run):
                    return result  # Stop landed between the wait and the next start: nothing new starts
                try:
                    from ..resource_admission import CURRENT_LEASE
                    permit = CURRENT_LEASE.get()
                    if permit:
                        permit.checkpoint()
                    if self._over(run):
                        return result
                    if run.data.get("sessionId"):  # it may have waited for a long time
                        from .folder_policy import must_be_there
                        must_be_there(self.root, cwd)
                    self._record_start(run)
                    from ..model_routing import start_model_turn
                    from ..turn_clock import start as with_turn_clock, writer_line
                    self._arm_persistent_limit(run)
                    if self._over(run):
                        return result
                    sent = (message if run.kind == "compact" or self._own_command(run, message, options, cwd)
                            else with_turn_clock(self.root, run, message, writer="" if message == CONTINUE_TEXT else
                                                 writer_line(options.author, options.sender_identity)))
                    from .authors import TURN_WORDS
                    TURN_WORDS.set(words)
                    options = self._access_at_start(run, options)
                    with self._working(run) as goes_on:
                        if not goes_on:
                            return result
                        token = HANDOVER.set(_Handover(self, run))
                        try:
                            result = start_model_turn(run, sent, options, cwd, emit)
                        finally:
                            HANDOVER.reset(token)
                except Exception as exc:  # noqa: BLE001 - a capacity refusal raised before any session exists
                    holding = run.capacity_wait or self._capacity_hold(run, {"type": "run.state", "state": "failed",
                                                                             "error": describe(exc), "errorCode": getattr(exc, "code", None),
                                                                             "resetsAt": (getattr(exc, "extra", None) or {}).get("resetsAt")})
                    if not holding:
                        raise
            held = False
            hold = run.capacity_wait
            if self._over(run) or hold is None:  # an app that lets go of its turn as Neyvia ends may say nothing at all
                return result
            self._learn_session(run, result)
            from ..resource_admission import useful_wait
            until = hold.get("until")  # a plan's reset is a time of day: a PC that slept through it goes on when it wakes
            with useful_wait("provider capacity"):
                wait_until(hold["delaySeconds"], lambda: ended_early() or (until is not None and time.time() >= until))
                if ended_early():
                    return result
            with self._lock:
                run.data.pop("waiting", None)
                run.data["updatedAt"] = iso(time.time())
                run.last_output = time.monotonic()
                self._publish_run_state(run)  # the countdown leaves the chat the moment the retry starts
            self._persist(run)
            if run.data.get("sessionId") and run.kind != "compact":  # a compact is asked for again, never "continue the task"
                # The session holds the original request and every completed action: continue it, do not resend.
                message, words = CONTINUE_TEXT, ""
                kept = "manual" if options.permission_mode == "plan" and _mode_kept(run.data) == "manual" else options.permission_mode
                options = dataclasses.replace(options, images=[], fork_from=None, permission_mode=kept)
            if not options.model and run.data.get("model"):
                # The app told us which model it resolved for the first attempt: the retry pins it.
                options = dataclasses.replace(options, model=run.data["model"])
            self._publish({"type": "run.progress", "sessionId": run.data.get("sessionId"), "runId": run.data["runId"],
                           "text": f"Capacity wait over (attempt {hold['attempt']}): retrying the same model now."})

    @contextmanager
    def _working(self, run: _LiveRun):
        """Around everything that lets a program work on this turn. A stopped turn is called stopped once this is over."""
        with self._lock:
            goes_on = not run.stop_requested and not run.terminal
            run.at_work += 1
        try:
            yield goes_on
        finally:
            with self._lock:
                run.at_work -= 1
                over = run.at_work == 0 and self._stopping.get(run.data["runId"]) is run
                if over and not run.stop_unproven:
                    self._stopping.pop(run.data["runId"], None)
            if over:
                if run.stop_unproven:
                    run.data["stopUnproven"] = True
                    self._persist(run)
                    self._publish_run_state(run)
                elif not run.data.get("stopConfirmedAt"):
                    from ..version_loop import stop_is_confirmed
                    stop_is_confirmed(self, run)

    def _set_state(self, run: _LiveRun, state: str, *, error: str | None = None, pending: dict[str, Any] | None = None,
                   flags: dict[str, Any] | None = None) -> bool:
        if self._stop.is_set() and not run.stop_requested and not run.terminal and (
                state != "completed" or run.cut_off or run.data["state"] in ("waiting_approval", "waiting_input")):
            # close() lets go of the programs of the turns it saved. What they say then is not how the turns ended, nor
            # that a question was answered: the next start follows them, or finds them cut off and continues them.
            if state in TERMINAL_STATES and not run.cut_off:
                run.cut_off = True
                self._persist(run)  # its final reply may have arrived since close() saved it
            return False
        if state in TERMINAL_STATES and getattr(run, "scope_error", None):
            state, error = "failed", run.scope_error  # a turn that went past its tool scope never ends as a clean finish
        if state == "failed" and error:
            error = chat_failure(error)  # the same words as the thread's own row about it, which then shows once
        if state in TERMINAL_STATES:
            # Free admission before output capture, persistence or run.io_lock:
            # a worker can be stuck inside any of them when the owner stops it.
            from ..resource_admission import release_run
            try:
                release_run(self.root, run.data["runId"])
            except (OSError, ValueError, TimeoutError):
                log.exception("Resource release needs a terminal-store sweep for %s", run.data["runId"])
        if state in TERMINAL_STATES and not run.terminal and not run.data.get("delivery"):
            from ..task_feedback import capture_outputs
            try:
                outputs, snapshots, warnings = capture_outputs(run.data.get("workspaceRoot"), run.edited_files)
                run.data.update(outputs=outputs, outputSnapshots=snapshots, evidenceWarnings=warnings)
            except Exception:
                log.exception("Could not capture outputs for %s", run.data["runId"])
        if state in TERMINAL_STATES and not run.terminal:
            from ..use_count import finished as finish_information_use
            run.data["informationUse"] = finish_information_use(self.root, run.data)
        if state in TERMINAL_STATES and not run.terminal and getattr(run, "edited_files", None):
            from ..neyvia_impact import REPO, impact
            paths = []
            for raw in sorted(run.edited_files):
                try:
                    Path(raw).resolve().relative_to(REPO.resolve())
                    paths.append(raw)
                except ValueError:
                    continue
            if paths:
                try:
                    run.data["impact"] = impact(paths, gaps=False)
                except Exception as exc:
                    run.data["impact"] = {"ok": False, "error": describe(exc)}
        if state in TERMINAL_STATES and not run.terminal and not run.data.get("delivery"):
            # Before the lock is taken: the board of files at work is shared with other programs and can be busy.
            from ..neyvia_awareness import release, release_owner
            for identity in list(run.work_claim_ids):
                try:
                    release(self.root, {"id": identity})
                    run.work_claim_ids.discard(identity)
                except ValueError:
                    run.work_claim_ids.discard(identity)  # the mod's end hook already released it
                except OSError:
                    log.exception("could not release work claim %s", identity)
            try:
                release_owner(self.root, run_id=run.data["runId"], session=run.data.get("sessionId"))
            except (OSError, TimeoutError, ValueError):  # letting go of files never keeps a turn from ending
                log.exception("could not release run claims %s; persisted terminal state expires them", run.data["runId"])
        with self._lock:
            if run.terminal:
                return False
            if state in TERMINAL_STATES and run.limit_timer is not None:
                run.limit_timer.cancel()
                if run.data.get("limitReached") and state != "failed":
                    state, error = "interrupted", "Persistent time limit reached. Send a new message to continue."
            if state == "cancelled" and not error and run.data.get("stopSource") == "person":
                # Whichever thread ends it, and not before now: what is saved above takes time, and the stop is often confirmed meanwhile.
                from ..version_loop import person_stopped_it
                error = person_stopped_it(run)
                if run.at_work or run.stop_unproven:  # it says "unconfirmed": whoever ends that work corrects it, and another Stop tries again
                    run.stopped_at = run.stopped_at or time.monotonic()
                    self._stopping.setdefault(run.data["runId"], run)
                    if not run.at_work:
                        run.data["stopUnproven"] = True
            run.asked = pending if state in ("waiting_approval", "waiting_input") else None
            waited = time.time() - run.approval_since if run.approval_since and state != "waiting_approval" else 0.0
            run.approval_since = (run.approval_since or time.time()) if state == "waiting_approval" else 0.0
            run.data.update(state=state, updatedAt=iso(time.time()), pendingRequest=shown_request(run.asked))
            run.data["error"] = error if state in TERMINAL_STATES or error else None
            for name in ("canStop", "canSteer"):
                if flags and name in flags:
                    run.data[name] = bool(flags[name])
            run.terminal = state in TERMINAL_STATES
            if state == "completed":
                run.data.pop("steers", None)  # the agent worked through what was sent to it: its own chat has the words
            if state == "completed" and run.data.get("effort") == "persistent" and reports_error(run.reply_text):
                # The transport finished normally. Preserve its reply and avoid
                # claiming success or retrying a deliberately bounded command.
                run.data["reportedError"] = True
                reported, told = "The reply reports an error. Check the result before continuing.", run.data.get("note") or ""
                if reported not in told:
                    run.data["note"] = f"{told} {reported}".strip()
            if run.terminal:
                run.data.pop("waiting", None)  # a capacity hold ended by Stop or failure never outlives the run
            _proofs.check_state_transition(run, state, error, pending, flags)
            self._publish_run_state(run)
            summary = self._summaries.get(run.data.get("sessionId") or "")
        if state in TERMINAL_STATES:
            # Before the run is saved as ended: whoever sees the ended run also sees its job settled.
            self._settle_job(dict(run.data), getattr(run, "last_reply", ""))
        self._persist(run)
        if waited or state in TERMINAL_STATES:
            self._note_lessons(run, state, waited)
        # Question-store fences precede the broker lock. Retire obsolete
        # questions after releasing this lock, with the terminal run persisted.
        if summary is not None:
            self._publish({"type": "session.updated", "session": self._decorate(summary).public()})
        self._invalidate_lists()
        if state in TERMINAL_STATES and run.data.get("parentSessionId"):
            from ..connected_story_store import helper_changed
            helper_changed(self, self.root, run.data["parentSessionId"])
        if state in TERMINAL_STATES and not run.data.get("delivery"):
            from ..trajectory_judge import observe as observe_judge
            observe_judge(self.root, self, run, terminal=True)
            threading.Thread(target=self._feed_main_chat, args=(dict(run.data),), name="main-chat-feed-" + run.data["runId"], daemon=True).start()
        return True

    def _note_lessons(self, run: _LiveRun, state: str, waited: float) -> None:
        """What this run teaches: a lost wait on an approval, and whether a brief was answered."""
        try:
            from .. import situation_lessons
            run_id = run.data["runId"]
            situation_lessons.approval_waited(self.root, run_id, waited)
            if state in TERMINAL_STATES:
                answered = state == "completed" or run.heard or bool(run.data.get("finalReplyAt") or run.reply_text)
                situation_lessons.brief_ended(self.root, run.data["app"], run_id, answered)
                situation_lessons.run_ended(self.root, run_id)
        except Exception:  # noqa: BLE001 - a lesson never changes how a turn ends
            log.warning("Situation lesson not noted for run %s", run.data.get("runId"), exc_info=True)

    def _silent_run(self, run_id: str) -> bool:
        live = self._live.get(run_id)
        return live is None or not (live.heard or live.reply_text)

    # -- long jobs (jobs.py) ----------------------------------------------------------------

    def _settle_job(self, data: dict[str, Any], reply: str) -> None:
        """A team turn that finished and is not waiting on anything finishes its chat's job, and so does the person's
        Stop; any other ending leaves the job watched."""
        try:
            job = self.jobs.open_for(data.get("sessionId"), data["runId"])
            if job is None:
                return
            fields: dict[str, Any] = {"lastTurn": {"runId": data["runId"], "state": data["state"], "at": time.time()}}
            if data.get("sessionId") and not job.get("sessionId"):
                fields["sessionId"] = data["sessionId"]  # a new chat learns its id during its first turn
            if data.get("limitReached"):
                fields.update(status="done", closedAt=time.time(), outcome="stopped at the time limit")
            elif data.get("stopSource") == "person":
                fields.update(status="done", closedAt=time.time(), outcome="stopped by the person")
            elif data.get("reportedError"):
                fields.update(status="done", closedAt=time.time(), outcome="reply reported an error")
            elif (data["state"] == "failed" and job.get("source") == "turn"
                  and job.get("runId") == data["runId"] and isinstance(data.get("runtimeRecovery"), dict)
                  and data["runtimeRecovery"].get("code") in ("local_output_limit", "local_compute_error")):
                # A truncated tool stream needs review before continuing. The
                # visible failed turn already told the person how to resume.
                fields.update(status="stalled", stage="told", toldAt=time.time(),
                              reason="Local model interrupted. Check the last actions before continuing.")
            elif data.get("taskAuthor") not in (None, "person") and data["state"] == "completed" and not waiting_reply(reply):
                fields.update(status="done", closedAt=time.time(), outcome="finished")
            else:
                fields.update(progressAt=time.time(), waiting=bool(waiting_reply(reply)))
            self.jobs.update(job["id"], **fields)
        except (sqlite3.Error, KeyError):
            log.exception("could not settle the job of run %s", data.get("runId"))

    def _watched_elsewhere(self, job: dict[str, Any]) -> bool:
        """A job that an earlier Neyvia opened for a turn of work with a keeper of its own."""
        asked = self.store.load(job["runId"]) if job.get("source") == "turn" and job.get("runId") else None
        return bool(asked) and asked.get("senderChannel") in KEPT_BY_ITS_WORK

    def _watch_jobs(self, version: int | None = None) -> None:
        from .authors import automation
        from ..neyvia_notify import raise_attention, route

        def activity(session_id: str) -> tuple[bool, float | None]:
            latest = self.store.latest(session_id) or {}
            # A routine or a goal that was cut off says on its card that it stopped, so its chat is not asked to continue:
            # its job waits until the person lets that work go on.
            held = latest.get("senderChannel") in GOES_ON_WHEN_ASKED and (restart_interrupted(latest) or agent_exited(latest))
            return held or latest.get("state") in ACTIVE_STATES, _epoch(latest.get("updatedAt"))

        def nudge(job: dict[str, Any]) -> str:
            text = NUDGE.format(title=job["title"], minutes=job["minutes"])
            # The chat's own settings: a full-access chat nudged with defaults would stop at an approval prompt.
            last = self.store.latest(job["sessionId"]) or {}
            options = self.same_settings(last)
            # One request id per stall: a renewed job's later stall is a new nudge, a retried one replays.
            request_id = f"{NUDGE_PREFIX}{job['id']}-{int(float(job.get('progressAt') or 0))}"
            run = self.send(job["sessionId"], text, request_id, options, quiet=True, sender=automation("supervisor"))
            return run["runId"]

        def tell(job: dict[str, Any], why: str) -> None:
            raise_attention(self.root, "job", "job:team:" + job["id"], "needs_you", f"Stalled: {job['title']}"[:90],
                            why,  # one sentence: a notice shows only the first
                            route("run", chatSessionId=job["sessionId"]), transition=job["id"])

        try:
            if not self.jobs.list("open", limit=1):
                self._no_open_job = version
                return
            for job in self.jobs.list("open", limit=200):
                if self._watched_elsewhere(job):
                    self.jobs.update(job["id"], status="done", closedAt=time.time(), outcome="its own work watches it")
            for job_id, action in watch_jobs(self.jobs, time.time(), activity=activity, nudge=nudge, tell=tell):
                log.info("job %s: %s", job_id, action)
        except Exception:  # noqa: BLE001 - the next pass tries again
            log.exception("job watch failed")
        finally:
            with self._lock:
                self._job_watch_running = False

    def _feed_main_chat(self, data: dict[str, Any]) -> None:
        """One line in the main chat's feed for a run that just ended (main_chat.py); never delays or fails the run."""
        from .. import main_chat
        session_id = data.get("sessionId")
        if not session_id or main_chat.is_main(self.root, session_id):
            return
        self._fed_at[session_id] = str(data.get("updatedAt") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        try:
            summary = self._summaries.get(session_id)
            title = getattr(summary, "title", "") or ""
            reply = ""
            # Every ended run's newest items: the last reply of a finished one, and any LAYA step that failed.
            items = self.read(session_id, limit=80).get("items") or []
            if data.get("state") == "completed":
                for item in reversed(items):
                    if item.get("kind") == "assistant" and str((item.get("data") or {}).get("text") or "").strip():
                        reply = str(item["data"]["text"])
                        break
            main_chat.record_run(self.root, data, title, reply, items)
        except Exception:  # noqa: BLE001 - the feed is a convenience; the run's own record is already saved
            log.exception("could not add run %s to the main chat feed", data.get("runId"))

    def _retire(self, run: _LiveRun) -> None:
        with self._lock:
            self._live.pop(run.data["runId"], None)
        self._take_on_next(run.data.get("sessionId"))
        self._invalidate_lists()
        # The run's intent turn ends with it: the next message may bring a new brief card (intent_brief.end_turn).
        from ..intent_brief import end_turn
        end_turn(self.root, run.data["runId"])
        # The chat or helper finished: soon after, remove what finished agents left behind (agent_cleanup decides
        # per item; it keeps anything uncommitted, unmerged, running or pinned). Debounced and off the turn path.
        from ..agent_cleanup import schedule as schedule_cleanup
        schedule_cleanup(self.root, "chat-finished", broker=self)

    def _normalize_session(self, app: str, value: Any) -> str | None:
        if not value or not isinstance(value, str):
            return None
        return value if parse_session_id(value) else make_session_id(app, self.host["deviceId"], value)

    def _learn_session(self, run: _LiveRun, value: Any, provider_title=None) -> None:
        """Adopt the session id of a new session once the adapter names it; never replace a known one."""
        session_id = self._normalize_session(run.data["app"], value)
        if session_id is None:
            return
        with self._lock:
            if run.data.get("sessionId"):
                return
            run.data["sessionId"] = session_id
            from ..intent_brief import bind_session
            bind_session(self.root, run.data.get("pendingSessionId"), session_id)
            self._keep_chat_values(run.data.get("pendingSessionId"), session_id)
            creation = run.data.get("chatCreation")
            if creation:
                from ..ui_command_bus import bus_for
                key = "derivedTitle" if creation["derived"] else "creationTitle"
                bus_for(self.root).update_row("sessions", session_id, {key: creation["title"],
                                              "derivedFrom": provider_title, "creationBrief": creation["brief"]})
        if getattr(run, 'memory_context', None) and getattr(run, 'memory_generation', None) is not None:
            # Not under the lock: every other chat would wait for this file too. Until it is written, the chat's first
            # name ("pending:<run>") keeps it private.
            from ..cue_memory import CueMemoryStore
            # What its agent looks up in this first turn is written down under the chat's own name: watch that one too.
            holding = getattr(run, 'memory_holding', None) or {}
            run.memory_holding = {**holding, 'names': [*holding.get('names', ()), *self._memory_names(session_id)]}
            run.memory_watch = None
            try:
                CueMemoryStore(run.memory_context).prepare_sessions([session_id], run.memory_generation, given=run.memory_given, seconds=600).result(timeout=5)
            except FutureTimeout:
                log.warning('Memory file busy: the memory mark of run %s is written as soon as the file is free', run.data['runId'])
        with self._lock:
            # A newly adopted session was started in a folder chosen by the
            # person. Persist that placement before announcing its id, even
            # when the provider hasn't populated gitInfo yet. A project the chat
            # was moved to while it was starting stays the one it is in.
            cwd = run.data.get("workspaceRoot")
            from .claude_items import is_own_check_folder
            from .projectless import owns
            if cwd and not owns(self.root, cwd) and not is_own_check_folder(self.root, cwd):
                from ..ui_command_bus import bus_for
                bus = bus_for(self.root)
                bus.update_row("projects", cwd, {"name": Path(cwd).name, "path": cwd})  # the person's own choices for it stay
                placed = bus.update_row("sessions", session_id, {}, {"project": cwd})
                bus.emit("session.moved", {"id": session_id, "project": placed["project"]})
                if run.data.get("taskAuthor") == "person" and not run.data.get("parentSessionId"):
                    from ..folder_moves import look_at
                    look_at(self.root, cwd, session=session_id)  # a renamed project: its notes can come along
            elif cwd:
                from ..ui_command_bus import bus_for
                bus = bus_for(self.root)
                placed = bus.update_row("sessions", session_id, {}, {"project": None})
                bus.emit("session.moved", {"id": session_id, "project": placed["project"]})
            self._publish_run_state(run)
        self._persist(run)
        from ..connected_story_store import helper_changed
        helper_changed(self, self.root, run.data.get("parentSessionId"))

    def _deliver_worker(self, run: _LiveRun, message: str, options: TurnOptions) -> None:
        """A delivery receipt is not a claim that the model finished the person's task."""
        try:
            setup = getattr(run, "admission_setup", None)
            if setup:
                setup()
            run.data["delivery"] = {"status": "sending", "via": "codex-desktop"}
            self._set_state(run, "running")
            self._persist(run)  # admission survives a disconnect; recovery must not replay an uncertain send
            from ..turn_clock import with_writer
            sent = with_writer(message, options.author, options.sender_identity)
            receipt = run.adapter.deliver_to_owner(run.data["sessionId"], sent, request_id=run.data["runId"])
            run.data["delivery"] = {**receipt, "at": iso(time.time())}
            self._set_state(run, "completed")
        except Exception as exc:
            run.data["delivery"] = {"status": "unconfirmed" if getattr(exc, "code", "") == "desktop_delivery_unconfirmed" else "not_sent",
                                    "via": "codex-desktop"}
            self._set_state(run, "failed", error=describe(exc))
        finally:
            self._persist(run)
            self._retire(run)

    def _worker(self, run: _LiveRun, message: str, options: TurnOptions, cwd: str | None) -> None:
        from ..resource_admission import run_agent
        failure = "The chat worker ended before reporting a result. Try again."
        run.on_stop = lambda: self._close_tools(run)
        try:
            run_agent(self, run, lambda: self._worker_admitted(run, message, options, cwd))
        except Exception as exc:
            # Include pool construction and guard-file failures before acquire's
            # own boundary. An exited worker must never leave a queued receipt.
            failure = "This chat could not start: " + describe(exc)
        finally:
            if not run.terminal:
                if run.stop_requested and run.data.get("stopSource") == "person":
                    # Admission can return as soon as Stop is signalled, before
                    # the owner finishes reconciling the run's plan lineage.
                    self._set_state(run, "cancelled")
                else:
                    self._set_state(run, "failed", error=failure)
            self._retire(run)
            if not run.stop_requested:
                self._resume_later([dict(run.data, lastActiveAt=time.time())])

    def _close_tools(self, run: _LiveRun) -> None:
        """Whoever stops a turn, and why: its agent's tools close at once. That it was stopped is known only in this program
        until the turn has ended, and in a shared goal another one, the service, answers the agent's calls."""
        def close():
            from ..agent_call_binding import revoke_run
            try:
                revoke_run(self.root, run.data["runId"])
            except (OSError, sqlite3.Error):
                log.exception("the tools of stopped run %s could not be closed in the saved list", run.data["runId"])
        if run.data.get("nativeAuthority"):  # not here: whoever stops it may hold the lock, and the file may be busy
            threading.Thread(target=close, daemon=True, name="connected-close-tools-" + run.data["runId"][:40]).start()

    def _worker_admitted(self, run: _LiveRun, message: str, options: TurnOptions, cwd: str | None) -> None:
        admission_started = time.perf_counter()
        admission_at = iso(time.time())
        admission_phases = {}
        def measured(name, started):
            admission_phases[name] = round((time.perf_counter() - started) * 1000, 3)
            # The pre-session watchdog measures a stall, not the sum of completed setup phases.
            # A phase that never returns still times out, and a stopped run cannot renew itself.
            if not run.stop_requested and not run.terminal:
                run.last_output = time.monotonic()
        if run.stop_requested or run.terminal:
            return
        setup = getattr(run, "admission_setup", None)
        if setup:
            setup_started = time.perf_counter()
            options = setup()
            measured('broker.setup', setup_started)
        if run.stop_requested or run.terminal:
            return
        scope = run.data.get("planRecoveryScope")
        if scope is not None:
            from ..chat_work_recovery import plan_control_fence, validate_scope_locked
            try:
                with plan_control_fence(self.root, scope["workId"]):
                    row, worker, dispatch = validate_scope_locked(self.root, scope)
                    current = self.store.run_binding(run.data["runId"])
                    if current is None or current.get("stopSource") or run.stop_requested:
                        raise PermissionError("Plan worker was cancelled before activation")
                    self._check_plan_record(current, scope, row, dispatch)
            except Exception as exc:
                run.stop_requested = True
                self._set_state(run, "cancelled", error="Plan activation refused: " + type(exc).__name__)
                self._retire(run)
                return
        if run.kind == "delivery":
            self._deliver_worker(run, message, options)
            return
        final, error = "completed", None
        watch_stop = threading.Event()
        run.cwd = cwd
        from ..project_privacy import close_project
        close_project(cwd)
        asked = run.words = message  # what the person typed, before memory and hints are added (the design coach reads it)
        from ..second_look.turn import Review
        try:
            review = Review(self.root, run, asked)
        except Exception:
            review = None
            log.warning('Second look state unavailable for run %s', run.data['runId'])
        run.intent = next((line.strip()[:300] for line in message.splitlines() if line.strip()), run.intent)
        # C4: the selected model keeps the work; opt-in advice runs as a separate read-only child.
        # Reuse the existing step recorder and routing receipt, without price-tier worker substitution.
        router = None
        if run.kind != "compact":
            try:
                from ..model_routing import AdvisoryRouter
                router = AdvisoryRouter.for_turn(self.root, run.data["app"], options, asked)
            except Exception:  # noqa: BLE001 - routing is optional; the turn runs on the model it was given
                log.warning("model router unavailable for run %s", run.data["runId"], exc_info=True)
        if router is not None:
            options = dataclasses.replace(options, model=router.first())
            run.data["model"] = options.model
            from ..model_routing import bind_advice
            bind_advice(self, run, router)

        def emit(event: dict[str, Any]) -> None:
            if event.get("type") == "run.process":
                # Not ``agentProcess``: that one is watched by the update and by _reap_agentless, which this adapter's own
                # limits for a quiet turn replace.
                if event.get("pid") and event.get("startedAt"):
                    with self._lock:
                        run.data["cliProcess"] = {"pid": int(event["pid"]), "startedAt": float(event["startedAt"])}
                    self._persist(run)
                return
            if router is not None and router.observe(event):
                return  # a step's own "completed": the run stays alive until the router's last step (like second look)
            try:
                if getattr(run, 'memory_context', None) and getattr(run, 'memory_generation', None) is not None:
                    # One store per turn, read again only when it changed (never a store migration per streamed delta).
                    if memory_revoked():
                        run.stop_requested = True
                        run.memory_revoked = True
                        run.adapter.interrupt(run.data['runId'])
                        return
                if event.get("type") == "turn.model":
                    # The app resolved a default model for this turn; remember it so a capacity retry uses the same one.
                    if event.get("model") and not run.data.get("model"):
                        run.data["model"] = str(event["model"])
                    return
                if self._capacity_hold(run, event):
                    return
                if review is not None and review.observe(event):
                    return
                self._on_event(run, event)
            except Exception:  # noqa: BLE001 - a bad event must not break the adapter's turn
                log.exception("dropped a malformed event from %s", run.data["app"])

        def memory_watch():
            from ..cue_memory import RevocationWatch
            watch = getattr(run, 'memory_watch', None)
            if watch is None or watch.context is not run.memory_context or watch.generation != run.memory_generation:
                holding = getattr(run, 'memory_holding', None) or {}
                watch = run.memory_watch = RevocationWatch(
                    run.memory_context, run.memory_generation,
                    [run.data['runId'], 'pending:' + run.data['runId'], *holding.get('names', ())], holding.get('given'))
            return watch

        busy_until = 0.0

        def memory_revoked():
            """Whether the person took back a memory this turn uses. A file another chat is writing right now has no
            answer yet: the turn and its events go on, and the next look asks again."""
            nonlocal busy_until
            if time.monotonic() < busy_until:
                return False
            try:
                return memory_watch().revoked()
            except sqlite3.OperationalError as exc:
                from ..cue_memory import file_busy
                if not file_busy(exc):
                    raise
                busy_until = time.monotonic() + .5
                return False

        def watch_memory():
            # Cancellation does not depend on another provider output event.
            while not watch_stop.wait(.1):
                try:
                    if memory_revoked():
                        run.stop_requested = True
                        run.memory_revoked = True
                        run.adapter.interrupt(run.data['runId'])
                        return
                except Exception:
                    run.stop_requested = True
                    run.memory_revoked = True
                    run.adapter.interrupt(run.data['runId'])
                    return

        try:
            if getattr(run, "held_by", None):
                self._wait_for_owner(run)
            if run.stop_requested:
                final = "cancelled"
                if run.data.get("stopSource") == "person":  # this worker may end the run before stop() does: same words
                    from ..version_loop import stop_notice
                    error = stop_notice(run, bool(run.data.get("paused")), False)
            else:
                message, options = self._seal_pre_start(run, message, options)
                asked = message
                self._set_state(run, "running")
                if text := getattr(run, "after_danger", ""):
                    self._notice(run, "danger-over", text)
                if wider := self._wider_helpers(run):
                    self._say_wider(run, wider)
                from ..chat_sharing import turn_begins
                turn_is_ready = turn_begins(run.data, run.data.get("model") or options.model)
                from ..intent_brief import begin_connected
                # A pasted document is the input to an exact edit. Reading its source
                # as instructions can invent checklist items or ask for a design review.
                advisory_request = asked
                literal_paste = False
                if (run.data.get("app") == "neyvia" and run.data.get("taskAuthor", "person") in {"person", "overseer"}
                        and os.environ.get("NEYVIA_PRIVATE_MAC") == "1" and not options.images
                        and options.permission_mode == "read-only"):
                    from .. import neyvia_metal
                    if (neyvia_metal.enabled() and options.model == "neyvia-agent|local|" + neyvia_metal.MODEL
                            and (neyvia_metal.chat_replacement(asked) is not None
                                 or neyvia_metal.chat_replacement(asked, section=True) is not None
                                 or neyvia_metal.read_only_copy(asked) is not None)):
                        literal_paste = True
                        advisory_request = neyvia_metal.document_brief(asked)[0]
                    elif (neyvia_metal.enabled() and options.model == "neyvia-agent|local|" + neyvia_metal.MODEL
                          and options.effort == "low" and neyvia_metal.worker.wide
                          and asked.startswith("/parallel")):
                        from .. import neyvia_drafts
                        if neyvia_drafts.requested(asked):
                            advisory_request = neyvia_metal.document_brief(asked)[0]
                            literal_paste = True

                def prepare_context():
                    intent_started = time.perf_counter()
                    # A cursor poll can return no rows even after the broker has
                    # delivered an answer. Anchor new cards after the live tail.
                    with self._lock:
                        latest = self._latest_seq.get(run.data.get("sessionId"), 0)
                    briefed = begin_connected(self, run, advisory_request, options, cwd, asked, emit, latest_seq=latest)
                    measured('intent.brief', intent_started)
                    return briefed

                if router is not None:
                    policy = router.effort_policy
                    router.progress(f"Effort now: {policy.get('current') or 'provider default'} ({policy.get('source')}). Next turn: {policy.get('next')}. Model stays {options.model or 'provider default'}.")
                    from ..model_routing import with_model_help
                    advice_started = time.perf_counter()
                    message = with_model_help(self.root, run, router, message, asked, options.model,
                                              prepare_context=prepare_context)
                    # Preserve the additive phase breakdown by counting only
                    # the time advisory work actually added to admission.
                    measured('model.assistance', advice_started + admission_phases['intent.brief'] / 1000)
                else:
                    message = prepare_context()
                if run.kind == 'compact':
                    from ..context_manager import preserve_connected
                    preserve_connected(self.root, run.adapter, run.data['sessionId'], cwd)
                if run.kind == "compact" and callable(getattr(run.adapter, "compact", None)):
                    with self._working(run) as goes_on:
                        result = run.adapter.compact(run.data["sessionId"], run_id=run.data["runId"], emit=emit) if goes_on else None
                    from ..connected_recall import completed_compaction
                    if cwd and isinstance(result, dict) and result.get('state') == 'completed':
                        completed_compaction(self.root, run.data['sessionId'], cwd, 'manual:' + run.data['runId'])
                elif run.kind == "compact":
                    # The app compacts on its own command, which it knows only when nothing stands before it: no clock,
                    # said lines, restored context or brief (from 13 Nov the clock line made it an ordinary message).
                    review = None  # there is no answer to look over
                    result = self._turn_with_capacity(run, asked, options, cwd, emit)
                else:
                    def memory_answer(call):
                        # Nothing has gone out yet, so a busy memory file is waited for.
                        def stopped():
                            run.last_output = time.monotonic()
                            return run.stop_requested
                        from ..cue_memory import patiently
                        return patiently(call, stopped=stopped)

                    def memory_free():
                        """False when the memory file stays busy: a new chat goes on without memory. A chat that may already
                        hold one is not continued unchecked: the person may have taken it back."""
                        from ..cue_memory import CueMemoryStore, MemoryRefusal
                        try:
                            memory_answer(lambda: CueMemoryStore(run.memory_context).generation())
                            return True
                        except MemoryRefusal as exc:
                            if exc.code != 'memory_busy' or run.data.get('sessionId') or options.fork_from or run.stop_requested:
                                raise
                            log.warning('Memory file busy: run %s goes on without memory', run.data['runId'])
                            return False
                    if getattr(run, 'memory_context', None) and memory_free():
                        from ..cue_memory import CueMemoryStore
                        from ..neyvia_memory_tools import teach
                        from ..memory_recall import recall, prompt_situation, ADVISORY_BUDGET_MS
                        def submit_feedback(write):
                            from concurrent.futures import Future
                            future = run.memory_feedback = Future()
                            def save():
                                try:
                                    future.set_result(write())
                                except Exception as exc:
                                    future.set_exception(exc)
                            threading.Thread(target=save, name='memory-feedback-' + run.data['runId'], daemon=True).start()
                        teaching, not_taught = memory_answer(lambda: teach(run.memory_context, message))
                        memory_started = time.perf_counter()
                        store = CueMemoryStore(run.memory_context)
                        # A branch starts with the history of the chat it is made from, so it holds what that chat holds.
                        of = run.data.get('sessionId') or options.fork_from
                        holding = run.memory_holding = self._memory_holding(of) if of else {}
                        if of and not memory_answer(lambda: store.session_valid(of, names=holding['names'], given=holding['given'])):
                            from ..cue_memory import CLOSED
                            raise ConnectedError('memory_context_revoked', ('Neyvia changed its memory as you asked. ' if teaching else '') + CLOSED, 409)
                        from ..chat_sharing import LOCAL, place, places
                        known = self.find_summary(run.data['sessionId'], refresh=False) if run.data.get('sessionId') else None
                        # A Neyvia chat names the model of this turn, so its earlier turns are only read when this one is local.
                        here = (run.data['app'] != 'neyvia' or place(run.data.get('model') or options.model) == LOCAL) and places(self.root, run.data.get('sessionId') or '', app=run.data['app'], models=[run.data.get('model') or options.model],
                                      provider=getattr(known, 'model_provider', None) or '') == {LOCAL}  # what stays on this PC may be told to a model on it
                        packet = memory_answer(lambda: recall(run.memory_context, prompt_situation(message, app=run.data['app']), destination='here' if here else 'provider', write_receipt=teaching, session_id=run.data.get('sessionId'), advisory_budget_ms=ADVISORY_BUDGET_MS, feedback_submit=submit_feedback, refresh_session=of, holding={key: holding[key] for key in ('names', 'near', 'recorded')} if of else None))
                        measured('memory.recall', memory_started)
                        run.memory_packet = packet
                        if of and not run.data.get('sessionId'):
                            memory_answer(lambda: store.inherit(holding['names'], 'pending:' + run.data['runId']))
                            run.data['memoryInherited'] = True
                            run.memory_holding = {**holding, 'names': []}
                        from ..task_briefing import with_briefing
                        briefing_started = time.perf_counter()
                        packet = memory_answer(lambda: with_briefing(run.memory_packet, message, root=cwd or run.memory_context.project_path, context=run.memory_context, write_receipt=teaching, situation=prompt_situation(message, app=run.data['app'])))
                        measured('memory.briefing', briefing_started)
                        run.data.update({key: packet[key] for key in ('briefingTokens', 'briefingEpisodes')})
                        run.data['memoryRecall'] = {key: packet[key] for key in ('selected', 'generation', 'route', 'reason', 'tokens', 'generationTokens', 'latencyMs')}
                        if teaching:
                            run.data['memoryWrite'] = teaching
                        run.memory_packet['given'] = run.memory_given = packet['given']
                        sessions = ['pending:' + run.data['runId']]
                        if run.data.get('sessionId'):
                            sessions.append(run.data['sessionId'])
                        if not (packet['selected'] or packet.get('refreshed') or teaching):
                            memory_answer(lambda: store.record_given(sessions, packet['given']))  # names of memories at most
                        else:
                            run.memory_generation = packet['generation']
                            run.memory_binding = store.prepare_sessions(sessions, packet['generation'], given=packet['given'])
                            threading.Thread(target=watch_memory, name='memory-revocation-' + run.data['runId'], daemon=True).start()
                        # Context is prepared after admission and never saved as taskText.
                        # With the Neyvia mod loaded in Claude Code, recall travels as mod context (the mod adds it as a
                        # model-only note), so the person's message stays exactly what they typed.
                        from ..claude_code_mods import mod_active
                        from ..connected_sessions.claude_items import parse_identity
                        try:
                            raw = parse_identity(run.data.get('sessionId') or '')
                        except ValueError:
                            raw = None
                        from ..claude_code_host import mod_loaded
                        via_mod = run.data['app'] == 'claude-code' and mod_active() and mod_loaded(self.root, raw)
                        side = []
                        memory_sections = [packet.get(key, '') for key in ('section', 'indexSection') if packet.get(key)]
                        run.data['memoryRecall']['indexTokens'] = packet.get('indexTokens', 0)
                        if memory_sections:
                            if via_mod:
                                side.extend(memory_sections)
                            else:
                                message = '\n'.join(memory_sections) + '\n' + message
                        if teaching:
                            # The scoped host already committed this command.
                            # Avoid a duplicate provider write or approval request.
                            from ..memory_recall import ACKNOWLEDGEMENT_GUIDANCE
                            if via_mod:
                                side.append(ACKNOWLEDGEMENT_GUIDANCE.strip())
                            else:
                                message += ACKNOWLEDGEMENT_GUIDANCE
                        if not_taught:
                            from ..memory_recall import refused_guidance
                            run.data['note'] = 'The memory command in this message was not carried out: ' + not_taught + ' The message itself was sent.'
                            if via_mod:
                                side.append(refused_guidance(not_taught).strip())
                            else:
                                message += refused_guidance(not_taught)
                        if side:
                            from ..claude_code_host import note_memory
                            note_memory(run.data['runId'], '\n'.join(side))
                        self._persist(run)
                    said_started = time.perf_counter()
                    # A command of the app itself goes out exactly as typed: what is handed over only once (the said
                    # lines, the context restored after a compact) waits for the next ordinary message.
                    typed_command = self._own_command(run, asked, options, cwd)
                    try:  # N6/N7: the person's said lines reach every harness once per chat, shown as one memory row
                        from ..said_memory import begin_turn as said_turn
                        message = message if typed_command else said_turn(self, run, asked, message, cwd)
                    except Exception:  # noqa: BLE001 - optional memory never blocks a turn
                        log.warning('Said lines unavailable for run %s', run.data['runId'], exc_info=True)
                    measured('memory.said_lines', said_started)
                    restore_started = time.perf_counter()
                    try:  # earlier history after a compaction; it stays due, so a later turn still brings it
                        from ..context_manager import restore_connected
                        if not typed_command:
                            message = restore_connected(self.root, run.data.get('sessionId'), cwd, message, harness=run.data.get('app'), adapter=run.adapter)
                    except Exception:  # noqa: BLE001 - optional memory never blocks a turn
                        log.warning('Earlier history unavailable for run %s', run.data['runId'], exc_info=True)
                    measured('context.restore', restore_started)
                    # A turn that builds or restyles a public web page gets the art-direction manual by default
                    # (manuals/cl/art-direction.cl); every other turn is unchanged.
                    from ..neyvia_design_taste import with_turn_hint
                    message = with_turn_hint(self.root, run.data, message)
                    # Every harness gets the host's reading of the message when it holds several questions, a choice
                    # or a request for a verdict (turn_brief.py); a plain message is unchanged.
                    from ..turn_brief import with_turn_brief
                    brief_started = time.perf_counter()
                    message = with_turn_brief(self.root, run.data, message, asked, show_reading=True)
                    measured('turn.brief', brief_started)
                    try:  # what an earlier mistake taught, only when this message meets the same situation
                        from ..situation_lessons import turn_lines
                        from ..turn_brief import host_note
                        taught = run.lesson_lines + turn_lines(self.root, cwd, asked)
                        if taught and not typed_command:
                            message += "\n\n" + host_note(*taught)
                    except Exception:  # noqa: BLE001 - a lesson is help; the turn runs as asked
                        log.warning("Lessons unavailable for run %s", run.data["runId"], exc_info=True)
                    # Interface work gets the design brief, and the design coach reviews the rendered pages after
                    # each turn and continues the same session with what to fix (src/grant_agent/design_coach.py).
                    coach = None
                    try:
                        from ..design_coach import Coach
                        # Preserving spacing in a read-only paste is not a UI redesign.
                        if not literal_paste:
                            known = self.find_summary(run.data["sessionId"], refresh=False) if run.data.get("sessionId") else None
                            coach = Coach.for_turn(self.root, run.data, advisory_request, cwd, getattr(known, "model_provider", None) or "")
                    except Exception:  # noqa: BLE001 - the coach is optional; the turn runs as asked
                        log.warning("design coach unavailable for run %s", run.data["runId"], exc_info=True)
                    if coach is not None:
                        message = coach.with_brief(message)
                    if typed_command:
                        message = asked
                    turn_is_ready()
                    # Several attempts at once (attempts.py), off by default: N copies judged by the project's checks; the
                    # best one is copied back and this chat's own turn checks it and finishes, in the same thread.
                    try:
                        from ..attempts import Attempts
                        several, why_once = Attempts.for_turn(run.data, options, asked, cwd, self.root)
                    except Exception:  # noqa: BLE001 - attempts are optional; the turn runs once
                        log.warning("attempts unavailable for run %s", run.data["runId"], exc_info=True)
                        several, why_once = None, ""
                    progress = lambda text: self._publish({"type": "run.progress", "sessionId": run.data.get("sessionId"),
                                                           "runId": run.data["runId"], "text": text})
                    if why_once:
                        run.data["attempts"] = {"schema": "neyvia.attempts.v1", "count": 1, "why": why_once}
                        progress(why_once)
                    try:  # idea 43: the commit this turn starts from, so a fix it makes can become a contract
                        from ..fix_from_chat import head_of
                        run.data.setdefault("headAtStart", head_of(cwd))
                    except Exception:  # noqa: BLE001 - optional
                        pass
                    if several is not None:
                        run.data["startRecorded"] = False  # agents work on this in copies from here on: never begun again by itself
                        self._persist(run)
                        try:
                            with self._working(run):
                                message = several.run(stopped=lambda: run.stop_requested, progress=progress)
                            run.data["attempts"] = several.receipt()
                        except Exception as exc:  # noqa: BLE001 - attempts are optional; the turn runs once, as asked
                            log.warning("attempts failed for run %s", run.data["runId"], exc_info=True)
                            why_once = "Several attempts could not run on copies of this folder; this turn ran once."
                            run.data["attempts"] = {**several.receipt(), "why": why_once, "error": str(exc)[:500]}
                            progress(why_once)
                        self._persist(run)
                    # Persist the account fence before any provider receives
                    # memory. The write overlaps the remaining broker setup.
                    binding = getattr(run, 'memory_binding', None)
                    binding_started = time.perf_counter()
                    while binding is not None:
                        try:
                            binding.result(timeout=.5)  # it tries a busy file again by itself, and says so when it gives up
                            break
                        except FutureTimeout:
                            run.last_output = time.monotonic()
                            if binding.done() or run.stop_requested:
                                raise
                    feedback = getattr(run, 'memory_feedback', None)
                    if feedback is not None:
                        try:
                            run.memory_packet['decisionId'] = feedback.result(timeout=5)
                        except Exception:  # noqa: BLE001 - what recall learns from this turn is optional
                            log.warning('Recall feedback not saved for run %s', run.data['runId'])
                    measured('memory.binding_wait', binding_started)
                    if getattr(run, 'memory_generation', None) is not None and memory_answer(lambda: memory_watch().revoked()):
                        raise ConnectedError('memory_context_revoked', 'Memory changed before submission. Start a fresh turn.', 409)
                    measured('broker.admission', admission_started)
                    from ..chat_stream import append_chat_stream, begin_chat_stream
                    admission_stream = self.root / '.agent_control/chat_streams' / (run.data['runId'] + '.jsonl')
                    if not admission_stream.exists():
                        begin_chat_stream(self.root, run.data['runId'])
                    append_chat_stream(self.root, run.data['runId'], {'kind': 'runtime.progress', 'message': '', 'data': {
                        'eventType': 'startup.phase', 'phase': 'broker.admission.end',
                        'admittedAt': admission_at, 'phaseTimingsMs': admission_phases,
                        'elapsedMs': admission_phases['broker.admission']}})
                    result = self._turn_with_capacity(run, message, options, cwd, emit)
                    while coach is not None and not self._over(run):
                        self._learn_session(run, result)
                        try:
                            with self._working(run):
                                follow = coach.after_turn(set(getattr(run, "edited_files", set()) or ()), emit=lambda text: self._publish(
                                    {"type": "run.progress", "sessionId": run.data.get("sessionId"), "runId": run.data["runId"], "text": text}))
                        except Exception:  # noqa: BLE001 - a coach that cannot look never blocks the finished turn
                            log.warning("design coach review failed for run %s", run.data["runId"], exc_info=True)
                            follow = None
                        if not follow or run.stop_requested:
                            break
                        run.data["designCoach"] = {"round": coach.round, "folder": str(coach.folder),
                                                   "score": (coach.reports[-1].get("critic") or {}).get("score")}
                        if review is not None:
                            review.next_phase()
                        result = self._turn_with_capacity(run, follow, dataclasses.replace(options, images=[], fork_from=None), cwd, emit)
                    if coach is not None and coach.reports:
                        run.data["designCoach"] = {"round": coach.round, "folder": str(coach.folder),
                                                   "score": (coach.reports[-1].get("critic") or {}).get("score")}
                    self._learn_session(run, result)
                    def continue_review(follow):
                        nonlocal result
                        result = self._turn_with_capacity(run, follow, dataclasses.replace(options, images=[], fork_from=None), cwd, emit)
                        self._learn_session(run, result)
                    if review is not None and not self._over(run):
                        review.finish(continue_review, lambda event: self._on_event(run, event))
                    review = None  # a finished review must not hide the later advice hand-back answer
                    while router is not None and not self._over(run):
                        step = router.next_step()
                        run.data["modelRouting"] = router.receipt()
                        self._persist(run)
                        if step is None:
                            break
                        follow, model = step
                        from ..model_router import label
                        self._publish({"type": "run.progress", "sessionId": run.data.get("sessionId"), "runId": run.data["runId"],
                                       "text": f"{router.steps[-1]['step'].replace('-', ' ').capitalize()} on {label(model)}"})
                        if router.current_side():
                            try:
                                # a lean strong run in the same folder; the chat goes on after it; Stop ends it
                                with self._working(run):
                                    router.run_side(follow, cwd, stopped=lambda: run.stop_requested)
                            except Exception:  # noqa: BLE001 - judged like a failed step
                                log.warning("routed side step failed for run %s", run.data["runId"], exc_info=True)
                                router.steps[-1]["error"] = True
                            continue
                        try:
                            result = self._turn_with_capacity(run, follow, dataclasses.replace(options, model=model, images=[],
                                                                                             fork_from=None), cwd, emit)
                        except Exception:  # noqa: BLE001 - a failed step is judged like any other; the router decides
                            if run.stop_requested:
                                raise
                            log.warning("routed step failed for run %s", run.data["runId"], exc_info=True)
                            router.steps[-1]["error"] = True
                        self._learn_session(run, result)
                    if router is not None:
                        run.data["modelRouting"] = router.receipt()
                        self._persist(run)
                self._learn_session(run, result)
        except Exception as exc:  # noqa: BLE001 - the turn failed; report it on the run
            from .authors import discard as discard_author
            discard_author(self.root, run.data["runId"], pending_only=True)
            if run.stop_requested:
                final = "cancelled"
            else:
                final, error = "failed", describe(exc)
                log.warning("turn %s failed: %s", run.data["runId"], error, exc_info=True)
        finally:
            watch_stop.set()
            try:
                if getattr(run, 'memory_revoked', False):
                    from ..cue_memory import CLOSED
                    final, error = 'cancelled', 'Neyvia stopped this turn. ' + CLOSED
                if getattr(run, 'scope_error', None):
                    final, error = 'failed', run.scope_error  # the provider went past its tool scope: never a clean finish
                if getattr(run, 'second_look_error', None):
                    final, error = 'failed', run.second_look_error
                if router is not None:
                    from ..model_routing import finish_turn_policy
                    final, error = finish_turn_policy(self, run, router, final, error)
                from ..connected_recall import schedule_capture
                schedule_capture(self.root, run.adapter, run.data.get('sessionId'), cwd)
                self._set_state(run, "cancelled" if run.stop_requested and final == "completed" else final, error=error)
                if getattr(run, 'memory_context', None) and run.data.get('state') == 'completed' and not run.stop_requested:
                    if run.data.get('sessionId') and getattr(run, 'memory_generation', None) is not None:
                        try:  # what Neyvia updated by itself reached this chat, so it is not repeated next turn
                            from ..cue_memory import CueMemoryStore
                            CueMemoryStore(run.memory_context).mark_told(run.data['sessionId'], run.memory_generation)
                        except Exception:  # noqa: BLE001 - it is only told once more
                            log.warning('Memory refresh receipt skipped for run %s', run.data['runId'])
                    known = self.find_summary(run.data['sessionId'], refresh=False) if run.data.get('sessionId') else None
                    if getattr(known, 'model_provider', None):  # learning asks whose model the chat is with, also later
                        run.data['modelProvider'] = known.model_provider
                        self._persist(run)
                    try:
                        from ..neyvia_memory_tools import capture_outcome
                        candidate = capture_outcome(run.memory_context, run.data, backend=getattr(self.registry, '_backend', None))
                        if candidate:
                            run.data['memoryCandidate'] = candidate
                            self._persist(run)
                    except (ValueError, OSError, sqlite3.Error):
                        log.warning('Verified outcome memory candidate unavailable for run %s', run.data['runId'])
                    try:
                        # The project wall's skeleton map follows every session, whichever app ran it.
                        from ..project_wall import refresh_map
                        project = run.memory_context.project_path
                        changed = []
                        for path in sorted(run.edited_files):
                            try:
                                changed.append(Path(path).resolve().relative_to(project).as_posix())
                            except (ValueError, OSError):
                                continue
                        refresh_map(run.memory_context, {'runId': run.data['runId'], 'filesChanged': changed})
                    except Exception:  # noqa: BLE001 - the map is optional; the turn already completed
                        log.warning('Project map refresh skipped for run %s', run.data['runId'])
                    try:  # plan 41: brief and corrections learned from the chat, in the background (NEYVIA_LEARN_AFTER_RUN=0 off)
                        from ..learn_after_run import after_run
                        key = run.data.get('sessionId') or f"new:{run.data['runId']}"
                        run.data['learning'] = after_run(run.memory_context, key, self.store.session_runs(key), backend=getattr(self.registry, '_backend', None))
                        self._persist(run)
                    except Exception:  # noqa: BLE001 - learning is optional
                        log.warning('Learning after run skipped for run %s', run.data['runId'])
                    try:  # idea 43: a bug fixed in this turn becomes a contract that fails on the old code (background)
                        from ..fix_from_chat import after_turn
                        run.data['fixContract'] = after_turn(
                            run.memory_context.project_path or run.data.get('workspaceRoot'), start=run.data.get('headAtStart'),
                            request=str(run.data.get('taskText') or ''), edited=sorted(run.edited_files),
                            chat=str(run.data.get('sessionId') or ''), run_id=run.data['runId'], root=self.root,
                            app=run.data['app'], models=[run.data.get('model')], provider=str(run.data.get('modelProvider') or ''))
                        self._persist(run)
                    except Exception:  # noqa: BLE001 - optional
                        log.warning('Fix contract skipped for run %s', run.data['runId'])
            finally:
                # Unlike a terminal event, this point is reached only after the
                # worker's provider call and its own finalization have returned.
                # Persist before retirement so another broker cannot infer this
                # from a public state badge or a missing in-memory worker.
                if run.data.get("recoveryPolicy") and run.data.get("state") in ("failed", "interrupted"):
                    run.data["recoveryWorkerFinished"] = True
                    self._persist(run)
                self._retire(run)

    def _finish_memory(self, run: _LiveRun) -> None:
        """Persist the run episode, then refresh the existing optional cue memory."""
        try:
            capture = getattr(run, 'task_capture', None)
            if capture is not None:
                from ..task_memory import get_episode
                identity = capture.finish(run.data, run.edited_files)
                run.data['taskMemoryEpisode'] = identity
                run.data['filesChanged'] = [f['path'] for f in get_episode(identity, root=capture.root)['files']]
                self._persist(run)
        except Exception:  # optional memory must not change the provider's outcome
            log.warning('Task episode capture unavailable for run %s', run.data['runId'])
        if getattr(run, 'memory_context', None) and getattr(run, 'memory_packet', None):
            try:
                from ..memory_intelligence import finish_turn
                run.data['memoryLearning'] = finish_turn(run.memory_context, run.memory_packet, run.data,
                                                        getattr(capture, 'answer', ''),
                                                        answer_complete=capture is not None and len(capture.answer) < 16000)
                self._persist(run)
                from ..task_memory_maintenance import schedule
                schedule(run.memory_context.project_path, 'recall')
            except (OSError, ValueError):
                log.warning('Memory relevance feedback unavailable for run %s', run.data['runId'])
        if capture is not None:
            from ..task_memory_maintenance import schedule
            schedule(capture.root, 'recall')
            schedule(capture.root, 'backfill')
        if not getattr(run, 'memory_context', None) or run.data.get('state') != 'completed' or run.stop_requested:
            return
        try:
            from ..neyvia_memory_tools import capture_outcome
            candidate = capture_outcome(run.memory_context, run.data, backend=getattr(self.registry, '_backend', None))
            if candidate:
                run.data['memoryCandidate'] = candidate
                self._persist(run)
        except (ValueError, OSError):
            log.warning('Verified outcome memory candidate unavailable for run %s', run.data['runId'])
        try:
            from ..project_wall import refresh_map
            refresh_map(run.memory_context, run.data)
        except Exception:
            log.warning('Project map refresh skipped for run %s', run.data['runId'])

    def _on_event(self, run: _LiveRun, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        run.last_output = time.monotonic()
        kind = event.get("type")
        from ..version_loop import confirm_stop_event
        if confirm_stop_event(self, run, event):
            return
        from ..use_count import observe_event as observe_information_use
        observe_information_use(self.root, run, event)
        if (kind in {"item.added", "item.updated", "item.delta"} and run.data.get("handedOver") is True and not run.data.get("receivedAt")
                and (event.get("item") or {}).get("kind") not in ("user", "notice")):
            _Handover(self, run).arrived()
        if kind == "item.delta" or (kind in {"item.added", "item.updated", "item.completed", "item.upsert"}
                                    and (event.get("item") or {}).get("kind") not in ("user", "notice")):
            run.heard = True
        if not run.terminal and kind in {"run.activity", "item.added", "item.updated", "item.delta", "item.completed", "item.upsert"}:
            # Only incoming turn events advance progress; listing and polling never do.
            item_at = (event.get("item") or {}).get("at") if isinstance(event.get("item"), dict) else None
            activity = iso(_epoch(item_at or event.get("at")) or time.time())
            if _sort_key(activity) > _sort_key(run.data.get("lastActivityAt") or run.data.get("startedAt")):
                run.data["lastActivityAt"] = activity
                if time.monotonic() - getattr(run, "activity_saved_at", 0) >= 1:
                    run.activity_saved_at = time.monotonic()
                    self._persist(run)
                    self._publish({"type":"run.activity", "sessionId":run.data.get("sessionId"),
                                   "runId":run.data["runId"], "lastActivityAt":activity})
        if kind == "run.recovery_evidence":
            with self._lock:
                run.data["runtimeRecovery"] = bound_event(jsonable(event.get("recovery") or {}), 16 * 1024)
            self._persist(run)
            return
        if kind == "run.activity":
            return  # the run is working; nothing for clients to show
        if kind == "turn.access":  # for the screen alone: what a run may do, and what a later turn keeps, is its permissionMode
            with self._lock:
                run.data["effectiveMode"] = event.get("mode")
                if run.data.get("accessFrom") == "danger" and event.get("before") is not None:
                    run.data.setdefault("accessBefore", event["before"])  # what Codex goes back to (danger_access.after)
                above = next((live for live in self._live.values() if run.data.get("parentSessionId") and not live.terminal
                              and live.data.get("sessionId") == run.data["parentSessionId"]), None)
            self._persist(run)
            self._publish_run_state(run)
            if above is not None and any(data["runId"] == run.data["runId"] for data in self._wider_helpers(above)):
                self._say_wider(above, [run.data])
            return
        if kind == "steer.taken":
            self.steer_applied(run.data["runId"], event.get("id"))
            return
        if kind == "steer.untaken":
            self._not_taken(run, event.get("messages") or [])
            return
        if kind == "completion.receipt":
            with self._lock:
                run.data["doneStatus"] = event.get("doneStatus")
                run.data["skillReceipts"] = jsonable(event.get("skillReceipts") or {})
                for key in ("proof", "turnLoop", "verifiedOutcome"):  # turn_loop.py: observed proof for the finish card
                    if event.get(key) is not None:
                        run.data[key] = jsonable(event[key])
                run.edited_files.update(str(path) for path in event.get("outputPaths", []) if isinstance(path, str))
                warm_impact(run.edited_files)
            self._persist(run)
            return
        session = event.get("session") if isinstance(event.get("session"), dict) else {}
        self._learn_session(run, event.get("sessionId") or session.get("id"), session.get("title"))
        if kind in {"usage.updated", "usage.baseline"}:
            from ..model_usage import record_run_usage
            with self._lock:
                if not record_run_usage(run, event):
                    return
            self._persist(run)
            self._publish({"type": "usage.updated", "sessionId": run.data.get("sessionId"),
                           "runId": run.data["runId"], "usage": run.data["usage"]})
            return
        if kind == "run.reply":
            # The turn's final reply has fully arrived (finished=True), or the turn went on working after it (False).
            # Written at once, so a service that stops during the after-turn work leaves a row that recover() ends as
            # completed with a note, not as interrupted or failed (18 Nov, robot24).
            with self._lock:
                if run.terminal:
                    return
                if event.get("finished"):
                    run.data["finalReplyAt"] = iso(_epoch(event.get("at")) or time.time())
                elif run.data.pop("finalReplyAt", None) is None:
                    return
            self._persist(run)
            return
        if kind == "run.phase":
            # What a starting native turn is doing (workspace, harness, tools, first model call); shown until its first item.
            phase = event.get("phase") if isinstance(event.get("phase"), dict) else None
            with self._lock:
                if run.terminal or phase is None:
                    return
                run.data["phase"] = bound_event(jsonable(phase), 1024)
                self._publish_run_state(run)
            return
        if kind == "run.waiting":
            # A runtime that retries by itself (native Neyvia chats) reports its capacity wait: the chat shows it
            # as the run's live countdown with its Stop, the same as a wait the broker holds.
            waiting = event.get("waiting") if isinstance(event.get("waiting"), dict) else None
            with self._lock:
                if run.terminal:
                    return
                if waiting:
                    run.data["waiting"] = bound_event(jsonable(waiting), 4 * 1024)
                else:
                    run.data.pop("waiting", None)
                run.data["updatedAt"] = iso(time.time())
                self._publish_run_state(run)
            self._persist(run)
            return
        if kind == "request.behind":
            # A permission asked while another one is in front of the person. It comes up when that one is answered, but
            # what Neyvia answers by itself (a scoped turn, full access, a standing permission) does not wait for them.
            pending = {"kind": "approval", **bound_event(event["pendingRequest"], 32 * 1024)}
            if run.terminal or not pending.get("requestId"):
                return
            with self._lock:
                run.behind.add(str(pending["requestId"]))
            if run.data.get("toolScope"):
                self._scoped_answer(run, pending)
            elif not run.data.get("selfStarted"):
                self._trusted_answer(run, pending)
            return
        if kind == "run.state":
            if event.get("state") == "running" and run.data.get("persistentDeadlineMs") and not run.limit_timer:
                # After reconnect the adapter now owns the exact turn, so an
                # already expired deadline can immediately interrupt it.
                self._arm_persistent_limit(run)
            gate = event.get("optionsGate")
            if isinstance(gate, dict) and gate.get("reason") != "ordinary_turn":
                run.data.update(options=event.get("options"), optionsGate=gate)
            state = event.get("state")
            if state == "interrupted" and event.get("code") == "stopped_with_chat":
                state = "cancelled"  # the person stopped the chat this one works for: their own Stop, no alarm that it failed
            if state in ("waiting_approval", "waiting_input"):
                run.data["recoveryUnsafeWait"] = True
                self._persist(run)
            if state not in _RUN_STATES:
                return
            pending = bound_event(event["pendingRequest"], 32 * 1024) if isinstance(event.get("pendingRequest"), dict) else None
            if pending is not None:
                pending.setdefault("kind", "question" if state == "waiting_input" else "approval")
                pending["requestId"] = str(pending.get("requestId") or pending.get("id") or uuid.uuid4().hex)
            error = str(event["error"])[:2000 if state == "failed" else 500] if event.get("error") else None
            if state == "waiting_approval" and pending is not None and run.data.get("toolScope"):
                self._scoped_answer(run, pending)  # the broker answers a scoped turn's approvals; no card waits for the owner
                return
            if (state == "waiting_approval" and pending is not None and not run.data.get("selfStarted")
                    and self._trusted_answer(run, pending)):  # nobody chose a permission mode for a turn the app started itself
                return  # full access or a standing permission covers it (owner_trust.py); no card waits for Paul
            self._set_state(run, state, error=error, pending=pending, flags=event)
            return
        stamped = dict(event)
        stamped["sessionId"] = (self._normalize_session(run.data["app"], stamped.get("sessionId"))
                                or run.data.get("sessionId"))
        item = stamped.get("item") if isinstance(stamped.get("item"), dict) else None
        if stamped.get("type") == "item.delta" and stamped.get("itemId") and stamped.get("itemId") == getattr(run, "reply_item", None):
            run.last_reply = tail(getattr(run, "last_reply", "") + str(stamped.get("textDelta") or ""), 2000)
        # Bind the completion notice to this turn's own reply before a follow-up can change the saved transcript.
        if kind == "item.delta" and run.reply_id and stamped.get("itemId") == run.reply_id:
            delta = str(stamped.get("textDelta") or "")
            if delta and "firstAssistantDeltaMs" not in run.data:
                started = _epoch(run.data.get("startedAt"))
                if started is not None:
                    # Broker receipt time of the first streaming assistant text.
                    # Normal run persistence saves it without an extra write on Send.
                    run.data["firstAssistantDeltaMs"] = max(0, round((time.time() - started) * 1000))
            run.reply_text = tail(run.reply_text + delta, 4000)
        reply = item is not None and item.get("kind") == "assistant" and not (item.get("data") or {}).get("sentFiles")
        if reply:
            run.reply_id = item.get("id")
            run.reply_text = tail((item.get("data") or {}).get("text"), 4000)
        if item is not None:
            item = jsonable(item)
            if reply and isinstance(item.get("data"), dict):
                # What the turn ended on (a job's watch reads it). Claude streams it: the item starts empty.
                if stamped.get("type") == "item.added" or item.get("id") == getattr(run, "reply_item", None):
                    run.reply_item, run.last_reply = item.get("id"), tail(item["data"].get("text"), 2000)
            with self._lock:
                from .work_board import edited_paths
                paths = [] if run.terminal else edited_paths(item, run.cwd)
                if paths:
                    run.edited_files.update(paths)
                    warm_impact(paths)
            if paths:
                # The board of files at work has a lock of its own, shared with every program of this PC: waiting for it
                # while holding the broker's lock kept all chats waiting, new ones too.
                from ..neyvia_awareness import claim, release
                try:
                    record = claim(self.root, {"agent": APP_LABELS[run.data["app"]],
                        "chat": run.data.get("sessionId") or run.data["runId"], "app": run.data["app"], "runId": run.data["runId"],
                        "files": paths[:100], "intent": run.intent})
                except Exception as exc:  # noqa: BLE001
                    # The board is busy, full or cannot be written, or another chat holds one of these files. The edit is under
                    # way all the same: the person sees it, and the scope check below still judges it.
                    log.warning("no claim for an edit of run %s: %s", run.data["runId"], exc)
                else:
                    with self._lock:
                        ended = run.terminal
                        if not ended:
                            run.work_claim_ids.add(record["claim"]["id"])
                    if ended:  # the turn ended meanwhile and gave its claims back
                        try:
                            release(self.root, {"id": record["claim"]["id"]})
                        except (ValueError, OSError):
                            pass  # the ended run expires it
            with self._lock:
                breach = None
                if run.data.get("toolScope") and not run.terminal:
                    from .tool_scope import judge_item
                    breach = judge_item(run.data["app"], run.data["toolScope"], item, paths)
            if breach:
                self._scope_breach(run, breach, item)
            # Compaction is explicit provider data, never inferred from usage.
            from ..connected_recall import boundary_key, completed_compaction
            boundary = boundary_key(item)
            if boundary:
                completed_compaction(self.root, stamped.get('sessionId'), run.cwd, boundary)
            self._tidy_item(str(stamped.get("sessionId") or ""), item, TOOL_OUTPUT_FULL_CHARS)
            # Compare the visible text after stripping per-turn provider context.
            # Otherwise a clock-prefixed retry is mistaken for another user message.
            if run.capacity_attempts and item.get("kind") == "user" and isinstance(item.get("data"), dict):
                from ..model_capacity import CONTINUE_TEXT
                if item["data"].get("text") == CONTINUE_TEXT:
                    item["data"]["capacityContinue"] = True  # Neyvia's own continuation, not something the person typed
            if item.get("kind") == "user" and isinstance(item.get("data"), dict) and item["data"].get("text") == RESUME_NOTE:
                item["data"]["restartContinue"] = True  # Neyvia continued a turn that was cut off
            from .authors import bind_event as bind_author
            bind_author(self.root, run.data["runId"], stamped.get("sessionId"), item,
                        reading=run.data.get("turnReading"))
            stamped["item"] = item
            if isinstance(item.get("seq"), int) and stamped.get("sessionId"):
                with self._lock:
                    self._remember_seq(stamped["sessionId"], item["seq"])
        self._publish(stamped)
        from ..trajectory_judge import observe as observe_judge
        observe_judge(self.root, self, run, stamped)

    # -- tool scopes (tool_scope.py) ------------------------------------------------------

    def _scope_note(self, run: _LiveRun, row: dict[str, Any]) -> None:
        with self._lock:
            run.data["toolScope"]["refusals"] = [*run.data["toolScope"].get("refusals", []), row][-50:]
            run.data["updatedAt"] = iso(time.time())
            self._publish_run_state(run)
        self._persist(run)

    def _scoped_answer(self, run: _LiveRun, pending: dict[str, Any]) -> None:
        """Answer one approval request of a scoped turn: a read is allowed, anything else is denied with a plain reason
        the agent reads (Claude Code and Codex pass it on) and the run record keeps for the chat."""
        from .tool_scope import judge_request
        request_id = pending["requestId"]
        with self._lock:
            if request_id in run.answered:
                return
            run.answered.add(request_id)
        decision, reason, refusal = judge_request(run.data["app"], run.data["toolScope"], pending)
        if refusal:
            self._scope_note(run, {"requestId": request_id, "tool": str(pending.get("tool") or pending.get("method") or "")[:200],
                                   "what": shown(str(pending.get("title") or "")[:300]), "reason": reason, "at": iso(time.time())})

        def send_answer() -> None:
            try:
                bounded(lambda: run.adapter.answer(run.data["runId"], request_id,
                                                   {"decision": decision, "answers": {}, "reason": reason}), 15, "answer")
            except Exception as exc:  # noqa: BLE001 - an approval the broker cannot answer must not stay open: end the turn
                self._scope_breach(run, "Stopped: this look-only Autopilot step asked to " + shown(str(pending.get("title") or "use a tool")[:200])
                                   + " and the app could not take the broker's answer (" + describe(exc)[:200] + "). The turn was ended.", None)

        threading.Thread(target=send_answer, daemon=True, name=f"scoped-answer-{request_id[:40]}").start()

    def _trusted_answer(self, run: _LiveRun, pending: dict[str, Any]) -> bool:
        """Answer an approval card Paul's trust already covers (owner_trust.decide): routine work in a full-access turn,
        a kind he approved twice in this project, or a read-only turn's 'leave plan mode?'. True when answered here.
        Anything on owner_trust.STILL_ASKS, and every question, still reaches him."""
        from ..agent_starts import card_verdict
        from ..owner_trust import decide
        try:
            from ..danger_access import mode_now
            verdict = card_verdict(self.root, run.data.get("app"), pending) or decide(self.root, permission_mode=mode_now(self.root, run.data), cwd=run.cwd or pending.get("cwd"),
                             pending=pending, subject=str(run.data.get("sessionId") or ""),
                             plan_approved=run.data.get("planApproved") is True)
        except Exception:  # noqa: BLE001 - when Neyvia cannot judge, Paul sees the card as before
            log.exception("owner trust could not judge approval %s", pending.get("requestId"))
            return False
        if verdict is None:
            return False
        request_id = pending["requestId"]
        if verdict["decision"] == "deny":
            from ..agent_maturity import record_refusal
            record_refusal(self.root, run.data, request_id, verdict["reason"])
        with self._lock:
            if request_id in run.answered:
                return True
            run.answered.add(request_id)
            note = {"requestId": request_id, "what": shown(str(pending.get("title") or pending.get("command") or "")[:300]),
                    "decision": verdict["decision"], "basis": verdict["basis"], "reason": verdict["reason"],
                    **({"ruleId": verdict["ruleId"]} if verdict.get("ruleId") else {}), "at": iso(time.time())}
            run.data["trustedAnswers"] = [*run.data.get("trustedAnswers", []), note][-50:]
            run.data["updatedAt"] = iso(time.time())
            self._publish_run_state(run)
        self._persist(run)

        def send_answer() -> None:
            try:
                bounded(lambda: run.adapter.answer(run.data["runId"], request_id,
                                                   {"decision": verdict["decision"], "answers": {}, "reason": verdict["reason"]}), 15, "answer")
            except Exception:  # noqa: BLE001 - the app would not take Neyvia's answer: show Paul the card instead
                log.exception("trusted answer failed for %s; showing the card", request_id)
                with self._lock:
                    run.answered.discard(request_id)
                    waiting = run.data.get("pendingRequest") or {}
                    if run.terminal or waiting.get("requestId", request_id) != request_id:
                        return  # over, or behind another card: it comes up after that one
                self._set_state(run, "waiting_approval", pending=pending)

        threading.Thread(target=send_answer, daemon=True, name=f"trusted-answer-{request_id[:40]}").start()
        return True

    def _scope_breach(self, run: _LiveRun, reason: str, item: dict[str, Any] | None) -> None:
        """The provider ran a tool outside its scope (it ignored its read-only setup): record it, end the turn, fail it."""
        if getattr(run, "scope_error", None):
            return
        run.scope_error = reason
        data = (item or {}).get("data") if isinstance((item or {}).get("data"), dict) else {}
        self._scope_note(run, {"requestId": None, "tool": str(data.get("name") or data.get("tool") or "")[:200],
                               "what": shown(str(data.get("title") or "")[:300]), "reason": reason, "breach": True, "at": iso(time.time())})
        run.stop_requested = True

        def interrupt() -> None:
            try:
                bounded(lambda: run.adapter.interrupt(run.data["runId"]), 15, "stop")
            except Exception:  # noqa: BLE001 - the run still ends failed with the reason when the adapter returns
                log.warning("could not interrupt scoped run %s after a breach", run.data["runId"])

        threading.Thread(target=interrupt, daemon=True, name=f"scope-breach-{run.data['runId'][:40]}").start()

    # -- control --------------------------------------------------------------------------

    def asked_behind(self, run_id: str) -> set[str]:
        """The approvals of a run that came while another one waited: such a card in front says nothing about whether the
        agent still works on what the person answered before it."""
        with self._lock:
            live = self._live.get(run_id)
            return set(live.behind) if live is not None else set()

    def _active_live(self, run_id: str) -> _LiveRun | None:
        self.recover(run_id=run_id)
        with self._lock:
            return self._live.get(run_id)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def stop(self, run_id: str, *, pause: bool = False) -> dict[str, Any]:
        """Stop a run. ``pause``: Paul's Pause, the same stop recorded as paused, so the chat offers Resume (a message
        that continues from where the agent was) instead of reading as cancelled work."""
        record = self.get_run(str(run_id or ""))
        from ..version_loop import request_stop_first
        request_stop_first(self._live.get(record["runId"]), pause=pause)
        from ..chat_work_recovery import stop_owned_lineage
        try:
            stop_owned_lineage(self, self.store.run_binding(record['runId']) or {})
        except Exception:
            log.exception('Plan lineage stop needs reconciliation; stopping this exact run now')
        live = self._active_live(record["runId"])
        if live is None and record["state"] in ACTIVE_STATES:
            # It waits to begin again after a restart (begin_waiting): stopped by the person, it does not.
            from ..version_loop import stop_notice
            if self.store.stop_waiting(record["runId"], stop_notice(None, pause, False), pause=pause):
                stopped = self.get_run(record["runId"])
                self._publish({"type": "run.state", "sessionId": stopped.get("sessionId"), "runId": stopped["runId"],
                               "state": stopped["state"], "pendingRequest": None, "error": stopped["error"],
                               "personStop": "pause" if pause else "stop"})
                self._invalidate_lists()
                return stopped
            live = self._active_live(record["runId"])
        if record["state"] not in ACTIVE_STATES or live is None:
            self.store.revoke_terminal_recovery(record["runId"])
            self.store.mark_owner_stop(record["runId"])
            self._stop_again(record["runId"])
            return self.get_run(record["runId"])
        live.stop_requested = True
        live.data["stopSource"] = "person"
        with self._lock:
            invoked = live.data.get("adapterStarted", True) or live.at_work > 0
            if live.at_work:
                live.stopped_at = time.monotonic()
                self._stopping[record["runId"]] = live
            elif invoked:  # between two steps of the turn: no program works on it, and none starts any more
                live.data["stopConfirmedAt"] = time.time()
        if pause and not live.data.get("paused"):
            live.data["paused"] = True
            live.data["pausedAt"] = time.time()
        # A terminal transition can only happen once. A dead worker must be abandoned
        # while it is still live, before the generic cancellation retires its run.
        dispatched = invoked and not getattr(live, "held_by", None)
        status = self._agent_status(live) if dispatched else None
        if status and status.get("alive") is False and not status.get("finalizing"):
            self._end_agentless(live, status, stopped=True)
            return self.get_run(record["runId"])
        if not self._set_state(live, "cancelled"):
            # It ended by itself at this very moment. The thread that ended it still has to save that: a run let go before
            # then reads as cut off by a restart, and Neyvia would send the chat a message to go on.
            with self._lock:
                paused = live.data["state"] != "cancelled" and live.data.pop("paused", None)  # nothing is left to resume
            if paused:
                self._persist(live)
                self._publish_run_state(live)
            return self.get_run(record["runId"])
        self._retire(live)
        if not dispatched:
            return self.get_run(record["runId"])  # still waiting for the other app: nothing was sent, so nothing to interrupt
        self._interrupt(live)
        return self.get_run(record["runId"])

    def _interrupt(self, live: _LiveRun) -> None:
        try:
            bounded(lambda: live.adapter.interrupt(live.data["runId"]), 15, "stop")
        except Exception as exc:  # noqa: BLE001
            from ..version_loop import stop_notice
            with self._lock:
                if live.data.get("stopConfirmedAt") or live.data["state"] != "cancelled":
                    return
                live.data["error"] = stop_notice(live, bool(live.data.get("paused")), True).rstrip(".") + ": " + describe(exc)
            self._persist(live)
            self._publish_run_state(live)

    def _stop_again(self, run_id: str) -> None:
        """Another Stop for a turn that was stopped, while it is not certain that its program ended: try again, harder. Only
        what Neyvia itself started for this turn is ended (the adapter's own run, or the program its row names)."""
        with self._lock:
            live = self._stopping.get(run_id)
            inside = live is not None and live.at_work > 0
        if live is None and (kept := self.store.stopped_before(run_id)):  # an earlier Neyvia stopped it and then ended
            try:
                live = _LiveRun(kept, self._adapter(kept["app"]), kept.get("kind", "turn"))
            except ConnectedError:
                return  # that app is not there now: the stop stays unproven, and says so
            live.stop_requested = live.terminal = True
        if live is None or inside and time.monotonic() - live.stopped_at < STOP_AGAIN_SECONDS:
            return  # a double click is one Stop: the program still gets its moment to end in good order
        self._interrupt(live)
        if inside:
            return  # its worker says when the program is gone (_working)
        left = getattr(live.adapter, "stop_left", None)
        try:
            if live.data.get("handedOver") is False:  # it never got the message, so only its program can be left
                gone = not self._stop_left_agents([live.data])
            else:
                gone = (bounded(lambda: left(dict(live.data)), 15, "stop") is True if callable(left)
                        else bool(live.data.get("cliProcess")) and not self._stop_left_agents([live.data]))
        except Exception:  # noqa: BLE001 - it stays unproven, and says so
            log.warning("run %s: its stop could not be confirmed this time either", run_id, exc_info=True)
            return
        if gone:
            with self._lock:
                self._stopping.pop(run_id, None)
                live.data.pop("stopUnproven", None)
            from ..version_loop import stop_is_confirmed
            stop_is_confirmed(self, live)

    @staticmethod
    def _with_correction(message: str, correction: str) -> str:
        return message + "\n\nCorrection before start:" + ("\n" + correction if correction else "")

    def _fold_before_start(self, live: _LiveRun, message: str, images: list[dict[str, Any]], sent: str) -> dict[str, Any] | None:
        """A turn not handed to its app yet (waiting for room, or for another app to let go of the chat) takes a
        correction into its first message instead of refusing it (7 Dec): nothing was sent, so nothing is lost or
        delivered twice. None once the worker has sealed the first message; the steer then waits for the app."""
        with self._lock:
            pending = getattr(live, "pre_start", None)
            if not isinstance(pending, list) or live.data.get("adapterStarted", True) is not False:
                return None
            if self._stop.is_set() or live.stop_requested or live.terminal:
                raise ConnectedError("run_not_active", "That turn stopped before your message could be sent.", 409)
            queued = [*((live.data.get("startOptions") or {}).get("images") or []), *(i for _, extra in pending for i in extra), *images]
            if len(queued) > MAX_IMAGES:
                raise ConnectedError("too_many_images", f"Attach at most {MAX_IMAGES} images.", 413)
            if sum(len(image.get("data") or "") for image in queued) > MAX_IMAGES_TOTAL_CHARS:
                raise ConnectedError("image_too_large", "The attached images are too large together.", 413)
            first = str(live.data.get("taskText") or "")
            for text, _ in [*pending, (sent, images)]:
                first = self._with_correction(first, text)
            if len(first) > MAX_MESSAGE_CHARS:
                raise ConnectedError("invalid_message", f"With this correction the turn's message would pass {MAX_MESSAGE_CHARS:,} characters. It was not added.")
            pending.append((sent, images))
            at = iso(time.time())
            # taskText stays the admitted message: plan dispatch checks and recovery compare it exactly.
            live.data.setdefault("correctionsBeforeStart", []).append({"at": at, "text": message, "images": len(images),
                                                                             **({"sent": sent} if sent != message else {})})
            acknowledgement = live.data["lastSteer"] = {"at": at, "delivery": "queued", "beforeStart": True}
            session_id = live.data.get("sessionId")
        self._publish({"type": "run.steered", "sessionId": session_id, "runId": live.data["runId"], "lastSteer": dict(acknowledgement)})
        try:
            self._persist(live)
        except Exception:
            with self._lock:
                acknowledgement["persistence"] = "failed"
            log.exception("correction folded into the queued turn but its local record could not be saved")
        with self._lock:
            return public_run(json.loads(json.dumps(live.data)))

    def _seal_pre_start(self, run: _LiveRun, message: str, options: TurnOptions) -> tuple[str, TurnOptions]:
        """The turn is about to reach its app: fold in, once, the corrections steered in before it started. Later
        steers take the normal path and wait for the app's input."""
        with self._lock:
            folded, run.pre_start = getattr(run, "pre_start", None) or [], None
            if not folded:
                return message, options
            # What another chat or a program steered in stands behind a line that names its writer (turn_clock.with_writer).
            run.words = "\n\n".join([message, *(text for text, _ in folded if not text.startswith("<neyvia-continuity>"))])
            for text, _ in folded:
                message = self._with_correction(message, text)
                if getattr(run, 'second_look_review', None):
                    run.second_look_review.requests.append(text)
            acknowledgement = run.data["lastSteer"] = {"at": iso(time.time()), "delivery": "accepted", "beforeStart": True}
            session_id = run.data.get("sessionId")
        images = [image for _, extra in folded for image in extra]
        if images:
            options = dataclasses.replace(options, images=[*options.images, *images])
        from .authors import admit as admit_author
        try:  # the provider shows the folded text as one user message: attribute that text to this turn's author
            admit_author(self.root, run.data["runId"] + ":before-start", run.data["runId"], session_id, message, options.author,
                         options.sender_identity, options.sender_channel, options.sender_name)
        except Exception:  # noqa: BLE001 - attribution only; the turn still carries the correction
            log.exception("could not record who wrote the folded first message of run %s", run.data["runId"])
        self._publish({"type": "run.steered", "sessionId": session_id, "runId": run.data["runId"], "lastSteer": dict(acknowledgement)})
        self._persist(run)
        return message, options

    def _not_while_waiting(self, live: _LiveRun) -> None:
        """Between two tries of a busy model or a used-up plan no program runs that could take a message."""
        with self._lock:
            hold, waiting = live.capacity_wait, dict(live.data.get("waiting") or {})
        left = (_epoch(waiting.get("since")) or 0) + float(waiting.get("retryInSeconds") or 0) - time.time()
        if hold is None or waiting.get("reason") != "capacity" or left < 30:
            return  # it goes on in a moment, and takes the message then
        minutes = round(left / 60)
        hours = f"{minutes // 60} hour{'s' if minutes // 60 > 1 else ''}" + (f" {minutes % 60} min" if minutes % 60 else "")
        about = "a minute" if minutes <= 1 else f"{minutes} minutes" if minutes < 60 else hours
        why = "The usage limit is used up" if waiting.get("resetsAt") else "The model is busy"
        raise ConnectedError("not_supported", f"{why}, so this chat waits and goes on by itself in about {about}. Your message was "
                             "not sent. Send it after that, or stop the wait first.", 409, retryInSeconds=round(left))

    def _wait_for_steer_input(self, live: _LiveRun, timeout: float = 30) -> None:
        """Hold an early correction until the provider has its input, without claiming delivery.

        Readiness is an optional, nonblocking adapter observation. Never retry a steer:
        a pipe/RPC failure after sending can leave delivery uncertain.
        """
        ready = getattr(live.adapter, "steer_ready", None)
        if not callable(ready):
            return
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                if self._stop.is_set() or live.stop_requested or live.terminal:
                    raise ConnectedError("run_not_active", "That turn stopped before your message could be sent.", 409)
            if ready(live.data["runId"]):
                return
            if time.monotonic() >= deadline:
                raise ConnectedError("turn_not_ready", "The app has not opened this turn's input yet. Your message was not sent. Try again in a moment.", 409)
            self._stop.wait(0.02)

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def steer(self, run_id: str, message: Any, options: Any = None, *, sender=None) -> dict[str, Any]:
        """Add a message to the turn that is running, for apps that can take one."""
        record = self.get_run(str(run_id or ""))
        live = self._active_live(record["runId"])
        if live is None or record["state"] not in ACTIVE_STATES:
            raise ConnectedError("run_not_active", "That turn is not running any more.", 409)
        hook = getattr(live.adapter, "steer", None)
        pre_start = isinstance(getattr(live, "pre_start", None), list) and live.data.get("adapterStarted", True) is False
        # A turn that has not reached its app yet (waiting for room, or held while another app keeps the chat) takes the
        # correction into its first message whatever the app can do mid-turn: nothing was sent yet (8 Dec: a held turn
        # has canSteer false, so a message to it was refused "cannot take a message mid-step").
        if not pre_start and (not record["canSteer"] or not callable(hook)):
            raise ConnectedError("not_supported", f"{APP_LABELS[record['app']]} cannot take a message into a running turn.", 409)
        message = self._with_files(message, options)
        turn_options = self._known_access(record["app"], live.adapter, self._turn_options(options, sender=sender))
        images = turn_options.images
        if not isinstance(message, str) or (not message.strip() and not images) or len(message) > MAX_MESSAGE_CHARS:
            raise ConnectedError("invalid_message", f"Send a message between 1 and {MAX_MESSAGE_CHARS:,} characters.")
        from ..turn_clock import with_writer
        sent = with_writer(message, turn_options.author, turn_options.sender_identity)
        folded = self._fold_before_start(live, message, images, with_writer(
            message, turn_options.author, turn_options.sender_identity, around=live.data.get("taskAuthor")))
        if folded is not None:
            folded["feedback"] = record.get("feedback")
            return folded
        if not record["canSteer"] or not callable(hook):
            raise ConnectedError("not_supported", f"{APP_LABELS[record['app']]} cannot take a message into a running turn.", 409)
        self._not_while_waiting(live)
        from ..danger_access import after, label, over
        if over(self.root, live.data) and not live.data.get("accessNarrowed"):
            raise ConnectedError("not_supported", "This turn still works with the full access from Danger mode, which is off now, so your message "
                                 "was not put into it. Send it once the turn has ended, or stop the turn and send: the chat then has "
                                 f"{label(record['app'], after(record['app'], live.data))} again.", 409)
        self._wait_for_steer_input(live)
        # A new chat can acquire its provider identity during the wait. Use it
        # for attribution and run.steered subscribers, not the admission snapshot.
        with self._lock:
            record["sessionId"] = live.data.get("sessionId")
        from .authors import admit as admit_author, discard as discard_author
        receipt = f"{record['runId']}:steer:{uuid.uuid4().hex}"
        admit_author(self.root, receipt, record["runId"], record["sessionId"], message, turn_options.author, turn_options.sender_identity, turn_options.sender_channel, turn_options.sender_name)
        kept = self._keep_steer(live, receipt, message) if turn_options.author == "person" else None
        entry = {"at": iso(time.time()), "text": message, "sent": sent, "images": images, "receipt": receipt, "sender": turn_options}
        with self._lock:
            live.steers.append(entry)
        try:
            adapter_ack = bounded(lambda: hook(record["runId"], sent, images) if images else hook(record["runId"], sent), 45, "steer")
        except Exception as exc:  # noqa: BLE001
            discard_author(self.root, receipt)
            if kept is not None:
                self._drop_steer(live, kept)
            refusal = as_connected(exc, "steer_failed", "The app could not take that message:")
            if refusal.code != "adapter_timeout":  # else the app may have it all the same
                with self._lock:
                    if entry in live.steers:
                        live.steers.remove(entry)
            raise refusal from exc
        if getattr(live, 'second_look_review', None):
            live.second_look_review.requests.append(message)
        # Distinguish the SDK runtime's queue from a provider's live acceptance.
        # Both require a real adapter acknowledgement, never an optimistic bubble.
        delivered = time.time()
        from .authors import confirm_steer
        delivery = "queued" if isinstance(adapter_ack, dict) and adapter_ack.get("delivery") == "queued" else "accepted"
        acknowledgement = {"at": iso(delivered), "delivery": delivery}
        if isinstance(adapter_ack, dict) and adapter_ack.get("id"):
            acknowledgement["id"] = adapter_ack["id"]
        with self._lock:
            previous = live.data.get("lastSteer") or {}
            if acknowledgement.get("id") and previous.get("id") == acknowledgement["id"] and previous.get("delivery") == "accepted":
                acknowledgement = previous
            elif acknowledgement.get("id") in live.steers_taken:
                acknowledgement["delivery"] = "accepted"  # its agent began on it before this answer came back
            live.data["lastSteer"] = acknowledgement
        # A correction changes its delivery receipt, not the run's state. Do
        # not trigger state-change dashboard writes on this interactive path.
        # Admission/provenance is committed and the runtime has acknowledged
        # the message. A later local write failure cannot undo that admission or
        # turn it into a refusal that invites a duplicate resend.
        self._publish({"type": "run.steered", "sessionId": record["sessionId"], "runId": record["runId"],
                       "lastSteer": acknowledgement})
        def receipt_failed():
            with self._lock:
                acknowledgement["persistence"] = "failed"
            log.exception("steer acknowledged by runtime but its local receipt could not be saved")
        try:
            confirm_steer(self.root, receipt, delivered)
        except Exception:
            receipt_failed()
        try:
            self._persist(live)
        except Exception:
            receipt_failed()
        with self._lock:
            result = public_run(json.loads(json.dumps(live.data)))
        # Reuse the feedback already read at admission; another disk read must
        # not turn an accepted correction into an error either.
        result["feedback"] = record.get("feedback")
        if result["lastSteer"].get("persistence") == "failed":
            self._publish({"type": "run.steered", "sessionId": record["sessionId"], "runId": record["runId"],
                           "lastSteer": result["lastSteer"]})
        return result

    def _keep_steer(self, live: _LiveRun, receipt: str, message: str) -> dict[str, Any]:
        """Write down what the person sends into the turn before the agent gets it. The agent notes it in its own chat only
        when it takes it in: a computer that stops before that used to lose the words (_with_undelivered shows them)."""
        row = {"id": receipt, "at": iso(time.time()), "text": message}
        with self._lock:
            live.data["steers"] = [*(live.data.get("steers") or []), row][-MOST_STEERS:]
        try:
            self._persist(live)
        except Exception:  # noqa: BLE001 - a full disk does not keep a correction back; the receipt says it was not saved
            log.exception("a message into run %s could not be saved before it was sent", live.data["runId"])
        return row

    def _drop_steer(self, live: _LiveRun, row: dict[str, Any]) -> None:
        """The agent did not take it and the person was told so: they still have the words."""
        with self._lock:
            live.data["steers"] = [other for other in live.data.get("steers") or [] if other["id"] != row["id"]]
        try:
            self._persist(live)
        except Exception:  # noqa: BLE001 - at worst it is shown once more as not delivered, which is true
            log.exception("a message that run %s refused could not be taken out of its record", live.data["runId"])

    def steer_applied(self, run_id: str, message_id: str | None = None) -> None:
        """A queued correction reached the model's next step: update the receipt the chat shows (9 Nov: native
        chats only ever showed "Queued for the next model step", although the agent had taken the message)."""
        acknowledgement = {"at": iso(time.time()), "delivery": "accepted"}
        if message_id:
            acknowledgement["id"] = message_id
        with self._lock:
            live = self._live.get(str(run_id or ""))
            if live is None:
                return
            if message_id:
                live.steers_taken.add(message_id)
            current = live.data.get("lastSteer") or {}
            if not message_id or not current.get("id") or current.get("id") == message_id:
                live.data["lastSteer"] = acknowledgement
            latest = dict(live.data.get("lastSteer") or acknowledgement)
            session_id = live.data.get("sessionId")
        self._publish({"type": "run.steered", "sessionId": session_id, "runId": run_id, "lastSteer": latest, "steer": acknowledgement})

    def _not_taken(self, run: _LiveRun, messages: list[dict[str, Any]]) -> None:
        """A turn ends, and its agent never began on these messages that were sent into it. Each goes out once more as the
        chat's next message. After the person's Stop or Pause, or when the turn's own message did not arrive either,
        theirs do not go out by themselves: the chat shows them as not delivered, and Resume brings them along."""
        from ..agents_message import _delivery_key, send_next
        from .authors import Sender, discard as discard_author
        stopped = run.stop_requested and run.data.get("stopSource") == "person"
        for message in messages:
            with self._lock:
                entry = next((row for row in reversed(run.steers) if row["sent"].strip() == str(message.get("text") or "").strip()), None)
                if entry is None:
                    log.error("run %s ended without message %s, which nobody here sent", run.data["runId"], message.get("id"))
                    continue
                run.steers.remove(entry)
                options, session_id = entry["sender"], run.data.get("sessionId")
                kept = {"id": message.get("id"), "at": entry["at"], "text": entry["text"], "images": len(entry["images"]),
                        "author": options.author}
                sender = Sender(options.author, options.sender_identity, options.sender_channel, options.sender_name)
                # The person's addition to a message that did not arrive either makes no sense alone: it stays beside it.
                alone = options.author == "person" and (never_sent(run.data) or unconfirmed(run.data))
                goes_on = not stopped and not alone and not run.data.get("toolScope") and bool(session_id)
                if goes_on:
                    kept["next"] = _delivery_key(sender, message.get("id"))
                run.data["notTaken"] = [*(run.data.get("notTaken") or []), kept]
                # The note from before it was sent (_keep_steer) is for a turn that never ends in order: not shown twice.
                run.data["steers"] = [row for row in run.data.get("steers") or [] if row["id"] != entry["receipt"]]
            self._persist(run)  # from here on the words are kept, whatever comes next
            try:
                discard_author(self.root, entry["receipt"], pending_only=True)
            except Exception:  # noqa: BLE001 - attribution only
                log.exception("could not take back who wrote message %s", message.get("id"))
            if not goes_on:
                if options.author == "person":
                    self._publish({"type": "item.added", "sessionId": session_id, "item": {
                        "id": "undelivered-" + str(message.get("id")), "seq": message.get("seq") or 1, "kind": "user", "at": entry["at"],
                        "data": {"text": entry["text"], "attachments": [], "notDelivered": True,
                                 **({"missingImages": kept["images"]} if kept["images"] else {})}}})
                continue
            chosen = None
            if options.author == "person":  # as it was sent: with the settings of the turn it was meant for
                # Without a choice of its own it gets what the chat has by then (_kept_mode, _within_parent), as every message does.
                started = {**(run.data.get("startOptions") or {}), "permissionMode": options.permission_mode}
                chosen = {key: started[key] for key in ("model", "effort", "permissionMode", "transport") if started.get(key)}
                if entry["images"]:
                    chosen["images"] = entry["images"]
            elif entry["images"]:
                chosen = {"images": entry["images"]}
            try:
                send_next(self, session_id, run.data["runId"], entry["text"], options=chosen, request_id=message.get("id"), sender=sender)
            except Exception:  # noqa: BLE001 - the chat still shows it as not delivered
                log.exception("message %s could not be kept for the next turn", message.get("id"))

    @_proofs.checked_result(lambda args, kwargs, result: _proofs.check_run_record(result))
    def answer(self, run_id: str, request_id: str, response: Any, session_id: str | None = None, *,
               by_owner: bool = True) -> dict[str, Any]:
        # by_owner=False: Neyvia answered while Paul was away (waiting_agents). It never becomes standing permission
        # and is never counted as Paul refusing an action.
        record = self.get_run(str(run_id)) if run_id else None
        if record and session_id and record.get("sessionId") != session_id:
            raise ConnectedError("request_not_pending", "This question belongs to a different chat.", 409)
        if record and record.get("state") in TERMINAL_STATES:
            previous = self._stored_question(record.get("sessionId"), request_id)
            # A question Neyvia asked for an agent told to end its turn (acrossTurns) is answered after its run ended:
            # the stored answer resumes the chat (11 Dec: Approve on the browser's Send card said the run had ended).
            waits = bool(previous and previous.get("acrossTurns") and previous.get("status") == "pending")
            # Older native chats can still have a question in the project's store. The adapter checks
            # the conversation binding, the latest user turn and whether the question is still waiting.
            if previous is None and record.get("sessionId") and request_id:
                sid = record["sessionId"]
                native = parse_session_id(sid)
                if native and native[0] == "neyvia":
                    self._host_check(sid)
                    adapter = self._adapter("neyvia")
                    hook = getattr(adapter, "pending_request", None)
                    card = self._shared_pending_request(adapter, sid, hook) if callable(hook) else None
                    waits = bool(isinstance(card, dict) and card.get("kind") == "question"
                                 and card.get("acrossTurns") is True and card.get("requestId") == request_id)
            if not waits and (not previous or previous.get("status") != "answered"
                              or previous.get("answeredDuringRunId") != record["runId"]):
                raise ConnectedError("request_not_pending", "The run that asked has ended.", 409)
        live = self._active_live(record["runId"]) if record else None
        pending = record.get("pendingRequest") if record else None
        if live is None or not isinstance(pending, dict) or pending.get("requestId") != request_id:
            stored = self._answer_stored(session_id or (record or {}).get("sessionId"), request_id, response)
            if stored is not None:
                return stored
            raise ConnectedError("request_not_pending", "This request is no longer waiting. Refresh the session to see its current state.", 409)
        if isinstance(live.asked, dict) and live.asked.get("requestId") == request_id:
            pending = live.asked  # the card's text is written out for reading; what is judged and answered is the request itself
        if not isinstance(response, dict) or response.get("decision") not in ("approve", "deny", "cancel"):
            raise ConnectedError("invalid_response", "Choose approve, deny or cancel.")
        choices = pending.get("choices")
        if (response["decision"] != "cancel" and isinstance(choices, list) and choices
                and all(isinstance(choice, str) for choice in choices) and response["decision"] not in choices):
            raise ConnectedError("invalid_response", "That choice is not available for this request.")
        answers = response.get("answers") if isinstance(response.get("answers"), dict) else {}
        clean = {"decision": response["decision"], "answers": {str(key)[:200]: str(value)[:20_000] for key, value in list(answers.items())[:50]}}
        clean["answers"] = answers_as_asked(pending, clean["answers"])
        if clean["decision"] == "approve" and pending.get("kind") == "approval":
            from ..permission_scopes import approval_refusal
            reason = approval_refusal(self.root, live.cwd or self.root, str(record.get("sessionId") or ""), pending)
            if reason:
                raise ConnectedError("permission_scope_refused", reason, 403)
        with self._lock:
            if request_id in live.answered:
                raise ConnectedError("request_already_answered", "This request already has an answer.", 409)
            live.answered.add(request_id)
        try:
            bounded(lambda: live.adapter.answer(record["runId"], request_id, clean), 15, "answer")
        except Exception as exc:
            with self._lock:
                live.answered.discard(request_id)
            raise as_connected(exc, "answer_failed", "The app could not take that answer:") from exc
        with self._lock:
            current = live.data.get("pendingRequest")
            if not live.terminal and isinstance(current, dict) and current.get("requestId") == request_id:
                live.data.update(state="running", pendingRequest=None, updatedAt=iso(time.time()))
                self._publish_run_state(live)
                changed = True
            else:
                changed = False
        from .answers import record_answer
        if by_owner and clean["decision"] == "deny" and pending.get("kind") == "approval":
            from ..agent_maturity import record_refusal
            record_refusal(self.root, record, request_id, "Owner refused an action in this task")
        try:
            record_answer(self.root, record.get("sessionId"), {**pending, "runId": record["runId"]}, clean if by_owner else
                          {**clean, "answeredBy": "neyvia", "settledBecause": str(response.get("settledBecause") or response.get("reason") or "")})
        except (OSError, ValueError):
            log.exception("Answer delivered but its display receipt could not be saved")
        if pending.get("kind") == "approval" and not live.data.get("toolScope") and by_owner:
            # Paul's second approval of the same kind of action in this project becomes standing permission there.
            from ..owner_trust import record_approval
            try:
                learned = record_approval(self.root, live.cwd or pending.get("cwd"), pending,
                                          session_id=str(record.get("sessionId") or ""), decision=clean["decision"])
            except (OSError, ValueError):
                learned = None
                log.exception("Approval delivered but could not be remembered for standing permission")
            if learned:
                with self._lock:
                    live.data["learnedPermission"] = {key: learned[key] for key in ("id", "label", "kind", "createdAt")}
                changed = True
        if by_owner and clean["decision"] == "approve" and pending.get("tool") == "ExitPlanMode" and not live.data.get("toolScope"):
            # The turn leaves plan mode with this yes. Its permissionMode stays what it was started with (folder_rights reads this).
            with self._lock:
                live.data["planApproved"] = True
            changed = True
        if changed:
            self._persist(live)
        return self.get_run(record["runId"])

    def _answer_stored(self, session_id: Any, request_id: Any, response: Any) -> dict[str, Any] | None:
        """Save a durable answer, retaining an existing turn or starting an idle chat's continuation.

        The adapter records the answer in its durable store (``answer_pending``); the continuation is
        an ordinary turn on the chat's last model, effort and permission mode, so it works the same
        after a reload or a service restart. None when the app keeps no such question.
        """
        if not isinstance(session_id, str) or not session_id or not isinstance(request_id, str) or not request_id:
            return None
        app, _ = self._host_check(session_id)
        hook = getattr(self._adapter(app), "answer_pending", None)
        stored = self._stored_question(session_id, request_id)
        if not callable(hook) and stored is None:
            return None
        if not isinstance(response, dict) or response.get("decision") not in ("approve", "deny", "cancel"):
            raise ConnectedError("invalid_response", "Choose approve, deny or cancel.")
        latest = self.latest_run(session_id) or {}
        if stored and stored.get("resumeChat") and stored.get("status") == "pending":
            # A very fast click can overlap the last SDK event. Its tool has
            # already returned, so no worker can consume an in-run answer.
            # Wait outside the broker lock. Never consume a choice on timeout.
            until = time.monotonic() + 2.0
            while latest.get("state") in ACTIVE_STATES and time.monotonic() < until:
                time.sleep(0.025)
                latest = self.latest_run(session_id) or {}
            if latest.get("state") in ACTIVE_STATES:
                raise ConnectedError("session_busy", "The chat is still finishing. Try your choice again.", 409)
        if latest.get("state") in ACTIVE_STATES and stored is None:
            pending_hook = getattr(self._adapter(app), "pending_request", None)
            current = bounded(lambda: pending_hook(session_id), 10, "pending_request") if callable(pending_hook) else None
            if not isinstance(current, dict) or current.get("requestId") != request_id:
                return None  # A different live request is never consumed by this answer.
        answers = response.get("answers") if isinstance(response.get("answers"), dict) else {}
        clean = {"decision": response["decision"], "answers": {str(key)[:200]: str(value)[:20_000] for key, value in list(answers.items())[:50]}}
        if stored is not None:
            if stored.get("status") == "pending":
                from .attention import request_attention
                summary = self.find_summary(session_id, refresh=False)
                relevant = request_attention(stored, latest, getattr(summary, "last_user_at", None),
                    session_status=getattr(summary, "status", "working" if latest.get("state") in ACTIVE_STATES else "idle"),
                    last_message_at=getattr(summary, "last_assistant_at", None))
                if not relevant["relevant"]:
                    from ..agent_questions import supersede_question
                    supersede_question(self.root, request_id, relevant["reason"])
                    raise ConnectedError("request_not_pending", relevant["reason"], 409)
            # A neyvia.ask_user question from any app: the answer lands in the store the agent's tools read.
            from .neyvia import pending_request_for
            original = pending_request_for(stored)
            text = self._answer_question(stored, request_id, clean,
                during_run_id=latest.get("runId", "") if latest.get("state") in ACTIVE_STATES else "")
        else:
            pending_hook = getattr(self._adapter(app), "pending_request", None)
            original = bounded(lambda: pending_hook(session_id), 10, "pending_request") if callable(pending_hook) else None
            try:
                text = bounded(lambda: hook(session_id, request_id, clean), 15, "answer")
            except Exception as exc:  # noqa: BLE001
                raise as_connected(exc, "answer_failed", "The app could not take that answer:") from exc
        if not text:
            return None
        from .answers import record_answer
        try:
            record_answer(self.root, session_id, original, clean)
        except (OSError, ValueError):
            log.exception("Stored answer delivered but its display receipt could not be saved")
        if latest.get("state") in ACTIVE_STATES or (stored and stored.get("answeredDuringRunId")):
            # ask_user's durable store is available to the agent during its turn.
            # Deliver there without launching a competing turn or answering a different live approval.
            # The marker is written atomically with the answer, so a network
            # retry after that run finishes cannot start an unsolicited turn.
            return self.get_run(latest.get("runId") or stored["answeredDuringRunId"])
        options = self.same_settings(latest)
        return self.send(session_id, text, "answer-" + request_id, options)

    def _retire_question(self, session_id: str | None) -> None:
        """A new message went in instead of an answer, which ends the open question (attention.request_attention). The new
        turn's Neyvia tools must not stay paused for it until some screen refreshes the chat list."""
        from ..agent_questions import supersede_question
        try:
            question = self.stored_questions().get(session_id) if session_id else None
            if question:
                supersede_question(self.root, question["questionId"], "The chat continued after this question.")
        except Exception:  # noqa: BLE001 - the message still goes; the next list read retires the question
            log.exception("could not retire the open question of %s", session_id)

    def _stored_question(self, session_id: str, request_id: str) -> dict[str, Any] | None:
        """This chat's neyvia.ask_user question by id, answered or not (a retried click finds it answered)."""
        from ..agent_questions import list_questions
        try:
            rows = list_questions(self.root, session_id, pending_only=False)
            # A new Codex chat's first turn asked as codex-run:<run id>; it is answered from the chat it became.
            rows += [row for row in list_questions(self.root, pending_only=False)
                     if str(row.get("sessionId") or "").startswith(FIRST_TURN_PREFIX)
                     and self.question_session(row) == session_id]
        except (OSError, ValueError):
            return None
        parsed = parse_session_id(session_id)
        if parsed and parsed[0] == "neyvia":
            from ..agent_questions import belongs_to_conversation
            rows += [row for row in list_questions(self.root, pending_only=False)
                     if belongs_to_conversation(row, parsed[2])]
        return next((row for row in rows if row.get("questionId") == request_id), None)

    def _answer_question(self, row: dict[str, Any], request_id: str, clean: dict[str, Any], *, during_run_id="") -> str:
        from ..agent_questions import answer_question
        answers = clean["answers"]
        text = str(answers.get(request_id) or next((value for value in answers.values() if str(value).strip()), "")).strip()
        if not text and clean["decision"] in ("deny", "cancel"):
            from ..plain_answers import DISMISSED
            text = DISMISSED
        if not text:
            raise ConnectedError("invalid_response", "Type an answer to send.")
        if row.get("status") == "answered" and row.get("answer") != text:
            raise ConnectedError("request_already_answered", "This question already has an answer.", 409)
        try:
            answer_question(self.root, request_id, text, during_run_id=during_run_id)
        except ValueError as exc:
            raise ConnectedError("answer_failed", f"The answer could not be saved: {exc}") from exc
        return text


def _sort_key(value: str | None) -> float:
    return _epoch(value) or 0.0


_BROKERS: dict[str, ConnectedBroker] = {}
_BROKERS_LOCK = threading.Lock()


def loaded_broker(root: Path) -> ConnectedBroker | None:
    """Read an existing connection without starting a service for an update or status check."""
    with _BROKERS_LOCK:
        broker = _BROKERS.get(os.path.normcase(str(Path(root).resolve())))
    return broker if broker is not None and not broker.closed else None


def danger_switched(root: Path, enabled: bool) -> list[dict[str, Any]]:
    """Tells the chats of this process, when it has any, that Danger mode was switched (ConnectedBroker.danger_switched)."""
    with _BROKERS_LOCK:
        broker = _BROKERS.get(os.path.normcase(str(Path(root).resolve())))
    return broker.danger_switched(enabled) if broker is not None and not broker.closed else []


def broker_for(root: Path, backend: Any = None) -> ConnectedBroker:
    """The one broker of this process for a state root; ``backend`` reaches adapters that need it."""
    key = os.path.normcase(str(Path(root).resolve()))
    with _BROKERS_LOCK:
        broker = _BROKERS.get(key)
        if broker is None or broker.closed:
            broker = _BROKERS[key] = ConnectedBroker(Path(root).resolve(), backend=backend)
            atexit.register(broker.close)  # never leave an adapter's child process behind
        return broker
