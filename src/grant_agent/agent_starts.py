"""The owner's switch for each app: "Agents may start sessions: ask each time / always".

"Ask each time" is how it was: a card whenever a new session needs more than the chat that starts it already has.
"Always" is the owner's standing yes for one app's agents. It covers only this: a session that reads, or changes files
and runs commands (never more) in the chat's own folder, on a sign-in that costs no credits. Everything else still asks:
full access, paid credits, another folder, and a chat the owner set to read or plan.

The switch is a record of the owner's (owner_trust.owner_record), set only through ``neyvia_agent_starts_command`` from
one of Neyvia's own pages. No tool of an agent writes it (local_caller.decides_for_person, web_backend_http).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

APPS = ("claude-code", "codex", "opencode", "neyvia")
CHOICES = ("ask", "always")
RECORD = "agent-starts"
COMMAND = "neyvia_agent_starts_command"
START_TOOLS = ("neyvia.helper.start", "helper.start")


def choices(root) -> dict[str, str]:
    from .owner_trust import owner_record
    try:
        saved = owner_record(root, RECORD)
    except Exception:  # noqa: BLE001 - a record that cannot be read allows nothing
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    return {app: "always" if saved.get(app) == "always" else "ask" for app in APPS}


def always(root, app: str) -> bool:
    return choices(root).get(app) == "always"


def command(root, payload: dict) -> dict:
    """``{}`` reads the switches; ``{"app": ..., "choice": "ask"|"always"}`` sets one. Only the owner's own page may set."""
    if "choice" in payload:
        app, choice = payload.get("app"), payload.get("choice")
        if app not in APPS or choice not in CHOICES:
            raise ValueError("Choose Claude Code, Codex, OpenCode or Neyvia, and ask or always")
        from .owner_trust import save_owner_record
        save_owner_record(root, RECORD, {**choices(root), app: choice})
    return {"ok": True, "apps": choices(root)}


def calling_app(broker, parent: str) -> str:
    """The app whose agent asks. An outside chat reports as a Neyvia conversation: its harness is the app."""
    from .chat_sharing import app_of
    if ":mod_" not in str(parent):
        return app_of(parent)
    from .neyvia_agentview import AGENT_CLIENT
    harness = str((AGENT_CLIENT.get() or {}).get("app") or "")
    if not harness:
        try:
            row = broker._adapter("neyvia")._row(str(parent).rsplit(":", 1)[-1])
            harness = str(((row.get("metadata") or {}).get("externalPack") or {}).get("harness") or "")
        except Exception:  # noqa: BLE001 - an app nobody can name has no switch
            return ""
    return {"neyvia-agent": "neyvia"}.get(harness, harness)


def paid_words(app: str, model: str | None) -> str:
    """Why a session on this app and model would use paid credits, or "" for a plan, a free model or one on this PC."""
    from . import usage_report
    try:
        context = usage_report.billing_context(usage_report._stores(None))
        prices = usage_report._prices()
        name = str(model or "")
        if app == "claude-code":
            billing = context["claude"]["login"]
        elif app == "codex":
            billing = usage_report.codex_billing(name, None, context["codex"], prices)[1]
        elif app == "opencode":
            provider, _, short = name.partition("/")
            billing = usage_report.opencode_billing(provider, short, context["opencode"], prices)[0] if short else "plan"
        else:
            from .connected_sessions.neyvia_options import parse_route_id
            route = parse_route_id(name)
            billing = usage_report.native_billing(route[1], route[2], context, prices)[0] if route and route[1] != "local" else "plan"
    except Exception:  # noqa: BLE001 - when nobody can tell how it is paid, the person decides
        return "Neyvia cannot tell how this session would be paid for"
    if billing in {"plan", "local", "free"}:
        return ""
    return "This session would use paid credits" if billing in {"api", "credits"} else "Neyvia cannot tell how this session would be paid for"


def standing_yes(root, broker, parent: str, mode: str, *, level: str, level_known: bool, elsewhere: bool) -> bool:
    """Whether the owner's "Always" answers the card that would ask for this start. Never full access, never another
    folder, and never above the level of a chat that has one; a chat with no level recorded (an outside chat) gets at
    most changes in its own folder."""
    from .connected_sessions.program_rights import rank
    if elsewhere or rank(mode) > 1 or (level_known and rank(mode) > rank(level)):
        return False
    return always(root, calling_app(broker, parent))


def ask_paid(service, broker, parent: str, app: str, model: str | None, brief: str) -> dict | None:
    """With "Always" on, a session on paid credits still shows its own card, each time."""
    if not always(service.bus.root, calling_app(broker, parent)):
        return None
    why = paid_words(app, model)
    if not why:
        return None
    mark = hashlib.sha256(brief.encode("utf-8", "replace")).hexdigest()[:16]
    return service.require_approval(f"paid:{parent}:{app}:{model or ''}:{mark}", why + ". Start it?",
                                    {"parent": parent, "app": app, "model": model or "", "brief": brief[:400]}, always_ask=True)


def start_call(tool: str, tool_input: Any) -> dict | None:
    """What a tool call on an approval card starts, when all it does is start one session; else None."""
    from .tool_doors import seen
    _, sent = seen(tool, tool_input if isinstance(tool_input, dict) else {})
    inner = str(sent.get("tool") or sent.get("name") or "") if isinstance(sent, dict) else ""
    if inner not in START_TOOLS:
        if not str(tool).endswith("__helper_start"):
            return None
        sent = {"arguments": tool_input}
    args = sent.get("arguments") if isinstance(sent.get("arguments"), dict) else {}
    return {"permissionMode": str(args.get("permissionMode") or "")}


def card_verdict(root: Path, app: str, pending: dict) -> dict | None:
    """The answer to an app's own "may I use this tool?" card for a start, when the owner said "Always" for that app.
    The call itself still passes every check of helper.start: folder, permission level, paid credits, full access."""
    start = pending.get("startsSession")
    if not isinstance(start, dict) or start.get("permissionMode") == "full-access" or not always(root, app):
        return None
    return {"decision": "approve", "basis": "owner-switch",
            "reason": "You set \"Agents may start sessions\" to Always for this app."}
