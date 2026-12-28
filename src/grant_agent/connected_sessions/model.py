"""Shared shapes for connected app sessions (Claude Code, Codex, OpenCode).

Adapters translate each app's own session store and live protocol into these
shapes; the broker stamps events with a cursor and serves them to every Neyvia
client (browser, phone, desktop) the same way. Anything an app does not report
stays ``None`` -- the UI never invents a status, threshold, or percentage.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Literal, Protocol

App = str  # Runtime-validated against registry.APPS, including catalog-backed sources.

# Sidebar category: the app's own session ("connected"), Neyvia's own agent
# loop ("native"), or Neyvia orchestrating external runtimes ("hybrid").
Category = Literal["connected", "native", "hybrid"]

# Session lifecycle as the UI shows it. "unknown" means the app gave no signal.
SessionStatus = Literal[
    "idle", "working", "waiting_approval", "waiting_input",
    "failed", "interrupted", "unknown",
]

# Who is running the session right now: Neyvia's broker, the app's own UI or
# CLI on the host, or nobody.
LiveOwner = Literal["neyvia", "app", "cli"]

# "neyvia-harness" marks sessions Neyvia's own automated runs created (proof
# runs, harness comparisons); the sidebar hides them unless asked.
Origin = Literal["user", "neyvia-harness"]

ItemKind = Literal[
    "user", "assistant", "reasoning", "tool", "approval", "question",
    "compaction", "goal", "notice", "diff",
]

ToolCategory = Literal["command", "edit", "read", "search", "web", "mcp", "agent", "other"]

RunState = Literal[
    "queued", "running", "waiting_approval", "waiting_input",
    "completed", "failed", "interrupted", "cancelled", "stop_unconfirmed",
]

Emit = Callable[[dict[str, Any]], None]

# What the broker keeps of one turn's message on its way to the program (broker._Handover), on the turn's own thread.
# None: the turn runs without a broker. An adapter that asks ``may_hand_over`` says so with ``hands_over = True``.
HANDOVER: ContextVar[Any] = ContextVar("neyvia_turn_handover", default=None)


def may_hand_over() -> bool:
    """Asked right before the message goes to the program. False: a Stop came first, so it must not go out any more."""
    handover = HANDOVER.get()
    return handover is None or handover.may_go()


def turn_stopped() -> bool:
    """Whether a Stop came while the turn was still being prepared; its program need not be started any more."""
    handover = HANDOVER.get()
    return handover is not None and handover.stopped()


def message_arrived() -> None:
    """The program said that it has the message."""
    handover = HANDOVER.get()
    if handover is not None:
        handover.arrived()


@dataclass
class Capabilities:
    """What this session can do through Neyvia on this host, never guessed."""

    continue_session: bool = False
    new_session: bool = False
    stop: bool = False
    approvals: bool = False
    questions: bool = False
    images: bool = False
    goal: bool = False
    compact: bool = False
    steer: bool = False
    # Deliver through the app that already owns this thread, without taking its writer.
    message_owner: bool = False
    model_choice: bool = False
    effort_choice: bool = False
    permission_choice: bool = False
    # A new session can branch from this one (Claude Code or Codex).
    fork: bool = False
    # Billing route shown on the composer, e.g. "agent-sdk-credits" for
    # Claude Code print-mode turns (Anthropic, since 2026-06-15).
    billing: str | None = None
    # Human-readable reason when continue/new is unavailable.
    reason: str | None = None
    # Whether this host supports returning an idle chat from its desktop app.
    reclaim: bool = False
    # Saved history is readable, but the local provider needs setup before a reply.
    setup_connection: bool = False


@dataclass
class SessionSummary:
    id: str  # "external:<app>:<deviceId>:<quoted sessionId>" as in external_chat_inventory
    app: App
    title: str
    updated_at: str | None = None
    created_at: str | None = None
    cwd: str | None = None
    project: str | None = None  # folder name of cwd, or the app's own project/section name
    git_branch: str | None = None
    model: str | None = None
    model_provider: str | None = None  # who serves the model, when the app names it (Codex: "openai", "ollama", ...)
    status: SessionStatus = "unknown"
    status_since: str | None = None
    live_owner: LiveOwner | None = None
    origin: Origin = "user"
    # A CLI chat: started from a terminal or script (`codex exec`, Claude Code CLI, `claude -p`) rather than a chat window.
    background: bool = False
    host_device_id: str | None = None
    host_device_name: str | None = None
    archived: bool = False
    capabilities: Capabilities = field(default_factory=Capabilities)
    category: Category = "connected"
    # For native/hybrid rows: the runtime Neyvia used (e.g. "neyvia-agent", "codex").
    runtime: str | None = None

    brief: str | None = None
    suggested_title: str | None = None
    last_user_at: str | None = None
    last_assistant_at: str | None = None
    attention: dict[str, Any] | None = None
    last_run_state: str | None = None
    # One row per chat. A pack report chat: {"key": the session it reports under, "busy": its own sub-agents run or it
    # waits}. The app's own chat with that report chat folded into it: {"chatId": the report chat}.
    outside: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Attachment:
    id: str
    kind: Literal["image", "file"]
    label: str | None = None
    url: str | None = None  # served by the broker's media route, never a host path
    mime: str | None = None


@dataclass
class Item:
    """One chronological transcript entry. ``seq`` orders items inside a session.

    ``data`` holds kind-specific fields:
      user/assistant: {"text": markdown, "attachments": [Attachment]}
      reasoning:      {"summary": str | None, "hidden": bool, "provider", "source",
                       "exposure": "summary"|"thinking"|"withheld"|"not_reported"|"pending", "notice", "truncated"}
      tool:           {"name", "category": ToolCategory, "title", "input": str (bounded, one line
                       for commands), "command": full multiline text, "args": JSON text,
                       "status": "running"|"ok"|"error", "output": str (bounded with outputTruncated),
                       "exitCode": int | None, "files": [path], "durationMs": int | None,
                       "durationSource": provider result or observed transport/transcript timestamps}
      approval:       {"requestId", "title", "detail", "command", "cwd", "choices", "decision"}
      question:       {"requestId", "questions": [{"id","header","question","options","isSecret"}],
                       "answers": {}}
      compaction:     {"state": "started"|"completed"|"failed", "beforeTokens", "afterTokens"}
      goal:           {"state": "set"|"updated"|"cleared"|"achieved", "text"}
      notice:         {"text", "level": "info"|"warning"|"error"}
      diff:           {"files": [{"path","additions","deletions"}], "patch": str | None}
    """

    id: str
    seq: int
    kind: ItemKind
    at: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ContextUsage:
    used_tokens: int | None = None
    window_tokens: int | None = None  # reported by the app or a documented model default (window_source)
    auto_compact_tokens: int | None = None  # only when configured/reported
    source: str | None = None
    updated_at: str | None = None
    # "unknown" when the app ran against a window it only assumed (Neyvia's fallback); clients then say the
    # window is not known instead of showing a percent. None when the app simply did not report one.
    window_source: str | None = None
    # What fills used_tokens, only as the app reported it or Neyvia counted it itself (context_parts.py).
    # None when nothing split it: clients then draw one arc and say the breakdown was not reported.
    parts: list[dict[str, Any]] | None = None


# The one item of a page whose saved chat could not be read: words for the person, not part of the chat.
TRANSCRIPT_UNAVAILABLE = "transcript-unavailable"


@dataclass
class ItemsPage:
    session: SessionSummary
    items: list[Item]
    context: ContextUsage
    # Opaque adapter cursor for incremental reads (e.g. byte offset + seq).
    cursor: str | None = None
    # True when older items exist before items[0].
    has_earlier: bool = False
    # The agent's own checklist (connected_sessions.plan.latest_plan), when the adapter folded it
    # over more than this page; the broker folds the page's items otherwise.
    plan: dict[str, Any] | None = None
    plan_pending: bool = False
    # Live rows can change without changing their chronological sequence.
    updated_items: list[Item] = field(default_factory=list)
    # Replace the projected live rows of this turn with its saved rows.
    replace_turn_id: str | None = None


# Live events an adapter emits while it owns a turn. The broker adds
# {"cursor": int, "hostDeviceId": str} and fans them out.
#   {"type": "session.updated", "session": SessionSummary.public()}
#   {"type": "item.added",   "sessionId", "item": Item.public()}
#   {"type": "item.delta",   "sessionId", "itemId", "textDelta": str}
#   {"type": "item.updated", "sessionId", "item": Item.public()}
#   {"type": "item.removed", "sessionId", "itemId"}   a live row the saved turn replaced under another id
#   {"type": "run.state",   "sessionId", "runId", "state": RunState,
#                            "pendingRequest": dict | None, "error": str | None}
#   {"type": "context.updated", "sessionId", "context": ContextUsage}
#   {"type": "steer.taken", "sessionId", "id"}   for the broker only: the agent began on a message sent into the turn that
#                            steer() answered with {"delivery": "queued", "id"}
#   {"type": "steer.untaken", "sessionId", "messages": [{"id", "text", "seq"}]}   for the broker only: the turn ends, and its
#                            agent never began on these messages sent into it


@dataclass
class TurnOptions:
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None  # app-native value, listed by options()
    images: list[dict[str, Any]] = field(default_factory=list)  # {"mime","data"(base64),"name"}
    # How the app runs the turn when it offers more than one way (options()["transports"]):
    # Claude Code "print" (claude -p, Agent SDK credit) or "terminal" (interactive, plan limits).
    transport: str | None = None
    # Start a new session as a branch of this one (full history, the original untouched).
    # Claude Code: --resume <id> --fork-session. Codex: thread/fork.
    fork_from: str | None = None
    # Whose permission_mode it is (danger_access): "person" picked, "danger" only because Danger mode is on, None the chat's
    # own. With "danger": the access the chat goes back to ("" none), and the Danger mode that gave it.
    access_from: str | None = None
    chat_access: str | None = None
    danger_since: float | None = None
    # A delegated turn's tool scope ({"name": "read-only", "tools": [...]}), held by the broker (see tool_scope.py).
    tool_scope: dict[str, Any] | None = None
    author: str = "person"  # server-owned display attribution, never an authority grant
    sender_identity: str = ""
    sender_channel: str = ""
    sender_name: str = ""  # display only, e.g. the sending agent's name
    # Delegation lineage, independent of a provider's history-fork feature.
    parent_session_id: str | None = None
    max_turns: int | None = None
    # Per-step model routing (model_router.py): "on" or "off" for this turn, None = the owner setting decides.
    routing: str | None = None
    model_picked: bool = False  # the person chose this turn's model by hand; routing keeps it unless routing is "on"
    # Several attempts at once (attempts.py): 2-4 copies of the folder, judged by the project's checks, best one kept.
    # None = the NEYVIA_ATTEMPTS default (off); 1 = one attempt.
    attempts: int | None = None
    recovery_policy: dict[str, Any] | None = None  # explicit original-turn owner opt-in
    persistent_minutes: int | None = None


SLEEP_GAP_SECONDS = 60.0


def slept(previous: float, now: float) -> float:
    """How long the computer was asleep between two checks of a loop that runs every second or faster; else 0.

    Windows' monotonic clock goes on during sleep (a Mac's pauses), so on waking every turn looks as if it had been
    silent all that time. The idle clocks move forward by this gap: only silence while awake counts."""
    gap = now - previous
    return gap if gap > SLEEP_GAP_SECONDS else 0.0


class Adapter(Protocol):
    app: App

    def available(self) -> tuple[bool, str | None]:
        """(usable on this host, reason when not)."""

    def list_sessions(self, *, include_archived: bool = False) -> list[SessionSummary]:
        ...

    def live_status(self) -> dict[str, tuple[SessionStatus, LiveOwner | None]]:
        """Status keyed by SessionSummary.id for sessions that are live right now."""

    def read(self, session_id: str, *, cursor: str | None = None,
             before_seq: int | None = None, limit: int = 200) -> ItemsPage:
        ...

    def options(self, session_id: str | None = None) -> dict[str, Any]:
        """{"models": [{"id","label","efforts":[...],"default":bool}],
            "permissionModes": [{"id","label","description"}],
            "skills": [...], "plugins": [{"id","label","state","authUrl"?}],
            "mcpServers": [{"name","state","error"?}]} -- only what the app reports."""

    def start_turn(self, session_id: str | None, message: str, options: TurnOptions, *,
                   cwd: str | None, run_id: str, emit: Emit) -> str:
        """Run one turn to completion on the calling thread; returns the session id
        (new for a new session). Emits live events. Must not time out a healthy turn."""

    def interrupt(self, run_id: str) -> None:
        ...

    def answer(self, run_id: str, request_id: str, response: dict[str, Any]) -> None:
        """response: {"decision": "approve"|"deny"|"cancel", "answers": {id: str}}"""
