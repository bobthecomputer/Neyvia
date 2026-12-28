"""Tool scopes the broker enforces on a delegated turn (20 Oct).

Autopilot's "Look only" runs hand a step to the chat's agent. That agent must not be able to write, whatever the chat's
own permission picker says, so the turn carries a tool scope and the broker holds it in two places:

1. Before the turn starts, each provider gets its own read-only setup (``apply``): Codex runs in its read-only sandbox
   with no network and must ask before leaving it; Claude Code runs in plan mode with every edit, shell, web and
   sub-agent tool switched off; a Neyvia native turn runs read-only with its workspace tools off. A provider with no read-only
   setup here is refused before anything is sent.
2. While the turn runs, the broker answers the provider's approval requests itself (``judge_request``): a read is
   allowed, anything else is denied with a plain reason the agent and the chat see, and no card ever waits for the
   owner. An edit or a command the provider reports anyway (``judge_item``) stops the turn and fails it.

The scope is never prompt text: the model is not asked to behave, the transport is set up and policed.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .registry import ConnectedError

READ_ONLY = "read-only"
SCOPES = (READ_ONLY,)

# Claude Code built-in tools a look-only turn may not use: edits, shells, the web and sub-agents (which would not inherit
# this list). Reading and searching stay: Read, NotebookRead, Grep, Glob, LS, ToolSearch, the task checklist.
CLAUDE_DENIED_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "BashOutput", "KillShell",
                       "Monitor", "WebFetch", "WebSearch", "Agent", "Task")
# What an approval request or a tool item may be, by the adapters' shared ``category``.
READ_CATEGORIES = frozenset({"read", "search"})
STAY_IN_PLAN = frozenset({"ExitPlanMode"})
FINISHED_OK = frozenset({"ok", "completed", "done", "success", "succeeded"})

# Each provider's own read-only setup. ``permissionMode`` is that app's value; ``commands`` says whether a shell
# command can run at all: Codex reads through its shell, inside a read-only sandbox; the others have no shell here.
PROFILES: dict[str, dict[str, Any]] = {
    "codex": {"permissionMode": "read-only", "commands": "sandboxed",
              "enforcedBy": ["Codex read-only sandbox, no network", "approval policy on-request, answered by the broker"]},
    "claude-code": {"permissionMode": "plan", "commands": "refused", "disallowedTools": list(CLAUDE_DENIED_TOOLS),
                    "enforcedBy": ["Claude Code plan mode (reads only)", "edit, shell, web and sub-agent tools switched off",
                                   "every remaining approval answered by the broker"]},
    "neyvia": {"permissionMode": "read-only", "commands": "refused",
               "enforcedBy": ["Neyvia read-only turn, workspace tools off", "approvals answered by the broker"]},
}

APP_WORDS = {"codex": "Codex", "claude-code": "Claude Code", "neyvia": "Neyvia", "opencode": "OpenCode"}


def parse(raw: Any) -> dict[str, Any] | None:
    """``options["toolScope"]`` as the broker keeps it: {"name": "read-only", "tools": [Neyvia tool names...]}."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("name") not in SCOPES:
        raise ConnectedError("invalid_option", "A delegated turn's tool scope must be read-only.")
    tools = raw.get("tools") if isinstance(raw.get("tools"), list) else []
    scope = {"name": raw["name"], "tools": sorted({str(tool)[:100] for tool in tools if isinstance(tool, str)})[:100]}
    if raw.get("quiet") is True:
        scope["quiet"] = True  # a background turn nobody watches (Night Shift): Claude Code runs it in dontAsk, see permission_mode
    if raw.get("preserveModel") is True:
        scope["preserveModel"] = True  # Read-only Claude tasks retain the selected model, with question tools allowed.
    return scope


def apply(app: str, options: Any) -> Any:
    """The turn options set up for this provider's read-only mode; refuse a provider that has none."""
    scope = getattr(options, "tool_scope", None)
    if not scope:
        return options
    profile = PROFILES.get(app)
    if profile is None:
        raise ConnectedError(
            "tool_scope_unsupported",
            f"{APP_WORDS.get(app, app)} can't be held to look-only tools from Neyvia, so this step was not sent to it.", 409)
    # The chat's own permission pick never reaches a scoped turn: the provider's read-only mode replaces it.
    return replace(options, permission_mode=permission_mode(app, scope))


def permission_mode(app: str, scope: dict[str, Any] | None) -> str:
    """The provider's look-only permission mode. A quiet scope (a background Night Shift task such as a read-only colleague)
    runs Claude Code in dontAsk instead of plan mode: Claude Code 2.1.295 runs plan-mode turns on Sonnet whatever model was
    asked for, and plan mode ends a turn at ExitPlanMode with nobody there to answer. dontAsk refuses every tool nobody
    pre-approved without asking; with the denied tools below off and only Neyvia's read tools allowed (claude.py), reads
    work and nothing can write. preserveModel uses that same limited tool setup for daytime tasks, with the question
    tool explicitly allowed by claude.py. NEYVIA_QUIET_LOOK_ONLY=0 keeps plan mode for these scopes too."""
    from ..chat_work_team import switch
    if (app == "claude-code" and ((scope or {}).get("quiet") or (scope or {}).get("preserveModel"))
            and str(switch("NEYVIA_QUIET_LOOK_ONLY", "1")).strip().lower() not in {"0", "off", "false", "no"}):
        return "dontAsk"
    return PROFILES[app]["permissionMode"]


def record(app: str, scope: dict[str, Any]) -> dict[str, Any]:
    """What the run record says about its scope: what it is, how it is held and every refusal so far."""
    profile = PROFILES[app]
    return {"name": scope["name"], "tools": list(scope.get("tools") or []), "app": app,
            "permissionMode": permission_mode(app, scope), "refusals": [],
            **({"preserveModel": True} if scope.get("preserveModel") else {}),
            "enforcedBy": (["Read-only tools; approved question tools can ask the owner" if scope.get("preserveModel") else "Claude Code don't-ask mode (anything not allowed is refused without asking)", *profile["enforcedBy"][1:]]
                           if permission_mode(app, scope) == "dontAsk" else list(profile["enforcedBy"]))}


def _what(pending: dict[str, Any]) -> str:
    title = str(pending.get("title") or "").strip().rstrip("?")
    command = str(pending.get("command") or "").strip()
    if command:
        return "run `" + command[:160] + "`"
    return (title[:1].lower() + title[1:])[:200] if title else "use " + str(pending.get("tool") or pending.get("method") or "a tool")


def judge_request(app: str, scope: dict[str, Any], pending: dict[str, Any]) -> tuple[str, str, bool]:
    """("approve" | "deny", plain reason, whether it is a refusal the chat is shown) for one approval request."""
    category = pending.get("category")
    if pending.get("kind") == "approval" and category in READ_CATEGORIES and not pending.get("url"):
        return "approve", "A read inside this look-only step.", False
    if pending.get("tool") in STAY_IN_PLAN:
        # Plan mode's own "leave plan mode?" ask: staying is the scope working, not something the agent tried to change.
        return "deny", "This step stays look-only. Give your findings and end with 'Done:' or 'Blocked:'.", False
    return "deny", ("Refused: this Autopilot step may only look, so it may not " + _what(pending)
                    + ". Nothing was changed. Finish the step by reading, or end with 'Blocked:' and say what edit is needed."), True


def judge_item(app: str, scope: dict[str, Any], item: dict[str, Any], edited: list[str]) -> str | None:
    """A plain reason when a tool the provider ran is outside the scope (the provider ignored its setup), else None."""
    if item.get("kind") != "tool":
        return None
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    # Judged when the tool has finished and worked: a call the broker just denied is reported first as running, then
    # as declined, and must not count as a breach.
    if data.get("declined") or str(data.get("status") or "").lower() not in FINISHED_OK:
        return None
    if edited:
        names = ", ".join(path.replace("\\", "/").rsplit("/", 1)[-1] for path in edited[:3])
        return ("Stopped: this look-only Autopilot step changed " + names + " although it may only look. "
                "The turn was ended; check those files.")
    category = data.get("category")
    if category == "command" and PROFILES.get(app, {}).get("commands") != "sandboxed":
        return "Stopped: this look-only Autopilot step ran a command although it may only look. The turn was ended."
    return None
