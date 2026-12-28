"""neyvia.team.* tools: start a team of agents in roles, read the shared board, post, direct, join, finish, check.

The engine and the record are in team_room.py. This module fills roles with real chats (through helper.start, so
every member is a chat linked under the one that started the team, with its own thread, steering and Stop), pushes
board changes into members' chats (steer mid-turn when they are working, else their next turn), runs the local frame
check role, and emits ``team.changed`` on the UI bus so the Team card and the Team pane update without polling.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from . import team_room as room

TEXT = {"type": "string"}
ROLE_ROW = {"type": "object", "additionalProperties": False, "required": ["role"], "properties": {
    "role": {"type": "string", "description": "director, builder, detail, critic, or another lower-case name"},
    "model": {"type": "string", "description": "Who fills it: 'self' (this chat), 'fable', 'opus', 'sonnet', 'haiku' (Claude Code), "
                                                "'gpt-6.1-sol', 'gpt-6.2-astra' (Neyvia native on Codex), 'opencode-go:glm-5.3' "
                                                "(OpenCode Go), a full route id like 'neyvia-agent|openai-codex|gpt-6.1-sol', "
                                                "'local' (local frame check, no model) or 'open' (another chat joins later)"},
    "task": {"type": "string", "maxLength": 20000, "description": "This role's first task"},
    "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max", "ultra"]},
    "label": TEXT, "hears": {"type": "array", "items": {"type": "string"}}}}
NOTE = {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
    "to": {"type": "string", "description": "A role or 'all' (questions default to director)"},
    "kind": {"type": "string", "enum": list(room.NOTE_KINDS)}, "text": {"type": "string", "maxLength": 20000},
    "artifactId": TEXT, "frame": {"type": "integer", "minimum": 0}, "region": TEXT, "replyTo": TEXT}}
DEFINITIONS = [
    ("team.start",
     "Start a team: several agents (any mix of Claude, GPT/Codex, OpenCode, this chat, a local frame check) working "
     "live together in named roles on one shared board: goal, who does what, newest artifacts with captures, open "
     "notes, the director's notes. Members are chats linked under this one; every board change reaches the roles it "
     "concerns mid-turn without polling. A live Team card shows it in this chat; the person watches captures in the Team "
     "pane. Needs a director (model 'self' makes this chat the director).",
     {"goal": {"type": "string", "minLength": 1, "maxLength": 4000}, "title": TEXT,
      "roles": {"type": "array", "items": ROLE_ROW, "minItems": 1, "maxItems": 6}, "folder": TEXT,
      "maxMinutes": {"type": "integer", "minimum": 5, "maximum": 480}, "requestId": TEXT},
     ["goal", "roles"]),
    ("team.board",
     "Read a team's shared board for your role: goal, your task and duty, every role's model and status, the newest "
     "artifacts with capture paths, open notes for you, the director's latest notes. With sinceRev (the rev of your last "
     "read) it answers only what changed since: new notes, directions and artifacts, and each role's status, so repeat "
     "reads stay small; read once without sinceRev for the whole board. waitSeconds waits until something for your role "
     "changes, for at most 80 s (a larger value counts as 80: a tool answer must come within 90 s); call again with the "
     "returned rev to keep waiting (only for agents that cannot receive pushes). Without teamId it lists teams this chat is in.",
     {"teamId": TEXT, "role": TEXT, "sinceRev": {"type": "integer", "minimum": 0},
      "waitSeconds": {"type": "integer", "minimum": 0, "maximum": 300}}, []),
    ("team.post",
     "Post to the team board as your role, in one call: an artifact (a file or frames folder; captures are pulled "
     "automatically from images, GIFs, videos and pages, or pass captures=[image paths]), a note bound to an "
     "artifact and frame (change, keep, question, answer, idea), your status, and notes your work resolves. The "
     "roles it concerns hear it at once; keep working after posting.",
     {"teamId": TEXT, "role": TEXT,
      "artifact": {"type": "object", "additionalProperties": False, "properties": {
          "path": TEXT, "title": TEXT, "summary": {"type": "string", "maxLength": 600}, "replaces": TEXT,
          "captures": {"type": "array", "items": TEXT, "maxItems": 12}}},
      "note": NOTE,
      "status": {"type": "object", "additionalProperties": False, "properties": {
          "state": {"type": "string", "enum": list(room.STATES)}, "doing": {"type": "string", "maxLength": 200}}},
      "resolve": {"type": "array", "items": TEXT, "maxItems": 20}}, ["teamId"]),
    ("team.direct",
     "Director only: change course without stopping anyone. Set a new goal, give roles new tasks (old ones are marked "
     "superseded), add a note bound to an artifact and frame, and update the progress ledger (done, progress, next, "
     "why). now=true (default) reaches working members mid-turn; now=false waits for their next step.",
     {"teamId": TEXT, "goal": TEXT,
      "assign": {"type": "array", "maxItems": 6, "items": {"type": "object", "additionalProperties": False,
                                                           "required": ["role", "task"], "properties": {"role": TEXT, "task": TEXT}}},
      "note": NOTE,
      "ledger": {"type": "object", "additionalProperties": False, "properties": {
          "done": {"type": "boolean"}, "progress": {"type": "boolean"}, "next": TEXT, "why": TEXT}},
      "now": {"type": "boolean"}}, ["teamId"]),
    ("team.join",
     "Take an open role in a team with this chat (a Claude Code or Codex pack chat, another session or a sub-agent). "
     "From then on this chat hears what the role hears.",
     {"teamId": TEXT, "role": TEXT}, ["teamId", "role"]),
    ("team.finish",
     "Director or the chat that started the team: close it with a summary and the final artifact; members are told to "
     "finish their current step and stop.",
     {"teamId": TEXT, "summary": {"type": "string", "minLength": 1, "maxLength": 2000}, "artifactId": TEXT},
     ["teamId", "summary"]),
    ("team.check",
     "Check the team contracts offline with stand-in members (no model calls, a few seconds): roles route by "
     "subscription, notes bind to artifact and frame, pushes coalesce and steer working members, the director "
     "redirects without a stop, captures come from GIFs and frame folders, and a finished team refuses new work.",
     {}, []),
]
NAMES = {row[0] for row in DEFINITIONS}
MUTABILITY = {"team.start": "external_action", "team.post": "artifact_write", "team.direct": "external_action",
              "team.join": "artifact_write", "team.finish": "artifact_write", "team.board": "read", "team.check": "read"}
CLAUDE = {"fable", "opus", "sonnet", "haiku"}
_couriers: dict[str, room.Courier] = {}
_couriers_guard = threading.Lock()


# ------------------------------------------------------------------------------------------------ models → chats
def member_route(model: str) -> dict:
    """Map a friendly model name to how the role is filled."""
    value = str(model or "").strip()
    low = value.lower()
    if low in {"", "open"}:
        return {"kind": "open"}
    if low == "self":
        return {"kind": "self"}
    if low in {"local", "laya", "frame-check"}:
        return {"kind": "local", "label": "Local frame check (no model)"}
    if low in CLAUDE or low.startswith("claude-"):
        short = next((name for name in CLAUDE if name in low), low)
        return {"kind": "chat", "agent": "claude-code", "model": short, "label": f"Claude {short.capitalize()}"}
    if "|" in value:
        runtime, _provider, name = (value.split("|") + ["", ""])[:3]
        if runtime == "claude-code":
            return {"kind": "chat", "agent": "claude-code", "model": name, "label": f"Claude {name.capitalize()}"}
        if runtime == "codex":
            return {"kind": "chat", "agent": "codex", "model": name, "label": name.upper().replace("GPT-", "GPT-")}
        return {"kind": "chat", "agent": "neyvia", "model": value, "label": _pretty(name)}
    if low.startswith("opencode-go:"):
        name = value.split(":", 1)[1]
        return {"kind": "chat", "agent": "neyvia", "model": f"neyvia-agent|opencode-go|{name}", "label": f"{_pretty(name)} (OpenCode Go)"}
    if low.startswith("gpt-"):
        return {"kind": "chat", "agent": "neyvia", "model": f"neyvia-agent|openai-codex|{low}", "label": _pretty(low)}
    return {"kind": "chat", "agent": "neyvia", "model": value, "label": _pretty(value)}


def _pretty(name: str) -> str:
    parts = name.replace("_", "-").split("-")
    out = []
    for part in parts:
        out.append("GPT" if part.lower() == "gpt" else part.capitalize() if part.isalpha() else part)
    text = " ".join(out)
    return text.replace("GPT ", "GPT-", 1)


def member_brief(team: dict, role: str) -> str:
    row = team["roles"][role]
    others = ", ".join(f"{name} ({r.get('modelLabel') or 'open'})" for name, r in team["roles"].items() if name != role)
    return (
        f"You are the {row['label'].lower()} ({role}) in a live Neyvia team \"{team['title']}\" (teamId {team['id']}).\n"
        f"Goal: {team['goal']}\n"
        f"Your first task: {row.get('task') or 'read the board and start.'}\n"
        f"Your duty: {room.ROLE_DUTY.get(role, 'Do your part and post what you make with captures.')}\n"
        f"Team: {others}.\n"
        + (f"Work in this folder: {team['folder']}\n" if team.get("folder") else "")
        + "How the team works (call these through Neyvia's tools, e.g. tools_call(tool=\"neyvia.team.post\", arguments={...})):\n"
        f"- neyvia.team.board(teamId=\"{team['id']}\", role=\"{role}\") shows the shared board: goal, tasks, newest "
        "artifacts with capture image paths (open them to look), notes for you.\n"
        f"- neyvia.team.post(teamId, role=\"{role}\", artifact={{path, title, summary, replaces?}}) as soon as a version renders; "
        "note={to, kind: change|keep|question|answer|idea, text, artifactId, frame} for one concrete point bound to a frame; "
        "status={state, doing}; resolve=[note ids your work fixed].\n"
        + ("- neyvia.team.direct(teamId, assign=[{role, task}], note={...}, ledger={done, progress, next, why}) redirects members "
           "mid-turn without stopping them. neyvia.team.finish(teamId, summary, artifactId) when the goal is met.\n" if role == "director" else "")
        + "- Board changes for you arrive in this chat as short [Team ...] lines while you work. Fold them in and keep going; "
          "never stop or wait for a reply. Do not message other chats directly: post to the board.\n"
          "- Keep your turns moving: make, post, read notes, improve. When your part is finished post status={state: done}."
    )


# ------------------------------------------------------------------------------------------------ delivery
def courier(service) -> room.Courier:
    root = str(service.bus.root)
    with _couriers_guard:
        found = _couriers.get(root)
        if found is None:
            found = _couriers[root] = room.Courier(Path(root), lambda team, role, text: deliver(service, team, role, text))
        return found


def deliver(service, team: dict, role: str, text: str, *, broker=None, sleep=time.sleep) -> str:
    row = team["roles"].get(role) or {}
    member = row.get("member") or {}
    kind = member.get("kind")
    if kind == "local":
        return "local"
    session = member.get("sessionId") or (_refresh_session(service, team, role) if service else "")
    if not session:
        return "unfilled" if kind in {None, "open"} else "no-chat-yet"
    from .connected_sessions.authors import Sender
    if broker is None:
        from .connected_sessions.broker import broker_for
        broker = broker_for(service.bus.root, service.backend)
    sender = Sender("neyvia", "team:" + team["id"], "team", "Team")
    text = text.strip()
    for attempt in range(4):
        run = broker.latest_run(session)
        real = str((run or {}).get("sessionId") or "")
        if real and real != session and ":pending%3A" in session:
            # A member chat is linked under a pending id until its first turn lands; the run names the real chat.
            # Steering worked through the pending id, but a next turn sent to it failed ("returned run belongs to a
            # different session", 19 Nov run), so the real id is kept from here on.
            session = real
            if service is not None:
                room.bind_member(Path(service.bus.root), team["id"], role, {"sessionId": real})
        active = run and run.get("state") in {"queued", "running", "waiting_approval", "waiting_input"}
        if active and run.get("canSteer"):
            from .agents_message import NOT_TAKEN
            try:
                result = broker.steer(run["runId"], text, sender=sender)
            except Exception as exc:  # noqa: BLE001 - its turn is just ending: the push goes in as the next one
                if getattr(exc, "code", "") not in NOT_TAKEN:
                    raise
                _send_after(broker, session, run["runId"], text, sender)
                return "next-turn-queued"
            ack = (result or {}).get("lastSteer") or {}
            return "steered" if ack.get("delivery") in {"accepted", "queued", None} else "failed: " + str(ack)[:120]
        if active and attempt < 3:
            sleep(3 * (attempt + 1))  # between steps: the turn takes input again in a moment
            continue
        if active:
            # 8 Dec: a member busy in a step that takes no message lost the push ("failed: the chat stayed busy").
            # It now goes in as that chat's next turn when this one ends; the owner's Stop drops it.
            _send_after(broker, session, run["runId"], text, sender)
            return "next-turn-queued"
        # An idle member takes the push as its next turn, on the model and effort it already runs.
        broker.send(session, text, "team-" + uuid.uuid4().hex[:12], None, quiet=True, sender=sender)
        return "next-turn"
    return "failed: the chat stayed busy and could not take a message"


def _send_after(broker, session: str, run_id: str, text: str, sender) -> None:
    """Send a team push as the member's next turn once its busy turn ends (one request id, so never twice)."""
    import threading
    request = "team-" + uuid.uuid4().hex[:12]

    def wait_then_send():
        deadline = time.monotonic() + 6 * 3600
        while time.monotonic() < deadline:
            try:
                state = broker.get_run(run_id).get("state")
                if state == "cancelled":
                    return  # stopped by its owner: a queued push must not restart it
                latest = broker.latest_run(session) or {}
                if state not in {"queued", "running", "waiting_approval", "waiting_input"} and latest.get("state") not in {"queued", "running", "waiting_approval", "waiting_input"}:
                    broker.send(session, text, request, None, quiet=True, sender=sender)
                    return
            except Exception as exc:  # noqa: BLE001 - busy again: wait for that turn; anything else ends the wait
                if getattr(exc, "code", "") != "session_busy":
                    return
            time.sleep(2)
    threading.Thread(target=wait_then_send, name="team-push-" + request, daemon=True).start()


def _refresh_session(service, team: dict, role: str) -> str:
    member = (team["roles"].get(role) or {}).get("member") or {}
    helper = member.get("helperId")
    if not helper:
        return ""
    try:
        from .neyvia_helpers import load
        record = load(service.bus.root, helper)
    except Exception:  # noqa: BLE001
        return ""
    session = record.get("sessionId") or ""
    if session:
        room.bind_member(Path(service.bus.root), team["id"], role, {"sessionId": session, "runId": record.get("runId")})
    return session


def _changed(service, team: dict, what: str) -> None:
    try:
        from .ui_command_bus import bus_for
        bus_for(service.bus.root).emit("team.changed", {"teamId": team["id"], "rev": team["rev"], "what": what,
                                                        "ownerChat": team.get("ownerChat"), "state": team["state"],
                                                        "title": team["title"]})
    except Exception:  # noqa: BLE001 - the card catches up on its next read
        pass


def _caller(service) -> str:
    from .connected_sessions.broker import broker_for
    from .neyvia_helpers import parent_chat
    try:
        broker = broker_for(service.bus.root, service.backend)
        return _host_chat(service, broker, parent_chat(broker) or "")
    except Exception:  # noqa: BLE001
        return ""


def _host_chat(service, broker, raw: str) -> str:
    """A pack session running inside a Neyvia chat is that chat. A Claude Code or Codex chat started by Neyvia loads the
    installed pack, whose calls arrive as an outside session (external:neyvia:...:mod_...) with the host chat's run as its
    origin. That id has no chat until the session reports, so members could not be linked under it and pushes could not
    steer it (19 Nov proof run: "That session was not found on this PC"). When the origin's run is live and runs the same
    harness, the caller is that run's chat: steerable, and where Paul is looking. Anything else keeps the pack id."""
    if not raw.startswith("external:neyvia:") or ":mod_" not in raw:
        return raw
    from .ui_command_bus import bus_for
    from .neyvia_agentview import AGENT_CLIENT
    from .neyvia_helpers import resolve_parent
    cid = raw.rsplit(":", 1)[1]
    origin = (bus_for(Path(service.bus.root)).get("harnessModOrigins", {}) or {}).get(cid) or {}
    harness = str((AGENT_CLIENT.get() or {}).get("app") or "")
    host = resolve_parent(broker, chat=origin.get("parentChat", ""), run=origin.get("parentRun", ""))
    if not host or not harness:
        return raw
    try:
        run = broker.latest_run(host) or {}
    except Exception:  # noqa: BLE001 - an unreadable host keeps the pack id
        return raw
    if str(run.get("app") or "") == harness and run.get("state") in {"running", "starting", "queued"}:
        return host
    return raw


def _resolve_role(team: dict, caller: str, role: str | None) -> str:
    mine = room.role_of_chat(team, caller)
    if role:
        role = role.lower()
        room._role(team, role)
        if mine and mine != role and caller != team.get("ownerChat"):
            raise ValueError(f"This chat is the team's {mine}; post as {mine}")
        return role
    if mine:
        return mine
    if caller and caller == team.get("ownerChat"):
        return "director"
    raise ValueError("Say which role you post as (role=...), or join the team first")


# ------------------------------------------------------------------------------------------------ calls
def call(service, name: str, args: dict) -> dict:
    args = args or {}
    root = Path(service.bus.root)
    if name == "team.check":
        from .team_contracts import contracts
        return contracts()
    if name == "team.board":
        caller = _caller(service)
        if not args.get("teamId"):
            return {"ok": True, "teams": room.recent(root, chat=caller) or room.recent(root)}
        team = room.require(root, args["teamId"])
        role = (args.get("role") or room.role_of_chat(team, caller) or None)
        since = int(args.get("sinceRev") or 0)
        wait = min(WAIT_CAP, max(0, int(args.get("waitSeconds") or 0)))  # older schemas allowed 300; the transport answers in 90 s
        view = room.wait_for(root, team["id"], role, since, wait) if wait else room.board(team, role, since)
        return with_urls(delta(view, since) if since else view)
    if name == "team.start":
        return start(service, args)
    team = room.require(root, str(args.get("teamId") or ""))
    caller = _caller(service)
    if name == "team.join":
        role = str(args["role"]).lower()
        row = room._role(team, role)
        if (row.get("member") or {}).get("sessionId") not in {None, caller}:
            raise ValueError(f"Role {role} is taken by another chat")
        if not caller:
            raise ValueError("team.join binds the chat that calls it; call it from a chat")
        team = room.bind_member(root, team["id"], role, {"kind": "joined", "sessionId": caller, "status": "working"})
        _changed(service, team, "join")
        return {"ok": True, **with_urls(room.board(team, role))}
    if name == "team.post":
        role = _resolve_role(team, caller, args.get("role"))
        team, pushes = room.post(root, team["id"], role, artifact=args.get("artifact"), note=args.get("note"),
                                 status=args.get("status"), resolve=args.get("resolve"))
        courier(service).queue(team["id"], pushes)
        if args.get("artifact"):
            _local_checks(service, team)
        _changed(service, team, "post")
        return {"ok": True, "teamId": team["id"], "rev": team["rev"], "heardBy": sorted({p["role"] for p in pushes}),
                "artifact": with_urls({"latestArtifacts": [team["artifacts"][-1]]})["latestArtifacts"][0] if args.get("artifact") else None,
                "note": team["notes"][-1] if args.get("note") else None,
                "next": "Keep working; replies reach you as [Team ...] lines."}
    if name == "team.direct":
        role = _resolve_role(team, caller, "director" if caller == team.get("ownerChat") else None)
        if role != "director":
            raise ValueError("Only the director (or the chat that started the team) redirects")
        team, pushes = room.direct(root, team["id"], "director", goal=args.get("goal") or "", assign=args.get("assign"),
                                   note=args.get("note"), ledger=args.get("ledger"), now=args.get("now", True) is not False)
        courier(service).queue(team["id"], pushes, immediate=args.get("now", True) is not False)
        _changed(service, team, "direct")
        return {"ok": True, "teamId": team["id"], "rev": team["rev"], "reached": sorted({p["role"] for p in pushes}),
                "stopped": [], "next": "Members keep working and fold this in."}
    if name == "team.finish":
        role = _resolve_role(team, caller, "director" if caller == team.get("ownerChat") else None)
        if role != "director":
            raise ValueError("Only the director (or the chat that started the team) closes it")
        team, items = room.finish(root, team["id"], role, args["summary"], args.get("artifactId"))
        courier(service).queue(team["id"], [{"role": i["to"], "item": i} for i in items], immediate=True)
        _changed(service, team, "finish")
        return {"ok": True, "teamId": team["id"], "state": team["state"], "summary": team["summary"], "final": team.get("final"),
                "metrics": team["metrics"]}
    raise ValueError("Unknown team action")


def _helper_start(helper_start, service, args: dict) -> dict:
    try:
        return helper_start(service, args)
    except Exception as exc:  # noqa: BLE001 - a refused or broken start is that member's failure, not the whole team's
        return {"ok": False, "error": str(exc)}


def _needs_yes(service, caller: str, folder: str, rows: list[dict], goal: str) -> dict | None:
    """The card (or the person's no) before members that may change files work in another folder than this chat's. Asked
    before there is a team, so nothing is half made while it waits and the call after the yes makes one team."""
    from .connected_sessions.broker import broker_for
    from .neyvia_helpers import needs_yes, parent_level
    if not caller or not any(row["_route"]["kind"] == "chat" for row in rows):
        return None
    broker = broker_for(service.bus.root, service.backend)
    level = parent_level(broker, caller)[0]
    refusal = needs_yes(service, broker, caller, folder, level, level,
                        {"goal": goal[:400], "roles": [f"{row['role']}: {row['modelLabel']}" for row in rows]})
    return refusal and {**refusal, "started": [], "failed": [], "message": (
        "The person said no to this. No team was made and nothing started." if refusal.get("status") == "denied" else
        "No team was made and nothing started yet. The person sees a card for this folder; make the same call again after their yes.")}


def start(service, args: dict) -> dict:
    root = Path(service.bus.root)
    caller = _caller(service)
    rows = []
    for row in args.get("roles") or []:
        route = member_route(row.get("model") or "open")
        rows.append({**row, "agent": route.get("agent"), "modelLabel": route.get("label") or ("this chat" if route["kind"] == "self" else None),
                     "_route": route})
    folder = args.get("folder")
    if folder:
        folder = str(service.safe_path(folder))
        waits = _needs_yes(service, caller, folder, rows, args["goal"])
        if waits:
            return waits
    team = room.create(root, args["goal"], title=args.get("title") or "", roles=rows, owner_chat=caller, folder=folder or "")
    started, failed = [], []
    chats = []
    for row in rows:
        route, role = row["_route"], row["role"].lower()
        if route["kind"] == "self":
            if not caller:
                failed.append({"role": role, "why": "model 'self' needs a calling chat"})
                continue
            team = room.bind_member(root, team["id"], role, {"kind": "self", "sessionId": caller, "status": "working"})
        elif route["kind"] == "local":
            team = room.bind_member(root, team["id"], role, {"kind": "local", "model": "local", "status": "waiting"})
        elif route["kind"] == "chat":
            chats.append((row, route, role))

    def launch(row, route, role):
        from .neyvia_helpers import TEAM, start as helper_start
        from .chat_work import CALLER_CHAT
        TEAM.set(team["id"])
        # Members link under the resolved caller (the host chat for a pack session), never a model-supplied id.
        if caller:
            CALLER_CHAT.set(caller)  # this runs in its own copied context
        return _helper_start(helper_start, service, {"brief": member_brief(team, role), "agent": route["agent"], "model": route["model"],
                                                     **({"effort": row["effort"]} if row.get("effort") else {}),
                                                     **({"folder": folder} if folder else {}),
                                                     "title": f"{team['title']} · {row.get('label') or room.ROLE_LABEL.get(role, role)}",
                                                     "requestId": f"{team['id']}-{role}"})

    # Members start side by side: one after another, two chats took past the pack's 90 s call limit (19 Nov run), so the
    # director saw a timeout for a team that had started.
    import contextvars
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(6, len(chats)))) as pool:
        futures = [(row, route, role, pool.submit(contextvars.copy_context().run, launch, row, route, role))
                   for row, route, role in chats]
        results = [(row, route, role, future.result()) for row, route, role, future in futures]
    for row, route, role, result in results:
        if not result.get("ok"):
            why = str(result.get("error") or result.get("reason") or "could not start")[:300]
            failed.append({"role": role, "why": why})
            team = room.bind_member(root, team["id"], role, {"kind": "chat", "status": "failed", "agent": route["agent"],
                                                             "model": route["model"], "why": why})
            continue
        team = room.bind_member(root, team["id"], role, {"kind": "chat", "agent": route["agent"], "model": route["model"],
                                                         "helperId": result.get("helperId"), "sessionId": result.get("childId"),
                                                         "runId": result.get("runId"), "effort": row.get("effort"),
                                                         "status": "starting" if not result.get("childId") else "working"})
        started.append({"role": role, "chat": result.get("childId"), "helperId": result.get("helperId"), "model": route["label"]})
    if args.get("maxMinutes"):
        _deadline(service, team["id"], int(args["maxMinutes"]))
    _changed(service, team, "start")
    view = with_urls(room.board(team, "director"))
    # A failed role used to come back as ok=false with no error, which tool receipts showed as a bare 'Tool reported
    # failure' (19 Nov). The error names each role that did not start and why; the started ones keep working.
    error = None
    if failed:
        error = (f"{len(failed)} of {len(rows)} roles did not start: " + "; ".join(f"{f['role']}: {f['why']}" for f in failed)
                 + (f". {len(started)} started and keep working; fix the cause and start the missing roles with team.join or "
                    "neyvia.helper.start." if started else ". Nothing started; fix the cause and call team.start again."))
    return {"ok": not failed, "status": "started" if not failed else "partial" if started else "failed",
            **({"error": error} if error else {}), "teamId": team["id"], "started": started, "failed": failed, "board": view,
            "teamCard": {"type": "team", "teamId": team["id"]},
            "next": ("You are the director: watch the board, look at each artifact's captures, bind notes to frames and "
                     "redirect with team.direct. Board changes reach you as [Team ...] lines.")
            if room.role_of_chat(team, caller) == "director" else "The team works on its own; read it with team.board."}


def _deadline(service, team_id: str, minutes: int) -> None:
    def stop():
        team = room.load(Path(service.bus.root), team_id)
        if team and team["state"] == "active":
            team, items = room.finish(Path(service.bus.root), team_id, "director",
                                      f"Time limit of {minutes} minutes reached; the newest artifacts stand.")
            courier(service).queue(team_id, [{"role": i["to"], "item": i} for i in items], immediate=True)
            _changed(service, team, "finish")
    timer = threading.Timer(minutes * 60, stop)
    timer.daemon = True
    timer.start()


# ------------------------------------------------------------------------------------------------ local frame check
def _local_checks(service, team: dict) -> None:
    """A role filled by 'local' looks at every new artifact's frames with plain pixel checks (no model call) and
    posts change notes bound to the frame, like any critic. Runs off the writer's thread."""
    roles = [name for name, row in team["roles"].items() if (row.get("member") or {}).get("kind") == "local"]
    if not roles:
        return
    artifact = team["artifacts"][-1]

    def run():
        from .team_contracts import frame_findings
        folder = room.team_dir(Path(service.bus.root), team["id"]) / "captures"
        findings = frame_findings(folder, artifact)
        for role in roles:
            try:
                if not findings:
                    room.post(Path(service.bus.root), team["id"], role,
                              note={"to": artifact["by"], "kind": "keep", "artifactId": artifact["id"],
                                    "text": "Local frame check: no blank, frozen, clipped or seam frames found."},
                              status={"state": "waiting", "doing": f"checked {artifact['id']}"})
                    continue
                for finding in findings[:3]:
                    updated, pushes = room.post(Path(service.bus.root), team["id"], role,
                                                note={"to": artifact["by"], "kind": "change", "artifactId": artifact["id"],
                                                      "frame": finding.get("frame"), "text": "Local frame check: " + finding["text"]})
                    courier(service).queue(team["id"], pushes)
                _changed(service, room.require(Path(service.bus.root), team["id"]), "check")
            except ValueError:
                return
    threading.Thread(target=run, name="team-frame-check", daemon=True).start()


# ------------------------------------------------------------------------------------------------ urls for the UI
WAIT_CAP = 80


def delta(view: dict, since: int) -> dict:
    """What changed after rev since, for a role that already read the board: a few hundred tokens, not the ~10k-token
    whole board every wait returned (19 Nov). Roles carry no rev, so their status rows always come along (they are small)."""
    fresh = [artifact for artifact in view.get("latestArtifacts") or [] if int(artifact.get("rev") or 0) > since]
    out = {"ok": True, "teamId": view["teamId"], "rev": view["rev"], "sinceRev": since, "state": view["state"],
           "changed": view["rev"] > since, "changesSince": view["changesSince"],
           "newArtifacts": fresh,
           "roles": [{key: row.get(key) for key in ("role", "status", "doing")} for row in view.get("roles") or []],
           "you": {key: (view.get("you") or {}).get(key) for key in ("role", "status", "task")} if view.get("you") else None,
           "openNotesForYou": len(view.get("openNotes") or []),
           "fullBoard": "Call team.board without sinceRev for the whole board (goal, tasks, ledger, every artifact)."}
    if view["state"] != "active":
        out.update(summary=view.get("summary"), final=view.get("final"))
    return out


def with_urls(view: dict) -> dict:
    team_id = view.get("teamId")
    for artifact in view.get("latestArtifacts") or []:
        for capture in artifact.get("captures") or []:
            capture["url"] = f"/api/ui/team/capture?id={team_id or ''}&file={capture['file']}"
    return view


def ui_request(backend, query: dict, body: dict, method: str, owner: bool) -> dict:
    """GET /api/ui/team[?id=] for the card and pane; POST {operation: note|direct|finish, ...} from Paul."""
    from .neyvia_workspace_tools import workspace_for
    service = workspace_for(backend.root, backend)
    root = Path(service.bus.root)
    if method == "GET":
        team_id = (query.get("id") or [""])[0]
        chat = (query.get("chat") or [""])[0]
        if not team_id:
            return {"teams": room.recent(root, chat=chat) if chat else room.recent(root)}
        team = room.require(root, team_id)
        view = with_urls(room.board(team, None))
        view["artifacts"] = with_urls({"teamId": team_id, "latestArtifacts": team["artifacts"]})["latestArtifacts"]
        view["notes"] = team["notes"][-40:]
        view["deliveries"] = (team.get("deliveries") or [])[-12:]
        view["ownerChat"] = team.get("ownerChat")
        view["createdAt"], view["updatedAt"] = team.get("createdAt"), team.get("updatedAt")
        return view
    if not owner:
        raise PermissionError("The PC owner's account is required")
    team = room.require(root, str(body.get("teamId") or ""))
    operation = body.get("operation")
    if operation == "note":
        # Paul speaks to the team from the card: a direction by the owner, reaching the named role (or everyone) now.
        text = " ".join(str(body.get("text") or "").split())
        if not text:
            raise ValueError("Write a note first")
        to = str(body.get("to") or "all")
        note = {"to": to, "kind": "change", "text": "From the person: " + text, "artifactId": body.get("artifactId"), "frame": body.get("frame")}
        team, pushes = room.direct(root, team["id"], "director", note=note, now=True)
        courier(service).queue(team["id"], pushes, immediate=True)
        _changed(service, team, "owner-note")
        return {"ok": True, "rev": team["rev"], "reached": sorted({p["role"] for p in pushes})}
    if operation == "finish":
        team, items = room.finish(root, team["id"], "director", str(body.get("summary") or "Closed by the owner."))
        courier(service).queue(team["id"], [{"role": i["to"], "item": i} for i in items], immediate=True)
        _changed(service, team, "finish")
        return {"ok": True, "state": team["state"]}
    raise ValueError("operation is note or finish")


def serve_capture(root, handler, parsed) -> None:
    from urllib.parse import parse_qs
    query = parse_qs(parsed.query)
    team_id = (query.get("id") or [""])[0]
    name = (query.get("file") or [""])[0]
    path = None
    try:
        folder = room.team_dir(Path(root), team_id) / "captures"
        if name and "/" not in name and "\\" not in name:
            candidate = (folder / name).resolve()
            if candidate.parent == folder.resolve() and candidate.is_file():
                path = candidate
    except ValueError:
        path = None
    if path is None:
        handler.send_response(404)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    data = path.read_bytes()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
            ".bmp": "image/bmp"}.get(path.suffix.lower(), "application/octet-stream")
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Cache-Control", "private, max-age=31536000, immutable")
    from .web_backend import _send_cors_headers
    _send_cors_headers(handler)
    handler.send_header("Cross-Origin-Resource-Policy", "cross-origin")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
