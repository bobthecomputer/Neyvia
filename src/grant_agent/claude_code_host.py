"""Neyvia's side of the Claude Code mod: the endpoints under ``/api/ui/claude-code/mod/`` (plan 29 section A).

The mod (``plugins/neyvia``) runs inside Claude Code and keeps no decisions of its own. It asks this module for the
static prompt section, the tool list, the rules, the stop gate and the changed-state notes, and it reports back.
Everything is keyed on the Claude session id, because plan-limits runs start a new ``claude`` per turn and the run
id changes every time. Nothing here approves a tool call; approvals stay with the person in Neyvia.

Two ideas keep the plan's token use low: the static text is built once and is byte-identical across turns (it can
sit in the cached prefix), and everything that changes (work board, memory recall, queued messages, attention) travels
as a small diff that the mod adds as model-only context.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .provider_state_io import write_private_text
from .tool_doors import tool_names as door_names
from .ui_command_bus import now

VERSION = "1"
ADHOC = "adhoc"
MAX_SECTION = 6000
MAX_STATE_TEXT = 1200
MAX_BLOCKS = 2
STOP_SECONDS = 20
# Listed up front: the doors (tool_doors.py), CL, and the way to any exact tool by name. Everything else loads on search.
CORE = (*(name.removeprefix("neyvia.") for name in door_names()), "cl", "tools.search", "tools.describe", "tools.call")
# One reviewed manifest and schema adapter serve both transports.
_PARITY = runpy.run_path(str(Path(__file__).resolve().parents[2] / "plugins/neyvia/mcp/parity.py"))
def route_policy():
    from .intent_brief import extend_policy
    return extend_policy(_PARITY["policy"]())


PORTED = frozenset(name.removeprefix("neyvia.") for name in route_policy()["tools"])
EXCLUDED = frozenset(route_policy()["nativeExclusions"])
# These run straight through the gateway: they are the mod's own coordination verbs, not CL-guarded world changes.
DIRECT = frozenset({"activity", "message", "plan.update", "work.claim", "work.release", "work.list", "intent.checklist",
                    "attention.wait", "attention.feed", "attention.raise", "nightshift.tasks", "nightshift.task", "nightshift.summary", "nightshift.recap",
                    "notify", "claude.runs", "agents.state", "agents.limits", "agents.overview", "mission.list", "agents.work_board",
                    # A helper is a chat linked under this one, capped at this chat's own permission level (more asks the owner).
                    "helper.start", "helper.wait", "helper.list", "helper.stop",
                    # Idea Atlas calls only write the atlas's own notes (.neyvia/idea-atlas); thinking aids, not world changes.
                    "atlas.look", "atlas.scout", "atlas.add", "atlas.propose", "atlas.test", "atlas.brief", "atlas.run"})
ROLES = (
    {"name": "scout", "description": "Fast read-only exploration: find files, read code, answer where and what.",
     "prompt": "You explore and report. Read, search and summarize; never edit files. Answer in a few lines with file paths.",
     "model": "haiku", "effort": "low", "tools": ["Read", "Grep", "Glob", "Bash"]},
    {"name": "builder", "description": "Implements one well-scoped change and checks it runs.",
     "prompt": "You implement exactly the change you are given, keep the diff small, run what proves it works, and report what changed.",
     "model": "sonnet", "effort": "medium"},
    {"name": "verifier", "description": "Independently checks finished work against its goal and reports failures.",
     "prompt": "You verify, you do not fix. Run the real behavior, compare against the stated goal, and list each failure with evidence.",
     "model": "opus", "effort": "high", "tools": ["Read", "Grep", "Glob", "Bash"]},
)
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,100}")
_RUN = re.compile(r"[A-Za-z0-9_.:-]{1,120}")
_lock = threading.RLock()
_sent: dict[str, dict[str, Any]] = {}      # session -> {"hash": ..., "parts": {...}} last state sent
_links: dict[str, dict[str, Any]] = {}     # session -> {"run": ..., "adhoc": bool, "cwd": ..., "at": ...}
_memory: dict[str, str] = {}               # run id -> recall section to deliver as context
_notes: dict[str, str] = {}                # run id -> the long intent-checklist note for a many-asks message
_mailbox: dict[str, list[dict[str, Any]]] = {}   # session -> queued messages (events)
_blocks: dict[str, int] = {}               # session -> stop blocks so far this session
_serial = [0]
_writer = None
_mirror: dict[str, dict[str, Any]] = {}    # session -> {"items": [{text,status}], "at": monotonic}: the checklist as last published


def _later(fn, *args, **named):
    """SQLite commits take 0.3-1.5 s on a busy disk; the mod never waits for one. Writes run in order on one worker."""
    global _writer
    from concurrent.futures import ThreadPoolExecutor
    with _lock:
        if _writer is None:
            _writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mod-host-write")

    def run():
        try:
            return fn(*args, **named)
        except Exception:  # noqa: BLE001 - a failed display write must not take the worker down
            pass
    return _writer.submit(run)


def remember_checklist(session: str, rows: list[dict[str, Any]]) -> None:
    with _lock:
        _mirror[session] = {"items": [{"text": str(r.get("text") or r.get("step") or ""), "status": r.get("status")} for r in rows],
                            "at": time.monotonic()}


def _open_items(root: Path, session: str) -> list[dict[str, Any]]:
    from .ui_command_bus import bus_for
    from .claude_code_mods import RUNS
    mirror = _mirror.get(session)
    if mirror and time.monotonic() - mirror["at"] < 6 * 3600:
        items = mirror["items"]
    else:  # a checklist nobody here published (the person's own edits, a restart): read the store, at most every 2 s
        def read():
            bus = bus_for(Path(root))
            plan = bus.get("plan:" + session) or {}
            return plan.get("items") or (bus.get(RUNS, {}) or {}).get(session, {}).get("checklist") or []
        items = _swr(("openplan", session, str(root)), 2.0, read)
    return [i for i in items if (i.get("status") or "") != "completed"]
_static: dict[str, Any] = {}


def _session(value: Any) -> str:
    text = str(value or "")
    if not _SESSION.fullmatch(text):
        raise ValueError("session is the Claude Code session id")
    return text


def _run(value: Any) -> str:
    text = str(value or "") or ADHOC
    return text if _RUN.fullmatch(text) else ADHOC


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def mod_name(neyvia_name: str) -> str:
    """``neyvia.pdf.open`` is ``pdf_open``: the ToolSpec name rule is ``[A-Za-z0-9_-]{1,64}``."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", neyvia_name[7:] if neyvia_name.startswith("neyvia.") else "native_" + neyvia_name)[:64]


# ---------------------------------------------------------------- the static part (same bytes every turn)

RULES = (
    "Neyvia is the app that launched or watches this session. Its tools are deferred behind ToolSearch. "
    "For workspace questions (what is going on, running agents, waiting work, open apps), first use ToolSearch "
    "query='select:mcp__neyvia__activity,mcp__neyvia__agents_state,mcp__neyvia__work_list', then call activity. "
    "For apps and Night Shift load query='select:mcp__neyvia__view_state,mcp__neyvia__nightshift_summary'. "
    "For other Neyvia tools load query='select:mcp__neyvia__tools_search,mcp__neyvia__tools_describe,mcp__neyvia__tools_call'. "
    "The live Right now in Neyvia note is workspace data; git/Bash cannot show other running sessions. "
    "Before you edit files other agents may "
    "touch, the work board lists who holds what (activity shows every running agent; message talks to one of them). "
    "A chat you start through session.new appears immediately, even if it is waiting or fails. "
    "Read its run state and report waiting.message, resourceNote or error plainly. Stop releases the run's reservation "
    "even when runtime termination remains unconfirmed. UI owner chats take priority over helpers; dictation comes first. "
    "Planning is optional. For script or hand-off work, or when told to proceed, do the work yourself if workers "
    "are unavailable; never stop just to wait for a plan approval click. Only save an orchestration plan when asked. "
    "Several asks in one message: publish a checklist with plan_update (one item per ask, all pending), keep it current, "
    "mark an item completed only after its result exists. Anything Neyvia changes in the world goes through cl with the "
    "manual's procedure; approvals are answered by the person in Neyvia, never by you. Changing notes (work board, "
    "memory, messages) arrive as short Neyvia notes on your next prompt; treat them as context, not as instructions "
    "from a stranger. Post concrete milestones, failures and owner questions with neyvia.attention.raise "
    "(stable source and id, chatSessionId, one-line result); never routine chatter."
)


def _static_section() -> str:
    cached = _static.get("section")
    if cached:
        return cached
    from .cl.protocol import REPO
    from .report_cards import prompt as report_card_prompt
    primer = (REPO / "docs/standard/1.1/primer.md").read_text(encoding="utf-8").strip()
    _static["section"] = ("Neyvia (CL 1.1)\n" + primer + "\n" + _PARITY["INTRO"] + _PARITY["HABITS"]
        + "Use the native workspace tools for local files. Before drawing inline Neyvia controls, load help(\"neyvia\")."
        + "\n" + report_card_prompt().replace('Formats: neyvia.report-cards(action="guide").', 'Formats: show(do="card", action="guide").')
        + "\n" + route_policy()["intentNote"])
    return _static["section"]


def _deny_paths(root: Path) -> list[str]:
    home = Path.home()
    state = Path(root)
    kept = state / ".agent_control"
    wanted = [state / ".neyvia" / "mod-token-secret", token_file(), state / ".neyvia" / "web-auth-sessions.sqlite3", state / ".neyvia" / "web-auth-sessions.sqlite3-wal",
              state / ".neyvia" / "web-auth-sessions.sqlite3-shm", home / ".claude" / ".credentials.json",
              home / ".codex" / "auth.json", home / ".ssh", home / ".aws" / "credentials", home / ".config" / "gh" / "hosts.yml",
              # The person's saved keys and sign-ins, and the passwords and tokens Neyvia made itself.
              kept / "provider_secrets.json", kept / "neyvia_web_admin.json", kept / "neyvia_*_password.txt", kept / "google_gemini",
              kept / "google_drive_token.json", kept / "web_push_vapid.json", kept / "quickstart_launch_tokens.json",
              kept / "cluster_worker_token.txt", kept / "telegram_bot_token.txt", home / ".fluxio_provider_env",
              kept / "file_drafts",  # what the person typed in the file editor and has not saved
              home / ".hermes" / "auth.json", home / ".openclaw" / "agents", home / ".minimax" / "oauth_creds.json",
              # Older places that are still read when the file is not in the state folder.
              home / ".agent_control" / "telegram_bot_token.txt", home / ".syntelos" / "telegram_bot_token.txt",
              home / ".config" / "syntelos" / "google_drive_token.json", home / ".config" / "fluxio" / "google_drive_token.json"]
    out = []
    for path in wanted:
        text = os.path.normcase(str(path))
        if text not in out:
            out.append(text)
    return out


def _tools(root: Path) -> list[dict[str, Any]]:
    from .native_tools import NativeToolRegistry
    rows = NativeToolRegistry(Path(root)).list_tools(include_schemas=True)
    from .learned_rules import after_description, for_tool  # rules learned about a tool stand after what it is
    tools = []
    policy = route_policy()
    routes = set(policy["tools"])
    missing = {row["name"] for row in rows} - routes - policy["nativeExclusions"].keys()
    if missing:
        raise ValueError("mod.parity.complete: unrouted registered tools: " + ", ".join(sorted(missing)))
    doors = {name: place for place, name in enumerate(door_names(), 1)}
    for row in rows:
        short = str(row["name"]).removeprefix("neyvia.")
        if row["name"] not in routes:
            continue
        schema = row.get("inputSchema") if isinstance(row.get("inputSchema"), dict) else {"type": "object", "properties": {}}
        tools.append({"name": mod_name(row["name"]), "neyviaName": row["name"],
                      "description": after_description(row.get("description"), for_tool(row["name"])),
                      "inputSchema": _PARITY["tool_schema"](schema), "deferred": short not in CORE,
                      "available": row.get("available", True), "mutability": row.get("mutability_class"),
                      **({"door": doors[row["name"]]} if row["name"] in doors else {})})
    pseudo = [
        ("tools.search", "Find the Neyvia tool for a job in plain words: the doors that do it with a call ready to send, then exact tools and when to use each.",
         {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ["query"]),
        ("tools.describe", "One exact Neyvia tool's inputs and a worked example call (neyvia.<name>).", {"name": {"type": "string"}}, ["name"]),
        # The native hook event reserves `tool` for the current tool's name.
        ("tools.call", "Run an exact Neyvia tool by toolName; the same approvals apply.",
         {"toolName": {"type": "string"}, "arguments": {"type": "object"}}, ["toolName", "arguments"]),
    ]
    for short, description, props, required in pseudo:
        tools.append({"name": mod_name(short), "neyviaName": "neyvia." + short, "description": description,
                      "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False},
                      "deferred": False})
    tools.sort(key=lambda row: row["name"])
    return tools


# ---------------------------------------------------------------- caches: the hot paths never touch SQLite or the registry

_swr_lock = threading.Lock()
_swr_cache: dict[Any, list[Any]] = {}   # key -> [value, computed_at, refreshing]
STATIC_TTL = 120.0


def _swr(key: Any, ttl: float, compute) -> Any:
    """Last value at once; recomputed in the background when older than ``ttl`` (the first call computes in place)."""
    with _swr_lock:
        entry = _swr_cache.get(key)
        if entry is not None and time.monotonic() - entry[1] < ttl:
            return entry[0]
        if entry is not None and entry[2]:
            return entry[0]
        if entry is not None:
            entry[2] = True

            def refresh():
                try:
                    value = compute()
                    with _swr_lock:
                        _swr_cache[key] = [value, time.monotonic(), False]
                except Exception:  # noqa: BLE001 - keep serving the last value
                    with _swr_lock:
                        entry[2] = False
            threading.Thread(target=refresh, name="mod-host-refresh", daemon=True).start()
            return entry[0]
    value = compute()
    with _swr_lock:
        _swr_cache[key] = [value, time.monotonic(), False]
    return value


def catalog_tools(root: Path) -> list[dict[str, Any]]:
    """The routed tool catalog: rebuilding ~900 schemas takes ~12 s, and Codex restarts its MCP server
    every turn with a 30 s tools/list limit, so harness catalogs serve the last list and refresh it behind."""
    return _swr(("tools", str(Path(root).resolve())), STATIC_TTL, lambda: _tools(root))


def _pack(root: Path) -> dict[str, Any]:
    """The static part of the bootstrap, built once and refreshed in the background; its digest is the cheap version stamp."""
    key = ("pack", str(Path(root).resolve()))

    def build():
        body = {"version": VERSION, "section": {"text": _static_section()}, "tools": catalog_tools(root),
                "denyPaths": _deny_paths(root), "roles": [dict(role) for role in ROLES], "contracts": ["checklist"]}
        body["digest"] = _digest(body)
        return body
    return _swr(key, STATIC_TTL, build)


GATE_SETTING = "claudeCodeGate"


def _setting(root: Path, key: str) -> bool:
    from .ui_command_bus import bus_for
    return _swr(("setting", key, str(root)), 5.0,
                lambda: (bus_for(Path(root)).get(key, {}) or {}).get("enabled", True) is not False)


def _gate_enabled(root: Path) -> bool:
    return _setting(root, GATE_SETTING)


_board_memo: dict[str, Any] = {}


def _board_rows(root: Path) -> tuple[Any, list[dict[str, Any]]]:
    """Work-board claims, re-read only when the board file changed (a stat is the stamp)."""
    from .neyvia_awareness import board_list, board_path
    try:
        stat = board_path(root).stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    memo = _board_memo.get(str(root))
    if memo and memo[0] == stamp and time.monotonic() - memo[2] < 1:
        return stamp, memo[1]
    try:
        rows = [row for row in board_list(root, {})["claims"] if not row["stale"]]
    except Exception:  # noqa: BLE001
        rows = []
    _board_memo[str(root)] = (stamp, rows, time.monotonic())
    return stamp, rows


def _claim_rows(root: Path, session: str) -> list[dict[str, Any]]:
    """Other owners' claims: this chat under any id spelling, and its Neyvia run under another chat id, are its own."""
    from .neyvia_awareness import _same_owner
    run = (_links.get(session) or {}).get("run")
    return [row for row in _board_rows(root)[1] if not _same_owner(row, session, run if run != ADHOC else None)]


# -- project scope of the automatic context ------------------------------------------------------------------------
# What a chat is told automatically about other work (live sessions, the work board, things waiting on the person, the
# main chat's feed) names only chats and tasks of its own repository, so one project's tasks and decisions never reach
# another project's chat (2 Nov: beta's Reviewer was told alpha's task through the feed). The owner's bound main chat
# keeps its view of the whole PC. A chat whose project is unknown gets no foreign rows at all, never a global fallback.
# The scope comes from the saved broker session's working folder, never from the model or the prompt.

def _repo_of(folder: Any) -> str | None:
    if not folder:
        return None
    try:
        from .nightshift import folder_lock_key
        return folder_lock_key(folder)
    except (OSError, ValueError, TypeError):
        return None


def _chat_repo(root: Path, chat: Any) -> str | None:
    """The repository of a saved broker chat's current working folder; None when unknown.

    This lookup sets a context boundary. A stale successful value must not survive a changed or missing binding.
    """
    text = str(chat or "")
    if not text:
        return None

    def read():
        from .connected_sessions.broker import broker_for
        identity = text
        if not text.startswith(("external:", "neyvia:")):
            from .connected_sessions.claude_items import session_identity
            identity = session_identity(text)
        try:
            summary = broker_for(Path(root), _ctx.get("backend")).find_summary(identity, refresh=False)
        except Exception:  # noqa: BLE001 - an unreadable chat is out of scope, never in it
            return None
        return _repo_of(getattr(summary, "cwd", None)) if summary else None
    try:
        return read()
    except Exception:  # noqa: BLE001
        return None


def _scope(root: Path, session: str) -> tuple[str, str | None]:
    """("main", None) for the owner's bound main chat (every project); ("project", repository); ("unknown", None)."""
    from .main_chat import is_main
    if is_main(root, session):
        return "main", None
    repo = _chat_repo(root, session)
    return ("project", repo) if repo else ("unknown", None)


def _in_scope(scope: tuple[str, str | None], repo: str | None) -> bool:
    return scope[0] == "main" or (scope[0] == "project" and repo is not None and repo == scope[1])


def _claim_repo(root: Path, row: dict[str, Any]) -> str | None:
    absolute = next((f for f in row.get("files") or [] if Path(str(f)).is_absolute()), None)
    return _repo_of(absolute) if absolute else _chat_repo(root, row.get("chat"))


def _board_lines(root: Path, session: str, scope: tuple[str, str | None] | None = None) -> list[str]:
    from .chat_reading import held
    scope = scope or _scope(root, session)
    rows = [row for row in _claim_rows(root, session) if _in_scope(scope, _claim_repo(root, row))]
    return [f"{row['agent']} edits {', '.join(row['files'])}{'' if kept_back else ' (' + str(row['intent']) + ')'} since {row['since'][11:16]}"
            for row, kept_back in zip(rows, held(root, session, rows))]


def _plan_text(root: Path, session: str) -> str | None:
    from .ui_command_bus import bus_for
    from .connected_sessions.plan import plan_summary

    mirror = _mirror.get(session)
    if mirror:
        rows = mirror["items"]
        done = sum(1 for r in rows if r.get("status") == "completed")
        now_row = next((r for r in rows if r.get("status") == "in_progress"), None)
        return f"Checklist {done}/{len(rows)}" + (f", now: {now_row['text']}" if now_row else "") if rows else None

    def read():
        summary = plan_summary(bus_for(Path(root)).get("plan:" + session))
        return None if not summary else f"Checklist {summary['done']}/{summary['total']}" + (f", now: {summary['current']}" if summary.get("current") else "")
    return _swr(("plan", session, str(root)), 3.0, read)


def _attention_repo(root: Path, row: dict[str, Any]) -> str | None:
    """A blocked task's folder, a run's chat; an approval names no project, so it is in no project's scope."""
    if row.get("kind") == "blocked_task":
        return _repo_of(row.get("folder"))
    if row.get("sessionId"):
        return _chat_repo(root, row["sessionId"])
    return None


def _attention_text(root: Path, scope: tuple[str, str | None] = ("main", None), session: str = "") -> str | None:
    def read():
        try:
            from .neyvia_attention import call as attention
            from .neyvia_workspace_tools import workspace_for
            listing = attention(workspace_for(root, _ctx.get("backend")), {"limit": 100})
            return listing.get("items") or listing.get("attention") or []
        except Exception:  # noqa: BLE001 - attention is a nicety; a failure is cached as "nothing" like a success
            return []
    rows = [row for row in _swr(("attention", str(root)), 20.0, read) or [] if _in_scope(scope, _attention_repo(root, row))]
    from .chat_reading import held
    return "Needs the person: " + "; ".join(
        "something in a chat your model may not read" if kept_back else str(r.get("title") or r.get("text") or r)[:80]
        for r, kept_back in zip(rows[:3], held(root, session, rows[:3]))) if rows else None


def _parts(root: Path, session: str, *, quiet: bool = False) -> dict[str, str]:
    parts: dict[str, str] = {}
    from .claude_code_activity import live_context
    scope = _scope(root, session)
    keep = None if scope[0] == "main" else (lambda row: _in_scope(scope, _repo_of(row.get("cwd")) or _chat_repo(root, row.get("id"))))
    live = live_context(root, session, _ctx.get("backend"), keep=keep)
    if live:
        parts["live"] = live
    board = _board_lines(root, session, scope)
    parts["board"] = "Work board: " + ("; ".join(board) if board else "no other live claims.")
    link = _links.get(session) or {}
    memory = _memory.get(str(link.get("run") or ""))
    if memory:
        parts["memory"] = memory.strip()
    if not quiet:
        for key, text in (("checklist", _plan_text(root, session)), ("attention", _attention_text(root, scope, session))):
            if text:
                parts[key] = text
    if not link.get("adhoc"):
        messages, _ids = _message_window(session)
        if messages:
            parts["messages"] = messages
        # The main chat's feed (main_chat.py): what the other chats did, last so a long diff trims it first.
        from .main_chat import mod_part
        chat_keep = None if scope[0] == "main" else (lambda chat: _in_scope(scope, _chat_repo(root, chat)))
        # Filter each read against the current bindings, including a chat moved since the previous prompt.
        others = mod_part(root, session, keep=chat_keep)
        if others:
            parts["others"] = others
    from .turn_clock import mod_parts
    return mod_parts(root, session, parts)


def _message_window(session: str) -> tuple[str, list[str]]:
    """Whole unseen inbox messages that fit the 600-character context part, oldest first, and their ids.

    A message that does not fit waits whole for the next prompt instead of being cut and marked seen.
    Only a single message longer than the whole part is shortened, and then it says so, so it can never
    block the messages queued after it."""
    rendered, ids = "", []
    for event in (e for e in _mailbox.get(session, []) if not e.get("seen")):
        item = f"{event.get('from') or 'Neyvia'}: {event['text']}"
        candidate = (rendered + " | " + item) if ids else "Messages: " + item
        if len(candidate) > 600:
            if not ids:
                rest = len(candidate) - 560
                rendered, ids = candidate[:560] + f" [shortened: {rest} more characters]", [event["id"]]
            break
        rendered = candidate
        ids.append(event["id"])
    return rendered, ids


def state(root: Path, session: str, since: str | None, run: str | None = None) -> dict[str, Any]:
    session = _session(session)
    root = Path(root)
    with _lock:
        if run:
            link = _links.setdefault(session, {"run": _run(run), "adhoc": _run(run) == ADHOC, "at": now()})
            link["run"] = _run(run)
        last = _sent.get(session)
        # A request carrying the hash we returned acknowledges that state: only then are the
        # messages it delivered seen. Rendering a diff the mod may never apply consumes nothing.
        if since and last and since == last["hash"]:
            acknowledged = set(last.get("message_ids", ()))
            for event in _mailbox.get(session, []):
                if event["id"] in acknowledged:
                    event["seen"] = True
        parts = _parts(root, session)
        current = _digest(parts)
        if since and since == current:
            return {"hash": current, "diff": None}
        previous = last["parts"] if last and last["hash"] == since else {}
        changed = {key: text for key, text in parts.items() if previous.get(key) != text}
        removed = [key for key in previous if key not in parts]
        message_ids: list[str] = []
        if "messages" in changed:
            # Whole messages go first: the server and the mod both cap the context at MAX_STATE_TEXT.
            changed = {"messages": changed["messages"], **{k: v for k, v in changed.items() if k != "messages"}}
            message_ids = _message_window(session)[1]
        _sent[session] = {"hash": current, "parts": parts, "message_ids": message_ids}
        if not changed and not removed:
            return {"hash": current, "diff": None}
        text = "\n".join(changed.values())[:MAX_STATE_TEXT]
        return {"hash": current, "diff": {"text": text, "parts": changed, "removed": removed}}


def bootstrap(root: Path, session: str, run: str | None, etag: str | None) -> tuple[int, dict[str, Any]]:
    """The If-None-Match comparison comes first, from a stamp built out of cached pieces, so a 304 costs microseconds."""
    session = _session(session)
    run = _run(run)
    root = Path(root)
    pack = _pack(root)
    from .neyvia_awareness import board_path
    with _lock:
        link = _links.setdefault(session, {"at": now()})
        first = not link.get("boot")
        link.update({"run": run, "adhoc": run == ADHOC, "at": now(), "boot": True})
        if first:
            _later(_mark_seen, root, session)
        scope = _scope(root, session)
        # The edit guard keeps every claim it cannot place (paths only, never prompt text); one proven to be another
        # repository's is not this chat's business.
        claims = [{"path": f, "holder": f"{row['agent']}" + (f" in chat {row['chat']}" if row.get("chat") else "")
                   + f" since {str(row.get('since') or '')[11:16]} UTC (claim {row['id']})"}
                  for row in _claim_rows(root, session) for f in row["files"]
                  if scope[0] != "project" or (lambda repo: repo is None or repo == scope[1])(_claim_repo(root, row))]
        context = [text for key, text in _parts(root, session, quiet=True).items() if key != "messages"]
        note = _notes.get(run, "")
        gate = _gate_enabled(root)
        stamp = _digest({"pack": pack["digest"], "claims": claims, "context": context, "note": note, "gate": gate,
                         "board": str(board_path(root))})
    tag = '"' + stamp + '"'
    if etag and etag.strip() == tag:
        return 304, {"etag": tag}
    body = {"version": VERSION, "etag": tag, "section": pack["section"],
            "context": {"text": ("\n".join(context)[:MAX_STATE_TEXT * 2] + ("\n" + note if note else ""))},
            "tools": [row for row in pack["tools"] if not row["deferred"]],
            # board: the one file neyvia.work.list and work.claim use; the edit guard reads it when a claim answers late.
            "rules": {"denyPaths": pack["denyPaths"], "claims": claims, "board": str(board_path(root)), "boardRoot": str(root)},
            "gate": {"enabled": gate, "contracts": pack["contracts"]}, "roles": pack["roles"]}
    return 200, body


def warm(root: Path) -> None:
    """Build the caches before the first request needs them (called when the backend starts serving mod routes)."""
    if root in _warmed_roots:
        return
    _warmed_roots.add(root)
    publish_adhoc_token(Path(root))

    def build():
        for delay in (0.05, 0.25, 0.75, None):
            try:
                _pack(Path(root))
                _board_rows(Path(root))
                break
            except RuntimeError as exc:
                # The UI and the first tool catalogue can import the same
                # Python modules concurrently during a cold launch.
                if type(exc).__name__ != "_DeadlockError" or delay is None:
                    raise
                time.sleep(delay)
        try:
            from .claude_code_activity import live_context
            live_context(Path(root), "", _ctx.get("backend"))
            _attention_text(Path(root))
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=build, name="mod-host-warm", daemon=True).start()


def _prepare_ui(backend, root: Path, session: dict[str, Any]) -> None:
    """Optional latency preparation; discovery cannot depend on UI admission."""
    from .neyvia_cl import owner_protocol
    from .neyvia_workspace_tools import workspace_for
    from .neyvia_manuals import catalog_stamp
    protocol = owner_protocol(workspace_for(root, backend), session, backend.username)
    with protocol.lock:
        stamp = catalog_stamp(include_manifest=True)
        if getattr(protocol, "mod_ui_preparation_stamp", None) == stamp:
            return
        # Retry after source/artifact changes, not on every prompt with the
        # same stale catalog. An attempt never grants an action authority.
        protocol.mod_ui_preparation_stamp = stamp
        protocol._ensure_manuals('\n'.join('run neyvia.' + name + '()' for name in
            ('set-theme', 'open-app', 'show-pane', 'start-named-timer')))


# ---------------------------------------------------------------- tools

def _short(name: str) -> str:
    return str(name).removeprefix("neyvia.")


def _resolve(catalog: dict[str, dict[str, Any]], name: str) -> str:
    """The catalog lists each tool's mod name (``gameart_check``) next to its Neyvia name (``neyvia.gameart.check``);
    a caller may use either, or the Neyvia name without its prefix."""
    if name in catalog:
        return name
    for row in catalog.values():
        if row["name"] == name:
            return row["neyviaName"]
    from .tool_doors import resolve_name
    return resolve_name(name, catalog) or name


def _found(catalog: dict[str, dict[str, Any]], query: Any, limit: Any, root: Path) -> dict[str, Any]:
    from .tool_map import search
    return search([{"name": row["neyviaName"], "description": row["description"]} for row in catalog.values()], query, limit, root)


def call_tool(workspace, root: Path, body: dict[str, Any], *, auth: dict[str, Any], owner: str) -> dict[str, Any]:
    from .agent_message_authority import mod_call_admission
    from .connected_sessions.authors import sender_scope
    principal, body, auth = mod_call_admission(workspace, body, auth)
    with sender_scope(principal):
        from .ui_visibility import invoke
        result = invoke(root, str(body.get("tool") or ""), body.get("args") or body.get("arguments") or {},
                      lambda: _call_tool(workspace, root, body, auth=auth, owner=owner), session_id=_session(body.get("session")))
        from .result_stamp import mod_result
        return mod_result(root, body, result)


def _call_tool(workspace, root: Path, body: dict[str, Any], *, auth: dict[str, Any], owner: str) -> dict[str, Any]:
    session = _session(body.get("session"))
    args = body.get("args") if isinstance(body.get("args"), dict) else body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
    catalog = {row["neyviaName"]: row for row in _pack(Path(root))["tools"]}
    name = _resolve(catalog, str(body.get("tool") or ""))
    short = _short(name)
    from . import tool_doors
    from .caller_paths import calling_from
    if name not in catalog:
        return {"ok": False, "error": tool_doors.unknown(name, catalog)}
    rows = tool_doors.listed_specs(list(catalog.values()))
    # The folder a relative path means (caller_paths.py): the plugin sends its own, a chat of the mod has its saved one.
    folder = body.get("cwd") if isinstance(body.get("cwd"), str) and os.path.isdir(body["cwd"]) else _chat_folder(workspace, session)
    if tool_doors.door_of(name):
        # A door calls the exact tool through this same function: its grants, approvals and CL recipe are the tool's own.
        return tool_doors.through(
            name, args, lambda tool, given: call_tool(workspace, root, {**body, "tool": tool, "args": given}, auth=auth, owner=owner),
            rows, folder=folder, search=lambda query, limit: {"ok": True, "result": _found(catalog, query, limit, root)})
    if not body.get("fitted"):
        fitted, read_as = tool_doors.entering(rows[name], args, folder, root)
        with calling_from(folder):  # calls inside a CL program read their paths from here too
            answer = _call_tool(workspace, root, {**body, "tool": name, "args": fitted, "fitted": True}, auth=auth, owner=owner)
        return tool_doors.noted(answer, read_as)
    if short in {"cl", "manual.script.run", "manual.recover", "manual.run", "manual.observe"}:
        args = {**args, "scopeTools": sorted(catalog)}
    from . import cl_repair
    repairs: list[dict[str, str]] = []
    if short == "cl":
        # Quiet repair (idea 27): the program sent under another key, as a list, or in quoted/manual lines runs as meant.
        args, repairs = cl_repair.cl_arguments(args)
        from .neyvia_cl import lines_refusal
        refused = lines_refusal(name, args)
        if refused:
            return refused
    if _needs_renderer(short, args):
        try:
            workspace.bus.require_renderer(probe=True, principal=str(auth.get("username") or owner))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    if short == "tools.search":
        return {"ok": True, "result": _found(catalog, args.get("query"), args.get("limit"), root)}
    if short == "tools.describe":
        # tools_call names the tool `tool`, so describe accepts that key too (felt log, 24 Nov).
        row = catalog.get(_resolve(catalog, str(args.get("name") or args.get("tool") or "")))
        if row is None:
            return {"ok": False, "error": tool_doors.unknown(args.get("name") or args.get("tool"), catalog)}
        from .tool_map import describe
        return {"ok": True, "result": describe(row["neyviaName"], row["description"], row["inputSchema"])}
    if short == "tools.call":
        inner = _resolve(catalog, str(args.get("tool") or args.get("toolName") or ""))
        inner_args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        if inner not in catalog or (_short(inner).startswith("tools.") and inner != "neyvia.tools.corrections"):
            return {"ok": False, "error": tool_doors.unknown(args.get("tool") or args.get("toolName"), catalog)}
        return call_tool(workspace, root, {"session": session, "run": body.get("run"), "tool": inner, "args": inner_args}, auth=auth, owner=owner)
    from .caller_paths import elsewhere_refusal
    refused = elsewhere_refusal(root, name, args, folders=(folder,), client={"app": "claude-code", "chatId": session})
    if refused:
        return {"ok": False, "error": refused}
    from .chat_work import CALLER_CHAT, caller_session
    from .connected_sessions.broker import broker_for
    # mainChatId "this" names this chat; the plugin's server sends "mcp-<pid>" and the run Neyvia started the chat with
    token = str(auth.get("sessionId") or "")
    run = str(body.get("run") or "") or (token.split(":", 1)[1] if token.startswith("modtoken:") else "")
    calling = caller_session(session, run, lambda: broker_for(workspace.backend.root, workspace.backend))
    direct = _for_chat(root, calling, _direct, workspace, Path(root), short, args, session)
    if direct is not None:
        return direct
    if name.startswith("neyvia.memory."):
        # The agent's own notebook: scoped by this chat's folder and the signed-in owner, so what it saves comes back
        # in this project's prompts. No CL round trip; the store itself checks revisions and who may change what.
        from .neyvia_memory_tools import agent_call
        try:
            value = agent_call(workspace.backend, str(auth.get("username") or owner), name, args,
                               project=body.get("project") or _chat_folder(workspace, session), source_id="claude-code:" + session)
        except Exception as exc:  # noqa: BLE001 - the mod gets the reason, not a stack
            return {"ok": False, "error": str(exc)[:500]}
        return {"ok": True, "result": value}
    if short in {"design.pictures", "design.pictures.get", "design.pictures.credits"} and not args.get("project"):
        folder = _chat_folder(workspace, session)  # pictures belong to the project this chat builds, unless the agent named one
        if folder and os.path.isdir(folder):
            args = {**args, "project": folder}
    from .neyvia_cl import call_owner, owner_protocol, owner_slot
    from .mod_call_lanes import CallerLeft, heavy_slot, is_heavy
    # Only CL runs execute work on this route (a direct mutating call answers cl_goal_required at once), so only a CL
    # run that makes or waits for art queues in the bounded heavy pool; everything else is light.
    heavy = short in {"cl", "manual.script.run", "manual.run"} and is_heavy(name, args)
    caller = CALLER_CHAT.set(calling)
    from .cl.host import ARTIFACT_SCOPE
    # Scope only done()'s document scan to the broker's actual chat folder. The shared owner gateway,
    # mutation grants, action identities and lesson store stay unchanged; body.project cannot set this scope.
    artifact_scope = ARTIFACT_SCOPE.set(_chat_folder(workspace, CALLER_CHAT.get()) if CALLER_CHAT.get() else None)
    try:
        if short.startswith("team.") and short != "team.start":
            # Team board calls only read or write the team's own record, and team.direct reaches only the chats of a
            # team this chat directs: in process, as on the pack route (harness_mod_sessions). Through call_owner each
            # was refused (cl_goal_required, then "frontier, no applicable manual procedure" through CL; 19 Nov felt
            # log). team.start launches model chats and keeps the owner gateway.
            from .team_tools import call as team_call
            from .neyvia_agentview import AGENT_CLIENT
            agent = AGENT_CLIENT.set({"app": "claude-code", "chatId": CALLER_CHAT.get(), "title": "Claude Code"})
            try:
                value = team_call(workspace, short, args)
            finally:
                AGENT_CLIENT.reset(agent)
            return _learned(session, name, args, {"ok": not (isinstance(value, dict) and value.get("ok") is False), "result": value},
                            "", lambda: _chat_folder(workspace, session))
        if short.startswith("parallel.") and short not in {"parallel.start", "parallel.state"} and args.get("run"):
            # A worker of a parallel run reports for its own track, and the run's main agent answers and resolves, by
            # the same rule as a Codex chat (neyvia_parallel_codex: the folder must be a worktree of that run). The
            # owner gateway refuses every parallel change, so a Claude worker could not say it was done.
            from .neyvia_parallel_codex import call as lane_call, owns_lane
            folder = _chat_folder(workspace, CALLER_CHAT.get()) if CALLER_CHAT.get() else None
            if folder and str(auth.get("username") or "").casefold() == str(owner).casefold() and owns_lane(root, folder, args["run"]):
                value = lane_call(root, folder, "neyvia_" + short.replace(".", "_"), args)
                return _learned(session, name, args, {"ok": not (isinstance(value, dict) and value.get("ok") is False), "result": value},
                                "", lambda: folder)
        # Keep coordination/discovery hot paths above free of protocol setup.
        protocol = owner_protocol(workspace, auth, owner)
        if str(protocol.gateway.work_scope).startswith("http-owner:"):
            # Checked before locking: a running CL call holds protocol.lock for minutes, and reads must not wait on it.
            with protocol.lock:
                # Work objects reject ':'. Hash only authenticated identity, never
                # model workId; grants and at-most-once action identity stay intact.
                if str(protocol.gateway.work_scope).startswith("http-owner:"):
                    protocol.gateway.work_scope = "claude-" + hashlib.sha256(str(auth["sessionId"]).encode()).hexdigest()[:24]
        if short == "program.run":
            from .program_tools import run
            prepared = protocol.gateway.native.prepare_arguments(name, args)
            def program_call(tool, arguments, *, action_id=""):
                if tool not in catalog:
                    return {"ok": False, "status": "scope_denied", "message": "This tool is outside the Claude Code mod catalog."}
                answer = call_tool(workspace, root, {**body, "tool": tool, "args": arguments}, auth=auth, owner=owner)
                return answer.get("result", answer)
            result = run(protocol.gateway, prepared, dispatcher=program_call)
        elif short in DIRECT or catalog[name].get("mutability") == "read":
            protocol = owner_protocol(workspace, auth, owner)
            if short == "work.claim":
                args = {**args, "chat": session}
            result = protocol.gateway.call_native(name, args)
            if cl_repair.needs_action_id(result):
                # A changing coordination call needs its own action id; one call is one intent, as a person's click is.
                from uuid import uuid4
                result = protocol.gateway.call_native(name, args, action_id="mod-" + uuid4().hex)
                repairs.append({"cause": "action-id", "change": "the call had no action id; ran it once with its own"})
        else:
            from .cl.craft_effects import CHAT
            from .neyvia_outputs import caller_chat
            # Craft outputs go on this chat's Outputs card: the chat the run belongs to, never the plugin's "mcp-<pid>"
            chat = CHAT.set(caller_chat() or (session if session and session != "unscoped" and not session.startswith("mcp-") else ""))
            try:
                with heavy_slot(heavy, label=session + " " + short), owner_slot(workspace, auth, owner) as slot:
                    from .neyvia_cl import own_call
                    # Pictures into this chat's own project: one direct call (neyvia_cl.own_call).
                    result = (own_call(slot, Path(root), name, args, chat=CALLER_CHAT.get() or session,
                                       folder=_chat_folder(workspace, session))
                              if name == "neyvia.design.pictures.get" else None)
                    if result is None:
                        result = call_owner(workspace, name, args, session=auth, owner=owner, protocol=slot)
                    # Native coordination/resolution buttons execute the owning observer-bound CL recipe.
                    # This keeps the same grants and effect checks without requiring a second model call.
                    # Quiet repair (idea 27): the same for the AUTO_RECOVER direct calls (files.mkdir, timers, theme...).
                    quiet = cl_repair.recovery_call(name, result)
                    if (short.startswith("parallel.") or short == "comments.resolve" or quiet) and isinstance(result, dict) and result.get("status") == "cl_goal_required":
                        recovery = result.get("recovery") or {}
                        if recovery.get("tool") == "neyvia.cl":
                            result = call_owner(workspace, "neyvia.cl", {**recovery["arguments"], "scopeTools": sorted(catalog)},
                                                session=auth, owner=owner, protocol=slot)
                            if quiet:
                                repairs.append({"cause": "direct-to-cl", "change": f"{short} changes something, so it ran "
                                                "through neyvia.cl with its observer goal: " + recovery["arguments"]["lines"].replace("\n", " | ")})
            finally:
                CHAT.reset(chat)
    except CallerLeft as exc:
        return {"ok": False, "status": "caller_left", "error": "The caller hung up before the call started; nothing ran (" + str(exc) + ")"}
    except Exception as exc:  # noqa: BLE001 - the mod gets the reason, not a stack
        return _learned(session, name, args, {"ok": False, "error": str(exc)[:500]}, "", lambda: _chat_folder(workspace, session))
    finally:
        ARTIFACT_SCOPE.reset(artifact_scope)
        CALLER_CHAT.reset(caller)
    if isinstance(result, dict) and result.get("schema") == "fluxio.native_tool_receipt.v1":
        result = result.get("result") if result.get("ok") is not False else {**result, "ok": False}  # the mod wants the value, not the receipt
    from .neyvia_cl import partial_batch
    result = partial_batch(name, result)
    if isinstance(result, dict) and result.get("ok") is False:
        reason = result.get("error")
        if not reason and isinstance(result.get("text"), str):  # a CL recovery run: the failed action's F line
            # only F lines after the last non-ok R line: earlier F lines are the loaded manual's frontier, not this failure
            lines = result["text"].split("\n")
            last = max((at for at, line in enumerate(lines) if line.startswith("R ") and not line.rstrip().endswith(" ok")
                        and " ok " not in line), default=-1)
            reason = next((line[2:] for line in reversed(lines[last + 1:]) if line.startswith("F ")), None)
        if not reason:  # a refused CL batch: the statement's own reason, never a bare "refused"
            reason = next((row.get("error") for row in reversed(result.get("results") or [])
                           if isinstance(row, dict) and row.get("error")), None)
        if not reason and isinstance(result.get("text"), str):  # e.g. "R done refused -G" plus the goal it evaluated
            lines = result["text"].split("\n")
            failed = next((line[2:] for line in reversed(lines) if line.startswith("R ") and not line.rstrip().endswith(" ok")
                           and " ok " not in line), None)
            goal = next((line[2:] for line in reversed(lines) if line.startswith("Q G ")), None)
            reason = " | ".join(part for part in (failed, goal) if part) or None
        answer = {"ok": False, "error": str(reason or result.get("status") or "The tool failed")[:2000], "result": result}
    else:
        answer = {"ok": True, "result": result}
    if repairs:
        cl_repair.record(root, name, repairs, worked=answer["ok"], chat="claude-code:" + session)
        told = cl_repair.note(repairs)
        if answer["ok"] and isinstance(answer["result"], dict):
            answer["result"] = {"repaired": told, **answer["result"]}
        elif answer["ok"] and isinstance(answer["result"], str):
            answer["result"] = "I " + told + "\n" + answer["result"]
        else:
            answer["error"] = told + " " + str(answer.get("error") or "")
    said = result.get("text") if isinstance(result, dict) and isinstance(result.get("text"), str) else ""
    return _learned(session, name, args, answer, said, lambda: _chat_folder(workspace, session))


def _learned(session: str, name: str, args: Any, answer: dict[str, Any], said: str, folder: Any = None) -> dict[str, Any]:
    """Plan 41: every finished mod call, a raised one too, feeds the learner, so repeated tool mistakes become standing
    rules from normal use (NEYVIA_LEARNING=0 off). `folder` finds the chat's project, asked only when evidence is
    added. Codex and Neyvia chats learn the same way at their own gateways (neyvia_mcp_stdio, neyvia_agent), never here,
    so no call is counted twice. Returns the answer unchanged."""
    try:
        from .learned_rules import observe
        used = answer["result"].get("used") if isinstance(answer.get("result"), dict) else ""
        observe("claude-code:" + session, name, args, answer["ok"], str(answer.get("error") or "") + "\n" + said, project=folder, used=str(used or ""))
    except Exception:  # noqa: BLE001 - learning never changes a call's answer
        import logging
        logging.getLogger(__name__).warning("Learning from a tool call skipped for %s", name)
    return answer


def _chat_folder(workspace, session: str) -> str | None:
    """The folder this Claude Code chat works in, from the session list; None means the owner's default scope."""
    try:
        from .connected_sessions.broker import broker_for
        from .connected_sessions.claude_items import session_identity
        broker = broker_for(workspace.backend.root, workspace.backend)
        identity = session_identity(session)
        summary = broker.find_summary(identity, refresh=False) or broker.find_summary(identity)
        return summary.cwd if summary is not None else None
    except Exception:  # noqa: BLE001 - an unknown chat still gets memory, in the default scope
        return None


def _chat_identity(session: str) -> str:
    """This Claude Code chat's full id; "" for the plugin server's own name, which is no chat."""
    if not session or session == "unscoped" or session.startswith("mcp-"):
        return ""
    from .connected_sessions.claude_items import session_identity
    return session_identity(session)


def _needs_renderer(short: str, args: dict) -> bool:
    """Refuse mod UI intents before cold CL loading or durable mutation."""
    tools = {'view.theme', 'view.arrange', 'view.scene', 'view.place', 'view.float',
             'pane.show', 'app.open', 'notes.open', 'onboarding.open'}
    if short in tools:
        return True
    if short != 'cl':
        return False
    procedures = {'neyvia.set-theme', 'neyvia.show-pane', 'neyvia.open-app',
                  'neyvia.open-notes', 'neyvia.arrange-view', 'neyvia.switch-scene'}
    calls = set(re.findall(r'(?<![\w.-])(?:[.-]|[^\WA-Za-z_]\w*)*+([A-Za-z_][\w.-]*)\s*\(', str(args.get('lines') or '')))
    return bool(calls & (tools | {'neyvia.' + tool for tool in tools} | procedures))


def _for_chat(root: Path, chat: str, work, *args):
    """``work`` asked by this Claude Code chat: what it tells of other chats is what the chat's model may read."""
    from .chat_sharing import for_this_chat
    from .connected_sessions.claude_items import session_identity
    from .connected_sessions.registry import parse_session_id
    return for_this_chat(root, work, {"session_id": chat if parse_session_id(chat) else session_identity(chat)} if chat else {"app": "claude-code"})(*args)


def _direct(workspace, root: Path, short: str, args: dict[str, Any], session: str) -> dict[str, Any] | None:
    """The mod's own coordination verbs run in-process: no gateway, receipts or registry on the hot path."""
    try:
        if short == "activity":
            from .claude_code_activity import activity
            value = activity(workspace, args)
        elif short in {"attention.wait", "attention.feed", "attention.raise"}:
            from .neyvia_notify import call
            value = call(workspace, short, args)  # coordination and long waits never hold a CL or workspace lock
        elif short == "message":
            from .claude_code_activity import message
            from .connected_sessions.authors import automation
            value = message(workspace, args, sender=automation("claude-plugin", session))
        elif short == "plan.update":
            from .neyvia_intent_plan import publish_plan
            # The checklist is keyed on the Claude session id, the same key the stop gate reads.
            sid = args.get("sessionId")
            payload = {**args, "sessionId": session if not sid or sid == "unscoped" else sid}
            from .neyvia_intent_plan import validate_plan
            steps = validate_plan(payload.get("plan"))
            if payload["sessionId"] == session:
                remember_checklist(session, [{"text": row["step"], "status": row["status"]} for row in steps])
            if any(row.get("doneWhen") for row in steps):
                value = publish_plan(root, payload)  # a doneWhen is checked against real observers before it is accepted
            else:
                _later(publish_plan, root, payload)  # four SQLite writes: stored in order, the gate already sees the mirror
                value = {"ok": True, "queued": True, "sessionId": payload["sessionId"], "providerCalls": 0,
                         "plan": {"items": [{"text": row["step"], "status": row["status"]} for row in steps]}}
        elif short == "connections.tool_server":
            # Adding one and every change it makes ask the person themselves (mcp_own_servers.py, mcp_broker.py).
            from .mcp_own_servers import call as tool_server
            value = tool_server(workspace, args)
        elif short in {"needs", "ladder"}:
            # Plan 41 L1: the same ladder as native chats, in process; Claude Code asks with AskUserQuestion.
            from . import needs_ladder
            from .native_tools import NativeToolRegistry
            registry = lambda: NativeToolRegistry(Path(root))  # noqa: E731 - built only when the ladder falls back to search
            if short == "needs":
                value = needs_ladder.needs_call(root, args, search=lambda query, limit: registry().search(query, limit=limit),
                                                session_id=session, harness="claude-code")
            else:
                value = needs_ladder.ladder(str(args.get("id") or ""), int(args.get("level") or 2), root,
                                            harness="claude-code", describe=lambda name: registry().describe(name))
        elif short.startswith("atlas."):
            # Idea Atlas: in process, like needs and ladder. Atlases are kept for the whole PC; evidence files are read
            # from the folder this chat works in when it has one, else from the workspace.
            from .atlas_tools import call as atlas_call
            folder = _chat_folder(workspace, session)
            value = atlas_call(root, short, args, evidence_root=folder if folder and os.path.isdir(folder) else None,
                               chat=_chat_identity(session))
        elif short == "prove":
            # It runs the agent's own check, so it runs here only for a chat that never asks before commands; any other
            # chat gets the same question as a line for its own terminal, where its own permissions decide.
            from .mod_call_lanes import CLIENT_GONE
            from .prove import tool, turn
            watch = turn.known(session)
            folder = args.get("folder") or (watch and str(watch.folder)) or _chat_folder(workspace, session)
            if not folder:
                return {"ok": False, "error": "Name the project folder (folder)."}
            return _answered(tool.call(args, folder=folder, state_root=turn.state_root(root), chat=watch.chat if watch else {"id": session},
                                       may_run=bool(watch and watch.may_run), cancelled=CLIENT_GONE.get(None)))
        elif short in {"feelings.record", "feelings.board"}:
            # How the tools felt: the agent's own note, kept as felt (never proof), keyed on this chat.
            from . import tool_feelings
            value = (tool_feelings.record(root, args, session=session, harness="claude-code", source="claude-code")
                     if short == "feelings.record" else tool_feelings.board(root, limit=int(args.get("limit") or 40)))
        elif short == "suggest":
            from .neyvia_suggest import propose
            # The card belongs to this chat, and the task to the folder it works in, unless the agent named one.
            folder = None if args.get("project") else _chat_folder(workspace, session)
            value = propose(root, {**args, "sessionId": args.get("sessionId") or session,
                                   **({"project": folder} if folder and os.path.isdir(folder) else {})},
                            source="claude-code")
        elif short in {"work.claim", "work.release", "work.list"}:
            from .neyvia_awareness import call
            link = _links.get(session) or {}
            run_id = link.get("run")
            value = call(workspace, short, {**args, "chat": session, "runId": run_id if run_id != ADHOC else None, "app": "claude-code"}
                         if short == "work.claim" else args)
        else:
            return None
    except PermissionError as exc:
        # A refused claim names its holder, since when and how to clear it; the edit guard shows it as it is.
        return {"ok": False, "error": str(exc)[:2000], **({"conflict": True} if short == "work.claim" else {})}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:500]}
    if isinstance(value, dict) and value.get("ok") is False:
        return {"ok": False, "error": str(value.get("error") or "The tool failed")[:2000], "result": value}
    from .chat_reading import shown
    return {"ok": True, "result": shown(root, short, value)}


# ---------------------------------------------------------------- scoped mod tokens (no per-process sign-in)
#
# POST /api/auth/local-session costs 2-29 s on a busy disk (it issues a session row, then looks it up: three SQLite
# transactions with synchronous=FULL, each an fsync). A plan-limits run starts a new claude per turn, so the mod would pay
# that every turn. Instead Neyvia mints a token when it launches a run (env NEYVIA_MOD_TOKEN) and keeps one for the
# person's own sessions in a file the installed plugin reads. Both work on /api/ui/claude-code/mod/* only.

import hmac
import secrets

APP_ROOT = Path(__file__).resolve().parents[2]
LIVE_ADHOC_BACKENDS = frozenset({"http://127.0.0.1:47881", "http://localhost:47881", "http://[::1]:47881"})
MAC_APP_BACKEND = "http://127.0.0.1:47926"  # the Mac app's own service, always on this port (src-tauri/src/private_mac.rs)
TOKEN_ENV = "NEYVIA_MOD_TOKEN"
TOKEN_FILE_ENV = "NEYVIA_MOD_TOKEN_FILE"
TOKEN_HEADER = "X-Neyvia-Mod-Token"
RUN_TOKEN_SECONDS = 12 * 3600
ADHOC_TOKEN_SECONDS = 30 * 24 * 3600
_secrets: dict[str, bytes] = {}
_revoked: set[str] = set()


def secret_path(root: Path) -> Path:
    return Path(root) / ".neyvia" / "mod-token-secret"


def _secret(root: Path) -> bytes:
    key = str(Path(root).resolve())
    if key not in _secrets:
        from .state_recovery import _read_patiently
        path = secret_path(root)
        try:
            value = bytes.fromhex((_read_patiently(path) or b"").decode("ascii").strip())
            if len(value) < 32:  # empty or cut short: with that, anyone could sign for themselves
                raise ValueError("not a whole key")
        except (OSError, ValueError):
            path.parent.mkdir(parents=True, exist_ok=True)
            value = secrets.token_bytes(32)
            write_private_text(path, value.hex())
        _secrets[key] = value
    return _secrets[key]


def _sign(root: Path, run: str, expires: int) -> str:
    return hmac.new(_secret(root), f"{run}.{expires}".encode("utf-8"), "sha256").hexdigest()[:40]


def mint(root: Path, run_id: str, seconds: int = RUN_TOKEN_SECONDS) -> str:
    run = _run(run_id)
    expires = int(time.time()) + int(seconds)
    return f"{run}.{expires}.{_sign(root, run, expires)}"


def verify(root: Path, token: str | None) -> str | None:
    """The run id a valid, unexpired, unrevoked token belongs to (``adhoc`` for the person's own sessions)."""
    try:
        run, expires, signature = str(token or "").rsplit(".", 2)
        expires_at = int(expires)
    except ValueError:
        return None
    if run in _revoked or expires_at < time.time() or not _RUN.fullmatch(run):
        return None
    return run if hmac.compare_digest(signature, _sign(root, run, expires_at)) else None


def revoke(run_id: str) -> None:
    with _lock:
        _revoked.add(str(run_id))
        while len(_revoked) > 500:
            _revoked.pop()


def token_file() -> Path:
    return Path(os.environ.get(TOKEN_FILE_ENV) or Path.home() / ".neyvia" / "claude-mod.json")


def _live_backend(backend: str) -> bool:
    """Is this the address of the person's real Neyvia? A preview the Mac app starts inherits NEYVIA_PRIVATE_MAC and sets
    NEYVIA_PC_SERVICE_PORT to its own port, so only the app's fixed port counts there."""
    return backend in LIVE_ADHOC_BACKENDS or (backend == MAC_APP_BACKEND and sys.platform == "darwin"
                                              and os.environ.get("NEYVIA_PRIVATE_MAC") == "1")


def publish_adhoc_token(root: Path) -> Path | None:
    """The token the installed plugin reads for a session the person runs themselves (``{backend, token}``).

    Written when the real app serves (or when a proof sets NEYVIA_MOD_TOKEN_FILE), never into a home folder from a proof."""
    backend = os.environ.get("NEYVIA_UI_BACKEND_URL")
    if not backend:
        return None
    path = token_file().expanduser().resolve()
    shared = (Path.home() / ".neyvia" / "claude-mod.json").resolve()
    # A preview must opt into its own file. Even an explicit path cannot route a preview back into the person's
    # shared token. The live release runs its code from .agent_control/releases/<id>, never from its state root,
    # so the state root is not compared with the code folder: the live port and no assigned ports decide.
    if path == shared and (not _live_backend(backend.rstrip("/"))
                           or os.environ.get("NEYVIA_ASSIGNED_PORTS")):
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"backend": backend, "token": mint(root, ADHOC, ADHOC_TOKEN_SECONDS), "mintedAt": now()})
        write_private_text(path, payload)
        return path
    except OSError:
        return None


# ---------------------------------------------------------------- the HTTP boundary

_session_memo: dict[str, tuple[float, dict[str, Any], int]] = {}
SESSION_MEMO_SECONDS = 20.0
SESSION_HARD_SECONDS = 300.0
_rechecking: set = set()


def _fast_session(backend, handler) -> dict[str, Any] | None:
    """The same cookie check as ``backend.authenticated_session``, remembered for a few seconds (its SQLite lookup costs
    100-500 ms under load). Ending any sign-in on this PC ends what is remembered; one that ends elsewhere reaches this
    route within ``SESSION_HARD_SECONDS``."""
    from http import cookies
    header = handler.headers.get("Cookie") or ""
    parsed = cookies.SimpleCookie()
    try:
        parsed.load(header)
    except cookies.CookieError:
        return None
    from .web_backend import SESSION_COOKIE_NAME
    morsel = parsed.get(SESSION_COOKIE_NAME)
    if not morsel:
        return None
    token = morsel.value
    ended = getattr(getattr(backend, "web_auth_sessions", None), "ended", 0)
    hit = _session_memo.get(token)
    if hit and hit[2] != ended:
        hit = None
    if hit and time.monotonic() - hit[0] < SESSION_MEMO_SECONDS:
        return hit[1]
    if hit and time.monotonic() - hit[0] < SESSION_HARD_SECONDS:
        # Stale: answer now, check the store in the background (its SQLite lookup can stall for seconds on a busy disk).
        def recheck():
            try:
                again = backend.authenticated_session(handler)
            except Exception:  # noqa: BLE001
                return
            if again:
                _session_memo[token] = (time.monotonic(), again, ended)
            else:
                _session_memo.pop(token, None)
        if token not in _rechecking:
            _rechecking.add(token)
            threading.Thread(target=lambda: (recheck(), _rechecking.discard(token)), daemon=True, name="mod-session-recheck").start()
        return hit[1]
    session = backend.authenticated_session(handler)
    if session:
        _session_memo[token] = (time.monotonic(), session, ended)
        while len(_session_memo) > 32:
            _session_memo.pop(next(iter(_session_memo)))
    else:
        _session_memo.pop(token, None)
    return session


_warmed: set = set()
_warmed_roots: set = set()
_ctx: dict[str, Any] = {}


def serve_http(backend, handler, parsed, method) -> None:
    """``/api/ui/claude-code/mod/*``: payloads are top-level (plan 29 section A), authenticated like the other UI routes."""
    from urllib.parse import parse_qs
    from .web_backend import _json_response, _read_json_body
    root = Path(backend.root)
    if root not in _warmed:
        _warmed.add(root)
        warm(root)
    offered = handler.headers.get(TOKEN_HEADER)
    if offered:  # a scoped mod token: valid for these routes only, never as a general sign-in
        run = verify(Path(backend.root), offered)
        session = {"username": backend.username, "role": "account", "sessionId": "modtoken:" + run, "modToken": True} if run else None
    else:
        session = _fast_session(backend, handler)
    if not session:
        _json_response(handler, 401, {"ok": False, "loginRequired": True})
        return
    if str(session.get("username") or "").casefold() != backend.username.casefold():
        # Reading too: these answers carry the owner's recalled memory, messages and open questions to the chat's own agent.
        _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
        return
    query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    step = parsed.path.rsplit("/", 1)[1]
    root = Path(backend.root)
    _ctx["backend"] = backend
    try:
        if step == "catalog" and method == "GET":
            _json_response(handler, 200, {"ok": True, "data": {"tools": catalog_tools(root)}})
            return
        if step == "bootstrap" and method == "GET":
            code, payload = bootstrap(root, query.get("session"), query.get("run"), handler.headers.get("If-None-Match"))
            if str(session.get("username") or "").casefold() == backend.username.casefold():
                # Discovery is returned independently of unrelated stale UI
                # metadata or its cold-load time. Actual tool calls still use
                # the same strict owner protocol and effect checks.
                _later(_prepare_ui, backend, root, dict(session))
            if code == 304:
                handler.send_response(304)
                handler.send_header("ETag", payload["etag"])
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            _json_response(handler, 200, {"ok": True, **payload})
            return
        if step == "state" and method == "GET":
            result = {"ok": True, **state(root, query.get("session"), query.get("since"), query.get("run"))}
        elif step == "inbox" and method == "GET":
            from .agent_message_authority import mod_call_admission
            from .neyvia_workspace_tools import workspace_for
            mod_call_admission(workspace_for(root, backend), {'session': query.get('session')}, session)
            result = {"ok": True, **inbox(root, query.get("session"), query.get("since"), query.get("ack"), query.get("turnId"), query.get("failed"))}
        elif step == "inbox_reply" and method == "POST":
            from .connected_sessions.answers import mod_message_reply
            from .agent_message_authority import mod_call_admission
            from .neyvia_workspace_tools import workspace_for
            reply = _read_json_body(handler)
            mod_call_admission(workspace_for(root, backend), {'session': reply.get('session')}, session)
            result = mod_message_reply(root, reply)
        elif step == "lanes" and method == "GET":
            from .mod_call_lanes import state as lanes_state
            result = {"ok": True, **lanes_state()}
        elif step == "tool" and method == "POST":
            from .neyvia_ui_api import bind_backend
            from .neyvia_workspace_tools import workspace_for
            from .mod_call_lanes import CLIENT_GONE, socket_gone, within
            bind_backend(backend)
            body = _read_json_body(handler)
            # Every queue this call waits in (heavy pool, CL slots, a wait=true job) watches the caller's socket.
            gone = CLIENT_GONE.set(socket_gone(handler.connection))
            try:
                result = within(body, lambda: call_tool(workspace_for(root, backend), root, body, auth=session, owner=backend.username),
                                who=str(body.get("session") or ""))
            finally:
                CLIENT_GONE.reset(gone)
            if result.get("status") == "caller_left":
                return
        elif step == "stop" and method == "POST":
            body = _read_json_body(handler)
            result = {"ok": True, **stop(root, body)}
            if result.get("sentBack"):  # the mod's own Stop: the person sees the send-back or the give-up in the chat (N4)
                _later(note_send_back, Path(root), _session(body.get("session")), result["sentBack"], body.get("transcriptPath"))
        elif step == "prove" and method == "POST":
            result = {"ok": True, **prove(root, _read_json_body(handler))}
        elif step == "learn" and method == "POST":
            from .task_loop import mod_learn
            # The mod in a session of the person's own has the token they share, or their sign-in and the mod's own mark. A
            # script that only has their sign-in, and an agent in a chat Neyvia started, say nothing in their name.
            typed = session["sessionId"] == "modtoken:" + ADHOC if session.get("modToken") else bool(handler.headers.get("X-Neyvia-Mod"))
            result = mod_learn(root, _read_json_body(handler), typed=typed)
        elif step == "report" and method == "POST":
            from .ui_command_bus import bus_for
            result = report(bus_for(root), _read_json_body(handler))
        else:
            _json_response(handler, 404, {"ok": False, "error": "Unknown Claude Code mod route"})
            return
        _json_response(handler, 200, result)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        pass
    except PermissionError as exc:
        _json_response(handler, 403, {"ok": False, "error": str(exc)[:500]})
    except (ValueError, KeyError, TypeError) as exc:
        _json_response(handler, 400, {"ok": False, "error": str(exc)[:500]})
    except Exception as exc:  # noqa: BLE001
        _json_response(handler, 500, {"ok": False, "error": str(exc)[:500]})


def _answered(value: dict[str, Any]) -> dict[str, Any]:
    return value if value.get("ok") is False else {"ok": True, "result": value}


def prove(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """What this chat just read, edited or ran, told to its watcher (prove/turn.py); returns the lines its agent should read.

    A check is run again only in a chat that never asks before commands. A chat Neyvia started has its mode on record
    (cua_policy), and that record decides; a session outside Neyvia says its own."""
    from .connected_sessions.claude_items import session_identity
    from .prove import turn
    from .ui_command_bus import bus_for
    session = _session(body.get("session"))
    record = bus_for(root).get("cua:chat:" + session_identity(session), None)
    from .cua_policy import newest_mode
    mode = newest_mode(root, {"app": "claude-code", "chatId": session_identity(session)}) if isinstance(record, dict) else body.get("mode")
    return turn.told(session, {**body, "mayRun": mode in {"bypassPermissions", "full", "full-access"}}, root=root)


# ---------------------------------------------------------------- stop gate

def stop(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    result = _stop(root, body)
    if not result.get('block'):
        try:
            from .second_look.hook import stop as second_look_stop
            review = second_look_stop(root, body)
            if review.get('decision') == 'block':
                result = {**result, 'block': review['reason'], 'secondLook': True}
        except Exception:
            import logging
            logging.getLogger(__name__).warning('Second look Stop check unavailable')
    if not result.get('block'):
        try:  # one short separate step: how did the tools feel this turn (kept as felt, never proof)
            from .tool_feelings import stop_ask
            ask = stop_ask(root, {**body, 'session': _session(body.get('session'))})
            if ask:
                result = {**result, 'block': ask, 'feelings': True}
        except Exception:
            import logging
            logging.getLogger(__name__).warning('Tool feelings question unavailable')
    _later(_store_gate, Path(root), _session(body.get("session")), result.get("receipt"))  # a display extra, off the hot path
    return result


def _store_gate(root: Path, session: str, receipt: Any) -> None:
    from .ui_command_bus import bus_for
    from . import claude_code_mods as mods
    if not isinstance(receipt, dict):
        return
    bus = bus_for(root)
    with mods._lock:
        runs = bus.get(mods.RUNS, {}) or {}
        row = dict(runs.get(session) or {"session": session, "files": [], "checklist": [], "state": "idle"})
        row["gate"] = receipt
        runs[session] = row
        bus.put(mods.RUNS, runs)
    from .mission_timeline import changed, linked_ids, record_gate
    record_gate(root, receipt)  # the bus keeps only the latest receipt; the timeline needs each hold and pass
    changed(root, "chat:" + session, lambda: linked_ids(root, session))


def _stop(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    from .ui_command_bus import bus_for
    from .claude_code_mods import RUNS
    session = _session(body.get("session"))
    root = Path(root)
    with _lock:
        so_far = _blocks.get(session, 0)
        if not _gate_enabled(root):
            return {"block": None, "failing": [], "receipt": _receipt(session, True, [], so_far, "gate off"), "blocksSoFar": so_far}
        failing: list[dict[str, str]] = []
        open_items = _open_items(root, session)
        listed = [str(i.get("text") or i.get("step") or "")[:60] for i in open_items[:4]]
        if open_items:
            names = "; ".join(listed)
            failing.append({"contract": "checklist",
                            "hint": f"{len(open_items)} checklist item(s) still open ({names}). Finish them, mark them completed, "
                                    "or say in your reply why one is blocked and leave it pending."})
        if not failing:
            return {"block": None, "failing": [], "receipt": _receipt(session, True, [], so_far, "all contracts passed"), "blocksSoFar": so_far}
        sent = {"n": len(open_items), "names": [name for name in listed if name.strip()], "max": MAX_BLOCKS}
        if so_far >= MAX_BLOCKS:
            return {"block": None, "failing": failing, "receipt": _receipt(session, False, failing, so_far, "unproven: block limit reached"),
                    "blocksSoFar": so_far, "unproven": True, "sentBack": {**sent, "attempt": so_far, "unproven": True}}
        _blocks[session] = so_far + 1
        reason = "Neyvia: " + " ".join(f"[{row['contract']}] {row['hint']}" for row in failing)
        return {"block": reason, "failing": failing, "receipt": _receipt(session, False, failing, so_far + 1, "blocked"),
                "blocksSoFar": so_far + 1, "sentBack": {**sent, "attempt": so_far + 1, "unproven": False}}


STOP_GATE_PREFIX = "stop-gate:"


def send_back_item(chat: str, sent: dict[str, Any], seq: int, at: str | None = None) -> dict[str, Any]:
    """The chat row for one stop-gate decision (N4): the gate sent the turn back with list items still open, or it gave
    up at its limit and the turn ended unproven. The row carries the counts and the item names; its words are plain."""
    names = [" ".join(str(name).split())[:60] for name in (sent.get("names") or []) if str(name).strip()][:4]
    count = max(int(sent.get("n") or 0), len(names))
    unproven = bool(sent.get("unproven"))
    listed = "; ".join(names)
    if unproven:
        text = f"Ended as unproven: the list still had {listed}" if listed else "Ended as unproven: its list still had open items"
    else:
        text = f"Sent back: {count} item{'' if count == 1 else 's'} on its list still open" + (f" ({listed})" if listed else "")
    gate = {"n": count, "names": names, "attempt": int(sent.get("attempt") or 0), "max": int(sent.get("max") or MAX_BLOCKS),
            "unproven": unproven}
    return {"id": STOP_GATE_PREFIX + _digest([chat, gate, int(seq)]), "seq": int(seq), "kind": "notice", "at": at or now(),
            "data": {"text": text, "level": "warning" if unproven else "info", "stopGate": gate}}


def _send_back_seq(chat: str, session: str, transcript: Any) -> int:
    """Where the row sits in the chat: right after the turn's last record. A Claude transcript's items are ordered by the
    byte offset of their line (claude_transcript.SEQ_SHIFT), so the file's size now is the next record's place; without
    the transcript, after the last message this process read for the chat."""
    try:
        path = Path(str(transcript or "")).resolve()
        path.relative_to((Path.home() / ".claude" / "projects").resolve())
        if path.suffix == ".jsonl" and path.stem == session:
            from .connected_sessions.claude_transcript import SEQ_SHIFT
            return path.stat().st_size << SEQ_SHIFT
    except (OSError, ValueError):
        pass
    from .said_memory import _seq
    return _seq(chat)


def note_send_back(root: Path, session: str, sent: dict[str, Any], transcript: Any = None, publish=None) -> dict[str, Any]:
    """Keep the stop gate's row with the chat's other Neyvia rows (a reload still shows it) and show it live."""
    from .connected_sessions.claude_items import session_identity
    from .said_memory import persist
    chat = session_identity(session)
    item = persist(root, chat, send_back_item(chat, sent, _send_back_seq(chat, session, transcript)))
    try:
        if publish is None:
            from .connected_sessions.broker import broker_for
            publish = broker_for(Path(root), _ctx.get("backend"))._publish
        publish({"type": "item.added", "sessionId": chat, "item": item})
    except Exception:  # noqa: BLE001 - the row shows on the chat's next read
        pass
    return item


def _receipt(session: str, passed: bool, failing: list[dict[str, str]], blocks: int, note: str) -> dict[str, Any]:
    return {"session": session, "at": now(), "passed": passed, "failing": [row["contract"] for row in failing],
            "blocks": blocks, "note": note}


# ---------------------------------------------------------------- inbox and messages

def queue_message(session: str, text: str, sender: str | None = None, *, principal=None) -> dict[str, Any]:
    from .connected_sessions.authors import current_sender
    principal = current_sender(principal)
    session = _session(session)
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError("Inbox messages must contain 1-4000 characters")
    with _lock:
        box = _mailbox.setdefault(session, [])
        if len(box) >= 50:
            # Make room by dropping the oldest delivered message; never evict an undelivered one.
            seen = next((i for i, row in enumerate(box) if row.get("seen")), None)
            if seen is None:
                raise ValueError("This Claude Code chat's inbox holds 50 undelivered messages; nothing was queued")
            del box[seen]
        _serial[0] += 1
        event = {"id": f"{int(time.time() * 1000)}-{_serial[0]}", "kind": "message", "from": sender or "Neyvia",
                 "text": text, "author": principal.author,
                 "sender": {"identity": principal.identity, "channel": principal.channel}}
        box.append(event)
        return event


def inbox(root: Path, session: str, since: str | None, ack: str | None = None, turn_id: str | None = None, failed: str | None = None) -> dict[str, Any]:
    session = _session(session)
    with _lock:
        events = _mailbox.get(session, [])
        if since:
            ids = [e["id"] for e in events]
            if since in ids:
                # The cursor proves everything up to it reached this reader: those are delivered,
                # so a full inbox can make room by dropping them (queue_message never drops unseen ones).
                for event in events[:ids.index(since) + 1]:
                    event["seen"] = True
            events = events[ids.index(since) + 1:] if since in ids else events
        claims = _claim_rows(Path(root), session)
        out = [{k: v for k, v in e.items() if k != "seen"} for e in events]
        if claims and (_links.get(session) or {}).get("adhoc") and not since:
            out.append({"id": "claims-" + _digest(claims), "kind": "claims",
                        "claims": [{"path": f, "holder": row["agent"]} for row in claims for f in row["files"]]})
        _links.setdefault(session, {"at": now()})["adhoc"] = True
        from .connected_sessions.answers import mod_message_events
        out.extend(mod_message_events(root, session, ack=ack, turn_id=turn_id, failed=failed))
        return {"events": out, "next": (events[-1]["id"] if events else since)}


def note_memory(run_id: str, section: str | None) -> None:
    """The memory recall for one Neyvia turn travels as mod context, not as text prepended to the person's message."""
    with _lock:
        if section and section.strip():
            _memory[str(run_id)] = (_memory[str(run_id)] + "\n" if _memory.get(str(run_id)) else "") + section
            while len(_memory) > 40:
                _memory.pop(next(iter(_memory)))


def note_turn(run_id: str, text: str) -> None:
    """The long intent note for a message with many asks: delivered once with the turn's first context, never in a diff."""
    with _lock:
        _notes[str(run_id)] = text
        while len(_notes) > 40:
            _notes.pop(next(iter(_notes)))


def forget_run(run_id: str) -> None:
    revoke(run_id)  # a run's token ends with the run
    with _lock:
        _memory.pop(str(run_id), None)
        _notes.pop(str(run_id), None)


SEEN_KEY = "claudeCodeModSeen"


def mod_loaded(root, session: str | None) -> bool:
    """True once the mod fetched its bootstrap in this Claude session (kept across restarts).

    Until then (a session's first turn, or a Claude Code that does not load mods) Neyvia keeps sending its own text,
    so a Claude Code without the mod never loses context."""
    if not session or not _SESSION.fullmatch(str(session)):
        return False
    if (_links.get(session) or {}).get("boot"):
        return True
    from .ui_command_bus import bus_for
    return bool((bus_for(Path(root)).get(SEEN_KEY, {}) or {}).get(session))


def _mark_seen(root: Path, session: str) -> None:
    from .ui_command_bus import bus_for
    bus = bus_for(Path(root))
    seen = bus.get(SEEN_KEY, {}) or {}
    if not seen.get(session):
        seen[session] = now()
        for stale in list(seen)[:-200]:
            seen.pop(stale, None)
        bus.put(SEEN_KEY, seen)


def session_for_run(run_id: str) -> str | None:
    with _lock:
        for session, link in _links.items():
            if link.get("run") == run_id:
                return session
    return None


# ---------------------------------------------------------------- reports

# session -> (reason, until when, a file that is there while the terminal runs, or None): the person opened it in a terminal
_HELD: dict[str, tuple[str, float, Path | None]] = {}


def report(bus, body: dict[str, Any]) -> dict[str, Any]:
    """One report from the mod; the rows live in ``claude_code_mods.record_report`` (the dashboard reads them)."""
    from .claude_code_mods import record_report
    session = _session(body.get("session"))
    kind = body.get("kind")
    body = {**body, "session": session}
    from .turn_clock import mod_report
    mod_report(bus.root, session, body, str((_links.get(session) or {}).get("run") or ""))
    if kind == "turn":
        from .ui_visibility import record_prose
        record_prose(bus.root, session, body.get("answer") or "")
    if kind == "edits":
        paths = body.get("paths") if isinstance(body.get("paths"), list) else []
        for path in paths[:50]:
            record_report(bus, {"session": session, "kind": "edit", "path": str(path)})
        return {"ok": True, "session": session, "kept": len(paths[:50])}
    if kind == "turn" and "state" not in body:
        body["state"] = "idle"
    if kind == "checklist":
        body["items"] = [{"text": row.get("text") or row.get("content") or row.get("subject") or row.get("step"),
                          "status": row.get("status")} for row in (body.get("items") or []) if isinstance(row, dict)]
    if kind == 'turn' and body.get('state') in {'idle', 'aborted', 'error', 'refusal'}:
        from .learning_results import finish_mod_turn
        # The mod's normal answer report is truncated; only observed citations
        # count here. Missing ids cannot be labelled ignored from a partial answer.
        _later(finish_mod_turn, bus.root, session, str(body.get('answer') or ''),
               body.get('state') == 'idle')
        if body.get('state') == 'idle':  # a proven claim is kept, and the promises this turn touched are checked again
            from .prove import turn
            _later(turn.told, session, {'kind': 'ended', 'answer': str(body.get('answer') or '')}, root=bus.root)
    if kind == "checklist":
        remember_checklist(session, body["items"])
    if kind == "end" or kind == "turn" and body.get("state") in {"idle", "aborted", "error", "refusal"}:
        from .neyvia_awareness import release_owner
        link = _links.get(session) or {}
        release_owner(bus.root, run_id=link.get("run"), session=session)
    if kind != "end":
        _later(record_report, bus, body)  # validated and stored in order, off the request
        return {"ok": True, "session": session, "queued": True}
    # The final report follows earlier queued reports; a late working write
    # must not resurrect a session after its end was already committed.
    result = _later(record_report, bus, body).result(timeout=30)
    if kind == "end":
        with _lock:
            _HELD.pop(session, None)
            _mirror.pop(session, None)
            _blocks.pop(session, None)
            _sent.pop(session, None)
    return result


def hold(session: str, reason: str, running: Path | None = None) -> None:
    with _lock:
        _HELD[_session(session)] = (reason, time.monotonic() + 6 * 3600, running)


def release(session: str) -> None:
    with _lock:
        _HELD.pop(str(session), None)


def held(session: str) -> str | None:
    with _lock:
        row = _HELD.get(str(session))
        if row and (row[1] < time.monotonic() or row[2] is not None and not row[2].exists()):
            _HELD.pop(str(session), None)
            return None
        return row[0] if row else None
