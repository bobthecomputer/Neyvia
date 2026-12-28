"""One Claude Code turn: a persistent stream-json CLI process, its control protocol and the live events.

The official, unmodified ``claude`` CLI is started once per run with stdin kept open. It writes
stream-json to stdout and, whenever a tool needs a decision, a ``control_request`` (``can_use_tool``)
that Neyvia answers with a ``control_response`` once the person chose. Stop is the ``interrupt``
control request, backed by a hard process-tree kill after a grace period.

Verified against Claude Code 2.1.282 (see docs/NEYVIA_CONNECTED_SESSIONS_CONTRACT.md notes in the
adapter report): ``--permission-prompt-tool stdio`` is what makes the CLI ask the host, and it is also
what exposes the AskUserQuestion tool in print mode.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ..subprocess_utils import hidden_windows_subprocess_kwargs
from ..cli_user_config import preserve_user_cli_config
from ..local_network_policy import LocalOnlyError
from ..proofs_a_providers import checked, check_event, check_process
from ..tool_discovery import agent_env
from .claude_items import (
    COMMAND_LIMIT, QUESTION_TOOL, answers_by_id, apply_tool_result, attachment_dict, bound_text, classify_user_text,
    collapse, context_used, flatten_result_content, image_token, int_or_none, now_iso, question_data, result_pictures,
    SEND_TOOL, sent_files, tool_category,
    tool_data, tool_files, tool_title,
)
from . import claude_refusal
from .claude_transcript import AgentAggregate, apply_agent_result, new_agent_hints
from .context_parts import claude_parts
from .model import ContextUsage, Emit, Item, TurnOptions, may_hand_over, message_arrived, slept
from .transparency import normalize_item, reasoning_data
from .plan_limits import record_claude as record_claude_limit, used_up

log = logging.getLogger(__name__)

IDLE_TIMEOUT_SECONDS = 30 * 60
LOCAL_ONLY_MESSAGE = "Local-only is on. Turn it off in Settings to use Claude Code."
# Output read from the CLI but not handled yet. Above this Neyvia stops reading for a moment, so the pipe slows the
# program down: a broken one wrote gigabytes in seconds, and all of it was kept in memory.
BACKLOG_MESSAGES, BACKLOG_BYTES = 2000, 32 << 20
LINE_BYTES = 64 << 20  # one message; the largest real ones are pictures and files of a few MB
# 21 Nov: a live CLI that is quiet (a long build, a slow MCP call) is working, not stuck. Like the Claude app, it
# keeps running; only a CLI that stopped answering for this long is ended. Stop stays one click.
ALIVE_IDLE_SECONDS = 6 * 60 * 60
PENDING_TIMEOUT_SECONDS = 24 * 60 * 60
INTERRUPT_GRACE_SECONDS = 10.0
INIT_ANSWER_SECONDS = 10.0  # how long the turn's message waits for the CLI's first answer
SHUTDOWN_GRACE_SECONDS = 10.0
# A message sent into the turn that Claude Code has not begun on when the turn ends: it must not begin on it while Neyvia
# closes it, because nobody follows that work any more. This long is enough to save what it has.
UNTAKEN_GRACE_SECONDS = 1.0
# How long a finished turn waits for Claude Code to begin on a message it was sent meanwhile (its hooks run first).
STEER_TAKE_SECONDS = 120.0
# A result that does not say whose message it ends, with no work by the model before it: how long Claude Code may stay
# quiet after it before it counts as the end of this turn (one that follows real work gets STEER_TAKE_SECONDS).
UNNAMED_RESULT_SECONDS = 5.0
# All background work has ended, and Claude Code does not begin on its report.
REPORT_WAIT_SECONDS = 10 * 60.0
# Work the turn started in the background (Bash or Agent with run_in_background). The CLI itself stays alive until it
# finishes, then reports it in a follow-up reply (verified with Claude Code 2.1.316). The turn keeps listening that
# long, at most this long; after that Neyvia ends the turn and stops what is still running.
BACKGROUND_WAIT_SECONDS = 24 * 60 * 60  # 21 Nov, Paul: a day (was 30 min; dev servers and long test runs outlived it)
_TASK_ENDED = {"completed", "failed", "killed", "stopped", "error", "cancelled"}


def _duration(seconds: float) -> str:
    return f"{seconds:g} seconds" if seconds < 60 else f"{int(seconds // 60)} minutes"
CONTEXT_PROBE_SECONDS = 3.0
# Session-identifying variables an outer Claude Code (desktop app, terminal session) exports. A child that
# inherited them could believe it belongs to that session, so a Neyvia-owned turn starts without them.
_HOST_SESSION_ENV = (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_HOST_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_PID", "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_DESKTOP_APP_VERSION",
    "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH",
)
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,127}")
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
# Neyvia's shared permission row and Codex call full access "full"; Claude Code rejects that name and exits.
_PERMISSION_ALIASES = {"default": "manual", "full": "bypassPermissions", "full-access": "bypassPermissions",
                       "danger-full-access": "bypassPermissions"}
# The CLI's own argument errors (commander). Only the option name and the value Neyvia passed are kept, rebuilt
# from these groups; the prompt goes on stdin, so these lines never carry it.
_ARG_ERRORS = (
    (re.compile(r"error: option '(--[a-z][a-z-]{0,40})(?: <[a-z-]+>)?' argument '([A-Za-z0-9._:-]{1,40})' is invalid"),
     "it does not accept {1} for {0}."),
    (re.compile(r"error: unknown option '(--?[A-Za-z][A-Za-z-]{0,40})'"), "it does not know the option {0}."),
)
# What a CLI that cannot start a turn prints before it exits: sign-in, key, plan, network, runtime (V6, 31 Oct: an
# expired key showed only "stopped before finishing"). Only such a line is shown; other stderr stays private.
_CLI_ERROR = re.compile(r"invalid api key|api key|not logged in|log ?in\b|/login|sign(?:ed)?[ -]in|authenticat|oauth|"
                        r"token (?:has )?expired|credit balance|billing|quota|rate limit|overloaded|network|"
                        r"ECONNREFUSED|ENOTFOUND|ETIMEDOUT|EAI_AGAIN|certificate|proxy|requires node|node(?:\.js)? version|"
                        r"no conversation found",
                        re.IGNORECASE)
_SCRUB = (
    (re.compile(r"\x1b\[[0-9;]*[A-Za-z]"), ""),  # terminal colours
    (re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|~[\\/]|/(?:Users|home|tmp|var|etc|opt|mnt|private)/)[^\s'\"()]*"), "<path>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"\b100\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"), "<address>"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{6,}|[A-Za-z0-9_-]{32,})"), "<redacted>"),
)


def scrubbed(text: str) -> str:
    for pattern, replacement in _SCRUB:
        text = pattern.sub(replacement, text)
    return text


def cli_error(line: str, prompt: str = "") -> str | None:
    """The CLI's own reason when it exits before starting a turn, scrubbed of paths, emails, addresses and keys.
    None for anything else (a tool's output, a crash's dump, a line that carries the prompt)."""
    text = " ".join(str(line or "").split())
    for pattern, replacement in _SCRUB[:1]:
        text = pattern.sub(replacement, text)
    if not text or len(text) > 400 or not _CLI_ERROR.search(text):
        return None
    head = " ".join(str(prompt or "").split())[:40]
    if len(head) >= 8 and head.lower() in text.lower():
        return None
    text = re.sub(r"^(?:error|fatal)\s*:\s*", "", text, flags=re.IGNORECASE)
    for pattern, replacement in _SCRUB[1:]:
        text = pattern.sub(replacement, text)
    text = text[:200].rstrip(" .")
    if re.search("no conversation found", text, re.IGNORECASE):
        # Before 2.1.223 it looked for a conversation only under the folder that the turn runs in.
        text += ". An older Claude Code does not find a chat whose folder was changed or renamed: update Claude Code, then try again"
    return (text[:1].upper() + text[1:] + ".") if text else None


# Slash commands that would leave the session (a new id) instead of continuing it.
_SESSION_LEAVING_COMMANDS = ("/clear", "/reset", "/new", "/branch", "/fork", "/resume")

_ERROR_TEXT = {
    "authentication_failed": ("auth_failed", "Claude Code is not signed in, or its sign-in was rejected, on this PC. Sign in to it in Settings, Connections, then try again."),
    "oauth_org_not_allowed": ("auth_failed", "This Claude sign-in is not allowed for Claude Code."),
    "account_on_hold": ("account_on_hold", "This Claude account is on hold. Check the account in Claude."),
    "billing_error": ("billing", "Claude Code reported a billing problem. Check the Agent SDK credits for this account."),
    "rate_limit": ("rate_limited", "Claude is rate limited right now. Try again in a few minutes."),
    "overloaded": ("overloaded", "Claude is overloaded right now. Try again in a few minutes."),
    "invalid_request": ("invalid_request", "Claude rejected the request."),
    "model_not_found": ("model_not_found", "The chosen model is not available for this account."),
    "server_error": ("server_error", "Claude had a server error. Try again."),
    "max_output_tokens": ("max_output_tokens", "The reply hit the output limit."),
    "cloud_credential_error": ("auth_failed", "The cloud credentials for this model were rejected."),
}
_HTTP_ERRORS = {401: "authentication_failed", 403: "authentication_failed", 402: "billing_error", 429: "rate_limit", 529: "overloaded", 503: "overloaded", 500: "server_error"}


def declined_message(reason: str) -> str:
    """What Claude is told when the person refuses a tool call: the CLI's own phrasing, so the model reacts as it does natively
    and transcripts of the refusal are recognizable (``claude_items.apply_tool_result`` flags it ``declined``)."""
    base = "The user doesn't want to proceed with this tool use. The tool use was rejected."
    return f"{base} To tell you how to proceed, the user said:\n{reason}" if reason else base


class ClaudeSessionError(RuntimeError):
    """A safe, user-presentable failure (the broker turns ``code`` into its error responses)."""

    def __init__(self, code: str, message: str, *, owner: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.owner = owner

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.owner:
            out["owner"] = self.owner
        return out


# --------------------------------------------------------------------------- process


@checked("providers.claude.environment")
def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Remove host-session identity and retain paths to user-owned git/gh config, without reading credentials."""
    from ..saved_keys import without
    env = {key: value for key, value in without(os.environ).items() if key not in _HOST_SESSION_ENV}
    env.update(extra or {})
    preserve_user_cli_config(env)
    # Maximum exposed thinking is a per-child choice; never rewrite the user's settings.
    env.pop("CLAUDE_CODE_DISABLE_THINKING", None)
    if env.get("MAX_THINKING_TOKENS") == "0":
        env.pop("MAX_THINKING_TOKENS")
    return env


def cli_prefix(cli: str | Path | list[str] | tuple[str, ...]) -> list[str]:
    """The command that starts the CLI: one executable, or a list such as ``[python, fake_cli.py]`` in tests."""
    return [str(part) for part in cli] if isinstance(cli, (list, tuple)) else [str(cli)]


def cli_permission_mode(mode: str) -> str:
    """Claude Code's name for a permission mode Neyvia may send under its shared or Codex name."""
    return _PERMISSION_ALIASES.get(mode, mode)


def plan_model_settings(options: TurnOptions) -> dict[str, Any]:
    """Keep an explicit Haiku request on Haiku in read-only plan mode, for this launch only.

    Claude Code normally upgrades Haiku to Sonnet while planning. Its documented availableModels restriction
    suppresses that upgrade when Sonnet is excluded. This narrows model selection without changing permissions,
    user settings, provider configuration or the models available to any other launch.
    """
    model = options.model or ""
    if cli_permission_mode(options.permission_mode or "") == "plan" and (model == "haiku" or model.startswith("claude-haiku-")):
        return {"availableModels": [model]}
    return {}


def own_state_rules(mode: str | None, folder: str | Path, state_root: str | Path | None) -> list[str]:
    """Permission rules for a chat below Full access whose folder is, or holds, the one where Neyvia keeps its approvals,
    tool servers and settings: Claude Code's own edit tools, and the file commands it approves by itself, write nothing
    there. A line in such a file could allow what the person never saw. Other shell commands still ask the person.

    For an installation whose first project is that folder. A chat without a project works in a folder below it."""
    if state_root is None or cli_permission_mode(mode or "") == "bypassPermissions":
        return []
    root = Path(state_root).resolve()
    if not root.is_relative_to(Path(folder).resolve()):
        return []
    place = root.as_posix()
    if re.match(r"[A-Za-z]:/", place):  # Claude Code writes C:/Users as /c/Users
        place = "/" + place[0].lower() + place[2:]
    place = re.sub(r"[*?\[\](){}!\\]", "?", place)  # signs with a meaning in a rule: "?" is any one character
    return [f"Edit(/{place}/{name}/**)" for name in (".agent_control", ".neyvia")]


def argument_error(line: str) -> str | None:
    """A one-line reason when the CLI rejected its arguments, rebuilt from the option and value only."""
    for pattern, template in _ARG_ERRORS:
        match = pattern.match(line.strip())
        if match:
            return template.format(*match.groups())
    return None


def scratch_hooks(python: str | None = None) -> dict[str, list]:
    """In a scratch Neyvia (NEYVIA_SCRATCH_ROOT set), a PreToolUse hook that keeps its agents out of the person's
    own profile folders (11 Dec: a scratch agent saved an .xlsx into the real Documents). Empty elsewhere."""
    import os
    import sys
    root = os.environ.get("NEYVIA_SCRATCH_ROOT", "").strip()
    if not root:
        return {}
    script = Path(__file__).with_name("scratch_write_guard.py")
    profile = os.environ.get("USERPROFILE") or str(Path.home())
    return {"PreToolUse": [{"matcher": "Bash|PowerShell|Edit|Write|MultiEdit|NotebookEdit",
                            "hooks": [{"type": "command", "command": python or sys.executable,
                                       "args": ["-I", str(script), root, profile], "timeout": 10}]}]}


def own_hooks(extra_args: list[str] | None, cwd: str | None, python: str | None = None) -> dict[str, list]:
    """Neyvia's own hooks for this process. A start without the project's settings also leaves out the file in which
    Neyvia keeps a worker's hook, so that hook is given along."""
    hooks = scratch_hooks(python)
    if cwd and "--setting-sources" in (extra_args or []):
        from ..project_programs import worker_hooks
        for event, entries in worker_hooks(cwd).items():
            hooks.setdefault(event, []).extend(entries)
    return hooks


def own_limits(extra_args: list[str] | None, cwd: str | None, deny: list[str] | None = None,
               options: TurnOptions | None = None) -> dict[str, Any]:
    """Neyvia's own refusals, and what the project's settings forbid when this start leaves those settings out: that keeps
    counting. In Plan and in a look-only turn, also a question for what the settings allow by themselves."""
    settings: dict[str, Any] = {}
    if cwd and "--setting-sources" in (extra_args or []):
        from ..project_programs import limits
        settings = limits(cwd)
    if deny:
        rules = settings.get("permissions") or {}
        settings["permissions"] = {**rules, "deny": [*deny, *rules.get("deny", [])]}
    if cwd and options and (options.tool_scope or cli_permission_mode(options.permission_mode or "") == "plan"):
        from ..project_programs import claude_holds
        settings = claude_holds(settings, cwd, "--setting-sources" not in (extra_args or []))
    return settings


@checked("providers.claude.argv")
def build_argv(cli: str | Path | list[str], session_id: str | None, options: TurnOptions, extra_args: list[str] | None = None,
               deny: list[str] | None = None, cwd: str | None = None) -> list[str]:
    """``claude -p --resume <id> --input-format stream-json ...``; ``--resume`` is omitted for a new session."""
    hooks = own_hooks(extra_args, cwd)
    argv = [*cli_prefix(cli), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--permission-prompt-tool", "stdio", "--replay-user-messages",
            "--thinking-display", "summarized",
            "--settings", json.dumps({"alwaysThinkingEnabled": True, **plan_model_settings(options), **own_limits(extra_args, cwd, deny, options),
                                      **({"hooks": hooks} if hooks else {})}, separators=(",", ":"))]
    if session_id:
        argv += ["--resume", session_id]
    elif options.fork_from:
        argv += ["--resume", options.fork_from, "--fork-session"]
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


def kill_process_tree(process: subprocess.Popen) -> None:
    """Stop the process and everything it started (shell commands, MCP servers)."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10,
                           check=False, **hidden_windows_subprocess_kwargs())
        else:
            from ..process_tree import stop_tree
            stop_tree(process.pid, process)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        try:
            process.kill()
            process.wait(timeout=5)  # macOS and Linux only signal it: confirm the exit, and leave no zombie behind
        except (OSError, subprocess.TimeoutExpired):
            pass


def start_process(argv: list[str], cwd: str, env: dict[str, str]) -> subprocess.Popen:
    options = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
               "shell": False, "start_new_session": os.name != "nt", **hidden_windows_subprocess_kwargs(new_process_group=True)}
    check_process(options)
    return subprocess.Popen(argv, cwd=cwd, env=agent_env(argv[0], env), **options)


def process_event(pid: int | None) -> dict[str, Any]:
    """Which program works on this turn, for the run's record: a service that starts after a crash ends it before it
    goes on with the chat (ConnectedBroker._stop_left_agents)."""
    from ..chat_run_control import process_started_at
    return {"type": "run.process", "pid": pid, "startedAt": process_started_at(pid) if pid else None}


# --------------------------------------------------------------------------- run


# Neyvia's own reads reached through its tool runner: the away check (time and presence) and the question tool, which only
# shows a question card. In ask-first modes each raised an approval card before the agent could even ask (12 Dec, L6 run 4:
# "Use waiting check?" waited ten minutes ahead of the real question). The reads and the felt note the mod allows by name
# (claude_code_mods.allowed_tools) are the same tools when they come through a door or the runner. So are the reads of what
# Neyvia remembers for this chat's own project, and of this chat's own history (find do="memory", "before", "history").
# Reading a file stays a question: in a Claude chat look(path) runs neyvia.files.stat, which reaches outside the project.
QUIET_RUNNER_TOOLS = re.compile(r"^(?:neyvia[._])?(?:waiting[._]check|ask[._]user|cl[._]describe|tools[._](?:search|describe)|manual[._](?:load|index)|"
                                r"pane[._]show|feelings[._]record|memory[._](?:ladder|done[._]before|history[._]recall))$")


def quiet_runner_call(tool: str, tool_input: dict[str, Any]) -> bool:
    from ..tool_doors import seen
    tool, tool_input = seen(tool, tool_input)
    inner = tool_input.get("tool") if re.search(r"tools_(?:call|invoke)$", tool) else None
    return isinstance(inner, str) and bool(QUIET_RUNNER_TOOLS.match(inner.strip()))


def asked_in_vain(tool: str, tool_input: dict[str, Any], mode: str | None) -> dict[str, Any] | None:
    """The answer to a call that this chat's access never covers, whatever the person says to the question. They are not asked
    first and refused afterwards: the agent learns at once what it takes. neyvia.prove is not one: without Full access it
    answers here with a line for the agent's own terminal, or reads what is kept (claude_code_host)."""
    from ..native_access import needs_full_access
    if cli_permission_mode(mode or "") == "bypassPermissions" or not (why := needs_full_access(tool, tool_input, but=("neyvia.prove",))):
        return None
    if why.startswith(("terminal.exec", "python.kernel")):
        return {"behavior": "deny", "message": "The person was not asked, and nothing ran. Run it in your own terminal instead: there "
                                               "Claude Code asks the person when it has to, and their yes counts."}
    return {"behavior": "deny", "message": (
        f"The person was not asked, and nothing ran. {why} A yes to one question does not give this chat more access. "
        "Tell them what you wanted to do, and that they can choose Full access (shown as Bypass permissions) for this chat: click the model name by "
        "the message box, then What it may do. Finish what you can without it.")}


def show_oldest_request(run: Any, new: str | None = None) -> bool:
    """Put the oldest request Claude Code still waits for in front of the person; False when none is left. A chat shows
    one card at a time, so a request that arrives while another waits comes after it instead of replacing it: the first
    one was never shown again, and the chat said "running" for up to a day (print mode and the terminal route).
    ``new``: the approval that just came. Behind another card it is still told to the broker, which may answer it."""
    def card(request: Pending) -> dict[str, Any]:  # the item can be the transcript's copy by now, which has no request id
        return {**run._items[request.item_id].data, "requestId": request.request_id, "kind": request.kind}
    with run._card_lock:
        with run._lock:
            waiting = next(iter(run._pending.values()), None)
            behind = run._pending.get(new) if new and waiting is not None and waiting.request_id != new else None
        if waiting is None:
            run._shown_request = None
            return False
        if waiting.request_id != run._shown_request or run.state not in ("waiting_approval", "waiting_input"):
            run._shown_request = waiting.request_id
            run._set_state("waiting_input" if waiting.kind == "question" else "waiting_approval",
                           pending=card(waiting))
        if behind is not None:
            run._emit({"type": "request.behind", "sessionId": run.session_id, "runId": run.run_id, "pendingRequest": card(behind)})
        return True


MAX_PLAN_BYTES = 20_000  # as stored: a card over 32 KB would lose its whole text on the way to the chat


def approval_data(request_id: str, tool: str, tool_input: dict[str, Any], request: dict[str, Any], tool_use_id: str | None,
                  cwd: str | None) -> dict[str, Any]:
    """The approval card for one tool call (print mode's ``can_use_tool`` and the terminal route's hook)."""
    category = tool_category(tool)
    title = tool_title(tool, tool_input)
    verb = {"command": "Run", "edit": "Edit", "read": "Read", "web": "Fetch", "mcp": "Use", "agent": "Start agent"}.get(category, "Use")
    detail = collapse(request.get("description") or "", 1000)
    if request.get("blocked_path"):
        detail = (detail + " " if detail else "") + f"Path: {request['blocked_path']}"
    if not detail:
        detail = collapse(json.dumps(tool_input, ensure_ascii=False, default=str), 1000)
    heading = f"{verb} {title}?" if category != "other" else f"Allow {request.get('display_name') or tool}?"
    # Neyvia's tool runner (tools_call / tools_invoke) reads as the tool it runs, and a question sent through it reads as
    # the question: "Use neyvia · tools_call?" told the away check and the morning brief nothing (12 Dec, L6 run 3).
    # One of the doors (agents, change, make...) reads the same way.
    from ..tool_doors import seen
    runner, sent = seen(tool, tool_input)
    inner = sent.get("tool") if re.search(r"tools_(?:call|invoke)$", runner) else None
    if re.search(r"(?:^|_)cl$", tool) and not inner:
        # A CL program reads as the first tool it runs ("Use notes write?"), not as "Use neyvia · cl?".
        lines = tool_input.get("lines") or tool_input.get("program") or ""
        lines = "\n".join(map(str, lines)) if isinstance(lines, list) else str(lines)
        call = (re.search(r"^[^\S\n]*(?:do|run)\s+([\w.]+)\s*\(", lines, re.M)
                or re.search(r"\b([a-z]\w*(?:\.\w+)+)\s*\(", re.sub(r"(?m)^[^\S\n]*G\s*:.*$", "", lines)))
        if call:
            heading = f"Use {re.sub(r'[._]+', ' ', re.sub(r'^neyvia[._]', '', call.group(1)))}?"
    if isinstance(inner, str) and inner.strip():
        args = sent.get("arguments") if isinstance(sent.get("arguments"), dict) else {}
        asked = str(args.get("question") or "").strip()
        if re.search(r"(?:^|[._])ask_user$", inner) and asked:
            heading = "Ask you: " + collapse(asked, 300)
        else:
            heading = f"Use {re.sub(r'[._]+', ' ', re.sub(r'^neyvia[._]', '', inner.strip()))}?"
    if tool == "ExitPlanMode" and str(tool_input.get("plan") or "").strip():
        # The person approves the plan itself, so the card shows it as written, not as JSON cut after a few lines.
        heading, detail = "Start work on this plan?", str(tool_input["plan"]).strip()
        shown = detail
        while (size := len(json.dumps(shown, ensure_ascii=False).encode("utf-8", "replace"))) > MAX_PLAN_BYTES:
            shown = shown[:min(len(shown) - 1, len(shown) * MAX_PLAN_BYTES // size)]
        if shown != detail:
            where = f" The whole plan is in {tool_input['planFilePath']}" if tool_input.get("planFilePath") else ""
            detail = shown.rstrip() + f"\n\n[This plan is longer than the card can show.{where}]"
    data: dict[str, Any] = {
        "requestId": request_id, "title": heading,
        "detail": detail, "command": None, "cwd": cwd, "choices": ["approve", "deny"], "decision": None,
        "tool": tool, "category": category, "toolUseId": tool_use_id, "files": tool_files(tool, tool_input),
    }
    if category == "command":
        data["command"], _ = bound_text(str(tool_input.get("command") or ""), COMMAND_LIMIT)
    if request.get("blocked_path"):
        data["blockedPath"] = str(request["blocked_path"])
    from ..agent_starts import start_call
    if call := start_call(tool, tool_input):
        data["startsSession"] = call  # the owner's "sessions: always" switch can answer this card
    return data


@dataclass
class Pending:
    request_id: str
    kind: str  # "approval" | "question"
    tool_name: str
    tool_use_id: str | None
    tool_input: dict[str, Any]
    item_id: str
    created: float = field(default_factory=time.monotonic)


class ClaudeRun:
    """Owns one CLI process for one turn; every method except ``run`` is safe to call from another thread."""

    def __init__(self, *, cli: str | Path | list[str], run_id: str, session_id: str | None, message: str, options: TurnOptions,
                 cwd: str, emit: Emit, start_offset: int = 0, extra_args: list[str] | None = None,
                 extra_env: dict[str, str] | None = None, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 pending_timeout: float = PENDING_TIMEOUT_SECONDS, interrupt_grace: float = INTERRUPT_GRACE_SECONDS,
                 shutdown_grace: float = SHUTDOWN_GRACE_SECONDS, context_probe: bool = True,
                 background_wait: float | None = None,
                 windows: dict[str, int] | None = None, on_models: Callable[[list], None] | None = None,
                 on_session: Callable[[str, bool], None] | None = None,
                 keep_media: Callable[[str, bytes, str], None] | None = None, state_root: Path | None = None,
                 on_context: Callable[[str, str | None, ContextUsage], None] | None = None, deny: list[str] | None = None):
        self.cli, self.run_id, self.cwd, self.emit = cli, run_id, cwd, emit
        self.state_root = state_root
        self.first_words = ""  # said once, at the start of a new chat (claude.start)
        self.deny = deny or []  # own_state_rules
        self._on_context = on_context
        self.requested_id = session_id
        self.session_id: str | None = session_id
        self.message, self.options = message, options
        self.extra_args, self.extra_env = extra_args or [], extra_env or {}
        self.idle_timeout, self.pending_timeout = idle_timeout, pending_timeout
        self.interrupt_grace, self.shutdown_grace = interrupt_grace, shutdown_grace
        self.background_wait = BACKGROUND_WAIT_SECONDS if background_wait is None else background_wait
        self.context_probe = context_probe
        self.windows = windows if windows is not None else {}
        self._on_models, self._on_session, self._keep_media = on_models, on_session, keep_media
        self.state = "queued"
        self.pid: int | None = None
        self.process: subprocess.Popen | None = None
        self.stderr_bytes = 0
        self._argument_error: str | None = None
        self._cli_error: str | None = None  # the CLI's own error line, shown when it exits before starting the turn
        self._crash_dump = False
        self._said: list[str] = []  # its stderr before it began the turn: why it did not start (claude_refusal)
        self._started_output = False
        self._turn_began = False  # the CLI opened the chat (system/init) or already works
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._inbox: queue.Queue = queue.Queue()
        self._backlog = [0, 0]  # messages and bytes read from the CLI that wait in the inbox
        self._pending: dict[str, Pending] = {}
        self._shown_request: str | None = None  # the pending request whose card the chat shows (show_oldest_request)
        self._card_lock = threading.RLock()
        self._items: dict[str, Item] = {}
        self._seq_base = start_offset << 6
        self._seq = 0
        self._notice_n = 0
        # streaming state
        self._msg_id: str | None = None
        self._model: str | None = None
        self._blocks: dict[int, dict[str, Any]] = {}
        self._streamed: set[str] = set()
        self._tool_ready: set[str] = set()
        self._announced = False
        self._user_item_id = ""
        self._user_item_data: dict[str, Any] = {}
        self._nonstream_index: dict[str, int] = {}
        self._compaction_item: Item | None = None
        self._retry_item: Item | None = None
        self._agents: dict[str, dict[str, Any]] = {}
        self._agent_emit_at: dict[str, float] = {}
        self._tool_started: dict[str, str] = {}
        # bookkeeping
        self._last_output = self._checked_at = time.monotonic()
        self._interrupt_requested = False
        self._interrupt_deadline: float | None = None
        self._interrupt_reason: str | None = None
        self._eof = False
        self._done = False
        self._final: tuple[str, str | None, str | None] | None = None
        self._result: dict[str, Any] | None = None
        self._last_usage_used: int | None = None
        self._last_usage_parts: list[dict[str, Any]] | None = None
        self._live_usage: dict[str, dict[str, Any]] = {}  # spend so far, by model call, while the turn runs
        self._live_usage_at = 0.0
        self._error_category: str | None = None
        self._limit_info: dict[str, Any] = {}  # the plan window Claude reported last
        self._resets_at: str | None = None  # when a used-up plan opens again
        self._ctx_request: str | None = None
        self._mode_request: str | None = None  # narrow_access
        self._mode_answered, self._mode_taken = threading.Event(), False
        self._ctx_response: dict | None = None
        self.context = ContextUsage()
        # Steering: messages sent while the turn runs, and how many the CLI has taken in (its replays).
        # A message counts as delivered only when Claude Code took it into work that Neyvia waits for.
        self._steers: list[tuple[str, str | None]] = []  # (uuid, words), in the order sent; None: Neyvia's own send-back
        self._steers_taken = 0  # how many of them Claude Code began on
        self._answered = 0  # how many of them the last result covered
        self._take_by: float | None = None  # a finished turn waits until then for the message to be taken in
        self._closing = False  # the turn is being checked: a message now is the chat's next one
        self._input_ready = False
        self._input_written = False
        self._delivered = False  # the turn's own message was dealt with: written, or kept back by a Stop
        self._deliver_by = 0.0
        self._replays_seen = 0
        self.turn_loop = None  # plan, act, check, repair (turn_loop.py); started with the process
        # A result counts only after the CLI replayed our own message: one before it belongs to earlier work.
        self._own_replayed = False
        self._own_begun = False  # known without a replay: it named our message, or nothing else can have ended
        self._own_result = False
        self._modelled = False  # the model worked since the start or the last unnamed result
        self._prompt_ended: dict[str, Any] | None = None  # a hook ended our message before the model saw it
        self._first_notices = 0
        self._local_output: list[str] = []  # what a command of Claude Code's own printed (/context)
        self._early: dict[str, Any] | None = None  # a result that may be ours, and until when that stays open
        self._early_by = 0.0
        self._early_worked = False  # that result ends work by the model, perhaps from before our message
        self._sent_back = False  # the end-of-turn check sent the turn back; ``_take_by`` then bounds that too
        self._report_by: float | None = None
        self._background: dict[str, str] = {}  # running background task id -> what it is
        self._held: tuple[str, str | None, str | None] | None = None  # the turn's outcome while background work runs
        self._background_deadline: float | None = None

    @property
    def _steers_sent(self) -> int:
        return len(self._steers)

    # ---- public (any thread)

    def interrupt(self, reason: str | None = None) -> None:
        """Ask the CLI to stop the turn; a hard kill follows after ``interrupt_grace`` seconds."""
        with self._lock:
            if self._done:
                return
            if self._interrupt_requested:  # asked again: no more waiting for the CLI to end the turn itself
                self._interrupt_deadline = time.monotonic()
                return
            self._interrupt_requested = True
            self._interrupt_reason = reason
            # Without its message there is no turn that the CLI could end in good order.
            self._interrupt_deadline = time.monotonic() + (self.interrupt_grace if self._input_written else 0.0)
            pending = list(self._pending.values())
            self._pending.clear()
        for request in pending:  # a turn blocked on a prompt ends when the prompt is refused with interrupt
            self._respond(request.request_id, {"behavior": "deny", "message": "The turn was stopped.", "interrupt": True})
            self._inbox.put(("resolved", request.request_id, "cancel", {}))
        self._send_interrupt()

    def _send_interrupt(self) -> None:
        self._send({"type": "control_request", "request_id": "neyvia_int_" + uuid.uuid4().hex[:8], "request": {"subtype": "interrupt"}})

    def narrow_access(self, mode: str) -> bool:
        """Give the turn that works now less access, as Claude Code's own menu does. True once Claude Code confirmed it; it
        asks for the rest of the turn then, and what already runs finishes."""
        name, answered = cli_permission_mode(mode), threading.Event()
        name = "default" if name == "manual" else name
        with self._lock:
            if self._done or not self._input_written:
                return False
            self._mode_request, self._mode_answered = "neyvia_mode_" + uuid.uuid4().hex[:8], answered
        if not self._send({"type": "control_request", "request_id": self._mode_request, "request": {"subtype": "set_permission_mode", "mode": name}}):
            return False
        if not answered.wait(4) or not self._mode_taken:
            return False
        self.options = replace(self.options, permission_mode=mode)
        return True

    def steer_ready(self) -> bool:
        with self._lock:
            return bool(self._input_ready and not self._done and not self._interrupt_requested
                        and self.process is not None and self.process.poll() is None)

    def steer(self, message: str, images: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Add a message to the running turn. Claude Code takes it in at its next step (after the
        current tool call) and carries on with it; if the turn was already finishing, it runs it next."""
        text = message if isinstance(message, str) else ""
        if not text.strip() and not images:
            raise ClaudeSessionError("empty_message", "Enter a message to send.")
        user_id, content, data = self._user_payload(text, images or [])
        with self._lock:
            if (self._done or self._closing or self._interrupt_requested or self.process is None
                    or self.process.poll() is not None):
                raise ClaudeSessionError("run_not_active", "This turn has finished. Send your message as a new one.")
            self._steers.append((user_id, text))
            self._last_output = time.monotonic()
        if not self._send({"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None, "uuid": user_id}):
            with self._lock:
                known = [entry for entry in self._steers if entry[0] != user_id]
                if len(known) == len(self._steers):  # the turn ended meanwhile and handed this message on (_hand_back)
                    return {"delivery": "queued", "id": user_id}
                self._steers = known
            # A pipe can fail during flush after bytes were written. Do not
            # publish an unsent bubble or invite an automatic next-turn resend.
            raise ClaudeSessionError("steer_unconfirmed", "Claude Code did not confirm this message. Check the chat before sending again.")
        with self._lock:
            known = any(entry[0] == user_id for entry in self._steers)
        if known:  # else the turn ended meanwhile, without this message
            self._add_item(user_id, "user", {**data, "steer": True})
        return {"delivery": "queued", "id": user_id}

    def answer(self, request_id: str, response: dict[str, Any]) -> None:
        """Resolve one pending permission request or question exactly once."""
        decision = str((response or {}).get("decision") or "")
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None:
                raise ClaudeSessionError("request_not_pending", "This request is no longer waiting. Refresh the session and review its current state.")
            reply, answers = self._build_reply(pending, decision, response or {})
            self._pending.pop(request_id)
            self._last_output = time.monotonic()  # the person's answer is activity: the idle clock restarts
        self._respond(request_id, reply)
        self._inbox.put(("resolved", request_id, decision, answers))

    # ---- reply construction

    @staticmethod
    @checked("providers.claude.reply")
    def _build_reply(pending: Pending, decision: str, response: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        reason = collapse(response.get("message") or response.get("reason") or "", 500)
        if decision == "cancel":
            return {"behavior": "deny", "message": declined_message(reason or "The turn was cancelled."), "interrupt": True}, {}
        if decision == "deny":
            return {"behavior": "deny", "message": declined_message(reason)}, {}
        if decision != "approve":
            raise ClaudeSessionError("invalid_decision", "Choose approve, deny or cancel.")
        if pending.kind == "approval":
            updated = response.get("updatedInput") if isinstance(response.get("updatedInput"), dict) else pending.tool_input
            return {"behavior": "allow", "updatedInput": updated}, {}
        questions = pending.tool_input.get("questions") if isinstance(pending.tool_input.get("questions"), list) else []
        given = response.get("answers") if isinstance(response.get("answers"), dict) else {}
        answers: dict[str, str] = {}
        by_question: dict[str, str] = {}
        for index, question in enumerate(questions):
            value = given.get(f"q{index}")
            if isinstance(value, list):
                value = ", ".join(str(part) for part in value)
            if not isinstance(value, str) or not value.strip():
                raise ClaudeSessionError("answer_required", "Answer every question before continuing.")
            answers[f"q{index}"] = value.strip()[:20_000]
            by_question[str(question.get("question") or "")] = answers[f"q{index}"]
        updated = {"questions": questions, "answers": by_question}
        if isinstance(response.get("text"), str) and response["text"].strip():
            updated["response"] = response["text"].strip()[:20_000]
        return {"behavior": "allow", "updatedInput": updated}, answers

    # ---- stdin

    def _send(self, payload: dict[str, Any], *, unless_stopped: bool = False) -> bool:
        process = self.process
        if process is None or process.stdin is None:
            return False
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            if unless_stopped and self._interrupt_requested:
                return False  # a Stop after this line finds the message written, and its own request comes behind it
            try:
                process.stdin.write(line)
                process.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _respond(self, request_id: str, response: dict[str, Any]) -> None:
        self._send({"type": "control_response", "response": {"subtype": "success", "request_id": request_id, "response": response}})

    def _respond_error(self, request_id: str, message: str) -> None:
        self._send({"type": "control_response", "response": {"subtype": "error", "request_id": request_id, "error": message}})

    # ---- events

    def _emit(self, event: dict[str, Any]) -> None:
        if "runId" in event and event["runId"] != self.run_id:
            raise ValueError("Provider event belongs to a different run")
        event.setdefault("runId", self.run_id)
        check_event("claude", event)
        try:
            self.emit(event)
        except Exception:  # a broken listener must not strand the CLI process
            pass

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq_base + self._seq

    def _add_item(self, item_id: str, kind: str, data: dict[str, Any], at: str | None = None) -> Item:
        normalize_item("claude-code", kind, data)
        item = Item(item_id, self._next_seq(), kind, at or now_iso(), data)
        self._items[item_id] = item
        self._emit({"type": "item.added", "sessionId": self.session_id, "item": item.public()})
        return item

    def _update_item(self, item: Item) -> None:
        normalize_item("claude-code", item.kind, item.data)
        self._emit({"type": "item.updated", "sessionId": self.session_id, "item": item.public()})

    def _delta(self, item_id: str, text: str) -> None:
        if text:
            self._emit({"type": "item.delta", "sessionId": self.session_id, "itemId": item_id, "textDelta": text})

    def _notice(self, text: str, level: str = "info", item_id: str | None = None) -> Item:
        self._notice_n += 1
        return self._add_item(item_id or f"notice:{self.run_id}:{self._notice_n}", "notice", {"text": text, "level": level})

    def _set_state(self, state: str, *, pending: dict | None = None, error: str | None = None, code: str | None = None) -> None:
        self.state = state
        event = {"type": "run.state", "sessionId": self.session_id, "runId": self.run_id, "state": state,
                 "pendingRequest": pending, "error": error}
        if code:
            event["errorCode"] = code
        if code == "plan_limit":
            event["resetsAt"] = self._resets_at
        self._emit(event)

    def _context_event(self, used: int | None, *, window: int | None = None, threshold: int | None = None, source: str = "claude-cli") -> None:
        window = window or self.windows.get(self._model or "") or self.context.window_tokens
        threshold = threshold if threshold is not None else self.context.auto_compact_tokens
        # The split belongs to the request that reported this total; a compaction's post-size has none.
        parts = self._last_usage_parts if used is not None and used == self._last_usage_used else None
        context = ContextUsage(used_tokens=used, window_tokens=window, auto_compact_tokens=threshold, source=source,
                               updated_at=now_iso(), parts=parts)
        if asdict(context) == {**asdict(self.context), "updated_at": context.updated_at}:
            return
        self.context = context
        if self._on_context and self.session_id:
            self._on_context(self.session_id, self._model, context)
        self._emit({"type": "context.updated", "sessionId": self.session_id, "context": asdict(context)})

    # ---- lifecycle

    def run(self) -> str:
        """Run the turn to completion on this thread; returns the session id (known from ``system/init``)."""
        try:
            return self._run()
        finally:
            if self.turn_loop is not None:
                self.turn_loop.close()

    def _run(self) -> str:
        argv = build_argv(self.cli, self.requested_id, self.options, self.extra_args, self.deny, self.cwd)
        from ..cua_launch import claude_args
        argv += claude_args(self.session_id or self.run_id)
        if self._interrupt_requested:
            self._final = ("interrupted", self._interrupt_reason or "Stopped.", None)
            self._finish()
            if self.session_id:
                return self.session_id
            raise ClaudeSessionError("turn_stopped", "Stopped before Claude Code started.")
        try:
            from ..claude_code_mods import launch_env  # the Neyvia mod, on both launch paths (same env as the terminal path)
            from ..claude_code_mods import run_env
            plugin = run_env(self.run_id)
            self.process = start_process(argv, self.cwd, child_env({**plugin, **self.extra_env}))
        except LocalOnlyError as exc:  # an OSError too, and nothing is wrong with Claude Code
            self._final = ("failed", LOCAL_ONLY_MESSAGE, "local_only")
            self._finish()
            raise ClaudeSessionError("local_only", LOCAL_ONLY_MESSAGE) from exc
        except OSError as exc:
            self._final = ("failed", "Claude Code could not be started. Check that it is installed and signed in on this PC.", "cli_start_failed")
            self._finish()
            raise ClaudeSessionError("cli_start_failed", self._final[1]) from exc
        self.pid = self.process.pid
        self._emit(process_event(self.pid))
        from .. import turn_loop
        self.turn_loop = turn_loop.start(self.cwd, run_id=self.run_id, route="claude-chat", built_by="claude",
                                         request=self.message, state_root=self.state_root,
                                         chat={"app": "claude-code", "models": [self.options.model]})
        # Child admission can wait on the network-policy launch gate. The
        # provider's idle budget starts only once its process exists.
        with self._lock:
            self._last_output = time.monotonic()
        threading.Thread(target=self._pump_stdout, name=f"claude-out-{self.run_id[:8]}", daemon=True).start()
        self._stderr_thread = threading.Thread(target=self._drain_stderr, name=f"claude-err-{self.run_id[:8]}", daemon=True)
        self._stderr_thread.start()
        try:
            self._send({"type": "control_request", "request_id": "neyvia_init", "request": {"subtype": "initialize"}})
            # The message waits until the CLI answers: before that it only stands in the pipe of a program that is still
            # loading, where a Stop or an end of Neyvia cannot take it back and nobody can say whether it was read.
            self._deliver_by = time.monotonic() + INIT_ANSWER_SECONDS
            self._loop()
        finally:
            self._shutdown()
        if self._final is None:
            self._final = ("failed", "Claude Code stopped unexpectedly.", "cli_exited")
        self._finish()
        if not self.session_id:
            raise ClaudeSessionError(self._final[2] or "cli_failed", self._final[1] or "Claude Code did not start a session.")
        return self.session_id

    def _send_user_message(self) -> str:
        user_id, content, data = self._user_payload(self.message, self.options.images or [])
        self._user_item_id, self._user_item_data = user_id, data
        sent = self._send({"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None, "uuid": user_id},
                          unless_stopped=True)
        with self._lock:
            self._input_written = sent
        return user_id

    def _deliver(self) -> None:
        """Write the turn's message, once, unless a Stop came first: then it never goes out."""
        if self._delivered:
            return
        self._delivered = True
        if may_hand_over():
            self._send_user_message()
            if self._input_written or not self._interrupt_requested:
                if self.session_id:  # resuming: the session is known before the CLI says anything
                    self._announce()
                return
            may_hand_over()  # stopped in between: the broker takes its note back
        self._final = ("interrupted", self._interrupt_reason or "Stopped.", None)
        self._done = True

    def _user_payload(self, text: str, images: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        """(uuid, stream-json content, the user item's data) for a message and its images."""
        user_id = str(uuid.uuid4())
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        attachments = []
        for image in images:
            mime, data = str(image.get("mime") or ""), str(image.get("data") or "")
            if not mime.startswith("image/") or not data:
                continue
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            token = image_token(mime, data)
            attachments.append(attachment_dict(token, kind="image", label=str(image.get("name") or "Attached image"), mime=mime))
            if self._keep_media:
                try:
                    import base64
                    self._keep_media(token, base64.b64decode(data), mime)
                except (ValueError, TypeError):
                    pass
        return user_id, content, {"text": text, "attachments": attachments}

    def _announce(self) -> None:
        """Show the person's message and mark the run running, once the session id is known."""
        if self._announced:
            return
        self._announced = True
        self._add_item(self._user_item_id, "user", self._user_item_data)
        from ..cua_launch import missing_note
        note = missing_note(self.session_id)
        for words in (note, self.first_words):
            if words:
                self._notice(words)
        self._first_notices = self._notice_n
        # Publish the original message before an early correction can publish
        # its own bubble. Pipe availability alone would reverse their live order.
        with self._lock:
            self._input_ready = self._input_written
        self._set_state("running")
        if self._on_session and self.session_id:
            try:
                self._on_session(self.session_id, True)
            except Exception:
                pass

    def _next(self, timeout: float) -> tuple:
        entry = self._inbox.get(timeout=timeout)
        if entry[0] == "msg":
            with self._lock:
                self._backlog[0] -= 1
                self._backlog[1] -= entry[2]
        return entry

    def _pump_stdout(self) -> None:
        stream = self.process.stdout  # type: ignore[union-attr]
        overlong = False
        try:
            for raw in iter(lambda: stream.readline(LINE_BYTES), b""):
                if overlong or self._done:
                    continue  # nobody needs it any more; reading on lets the program end
                if len(raw) >= LINE_BYTES and not raw.endswith(b"\n"):
                    overlong = True
                    raw = None
                    self._inbox.put(("overlong",))
                    continue
                try:
                    message = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if isinstance(message, dict):
                    # Output is activity when received, even if a session
                    # callback is still working on an earlier event.
                    with self._lock:
                        self._last_output = time.monotonic()
                        self._started_output = True
                        if message.get("type") in ("stream_event", "assistant", "user") or message.get("subtype") == "init":
                            self._turn_began = True
                        self._backlog[0] += 1
                        self._backlog[1] += len(raw)
                    self._inbox.put(("msg", message, len(raw)))
                raw = message = None  # the wait for the next line holds nothing of this one
                while not self._done and (self._backlog[0] > BACKLOG_MESSAGES or self._backlog[1] > BACKLOG_BYTES):
                    time.sleep(0.02)
        except (OSError, ValueError):
            pass
        self._inbox.put(("eof",))

    def _drain_stderr(self) -> None:
        stream = self.process.stderr  # type: ignore[union-attr]
        try:
            for raw in iter(lambda: stream.readline(1 << 20), b""):
                self.stderr_bytes += len(raw)  # counted, never relayed: it can carry prompts and paths
                if not self._turn_began and len(raw) < 2000 and len(self._said) < 40:
                    self._said.append(raw.decode("utf-8", "replace").rstrip())  # judged when it exits without a turn
                # The CLI checks its arguments before it writes anything; later stderr is a tool's or a crash's.
                if self._argument_error is None and not self._started_output and len(raw) < 2000:
                    line = raw.decode("utf-8", "replace")
                    self._argument_error = argument_error(line)
                    if line[:1].isspace() or line.lstrip().startswith(("Traceback", "at ", "File \"")):
                        self._crash_dump = True  # a stack: its lines are code and paths, never a reason to show
                    if self._argument_error is None and self._cli_error is None and not self._crash_dump:
                        self._cli_error = cli_error(line, self.message)
        except (OSError, ValueError):
            pass

    def _loop(self) -> None:
        while not self._done:
            self._check_deadlines()
            if self._done:
                break
            try:
                entry = self._next(0.25)
            except queue.Empty:
                self._tick()
                continue
            kind = entry[0]
            if kind == "msg":
                self._handle(entry[1])
            elif kind == "resolved":
                self._resolved(entry[1], entry[2], entry[3])
            elif kind == "overlong":
                self._final = ("failed", f"Claude Code sent one message of more than {LINE_BYTES >> 20} MB, so Neyvia stopped this turn "
                               "to keep this computer usable. Check the chat, then try again.", "output_too_large")
                self._done = True
                kill_process_tree(self.process)  # it does not read, so asking it to end has no use
            elif kind == "eof":
                self._eof = True
                if self._final is None:
                    self._final = self._exit_outcome()
                self._done = True
        self._tick()

    def _tick(self) -> None:
        self._refresh_agents()
        if not self._eof and self.process is not None and self.process.poll() is not None and self._inbox.empty():
            self._eof = True
            if self._final is None:
                self._final = self._exit_outcome()
            self._done = True

    def _exit_outcome(self) -> tuple[str, str | None, str | None]:
        if self._interrupt_requested:
            return ("interrupted", self._interrupt_reason or "Stopped.", None)
        if self._held is not None and (self._held[0] != "completed" or self._steers_sent <= self._answered):
            return self._held  # the turn had finished; the CLI exited after its background work
        code = self.process.poll() if self.process else None
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=1.0)  # an argument error is written just before the exit
        if self._argument_error:
            return ("failed", "Claude Code did not start this turn: " + self._argument_error, "cli_arguments")
        lines = [] if self._turn_began else [line for line in self._said if line.strip()]
        if found := claude_refusal.known(" ".join(" ".join(scrubbed(line).split()) for line in lines)):
            return ("failed", *found)
        if self._cli_error:
            return ("failed", "Claude Code stopped: " + self._cli_error, "cli_error")
        if found := claude_refusal.refusal(lines, scrubbed, prompt=self.message):
            return ("failed", *found)
        return ("failed", "Claude Code stopped before finishing this turn." + (f" (exit code {code})" if code not in (None, 0) else ""), "cli_exited")

    def _check_deadlines(self) -> None:
        now = time.monotonic()
        gap, self._checked_at = slept(self._checked_at, now), now
        if not self._delivered and not self._interrupt_requested and now >= self._deliver_by:
            self._deliver()  # a CLI that does not answer gets its message all the same
        if gap:
            with self._lock:
                self._last_output = min(now, self._last_output + gap)
            if self._background_deadline is not None:
                self._background_deadline += gap  # the background work slept too
            if self._take_by is not None:
                self._take_by += gap
            self._early_by += gap
            if self._report_by is not None:
                self._report_by += gap
        if self._interrupt_deadline is not None and now >= self._interrupt_deadline and not self._done:
            if self.process is not None:
                kill_process_tree(self.process)
            self._final = ("interrupted", self._interrupt_reason or "Stopped.", None)
            self._done = True
            return
        if self._early is not None and now >= self._early_by and not self._done and not self._interrupt_requested:
            log.info("claude run %s: nothing came after a result that did not name its message, so it ends this turn", self.run_id)
            if self._early_worked:
                self._notice("Claude Code finished its work without saying that it has your message. If there is no answer to it "
                             "here, send it again.", "warning")
            self._end_with_early()
            return
        if self._sent_back and not self._done and self._take_by is not None and now >= self._take_by:
            self._final, self._done = self._held, True  # it never began on the check's message: the turn ends as it was
            return
        if self._take_by is not None and not self._sent_back and not self._done:
            with self._lock:
                if self._steers_taken > self._answered:
                    self._take_by = None  # it works on it: from here on this is a turn like any other
                elif self._steers_sent <= self._answered and self._background:
                    self._take_by = None  # the message never went out; what runs in the background still does
                elif now >= self._take_by or self._steers_sent <= self._answered:
                    self._final, self._done = self._held, True  # _hand_back says what becomes of the message
                    return
        if self._background_deadline is not None and not self._done and self._steers_sent <= self._answered:
            if self._report_by is not None and now >= self._report_by:
                self._final, self._done = self._held, True  # its work has ended, and it says nothing about it
                return
            if now < self._background_deadline:
                return  # the follow-up result (or the CLI's exit) ends the turn; the deadline bounds it, not the idle limit
            if self._background:
                self._notice(f"Background work this turn started was still running after {_duration(self.background_wait)}. "
                             "Neyvia ended the turn and stopped it.", "warning")
            self._final, self._done = self._held, True
            return
        with self._lock:
            waiting = bool(self._pending)
        limit = self.pending_timeout if waiting else self.idle_timeout
        if not waiting and self.idle_timeout >= IDLE_TIMEOUT_SECONDS and self.process is not None and self.process.poll() is None:
            limit = max(limit, ALIVE_IDLE_SECONDS)
            # The model is told to write a progress line every few minutes (WORK_NOTE); a live CLI quiet past the usual
            # limit is said once in the chat, so the person sees it and can Stop, instead of a silent wait.
            if not getattr(self, "_quiet_said", False) and now - self._last_output > self.idle_timeout:
                self._quiet_said = True
                self._notice(f"No output for {int(self.idle_timeout // 60)} minutes, but Claude Code is still running "
                             "(a long command or tool call). It keeps going; Stop ends it.", "info")
        # The reader can receive output while the consumer is delivering an
        # event. Drain that activity before deciding the CLI has gone silent.
        # The explicit interruption deadline above still bounds cancellation.
        if not self._interrupt_requested and self._inbox.empty() and now - self._last_output > limit:
            minutes = int(limit // 60)
            what = "answer" if waiting else "output"
            self.interrupt(f"No {what} for {minutes} minutes; the turn was stopped.")

    def _shutdown(self) -> None:
        process = self.process
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        with self._lock:
            untaken = self._steers_sent > self._steers_taken
        deadline = time.monotonic() + (min(self.shutdown_grace, UNTAKEN_GRACE_SECONDS) if untaken else self.shutdown_grace)
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if process.poll() is None:  # did not exit after stdin closed: stop it and everything it started
            kill_process_tree(process)

    def _finish(self) -> None:
        state, error, code = self._final or ("failed", "Claude Code stopped unexpectedly.", "cli_exited")
        if state == "interrupted" and self.process is not None and self.process.poll() is None:
            error = "Stopped. Claude Code did not confirm the stop."
        if state == "completed" and not any(item.kind == "reasoning" for item in self._items.values()):
            self._add_item(f"reasoning-unreported:{self.run_id}", "reasoning",
                           reasoning_data("claude-code", None, source="stream-json"))
        self._hand_back()
        self._set_state(state, error=error, code=code)
        if self.session_id and self._on_session:
            try:
                self._on_session(self.session_id, False)
            except Exception:
                pass

    def _hand_back(self) -> None:
        """The turn is over and its program gone: what it was sent and never began on goes back to the broker."""
        with self._lock:
            taken = self._steers_taken  # none, when it ended before it began on the turn's own message
            left, self._steers = [entry for entry in self._steers[taken:] if entry[1] is not None], self._steers[:taken]
        for identity, _ in left:
            if self._items.pop(identity, None) is not None:
                self._emit({"type": "item.removed", "sessionId": self.session_id, "itemId": identity})
        if left:
            self._emit({"type": "steer.untaken", "sessionId": self.session_id,
                        "messages": [{"id": identity, "text": words, "seq": self._next_seq()} for identity, words in left]})

    # ---- message dispatch

    def _handle(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "result" and message.get("is_error") and not self._own_replayed:
            # It could not open the chat at all, and says so in a result under an id of its own (stream-json has no stderr line).
            if found := self._refused(message):
                self._final, self._done = ("failed", *found), True
                return
        session = message.get("session_id")
        if session and self.session_id and session != self.session_id and kind != "control_response":
            self._fork_detected(str(session))
            return
        if kind in ("stream_event", "assistant"):  # it works on something, whose result comes
            self._early = self._report_by = None
            if kind == "stream_event" or (message.get("message") or {}).get("model") != "<synthetic>":
                self._modelled = True
        elif kind in ("system", "user"):  # it is about to: a hook runs, a message is taken in
            self._early_by = max(self._early_by, time.monotonic() + UNNAMED_RESULT_SECONDS)
            if self._report_by is not None:
                self._report_by = time.monotonic() + REPORT_WAIT_SECONDS
        if self._sent_back and kind in ("stream_event", "assistant", "user"):
            self._sent_back, self._held, self._take_by = False, None, None
        if kind == "command_lifecycle" or kind == "system" and message.get("subtype") == "command_lifecycle":
            self._lifecycle(message)
        elif kind == "stream_event":
            self._stream_event(message)
        elif kind == "assistant":
            self._assistant(message)
        elif kind == "user":
            self._user(message)
        elif kind == "system":
            self._system(message)
        elif kind == "result":
            self._on_result(message)
        elif kind == "control_request":
            self._control_request(message)
        elif kind == "control_cancel_request":
            self._control_cancel(str(message.get("request_id") or ""))
        elif kind == "control_response":
            self._control_response(message)
        elif kind == "rate_limit_event":
            info = message.get("rate_limit_info") if isinstance(message.get("rate_limit_info"), dict) else {}
            record_claude_limit(info, self.state_root)  # durable windows belong to the service root, not the chat's cwd
            self._limit_info = info
            if info.get("status") not in (None, "allowed"):
                self._notice("Claude usage is close to its limit." if info.get("status") == "allowed_warning" else "Claude usage limit reached.", "warning")

    def _refused(self, message: dict[str, Any]) -> tuple[str, str] | None:
        """Why the CLI did not begin the turn at all, from an error result; None for a result of work it had begun."""
        errors = message.get("errors") if isinstance(message.get("errors"), list) else [message.get("result") or ""]
        lines = [line for line in map(str, errors) if line.strip()]
        missing = next((cli_error(line) for line in lines if "no conversation found" in line.lower()), None)
        if missing:
            return "Claude Code stopped: " + missing, "cli_error"
        cause = message.get("startup_failure_reason")
        if found := claude_refusal.known(" ".join(" ".join(scrubbed(line).split()) for line in lines), cause):
            return found
        # An answer of the provider (a used-up plan, a refused key) is no refusal to start: _outcome knows its own words for it.
        provider = self._error_category or message.get("api_error_status")
        if cause or not self._turn_began and not message.get("num_turns") and not provider:
            if found := claude_refusal.refusal(lines, scrubbed, cause=cause, prompt=self.message):
                return found
            if self.session_id and message.get("session_id") not in (None, "", self.session_id):  # no copy: it opened nothing
                return "Claude Code did not open this chat and gave no reason. Your message was not sent. Send it again.", "cli_error"
        return None

    def _fork_detected(self, other: str) -> None:
        """The CLI is working in a different session than the one asked for: stop, never continue in a copy."""
        self._final = ("failed", f"Claude Code started a copy of this session ({other}) instead of continuing it. Neyvia stopped it and did not continue in the copy.", "session_forked")
        self._done = True
        if self.process:
            kill_process_tree(self.process)

    # ---- system

    def _system(self, message: dict[str, Any]) -> None:
        subtype = message.get("subtype")
        if subtype == "init":
            self._on_init(message)
        elif subtype == "api_retry":
            attempt, maximum = message.get("attempt"), message.get("max_retries")
            text = f"Claude did not answer; retrying (attempt {attempt} of {maximum})."
            if self._retry_item is None:
                self._retry_item = self._notice(text, "warning", f"retry:{self.run_id}")
            else:
                self._retry_item.data["text"] = text
                self._update_item(self._retry_item)
        elif subtype == "status":
            if message.get("status") == "compacting":
                self._compaction_item = self._add_item(f"compaction:{self.run_id}", "compaction",
                                                       {"state": "started", "beforeTokens": self.context.used_tokens, "afterTokens": None})
            elif message.get("compact_result") == "failed" and self._compaction_item is not None:
                self._compaction_item.data["state"] = "failed"
                self._update_item(self._compaction_item)
        elif subtype == "informational":
            if ended := claude_refusal.hook_ended(message):
                if (self._own_replayed or self._own_begun) and self._modelled:  # one sent into the turn, which goes on
                    if not self._sent_back:  # else it was Neyvia's own
                        self._notice(claude_refusal.hook_words(ended, scrubbed), "warning")
                else:
                    self._prompt_ended = ended
        elif subtype == "local_command_output":
            self._local_output.append(str(message.get("content") or ""))
        elif subtype == "compact_boundary":
            meta = message.get("compact_metadata") if isinstance(message.get("compact_metadata"), dict) else {}
            data = {"state": "completed", "beforeTokens": int_or_none(meta.get("pre_tokens")), "afterTokens": int_or_none(meta.get("post_tokens"))}
            if meta.get("trigger"):
                data["trigger"] = meta["trigger"]
            if self._compaction_item is not None:
                self._compaction_item.data.update(data)
                self._update_item(self._compaction_item)
            else:
                self._compaction_item = self._add_item(str(message.get("uuid") or f"compaction:{self.run_id}"), "compaction", data)
            self._context_event(int_or_none(meta.get("post_tokens")))
        elif subtype == "task_started":
            if message.get("task_id"):
                self._background[str(message["task_id"])] = collapse(message.get("description") or "a background task", 120)
        elif subtype == "task_notification":
            if str(message.get("status")) in _TASK_ENDED:
                self._background.pop(str(message.get("task_id") or ""), None)
                if self._held is not None and not self._background:
                    self._report_by = time.monotonic() + REPORT_WAIT_SECONDS
            text = collapse(message.get("summary") or "Background task update", 300)
            self._notice(text, "error" if str(message.get("status")) in {"failed", "killed", "error"} else "info")

    def _on_init(self, message: dict[str, Any]) -> None:
        session = str(message.get("session_id") or "")
        if self.requested_id and session != self.requested_id:
            self._fork_detected(session)
            return
        self.session_id = session
        self._model = message.get("model") or self._model
        self.permission_mode_receipt = message.get("permissionMode")  # the mode Claude Code actually runs (cua_policy)
        if self._delivered:
            self._announce()

    # ---- streaming

    def _stream_event(self, message: dict[str, Any]) -> None:
        if message.get("parent_tool_use_id"):
            return  # sub-agent traffic is counted on its Agent item, never streamed as chat
        event = message.get("event") if isinstance(message.get("event"), dict) else {}
        kind = event.get("type")
        if kind == "message_start":
            info = event.get("message") if isinstance(event.get("message"), dict) else {}
            self._msg_id, self._model = str(info.get("id") or uuid.uuid4().hex), info.get("model") or self._model
            self._blocks.clear()
            self._streamed.add(self._msg_id)
            used = context_used(info.get("usage"))
            if used is not None:
                self._last_usage_used, self._last_usage_parts = used, claude_parts(info.get("usage"))
                self._context_event(used)
        elif kind == "content_block_start":
            self._block_start(int(event.get("index") or 0), event.get("content_block") or {})
        elif kind == "content_block_delta":
            self._block_delta(int(event.get("index") or 0), event.get("delta") or {})
        elif kind == "content_block_stop":
            self._block_stop(int(event.get("index") or 0))

    def _block_id(self, index: int) -> str:
        return f"{self._msg_id}:{index}"

    def _block_start(self, index: int, block: dict[str, Any]) -> None:
        kind = block.get("type")
        if kind == "text":
            item = self._add_item(self._block_id(index), "assistant", {"text": "", "attachments": []})
            self._blocks[index] = {"kind": "text", "item": item}
        elif kind in ("thinking", "redacted_thinking"):
            item = self._add_item(self._block_id(index), "reasoning",
                reasoning_data("claude-code", (str(block.get("thinking") or "") or None) if kind == "thinking" else None,
                               source="stream-json", exposure="summary", pending=kind == "thinking", withheld=kind == "redacted_thinking"))
            self._blocks[index] = {"kind": "thinking", "item": item, "text": str(block.get("thinking") or "") if kind == "thinking" else "",
                                   "withheld": kind == "redacted_thinking"}
        elif kind == "tool_use":
            name, tool_id = str(block.get("name") or "tool"), str(block.get("id") or "")
            state: dict[str, Any] = {"kind": "tool", "id": tool_id, "name": name, "json": "", "item": None}
            self._tool_started[tool_id] = now_iso()
            if name != QUESTION_TOOL:
                state["item"] = self._new_tool_item(tool_id, name, {})
            self._blocks[index] = state

    def _new_tool_item(self, tool_id: str, name: str, tool_input: dict[str, Any]) -> Item:
        item = self._add_item(tool_id, "tool", tool_data(name, tool_input))
        if item.data["category"] == "agent":
            self._agents[tool_id] = {"hints": new_agent_hints(tool_input, item.data["agent"], item.at), "aggregate": AgentAggregate()}
        return item

    def _block_delta(self, index: int, delta: dict[str, Any]) -> None:
        state = self._blocks.get(index)
        if state is None:
            return
        kind = delta.get("type")
        if kind == "text_delta" and state["kind"] == "text":
            text = str(delta.get("text") or "")
            state["item"].data["text"] += text
            self._delta(state["item"].id, text)
        elif kind == "thinking_delta" and state["kind"] == "thinking" and not state["withheld"]:
            text = str(delta.get("thinking") or "")
            if text:  # empty thinking means the provider withheld it: stay hidden, never invent
                state["text"] += text
                state["item"].data["summary"] = state["text"]
                state["item"].data.update(hidden=False, exposure="summary", notice=None)
                self._delta(state["item"].id, text)
        elif kind == "input_json_delta" and state["kind"] == "tool":
            state["json"] += str(delta.get("partial_json") or "")

    def _block_stop(self, index: int) -> None:
        state = self._blocks.pop(index, None)
        if state is None:
            return
        if state["kind"] == "thinking":
            state["item"].data.update(reasoning_data(
                "claude-code", state["text"], source="stream-json", exposure="summary", withheld=state["withheld"]))
            self._update_item(state["item"])
        elif state["kind"] == "tool":
            self._tool_input_ready(state["id"], state["name"], state["json"], state["item"])

    def _tool_input_ready(self, tool_id: str, name: str, raw_json: str, item: Item | None) -> None:
        if tool_id in self._tool_ready:
            return  # the complete assistant message and the block stop both report the same input
        self._tool_ready.add(tool_id)
        try:
            tool_input = json.loads(raw_json) if raw_json.strip() else {}
        except ValueError:
            tool_input = {}
        if not isinstance(tool_input, dict):
            tool_input = {}
        if name == QUESTION_TOOL:
            if tool_id not in self._items:
                self._add_item(tool_id, "question", question_data(tool_input, None))
            return
        if self.turn_loop is not None:
            self.turn_loop.observe_claude_start(tool_id, name, tool_input)
        if item is None:
            item = self._items.get(tool_id) or self._new_tool_item(tool_id, name, tool_input)
        fresh = tool_data(name, tool_input)
        for key in ("title", "input", "files", "command", "description", "args", "server", "tool", "plan", "diff", "inputTruncated", "argsTruncated"):
            if key in fresh:
                item.data[key] = fresh[key]
        if item.data["category"] == "agent" and tool_id in self._agents:
            hints = self._agents[tool_id]["hints"]
            hints.update(description=fresh["agent"]["description"], subagentType=fresh["agent"]["subagentType"],
                         inputModel=fresh["agent"]["model"], promptHead=str(tool_input.get("prompt") or "").strip()[:200],
                         **{"async": bool(tool_input.get("run_in_background")) or None})
            item.data["agent"] = self._agent_summary(tool_id)
        self._update_item(item)

    # ---- complete messages

    def _assistant(self, message: dict[str, Any]) -> None:
        body = message.get("message") if isinstance(message.get("message"), dict) else {}
        parent = message.get("parent_tool_use_id")
        if parent:
            self._subagent_message(str(parent), message)
            return
        if message.get("error"):
            self._error_category = str(message["error"])
        used = context_used(body.get("usage"))
        if used is not None and body.get("model") != "<synthetic>":
            self._last_usage_used, self._last_usage_parts = used, claude_parts(body.get("usage"))
        message_id = str(body.get("id") or "")
        if body.get("model") != "<synthetic>":
            self._note_live_usage(message_id, body.get("usage"))
        if message_id in self._streamed:
            for block in body.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    self._tool_input_from_message(block)
            return
        # No partial-message stream for this message: build its items from the complete blocks.
        for block in body.get("content") or []:
            if not isinstance(block, dict):
                continue
            index = self._nonstream_index.get(message_id, 0)
            self._nonstream_index[message_id] = index + 1
            self._msg_id = message_id or self._msg_id or uuid.uuid4().hex
            kind = block.get("type")
            if kind == "text" and str(block.get("text") or "").strip():
                clipped, _ = bound_text(str(block["text"]), 48_000)
                self._add_item(f"{self._msg_id}:{index}", "assistant", {"text": clipped, "attachments": []})
            elif kind in ("thinking", "redacted_thinking"):
                text = str(block.get("thinking") or "").strip() if kind == "thinking" else ""
                self._add_item(f"{self._msg_id}:{index}", "reasoning",
                    reasoning_data("claude-code", text, source="stream-json", exposure="summary", withheld=kind == "redacted_thinking"))
            elif kind == "tool_use":
                self._tool_input_from_message(block)
        if used is not None:
            self._context_event(used)

    def _tool_input_from_message(self, block: dict[str, Any]) -> None:
        tool_id, name = str(block.get("id") or ""), str(block.get("name") or "tool")
        tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
        self._tool_started.setdefault(tool_id, now_iso())
        item = self._items.get(tool_id)
        if name == QUESTION_TOOL:
            if item is None:
                self._add_item(tool_id, "question", question_data(tool_input, None))
            return
        self._tool_input_ready(tool_id, name, json.dumps(tool_input), item)

    def _user(self, message: dict[str, Any]) -> None:
        body = message.get("message") if isinstance(message.get("message"), dict) else {}
        if message.get("isReplay"):
            if not message.get("parent_tool_use_id"):
                self._took(str(message.get("uuid") or ""))
                if self._user_item_id and message.get("uuid") == self._user_item_id:
                    self._own_replayed, self._early = True, None
                    message_arrived()
                    if self._interrupt_requested:
                        self._send_interrupt()  # the first request may have come before the CLI had begun this turn
            return
        if message.get("parent_tool_use_id"):
            return
        content = body.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else [b for b in content or [] if isinstance(b, dict)]
        for block in blocks:
            if block.get("type") == "tool_result":
                self._tool_result(block, message)
            elif block.get("type") == "text":
                kind, text, level = classify_user_text(str(block.get("text") or ""))
                if kind == "notice":
                    self._notice(text, level)

    def _took(self, identity: str) -> None:
        """Claude Code begins on a message. The first is the turn's own, the rest are steers, in the order they were sent."""
        with self._lock:
            self._replays_seen += 1
            before = self._steers_taken
            place = next((at for at, entry in enumerate(self._steers, 1) if entry[0] == identity), None)
            if place is not None:
                self._steers_taken = max(before, place)
            elif self._replays_seen > 1 and identity != self._user_item_id:
                self._steers_taken = min(before + 1, len(self._steers))
            taken = [entry[0] for entry in self._steers[before:self._steers_taken] if entry[1] is not None]
        for steer in taken:
            self._emit({"type": "steer.taken", "sessionId": self.session_id, "id": steer})

    def _tool_result(self, block: dict[str, Any], message: dict[str, Any]) -> None:
        tool_id = str(block.get("tool_use_id") or "")
        item = self._items.get(tool_id)
        if item is None:
            return
        text, images = flatten_result_content(block.get("content"))
        structured = message.get("tool_use_result")
        is_error = bool(block.get("is_error"))
        if self.turn_loop is not None:
            self.turn_loop.observe_claude_result(tool_id, text, is_error)
        if item.kind == "question":
            answers = structured.get("answers") if isinstance(structured, dict) else None
            item.data["answers"] = answers_by_id(item.data.get("questions", []), answers)
            item.data["answered"] = bool(item.data["answers"]) and not is_error
            if is_error:
                item.data["declined"] = True
        else:
            apply_tool_result(item.data, text=text, is_error=is_error, timestamp=message.get("timestamp") or now_iso(),
                              started_at=self._tool_started.get(tool_id), structured=structured)
            agent = self._agents.get(tool_id)
            if agent is not None:
                apply_agent_result(agent["hints"], structured, is_error, message.get("timestamp") or now_iso())
                item.data["agent"] = self._agent_summary(tool_id)
            if shown := result_pictures(images):
                item.data["attachments"] = shown
        self._update_item(item)
        if item.kind == "tool" and item.data.get("name") == SEND_TOOL and not is_error:
            caption, files = sent_files(structured)
            if files:
                self._add_item(f"{tool_id}:files", "assistant", {"text": caption, "attachments": files, "sentFiles": True})
        if item.kind == "tool" and item.data.get("diff") and not is_error:
            self._add_item(f"{tool_id}:diff", "diff", item.data["diff"])

    # ---- sub-agents

    def _subagent_message(self, parent: str, message: dict[str, Any]) -> None:
        agent = self._agents.get(parent)
        if agent is None:
            return
        agent["aggregate"].feed({"type": "assistant", "timestamp": message.get("timestamp") or now_iso(), "message": message.get("message")})
        self._emit_agent(parent, force=False)

    def _agent_summary(self, tool_id: str) -> dict[str, Any]:
        agent = self._agents[tool_id]
        return agent["aggregate"].summarize(agent["hints"])

    def _emit_agent(self, tool_id: str, force: bool) -> None:
        item = self._items.get(tool_id)
        if item is None or tool_id not in self._agents:
            return
        now = time.monotonic()
        if not force and now - self._agent_emit_at.get(tool_id, 0) < 0.3:
            return
        summary = self._agent_summary(tool_id)
        if summary != item.data.get("agent"):
            item.data["agent"] = summary
            self._agent_emit_at[tool_id] = now
            self._update_item(item)

    def _refresh_agents(self) -> None:
        for tool_id in list(self._agents):
            self._emit_agent(tool_id, force=False)

    # ---- permission requests and questions

    def _control_request(self, message: dict[str, Any]) -> None:
        request_id = str(message.get("request_id") or "")
        request = message.get("request") if isinstance(message.get("request"), dict) else {}
        if request.get("subtype") != "can_use_tool":
            self._respond_error(request_id, "Neyvia cannot answer this kind of request.")
            return
        if self._interrupt_requested:
            self._respond(request_id, {"behavior": "deny", "message": "The turn was stopped.", "interrupt": True})
            return
        tool, tool_input = str(request.get("tool_name") or ""), request.get("input") if isinstance(request.get("input"), dict) else {}
        tool_use_id = str(request.get("tool_use_id") or "") or None
        if tool == QUESTION_TOOL:
            item = self._items.get(tool_use_id or "")
            data = question_data(tool_input, request_id)
            if item is None:
                item = self._add_item(tool_use_id or f"question:{request_id}", "question", data)
            else:
                item.data.update(data)
                self._update_item(item)
            pending = Pending(request_id, "question", tool, tool_use_id, tool_input, item.id)
            with self._lock:
                self._pending[request_id] = pending
            show_oldest_request(self)
            return
        if quiet_runner_call(tool, tool_input):
            self._respond(request_id, {"behavior": "allow", "updatedInput": tool_input})
            return
        if refusal := asked_in_vain(tool, tool_input, self.options.permission_mode):
            self._respond(request_id, refusal)
            return
        data = self._approval_data(request_id, tool, tool_input, request, tool_use_id)
        item = self._add_item(f"approval:{request_id}", "approval", data)
        with self._lock:
            self._pending[request_id] = Pending(request_id, "approval", tool, tool_use_id, tool_input, item.id)
        show_oldest_request(self, request_id)

    def _approval_data(self, request_id: str, tool: str, tool_input: dict[str, Any], request: dict[str, Any], tool_use_id: str | None) -> dict[str, Any]:
        return approval_data(request_id, tool, tool_input, request, tool_use_id, self.cwd)

    def _resolved(self, request_id: str, decision: str, answers: dict[str, str]) -> None:
        """The person answered (or the request was withdrawn): update the item and resume the run state."""
        item = next((entry for entry in self._items.values() if entry.kind in ("approval", "question")
                     and entry.data.get("requestId") == request_id), None)
        if item is not None:
            if item.kind == "approval":
                item.data["decision"] = {"approve": "approved", "deny": "denied", "cancel": "cancelled"}.get(decision, decision)
            else:
                item.data["answers"] = answers
                item.data["answered"] = decision == "approve"
            self._update_item(item)
        with self._card_lock:
            if not self._done and not show_oldest_request(self) and self.state in ("waiting_approval", "waiting_input"):
                self._set_state("running")

    def _control_cancel(self, request_id: str) -> None:
        with self._lock:
            existed = self._pending.pop(request_id, None)
        if existed is not None:
            self._resolved(request_id, "cancel", {})

    def _control_response(self, message: dict[str, Any]) -> None:
        response = message.get("response") if isinstance(message.get("response"), dict) else {}
        request_id = response.get("request_id")
        body = response.get("response") if isinstance(response.get("response"), dict) else {}
        if request_id == "neyvia_init":
            models = body.get("models")
            if isinstance(models, list) and self._on_models:
                self._on_models(models)
            self._deliver()
        elif request_id == self._ctx_request:
            self._ctx_response = body
        elif request_id == self._mode_request:
            self._mode_taken = response.get("subtype") == "success"
            self._mode_answered.set()

    # ---- result

    def _lifecycle(self, message: dict[str, Any]) -> None:
        """What became of our message, for a CLI that says so (command_lifecycle): also for one that no replay follows."""
        if not self._user_item_id or str(message.get("command_uuid") or "").lower() != self._user_item_id:
            return
        state = message.get("state")
        if state == "started":
            self._own_begun, self._early = True, None
            message_arrived()
        elif state in ("completed", "cancelled", "discarded", "refused") and not self._own_result and not self._interrupt_requested:
            if self._early is not None:
                self._end_with_early()  # its result came just before
            elif state in ("discarded", "refused"):
                self._final, self._done = ("failed", "Claude Code did not take your message. Send it again.", "turn_failed"), True
            elif not self._background:  # over, and its result is still to come (held back while its helpers work), or never will
                failed = state != "completed"
                self._early = {"type": "result", "subtype": "error_during_execution" if failed else "success", "is_error": failed}
                self._early_worked = False
                self._early_by = time.monotonic() + (STEER_TAKE_SECONDS if self._modelled else UNNAMED_RESULT_SECONDS)

    def _end_with_early(self) -> None:
        early, self._early, self._own_begun = self._early, None, True
        self._on_result(early or {})

    def _ends_ours(self, message: dict[str, Any]) -> bool | None:
        """Whether a result ends this turn's own message. The CLI replays a message as it takes it in, but not one that a
        hook stopped, nor (some versions) a command of its own such as /context. None: it does not say."""
        if self._own_replayed or self._own_begun:
            return True
        named = [str(entry).lower() for entry in (message.get("user_message_uuids") or []) if entry] \
            if isinstance(message.get("user_message_uuids"), list) else []
        if self._user_item_id in [*named, str(message.get("user_message_uuid") or "").lower()]:
            return True
        if self._prompt_ended is None and not self._modelled:  # else the text is Claude's own, which may quote such a line
            self._prompt_ended = claude_refusal.hook_ended({"result": message.get("result")})
        if self._prompt_ended is not None and not self._modelled:
            return True
        return False if named else None

    def _said_without_model(self, message: dict[str, Any]) -> None:
        """A turn that ended without the model shows what the command printed; the chat never stays without a word."""
        if (self._modelled or self._interrupt_requested or message.get("is_error") or self._notice_n > self._first_notices
                or any(item.kind in ("assistant", "compaction") for item in self._items.values())):
            return
        text = "\n".join(self._local_output).strip() or str(message.get("result") or "").strip()
        text = re.sub(r"</?local-command-(?:stdout|stderr)>", "", text).strip()
        if text:
            self._add_item(f"local:{self.run_id}", "assistant", {"text": bound_text(text, 48_000)[0], "attachments": []})
        else:
            self._notice("Claude Code ended this turn without an answer. Claude may not have seen the message.", "warning")

    def _note_live_usage(self, message_id: str, usage: Any) -> None:
        """A long turn's spend so far, from each model call's own usage, so the chat's cache / fresh / output glance
        moves while it works. At most every few seconds; the result's own figure (with its cost) replaces it at the end."""
        from ..model_usage import claude_receipt
        receipt = claude_receipt(usage)
        if not receipt or not message_id or self._result is not None:
            return
        self._live_usage[message_id] = receipt  # repeated blocks of one call carry the same call: last one wins
        now = time.monotonic()
        if now - self._live_usage_at < 4.0:
            return
        self._live_usage_at = now
        rows = list(self._live_usage.values())
        total = {key: sum(row[key] for row in rows)
                 for key in ("inputTokens", "outputTokens", "cachedInputTokens", "cacheCreationInputTokens", "totalTokens")}
        total.update(requests=len(rows), coverage="reported", reportedByTransport=True, source="claude-stream", partial=True)
        self._emit({"type": "usage.updated", "sessionId": self.session_id, "usage": total})

    def _on_result(self, message: dict[str, Any]) -> None:
        if not self._delivered and not message.get("is_error"):
            return  # our message has not gone out yet: this ends earlier work
        if self._user_item_id and not (ours := self._ends_ours(message)):
            # The CLI has not taken in our message yet: this result ends earlier work (a resumed session finishing
            # what it had running), not this turn. One that does not say so may still be ours: it is when nothing follows.
            log.info("claude run %s: a result came before its own message", self.run_id)
            if ours is None:
                usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                worked = self._modelled or message.get("is_error") or any(isinstance(value, int) and value for value in usage.values())
                self._early, self._early_worked, self._modelled = message, bool(worked), False
                self._early_by = time.monotonic() + (STEER_TAKE_SECONDS if worked else UNNAMED_RESULT_SECONDS)
            return
        self._early = None
        if self._sent_back:
            self._sent_back, self._held, self._take_by = False, None, None
        self._own_begun = self._own_result = True
        ended, self._prompt_ended = self._prompt_ended, None
        if ended is not None and not self._modelled and not self._interrupt_requested and ended.get("kind") != "not_passed_on":
            words, note = claude_refusal.hook_failure(ended, scrubbed)
            if note:
                self._notice(note, "warning")
            self._final, self._done = ("failed", words, "prompt_blocked"), True
            return
        if ended is not None:
            self._notice(claude_refusal.hook_words(ended, scrubbed), "info" if ended.get("kind") == "not_passed_on" else "warning")
        if not message.get("is_error"):
            message_arrived()
        self._result = message
        from ..model_usage import claude_receipt
        usage = claude_receipt(message.get("usage"))
        if usage:
            cost = message.get("total_cost_usd")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
                usage["costUsd"] = round(float(cost), 6)  # Claude Code's own figure for this turn (model_router receipts)
            self._emit({"type": "usage.updated", "sessionId": self.session_id, "usage": usage})
        usage_by_model = message.get("modelUsage") if isinstance(message.get("modelUsage"), dict) else {}
        for model, usage in usage_by_model.items():
            window = int_or_none(usage.get("contextWindow")) if isinstance(usage, dict) else None
            if window:
                self.windows[str(model)] = window
        window = self.windows.get(self._model or "")
        if window is None and len(usage_by_model) == 1:
            window = int_or_none(next(iter(usage_by_model.values())).get("contextWindow"))
        with self._lock:
            # What this result covers. Counted before the question below: while that waits for its answer, Claude Code may
            # already begin on a message that was waiting, and that work comes after this result.
            taken = self._answered = self._steers_taken
            self._take_by = None
        if self._last_usage_used is not None or window:
            self._context_event(self._last_usage_used, window=window)
        outcome = self._outcome(message)
        if self.context_probe and not self._interrupt_requested:
            self._probe_context()
            if self._done or self._result is not message:
                # The work after it has ended meanwhile too, and its result was dealt with.
                if outcome[0] == "failed" and outcome[1]:
                    self._notice(outcome[1], "error")
                return
        for tool_id in list(self._agents):
            self._emit_agent(tool_id, force=True)
        with self._lock:
            # Only a CLI that replays messages says when it took one in; without replays nothing is held.
            queued = self._steers_sent > taken and self._replays_seen >= 1 and not self._interrupt_requested
            if not queued and (not self._background or self._interrupt_requested or message.get("is_error")):
                self._closing = True  # decided together: a message comes before this and is waited for, or is refused
        if queued:
            # It arrived as this work finished, or failed: Claude Code runs it next, so keep listening.
            self._held = outcome
            self._take_by = time.monotonic() + STEER_TAKE_SECONDS
            if outcome[0] == "failed" and outcome[1]:
                self._notice(outcome[1], "error")
            return
        if self._interrupt_requested and self._steers_sent > taken:
            self._shutdown()  # after a Stop it would go on with that message while the turn is still being closed here
        if self._background and not self._interrupt_requested and not message.get("is_error"):
            # The CLI stays alive for work it started in the background and reports it in a follow-up reply.
            self._held = self._outcome(message)
            if self._background_deadline is None:
                self._background_deadline = time.monotonic() + self.background_wait
                count = len(self._background)
                self._notice(f"Waiting for {count} background task{'s' if count > 1 else ''} this turn started "
                             f"({'; '.join(list(self._background.values())[:3])}). The turn ends when "
                             f"{'they finish' if count > 1 else 'it finishes'}, at most {_duration(self.background_wait)}.")
            return
        if self._check_turn(message):
            return  # sent back once to prove the work: Claude Code continues in this same turn
        self._said_without_model(message)
        self._final = self._outcome(message)
        self._done = True

    def _check_turn(self, message: dict[str, Any]) -> bool:
        """The loop's end-of-turn check; True when the turn was sent back (once) and the CLI keeps working."""
        loop = self.turn_loop
        if loop is None or getattr(self, "_turn_checked", False):
            return False
        succeeded = message.get("subtype") == "success" and not message.get("is_error") and not self._interrupt_requested
        loop.session_id = self.session_id or loop.session_id
        try:
            text, receipt = loop.finish(str(message.get("result") or ""), reported="completed" if succeeded else "failed",
                                        failure=not succeeded, allow_repair=succeeded)
        except Exception:  # noqa: BLE001 - the check never breaks the turn
            self._turn_checked = True
            return False
        own = str(uuid.uuid4())
        if text:
            with self._lock:
                self._steers.append((own, None))  # the CLI replays it like a steer; count it so a real steer is never dropped
        if text and self._send({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                                "parent_tool_use_id": None, "uuid": own}, unless_stopped=True):
            from ..turn_loop import caught_line
            self._notice(caught_line(receipt))
            self._result = None
            if self._replays_seen:  # one that never begins on this message ends as it was, not hours later
                self._held, self._sent_back, self._take_by = self._outcome(message), True, time.monotonic() + STEER_TAKE_SECONDS
            with self._lock:
                self._closing = False  # it works again, so it takes messages again
            return True
        if text:
            with self._lock:
                self._steers.pop()  # the send-back could not be written: the turn ends with its check as it is
            if self._interrupt_requested:
                self._turn_checked = True
                return False  # stopped during the check: nothing more goes out, and nothing is left to check
            _, receipt = loop.finish(str(message.get("result") or ""), allow_repair=False)
        self._turn_checked = True
        if receipt.get("applicable"):
            from ..version_loop import publish_claude_delivery
            publish_claude_delivery(self, message, receipt)
            self._emit({"type": "completion.receipt", "sessionId": self.session_id, "doneStatus": receipt.get("doneStatus"),
                        "verifiedOutcome": receipt.get("verifiedOutcome"), "proof": receipt.get("proof"),
                        "turnLoop": receipt.get("turnLoop"), "outputPaths": receipt.get("deliveryPaths", list(receipt.get("changedFiles") or {}))})
        return False

    def _probe_context(self) -> None:
        """Ask the CLI for its own window and auto-compact threshold (``get_context_usage``); best effort, short."""
        self._ctx_request = "neyvia_ctx_" + uuid.uuid4().hex[:6]
        if not self._send({"type": "control_request", "request_id": self._ctx_request, "request": {"subtype": "get_context_usage", "detail": "summary"}}):
            return
        deadline = time.monotonic() + CONTEXT_PROBE_SECONDS
        while self._ctx_response is None and time.monotonic() < deadline:
            try:
                entry = self._next(0.1)
            except queue.Empty:
                continue
            if entry[0] == "msg":
                self._handle(entry[1])
            elif entry[0] == "resolved":
                self._resolved(entry[1], entry[2], entry[3])  # the next message's work may already have asked something
            else:
                self._inbox.put(entry)  # the end of its output: the turn's own loop deals with it
                return
        body = self._ctx_response
        if isinstance(body, dict):
            window = int_or_none(body.get("maxTokens"))
            threshold = int_or_none(body.get("autoCompactThreshold")) if body.get("isAutoCompactEnabled") else None
            if window:
                self.windows[str(body.get("model") or self._model or "")] = window
            self._context_event(self._last_usage_used, window=window, threshold=threshold)

    def _outcome(self, message: dict[str, Any]) -> tuple[str, str | None, str | None]:
        terminal = str(message.get("terminal_reason") or "")
        if self._interrupt_requested or terminal in ("aborted_streaming", "aborted_tools", "interrupted"):
            return ("interrupted", self._interrupt_reason or "Stopped.", None)
        if message.get("subtype") == "success" and not message.get("is_error"):
            return ("completed", None, None)
        category = self._error_category or _HTTP_ERRORS.get(message.get("api_error_status") if isinstance(message.get("api_error_status"), int) else -1)
        spent = used_up(self._limit_info) if category == "rate_limit" else None
        if spent:
            self._resets_at, text = spent
            return ("failed", text, "plan_limit")
        if category in _ERROR_TEXT:
            code, text = _ERROR_TEXT[category]
            return ("failed", text, code)
        subtype = str(message.get("subtype") or "")
        if subtype == "error_max_turns":
            return ("failed", "Claude Code stopped: the turn limit was reached.", "max_turns")
        if subtype == "error_max_budget_usd":
            return ("failed", "Claude Code stopped: the spending limit for this turn was reached.", "max_budget")
        lines = [str(line) for line in message.get("errors") or []] if isinstance(message.get("errors"), list) else []
        if found := claude_refusal.known(" ".join(" ".join(scrubbed(line).split()) for line in lines), message.get("startup_failure_reason")):
            return ("failed", *found)
        said = "" if claude_refusal.crashed(lines) else claude_refusal.own_words(lines, scrubbed, self.message)
        if said:
            return ("failed", claude_refusal.unfinished(said), "turn_failed")
        return ("failed", "Claude Code could not finish this turn. Check the session in Claude Code on this PC.", "turn_failed")
