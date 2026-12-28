"""Mission metadata and branch supervision over the existing Night Shift engine."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from contextlib import ExitStack, closing
from pathlib import Path

from .ui_command_bus import now

DEFINITIONS = [
    ("mission.from_plan", "Compile a Markdown plan with ## §0 shared rules, ## §1 track: title sections and a Track/Worktree/Backend/Vite table into Claude builds and one Codex integration verification requiring every build. Existing separate worktrees required; stored dormant.",
     {"planPath": {"type": "string"}, "folder": {"type": "string"}, "id": {"type": "string"}, "goal": {"type": "string"},
      "folders": {"type": "object", "additionalProperties": {"type": "string"}}, "builder": {"type": "object"}, "verifier": {"type": "object"},
      "holdAtPlanPercent": {"type": ["integer", "null"], "minimum": 1, "maximum": 100}, "budget": {"type": "object"},
      "acceptanceChecks": {"type": "array", "items": {"type": "string"}}}, ["planPath", "folder", "acceptanceChecks"]),
    ("mission.create", "Store a dormant mission. Tasks select routingProfile (planner/executor/verifier/classifier), or an explicit route; configured executor is the default. Routes freeze before approval. The chat shows it as a confirm card where the person can change steps, models and effort and start it with one tap; propose with this instead of starting it yourself.",
     {"id": {"type": "string"}, "goal": {"type": "string"}, "folder": {"type": "string"}, "tasks": {"type": "array", "items": {"type": "object", "properties": {
         **{key: {"type": "string"} for key in ("id", "prompt", "title", "folder", "harness", "owner", "model", "effort", "permissionMode", "transport")},
         "routingProfile": {"type": "string", "enum": ["planner", "executor", "verifier", "classifier"]},
         "needs": {"type": "array", "items": {"type": "string"}}, "requiresGpu": {"type": "boolean"}, "completionEvidence": {"type": "object"}}, "required": ["id", "prompt"]}},
      "budget": {"type": "object"}, "acceptanceChecks": {"type": "array", "items": {"type": "string"}}}, ["goal", "folder", "tasks", "acceptanceChecks"]),
    ("mission.list", "Read missions, their task trees, evidence and usage coverage.", {}, []),
    ("mission.control", "Supervise a mission branch: start requires owner approval; pause prevents new launches; stop cancels owned runs; redirect changes a dormant prompt/route.",
     {"id": {"type": "string"}, "action": {"type": "string", "enum": ["start", "pause", "stop", "redirect"]},
      "taskId": {"type": "string"}, "only": {"type": "array", "items": {"type": "string"}}, "prompt": {"type": "string"}, "model": {"type": "string"}, "effort": {"type": "string"},
      "permissionMode": {"type": "string"}, "imageApproval": {"type": "boolean", "description": "Explicitly include image generation/editing in the owner's start approval; otherwise image effects ask separately."}}, ["id", "action"]),
]


def initialize(service):
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS missions(id TEXT PRIMARY KEY, body TEXT NOT NULL, fingerprint TEXT NOT NULL, status TEXT NOT NULL, updated TEXT NOT NULL)")


def records(service):
    initialize(service)
    with service.connect() as db:
        return [{**json.loads(row["body"]), "status": row["status"], "updatedAt": row["updated"]}
                for row in db.execute("SELECT * FROM missions ORDER BY rowid")]


def usage(service, tasks):
    total, known, unknown = 0, [], []
    identities = {task["id"] for task in tasks}
    with service.connect() as db:
        attempts = []
        names = list(identities)
        for start in range(0, len(names), 500):
            subset = names[start:start + 500]
            attempts.extend(dict(row) for row in db.execute("SELECT * FROM attempts WHERE task IN (" + ",".join("?" for _ in subset) + ")", subset))
    captured = {row["run_id"] for row in attempts}
    attempts += [{"run_id": task["runId"], "task": task["id"], "usage": None} for task in tasks if task.get("runId") and task["runId"] not in captured]
    for attempt in attempts:
        reported = json.loads(attempt["usage"]) if attempt.get("usage") else {}
        if not reported:
            try:
                reported = service.broker.get_run(attempt["run_id"]).get("usage") or {}
            except Exception as exc:
                if getattr(exc, "code", None) != "run_not_found":
                    raise
        value = reported.get("totalTokens")
        if isinstance(value, int) and not isinstance(value, bool) and reported.get("reportedByTransport"):
            total += value
            known.append(attempt["run_id"])
        else:
            unknown.append(attempt["run_id"])
    return {"reportedTokens": total, "knownTasks": known, "unknownTasks": unknown, "complete": not unknown, "cashCost": None}


def admission(service, identity):
    from .nightshift_resources import wait
    mission = next((row for row in records(service) if row["id"] == identity), None)
    if not mission or mission["status"] != "running":
        return wait("mission", "Its plan is not running now. This starts by itself when the plan goes on.")
    tasks = [row for row in service.tasks() if row.get("missionId") == identity]
    budget = mission["budget"]
    if budget.get("maxTokens"):
        consumed = usage(service, tasks)
        if consumed["unknownTasks"]:
            return wait("mission", "Waits: its plan has a token limit, and a task before this one has not said how many tokens it used.")
        if consumed["reportedTokens"] >= budget["maxTokens"]:
            return wait("mission", f"Its plan has used up the {budget['maxTokens']:,} tokens you allow it.")
        # Serialize a token-budgeted mission so concurrent branches cannot each spend its full remainder.
        if any(row["status"] == "running" for row in tasks):
            return wait("mission", "Waits its turn: its plan has a token limit, so it does one task at a time.")
    return None


def remaining_limits(service, task):
    mission = next(row for row in records(service) if row["id"] == task["missionId"])
    budget = mission["budget"].get("maxTokens")
    limits = dict(task.get("limits", {}))
    if budget:
        consumed = usage(service, [row for row in service.tasks() if row.get("missionId") == mission["id"]])
        limits["maxTaskTokens"] = min(limits.get("maxTaskTokens") or budget, max(1, budget - consumed["reportedTokens"]))
    return limits


def create(service, args):
    from .nightshift_resources import positive
    initialize(service)
    identity = str(args.get("id") or uuid.uuid4().hex)
    goal, checks, rows = args.get("goal"), args.get("acceptanceChecks"), args.get("tasks")
    if not isinstance(goal, str) or not goal.strip() or not isinstance(checks, list) or not checks or not all(isinstance(item, str) and item.strip() for item in checks):
        raise ValueError("A goal and explicit acceptance checks are required")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Supply 1–100 explicit tasks")
    budget = args.get("budget") or {}
    if not isinstance(budget, dict) or set(budget) - {"maxTokens", "maxTaskSeconds", "maxTaskTokens"}:
        raise ValueError("Use token and/or per-task time limits; cash budgets need actual billing data")
    budget = {key: positive(value, key) for key, value in budget.items()}
    from .neyvia_workspace_tools import workspace_for
    folder = str(workspace_for(service.root).safe_path(args["folder"], allow_live=True))
    names = [row.get("id") for row in rows if isinstance(row, dict)]
    if len(names) != len(rows) or any(not isinstance(name, str) or not name for name in names) or len(set(names)) != len(names):
        raise ValueError("Each task needs a unique local ID")
    mapping = {name: identity + ":" + name for name in names}
    prepared = []
    for row in rows:
        if any(need not in mapping for need in row.get("needs", [])):
            raise ValueError("Mission prerequisites must reference tasks in this mission")
        limits = {key: value for key, value in budget.items() if key != "maxTokens"}
        if budget.get("maxTokens"):
            limits["maxTaskTokens"] = min(limits.get("maxTaskTokens") or budget["maxTokens"], budget["maxTokens"])
        from .neyvia_runtime import mission_route
        routed = mission_route(service.root, row, service.backend)
        prepared.append(service.prepare({**routed, "id": mapping[row["id"]], "folder": row.get("folder") or folder,
                                         "missionId": identity, "needs": [mapping[need] for need in row.get("needs", [])], "limits": limits}))
    tree = {row["id"]: row["needs"] for row in prepared}
    visited = set()
    def visit(node, stack):
        if node in stack:
            raise ValueError("Cyclic mission prerequisites")
        if node in visited:
            return
        for need in tree[node]:
            visit(need, stack | {node})
        visited.add(node)
    for node in tree:
        visit(node, set())
    body = {"id": identity, "goal": goal, "folder": folder, "budget": budget, "acceptanceChecks": checks, "taskIds": list(tree)}
    if "holdAtPlanPercent" in args:
        hold = args["holdAtPlanPercent"]
        if hold is not None and (not isinstance(hold, int) or isinstance(hold, bool) or not 1 <= hold <= 100):
            raise ValueError("holdAtPlanPercent must be 1-100 or null")
        body["holdAtPlanPercent"] = hold
    if args.get("plan"):
        body["plan"] = args["plan"]
    fingerprint = hashlib.sha256(json.dumps({"mission": body, "tasks": prepared}, sort_keys=True).encode()).hexdigest()
    with service.lock, service.connect() as db:
        old = db.execute("SELECT fingerprint FROM missions WHERE id=?", (identity,)).fetchone()
        if old:
            if old[0] != fingerprint:
                raise ValueError("Mission ID already represents different intent")
            return {"ok": True, "mission": next(row for row in records(service) if row["id"] == identity), "replayed": True}
        db.execute("INSERT INTO missions VALUES(?,?,?,?,?)", (identity, json.dumps(body), fingerprint, "draft", now()))
        for task in prepared:
            db.execute("INSERT INTO tasks(id,body,status,folder,updated) VALUES(?,?,?,?,?)", (task["id"], json.dumps(task), "waiting", task["folder"], now()))
    service.bus.emit("notify", {"message": "Mission stored: " + goal, "level": "info"})
    from .mission_timeline import changed
    changed(service.root, "mission:" + identity)
    return {"ok": True, "mission": body, "status": "draft"}


# What a run of a step writes on its task. The rest is what the person is asked about.
_RUN_STATE = {"status", "armed", "runId", "evidence", "reason", "updatedAt", "evidenceBefore", "laya", "resume",
              "capacityRetries", "earlierRuns", "again"}
PRESS_SECONDS = 20  # a window says yes and then starts at once; a Start pressed later is a new wish


def _starts(service, identity):
    """The questions about starting this plan: which steps, which chats asked, and when a yes started them."""
    return service.bus.get("mission.starts:" + identity, {}) or {}


def _keep_starts(service, identity, rows):
    service.bus.put("mission.starts:" + identity, dict(list(rows.items())[-20:]))


def _under_way(service, desk, identity, starts, steps, hears):
    """One start answers every question about it. The chats that asked are told when they call again; ``hears`` is told now."""
    waiting = [row for row in starts.values() if row["steps"] == steps and not row["started"]]
    if not waiting:
        return
    asked, hears = [desk.chat_id(name) for row in waiting for name in row["chats"]], desk.chat_id(hears)  # a chat may have got its own id since
    asked = list(dict.fromkeys(filter(None, asked))) + [name for name in asked if not name]
    if hears in asked:
        asked.remove(hears)
    for row in waiting:
        row.update(chats=[], started=time.time())
    waiting[-1]["chats"] = asked
    _keep_starts(service, identity, starts)


def _wanted(mission, task):
    """What the person is asked about in a step. A plan's own token limit is shared out again at each step, so a step's part of it is not."""
    limits = {name: value for name, value in (task.get("limits") or {}).items() if name != "maxTaskTokens" or not mission["budget"].get("maxTokens")}
    return {**{name: value for name, value in task.items() if name not in _RUN_STATE}, "limits": limits}


def _already_asked(desk, questions, mission, tasks):
    """The question that is out about exactly this start, although a step has ended since. None when anything it names has
    changed, the plan was started, paused or stopped since, or a step would run that was not waiting to run then."""
    for asked_id in questions:
        asked = desk.owner_bus().get("approval:" + asked_id) or {}
        details = asked.get("details") or {}
        then = {row["id"]: row for row in details.get("tasks") or []}
        if details.get("mission") == mission and all(
                task["id"] in then and _wanted(mission, task) == _wanted(mission, then[task["id"]])
                and (task["status"] in {"running", "done", "needs_review"}
                     or all(task[name] == then[task["id"]].get(name) for name in ("status", "armed", "runId"))) for task in tasks):
            return asked
    return None


def _started_already(identity, tasks):
    return {"ok": True, "id": identity, "action": "start", "tasks": [row["id"] for row in tasks], "alreadyStarted": True,
            "steps": [{"id": row["id"], "title": row.get("title"), "status": row["status"], "reason": row.get("reason")} for row in tasks],
            "message": "This plan has already started, so nobody was asked again. The steps say how far each one is. "
                       "One that is blocked runs again only after a new call and the person's yes to it."}


def control(service, args, *, yes=None):
    """``yes``: (the question, the chat it came from) when the person's answer itself starts the plan."""
    identity, action = args["id"], args["action"]
    with service.lock:
        mission = next((row for row in records(service) if row["id"] == identity), None)
        if not mission:
            raise ValueError("Unknown mission")
        tasks = {task["id"]: task for task in service.tasks() if task.get("missionId") == identity}
        selected = set(tasks)
        if args.get("taskId"):
            task_id = args["taskId"]
            if task_id not in tasks:
                raise ValueError("Unknown mission task")
            selected = {task_id}
            while True:
                expanded = selected | {key for key, row in tasks.items() if set(row["needs"]) & selected}
                if expanded == selected:
                    break
                selected = expanded
        if action == "start" and args.get("only") is not None:
            # Exactly these steps (the chat's confirm card): the rest stay dormant. A chosen step's prerequisites must be
            # chosen too, or already done, or it could never start.
            only = args["only"]
            if not isinstance(only, list) or not only or any(item not in tasks for item in only):
                raise ValueError("only lists task IDs of this mission")
            selected = set(only)
            missing = sorted({need for key in selected for need in tasks[key]["needs"]} - selected
                             - {key for key, row in tasks.items() if row["status"] == "done"})
            if missing:
                raise ValueError("Also choose the steps these need: " + ", ".join(tasks[key].get("title") or key for key in missing))
        if action == "redirect":
            task_id = args.get("taskId")
            if not task_id or tasks[task_id]["status"] in {"running", "done"}:
                raise ValueError("Redirect one dormant/blocked task; completed evidence is immutable")
            patch = {key: args[key] for key in ("prompt", "model", "effort", "permissionMode") if key in args}
            if not patch:
                raise ValueError("Supply a prompt or explicit route change")
            redirected = {**tasks[task_id], **patch}
            if any(key in patch for key in ("model", "effort", "permissionMode")):
                redirected.pop("routingProfile", None)
            task = service.prepare(redirected)
            with service.connect() as db:
                db.execute("UPDATE tasks SET body=?,armed=0,status='waiting',run_id=NULL,evidence=NULL,reason=NULL,updated=? WHERE id=?", (json.dumps(task), now(), task_id))
            service.emit(task_id)
        elif action == "start":
            from .neyvia_workspace_tools import workspace_for
            images = args.get("imageApproval", False)
            if not isinstance(images, bool):
                raise ValueError("imageApproval must be a boolean")
            from .browser_site_policy import current_chat
            from .nightshift import OWNER
            desk, chat, chosen = workspace_for(service.root), current_chat(), [tasks[key] for key in sorted(selected)]
            starts, steps = _starts(service, identity), [sorted(selected), images]
            if yes:
                row = starts.setdefault(yes[0], {"steps": steps, "chats": [yes[1]], "started": None})
                if row["started"]:  # a later question about the same start was answered first
                    return _started_already(identity, chosen)
            else:
                # Each chat that was told to wait and call again gets its answer once, however far the plan is by then.
                told = next((row for row in starts.values() if row["started"] and row["steps"] == steps
                             and (chat or time.time() - row["started"] < PRESS_SECONDS)
                             and any(desk.chat_id(known) == desk.chat_id(chat) for known in row["chats"])), None)
                # A step that somebody changed since waits unarmed: starting that one is a new wish. A plan whose steps are all
                # done has a verdict for its status, no longer "running".
                if told and mission["status"] not in {"draft", "paused", "stopped"} and all(row["owner"] == OWNER or row["armed"] or row["status"] != "waiting" for row in chosen):
                    told["chats"].remove(next(known for known in told["chats"] if desk.chat_id(known) == desk.chat_id(chat)))
                    _keep_starts(service, identity, starts)
                    return _started_already(identity, chosen)
            if mission["status"] == "running" and all(
                    row["owner"] == OWNER or row["status"] in {"running", "done"} or row["armed"] and row["status"] == "waiting"
                    for row in map(tasks.get, selected)) and all(
                    bool((tasks[key].get("imageApproval") or {}).get("granted")) == images for key in selected):
                # Another yes to the same question started it: from the bell, the phone, Home or the plan itself.
                _under_way(service, desk, identity, starts, steps, None if yes else chat)
                return _started_already(identity, chosen)
            key = hashlib.sha256(json.dumps([mission, [tasks[key] for key in sorted(selected)], images], sort_keys=True).encode()).hexdigest()
            # A no to one chat's question holds for that chat; it does not refuse the person's own button once the plan has gone on.
            asked = _already_asked(desk, [yes[0]] if yes else [
                name for name, row in starts.items() if row["steps"] == steps and not row["started"]
                and (chat in row["chats"] or (desk.owner_bus().get("approval:" + name) or {}).get("decision") != "decline")], mission, chosen)
            if asked:
                key = asked["key"].split(":", 1)[1]
            places = ", ".join(dict.fromkeys([mission["folder"], *(tasks[key]["folder"] for key in sorted(selected))]))
            refusal = desk.require_approval("mission:" + key, f"Approve mission prompts, routes, permissions and budget in {places}: " + mission["goal"],
                                                                  {"mission": mission, "tasks": [tasks[key] for key in sorted(selected)], "imageApproval": images, "intentSha256": key,
                                                                   "start": {name: args[name] for name in ("taskId", "only", "imageApproval") if name in args}})
            if refusal:
                if refusal.get("approvalId"):
                    row = starts.setdefault(refusal["approvalId"], {"steps": steps, "chats": [], "started": None})
                    # A new question in place of the one just answered is the same chats'.
                    askers = starts.pop(yes[0])["chats"] if yes else [chat]
                    row["chats"] += [name for name in askers if name not in row["chats"] or not name and row["chats"].count(name) < 5]  # two windows are two
                    _keep_starts(service, identity, starts)
                return refusal
            service.start(sorted(selected), validate_only=True)
            with service.connect() as db:
                db.execute("CREATE TABLE IF NOT EXISTS mission_check_results(id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, body TEXT NOT NULL)")
                db.execute("DELETE FROM mission_check_results WHERE id=?", (identity,))
                for task_id in selected:
                    body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()[0])
                    body["imageApproval"] = {"granted": images, "at": now(), "intentSha256": key, "source": "owner-approved mission start"}
                    db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), task_id))
                db.execute("UPDATE missions SET status='running',updated=? WHERE id=?", (now(), identity))
            _under_way(service, desk, identity, starts, steps, None if yes else chat)
            from .neyvia_workspace_tools import danger_mode
            danger = danger_mode(desk.owner_bus().root) and not desk.owner_bus().get("grant:mission:" + key, False)
            from .danger_access import record as danger_record  # it said yes, not the person: its full access ends with it
            service.lend(sorted(selected), {"since": danger_record(desk.owner_bus().root).get("changedAt"), "own": "read-only"} if danger else None)
            service.start(sorted(selected))
        elif action in {"pause", "stop"}:
            with service.connect() as db:
                for task_id in selected:
                    if action == "stop" or tasks[task_id]["status"] != "running":
                        db.execute("UPDATE tasks SET armed=0,updated=? WHERE id=?", (now(), task_id))
                if not args.get("taskId"):
                    db.execute("UPDATE missions SET status=?,updated=? WHERE id=?", ("paused" if action == "pause" else "stopped", now(), identity))
            if action == "stop":
                for task_id in selected:
                    service.stop(task_id)
        else:
            raise ValueError("Unknown mission action")
        if action != "start":  # what a yes started is over, or another plan now: the next start is a new wish
            _keep_starts(service, identity, {key: row for key, row in _starts(service, identity).items() if not row["started"]})
        service.bus.emit("notify", {"message": "Mission " + action + ": " + identity, "level": "info"})
        from .mission_timeline import changed
        changed(service.root, "mission:" + identity)
        return {"ok": True, "id": identity, "action": action, "tasks": list(selected)}


def start_approved(workspace, asked, answer):
    """The person's yes to a plan starts it, wherever they gave it. The start makes all its own checks again; when it cannot,
    or asks something else first, the plan stays as it was and a notice says so."""
    from .nightshift import nightshift_for
    details = asked.get("details") if isinstance(asked.get("details"), dict) else {}
    mission = details.get("mission") if isinstance(details.get("mission"), dict) else {}
    if workspace.backend is None or not mission.get("id"):
        return answer
    # A question an earlier version asked did not say how it was asked: these exact steps.
    asked_for = details.get("start") or {"only": [row["id"] for row in details.get("tasks") or []], "imageApproval": bool(details.get("imageApproval"))}
    problem = ""
    try:
        started = control(nightshift_for(workspace.bus.root, workspace.backend), {**asked_for, "id": mission["id"], "action": "start"},
                          yes=(str(answer.get("id") or ""), str(asked.get("sessionId") or "")))
        if started.get("status") == "approval_required":
            problem = "The plan has changed since you were asked. Look at the new question and answer that one."
        elif not started.get("ok"):
            problem = str(started.get("error") or "")
    except Exception as exc:  # noqa: BLE001 - the yes itself is saved, and the notice says what is missing
        problem = str(exc) or type(exc).__name__
        started = {}
    if started.get("ok"):
        return {**answer, "started": True, "missionId": mission["id"]}
    from .neyvia_notify import raise_attention, route
    raise_attention(workspace.bus.root, "mission", "mission:" + mission["id"], "failed", mission.get("goal") or "Plan",
                    "Your plan did not start: " + problem, route("mission", missionId=mission["id"]), transition="start:" + str(asked.get("key")))
    return {**answer, "started": False, "missionId": mission["id"], "error": problem}


def summary(service):
    tasks = service.tasks()
    return {"tasks": [{key: task.get(key) for key in ("id", "title", "status", "reason", "evidence", "runId", "updatedAt", "missionId")} for task in tasks],
            "counts": {state: sum(task["status"] == state for task in tasks) for state in ("waiting", "running", "done", "blocked")},
            "usage": usage(service, tasks), "scope": "Saved task evidence and reported execution usage; no model-generated quality verdict"}


def _verifier_acceptance(service, mission, tasks):
    """(state, verification) for one mission.

    A mission with a verify-all task is accepted only on that verifier's own report: its completed run's reply is parsed
    (neyvia_mission_plan.parse_verdict) into {verdict: pass|fail|unparsed, overall, tracks, source}; pass -> accepted,
    fail or unparsed -> needs_owner with the reason. A verify-all that ended without a completed run also needs the owner.
    A mission without one keeps the person's review: evidence_ready_for_review once every task is done."""
    verifier = next((task for task in tasks if task["id"] == mission["id"] + ":verify-all"), None)
    if verifier is None:
        return ("evidence_ready_for_review" if tasks and all(task["status"] == "done" for task in tasks) else "pending"), None
    run = None
    if verifier.get("runId"):
        try:
            run = service.broker.get_run(verifier["runId"])
        except Exception as exc:  # noqa: BLE001 - a run the broker no longer knows is treated as not completed
            if getattr(exc, "code", None) != "run_not_found":
                raise
    if not run or run.get("state") != "completed":
        if verifier["status"] in {"blocked", "needs_review"}:
            return "needs_owner", {"verdict": None, "overall": None, "tracks": {}, "missing": [], "lines": [],
                                   "reason": "The verify-all step stopped before reporting: " + str(verifier.get("reason") or verifier["status"]),
                                   "source": {"taskId": verifier["id"], "runId": verifier.get("runId")}}
        return "pending", None
    initialize(service)
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS mission_acceptance(id TEXT PRIMARY KEY, run_id TEXT NOT NULL, body TEXT NOT NULL)")
        cached = db.execute("SELECT run_id, body FROM mission_acceptance WHERE id=?", (mission["id"],)).fetchone()
    if cached and cached[0] == run["runId"]:
        verification = json.loads(cached[1])
    else:
        from .neyvia_mission_plan import parse_verdict
        from .nightshift_evidence import attempt_items
        _, items = attempt_items(service, verifier)
        report = "\n".join(str((item.get("data") or {}).get("text") or "") for item in items if item.get("kind") == "assistant").strip()
        tracks = [row["track"] for row in (mission.get("plan") or {}).get("allocations") or []] or \
                 [task["id"].split(":", 1)[1].removesuffix("-build") for task in tasks if task["id"] != verifier["id"]]
        verification = {**parse_verdict(report, tracks), "source": {
            "taskId": verifier["id"], "runId": run["runId"], "sessionId": run.get("sessionId"), "completedAt": run.get("updatedAt"),
            "chars": len(report), "sha256": hashlib.sha256(report.encode()).hexdigest()}}
        with service.connect() as db:
            db.execute("INSERT OR REPLACE INTO mission_acceptance VALUES(?,?,?)", (mission["id"], run["runId"], json.dumps(verification)))
    return ("accepted" if verification["verdict"] == "pass" else "needs_owner"), verification


# The gateway's own entry points. Codex declines (approval "never") or asks about (approval "on-request") every MCP
# call that is not pre-approved; the gateway itself enforces the mode, the tool allowlist and action identity.
# The doors (tool_doors.py) are entry points too: each one picks an exact tool and goes the way neyvia.native.call goes.
GATEWAY_ENTRY_POINTS = ("neyvia.look", "neyvia.find", "neyvia.change", "neyvia.run", "neyvia.check", "neyvia.make", "neyvia.remember",
                        "neyvia.agents", "neyvia.plan", "neyvia.show", "neyvia.apps",
                        "neyvia.cl", "neyvia.tools.search", "neyvia.tools.describe", "neyvia.native.call",
                        "neyvia.tools.invoke", "neyvia.access.context", "neyvia.actions.inspect", "neyvia.ask_user")


def _service_address():
    """The running service, for a tool server that Codex starts: it hands one only a few variables of its own environment.
    Without the address no tool of a chat with a credential ran at all, and those of the others took the project's folder for
    Neyvia's own."""
    address = os.environ.get("NEYVIA_UI_BACKEND_URL")
    return {"NEYVIA_UI_BACKEND_URL": address} if address else {}


def worker_config(root, run_id, folder, permission_mode, binding_file=None):
    """Per-thread configuration, only for a persisted Night Shift attempt. Never alter shared app-server config.

    ``binding_file``: as in chat_gateway_config. The saved routines, and which one this task was handed, are the service's."""
    if root is None:
        return {}
    path = Path(root) / ".agent_control" / "nightshift.sqlite3"
    if not path.is_file():
        return {}
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT id,body,folder FROM tasks WHERE run_id=? AND status='running'", (run_id,)).fetchone()
    if not row:
        return {}
    if Path(row[2]).resolve() != Path(folder).resolve():
        raise ValueError("Worker folder differs from its approved task")
    from .neyvia_workspace_tools import harness_mode
    task = json.loads(row[1])
    expected = harness_mode("codex", task["permissionMode"])
    if expected != permission_mode:
        raise ValueError("Worker permissions differ from its approved task")
    mode = {"ask": "read-only", "auto": "workspace", "full": "full-access"}[expected]
    return {"mcp_servers.neyvia": {
        "command": sys.executable,
        "args": ["-B", str(Path(__file__).with_name("neyvia_mcp_bootstrap.py")), "--root", str(Path(folder).resolve()),
                 "--permission-mode", mode, "--session-id", "nightshift:" + row[0]],
        "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                "NEYVIA_WORKER_STATE_ROOT": str(Path(root).resolve()), "NEYVIA_WORKER_TASK_ID": row[0], **_service_address(),
                **({"NEYVIA_AGENT_BINDING_FILE": str(binding_file)} if binding_file else {})},
        # A worker runs on approval "on-request" with nobody watching: an unapproved neyvia.cl call would wait all night.
        # The gateway holds the task's own grants (bind_worker_gateway), so its entry points are approved here.
        "tools": {name: {"approval_mode": "approve"} for name in GATEWAY_ENTRY_POINTS},
        "enabled": True, "startup_timeout_sec": 60, "tool_timeout_sec": 600}}


def gateway_shell(mode):
    """How a Codex app chat runs commands: the Neyvia-on-Codex rule (neyvia_agent.codex_neyvia_shell) for a chat whose
    gateway mode is ``mode``. Full access only; NEYVIA_CODEX_SHELL=0 (off), prefer (default), only.

    Off for Codex app chats unless NEYVIA_CODEX_APP_SHELL=1: measured 2 Nov on scratch, the command itself ran in 0.3 s
    but each call cost about 8 s through the chat's own tool server against 1.1 s in Codex's shell
    (plans/logs/nx42/harness3/fastpath)."""
    import os
    if os.environ.get("NEYVIA_CODEX_APP_SHELL", "0") != "1":
        return ""
    from .neyvia_agent import codex_neyvia_shell
    from .native_access import mutation_tools_for_mode
    full = mode == "full-access"
    return codex_neyvia_shell(read_only=mode == "read-only", permission_mode=mode,
                              native_mutation_tools=mutation_tools_for_mode(mode) if full else ())


def gateway_shell_of(config):
    """The command mode a built chat_gateway_config / worker_config carries ("" when none)."""
    return str(((config or {}).get("mcp_servers.neyvia") or {}).get("env", {}).get("NEYVIA_CODEX_SHELL") or "")


def chat_gateway_config(folder, permission_mode, chat_id, state_root=None, binding_file=None):
    """Per-thread Neyvia tool gateway for an ordinary Codex chat Neyvia starts or continues. The primer tells
    Codex to use neyvia.cl and the Neyvia tools; this gives it the server that answers them, scoped to the
    chat's folder and capped at the chat's own permission mode (an unknown mode gets read-only).

    ``state_root`` is the service's own state: neyvia.ask_user saves its question there, where the chat card,
    the sidebar, the bell and the phone read it. The plan board resolves its saved run/worker there, while
    file grants stay rooted in ``folder``. Without it the gateway tells the agent it cannot ask.

    ``binding_file`` is where the host writes this chat's own turn credential (connected_binding); its tools then
    run under the chat's recorded mode through the service's agent ingress instead of the owner channel."""
    if not folder or not Path(folder).is_dir():
        return {}
    # Codex's own names (ask/auto/full) and Neyvia's (read-only/workspace/full-access) both reach this point.
    mode = {"ask": "read-only", "auto": "workspace", "full": "full-access", "read-only": "read-only",
            "workspace": "workspace", "workspace-write": "workspace", "full-access": "full-access"}.get(str(permission_mode or ""), "read-only")
    tools = GATEWAY_ENTRY_POINTS
    shell = gateway_shell(mode)
    if shell:
        # The same fast command layer Neyvia-on-Codex chats get (neyvia_agent.codex_neyvia_shell): terminal.exec is listed
        # and pre-approved, the gateway still checks the Full-access grant on every call.
        tools = (*tools, "neyvia.terminal.exec")
    return {**({"features.shell_tool": False} if shell == "only" else {}), "mcp_servers.neyvia": {
        "command": sys.executable,
        "args": ["-B", str(Path(__file__).with_name("neyvia_mcp_bootstrap.py")), "--root", str(Path(folder).resolve()),
                 "--permission-mode", mode, "--session-id", str(chat_id)],
        "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                # The detached Codex host starts this server and may outlive a service started with learning off:
                # pass the one learning switch, so the chat follows the service's setting, not the host's.
                "NEYVIA_LEARNING": os.environ.get("NEYVIA_LEARNING", "1"),
                **_service_address(),
                **({"NEYVIA_CODEX_SHELL": shell} if shell else {}),
                **({"NEYVIA_AGENT_BINDING_FILE": str(binding_file)} if binding_file and state_root else {}),
                **({"NEYVIA_QUESTION_ROOT": str(Path(state_root).resolve()),
                    "NEYVIA_BOARD_STATE_ROOT": str(Path(state_root).resolve())} if state_root else {})},
        "tools": {name: {"approval_mode": "approve"} for name in tools},
        "enabled": True, "startup_timeout_sec": 60, "tool_timeout_sec": 600}}


def running_task(root, run_id):
    """The Night Shift task this run works on now, or None for every other chat. A board that cannot be read names none:
    every chat asks this, and without the task a picture is simply asked for."""
    path = Path(root) / ".agent_control" / "nightshift.sqlite3"
    if not run_id or not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path)) as db:
            row = db.execute("SELECT id FROM tasks WHERE run_id=? AND status='running'", (str(run_id),)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def bind_worker_gateway(gateway, root, task_id):
    """Preserve native grants, plus an explicit image approval bound to the saved task."""
    dispatch = gateway.call_native
    folders = {gateway.root.resolve(), Path(getattr(gateway, "project_folder", gateway.root)).resolve()}
    def call(tool_id, arguments=None, *, action_id=""):
        from .agent_call_binding import current_credential
        from .tool_doors import resolve_name
        tool_id = resolve_name(tool_id, gateway.native._specs) or tool_id  # as the gateway does: a short name is the same call
        if gateway.call_authorizer is None and current_credential() is not None:
            # This call goes on to the service, whose own gateway for this run asks and answers there (neyvia_agent_ingress).
            return dispatch(tool_id, arguments, action_id=action_id)
        if tool_id.startswith("neyvia.image.") and gateway.allow_mutations:
            gateway.authorize_call(tool_id, arguments)  # a call this run may not make asks for no picture either
            description = gateway.native.describe(tool_id)
            if description.get("mutability_class") not in {"read", "none"}:
                with sqlite3.connect(Path(root) / ".agent_control" / "nightshift.sqlite3") as db:
                    row = db.execute("SELECT body,status,folder FROM tasks WHERE id=?", (task_id,)).fetchone()
                if not row or row[1] != "running" or Path(row[2]).resolve() not in folders:
                    return {"ok": False, "status": "denied", "error": "This worker's task is no longer running in its approved folder"}
                task = json.loads(row[0])
                grant = task.get("imageApproval") or {}
                if not grant.get("granted"):
                    from .neyvia_workspace_tools import workspace_for
                    key = "worker-image:" + hashlib.sha256(json.dumps([task_id, tool_id, arguments], sort_keys=True).encode()).hexdigest()
                    refusal = workspace_for(root).require_approval(key, "Approve this worker's image operation: " + tool_id,
                        {"taskId": task_id, "folder": row[2], "tool": tool_id, "arguments": arguments})
                    if refusal:
                        return refusal
                    # Record the exact owner-approved effect without broadening future image grants.
                    from .ui_command_bus import bus_for
                    bus_for(root).put("worker-image-receipt:" + key, {"taskId": task_id, "tool": tool_id, "at": now(), "source": "owner-approved image operation"})
                # The native generator also checks its exact request. Derive that grant only after the
                # task/image owner approval above; keep the native action journal and validation intact.
                if tool_id == "neyvia.image.generate" and isinstance(arguments, dict) and isinstance(arguments.get("request"), dict):
                    from .neyvia_workspace_tools import workspace_for
                    identity = str(arguments.get("requestId") or "")
                    exact = "image-generate:" + hashlib.sha256(identity.encode()).hexdigest() + ":" + hashlib.sha256(json.dumps(arguments["request"], sort_keys=True).encode()).hexdigest()
                    workspace_for(getattr(gateway, "service_root", gateway.root)).owner_bus().put("grant:" + exact, True)
                    workspace_for(root).bus.put("worker-image-receipt:" + exact, {"taskId": task_id, "at": now(), "source": grant.get("source") or "owner-approved image operation"})
        return dispatch(tool_id, arguments, action_id=action_id)
    gateway.call_native = call


def _check_spec(protocol, check):
    """Resolve a named authored check; ambiguous names must not silently become human checks."""
    from .neyvia_manuals import records as manual_records, document, REPO
    found = []
    for record in manual_records():
        manual = record["id"]
        # Source hints choose the document, but only its strictly compiled artifact admits the check.
        source = (REPO / record["clSource"]).read_text(encoding="utf-8")
        candidates = [json.loads(line[len("-- @record "):]) for line in source.splitlines() if line.startswith("-- @record ")]
        for candidate in candidates:
            name, chapter = candidate["key"], candidate["chapter"]
            if candidate["section"] == "checks" and check in {name, manual + "." + name, manual + "." + chapter + "." + name}:
                _, data = document(record)
                found.append(data["chapters"][chapter]["checks"][name])
    if len(found) > 1:
        raise ValueError("Ambiguous manual check; qualify it with its manual and chapter")
    return found[0] if found else None


def _evaluate_check(protocol, check):
    from .cl.parser import parse_action, Reader
    from .neyvia_manuals import expect, resolve
    from .cl.goals import evaluate_goal
    from .cl.host import unwrap
    def readonly(name):
        try:
            return protocol.gateway.native.describe(protocol.resolve_name(name)).get("mutability_class") == "read"
        except (KeyError, ValueError):
            return False
    def observe(name, positional, arguments):
        if positional:
            raise ValueError("Acceptance observers require named arguments")
        exact = protocol.resolve_name(name)
        if not readonly(name):
            raise ValueError("Acceptance may call only read-only observers: " + name)
        arguments = protocol.gateway.native.prepare_arguments(exact, arguments)
        return unwrap(protocol.gateway.call_native(exact, arguments))
    # Checks are observations, never arbitrary CL actions or procedures with effects.
    if "(" not in check:
        if re.search(r"\s", check.strip()):
            return None, "For the person to review"
        spec = _check_spec(protocol, check)
        if spec is None:
            if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+", check):
                raise ValueError("Unknown manual check: " + check)
            return None, "For the person to review"
        action = parse_action(spec["tool"].removeprefix("neyvia.") + "()")
        arguments = resolve(spec["args"], {}, {}, protocol.gateway.root)
        observed = observe(action.name, [], arguments)
        return not (isinstance(observed, dict) and observed.get("ok") is False) and expect(observed, spec["expect"], {}, {}, protocol.gateway.root), _observation_words(action.name, observed)
    if not re.match(r"^(?:G\s*:|(?:neyvia\.)?[\w.-]+\s*\()", check):
        return None, "For the person to review"
    source = check.removeprefix("G:").strip()
    if " matches " in source:
        call, schema = source.split(" matches ", 1)
        action = parse_action(call)
        reader = Reader(schema)
        wanted = reader.value()
        if reader.peek():
            raise ValueError("Unexpected text after acceptance schema")
        from .cl.integration import _goal
        # The CL host uses JSON Schema for matches, just like authored manual checks.
        expression = _goal({"tool": action.name, "args": action.arguments, "expect": {"op": "schema", "path": "", "schema": wanted}})
    else:
        expression = source
    result = evaluate_goal(expression, observe, readonly)
    words = [_observation_words(row["observer"], row.get("value")) for row in result["observations"]]
    words.extend(row["error"] for row in result["observerErrors"])
    return bool(result["passed"] and result["observed"]), "; ".join(words) or "No grounded observation was returned"


def _observation_words(name, value):
    if isinstance(value, dict) and "content" in value:
        return "Read " + str(value.get("path") or name) + ": " + str(value["content"])
    return name + " returned " + json.dumps(value, ensure_ascii=False)


def acceptance(service, mission, tasks):
    """Execute once per completed attempt set; persist observations and terminal mission state."""
    with service.lock:
        if mission["status"] in {"draft", "paused", "stopped"}:
            return "pending", None
        verifier = next((task for task in tasks if task["id"] == mission["id"] + ":verify-all"), None)
        if not tasks or any(task["status"] != "done" for task in tasks if task is not verifier):
            return "pending", None
        if verifier and verifier["status"] not in {"done", "blocked", "needs_review"}:
            return "pending", None
        fingerprint = hashlib.sha256(json.dumps([mission["acceptanceChecks"],
            [{key: t.get(key) for key in ("id", "status", "runId", "updatedAt", "evidence")} for t in tasks]], sort_keys=True).encode()).hexdigest()
        with service.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS mission_check_results(id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, body TEXT NOT NULL)")
            cached = db.execute("SELECT fingerprint,body FROM mission_check_results WHERE id=?", (mission["id"],)).fetchone()
        if cached and cached[0] == fingerprint:
            saved = json.loads(cached[1])
            _acceptance_attention(service, mission, saved["state"], saved["verification"])
            return saved["state"], saved["verification"]
        from .neyvia_gateway import NeyviaToolGateway
        from .cl.protocol import Protocol
        protocol = Protocol(NeyviaToolGateway(Path(mission["folder"]), allow_mutations=False), lazy_manuals=True)
        checks = []
        for check in mission["acceptanceChecks"]:
            try:
                ok, observed = _evaluate_check(protocol, check)
            except Exception as exc:  # malformed/unavailable CL fails closed, with its actual reason
                ok, observed = False, str(exc)
            checks.append({"check": check, "ok": ok, "observed": observed, "at": now()})
        verifier_state, verification = _verifier_acceptance(service, mission, tasks) if verifier else (None, None)
        verification = {**(verification or {}), "checks": checks}
        failed = [row for row in checks if row["ok"] is False]
        human = any(row["ok"] is None for row in checks)
        if failed:
            state = "needs_owner"
            verification["reason"] = failed[0]["check"] + ": " + failed[0]["observed"]
        elif verifier and verifier_state != "accepted":
            state = verifier_state
        else:
            state = "evidence_ready_for_review" if human and not verifier else "accepted"
            verification["reason"] = "All CL checks passed" if not human else "The verifier passed; personal checks remain visible"
        if state == "pending":
            return state, verification
        with service.connect() as db:
            db.execute("INSERT OR REPLACE INTO mission_check_results VALUES(?,?,?)", (mission["id"], fingerprint, json.dumps({"state": state, "verification": verification})))
            db.execute("UPDATE missions SET status=?,updated=? WHERE id=?", (state, now(), mission["id"]))
        _acceptance_attention(service, mission, state, verification)
        return state, verification


def _acceptance_attention(service, mission, state, verification):
    if state in {"accepted", "needs_owner"}:
        from .neyvia_notify import notifier, route
        notifier(service.root).raise_event(kind="mission", ref="mission:" + mission["id"],
            state="done" if state == "accepted" else "needs_you", title=mission["goal"],
            detail=verification.get("reason") or state, href=route("mission", missionId=mission["id"]))


def call(service, name, args):
    if name == "mission.from_plan":
        from .neyvia_mission_plan import from_plan
        return from_plan(service, args)
    if name == "mission.create":
        return create(service, args)
    if name == "mission.control":
        return control(service, args)
    tasks = service.tasks()
    missions = []
    for row in records(service):
        mine = [task for task in tasks if task.get("missionId") == row["id"]]
        state, verification = acceptance(service, row, mine)
        # A verify-all run that reported is finished work even though its reply is not file/commit evidence.
        reported = (verification or {}).get("source", {}).get("taskId") if (verification or {}).get("verdict") else None
        missions.append({**row, "status": state if state not in {"pending"} else row["status"], "tasks": mine,
                         "executionStatus": "running" if any(task["status"] == "running" for task in mine) else
                                            "finished" if all(task["status"] == "done" or task["id"] == reported for task in mine) else
                                            "blocked" if any(task["status"] == "blocked" for task in mine) else "waiting",
                         "usage": usage(service, mine),
                         # acceptance: pending | evidence_ready_for_review (no verifier) | accepted | needs_owner;
                         # verification: the parsed verify-all report behind accepted/needs_owner.
                         "acceptance": state, "verification": verification, "checkResults": (verification or {}).get("checks", [])})
    # startOnly: control start takes `only` (exact steps), so the chat's confirm card may offer step choices.
    return {"ok": True, "startOnly": True, "missions": missions}


def self_check(scratch):
    """CL contract cases: real board/approval/adapter/observer transitions, a fast local worker in place of a model."""
    import os
    from unittest import mock
    from types import SimpleNamespace
    from .proofs_nightshift_loop import _service, _run_launches
    from .connected_sessions.codex import CodexAdapter
    from .connected_sessions.broker import ConnectedBroker
    from .neyvia_workspace_tools import workspace_for
    from .neyvia_notify import notifier
    from .contract_gate import wants
    from . import nightshift
    from .ui_command_bus import state_root
    base = Path(scratch).resolve() / ("missions-a-" + uuid.uuid4().hex[:8])
    base.mkdir(parents=True)
    cases = []

    def require(value, message):
        if not value:
            raise ValueError(message)

    scenarios = [
        ("pass", "missions-a.accepted", ['neyvia.workspace.read(path:"result.txt") matches {type:"object" properties:{content:{const:"ready"}} required:["content"]}'], "accepted"),
        ("fail", "missions-a.needs-owner", ['neyvia.workspace.read(path:"result.txt") matches {type:"object" properties:{content:{const:"wrong"}} required:["content"]}'], "needs_owner"),
        ("human", "missions-a.personal-review", ["The garden feels welcoming"], "evidence_ready_for_review"),
        ("mixed", "missions-a.personal-review", ['neyvia.workspace.read(path:"result.txt") matches {type:"object" properties:{content:{const:"ready"}} required:["content"]}', "The garden feels welcoming"], "evidence_ready_for_review"),
        ("effect", "missions-a.read-only-checks", ['neyvia.workspace.write(path:"escaped.txt",content:"bad") matches {type:"object"}'], "needs_owner"),
        ("named", "missions-a.accepted", ["workspace.terminal.terminal-bytes"], "accepted"),
        ("image-granted", "missions-a.image-approval", ["workspace.terminal.terminal-bytes"], "accepted"),
        ("verified", "missions-a.personal-review", ["The garden feels welcoming"], "accepted"),
        ("verified-cl-fail", "missions-a.needs-owner", ['neyvia.workspace.read(path:"result.txt") matches {type:"object" properties:{content:{const:"wrong"}} required:["content"]}'], "needs_owner"),
    ]
    with mock.patch.dict(os.environ, {"NEYVIA_COORDINATOR_AUTOSTART": "0", "FLUXIO_WATCHDOG_AUTOSTART": "0", "NEYVIA_TOOL_AUTO_UPDATE": "0"}):
        for label, contract, checks, expected in scenarios:
            selected = [contract] + (["missions-a.worker-tools", "missions-a.image-approval", "missions-a.draft-api"] if label == "pass" else [])
            if not any(wants(identity) for identity in selected):
                continue
            root = base / label
            root.mkdir()
            try:
                with mock.patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(root)}), _service(root) as (service, broker, launches, _), ExitStack() as boards:
                    boards.callback(nightshift._services.pop, str(state_root(root)), None)
                    nightshift._services[str(state_root(root))] = service  # the board an approved start finds
                    service.resources.update({"minFreeGb": 1})  # disposable, tiny file workers; never change the live board
                    captured = []
                    adapter = CodexAdapter(state_root=root, device={"deviceId": "missions-proof", "deviceName": "Scratch"})
                    adapter._conn = SimpleNamespace(ensure_started=lambda: 1, alive=False, generation=1)
                    def rpc(method, params, **kwargs):
                        captured.append({"method": method, "params": params})
                        return {"thread": {"id": "proof-thread", "cwd": str(root)}} if method == "thread/start" else {"turn": {"id": "proof-turn"}}
                    adapter._rpc = rpc
                    adapter._drive = lambda run: ("completed", None)
                    adapter._announce = lambda *args, **kwargs: None
                    adapter._after_wedge_restart = lambda run: None
                    def fast_worker(app, cwd, prompt, run_id, options, **sender):
                        require(app == "codex", "Worker provider changed")
                        broker._start("new", run_id, "fast-worker", app=app)
                        adapter.start_turn(None, prompt, ConnectedBroker._turn_options(options), cwd=cwd, run_id=run_id, emit=lambda event: None)
                        (Path(cwd) / "result.txt").write_text("ready", encoding="utf-8")
                        (Path(cwd) / "manual-terminal-proof.txt").write_text("manual terminal returned 739", encoding="utf-8")
                        broker.items["fast-worker"] = [{"kind": "assistant", "at": "2026-10-19T12:00:00Z", "data": {"text": "VERDICT\noverall: PASS\nbuild: PASS"}}]
                        return broker.finish(run_id, "completed")
                    broker.new = fast_worker
                    args = {"id": label, "goal": "Real mission transition " + label, "folder": str(root), "acceptanceChecks": checks,
                            "tasks": [{"id": "build", "prompt": "Write ready to result.txt", "harness": "codex", "permissionMode": "workspace",
                                       "completionEvidence": {"type": "file", "path": "result.txt", "contains": "ready"}}]}
                    if label.startswith("verified"):
                        args["tasks"].append({"id": "verify-all", "prompt": "Verify the whole mission", "harness": "codex", "permissionMode": "workspace", "needs": ["build"],
                                              "completionEvidence": {"type": "file", "path": "verifier.txt", "contains": "verified"}})
                        original_worker = broker.new
                        def verifying_worker(app, cwd, prompt, run_id, options, **sender):
                            run = original_worker(app, cwd, prompt, run_id, options, **sender)
                            if "Verify the whole mission" in prompt:
                                (Path(cwd) / "verifier.txt").write_text("verified", encoding="utf-8")
                            return run
                        broker.new = verifying_worker
                    created = call(service, "mission.create", args)
                    require(created["status"] == "draft" and not captured, "Creating a draft launched a worker")
                    draft = call(service, "mission.list", {})["missions"][0]
                    require(draft["status"] == "draft" and not draft["tasks"][0]["armed"], "Draft not listed dormant")
                    start_args = {"id": label, "action": "start", "imageApproval": label == "image-granted"}
                    approval = control(service, start_args)
                    require(approval.get("status") == "approval_required" and not captured, "Start skipped owner approval")
                    workspace_for(root).approve(approval["approvalId"])
                    require(control(service, start_args)["ok"], "Approved start failed")
                    _run_launches(service, launches)
                    result = call(service, "mission.list", {})["missions"][0]
                    require(result["acceptance"] == expected and result["status"] == expected, "Incorrect terminal mission state: " + json.dumps(result))
                    require(result["tasks"][0]["status"] == "done", "Fast worker did not complete through real evidence checking")
                    require(all(set(("check", "ok", "observed", "at")) <= set(row) for row in result["checkResults"]), "Per-check receipt missing")
                    call(service, "mission.list", {})
                    events = [e for e in notifier(root).feed()["events"] if e["ref"] == "mission:" + label]
                    if expected in {"accepted", "needs_owner"}:
                        state = "done" if expected == "accepted" else "needs_you"
                        require(len([e for e in events if e["state"] == state]) == 1, "Terminal attention was lost or duplicated")
                    if expected == "needs_owner":
                        require(result["checkResults"][0]["ok"] is False and result["checkResults"][0]["observed"] in result["verification"]["reason"], "Failure observation missing")
                        if label in {"fail", "verified-cl-fail"}:
                            require(result["checkResults"][0]["observed"] == "Read result.txt: ready", "Mismatch did not observe the real output")
                    if label == "effect":
                        require(not (root / "escaped.txt").exists(), "Acceptance executed a mutation")
                    if label == "pass":
                        start = next(row["params"] for row in captured if row["method"] == "thread/start")
                        spec = start["config"].get("mcp_servers.neyvia")
                        require(spec and str(root) in spec["args"] and "workspace" in spec["args"], "Codex thread missing scoped Neyvia MCP")
                        require(start["sandbox"] == "workspace-write" and start["approvalPolicy"] == "on-request", "Codex sandbox or approvals weakened")
                        # Replay gateway admission against a running task without contacting an image provider.
                        with service.connect() as db:
                            db.execute("UPDATE tasks SET status='running' WHERE id=?", (label + ":build",))
                        from .neyvia_mcp_stdio import CompactNeyviaMCPServer
                        with mock.patch.dict(os.environ, spec["env"]):
                            server = CompactNeyviaMCPServer(root, permission_mode="workspace")
                            gateway = server._gateway()
                            denied = gateway.call_native("neyvia.image.edit", {"path": "result.txt"}, action_id="proof-edit")
                            require(denied.get("status") == "approval_required", "Unapproved worker image edit ran")
                            readonly = CompactNeyviaMCPServer(root, permission_mode="read-only")._gateway()
                            blocked = readonly.call_native("workspace.write", {"path": "forbidden.txt", "content": "bad"}, action_id="proof-write")
                            require(blocked.get("ok") is False and not (root / "forbidden.txt").exists(), "Read-only worker wrote a file")
                        with service.connect() as db:
                            body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (label + ":build",)).fetchone()[0])
                        require(body["imageApproval"]["granted"] is False and body["imageApproval"]["intentSha256"], "Image approval decision was not recorded")
                        # The installed stdio entrypoint, not just a constructed config, can expose and read tools.
                        import subprocess
                        requests = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "neyvia.native.call", "arguments": {"toolId": "workspace.read", "arguments": {"path": "result.txt"}}}}]
                        env = {**os.environ, **spec["env"], "HOME": str(root), "USERPROFILE": str(root)}
                        from .subprocess_utils import hidden_windows_subprocess_kwargs
                        process = subprocess.run([spec["command"], *spec["args"]], input="\n".join(json.dumps(r) for r in requests) + "\n", capture_output=True, text=True, encoding="utf-8", errors="console",
                                                 timeout=45, env=env, **hidden_windows_subprocess_kwargs())
                        responses = [json.loads(line) for line in process.stdout.splitlines() if line.startswith("{")]
                        require(process.returncode == 0 and len(responses) == 2, "Worker MCP stdio failed: " + process.stderr[-500:])
                        names = {tool["name"] for tool in responses[0]["result"]["tools"]}
                        require({"neyvia.cl", "neyvia.tools.search", "neyvia.tools.describe", "neyvia.tools.invoke"} <= names and "ready" in json.dumps(responses[1]), "Worker MCP cannot discover/read real tools")
                        (root / "mcp-stdio.json").write_text(json.dumps(responses, indent=2), encoding="utf-8")
                    if label == "image-granted":
                        body = result["tasks"][0]
                        require(body["imageApproval"]["granted"] is True and body["imageApproval"]["intentSha256"], "Explicit image grant not recorded")
                    observed = {"mission": result, "rpc": captured, "attention": events}
                    (root / "receipt.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
                    cases.append({"id": "missions-a." + label, "contracts": selected, "ok": True, "observed": {"state": expected, "receipt": str(root / "receipt.json")}})
            except Exception as exc:
                cases.append({"id": "missions-a." + label, "contracts": selected, "ok": False, "error": str(exc)})
    return {"ok": bool(cases) and all(row["ok"] for row in cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}
