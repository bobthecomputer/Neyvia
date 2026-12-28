"""One Claude Code turn in its normal interactive mode, in a hidden terminal (the "plan limits" route).

Opt-in alternative to print mode (``claude_stream``). The official, unmodified ``claude`` starts in a
hidden pseudo-console as ``claude [--resume <id>]`` with no prompt argument, and every message (a new chat's first one,
a resumed chat's next one, a long one, a slash command such as /compact, a mid-turn steer) goes in one way: typed into
its prompt box as one bracketed paste, then Enter, as if the person had pasted it themselves (``_type_message``). Terminal
input is limited to that, Escape to stop, the person's explicit answer to the recognized startup folder-trust menu,
and, only after the person presses
"Take over" in the live view (claude_code_cli), what the person types there themselves; the view is read-only otherwise. Bypass permissions carries
the confirmation already given in Neyvia through this run's settings. Neyvia follows the transcript and learns about
prompts through Claude Code's documented hooks, passed with ``--settings`` for this one process (the
person's own settings files are never changed):

- ``PermissionRequest``: a tool needs approval; the person's decision is the hook's answer.
- ``PreToolUse`` (AskUserQuestion only): the question is shown in Neyvia and the answers become the tool input.
- ``Stop`` / ``StopFailure``: the turn ended, so the process is closed.
- ``SessionStart``, ``UserPromptSubmit``, ``Notification``: progress, and prompts Neyvia cannot show.

Usage counts against the plan's interactive limits instead of the Agent SDK credit. Anthropic's consumer
terms restrict automated access to its services, so the route is opt-in and labeled as carrying some
risk to the account. Neyvia never signs in, reads credentials or answers anything on the person's behalf.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..local_network_policy import LocalOnlyError
from ..subprocess_utils import hidden_windows_subprocess_kwargs
from ..proofs_a_providers import checked, check_event
from ..tool_discovery import agent_env
from .claude_items import QUESTION_TOOL, bound_text, classify_user_text, collapse, now_iso, parse_time, question_data
from .claude_stream import (
    _ERROR_TEXT, _MODEL_RE, _TOKEN_RE, IDLE_TIMEOUT_SECONDS, PENDING_TIMEOUT_SECONDS, ClaudeRun, ClaudeSessionError,
    Pending, approval_data, asked_in_vain, child_env, cli_permission_mode, cli_prefix, plan_model_settings, process_event,
    own_hooks, own_limits, show_oldest_request, LOCAL_ONLY_MESSAGE,
)
from .claude_transcript import find_session_file
from .claude_trust import TRUST_TOOL, trust_menu
from .model import ContextUsage, Emit, Item, TurnOptions, may_hand_over, message_arrived, slept
from . import claude_refusal
from .plan_limits import used_up

STARTUP_SECONDS = 45.0
INTERRUPT_GRACE_SECONDS = 3.0
STOP_SETTLE_SECONDS = 0.6
POLL_SECONDS = 0.4
# One delivery path (17 Nov). Until then a message up to 24,000 characters rode on the command line and a longer one
# was pasted; the command-line route left a 6,221-character first message unsent in the prompt box
# ("[Pasted text #1 +168 lines]") while the paste route worked in every probe. Now every message is pasted once Claude Code has started.
# Upper bound for a pasted message; Claude Code's own prompt input takes far more, this only stops runaway input.
MAX_PASTED_MESSAGE_CHARS = 400_000
PASTE_CHUNK_CHARS = 2048
PASTE_QUIET_SECONDS = 1.0     # the start screen has stopped drawing for this long before the paste goes in
PASTE_ENTER_DELAY = 0.5       # Claude Code folds a paste into its box before Enter can submit it
# A message left unsent in the prompt box after start gets Enter again (see _nudge_unsent).
UNSENT_ENTER_SECONDS = 5.0
UNSENT_ENTER_TRIES = 4
UNSENT_QUIET_SECONDS = 1.5
# How long a finished turn waits for Claude Code to begin on a message typed into it (its hooks run first).
STEER_TAKE_SECONDS = 45.0
UNSENT_RETYPES = 2            # a paste the box never showed is typed again at most this often
# Claude Code draws its prompt box footer once it takes input; a paste sent before that is dropped (17 Nov, real CLI:
# a short Try again message vanished and the box showed its empty placeholder). Typing waits for one of these.
INPUT_READY_MARKS = ("for shortcuts", "shift+tab to cycle", "\u23f5\u23f5", "\u23f8")
INPUT_READY_WAIT_SECONDS = 15.0  # typed anyway after this long, for a Claude Code that draws no known footer
# CreateProcessW takes at most 32,767 characters; keep room for the agent desktop's own wrapping.
MAX_COMMAND_LINE_CHARS = 32_000
HOOK_SCRIPT = Path(__file__).with_name("claude_hook.py")
_HOOKS = (
    ("SessionStart", None, "start"),
    ("UserPromptSubmit", None, "prompt"),
    ("PreToolUse", QUESTION_TOOL, "question"),
    ("PermissionRequest", None, "permission"),
    ("Stop", None, "stop"),
    ("StopFailure", None, "failure"),
    ("Notification", None, "notify"),
)
_WAITING_HOOK_SECONDS = 24 * 60 * 60
_CSI_RIGHT = re.compile(r"\x1b\[(\d*)C")
_ANSI = re.compile(r"\x1b\[[0-9;?><]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>]")


# A command of Claude Code's own (/compact) or of its shell (!git status), typed into the prompt box; not a path (/Users/...).
_COMMAND = re.compile(r"/[\w:.-]+(?:\s|$)|!")


@dataclass(eq=False)
class _Steer:
    """A message typed into the running turn. It counts as delivered once Claude Code began on it."""
    words: str
    typed_at: float = 0.0  # when its Enter went out; 0.0 while it is still being typed
    taken: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    since: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def is_in(self, said: Any) -> bool:
        """Whether a prompt Claude Code took holds this message: on lines of its own, as it may join several to one prompt."""
        def lines(text: Any) -> str:
            return "\n" + "\n".join(line for raw in str(text or "").splitlines() if (line := " ".join(raw.split()))) + "\n"
        # The transcript is read as the chat shows it: without the line that names another chat as the writer, and shortened.
        shown = bound_text(classify_user_text(self.words)[1])[0]
        return lines(self.words) in lines(said) or bool(shown) and lines(shown) in lines(said)


def _is_local_command(message: Any) -> bool:
    words = str(message or "").strip().lower().split(None, 1)
    return bool(words) and words[0] == "/compact"


def last_limit(path: Path | None, since: datetime) -> dict[str, Any] | None:
    """The plan window in the newest API error Claude wrote since then, or None (read from the end; a transcript can be
    large, and an error of an earlier turn says nothing about this one)."""
    if path is None:
        return None
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, os.path.getsize(path) - 256 * 1024))
            lines = handle.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if b'"isApiErrorMessage"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("isApiErrorMessage") is True:
            return row.get("quotaLimits") if _since(row.get("timestamp"), since) else None
    return None


def _since(stamp: Any, moment: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) >= moment - timedelta(seconds=2)
    except ValueError:
        return False


def hook_python() -> str:
    """A console Python for the hook: ``pythonw`` has no usable stdout to answer Claude Code with."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return str(exe)


def spawn_terminal(argv: list[str], cwd: str, env: dict[str, str]) -> Any:
    """Start a real ConPTY from an explicitly private process desktop."""
    from ..local_network_policy import child_start
    with child_start():
        from ..private_conpty import PrivateConPTY
        # Resolved: Claude Code keeps a chat under the spelling of its folder, and a mapped drive has two.
        return PrivateConPTY.spawn(argv, cwd=str(Path(cwd).resolve()), env=env, dimensions=(50, 200))


def terminal_available() -> tuple[bool, str | None]:
    if os.name != "nt":
        return False, "Plan-limits mode is only built for Windows hosts so far."
    return True, None


IMAGE_DIR = Path.home() / ".neyvia" / "claude-images"
_IMAGE_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


@checked("providers.terminal.images")
def attach_images_as_files(text: str, images: list[dict[str, Any]]) -> str:
    """Interactive Claude Code takes no image blocks on its command line: save each image on this
    PC and name its path in the message, so Claude opens it with its Read tool."""
    import base64
    import binascii

    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    paths = []
    for image in images:
        suffix = _IMAGE_SUFFIX.get(str(image.get("mime") or "").lower())
        if suffix is None:
            raise ClaudeSessionError("invalid_image", "Plan-limits mode takes PNG, JPEG, GIF or WebP images.")
        try:
            data = base64.b64decode(str(image.get("data") or ""), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ClaudeSessionError("invalid_image", "An attached image couldn't be read.") from exc
        path = IMAGE_DIR / f"{uuid.uuid4().hex}{suffix}"
        path.write_bytes(data)
        paths.append(str(path))
    lines = "\n".join(f"Attached image: {path}" for path in paths)
    return f"{text.rstrip()}\n\n{lines}" if text.strip() else f"Look at the attached image{'s' if len(paths) > 1 else ''}.\n\n{lines}"


def prompt_args_to_file(args: list[str] | None, spool: Path) -> list[str]:
    """Move the appended system prompt (the CL primer, planner and work notes: ~20k characters) out of the command
    line into one spool file. With the message it passed Windows' 32,767-character limit on 3 Nov and the private
    terminal died before Claude Code started; the message no longer rides there, but the notes alone are long."""
    args, kept, parts, index = list(args or []), [], [], 0
    while index < len(args):
        flag = args[index]
        if flag in ("--append-system-prompt", "--append-system-prompt-file") and index + 1 < len(args):
            value = args[index + 1]
            if flag == "--append-system-prompt-file":
                try:
                    value = Path(value).read_text(encoding="utf-8")
                except OSError:
                    kept += [flag, args[index + 1]]
                    index += 2
                    continue
            parts.append(value)
            index += 2
            continue
        kept.append(flag)
        index += 1
    if not parts:
        return kept
    path = spool / "append-system-prompt.md"
    path.write_text("\n\n".join(parts), encoding="utf-8")
    return [*kept, "--append-system-prompt-file", str(path)]


@checked("providers.terminal.argv")
def terminal_argv(cli: Any, session_id: str, resume: bool, options: TurnOptions, settings: Path,
                  extra_args: list[str] | None = None) -> list[str]:
    """Interactive ``claude`` with no prompt argument: the message is typed in once it has started (_type_message)."""
    # Native Claude Code 2.1.295 accepts this display flag for new and resumed turns.
    # Explicit display also avoids print-mode omission; user settings stay untouched.
    argv = [*cli_prefix(cli), "--settings", str(settings), "--thinking-display", "summarized"]
    if resume:
        argv += ["--resume", session_id]
    elif options.fork_from:
        # A branch: the CLI copies the history into a new session with the id we follow.
        argv += ["--resume", options.fork_from, "--fork-session", "--session-id", session_id]
    else:
        argv += ["--session-id", session_id]
    if options.model:
        if not _MODEL_RE.fullmatch(options.model):
            raise ClaudeSessionError("invalid_option", "That model name is not valid.")
        argv += ["--model", options.model]
    if options.effort:
        if not _TOKEN_RE.fullmatch(options.effort):
            raise ClaudeSessionError("invalid_option", "That effort level is not valid.")
        argv += ["--effort", options.effort]
    if options.permission_mode:
        mode = cli_permission_mode(options.permission_mode)
        if not _TOKEN_RE.fullmatch(mode):
            raise ClaudeSessionError("invalid_option", "That permission mode is not valid.")
        argv += ["--permission-mode", mode]
        if mode == "bypassPermissions":
            argv += ["--allow-dangerously-skip-permissions"]
    return argv + list(extra_args or [])


@checked("providers.terminal.screen")
def screen_text(raw: str) -> str:
    """Readable text of a stretch of terminal output (cursor moves become spaces, other escapes go)."""
    text = _CSI_RIGHT.sub(lambda match: " " * max(1, int(match.group(1) or 1)), raw)
    text = _ANSI.sub(" ", text).replace("\r", "\n")
    return " ".join(text.split())


def _kill_tree(pid: int | None) -> None:
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10, check=False,
                           **hidden_windows_subprocess_kwargs())
        else:
            from ..process_tree import stop_tree
            stop_tree(pid)
    except (OSError, subprocess.TimeoutExpired):
        pass


class ClaudeTerminalRun:
    """Owns one hidden interactive ``claude`` process for one turn; every method except ``run`` is thread safe."""

    def __init__(self, *, cli: Any, run_id: str, session_id: str | None, message: str, options: TurnOptions, cwd: str,
                 emit: Emit, projects: Path, store_for: Callable[[Path, str, str | None], Any],
                 context_for: Callable[[Path], ContextUsage] | None = None, extra_args: list[str] | None = None,
                 extra_env: dict[str, str] | None = None, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 pending_timeout: float = PENDING_TIMEOUT_SECONDS, interrupt_grace: float = INTERRUPT_GRACE_SECONDS,
                 startup_timeout: float = STARTUP_SECONDS, poll_interval: float = POLL_SECONDS,
                 spawn: Callable[[list[str], str, dict[str, str]], Any] | None = None, python: str | None = None,
                 spool_root: str | Path | None = None, on_session: Callable[[str, bool], None] | None = None,
                 on_context: Callable[[str, str | None, ContextUsage], None] | None = None, deny: list[str] | None = None):
        self.cli, self.run_id, self.cwd, self.emit = cli, run_id, cwd, emit
        self.first_words = ""  # said once, at the start of a new chat (claude.start)
        self.deny = deny or []  # claude_stream.own_state_rules
        self.resume = bool(session_id)
        self.session_id: str = session_id or str(uuid.uuid4())
        self.message, self.options = message, options
        self.projects, self._store_for, self._context_for = projects, store_for, context_for
        self.extra_args, self.extra_env = extra_args or [], extra_env or {}
        self.idle_timeout, self.pending_timeout = idle_timeout, pending_timeout
        self.interrupt_grace, self.startup_timeout, self.poll_interval = interrupt_grace, startup_timeout, poll_interval
        self._spawn = spawn or spawn_terminal
        self._python = python or hook_python()
        self._spool_root = str(spool_root) if spool_root else None
        self._on_context = on_context
        self._on_session = on_session
        self.state = "queued"
        self.pid: int | None = None
        self.term: Any = None
        self._lock = threading.RLock()
        self._spool: Path | None = None
        self._seen_events: set[str] = set()
        self._steers: list[_Steer] = []  # messages typed into this turn, in order
        self._type_lock = threading.Lock()  # one prompt box: two messages typed at once would mix
        self._steer_enters, self._steer_enter_at = 0, 0.0
        self._pending: dict[str, Pending] = {}
        self._shown_request: str | None = None
        self._card_lock = threading.RLock()  # answers come on the person's thread, new requests on the turn's own
        self._items: dict[str, Item] = {}
        self._max_seq = 0
        self._path: Path | None = None
        self._cursor: str | None = None
        self._context: dict[str, Any] | None = None
        self._screen: list[str] = []
        self._view = None  # the live view of this turn's terminal in Neyvia's terminal pane (claude_code_cli)
        self._screen_size = 0
        self._started = self._prompted = False
        self._typed: str | None = None  # this turn's message, pasted once Claude Code has started (_paste_typed)
        self._typed_at = 0.0
        self._unsent_presses = 0
        self._unsent_pressed_at = 0.0
        self._retypes = 0
        self._screen_at = 0.0
        # A local command such as /compact never fires UserPromptSubmit or Stop; the transcript is how it ends.
        self._local_command = _is_local_command(message)
        self._began_at = datetime.now(timezone.utc)
        from .claude_usage import ClaudeTranscriptUsage
        self._usage = ClaudeTranscriptUsage(self._began_at)
        self._trust_offered = False
        self._spawned_at = 0.0
        self._last_activity = self._checked_at = time.monotonic()
        self._stop_at: float | None = None
        self._failure: tuple[str, str] | None = None
        self._resets_at: str | None = None  # when a used-up plan opens again
        self._unshown: tuple[float, str] | None = None  # (when, text) of a prompt Neyvia may not be able to show
        self._last_request_at = 0.0
        self._interrupt_requested = False
        self._interrupt_deadline: float | None = None
        self._interrupt_reason: str | None = None
        self._done = False
        self._final: tuple[str, str | None, str | None] | None = None

    # ---- public (any thread)

    def interrupt(self, reason: str | None = None) -> None:
        """Stop the turn: refuse pending prompts, press Escape, and close the process after a short grace."""
        with self._lock:
            if self._done:
                return
            if self._interrupt_requested:  # asked again: no more waiting for the program to end the turn itself
                self._interrupt_deadline = time.monotonic()
                return
            self._interrupt_requested = True
            self._interrupt_reason = reason
            # Before the message is in its box there is no turn that Claude Code could end in good order.
            self._interrupt_deadline = time.monotonic() + (self.interrupt_grace if self._typed_at or self._prompted else 0.0)
            pending = list(self._pending.values())
            self._pending.clear()
        for request in pending:
            self._reply(request, {"behavior": "deny", "message": "The turn was stopped.", "interrupt": True})
            self._resolved(request.request_id, "cancel", {})
        term = self.term
        if term is not None:
            try:
                term.write("\x1b")
            except Exception:  # noqa: BLE001 - the close that follows stops it either way
                pass

    @checked("providers.terminal.answer")
    def answer(self, request_id: str, response: dict[str, Any]) -> None:
        decision = str((response or {}).get("decision") or "")
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None:
                raise ClaudeSessionError("request_not_pending", "This request is no longer waiting. Refresh the session and review its current state.")
            reply, answers = ClaudeRun._build_reply(pending, decision, response or {})
            if pending.tool_name == TRUST_TOOL:
                menu = trust_menu(screen_text("".join(self._screen)))
                if self._prompted or self._interrupt_requested or not self.term or not self.term.isalive() or menu is None or menu.detail != pending.tool_input.get("detail"):
                    raise ClaudeSessionError("request_not_pending", "The folder-trust dialog changed or closed. Stop this turn and retry to review a fresh request.")
                try:
                    self.term.write(menu.keys(decision == "approve"))
                except Exception as exc:
                    raise ClaudeSessionError("terminal_write_failed", "Claude Code could not receive your folder-trust decision. Stop this turn and retry.") from exc
                self._screen.clear()
                self._screen_size = 0
                self._spawned_at = time.monotonic()
                if decision != "approve":
                    # Claude Code exits on "No, exit"; the chat fails with the reason rather than a bare stop.
                    self._interrupt_requested = True
                    self._interrupt_reason = "Folder trust was declined."
                    self._interrupt_deadline = time.monotonic() + self.interrupt_grace
                    self._failure = ("folder_not_trusted", "You chose not to trust this folder, so Claude Code did not start. "
                                     "Press Try again to answer its question again, or start the chat in a folder you trust.")
            self._reply(pending, reply)
            self._pending.pop(request_id)
            self._last_activity = time.monotonic()
        self._resolved(request_id, decision, answers)

    # ---- hook replies

    def _reply(self, pending: Pending, reply: dict[str, Any]) -> None:
        if pending.tool_name == TRUST_TOOL:
            return  # The native startup menu, not a hook, owns this decision.
        allow = reply.get("behavior") == "allow"
        if pending.kind == "question":
            output = ({"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": reply.get("updatedInput") or {}}
                      if allow else {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                     "permissionDecisionReason": reply.get("message") or "The user declined to answer."})
        else:
            decision: dict[str, Any] = {"behavior": "allow" if allow else "deny"}
            if allow and isinstance(reply.get("updatedInput"), dict) and reply["updatedInput"] != pending.tool_input:
                decision["updatedInput"] = reply["updatedInput"]
            if not allow:
                decision["message"] = reply.get("message") or "Denied."
                if reply.get("interrupt"):
                    decision["interrupt"] = True
            output = {"hookEventName": "PermissionRequest", "decision": decision}
        spool = self._spool
        if spool is None:
            return
        folder = spool / "decisions"
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / f".{pending.request_id}.tmp"
        temp.write_text(json.dumps({"hookSpecificOutput": output}), encoding="utf-8")
        os.replace(temp, folder / f"{pending.request_id}.json")

    # ---- events

    def _emit(self, event: dict[str, Any]) -> None:
        check_event("claude", event)
        try:
            self.emit(event)
        except Exception:  # noqa: BLE001 - a broken listener must not strand the process
            pass

    def _set_state(self, state: str, *, pending: dict | None = None, error: str | None = None, code: str | None = None) -> None:
        self.state = state
        event = {"type": "run.state", "sessionId": self.session_id, "runId": self.run_id, "state": state,
                 "pendingRequest": pending, "error": error}
        if code:
            event["errorCode"] = code
        if code == "plan_limit":
            event["resetsAt"] = self._resets_at
        self._emit(event)

    def _show(self, item: Item) -> None:
        known = item.id in self._items
        self._items[item.id] = item
        self._max_seq = max(self._max_seq, item.seq)
        self._emit({"type": "item.updated" if known else "item.added", "sessionId": self.session_id, "item": item.public()})

    def _notice(self, text: str, level: str = "info") -> None:
        self._show(Item(f"notice:{self.run_id}:{uuid.uuid4().hex[:6]}", self._max_seq + 1, "notice", None, {"text": text, "level": level}))

    def _resolved(self, request_id: str, decision: str, answers: dict[str, str]) -> None:
        item = next((entry for entry in self._items.values() if entry.kind in ("approval", "question")
                     and entry.data.get("requestId") == request_id), None)
        if item is not None:
            if item.kind == "approval":
                item.data["decision"] = {"approve": "approved", "deny": "denied", "cancel": "cancelled"}.get(decision, decision)
            else:
                item.data["answers"] = answers
                item.data["answered"] = decision == "approve"
            self._show(item)
        with self._card_lock:
            if not self._done and not show_oldest_request(self) and self.state in ("waiting_approval", "waiting_input"):
                self._set_state("running")

    def steer_ready(self) -> bool:
        return bool(self._prompted and getattr(self, "term", None) is not None and self._final is None)

    def steer(self, message: str, images: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        """Type a message into the running interactive Claude Code, as a person would while it works;
        Claude Code queues it and takes it in at its next step."""
        if images:
            raise ClaudeSessionError("images_unsupported", "Send images with your next message instead; they can't be added mid-turn in plan-limits mode.")
        text = str(message or "").strip()
        if not text:
            raise ClaudeSessionError("empty_message", "Enter a message to send.")
        if len(text) > MAX_PASTED_MESSAGE_CHARS:
            raise ClaudeSessionError("message_too_long", f"Keep a mid-turn message under {MAX_PASTED_MESSAGE_CHARS:,} characters.")
        if _COMMAND.match(text):
            # It shows up as no prompt, so nobody could say that Claude Code began on it, and it would be cut off or run twice.
            raise ClaudeSessionError("run_not_active", "Claude Code runs a command only after this turn. Send it as your next message.")
        # Words that the chat shows as a note of the program's are not found again in the transcript: they can only be believed.
        found_again = classify_user_text(text)[0] == "prose"
        steer = _Steer(text, taken=not found_again)
        with self._type_lock:
            with self._lock:  # _end_turn decides under the same lock: this message is waited for, or refused
                if getattr(self, "term", None) is None or self._final is not None or self._done or self._interrupt_requested:
                    raise ClaudeSessionError("run_not_active", "This turn has finished. Send your message as a new one.")
                self._steers.append(steer)
            problem = None
            try:
                sent = self._type_message(text)
            except (OSError, EOFError) as exc:
                sent, problem = False, exc
            with self._lock:
                steer.typed_at = self._last_activity = time.monotonic()
                if not sent and steer in self._steers:  # else the turn ended meanwhile and handed it on (_finish)
                    self._steers.remove(steer)
                    raise ClaudeSessionError("run_not_active", "Claude Code isn't taking messages for this turn any more.") from problem
        return {"delivery": "queued", "id": steer.id} if found_again else None

    def _type_message(self, text: str) -> bool:
        """The one way a message reaches plan-limits Claude Code: one bracketed paste into its prompt box, so new lines
        and quotes stay inside the one message, then Enter. _nudge_unsent presses Enter again if it stays in the box.
        False: a Stop came while it was typed, so it was not sent."""
        text = text.replace("\r\n", "\n").replace("\x1b", "")
        self.term.write("\x1b[200~")
        for start in range(0, len(text), PASTE_CHUNK_CHARS):
            self.term.write(text[start:start + PASTE_CHUNK_CHARS])
            time.sleep(0.01)
        self.term.write("\x1b[201~")
        time.sleep(PASTE_ENTER_DELAY)
        with self._lock:  # a Stop that came while it was typed leaves it unsent in the box
            if self._interrupt_requested:
                return False
            self.term.write("\r")
        return True

    # ---- lifecycle

    def run(self) -> str:
        text = self.message if isinstance(self.message, str) else ""
        if self.options.images:
            text = attach_images_as_files(text, self.options.images)
        if len(text) > MAX_PASTED_MESSAGE_CHARS:
            raise ClaudeSessionError("message_too_long", f"Plan-limits mode takes messages up to {MAX_PASTED_MESSAGE_CHARS:,} characters. Switch to Agent SDK credit for longer ones.")
        self._typed = text
        self._spool = Path(tempfile.mkdtemp(prefix=f"neyvia-claude-{self.run_id[:8]}-", dir=self._spool_root))
        try:
            settings = self._write_settings()
            if self.resume:
                self._baseline()
            argv = terminal_argv(self.cli, self.session_id, self.resume, self.options, settings,
                                 prompt_args_to_file(self.extra_args, self._spool))
            from ..cua_launch import claude_args
            argv += claude_args(self.session_id) or []
            if len(subprocess.list2cmdline(argv)) > MAX_COMMAND_LINE_CHARS:
                # Windows refuses a longer command line, and the hidden terminal could then only report EOF.
                self._final = ("failed", "Neyvia's notes for this chat are too long for plan-limits mode. "
                               "Switch this chat to Agent SDK credit.", "message_too_long")
                self._finish()
                raise ClaudeSessionError("message_too_long", self._final[1])
            if self._interrupt_requested:
                self._final = self._stopped_final()
                self._finish()
                if self.resume:
                    return self.session_id
                raise ClaudeSessionError("turn_stopped", "Stopped before Claude Code started.")
            try:
                from ..claude_code_mods import launch_env  # the Neyvia plugin, when the setting is on (default)
                from ..claude_code_mods import run_env
                plugin = run_env(self.run_id)
                self.term = self._spawn(argv, self.cwd, agent_env(argv[0], child_env({**plugin, **self.extra_env})))
            except LocalOnlyError as exc:
                self._final = ("failed", LOCAL_ONLY_MESSAGE, "local_only")
                self._finish()
                raise ClaudeSessionError("local_only", LOCAL_ONLY_MESSAGE) from exc
            except (OSError, ImportError, RuntimeError, EOFError, ValueError) as exc:
                reason = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__
                self._final = ("failed", f"Claude Code could not be started in a hidden terminal on this PC ({reason}).", "cli_start_failed")
                self._finish()
                raise ClaudeSessionError("cli_start_failed", self._final[1]) from exc
            self.pid = getattr(self.term, "pid", None)
            self._emit(process_event(self.pid))
            try:
                from ..claude_code_cli import LiveView, register
                self._view = LiveView(self.run_id, self.cwd, self.term)
                register(self._view)
            except Exception:  # noqa: BLE001 - the view is a courtesy; the turn never depends on it
                self._view = None
            self._spawned_at = self._last_activity = time.monotonic()
            threading.Thread(target=self._drain, name=f"claude-term-{self.run_id[:8]}", daemon=True).start()
            self._set_state("running")
            self._session_changed(True)
            from ..cua_launch import missing_note
            note = missing_note(self.session_id)
            for words in (note, self.first_words):
                if words:
                    self._notice(words)
            self._loop()
        finally:
            self._close()
            if self._view is not None:
                from ..claude_code_cli import retire
                retire(self._view)
        if self._final is None:
            self._final = ("failed", "Claude Code stopped unexpectedly.", "cli_exited")
        self._finish()
        if not self.resume and self._path is None and self._final[0] == "failed":
            raise ClaudeSessionError(self._final[2] or "cli_failed", self._final[1] or "Claude Code did not start a session.")
        return self.session_id

    def _write_settings(self) -> Path:
        spool = self._spool
        assert spool is not None
        (spool / "events").mkdir(exist_ok=True)
        (spool / "decisions").mkdir(exist_ok=True)
        hooks: dict[str, list] = {}
        for event, matcher, tag in _HOOKS:
            entry: dict[str, Any] = {"hooks": [{"type": "command", "command": self._python,
                                                "args": [str(HOOK_SCRIPT), str(spool), tag],
                                                "timeout": _WAITING_HOOK_SECONDS if tag in ("permission", "question") else 30}]}
            if matcher:
                entry["matcher"] = matcher
            hooks.setdefault(event, []).append(entry)
        for event, entries in own_hooks(self.extra_args, self.cwd, self._python).items():
            hooks.setdefault(event, []).extend(entries)
        settings: dict[str, Any] = {"hooks": hooks, "alwaysThinkingEnabled": True, "showThinkingSummaries": True,
                                    **plan_model_settings(self.options), **own_limits(self.extra_args, self.cwd, self.deny, self.options)}
        # Only this owned process: do not change the user's Claude settings. The status line reports
        # the real window in plan-limits mode, where stream-json's modelUsage is unavailable.
        import shlex
        settings["statusLine"] = {"type": "command", "command": shlex.join([
            Path(self._python).as_posix(), HOOK_SCRIPT.as_posix(), spool.as_posix(), "context"])}
        if cli_permission_mode(self.options.permission_mode or "") == "bypassPermissions":
            # Claude Code reads flagSettings for its one-time warning. Neyvia has already asked
            # the person to confirm this mode; carry that choice only for this process.
            settings["skipDangerousModePermissionPrompt"] = True
        path = spool / "settings.json"
        path.write_text(json.dumps(settings), encoding="utf-8")
        return path

    def _baseline(self) -> None:
        """For a resumed session, start following the transcript where it ends now."""
        path = find_session_file(self.projects, self.session_id)
        if path is None:
            return
        self._path = path
        try:
            _, _, self._cursor = self._store_for(path, self.session_id, self.cwd).page(cursor=None, before_seq=None, limit=1)
        except OSError:
            self._cursor = None

    def _drain(self) -> None:
        term = self.term
        while True:
            try:
                chunk = term.read(4096)
            except Exception:  # noqa: BLE001 - EOFError when the process ends, OSError when it is closed
                return
            if not chunk:
                if not term.isalive():
                    return
                time.sleep(0.05)
                continue
            if self._view is not None:
                self._view.feed(chunk)
            with self._lock:
                self._screen.append(chunk)
                self._screen_size += len(chunk)
                self._screen_at = time.monotonic()
                while self._screen_size > 32_000 and len(self._screen) > 1:
                    self._screen_size -= len(self._screen.pop(0))

    def _screen_hint(self) -> str:
        with self._lock:
            raw = "".join(self._screen)
        return screen_text(raw)[-300:]

    def _offer_folder_trust(self) -> bool:
        with self._lock:
            if self._trust_offered or self._prompted or self._interrupt_requested:
                return any(request.tool_name == TRUST_TOOL for request in self._pending.values())
            menu = trust_menu(screen_text("".join(self._screen)))
            if menu is None:
                return False
            self._trust_offered = True
            request_id = str(uuid.uuid4())
            data = {"requestId": request_id, "kind": "approval", "category": "folder_trust",
                    "title": "Trust this folder in Claude Code?", "detail": menu.detail, "cwd": self.cwd,
                    "choices": ["approve", "deny"]}
            item = Item(f"approval:{request_id}", self._max_seq + 1, "approval", None, data)
            self._pending[request_id] = Pending(request_id, "approval", TRUST_TOOL, None,
                                                 {"detail": menu.detail}, item.id)
            self._last_activity = time.monotonic()
        self._show(item)
        show_oldest_request(self)
        return True

    def _loop(self) -> None:
        while not self._done:
            self._read_events()
            self._poll_transcript()
            self._check()
            if not self._done:
                time.sleep(self.poll_interval)

    def _close(self) -> None:
        spool = self._spool
        if spool is not None:
            try:
                (spool / "closed").write_text("closed", encoding="utf-8")
            except OSError:
                pass
        term = self.term
        if term is not None:
            alive = False
            try:
                alive = bool(term.isalive())
            except Exception:  # noqa: BLE001
                alive = False
            if alive:
                _kill_tree(self.pid)
                try:
                    term.terminate(force=True)
                except Exception:  # noqa: BLE001
                    pass
        if spool is not None:
            time.sleep(0.3)  # a waiting hook sees ``closed`` and exits before its folder goes
            shutil.rmtree(spool, ignore_errors=True)

    def _finish(self) -> None:
        state, error, code = self._final or ("failed", "Claude Code stopped unexpectedly.", "cli_exited")
        if state == "completed" and not any(item.kind == "reasoning" and (parse_time(item.at) or 0) >= self._began_at.timestamp() for item in self._items.values()):
            from .transparency import reasoning_data
            self._show(Item(f"reasoning-unreported:{self.run_id}", self._max_seq + 1, "reasoning", now_iso(),
                            reasoning_data("claude-code", None, source="terminal-transcript")))
        with self._lock:
            self._done = True
            left, self._steers = [steer for steer in self._steers if not steer.taken], []
        if left:
            self._emit({"type": "steer.untaken", "sessionId": self.session_id,
                        "messages": [{"id": steer.id, "text": steer.words, "seq": self._max_seq + at} for at, steer in enumerate(left, 1)]})
        self._set_state(state, error=error, code=code)
        self._session_changed(False)

    def _session_changed(self, active: bool) -> None:
        if self._on_session:
            try:
                self._on_session(self.session_id, active)
            except Exception:  # noqa: BLE001
                pass

    # ---- hook events

    def _read_events(self) -> None:
        spool = self._spool
        if spool is None:
            return
        try:
            names = sorted(name for name in os.listdir(spool / "events") if name.endswith(".json") and name not in self._seen_events)
        except OSError:
            return
        for name in names:
            try:
                record = json.loads((spool / "events" / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue  # still being written; read again next round
            self._seen_events.add(name)
            self._last_activity = time.monotonic()
            if isinstance(record, dict):
                self._on_event(str(record.get("event") or ""), str(record.get("requestId") or ""),
                               record.get("data") if isinstance(record.get("data"), dict) else {})

    def _on_event(self, event: str, request_id: str, data: dict[str, Any]) -> None:
        session = str(data.get("session_id") or "")
        if event == "context":
            if session == self.session_id:
                from .claude_context import status_context
                model, context = status_context(data)
                if self._on_context:
                    self._on_context(session, model, context)
                self._poll_transcript()
            return
        if session and session != self.session_id and event in ("start", "prompt"):
            self._final = ("failed", f"Claude Code opened a different session ({session}) instead of this one. Neyvia stopped it.", "session_forked")
            self._done = True
            return
        if event == "start":
            self._started = True
            self._adopt_transcript(data.get("transcript_path"))
        elif event == "prompt":
            self._took(data.get("prompt"))  # before the next line lets messages in: this may be the turn's own
            self._started = self._prompted = True
            message_arrived()
            if self._stop_at is not None and not self._local_command:
                # It had finished, and now works on a message typed meanwhile: that is this turn too.
                if self._failure:
                    self._notice(self._failure[1], "error")
                self._stop_at = self._failure = None
        elif event in ("permission", "question"):
            self._last_request_at = time.monotonic()
            self._on_request(event, request_id, data)
        elif event == "stop":
            self._stop_at = time.monotonic()
        elif event == "failure":
            kind = next((str(value) for value in data.values() if isinstance(value, str) and value in _ERROR_TEXT), "unknown")
            code, message = _ERROR_TEXT.get(kind, ("cli_failed", "Claude reported an error and stopped this turn."))
            self._failure = (code, message)
            self._stop_at = time.monotonic()
        elif event == "notify":
            self._on_notification(data)

    def _adopt_transcript(self, value: Any) -> None:
        if not isinstance(value, str) or not value:
            return
        path = Path(value)
        try:
            inside = path.resolve().is_relative_to(self.projects.resolve())
        except (OSError, ValueError):
            inside = False
        if inside and path.stem == self.session_id:
            self._path = path

    def _on_request(self, event: str, request_id: str, data: dict[str, Any]) -> None:
        tool = str(data.get("tool_name") or "")
        tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        tool_use_id = str(data.get("tool_use_id") or "") or None
        if self._interrupt_requested or self._done:
            pending = Pending(request_id, "question" if event == "question" else "approval", tool, tool_use_id, tool_input, "")
            self._reply(pending, {"behavior": "deny", "message": "The turn was stopped.", "interrupt": True})
            return
        if event == "question" or tool == QUESTION_TOOL:
            item = self._items.get(tool_use_id or "")
            fields = question_data(tool_input, request_id)
            if item is None:
                item = Item(tool_use_id or f"question:{request_id}", self._max_seq + 1, "question", None, fields)
            else:
                item.data.update(fields)
            self._show(item)
            with self._lock:
                self._pending[request_id] = Pending(request_id, "question", tool, tool_use_id, tool_input, item.id)
            show_oldest_request(self)
            return
        if refusal := asked_in_vain(tool, tool_input, self.options.permission_mode):
            self._reply(Pending(request_id, "approval", tool, tool_use_id, tool_input, ""), refusal)
            return
        request = {"description": data.get("description") or data.get("message") or ""}
        fields = approval_data(request_id, tool, tool_input, request, tool_use_id, self.cwd)
        item = Item(f"approval:{request_id}", self._max_seq + 1, "approval", None, fields)
        self._show(item)
        with self._lock:
            self._pending[request_id] = Pending(request_id, "approval", tool, tool_use_id, tool_input, item.id)
        show_oldest_request(self, request_id)

    def _on_notification(self, data: dict[str, Any]) -> None:
        kind = str(data.get("notification_type") or "")
        with self._lock:
            waiting = bool(self._pending)
        if kind == "idle_prompt" and self._prompted:
            self._stop_at = self._stop_at or time.monotonic()
        elif kind in ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog", "agent_needs_input") and not waiting:
            # The hook for the same prompt may still be starting: judge a few seconds later (``_check``).
            self._unshown = (time.monotonic(), collapse(str(data.get("message") or ""), 300))

    # ---- transcript

    def _poll_transcript(self) -> None:
        path = self._path or find_session_file(self.projects, self.session_id)
        if path is None:
            return
        first = self._path is None
        self._path = path
        try:
            usage = self._usage.poll(path)
            if usage is not None:
                self._emit({"type": "usage.updated", "sessionId": self.session_id, "usage": usage})
        except (OSError, ValueError):
            pass  # A transcript still being written will be retried at the next poll.
        try:
            store = self._store_for(path, self.session_id, self.cwd)
            items, _, cursor = store.page(cursor=self._cursor, before_seq=None, limit=200)
        except OSError:
            return
        self._cursor = cursor
        for item in items:
            self._note_local_result(item)
            known = self._items.get(item.id)
            if known is None and item.kind == "user":
                self._took(item.data.get("text"), item.at)
            if known is not None and known.data.get("requestId") and item.kind in ("question", "approval"):
                item.data = {**item.data, **{k: v for k, v in known.data.items() if k in ("requestId", "answers", "answered", "decision")}}
            self._show(item)
        if items:
            self._last_activity = time.monotonic()
        if first:
            self._session_changed(True)
        if self._context_for is not None:
            try:
                context = asdict(self._context_for(path))
            except (OSError, ValueError):
                return
            if {**context, "updated_at": None} != {**(self._context or {}), "updated_at": None}:
                self._context = context
                self._emit({"type": "context.updated", "sessionId": self.session_id, "context": context})

    @checked("providers.terminal.compact")
    def _note_local_result(self, item: Item) -> None:
        """A /compact turn is over when its boundary (or the command's own output line) shows up in the transcript."""
        if not self._local_command or self._stop_at is not None or not _since(item.at, self._began_at):
            return
        if item.kind == "compaction" and item.data.get("state") == "completed":
            self._prompted, self._stop_at = True, time.monotonic()
        elif item.kind == "notice" and str(item.data.get("text") or "").strip() and not str(item.data.get("text")).startswith("/"):
            self._prompted, self._stop_at = True, time.monotonic()  # e.g. "Not enough messages to compact."

    # ---- messages typed into the turn

    def _took(self, said: Any, at: str | None = None) -> None:
        """Claude Code shows what it began on: a prompt through its hook, or (``at``) a message in its transcript."""
        with self._lock:
            waiting = [steer for steer in self._steers if not steer.taken and (at is None or _since(at, steer.since))]
            # A prompt that reads otherwise than it was typed is still the oldest one: nothing else is typed here.
            took = [steer for steer in waiting if steer.is_in(said)] or (waiting[:1] if at is None else [])
            for steer in took:
                steer.taken = True
        for steer in took:
            self._emit({"type": "steer.taken", "sessionId": self.session_id, "id": steer.id})

    def _awaits_message(self, now: float) -> bool:
        """Whether a finished turn goes on because Claude Code is about to begin on a message typed into it."""
        waiting = [steer for steer in self._steers if not steer.taken]
        if not waiting or self._interrupt_requested:
            return False
        if any(not steer.typed_at for steer in waiting):
            return True
        return now - max(self._stop_at or 0.0, *(steer.typed_at for steer in waiting)) < STEER_TAKE_SECONDS

    def _end_turn(self, now: float) -> bool:
        """End the finished turn. False: a message typed meanwhile comes first; its Enter is pressed again when the box still
        holds it."""
        with self._lock:
            if not self._awaits_message(now):
                self._final, self._done = self._failed_final() if self._failure else ("completed", None, None), True
                return True
            last, quiet = [steer for steer in self._steers if not steer.taken][-1], now - self._screen_at
        if (last.typed_at and self._steer_enters < UNSENT_ENTER_TRIES and quiet >= UNSENT_QUIET_SECONDS
                and now - max(last.typed_at, self._stop_at or 0.0, self._steer_enter_at) >= UNSENT_ENTER_SECONDS
                and self._still_in_box(self._screen_hint(), last.words)):
            self._steer_enters, self._steer_enter_at = self._steer_enters + 1, now
            try:
                self.term.write("\r")
            except (OSError, EOFError):
                pass
        return False

    # ---- deadlines and endings

    def _still_in_box(self, hint: str, typed: str | None = None) -> bool:
        """Whether the screen's last lines show this turn's message still sitting in the prompt box."""
        if "Pasted text #" in hint:
            return True
        words = " ".join(str(typed or self._typed or "").split())
        return bool(words) and words[-24:] in hint

    def _nudge_unsent(self, now: float) -> None:
        """Press Enter when Claude Code shows the message still unsent in its prompt box ("[Pasted text #1 ...]").

        16 Nov: a 6,221-character first message sat in the box unsent until the 45 s start limit failed the chat. Only
        after the message was typed, while no prompt hook has come, the screen has been still for a moment and the box
        visibly holds it; at most UNSENT_ENTER_TRIES presses, UNSENT_ENTER_SECONDS apart."""
        if self._prompted or self._interrupt_requested or not self._started:
            return
        if self._unsent_presses >= UNSENT_ENTER_TRIES or now - self._unsent_pressed_at < UNSENT_ENTER_SECONDS:
            return
        with self._lock:
            quiet = now - (self._screen_at or self._spawned_at)
        if quiet < UNSENT_QUIET_SECONDS or now - self._spawned_at < UNSENT_ENTER_SECONDS:
            return
        if not self._typed_at:
            return
        hint = self._screen_hint()
        if self._still_in_box(hint):
            self._unsent_presses += 1
            self._unsent_pressed_at = now
            try:
                self.term.write("\r")
            except (OSError, EOFError):
                pass
        elif self._retypes < UNSENT_RETYPES and any(mark in hint for mark in INPUT_READY_MARKS):
            # The box is drawn and empty: the paste never reached it. Type the message again.
            self._retypes += 1
            self._unsent_pressed_at = now
            try:
                self._type_message(self._typed or "")
            except (OSError, EOFError):
                return
            self._spawned_at = self._last_activity = time.monotonic()

    def _paste_typed(self, now: float) -> None:
        """Type this turn's message once Claude Code has started (its SessionStart hook came) and its screen is still."""
        if self._typed is None or self._typed_at or self._prompted or self._interrupt_requested:
            return
        with self._lock:
            quiet = now - (self._screen_at or self._spawned_at)
            screen = screen_text("".join(self._screen)) if self._started else ""
        if not self._started or quiet < PASTE_QUIET_SECONDS:
            return
        if not any(mark in screen for mark in INPUT_READY_MARKS) and now - self._spawned_at < INPUT_READY_WAIT_SECONDS:
            return
        if not may_hand_over():
            self._final, self._done = self._stopped_final(), True
            return
        try:
            sent = self._type_message(self._typed)
        except (OSError, EOFError):
            return  # the closed terminal ends the turn through the usual exit path
        if not sent:
            may_hand_over()  # stopped while it was typed, so it was not sent: the broker takes its note back
            return
        self._typed_at = self._spawned_at = self._last_activity = time.monotonic()
        if self._local_command:
            self._prompted = True  # a slash command fires no prompt hook; its transcript ends it, and compacting can take minutes

    def _check(self) -> None:
        if self._done:
            return
        now = time.monotonic()
        gap, self._checked_at = slept(self._checked_at, now), now
        if gap:
            self._spawned_at = min(now, self._spawned_at + gap)
            self._last_activity = min(now, self._last_activity + gap)
            with self._lock:
                for steer in self._steers:
                    steer.typed_at = min(now, steer.typed_at + gap) if steer.typed_at else 0.0
        trust_waiting = self._offer_folder_trust()
        try:
            alive = bool(self.term.isalive())
        except Exception:  # noqa: BLE001
            alive = False
        if alive and not trust_waiting:
            self._paste_typed(now)
            self._nudge_unsent(now)
        if alive and self._stop_at is not None and now - self._stop_at >= STOP_SETTLE_SECONDS:
            self._poll_transcript()
            if self._end_turn(now):
                return
        if self._interrupt_deadline is not None and now >= self._interrupt_deadline:
            self._poll_transcript()
            self._final = self._stopped_final()
            self._done = True
        elif not alive:
            self._read_events()
            self._poll_transcript()
            if self._stop_at is not None:
                self._final = self._failed_final() if self._failure else ("completed", None, None)
            elif self._interrupt_requested:
                self._final = self._stopped_final()
            else:
                self._final = ("failed", self._explain("Claude Code closed before finishing this turn."), "cli_exited")
            self._done = True
        elif not self._prompted and not trust_waiting and now - self._spawned_at > self.startup_timeout:
            what = "did not take the message" if self._started else "did not start"
            self._final = ("failed", self._explain(f"Claude Code {what} in plan-limits mode."), "terminal_blocked")
            self._done = True
        else:
            with self._lock:
                waiting = bool(self._pending)
            if self._unshown is not None and now - self._unshown[0] > 3.0:
                seen_at, text = self._unshown
                self._unshown = None
                if not waiting and self._last_request_at < seen_at - 1.0:
                    self._notice(f"Claude Code asked for something Neyvia can't show here{': ' + text if text else ''}. The turn was stopped; "
                                 "continue it in Claude Code, or switch this chat to Agent SDK credit.", "warning")
                    self.interrupt("Claude Code needed an answer Neyvia can't show.")
                    return
            limit = self.pending_timeout if waiting else self.idle_timeout
            if not self._interrupt_requested and now - self._last_activity > limit:
                self.interrupt(f"No {'answer' if waiting else 'progress'} for {int(limit // 60)} minutes; the turn was stopped.")

    def _failed_final(self) -> tuple[str, str | None, str | None]:
        """What Claude reported; for a used-up plan with the time it opens again, which Claude writes into its transcript."""
        code, text = self._failure
        spent = used_up(last_limit(self._path, self._began_at)) if code == "rate_limited" else None
        if spent:
            code, (self._resets_at, text) = "plan_limit", spent
        return ("failed", text, code)

    def _stopped_final(self) -> tuple[str, str | None, str | None]:
        if self._failure and self._failure[0] == "folder_not_trusted":
            return ("failed", self._failure[1], self._failure[0])
        return ("interrupted", self._interrupt_reason or "Stopped.", None)

    def _explain(self, base: str) -> str:
        hint = self._screen_hint()
        with self._lock:
            screen = " ".join(screen_text("".join(self._screen))[-2000:].split())
        if not self._prompted and (found := claude_refusal.known(screen)):  # its own reason, before "log in" in it is read as signed out
            return found[0]
        lowered = hint.lower()
        if "trust" in lowered and "folder" in lowered:
            return base + " It is asking whether to trust this folder: open the folder once in Claude Code and accept, then try again."
        if "login" in lowered or "sign in" in lowered or "/login" in lowered:
            return base + " It is not signed in on this PC. Sign in to it in Settings, Connections, then try again."
        # The prompt box, not its frame or the mode footer: "⏵⏵ bypass permissions on" in this line made the chat
        # page read "Access is needed" (16 Nov).
        shown = " ".join(re.sub(r"[─━═│┃╭╮╰╯]+", " ", hint.split("⏵⏵")[0]).split())
        if "Pasted text #" in shown or (self._typed_at and self._still_in_box(shown)):
            return base + " Your message was typed into it but stayed unsent in its prompt box."
        return base + (f" Last thing it showed: “{shown[-160:]}”" if shown else "")
