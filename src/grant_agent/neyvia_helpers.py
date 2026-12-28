"""Helpers: the one way an agent in Neyvia has another agent do part of its work (neyvia.helper.start).

Where the helper runs follows what the person asked for:

- ``where="neyvia"`` (the default, and what to use when the person named no place): a Neyvia chat of the chosen app
  (Codex, Claude Code, OpenCode or a native Neyvia chat), started through the broker with ``parentSessionId``, so it
  is a real chat linked under the one that started it, with its own thread, steering and Stop.
- ``where="cli"``: the person asked for the Codex CLI. ``codex exec`` runs in a Neyvia terminal (inside
  Neyvia, never a window on the desktop) that the person can open and watch, and it reports into a chat titled
  "Codex CLI helper · <task>", linked under the parent.

The helper inherits the parent chat's permission level; asking for more than the parent has needs the owner's
approval, as session.new does, and so does a helper that may change files in another folder (folder_rights). Every helper is saved as ``helper:<id>`` on the UI bus, read by the run view (the
in-chat card and Run board), the sidebar (nesting under the parent) and helper.wait (the parent gets the result).
A ``codex exec`` an agent starts by itself in a Neyvia chat's shell inherits NEYVIA_PARENT_RUN, so its hook and
pack report into a chat linked under that parent instead of an unexplained outside row (harness_mod_sessions).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from . import agent_starts, overseer

TEXT = {"type": "string"}
TEAM = ContextVar("neyvia_helper_team", default="")  # set by team.start only, never by a call's arguments
APPS = ("codex", "claude-code", "opencode", "neyvia")
WAITING_FOR_OWNER = {
    "waiting_approval": "Approval is pending in the linked helper chat. Its existing replies are available there.",
    "waiting_input": "The helper is waiting for an answer in its linked chat. Its existing replies are available there.",
}
DEFINITIONS = [
    ("helper.start",
     "Have another agent do part of the work: starts a helper linked under this chat and answers within seconds with "
     "its requestId and state: admitted (working), queued (waiting for room; it starts by itself later), waiting for "
     "approval, or refused/failed with the reason. If a call is cut off, send it again: the same brief, folder, agent and "
     "model within 10 minutes returns the helper that already started and says so; again=true, or a requestId of your own, "
     "starts another. resolvedModel in the answer is the exact version behind a name such as 'opus'; modelUsed is the one "
     "that replied. helper.stop(requestId) stops one. Its card shows in this chat and helper.wait returns its result. where: 'neyvia' (default) runs it as a Neyvia chat; "
     "'cli' only when the person asked for the Codex CLI (it runs in a Neyvia terminal they can watch). agent: codex "
     "(default; without Codex on this PC, this chat's own), claude-code, opencode or neyvia. It gets this chat's folder and permission level unless given, and every "
     "answer says which level and why. In another folder it may read; to change files there the person first allows that folder. An outside chat has no level, so its helpers read only; a brief that asks for "
     "changes is then answered with the level before anything starts: send permissionMode='workspace' for a helper that "
     "must change files or run commands. Never "
     "run codex exec, claude -p or another agent CLI from the shell instead. To start two or more sessions, or when the person "
     "should choose app, model or access, do not call this: reply with a fenced ```neyvia-ui block "
     "{\"ui\":[{\"type\":\"launch\",\"goal\":\"...\",\"sessions\":[{\"title\":\"...\",\"brief\":\"...\",\"app\":\"claude-code\",\"model\":\"sonnet\","
     "\"access\":\"read-only\",\"why\":\"one line\"}]}]} and end your turn. Fill in the choices you recommend (access is "
     "read-only or workspace); the person adjusts them and presses Start, which starts them.",
     {"brief": {"type": "string", "minLength": 1, "maxLength": 20000}, "agent": {"type": "string", "enum": list(APPS)},
      "where": {"type": "string", "enum": ["neyvia", "cli"]},
      "model": {"type": "string", "description": "A name the agent's account offers, or for Claude the exact version "
                "(claude-opus-5-6). runtime.list gives the version behind each name as modelVersions."},
      "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
                 "description": "For Persistent, name a model that offers it on this Codex account. Use agent='codex' or agent='neyvia' with its Codex connection."},
      "folder": TEXT, "title": TEXT,
      "permissionMode": {"type": "string", "enum": ["read-only", "workspace", "full-access"]}, "requestId": TEXT,
      "again": {"type": "boolean", "description": "true starts another helper although the same one started minutes ago"}},
     ["brief"]),
    ("helper.wait", "Wait for a helper this chat started (pass helperId, id or requestId; up to `seconds`, default 240, "
                    "at most 540) and return its status and final reply. Still working when the time is up: done=false "
                    "with next, never an error; call again. A pending approval or input returns immediately and "
                    "identifies the linked chat.",
     {"id": TEXT, "helperId": TEXT, "requestId": TEXT, "seconds": {"type": "integer", "minimum": 0, "maximum": 540}}, []),
    ("helper.list", "The helpers this chat started, queued ones included: {ok, helpers: [{helperId, requestId, status "
                    "(starting, queued, running, waiting_approval, waiting_input, completed, failed, stopped), childId (its "
                    "chat), runId, title, app, model, resolvedModel (its exact version), modelUsed (what replied), startedAt, endedAt, result, error, stopReason (who or what "
                    "stopped it), waitingFor (the pending request: kind, what it asks) and next (how it gets answered or "
                    "stopped)}]}. With requestId (or the helper "
                    "id): {ok, admitted, helper} for that exact launch, helper null when it never started.",
     {"requestId": {"type": "string", "minLength": 1}}, []),
    ("helper.stop", "Stop a helper this chat started, by its id or the requestId it was started with: a queued helper "
                    "never starts, a working one stops like its chat's Stop button (what it already wrote stays).",
     {"id": TEXT, "requestId": TEXT}, []),
]
NAMES = {row[0] for row in DEFINITIONS}
LABEL = {"codex": "Codex", "claude-code": "Claude Code", "opencode": "OpenCode", "neyvia": "Neyvia"}
RANK = {"read-only": 0, "plan": 0, "ask": 0, "manual": 0, "default": 0, "dontAsk": 0,
        "workspace": 1, "workspace-write": 1, "acceptEdits": 1, "auto": 1,
        "full-access": 2, "full": 2, "bypassPermissions": 2, "danger-full-access": 2}
LEVEL = ("read-only", "workspace", "full-access")
# What read-only means in each harness, said on helper.start: Codex's read-only mode asks before any edit, command
# outside its sandbox or network use, and Claude Code's is plan mode. Only the person can answer in the helper's chat,
# so a read-only helper that needs to act waits there (2 Dec felt log: "waits for approvals nobody sees").
READ_ONLY_NOTE = {
    "codex": "Read-only: this helper reads freely but asks before it edits files, runs commands outside its sandbox or "
             "uses the network, and only the person can answer that, in the helper's chat. If it must change or run "
             "anything, start it with permissionMode='workspace' instead.",
    "claude-code": "Read-only runs Claude Code in plan mode: it reads, writes a plan and waits for the person to approve "
                   "the plan in its chat before doing anything. For a helper that must change files, use "
                   "permissionMode='workspace'.",
}
# A brief that plainly asks for changes, and one that plainly forbids them (the second wins).
_CHANGES = re.compile(r"\b(?:edit|fix|implement|refactor|rewrite|rename|commit|install|delete|migrate|patch|merge|deploy|"
                      r"(?:write|create|add|update|change|modify|build|generate|save|produce|render)\b(?!\s+(?:me\s+)?(?:a\s+|the\s+|your\s+|one\s+|short\s+|brief\s+)*"
                      r"(?:report|summary|answer|reply|list|review|opinion|plan|verdict)))", re.I)
_NO_CHANGES = re.compile(r"\bread[- ]only\b|\b(?:do not|don't|never|without) (?:edit|chang|modif|writ|touch)|\bno (?:edits|changes)\b", re.I)


def permission_line(mode: str, given: bool, known: bool) -> dict[str, str]:
    """The level a helper works at and where it came from, in the words helper.start answers with."""
    return {"level": mode, "from": "the permissionMode you sent" if given else "this chat's own level" if known
            else "this chat has no level recorded (an outside chat), so the helper may only read"}


DONE = {"completed", "failed", "cancelled", "interrupted", "stopped"}
ENDED = {"completed", "failed", "stopped"}  # a helper record's own final statuses
_lock = threading.RLock()


def _bus(root):
    from .ui_command_bus import bus_for
    return bus_for(Path(root))


RESULT_CHARS = 200_000  # 21 Nov: was a silent cut at 20,000


def _clip_result(text) -> str:
    """A helper's answer for its parent: whole up to RESULT_CHARS, and a cut says so instead of hiding it."""
    text = str(text or "")
    if len(text) <= RESULT_CHARS:
        return text
    return text[:RESULT_CHARS] + f"\n\n[Cut here: the full answer is {len(text):,} characters; read it from the helper's chat.]"


def _now():
    from .ui_command_bus import now
    return now()


def save(root, record: dict) -> dict:
    record = {**record, "updatedAt": _now()}
    _bus(root).put("helper:" + record["id"], record)
    return record


def load(root, helper_id: str) -> dict:
    record = _bus(root).get("helper:" + str(helper_id or ""))
    if not record:
        raise ValueError("No helper with that id; helper.list shows this chat's helpers")
    return record


def helpers_of(root, parent: str) -> list[dict]:
    with _bus(root).connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'helper:%' AND json_extract(value,'$.mainChatId')=? ",
                          (parent,)).fetchall()
    return sorted((json.loads(value) for (value,) in rows), key=lambda row: row.get("startedAt") or "")


def _title(brief: str, title: str | None) -> str:
    text = " ".join(str(title or "").split()) or next((line.strip() for line in str(brief).splitlines() if line.strip()), "Helper")
    return text[:72].rstrip() + ("…" if len(text) > 72 else "")


def parent_chat(broker) -> str:
    """The calling chat's canonical id: a Claude Code chat through the mod (CALLER_CHAT), a native or Codex chat
    through its gateway (spawn_parent). Never a model-supplied id."""
    from .chat_work import CALLER_CHAT
    from .native_spawn_contracts import spawn_parent
    from .connected_sessions.registry import parse_session_id
    raw = CALLER_CHAT.get() or ""
    if raw:
        from .connected_sessions.claude_items import session_identity
        return session_identity(raw) if not parse_session_id(raw) else raw
    value = spawn_parent()
    if not value:
        return ""
    if parse_session_id(value):
        return value
    adapter = broker._adapter("neyvia")
    try:
        adapter._row(str(value))
    except (KeyError, FileNotFoundError):
        return ""
    return adapter._sid(str(value))


def parent_level(broker, parent: str) -> tuple[str, bool]:
    """The parent chat's own permission level from its newest run, and whether one was recorded (read-only when not)."""
    try:
        run = (broker.store.latest_many([parent]) or {}).get(parent) or {}
    except Exception:  # noqa: BLE001 - an unreadable run grants nothing
        run = {}
    mode = str(broker.access_now(run) or "")  # Danger mode's full access ends with Danger mode
    return LEVEL[RANK.get(mode, 0)], bool(mode)


def parent_folder(broker, parent: str) -> str | None:
    """The folder the calling chat works in. Soon after a start the chat list is empty: then its app is asked for this chat,
    and where that gives nothing its last turn says it, so its own folder never looks like somebody else's."""
    try:
        summary = broker.find_summary(parent, refresh=False) or broker.find_summary(parent)
    except Exception:  # noqa: BLE001
        summary = None
    cwd = getattr(summary, "cwd", None)
    if summary is None:
        try:
            cwd = ((broker.store.latest_many([parent]) or {}).get(parent) or {}).get("workspaceRoot")
        except Exception:  # noqa: BLE001 - an unknown folder is nobody's own
            cwd = None
    return cwd if cwd and (not overseer.probe(cwd) or os.path.isdir(cwd)) else None


def needs_yes(service, broker, parent: str, folder: str | None, mode: str, level: str, details: dict,
              by_danger: list | None = None, *, level_known: bool = True) -> dict | None:
    """What the person must allow before a helper of this chat works with ``mode`` in ``folder``: the card that waits, their
    no, or None. ``level``: what this chat may do itself, which holds for its own folder. ``folder`` None: a private folder
    Neyvia makes for the helper. ``by_danger`` gets a line when Danger mode said yes to more than the chat has.
    The owner's "sessions: always" switch (agent_starts) answers for one case only: a read or workspace session in the
    chat's own folder, at no more than the chat's recorded level."""
    from . import folder_rights
    named = folder_rights.right(mode)
    own = parent_folder(broker, parent) if folder else None
    elsewhere = bool(folder) and folder_rights.outside(service.bus.root, folder, own, folder_rights.turn_folder(broker, parent, own))
    raised = RANK.get(mode, 2) > RANK[level]
    if not raised and (not elsewhere or named is None or level == "full-access"):
        return None
    if elsewhere and not os.path.isdir(folder):
        raise ValueError(f"There is no folder {folder}. Nothing was started; make the folder first or name one that is there.")
    if not raised:
        return folder_rights.ask(service, folder, named, {"parent": parent, **details})
    if agent_starts.standing_yes(service.bus.root, broker, parent, mode, level=level, level_known=level_known, elsewhere=elsewhere):
        return None
    place = str(folder_rights.spelled(folder)) if folder else "a private folder of its own"
    text = f"Let a helper of this chat work with {mode} in {place}"
    details = {"parent": parent, "mode": mode, "folder": place, **details}
    # Before 25 Dec 2026 this answer named no folder. That yes was about the chat's own folder; that no was about all.
    before, bus = "helper:" + parent + ":" + mode, service.owner_bus() if hasattr(service, "owner_bus") else _bus(service.bus.root)
    key = before + ":" + (os.path.normcase(place) if folder else "")
    if bus.get("denied:" + before, False) or not elsewhere and bus.get("grant:" + before, False):
        key = before
    refusal = service.require_approval(key, text, details)
    if not refusal and by_danger is not None and not bus.get("grant:" + key, False):
        by_danger.append(key)  # nobody was asked: Danger mode is on
    return refusal


def lineage_env(run_id: str = "", session_id: str = "") -> dict[str, str]:
    """Env for a chat's own processes: an agent CLI started from its shell reports under this chat (NEYVIA_PARENT_*)."""
    return {key: value for key, value in (("NEYVIA_PARENT_RUN", run_id), ("NEYVIA_PARENT_CHAT", session_id)) if value}


def resolve_parent(broker, *, chat: str = "", run: str = "") -> str:
    """A parent from inherited lineage: a canonical chat id, else the run's chat."""
    from .connected_sessions.registry import parse_session_id
    if chat and parse_session_id(chat):
        return chat
    if run:
        try:
            return str(broker.get_run(run).get("sessionId") or "")
        except Exception:  # noqa: BLE001 - an unknown run names no parent
            return ""
    return ""


def _require_native_codex_account(broker) -> None:
    """Verify the account before asking its catalog for the Native helper model."""
    # Native starts its own CLI. A different executable may represent another account.
    explicit = os.environ.get("NEYVIA_CODEX_CLI", "").strip()
    if explicit and Path(explicit).is_file():
        from .connected_sessions.codex_rpc import resolve_command
        server = resolve_command()
        if not server or Path(server[0]).resolve() != Path(explicit).resolve():
            raise ValueError("Cannot verify Persistent support for the separate Native CLI account.")
    # Even a signed-out Codex may list the built-in models and their efforts.
    try:
        account = broker.app_auth("codex").get("kind")
    except Exception as exc:
        raise ValueError("Cannot verify the Codex account for Native Persistent.") from exc
    if account == "signed-out":
        raise ValueError("Sign in to Codex before starting a Native Persistent helper.")
    if account not in {"subscription", "api-key"}:
        raise ValueError("Cannot verify the Codex account for Native Persistent.")


def _check_model(broker, app: str, where: str, model, effort=None):
    """Refuse a model the agent's own account does not offer before anything starts.

    7 Dec: every helper asked for gpt-6.2-terra failed at once ("not supported when using Codex with a ChatGPT
    account"), 13 of 13 in three days, so the cheap tier silently never ran. The provider's own model list decides;
    when it cannot be read, the start goes ahead as before."""
    persistent = effort == "persistent"
    if persistent and (app not in {"codex", "neyvia"} or not model):
        raise ValueError("Persistent requires an explicit Codex model with Persistent support.")
    if not model:
        return model
    # Neyvia's picker has a row per runtime and provider, including local models
    # with the same name. Only Codex's own account list can grant this effort.
    native = persistent and app == "neyvia"
    if native:
        from .connected_sessions.neyvia_options import NATIVE_RUNTIME, parse_route_id
        from .native_spawn_contracts import native_chat_model
        route = parse_route_id(native_chat_model(model))
        if where != "neyvia" or not route or route[:2] != (NATIVE_RUNTIME, "openai-codex") or not route[2]:
            raise ValueError("Persistent in Neyvia requires a model on its Codex connection.")
        model = route[2]
    # A configured replacement app-server can represent a different account
    # from the ordinary local CLI. Its catalog cannot decide CLI access.
    if (where == "cli" or native) and os.environ.get("NEYVIA_CODEX_APP_SERVER_COMMAND"):
        if persistent:
            raise ValueError("Cannot verify Persistent support for the separate CLI account.")
        return model
    try:
        get_models = getattr(broker, "provider_models", None)
        account = "codex" if native else app
        rows = get_models(account) if get_models else broker.provider_options(account, None).get("models") or []
        listed = [str(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")]
    except Exception as exc:  # keep existing behavior for ordinary efforts
        if persistent:
            raise ValueError("Cannot verify Persistent support until the Codex model list is available.") from exc
        return model
    if persistent:
        if not any(isinstance(row, dict) and row.get("id") == model and row.get("available") is not False
                   and isinstance(row.get("efforts"), list) and "persistent" in row["efforts"] for row in rows):
            raise ValueError(f"{model} does not advertise Persistent on this account. Nothing was started.")
        return native_chat_model(model) if native else model
    if not listed or str(model) in listed:
        return str(model)
    if app == "claude-code":
        # Claude can advertise an alias and its resolved full model ID. Never
        # map an unlisted version to another model just because a word matches.
        if any(isinstance(row, dict) and row.get("resolvedModel") == model for row in rows):
            return model
        if model in {"haiku", "sonnet", "opus"}:
            matches = [item for item in listed if model in item.lower().split("-")]
            if len(matches) == 1:
                return matches[0]
        versions = {str(row["id"]): row["resolvedModel"] for row in rows if isinstance(row, dict) and row.get("id") and row.get("resolvedModel")}
        listed = [f"{name} ({versions[name]})" if name in versions else name for name in listed]
    own = [m for m in listed if "/" not in m][:10]
    raise ValueError(f"model: {model} is not offered to this {app} account. Its models: {', '.join(own or listed[:10])}. "
                     "Pick one of those; nothing was started.")


def _exact_model(broker, app: str, model) -> str | None:
    """The version behind a name such as "opus", as the agent's own model list gives it; None when it does not say."""
    if app not in {"claude-code", "neyvia"} or app == "neyvia" and not model:
        return None
    try:
        get_models = getattr(broker, "provider_models", None)
        rows = get_models(app) if get_models else broker.provider_options(app, None).get("models") or []
    except Exception:  # noqa: BLE001 - an unreadable list never stops a start
        return None
    for row in rows:
        if isinstance(row, dict) and row.get("resolvedModel") and (
                model in (row.get("id"), row["resolvedModel"]) if model else row.get("default")):
            return str(row["resolvedModel"])
    return None


def _usual_agent(service, broker, where: str) -> str:
    """Who helps when no agent was named: Codex. Where Codex is not on this computer, the agent this chat is with."""
    from .chat_sharing import app_of
    from .connected_sessions.neyvia_options import codex_known_missing
    if where != "neyvia" or not codex_known_missing(service.backend):
        return "codex"
    own = app_of(parent_chat(broker))
    return own if own in APPS else "neyvia"


def start(service, args: dict) -> dict:
    from .connected_sessions.broker import broker_for
    broker = broker_for(service.bus.root, service.backend)
    brief = str(args.get("brief") or "").strip()
    if not brief:
        raise ValueError("brief: say what the helper should do and what to report back")
    where = str(args.get("where") or "neyvia")
    app = str(args.get("agent") or _usual_agent(service, broker, where))
    if app not in APPS or where not in {"neyvia", "cli"}:
        raise ValueError("agent is codex, claude-code, opencode or neyvia; where is neyvia or cli")
    if where == "cli" and app != "codex":
        raise ValueError("The CLI route runs the Codex CLI; for another agent use where='neyvia'")
    if app == "neyvia" and args.get("effort") == "persistent":
        _require_native_codex_account(broker)
    args = {**args, "model": _check_model(broker, app, where, args.get("model"), args.get("effort"))}
    parent = parent_chat(broker)
    if not parent:
        raise ValueError("helper.start links the helper under the chat that calls it; call it from a Neyvia chat")
    level, known = parent_level(broker, parent)
    mode = str(args.get("permissionMode") or level)
    permission = permission_line(mode, bool(args.get("permissionMode")), known)
    from .chat_sharing import app_of, held_back_from
    held = held_back_from(service.bus.root, {"session_id": parent}, app, args.get("model") or "")
    if held:
        return {"ok": False, "status": "refused", "started": False, "permission": permission, "error": held + " No helper was started.",
                "next": "Do this part in this chat, or start the helper where this chat already is"
                        + (f": agent='{app_of(parent)}' with this chat's model." if app_of(parent) in APPS else ".")}
    folder = args.get("folder") or parent_folder(broker, parent)
    silent = bool(folder) and not overseer.probe(folder)  # nothing below may touch a folder that does not answer
    if folder and not silent:
        folder = str(service.safe_path(folder))
    elif folder:
        folder = str(folder)
    from .danger_access import lent, record as danger_record
    marker, by_danger = None, []
    if mode == "full-access":
        marker = lent(service.bus.root, broker._marked((broker.store.latest_many([parent]) or {}).get(parent)))
    title = _title(brief, args.get("title"))
    helper_id = "hlp-" + uuid.uuid4().hex[:12]
    request_id = str(args.get("requestId") or helper_id)
    if not silent:  # before anything is asked: a card for a session that cannot start would only waste the person's yes
        other = overseer.writer_clash(service.bus.root, {"folder": folder, "permissionMode": mode, "team": TEAM.get()}, broker)
        if other and request_id not in (other.get("requestId"), *other.get("aliases", [])) and (other.get("brief"), other.get("app")) != (brief, app):
            return _clash_answer({"folder": folder}, other, permission)
    refusal, paid_ok = None, False
    from .launch_card import said_yes
    owner = said_yes(brief, app, folder, mode)  # the person pressed Start on a card that showed exactly this
    if owner:
        paid_ok = owner[4]
    elif not silent:  # a held session is asked about when its folder answers again (overseer.release)
        refusal = agent_starts.ask_paid(service, broker, parent, app, args.get("model"), brief)
        paid_ok = refusal is None
        refusal = refusal or needs_yes(service, broker, parent, folder, mode, level, {"brief": brief[:400]}, by_danger, level_known=known)
        if refusal and refusal.get("status") == "denied":
            return refusal
    if by_danger and not marker:  # the person said nothing: this helper has it no longer than Danger mode is on
        marker = {"since": danger_record(service.bus.root).get("changedAt"), "own": level}
    exact = _exact_model(broker, app, args.get("model"))
    waits = None if refusal else overseer.hold_for(service.bus.root, app, folder)
    for other in helpers_of(service.bus.root, parent):  # a start that failed for want of an answer must count as held
        if other.get("brief") == brief and other.get("status") in {"starting", "running", "queued"}:
            refresh(broker, service.bus.root, other)
    held = None
    with _lock:
        with _bus(service.bus.root).connect() as db:
            row = db.execute("SELECT value FROM state WHERE key LIKE 'helper:%' AND json_extract(value,'$.requestId')=? "
                             "AND json_extract(value,'$.mainChatId')=?", (request_id, parent)).fetchone()
        if row:
            existing = json.loads(row[0])
            requested = {"brief": brief, "app": app, "where": where, "model": args.get("model") or None,
                         "effort": args.get("effort") or None, "title": _title(brief, args.get("title"))}
            if args.get("folder"):
                requested["folder"] = folder
            if args.get("permissionMode"):
                requested["permissionMode"] = mode
            if any(existing.get(key) != value for key, value in requested.items()):
                raise ValueError("This requestId already belongs to a different helper request in this chat")
            if existing.get("status") != "held":
                return {"ok": existing.get("status") != "failed", "replayed": True, **_public(existing)}
            held = existing
        # A start that waits is one start: the same brief sent again, under any id, is that one (26 Dec: sent seven times).
        held = held or next((row for row in helpers_of(service.bus.root, parent) if row.get("status") == "held"
                             and (row.get("brief"), row.get("app"), row.get("folder")) == (brief, app, folder)), None)
        if held and request_id not in (helper_id, held["requestId"]):
            held = save(service.bus.root, {**held, "aliases": [*held.get("aliases", []), request_id][-20:]})
        # A start that needs the person's say now is not answered by one made earlier, when it did not: its card is shown.
        same = None if held or refusal or args.get("again") or args.get("requestId") and not MINTED.fullmatch(request_id) else _just_started(
            service.bus.root, parent, {"brief": brief, "app": app, "where": where, "model": args.get("model") or None,
                                       "effort": args.get("effort") or None, **({"folder": folder} if folder else {}),
                                       **({"permissionMode": mode} if args.get("permissionMode") else {})})
        if same:
            # The first start went through and its answer was lost. The id this call came with finds that helper too, so
            # the caller's own follow-up (helper.list, the CL goal of a launch) reads the one that runs.
            if request_id != helper_id:
                same = save(service.bus.root, {**same, "aliases": [*same.get("aliases", []), request_id][-20:]})
            return {"ok": True, "replayed": True, **_public(same),
                    "message": "This chat started this helper " + _ago(same) + " ago with the same brief, folder and agent, so that one is "
                               "returned and no second one was started. again=true, or a requestId of your own, starts another."}
        if not held and mode == "read-only" and not args.get("permissionMode") and _CHANGES.search(brief) and not _NO_CHANGES.search(brief):
            # Said before it starts: a read-only helper told to change files waited for an approval nobody saw.
            return {"ok": False, "status": "permission_needed", "started": False, "permission": permission,
                    "error": "Nothing was started. This helper would be read-only (" + permission["from"] + "), and the brief asks "
                             "for changes. Send the same call with permissionMode='workspace' to let it change files and run commands "
                             "(the person approves it once), or permissionMode='read-only' to start it as it is.",
                    "example": {"tool": "neyvia.helper.start", "arguments": {**{key: value for key, value in args.items() if value not in (None, "")},
                                                                              "permissionMode": "workspace"}}}
        record = {"id": helper_id, "requestId": request_id, "mainChatId": parent, "app": app, "where": where,
                  "title": title, "brief": brief, "model": args.get("model") or None,
                  "effort": args.get("effort") or None, "permissionMode": mode, "folder": folder,
                  "startedAt": _now(), "status": "starting", **({"lent": marker} if marker and mode == "full-access" else {})}
        if exact:
            record["resolvedModel"] = exact
        if paid_ok:
            record["paidOk"] = True
        if owner:
            record["ownerOk"] = True
        if TEAM.get():
            record["team"] = TEAM.get()
        if not held:
            if not silent and (other := overseer.writer_clash(service.bus.root, record, broker)):
                return _clash_answer(record, other, permission)
            if refusal:
                record = overseer.hold(service.bus.root, record, "approval", "Waits for your yes before it starts.",
                                       approvalId=refusal.get("approvalId"))
            elif waits:
                record = overseer.hold(service.bus.root, record, *waits)
            else:
                save(service.bus.root, record)
    if held:  # outside the lock: starting one can take a while
        record = overseer.release(service, held, asked_again=True)
        if record.get("status") == "held":
            return _held_answer(record, permission, replayed=True)
        return {"ok": record.get("status") != "failed", "replayed": True, "permission": permission, **_public(record)}
    if record.get("status") == "held":
        overseer.joined(service, record)
        return {**refusal, "helperId": record["id"], "held": True, "why": record["holdReason"]} if refusal else _held_answer(record, permission)
    try:
        record = (_start_cli if where == "cli" else _start_chat)(service, broker, record)
    except Exception as exc:  # noqa: BLE001 - a failed start is saved with its reason, shown on the card
        record = save(service.bus.root, overseer.no_answer(record, str(exc)) or
                      {**record, "status": "failed", "error": str(exc)[:500], "endedAt": _now()})
        if record["status"] == "failed":
            return {"ok": False, "error": record["error"], "permission": permission, **_public(record)}
    if record.get("status") == "failed" and (again := overseer.no_answer(record, str(record.get("error") or ""))):
        record = save(service.bus.root, again)
    overseer.joined(service, record)
    if record.get("status") == "held":
        return _held_answer(record, permission)
    if record.get("status") == "failed":
        return {"ok": False, "permission": permission, **_public(record)}
    answer = {"ok": True, "permission": permission, **_public(record),
              "next": f"Its card is in this chat. helper.wait(id=\"{helper_id}\") returns its final reply; "
                      f"helper.stop(requestId=\"{request_id}\") stops it."}
    if READ_ONLY_NOTE.get(app) and record.get("permissionMode") == "read-only":
        answer["permissionNote"] = READ_ONLY_NOTE[app]
    return answer


def _clash_answer(record: dict, other: dict, permission: dict) -> dict:
    return {"ok": False, "status": "refused", "started": False, "permission": permission,
            "error": "Nothing was started. " + overseer.clash_words(record, other) + " Two sessions that change files never share a folder and branch.",
            "next": "Give this one its own git worktree inside this folder and pass it as folder= (no extra card), or "
                    "permissionMode='read-only', or start it after that one ends. Start your other sessions now."}


def _held_answer(record: dict, permission: dict, replayed: bool = False) -> dict:
    if record.get("holdCode") == "approval":
        return {"ok": False, "status": "approval_required", "approvalId": record.get("approvalId"), "held": True,
                "why": record.get("holdReason"), "permission": permission, **({"replayed": True} if replayed else {}),
                "helperId": record["id"], "requestId": record["requestId"]}
    return {"ok": True, "held": True, "permission": permission, **({"replayed": True} if replayed else {}), **_public(record),
            "why": record.get("holdReason"),
            "next": "Nothing else is stopped: start the other sessions and carry on. This one is kept"
                    + (" and waits for the person." if record.get("holdCode") == "unsure" else
                       " and starts by itself when that clears; do not send it again.")}


def _still_lent(root, record: dict) -> None:
    """Danger mode may have been switched off between the call and the start."""
    from .danger_access import still
    if still(root, record["permissionMode"], record.get("lent")) != record["permissionMode"]:
        raise ValueError("Danger mode gave this helper its full access, and it is off now, so the helper did not start. Start it again: "
                         "it then has the access of this chat.")


def _start_chat(service, broker, record: dict) -> dict:
    from .connected_sessions.authors import Sender
    from .connected_sessions.codex_rpc import CodexError
    from .connected_sessions.registry import ConnectedError
    from .neyvia_workspace_tools import harness_mode
    app = record["app"]
    note = ("\n\n(You are a helper started by another chat in Neyvia. Do the task, then end with a short report of "
            "what you did and the proof; that report goes back to the chat that started you.)")
    options = {"model": record.get("model"), "effort": record.get("effort"), "parentSessionId": record["mainChatId"],
               "permissionMode": harness_mode(app, record["permissionMode"])}
    if marker := record.get("lent"):
        options["chatAccess"] = harness_mode(app, marker["own"])  # full access goes with Danger mode; this is what the chat has
    else:
        options["accessFrom"] = "person"
    creation = {"title": record["title"], "derived": False, "brief": record["brief"][:400]}
    def admit():
        _still_lent(broker.root, record)
        return broker.new(app, record.get("folder"), record["brief"] + note, record.get("runRequestId") or record["requestId"], options, quiet=True,
                          sender=Sender("agent", record["mainChatId"], "helper"), creation=creation)

    try:
        started = admit()
    except (CodexError, ConnectedError) as exc:
        # Looking up the parent chat can itself hit backoff before the broker admits the run.
        if app != "codex" or getattr(exc, "code", "") != "app_server_backoff":
            raise
        data = getattr(exc, "extra", None) or getattr(exc, "data", None) or {}
        time.sleep(min(15.0, max(0.0, float(data.get("retryAfterSeconds", 0.5)))))
        started = admit()  # same parent, permission and idempotency key
    record = save(service.bus.root, {**record, "runId": started.get("runId"), "sessionId": started.get("sessionId"),
                                     "folder": record.get("folder") or started.get("workspaceRoot"),
                                     "status": "failed" if started.get("state") in {"failed", "interrupted"} else
                                     "queued" if started.get("state") == "queued" else "running",
                                     **({"error": started.get("error")} if started.get("error") else {})})
    deadline = time.time() + 20  # a new chat's id arrives with its provider's first answer
    while not record.get("sessionId") and record.get("runId") and record["status"] == "running" and time.time() < deadline:
        time.sleep(0.5)
        try:
            run = broker.get_run(record["runId"])
        except Exception:  # noqa: BLE001
            break
        if run.get("sessionId") or run.get("state") in DONE:
            record = save(service.bus.root, {**record, "sessionId": run.get("sessionId"),
                                             **({"status": "failed", "error": run.get("error")} if run.get("state") in {"failed", "interrupted"} else {})})
    return record


SAFE = re.compile(r"[A-Za-z0-9._|:/-]{1,80}")
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')


def _setting_for_cmd(setting: str) -> str:
    """One setting for Codex (TOML), as one word for cmd.exe and for the program it starts.

    cmd.exe ends its quotes at every quote, also at \\", and what follows an & there is a command. The words in a setting come
    from the project's own files, so such a quote is written only where nothing but letters and digits can follow it."""
    plain = not any(re.search(r"[\x00-\x1f\x7f'\"%]", json.loads(word)) for word in _STRING.findall(setting))

    def word(found: re.Match) -> str:
        text = json.loads(found[0])
        return f"'{text}'" if plain else '\\"' + re.sub(r"[^\w .:/-]", lambda sign: f"\\U{ord(sign[0]):08x}", text) + '\\"'
    return '"' + _STRING.sub(word, setting) + '"'


def _start_cli(service, broker, record: dict) -> dict:
    """The person asked for the Codex CLI: `codex exec` in a Neyvia terminal they can open, reporting into a chat
    linked under the parent. The brief goes in through a file on stdin, so no shell quoting can change it."""
    from .neyvia_agent import _codex_cli_command
    from .neyvia_panes import open_helper_terminal
    from .harness_mod_sessions import request as pack_request, linked_session_id
    codex = _codex_cli_command()
    if not codex:
        raise ValueError("The Codex CLI is not installed on this PC; use where='neyvia' or install Codex")
    from .connected_sessions.projectless import home
    folder = record.get("folder") or home(service.bus.root, "codex", "helper:" + record["id"])  # its chat has no folder: a private one
    work = Path(service.bus.root) / ".agent_control" / "helpers" / record["id"]
    work.mkdir(parents=True, exist_ok=True)
    (work / "brief.txt").write_text(record["brief"], encoding="utf-8")
    quoted = (lambda value: f'"{value}"') if os.name == "nt" else (lambda value: shlex.quote(str(value)))
    flags = ["exec", "--skip-git-repo-check", "-C", quoted(folder), "-o", quoted(work / "last-message.txt")]
    if record.get("model"):
        if not SAFE.fullmatch(record["model"]):
            raise ValueError("model: a plain model name")
        flags += ["-m", quoted(record["model"])]
    if record.get("effort"):
        if not SAFE.fullmatch(record["effort"]):
            raise ValueError("effort: a plain effort name")
        flags += ["-c", quoted(f"model_reasoning_effort={record['effort']}")]
    flags += {"read-only": ["-s", "read-only"], "workspace": ["-s", "workspace-write"],
              "full-access": ["--dangerously-bypass-approvals-and-sandbox"]}[record["permissionMode"]]
    from .project_programs import codex_arguments
    trust, own_text = codex_arguments(service.bus.root, folder, "read-only", record["mainChatId"],
                                      codex if record["permissionMode"] == "read-only" else "")
    if "--ignore-rules" in trust:
        flags.append(trust.pop())
    for value in trust[1::2]:
        flags += ["-c", _setting_for_cmd(value) if os.name == "nt" else quoted(value)]
    if own_text:
        (work / "brief.txt").write_text(record["brief"] + "\n\n" + own_text, encoding="utf-8")
    line = quoted(codex) + " " + " ".join(flags) + " - < " + quoted(work / "brief.txt")
    session = "helper-" + record["id"]
    _still_lent(service.bus.root, record)
    user = service.backend.username
    # The linked chat exists before the CLI starts: its hook and Neyvia pack (NEYVIA_PACK_SESSION) report into it.
    report = {"operation": "report", "harness": "codex", "session": session, "cwd": folder, "helperId": record["id"],
              "parentChat": record["mainChatId"], "source": "exec"}
    linked = pack_request(service.backend, {**report, "state": "working", "answer": record["title"]}, user=user)
    env = {"NEYVIA_PACK_SESSION": session, "NEYVIA_PARENT_CHAT": record["mainChatId"], "NEYVIA_HELPER_ID": record["id"]}
    shell = ["cmd.exe", "/d", "/s", "/c"] if os.name == "nt" else ["/bin/sh", "-c"]
    try:
        terminal = open_helper_terminal(service.bus.root, [*shell, line], folder, env,
                                        title="Codex CLI helper · " + record["title"])
    except Exception as exc:  # the linked chat would say "working" for ever
        pack_request(service.backend, {**report, "state": "error", "answer": "The Codex CLI could not start: " + str(exc)[:400]}, user=user)
        raise
    record = save(service.bus.root, {**record, "folder": folder, "status": "running", "sessionId": linked_session_id(linked["conversationId"]),
                                     "conversationId": linked["conversationId"], "terminalId": terminal.id,
                                     "packSession": session, "command": line})
    threading.Thread(target=_follow_cli, args=(service, record, terminal, work), name="neyvia-helper-" + record["id"],
                     daemon=True).start()
    return record


def _follow_cli(service, record: dict, terminal, work: Path) -> None:
    """When the CLI exits, its last message is the helper's result: saved on the record and the linked chat."""
    from .harness_mod_sessions import request as pack_request
    with terminal.cond:
        while terminal.alive:
            terminal.cond.wait(5)
    try:
        final = (work / "last-message.txt").read_text(encoding="utf-8").strip()
    except OSError:
        final = ""
    ok = terminal.exit_code in (0, None) and bool(final)
    if not final:
        text, _, _ = terminal.since(max(0, terminal.total - 1500))
        from .connected_sessions.claude_terminal import _ANSI
        final = "The Codex CLI ended without a final message. Its last output:\n" + _ANSI.sub("", text).strip()[-1200:]
    current = load(service.bus.root, record["id"])
    stopped = current.get("status") == "stopped"  # helper.stop closed its terminal: keep that, not "failed"
    ok = ok and not stopped
    record = save(service.bus.root, {**current, "status": "stopped" if stopped else "completed" if ok else "failed",
                                     "result": _clip_result(final), "exitCode": terminal.exit_code,
                                     "endedAt": current.get("endedAt") if stopped else _now()})
    try:
        pack_request(service.backend, {"operation": "report", "harness": "codex", "session": record["packSession"],
                                       "cwd": record["folder"], "state": "idle" if ok else "error", "answer": _clip_result(final),
                                       "helperId": record["id"], "parentChat": record["mainChatId"], "source": "exec"},
                     user=service.backend.username)
    except Exception:  # noqa: BLE001 - the record already holds the result
        pass


def _final_reply(broker, session_id: str) -> str:
    try:
        page = broker.read(session_id, recent=True, limit=30)
    except Exception:  # noqa: BLE001
        return ""
    for item in reversed(page.get("items") or []):
        data = item.get("data") or {}
        if item.get("kind") == "assistant" and str(data.get("text") or "").strip():
            return str(data["text"]).strip()
    return ""


def _newest_run(broker, record: dict) -> dict:
    """The helper chat's newest run: a restart or an update continues a cut-off turn under another run id, so the run
    helper.start returned may have ended long ago."""
    run = {}
    if record.get("sessionId"):
        run = (broker.store.latest_many([record["sessionId"]]) or {}).get(record["sessionId"]) or {}
    return run or (broker.get_run(record["runId"]) if record.get("runId") else {})


def refresh(broker, root, record: dict) -> dict:
    """A Neyvia-chat helper's status from its chat's newest run, and its final reply once that run ended."""
    if record.get("where") == "cli" or record.get("status") == "failed" and not record.get("runId"):
        return record
    try:
        run = _newest_run(broker, record)
    except Exception:  # noqa: BLE001 - the saved record stays as it was
        return record
    if str(run.get("state") or "") in WAITING_FOR_OWNER and not run.get("pendingRequest") and run.get("runId"):
        try:  # the live run holds the request; the saved row can lag behind it
            run = broker.get_run(run["runId"]) or run
        except Exception:  # noqa: BLE001
            pass
    updated = _from_run(broker, record, run)
    if updated.get("status") == "failed" and record.get("status") not in ENDED:
        if again := overseer.no_answer(updated, str(updated.get("error") or "")):
            return save(root, again)
    chat = str(updated.get("sessionId") or "")
    if (updated.get("app") == "claude-code" and chat and "pending%3A" not in chat and
            (updated.get("status") == "running" and not updated.get("modelUsed") or
             updated.get("status") in ENDED and record.get("status") not in ENDED)):
        used = broker._session_model(chat)  # what its transcript says replied, not what was asked for
        if used:
            updated = {**updated, "modelUsed": used}
    return save(root, updated) if updated != record else record


def _from_run(broker, record: dict, run: dict) -> dict:
    """Project a fresh broker run, including promotion of its provisional chat ID."""
    state = str(run.get("state") or "")
    patch: dict[str, Any] = {}
    if run.get("sessionId") and (not record.get("sessionId") or
            record["sessionId"] == run.get("pendingSessionId") and run.get("runId") == record.get("runId")
            and record["sessionId"] != run["sessionId"]):
        patch["sessionId"] = run["sessionId"]
    if state in {"cancelled", "stopped"} or record.get("status") == "stopped" and state in {"", "queued"}:
        status = "stopped"  # helper.stop, or its chat's Stop; a stopped queued run never starts
    elif state in WAITING_FOR_OWNER or state in {"completed", "queued"}:
        status = state  # queued: admitted, waiting for room; it starts by itself (helper.stop cancels it)
    elif state in {"failed", "interrupted"}:
        status = "failed"
    else:
        status = "running" if state else record.get("status")
    if status != record.get("status"):
        patch["status"] = status
    if status == "failed" and run.get("error") and run["error"] != record.get("error"):
        patch["error"] = run["error"]
    if status == "stopped" and not record.get("stopReason"):
        patch["stopReason"] = _stop_reason(record, run)
    if status in WAITING_FOR_OWNER:
        waiting = _waiting_for(run.get("pendingRequest"))
        if waiting != record.get("waitingFor"):
            patch["waitingFor"] = waiting
    elif record.get("waitingFor"):
        patch["waitingFor"] = None
    if status in ENDED and (not record.get("endedAt") or "sessionId" in patch):
        patch["endedAt"] = record.get("endedAt") or run.get("finishedAt") or run.get("updatedAt") or _now()
        reply = _final_reply(broker, patch.get("sessionId") or record.get("sessionId") or "")
        # A failed run leads with what went wrong; a finished one with its final reply.
        patch["result"] = ((run.get("error") or reply) if status == "failed" else (reply or run.get("error")) or "")
        patch["result"] = _clip_result(patch["result"])
    elif (status == "running" or status in WAITING_FOR_OWNER) and record.get("endedAt"):
        patch.update(endedAt=None, result=None, error=None, stopReason=None, collectedAt=None)  # written to again: working once more
    return {**record, **patch} if patch else record


STOPPED_BY_PARENT = "Stopped by the chat that started it"


def _stop_reason(record: dict, run: dict) -> str:
    """Who or what stopped a helper, in words: the chat that started it (helper.stop), a Stop in Neyvia, its agent
    process ending (a restart or a crash), or the run's own notice. 8 Dec felt log: 'stopped' with no reason."""
    if str(record.get("error") or "").startswith(STOPPED_BY_PARENT):
        return STOPPED_BY_PARENT + " (helper.stop)."
    notice = str(run.get("error") or run.get("stopReason") or "").strip()
    if run.get("personStop") or run.get("stopSource") == "person":  # as clients see a run, or as it is saved (_newest_run)
        # Every Stop goes through the same broker call: the person's Stop button, or another chat's stop tool. Its first
        # notice says that the program may still work, which this line would go on saying.
        return ("Stopped from Neyvia: the Stop in its chat, or a stop call from another chat"
                + (f" ({notice})" if notice and notice != "Stopped by you." and "unconfirmed" not in notice else "") + ".")
    if notice:
        return notice[:500]
    return "Stopped without a recorded reason (its run ended as cancelled; a restart or its agent process ending can do this)."


def _waiting_for(pending: Any) -> dict | None:
    """The request a waiting helper is held on, short enough to read in a list: kind, what it asks, its request id."""
    if not isinstance(pending, dict):
        return None
    asks = [str(pending.get(key)) for key in ("title", "command", "path", "detail", "reason", "message") if pending.get(key)]
    for question in (pending.get("questions") or [])[:3]:
        if isinstance(question, dict) and question.get("question"):
            asks.append(str(question["question"]))
    text = " | ".join(asks).strip()
    row = {"kind": str(pending.get("kind") or "request"), "asks": (text[:400] + ("…" if len(text) > 400 else "")) or None,
           "requestId": pending.get("requestId")}
    if isinstance(pending.get("choices"), list):
        row["choices"] = [str(choice) for choice in pending["choices"][:6]]
    return {key: value for key, value in row.items() if value}


def _how_to_answer(record: dict) -> str:
    return ("Only the person can answer it: it shows as Needs you in Neyvia, in the helper's own chat"
            + (f" ({record['sessionId']})" if record.get("sessionId") else "") + ", linked under this chat. "
            f"helper.stop(id=\"{record['id']}\") stops it instead"
            + ("; a read-only helper that must edit or run commands is better started again with permissionMode='workspace'."
               if record.get("permissionMode") == "read-only" else "."))


def _public(record: dict) -> dict:
    keys = ("id", "requestId", "title", "app", "where", "status", "sessionId", "runId", "terminalId", "model", "resolvedModel", "modelUsed", "effort",
            "permissionMode", "folder", "startedAt", "endedAt", "result", "error", "exitCode", "stopReason", "waitingFor",
            "holdCode", "holdReason")
    row = {"helperId": record["id"], "childId": record.get("sessionId"),
           **{key: record.get(key) for key in keys if record.get(key) is not None
              and (record.get("status") == "held" or not key.startswith("hold"))}}
    if record.get("status") in WAITING_FOR_OWNER:
        row["next"] = _how_to_answer(record)
    return row


# A requestId Neyvia made for a call that came without one (the MCP server, the packs, launch_program): not the caller's
# own wish for a separate helper.
MINTED = re.compile(r"hlp-[0-9a-f]{32}")
SAME_HELPER_SECONDS = 600


def _age(record: dict) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(record.get("startedAt")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")


def _ago(record: dict) -> str:
    seconds = max(0, int(_age(record)))
    return f"{seconds} s" if seconds < 120 else f"{seconds // 60} min"


def _just_started(root, parent: str, wanted: dict) -> dict | None:
    """The helper this chat started in the last ten minutes with the same brief, folder, agent and model, when the caller
    repeats a start whose answer it never got. One that failed or was stopped is not returned: asking again means again."""
    rows = [row for row in helpers_of(root, parent) if row.get("status") not in {"failed", "stopped"} and _age(row) < SAME_HELPER_SECONDS
            and all(row.get(key) == value for key, value in wanted.items())]
    return max(rows, key=lambda row: row.get("startedAt") or "", default=None)


def _find(root, key: str, parent: str = "") -> dict:
    """One helper by any id its caller holds: the helper id (hlp-<12 hex>), the requestId it was started with, or its
    run id (the broker's run is named by the requestId). Scoped to the parent chat when known."""
    key = str(key or "").strip()
    if key:
        with _bus(root).connect() as db:
            rows = db.execute("SELECT value FROM state WHERE key LIKE 'helper:%' AND (key=? OR json_extract(value,'$.requestId')=? "
                              "OR json_extract(value,'$.runId')=? OR EXISTS (SELECT 1 FROM json_each(state.value,'$.aliases') AS a WHERE a.value=?))",
                              ("helper:" + key, key, key, key)).fetchall()
        found = [json.loads(value) for (value,) in rows]
        found = [row for row in found if not parent or row.get("mainChatId") == parent] or ([] if parent else found)
        if found:
            return max(found, key=lambda row: row.get("startedAt") or "")
    raise ValueError("No helper of this chat has that id or requestId; helper.list shows this chat's helpers")


def _named(root, args: dict, names: tuple, parent: str) -> dict:
    """The one helper a call names. Ids of two different helpers in one call are refused: no guess stops or reads one."""
    given = [name for name in names if args.get(name)]
    found = []
    for name in given:
        try:
            found.append(_find(root, args[name], parent))
        except ValueError:
            if name != "requestId" or not found:  # one that no helper has: Neyvia adds it to a call that came without
                raise
    found = found or [_find(root, "", parent)]
    if len({record["id"] for record in found}) > 1:
        raise ValueError(" and ".join(given) + " belong to two different helpers, so nothing was done. Give only one of them; "
                         "helper.list shows this chat's helpers")
    return found[0]


def wait(service, args: dict) -> dict:
    from .connected_sessions.broker import broker_for
    broker = broker_for(service.bus.root, service.backend)
    caller = parent_chat(broker)
    if not caller:
        raise ValueError("helper.wait reads a helper of the chat that calls it")
    record = _named(service.bus.root, args, ("id", "helperId", "requestId"), caller)
    deadline = time.time() + max(0, min(int(args.get("seconds") if args.get("seconds") is not None else 240), 540))
    while True:
        record = refresh(broker, service.bus.root, load(service.bus.root, record["id"]))
        status = record.get("status")
        if status == "held":
            record = overseer.release(service, record)
            status = record.get("status")
        if status in ENDED or status in WAITING_FOR_OWNER or status == "held" or time.time() >= deadline:
            break
        time.sleep(2)
    done = status in ENDED
    if done and not record.get("collectedAt"):
        record = save(service.bus.root, {**record, "collectedAt": _now()})  # read here: the overseer need not say it
    reply = {"ok": True, "done": done, **_public(record)}
    if status in WAITING_FOR_OWNER:
        reply["next"] = WAITING_FOR_OWNER[status] + " " + _how_to_answer(record)
    elif status == "held":
        reply["next"] = (str(record.get("holdReason")) + " Carry on with other work: you get a message here when this one "
                         "ends or needs you. helper.stop drops it.")
    elif not done:
        reply["next"] = (("Queued: it starts by itself when there is room. " if status == "queued" else "Still working. ")
                                              + f"Call helper.wait(id=\"{record['id']}\") again, or carry on and check later; "
                                              "helper.stop stops it.")
    return reply


def stop(service, args: dict) -> dict:
    """Stop one helper of the calling chat: a queued run is cancelled before it starts, a working one is stopped
    through its chat's own Stop (broker.stop), a CLI helper's terminal is closed. Never another chat's helper."""
    from .connected_sessions.broker import broker_for
    broker = broker_for(service.bus.root, service.backend)
    parent = parent_chat(broker)
    if not parent:
        raise ValueError("helper.stop stops a helper of the chat that calls it; call it from a Neyvia chat")
    record = refresh(broker, service.bus.root, _named(service.bus.root, args, ("id", "requestId"), parent))
    if record.get("status") in ENDED:
        return {"ok": True, "stopped": False, "already": record["status"], **_public(record)}
    if record.get("status") == "held":  # nothing runs yet: it is only dropped
        record = save(service.bus.root, {**record, "status": "stopped", "endedAt": _now(), "error": STOPPED_BY_PARENT,
                                         "stopReason": STOPPED_BY_PARENT + " (helper.stop)."})
    elif record.get("where") == "cli":
        from .neyvia_panes import _terminals
        terminal = _terminals.get(str(record.get("terminalId") or ""))
        record = save(service.bus.root, {**record, "status": "stopped", "endedAt": _now(),
                                         "error": STOPPED_BY_PARENT})
        if terminal is not None:
            terminal.close()
    elif record.get("runId"):
        run = broker.stop(_newest_run(broker, record).get("runId") or record["runId"])
        record = save(service.bus.root, {**_from_run(broker, {**record, "error": STOPPED_BY_PARENT}, run), "status": "stopped",
                                         "endedAt": record.get("endedAt") or _now()})
    else:
        raise ValueError("That helper is still being started; call helper.stop again in a moment")
    return {"ok": True, "stopped": True, **_public(record)}


def pack_call(gateway, name: str, args: dict) -> dict:
    """helper.start / helper.stop for an outside (pack) chat, answered in seconds.

    One direct gateway call (the gateway still checks this chat's grants, as the Claude Code mod's direct route does),
    then the parent-bound helper.list observer reads back what really happened. It does not run a CL G/do/done
    program: done() also walks the whole service root for changed deliverables (language and eyes gates), which took
    2-4 minutes on 7 Dec while other agents edited files, held the chat's CL lock, and turned admitted starts into
    client timeouts that callers retried (duplicate helpers). The requestId is the idempotency key: a repeat with
    the same one returns the same helper instead of starting another."""
    from .neyvia_manuals import checked_action_output, unwrap
    args = dict(args or {})
    short = name.removeprefix("neyvia.")
    if short == "helper.start":
        args["requestId"] = str(args.get("requestId") or "hlp-" + uuid.uuid4().hex)
    output = gateway.call_native(name, args, action_id="pack-" + uuid.uuid4().hex)
    try:
        value = unwrap(checked_action_output(gateway.native, name, output)) if isinstance(output, dict) else {}
    except RuntimeError as exc:  # a refused or failed call: keep its fields and reason, then read back what exists
        inner = output.get("result") if isinstance(output.get("result"), dict) else output
        value = {**inner, "ok": False, "error": str(exc)[:500]}
    value = value if isinstance(value, dict) else {}
    if value.get("status") == "approval_required" or value.get("approvalId") or value.get("requiresApproval"):
        return {**value, "requestId": args.get("requestId"), "state": "waiting_for_approval",
                "next": "Nothing started yet: the person approves this in Neyvia, then call again with the same requestId."}
    request_id = value.get("requestId") or args.get("requestId") or args.get("id")
    try:
        seen = unwrap(gateway.call_native("neyvia.helper.list", {"requestId": request_id})) if request_id else {}
    except RuntimeError:
        seen = {}
    helper = (seen or {}).get("helper") or {}
    request_id = helper.get("requestId") or request_id
    if short == "helper.stop":
        return {**value, **helper, "ok": value.get("ok") is not False, "requestId": request_id}
    status = helper.get("status")
    admitted = bool((seen or {}).get("admitted"))
    state = ("refused" if not helper else "failed" if status == "failed" else status if status in {"queued", "stopped", "held"} | set(WAITING_FOR_OWNER)
             else "admitted" if admitted else "starting")
    answer = {**value, **helper, "ok": bool(helper) and state not in {"refused", "failed"}, "requestId": request_id,
              "admitted": admitted, "state": state}
    if not answer["ok"]:
        answer["error"] = str(helper.get("error") or value.get("error") or value.get("message") or "No helper was started")
    elif state == "held":
        answer["next"] = str(helper.get("holdReason")) + " It is kept and starts by itself; carry on with other work."
    elif helper.get("helperId"):
        answer["next"] = (f"helper.wait(id=\"{helper['helperId']}\") returns its result; helper.stop(requestId=\"{request_id}\") "
                          "stops it. Repeating this call with the same requestId never starts a second helper.")
    return answer


def listing(service, args: dict) -> dict:
    from .connected_sessions.broker import broker_for
    broker = broker_for(service.bus.root, service.backend)
    parent = parent_chat(broker)
    if not parent:
        raise ValueError("helper.list reads the helpers of the chat that calls it")
    if args.get("requestId"):
        try:  # the requestId, or the helper id / run id helper.start returned
            record = _find(service.bus.root, args["requestId"], parent)
        except ValueError:
            record = {}
        admitted = False
        if record.get("where") == "neyvia" and record.get("runId"):
            run = broker.store.run_binding(record["runId"]) or {}
            admitted = (run.get("runId") == (record.get("runRequestId") or record["requestId"]) and run.get("parentSessionId") == parent
                        and run.get("app") == record["app"])
            record = refresh(broker, service.bus.root, record)
        elif record.get("where") == "cli" and record.get("conversationId") and record.get("terminalId"):
            try:
                chat = service.backend.conversation_store.get_conversation(record["conversationId"], include_semantic=False)
            except KeyError:
                chat = {}
            meta = chat.get("metadata") or {}
            admitted = meta.get("parentSessionId") == parent and meta.get("helperId") == record["id"]
        return {"ok": True, "admitted": admitted, "helper": _public(record) if record else None}
    return {"ok": True, "helpers": [_public(refresh(broker, service.bus.root, row)) for row in helpers_of(service.bus.root, parent)]}


def launch_program(args: dict) -> tuple[str, str]:
    """Submit one checked launch; the generated identity is kept for reconciliation."""
    request_id = args.get("requestId") or "hlp-" + uuid.uuid4().hex
    quote = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False)
    arguments = ", ".join(key + "=" + quote(value) for key, value in {**args, "requestId": request_id}.items())
    goal = "helper.list(requestId=" + quote(request_id) + ").admitted == true"
    return request_id, "G: " + goal + "\ndo helper.start(" + arguments + ")\ndone()"


def call(service, name: str, args: dict) -> dict:
    if name == "helper.start":
        return start(service, args or {})
    if name == "helper.wait":
        return wait(service, args or {})
    if name == "helper.list":
        return listing(service, args or {})
    if name == "helper.stop":
        return stop(service, args or {})
    raise ValueError("Unknown helper action")


def roster(broker, parent: str) -> list[dict]:
    """The parent's helpers as run-view rows (the in-chat card and Run board read these)."""
    from .connected_run_view import APP_LABEL
    from .harness_mod_sessions import merged_into
    parents = [parent, *merged_into(parent)]  # helpers its folded pack report chat started are this chat's too
    rows = []
    for record in [record for each in parents for record in helpers_of(broker.root, each)]:
        record = refresh(broker, broker.root, record)
        state = record.get("status")
        status = "blocked" if state in WAITING_FOR_OWNER or state == "held" else {
            "completed": "done", "failed": "error", "stopped": "error", "running": "running", "starting": "running",
            "queued": "running"}.get(state, "unknown")
        harness = ("Codex CLI" if record.get("where") == "cli" else APP_LABEL.get(record["app"], LABEL.get(record["app"], record["app"])))
        rows.append({"id": "helper:" + record["id"], "helperId": record["id"], "source": "helper", "where": record.get("where"),
                     "title": record["title"], "app": record["app"], "harness": harness, "status": status,
                     "childId": record.get("sessionId"), "readable": bool(record.get("sessionId")), "toolId": None,
                     "threadId": None, "parentAgent": None, "model": record.get("modelUsed") or record.get("resolvedModel") or record.get("model"),
                     "effort": record.get("effort"),
                     "startedAt": record.get("startedAt"), "endedAt": record.get("endedAt"), "lastAt": record.get("updatedAt"),
                     "lastActiveAt": record.get("updatedAt"), "lastAction": "", "lastOutput": record.get("result") or "",
                     "result": record.get("result") or "", "toolCount": None, "brief": record.get("brief") or "",
                     "sawStart": True, "readError": "", "terminalId": record.get("terminalId"),
                     "blocker": WAITING_FOR_OWNER.get(state) or (record.get("holdReason") if state == "held" else record.get("error")) or ""})
    for each in parents:
        rows += linked_rows(broker, each, {row["childId"] for row in rows if row.get("childId")})
    return rows


def linked_rows(broker, parent: str, known: set) -> list[dict]:
    """Outside sessions that reported in under this chat by lineage (an agent CLI started from its shell)."""
    from .ui_command_bus import bus_for
    try:
        found = broker._adapter("neyvia")._query(
            "SELECT conversation_id, title, metadata_json, created_at, updated_at FROM conversations WHERE deleted_at IS NULL "
            "AND conversation_id LIKE 'mod_%' AND json_extract(metadata_json, '$.parentSessionId') = ? ORDER BY created_at",
            (parent,))
    except Exception:  # noqa: BLE001 - the roster stays as it is
        return []
    states = bus_for(broker.root).get("harnessModSessions", {}) or {}
    from .harness_mod_sessions import linked_session_id
    rows = []
    for cid, title, raw, created, updated in found:
        sid = linked_session_id(cid)
        if sid in known:
            continue
        state = (states.get(cid) or {}).get("state")
        rows.append({"id": "linked:" + cid, "source": "linked", "where": "cli", "title": title, "app": "codex",
                     "harness": "Codex CLI", "status": {"working": "running", "idle": "done", "error": "error"}.get(state, "unknown"),
                     "childId": sid, "readable": True, "toolId": None, "threadId": None, "parentAgent": None,
                     "startedAt": created, "endedAt": None if state == "working" else updated, "lastAt": updated,
                     "lastActiveAt": updated, "lastAction": "", "lastOutput": "", "toolCount": None, "brief": "",
                     "sawStart": True, "readError": "", "blocker": ""})
    return rows


_HELPER_CALL = re.compile(r"(?:^|[._])helper[._]start$")
# The result may arrive as JSON inside a JSON string (tools_call), so quotes can be escaped.
_HELPER_ID = re.compile(r'\\?"helperId\\?"\s*:\s*\\?"(hlp-[0-9a-f]{12})')
_CHILD_ID = re.compile(r'\\?"childId\\?"\s*:\s*\\?"((?:external|local):[^"\\]{1,200})')


def _arguments(data: dict) -> dict:
    for key in ("args", "input"):
        value = data.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, dict):
            return value
    return {}


def is_helper_call(data: dict) -> bool:
    """neyvia.helper.start called directly (helper_start, neyvia.helper.start) or through tools_call."""
    name = str(data.get("tool") or data.get("name") or "")
    if _HELPER_CALL.search(name.split("__")[-1]):
        return True
    args = _arguments(data)
    target = str(args.get("tool") or args.get("toolName") or args.get("name") or args.get("toolId") or "")
    called = name.split("__")[-1].split(".")[-1] in {"tools_call", "call", "invoke"}
    return called and target in {"neyvia.helper.start", "helper.start"}


_CLI_EXEC = re.compile(r"""(?:^|[\s"'&;|(])codex(?:\.exe|\.cmd)?["']?\s+(?:e|exec)(?:\s|$)""", re.I)


def tag_item(data: dict) -> dict:
    """Mark a helper.start tool item as the hand-off it is: ``data.agent`` (as for Agent/Task calls), filled with the
    helper's id and chat once the result arrives, so the card, the sidebar and the Run board find the child. A shell
    command that runs ``codex exec`` itself is marked too: its run reports in under this chat by lineage."""
    if isinstance(data, dict) and data.get("category") == "command" and _CLI_EXEC.search(str(data.get("command") or data.get("input") or "")):
        data["agent"] = {**(data.get("agent") or {}), "app": "codex", "helper": True, "where": "cli", "selfStarted": True,
                         "description": "Codex CLI helper"}
        return data
    if not isinstance(data, dict) or not is_helper_call(data):
        return data
    args = _arguments(data)
    inner = args.get("arguments") if isinstance(args.get("arguments"), dict) else args
    agent = dict(data.get("agent") or {})
    agent.setdefault("app", str(inner.get("agent") or "codex"))
    agent.setdefault("description", _title(str(inner.get("brief") or ""), inner.get("title")))
    agent.setdefault("model", inner.get("model"))
    agent["helper"] = True
    agent["where"] = str(inner.get("where") or "neyvia")
    text = str(data.get("output") or "") + str(data.get("result") or "")
    found, child = _HELPER_ID.search(text), _CHILD_ID.search(text)
    if found:
        agent["helperId"] = found.group(1)
    if child:
        agent["childId"] = agent["sessionId"] = child.group(1)
    if data.get("status") == "error":
        agent["status"] = "error"
    data["agent"] = agent
    return data
