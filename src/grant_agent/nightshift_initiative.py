"""Initiative: Night Shift notices failed, stuck or long-waiting work and proposes the next step. It never runs it.

``scan`` looks at the board (on a timer of the board's own Resources, and when a run ends) and proposes at most one
next step per problem:
- a task that failed (blocked with an error, not stopped by the owner or a resource limit, or its own completion check
  rejected the result): retry it once with the failure in the brief, on the same harness, folder and completion check. A retry that fails again is never retried
  automatically: the proposal becomes "needs you" with both failures, so there is no retry loop;
- a task running with no new output for STUCK_SECONDS: stop it and retry it the same way;
- a task waiting longer than WAIT_SECONDS behind a limit Night Shift itself sets and the PC has room for (its
  concurrency limit with memory to spare, or a paused board): the policy change that would let it run.
Retries are ordinary suggestion cards (source "initiative", never auto-eligible), so they show where suggestions
already show; nothing runs until the owner approves. ``approve`` is the owner's click: it gives the retry to Night
Shift (which runs it under the usual admission), or stops the stuck task first, or applies the policy patch.

``measure`` runs once a day: it counts the last 24 hours from the board's own ledger (attempts, outcomes, waits by
kind, resource stops, tokens) and keeps the numbers. A fix is proposed only when the numbers show one (waits behind
the concurrency limit while memory was free, tasks cut off by the task time limit); otherwise the measurement says
plainly that it found nothing to change. The same proposal is never made twice while one is open or was dismissed
in the last week.

Off: NEYVIA_INITIATIVE=0 (environment) or the Night Shift resources policy "initiative": "off".
"""
from __future__ import annotations

import json
import os
import re
import statistics
import time
from datetime import datetime, timedelta, timezone

from .nightshift import AGENT_STOP, PERSON_STOPS, RESTART_STOP, STARTED_BEFORE
from .nightshift_resources import LIMIT_STOPS, TIME_STOP, UNSAID, allowed_time
from .ui_command_bus import now

STUCK_SECONDS = 20 * 60
WAIT_SECONDS = 2 * 3600
SCAN_SECONDS = 300
DAY_SECONDS = 24 * 3600
DISMISS_DAYS = 7
SOURCE = "initiative"
OWNER_STOPS = (*PERSON_STOPS, AGENT_STOP, *LIMIT_STOPS, RESTART_STOP, STARTED_BEFORE, "Service restarted", "LAYA held")
CHECK_FAILED = ("Completion evidence rejected", "Completion contract cannot be observed")


def enabled(service) -> bool:
    from .chat_work_team import switch
    if str(switch("NEYVIA_INITIATIVE", "1")).strip().lower() in {"0", "off", "false", "no"}:
        return False
    return (service.resources.policy().get("initiative") or "propose") != "off"


def _time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def initialize(service):
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS initiative (id TEXT PRIMARY KEY, key TEXT NOT NULL, kind TEXT NOT NULL, task TEXT, "
                   "status TEXT NOT NULL, depth INTEGER NOT NULL DEFAULT 0, suggestion TEXT, body TEXT NOT NULL, created TEXT NOT NULL, "
                   "updated TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS measurements (day TEXT PRIMARY KEY, at TEXT NOT NULL, body TEXT NOT NULL)")


def arm(service):
    """Look again on the board's own timer; nothing new runs in the background."""
    initialize(service)
    service.resources.wake_at(datetime.now(timezone.utc) + timedelta(seconds=SCAN_SECONDS), "initiative", lambda: tick(service))


def tick(service):
    try:
        _harness_tick(service)
        if enabled(service):
            scan(service)
            if measure_due(service):
                measure(service)
    except Exception:  # noqa: BLE001 - initiative only proposes; it never stops the board
        import logging
        logging.getLogger(__name__).exception("Night Shift initiative could not look at the board")
    finally:
        if not service.closed.is_set():
            arm(service)


# ---------------------------------------------------------------- proposals

def proposals(service, statuses=None):
    initialize(service)
    with service.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM initiative ORDER BY created DESC LIMIT 200")]
    out = [{**json.loads(row.pop("body")), **row} for row in rows]
    return [row for row in out if not statuses or row["status"] in statuses]


def _existing(service, key):
    """An open proposal for the same thing, or one dismissed within a week: never propose it again."""
    for row in proposals(service):
        if row["key"] != key:
            continue
        if row["status"] in {"open", "approved"}:
            return row
        if row["status"] == "dismissed" and (datetime.now(timezone.utc) - _time(row["updated"])).total_seconds() < DISMISS_DAYS * 86400:
            return row
    return None


def _store(service, key, kind, task, body, depth=0, suggestion=None):
    import uuid
    identity = "init-" + uuid.uuid4().hex[:10]
    stamp = now()
    with service.connect() as db:
        db.execute("INSERT INTO initiative VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (identity, key, kind, task, "open", depth, suggestion, json.dumps(body, ensure_ascii=False), stamp, stamp))
    service.bus.emit("nightshift.initiative.proposed", {"id": identity, "kind": kind, "task": task, "title": body.get("title")})
    return next(row for row in proposals(service) if row["id"] == identity)


def _depth(service, task):
    """How many initiative retries led to this task (0 for an original task)."""
    for row in proposals(service):
        if row.get("retryTask") == task["id"]:
            return int(row["depth"]) + 1
    return 0


def _retry(service, task, why, kind):
    from . import neyvia_suggest as s
    depth = _depth(service, task)
    key = f"{kind}:{task['id']}:{task.get('runId') or ''}"
    found = _existing(service, key)
    if found:
        return None
    if depth >= 1:  # a retry that failed again: the owner decides, no third attempt
        body = {"title": f"{task.get('title') or task['id']} failed again: needs your call",
                "why": f"Background work already retried it once. This attempt: {why}",
                "action": "look", "subject": task["id"], "sessionId": _session(service, task)}
        return _store(service, key, "needs-you", task["id"], body, depth)
    evidence = task.get("completionEvidence") if isinstance(task.get("completionEvidence"), dict) else None
    brief = (task["prompt"].rstrip() + "\n\n---\nNeyvia's initiative: the last attempt of this task "
             + ("stopped producing output and was stopped. " if kind == "stuck" else "failed. ")
             + "What it ended with: " + why[:1200] + "\nLook at that first and do not repeat what failed. If the same thing "
             "blocks you, stop and say exactly what is needed instead of trying around it.")
    args = {"title": "Retry: " + str(task.get("title") or task["id"])[:150], "brief": brief[:19000],
            "why": ("It stopped producing output: " if kind == "stuck" else "It failed: ") + why[:600],
            "project": task["folder"], "autoEligible": False}
    try:
        try:  # the retry keeps the original completion check, so Night Shift verifies it the same way
            result = s.propose(service.root, {**args, **({"completionEvidence": evidence} if evidence else {})}, source=SOURCE)
        except ValueError:
            if not evidence:
                raise
            result = s.propose(service.root, args, source=SOURCE)
    except ValueError as exc:
        body = {"title": f"{task.get('title') or task['id']}: needs your call", "why": f"{why} (no retry could be prepared: {exc})",
                "action": "look", "subject": task["id"], "sessionId": _session(service, task)}
        return _store(service, key, "needs-you", task["id"], body, depth)
    suggestion = result["suggestion"]
    options = {key: task.get(key) for key in ("harness", "permissionMode", "model", "effort") if task.get(key)}
    body = {"title": "Retry " + str(task.get("title") or task["id"]), "why": why[:600], "action": "stop-and-retry" if kind == "stuck" else "retry",
            "subject": task["id"], "retryTask": s.task_id(suggestion["id"]), "options": options, "sessionId": _session(service, task)}
    return _store(service, key, kind, task["id"], body, depth, suggestion["id"])


def _session(service, task):
    try:
        return service.broker.get_run(task["runId"]).get("sessionId") if task.get("runId") else None
    except Exception:  # noqa: BLE001
        return None


def _silent_seconds(service, task):
    """Seconds since the running task's harness last reported anything, or None when that cannot be read."""
    try:
        run = service.broker.get_run(task["runId"])
    except Exception:  # noqa: BLE001
        return None
    stamp = run.get("updatedAt") or run.get("startedAt")
    if not stamp or run.get("state") not in {"running", "queued"}:
        return None
    return (datetime.now(timezone.utc) - _time(stamp)).total_seconds()


def scan(service):
    """Propose next steps for what is failed, stuck or waiting too long. Returns the new proposals."""
    initialize(service)
    made = []
    policy = service.resources.policy()
    for task in service.tasks():
        if task.get("owner") == "Owner":
            continue
        reason = str(task.get("reason") or "")
        if task["status"] == "blocked" and reason and not reason.startswith(OWNER_STOPS):
            made.append(_retry(service, task, reason, "failed"))
        elif task["status"] == "needs_review" and reason.startswith(CHECK_FAILED):
            made.append(_retry(service, task, reason, "failed"))  # its own completion check said no: a failed outcome
        elif task["status"] == "running" and task.get("runId"):
            silent = _silent_seconds(service, task)
            if silent is not None and silent >= STUCK_SECONDS:
                made.append(_retry(service, task, f"no new output for {round(silent / 60)} minutes", "stuck"))
        elif task["status"] == "waiting" and task["armed"]:
            wait = next((row for row in service.resources.waits(task["id"]) if not row["until"]), None)
            if not wait or wait["seconds"] < WAIT_SECONDS:
                continue
            patch, why = None, None
            if wait["kind"] == "paused":
                patch, why = {"paused": False}, "Work on its own is paused."
            elif wait["kind"] == "concurrency":
                from .nightshift_resources import memory_reading, ready_gb
                reading = memory_reading()
                floor = (policy.get("minFreeCommitGb") or 0) + 8
                if reading and ready_gb(reading) >= floor and policy.get("maxConcurrent"):
                    patch = {"maxConcurrent": policy["maxConcurrent"] + 1}
                    why = (f"It has waited {round(wait['seconds'] / 60)} minutes because {policy['maxConcurrent']} tasks at a time is the most you "
                           f"allow, and {ready_gb(reading)} GB of memory is free now.")
            if not patch:
                continue  # waiting on a plan window, the GPU or memory: nothing Night Shift should change on its own
            key = f"policy:{task['id']}:{json.dumps(patch, sort_keys=True)}"
            if _existing(service, key):
                continue
            made.append(_store(service, key, "waiting", task["id"], {
                "title": "Let " + str(task.get("title") or task["id"]) + " start", "why": why, "action": "policy", "patch": patch,
                "subject": task["id"]}))
    try:
        made += scan_chats(service)
    except Exception:  # noqa: BLE001 - a chat that can't be read never stops the board's own proposals
        import logging
        logging.getLogger(__name__).exception("Night Shift initiative could not look at the chats")
    return [row for row in made if row]


def approve(service, identity):
    """The owner's click on a proposal: run exactly what it proposed, under Night Shift's usual admission."""
    from . import neyvia_suggest as s
    row = next((item for item in proposals(service) if item["id"] == identity), None)
    if row is None:
        raise ValueError("Unknown proposal")
    if row["status"] != "open":
        raise ValueError("This proposal is " + row["status"])
    if row["action"] in {"retry", "stop-and-retry"}:
        if row["action"] == "stop-and-retry":
            subject = service.get(row["subject"])
            if subject and subject["status"] == "running":
                service.stop(row["subject"], "Stopped by owner: initiative retry approved (no output)")
        s.give(service.root, row["suggestion"], row.get("options") or {})
        service.dispatch()  # given suggestions become armed tasks at once and wait under the usual admission
    elif row["action"] == "policy":
        service.resources.update(row["patch"])
    elif row["action"] in {"continue-chat", "stop-and-continue"}:
        task = continue_chat(service, row)
        with service.connect() as db:
            body = json.loads(db.execute("SELECT body FROM initiative WHERE id=?", (identity,)).fetchone()["body"])
            body["chatTask"] = task
            db.execute("UPDATE initiative SET body=? WHERE id=?", (json.dumps(body, ensure_ascii=False), identity))
    elif row["action"] == "look":
        raise ValueError("This one is yours to answer in the chat; Background work does not answer for you")
    _set(service, identity, "approved")
    return next(item for item in proposals(service) if item["id"] == identity)


def dismiss(service, identity):
    row = next((item for item in proposals(service) if item["id"] == identity), None)
    if row is None:
        raise ValueError("Unknown proposal")
    if row.get("suggestion") and row["status"] == "open":
        from . import neyvia_suggest as s
        try:
            s.dismiss(service.root, row["suggestion"])
        except ValueError:
            pass
    _set(service, identity, "dismissed")
    return next(item for item in proposals(service) if item["id"] == identity)


def _set(service, identity, status):
    with service.connect() as db:
        db.execute("UPDATE initiative SET status=?, updated=? WHERE id=?", (status, now(), identity))
    service.bus.emit("nightshift.initiative.updated", {"id": identity, "status": status})


def outcomes(service):
    """For approved retries: the retry task's own state, so the owner sees whether Night Shift finished it."""
    out = []
    for row in proposals(service, {"approved"}):
        task = service.get(row["retryTask"]) if row.get("retryTask") else None
        out.append({"id": row["id"], "title": row["title"], "retryTask": row.get("retryTask"),
                    "status": task["status"] if task else None, "reason": task.get("reason") if task else None})
    return out


# ---------------------------------------------------------------- the owner's own chats (idea 24, 2 Nov)

CHAT_LOOKBACK_SECONDS = 24 * 3600
QUESTION = re.compile(r"(\?\s*$|\b(shall i|should i|do you want|want me to|would you like|let me know if|which (one|option)|"
                      r"your call|ok to (go|proceed)|go ahead\?))", re.I)
OWNER_CANCEL = ("cancel", "stopped by", "interrupted by the owner")


def _minutes(name, default):
    try:
        return max(1, int(_switch(name, str(default)))) * 60
    except ValueError:
        return default * 60


def chat_stuck_seconds():
    return _minutes("NEYVIA_INITIATIVE_STUCK_MINUTES", STUCK_SECONDS // 60)


def chat_wait_seconds():
    return _minutes("NEYVIA_INITIATIVE_WAIT_MINUTES", WAIT_SECONDS // 60)


def chats_on() -> bool:
    return _switch("NEYVIA_INITIATIVE_CHATS", "1").strip().lower() not in {"0", "off", "false", "no"}

def _switch(name, default):
    """An environment variable, else the state's .neyvia/chat-work-switches.json (a scratch launcher drops NEYVIA_*)."""
    from .chat_work_team import switch
    return str(switch(name, default) or default)



def _night_runs(service):
    with service.connect() as db:
        rows = {row[0] for row in db.execute("SELECT run_id FROM attempts WHERE run_id IS NOT NULL")}
    return rows | {task.get("runId") for task in service.tasks() if task.get("runId")}


def chat_runs(service):
    """The latest run of every chat touched in the last day, newest first. Night Shift's own runs and worker chats
    (a parent session) are left out: those have their own checks."""
    store = getattr(service.broker, "store", None)
    if store is None:
        return []
    since = time.time() - CHAT_LOOKBACK_SECONDS
    with store.connect() as db:
        rows = db.execute("SELECT data FROM (SELECT data, updated, ROW_NUMBER() OVER (PARTITION BY session_key ORDER BY updated DESC, "
                          "rowid DESC) AS position FROM connected_session_runs WHERE updated >= ?) WHERE position=1 "
                          "ORDER BY updated DESC LIMIT 60", (since,)).fetchall()
    own = _night_runs(service)
    out = []
    for row in rows:
        run = json.loads(row["data"])
        if not run.get("sessionId") or run.get("runId") in own or run.get("parentSessionId"):
            continue
        out.append(run)
    return out


def _title(service, session):
    try:
        summary = service.broker.find_summary(session, refresh=False)
    except Exception:  # noqa: BLE001
        summary = None
    return (getattr(summary, "title", None) or "a chat").strip()[:120], getattr(summary, "cwd", None)


def _final_text(service, run):
    try:
        page = service.broker.read(run["sessionId"], limit=40)
    except Exception:  # noqa: BLE001 - an unreadable chat is not proposed for
        return ""
    texts = [str((item.get("data") or {}).get("text") or "").strip() for item in page.get("items", []) if item.get("kind") == "assistant"]
    texts = [text for text in texts if text]
    return texts[-1] if texts else ""


def _age(stamp):
    try:
        return (datetime.now(timezone.utc) - _time(stamp)).total_seconds()
    except (TypeError, ValueError):
        return None


def _activity_age(service, run):
    """Seconds since the chat last showed anything. A run record moves only on state changes, so a turn that streams
    steps for an hour still looks silent there; the chat's own last change (its transcript, its list row) counts too."""
    ages = [_age(run.get("updatedAt") or run.get("startedAt"))]
    try:
        summary = service.broker.find_summary(run["sessionId"], refresh=False)
    except Exception:  # noqa: BLE001 - no summary: judge by the run record alone
        summary = None
    ages.append(_age(getattr(summary, "updated_at", None)))
    ages = [age for age in ages if age is not None]
    return min(ages) if ages else None


def chat_problem(service, run):
    """(kind, why, message) for a chat that needs a next step, or None. kind: failed, stuck, waiting or waiting-approval."""
    if run.get("delivery") or (run.get("waiting") or {}).get("reason") == "elsewhere":
        return None  # an unsent message / app delivery receipt is not a stalled model turn to stop or restart
    state = run.get("state")
    error = str(run.get("error") or "").strip()
    if state in {"failed", "interrupted"} and error and not any(word in error.casefold() for word in OWNER_CANCEL):
        return ("failed", "its last turn failed: " + error[:400],
                "Your last turn here ended with an error: " + error[:600] + "\nLook at that first, then continue the task from "
                "where it stopped. Do not repeat what already worked. If the same thing blocks you again, stop and say "
                "exactly what is needed instead of trying around it.")
    age = _age(run.get("updatedAt") or run.get("startedAt"))
    if age is None:
        return None
    if state in {"running", "queued"} and run.get("pendingRequest"):
        if age >= chat_wait_seconds():
            title = str((run["pendingRequest"] or {}).get("title") or "a question")[:200]
            return ("waiting-approval", f"it has waited {round(age / 60)} minutes for your answer: {title}", None)
        return None
    if state in {"running", "queued"}:
        if age >= chat_stuck_seconds() and (_activity_age(service, run) or 0) >= chat_stuck_seconds():
            return ("stuck", f"it has reported nothing for {round(age / 60)} minutes",
                    "Your previous turn here stopped reporting and was stopped. Check what state the work is in, then "
                    "continue from where it stopped. If something keeps hanging (a command, a server, a prompt), do not run "
                    "it again the same way; say what is needed.")
        return None
    if state == "completed" and age >= chat_wait_seconds():
        last = _final_text(service, run)
        if last and QUESTION.search(last[-400:]):
            asked = " ".join(last[-300:].split())
            return ("waiting", f"it asked you something {round(age / 60)} minutes ago and nobody answered: “{asked[-200:]}”",
                    "Yes, go ahead with what you proposed, the option you recommended if there were several. If something "
                    "needs a decision only the owner can make (money, a login, deleting data), stop and say so.")
    return None


STEPS = {"failed": "Continue it in the same chat with the error in view",
         "stuck": "Stop the silent turn and continue it in the same chat",
         "waiting": "Answer “yes, go ahead” in that chat",
         "waiting-approval": "Open the chat and answer it (Background work does not answer approvals for you)"}


def scan_chats(service):
    """Proposals for the owner's chats that failed, got stuck or wait on them. At most one per chat turn; nothing runs."""
    if not chats_on():
        return []
    made = []
    _retire_stale_stuck(service)
    for run in chat_runs(service):
        problem = chat_problem(service, run)
        if not problem:
            continue
        kind, why, message = problem
        key = f"chat-{kind}:{run['sessionId']}:{run.get('runId')}"
        if _existing(service, key):
            continue
        title, cwd = _title(service, run["sessionId"])
        folder = run.get("workspaceRoot") or cwd
        action = "look" if message is None or not folder else ("stop-and-continue" if kind == "stuck" else "continue-chat")
        step = STEPS[kind]
        made.append(_store(service, key, "chat-" + kind, None, {
            "title": f"{title}: {step[0].lower() + step[1:]}", "why": "Neyvia noticed that " + why, "action": action,
            "step": step, "message": message, "sessionId": run["sessionId"], "runId": run.get("runId"), "chatTitle": title,
            "folder": folder, "options": {**{key: run[key] for key in ("app", "model", "effort") if run.get(key)},
                                          **({"permissionMode": own} if (own := _own_access(service, run)) else {})}}))
    return made


def _own_access(service, run):
    """What the chat itself may do, without what only Danger mode gave."""
    own = getattr(getattr(service, "broker", None), "own_access", None)
    from .danger_access import chat_mode
    return own(run) if callable(own) else chat_mode(run)


def _retire_stale_stuck(service):
    """A "stopped reporting" proposal whose chat has since moved again (or finished) is no longer true: take it down
    rather than leave a Stop button over a chat that is working."""
    open_rows = [row for row in proposals(service, {"open"}) if row.get("kind") == "chat-stuck" and row.get("sessionId")]
    if not open_rows:
        return
    runs = {run.get("runId"): run for run in chat_runs(service)}
    for row in open_rows:
        run = runs.get(row.get("runId"))
        if run is None or run.get("state") not in {"running", "queued"}:
            _set(service, row["id"], "resolved")
            continue
        age = _activity_age(service, run)
        if age is not None and age < chat_stuck_seconds():
            _set(service, row["id"], "resolved")


def continue_chat(service, row):
    """The owner approved a chat step: a Night Shift task that sends the proposed message into that same chat."""
    import uuid
    options = row.get("options") or {}
    if row["action"] == "stop-and-continue" and row.get("runId"):
        try:
            service.broker.stop(row["runId"])
        except Exception:  # noqa: BLE001 - already finished is fine; the continuation still goes in
            pass
    app = options.get("app") or "claude-code"
    identity = "initiative-chat-" + uuid.uuid4().hex[:8]
    service.create({"id": identity, "title": "Next step: " + str(row.get("chatTitle") or "a chat")[:120], "prompt": row["message"],
                    "folder": row["folder"], "owner": {"codex": "Codex", "claude-code": "Claude"}.get(app, "Neyvia"),
                    "harness": app, "model": options.get("model"), "effort": options.get("effort"),
                    "permissionMode": options.get("permissionMode") or "read-only"})
    with service.connect() as db:
        body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (identity,)).fetchone()["body"])
        body["continueChat"] = {"sessionId": row["sessionId"], "proposal": row["id"], "kind": row["kind"]}
        db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), identity))
    service.start([identity])
    return identity


def for_chat(service, session_id):
    """Proposals to show in one chat: its own, or every chat's in the owner's main chat."""
    from . import main_chat
    session_id = str(session_id or "")
    main = bool(session_id) and main_chat.is_main(service.root, session_id)
    rows = [row for row in proposals(service, {"open", "approved"}) if main or (session_id and row.get("sessionId") == session_id)]
    for row in rows:
        linked = row.get("chatTask") or row.get("retryTask")
        task = service.get(linked) if linked else None
        row["outcome"] = {"status": task["status"], "reason": task.get("reason"), "task": linked} if task else None
    return {"enabled": enabled(service), "main": main, "proposals": rows[:12]}


# ---------------------------------------------------------------- the daily self-measurement

def measure_due(service) -> bool:
    """A day since the last self-measurement, or a night ended since it: work ran after it and nothing runs or waits now."""
    last = latest_measurement(service)
    if not last or (datetime.now(timezone.utc) - _time(last["at"])).total_seconds() >= DAY_SECONDS:
        return True
    tasks = service.tasks()
    if any(task["status"] == "running" or (task["status"] == "waiting" and task["armed"]) for task in tasks):
        return False
    with service.connect() as db:
        row = db.execute("SELECT MAX(COALESCE(finished, started)) AS at FROM attempts").fetchone()
    return bool(row and row["at"] and str(row["at"]) > str(last["at"]))


def latest_measurement(service):
    initialize(service)
    with service.connect() as db:
        row = db.execute("SELECT * FROM measurements ORDER BY at DESC LIMIT 1").fetchone()
    return {**json.loads(row["body"]), "day": row["day"], "at": row["at"]} if row else None


def measure(service, hours=24):
    """Count the last day from the ledger and waits; propose a fix only when the numbers show one."""
    initialize(service)
    current = datetime.now(timezone.utc)
    since = (current - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
    with service.connect() as db:
        attempts = [dict(row) for row in db.execute("SELECT * FROM attempts WHERE started >= ? OR finished >= ?", (since, since))]
    tasks = {task["id"]: task for task in service.tasks()}
    touched = {row["task"] for row in attempts}
    statuses = [tasks[identity]["status"] for identity in touched if identity in tasks]
    waits = service.resources.waits(since=since)
    by_kind = {}
    for row in waits:
        by_kind.setdefault(row["kind"], []).append(row["seconds"])
    tokens, unknown = 0, 0
    for row in attempts:
        usage = json.loads(row["usage"]) if row.get("usage") else {}
        total = (usage or {}).get("totalTokens")
        if isinstance(total, int) and not isinstance(total, bool):
            tokens += total
        elif row.get("finished"):
            unknown += 1
    resource_stops = {}
    for identity in touched:
        reason = str((tasks.get(identity) or {}).get("reason") or "")
        if reason.startswith(LIMIT_STOPS):
            resource_stops[reason] = resource_stops.get(reason, 0) + 1
    chats = _chat_numbers(service, since)
    numbers = {"since": since, "attempts": len(attempts), "tasks": len(touched), "chats": chats,
               "done": statuses.count("done"), "blocked": statuses.count("blocked"), "needsReview": statuses.count("needs_review"),
               "waits": {kind: {"count": len(values), "totalMinutes": round(sum(values) / 60), "medianMinutes": round(statistics.median(values) / 60, 1)}
                         for kind, values in by_kind.items()},
               "resourceStops": resource_stops, "tokens": tokens, "unknownTokenAttempts": unknown}
    proposed, findings = [], []
    policy = service.resources.policy()
    concurrency = by_kind.get("concurrency") or []
    if sum(concurrency) >= 30 * 60 and policy.get("maxConcurrent"):
        from .nightshift_resources import memory_reading, ready_gb
        reading = memory_reading()
        if reading and ready_gb(reading) >= (policy.get("minFreeCommitGb") or 0) + 8:
            patch = {"maxConcurrent": policy["maxConcurrent"] + 1}
            findings.append(f"In the last day tasks waited {round(sum(concurrency) / 60)} minutes in all because {policy['maxConcurrent']} at a time "
                            f"is the most you allow, and {ready_gb(reading)} GB of memory is free now.")
            proposed.append(("measure:concurrency:" + str(patch["maxConcurrent"]), patch,
                             f"Let {patch['maxConcurrent']} tasks run at a time instead of {policy['maxConcurrent']}", findings[-1]))
    pacing = [row for row in waits if row["kind"] == "pace" and (UNSAID in row["reason"] or "does not report" in row["reason"])]  # the second: older waits
    paced = sum(row["seconds"] for row in pacing)
    parallel = policy.get("unknownPaceParallel") or 1
    if paced >= 20 * 60 and parallel < 4:
        weekly, age = _known_weekly(service, "claude-code"), None
        if isinstance(weekly, tuple):
            weekly, age = weekly
        hold = policy.get("holdAtPlanPercent") or 100
        if weekly is not None and weekly < hold - 20:
            patch = {"unknownPaceParallel": parallel + 1}
            read = f" ({age} ago)" if age else ""
            findings.append(f"In the last day tasks waited {round(paced / 60)} minutes in all because Claude Code {UNSAID}. "
                            f"Its weekly limit was {round(weekly)}% used, {100 - round(weekly)}% left{read}, and new tasks wait only from {hold}%.")
            proposed.append(("measure:unknown-pace:" + str(patch["unknownPaceParallel"]), patch,
                             f"Let {patch['unknownPaceParallel']} Claude Code tasks run at a time instead of {parallel}", findings[-1]))
    timeouts = sum(count for reason, count in resource_stops.items() if reason == TIME_STOP or "wall time" in reason)
    if timeouts >= 2 and policy.get("maxTaskSeconds"):
        patch = {"maxTaskSeconds": int(policy["maxTaskSeconds"] * 1.5)}
        findings.append(f"In the last day {timeouts} tasks were stopped because they ran longer than the {allowed_time(policy['maxTaskSeconds'])} you allow for one task.")
        proposed.append(("measure:task-seconds:" + str(patch["maxTaskSeconds"]), patch,
                         f"Let a task run for {allowed_time(patch['maxTaskSeconds'])} instead of {allowed_time(policy['maxTaskSeconds'])}", findings[-1]))
    made = []
    for key, patch, title, why in proposed:
        if _existing(service, key):
            continue
        made.append(_store(service, key, "improvement", None, {"title": title, "why": why, "action": "policy", "patch": patch, "evidence": numbers}))
    body = {"numbers": numbers, "findings": findings or ["Nothing to change."],
            "proposals": [row["id"] for row in made]}
    with service.connect() as db:
        db.execute("INSERT OR REPLACE INTO measurements VALUES(?,?,?)", (current.date().isoformat(), now(), json.dumps(body)))
    return {**body, "day": current.date().isoformat()}


WEEKLY_AGE_SECONDS = 6 * 3600


def _known_weekly(service, app):
    """(use %, how long ago it was read) of the app's weekly window, or None: a reading whose reset is still ahead, fresh or
    up to 6 hours old (Claude Code's mod marks its weekly reading stale between its own reports; a week moves slowly)."""
    from .connected_sessions.live_limits import service_for
    from .nightshift_resources import window_key
    try:
        rows = service_for(service.broker.root).snapshot()["limits"]
    except Exception:  # noqa: BLE001
        return None
    current = datetime.now(timezone.utc)
    for row in rows:
        used = row.get("usedPercent")
        if (row.get("app") != app or window_key(row.get("window")) != "seven_day" or isinstance(used, bool)
                or not isinstance(used, (int, float)) or not row.get("resetsAt")):
            continue
        try:
            if _time(row["resetsAt"]) <= current:
                continue
            age = (current - _time(row["at"])).total_seconds() if row.get("at") else None
        except (TypeError, ValueError):
            continue
        if row.get("stale") and (age is None or age > WEEKLY_AGE_SECONDS):
            continue
        words = None if not age or age < 600 else (f"{round(age / 3600, 1)} h" if age >= 3600 else f"{round(age / 60)} min")
        return float(used), words
    return None


def _chat_numbers(service, since):
    """The owner's chats over the measured day, from the broker's own run records: runs, how they ended, turn time."""
    store = getattr(service.broker, "store", None)
    if store is None:
        return None
    start = _time(since).timestamp()
    with store.connect() as db:
        rows = [json.loads(row["data"]) for row in db.execute("SELECT data FROM connected_session_runs WHERE updated >= ?", (start,))]
    own = _night_runs(service)
    rows = [row for row in rows if row.get("runId") not in own and not row.get("parentSessionId")]
    seconds = []
    for row in rows:
        try:
            seconds.append((_time(row["updatedAt"]) - _time(row["startedAt"])).total_seconds())
        except (KeyError, TypeError, ValueError):
            continue
    states = {}
    for row in rows:
        states[row.get("state") or "unknown"] = states.get(row.get("state") or "unknown", 0) + 1
    return {"runs": len(rows), "chats": len({row.get("sessionId") for row in rows}), "states": states,
            "medianTurnSeconds": round(statistics.median(seconds)) if seconds else None,
            "proposalsOpen": len(proposals(service, {"open"}))}


def request(service, body):
    """nightshift_initiative_command: list (default), scan, measure, approve, dismiss."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "list")
    if op == "list":
        return {"enabled": enabled(service), "proposals": proposals(service), "outcomes": outcomes(service),
                "measurement": latest_measurement(service)}
    if op == "scan":
        return {"proposed": scan(service) if enabled(service) else [], "enabled": enabled(service)}
    if op == "measure":
        return measure(service)
    if op == "chat":  # proposals to show in one chat (all of them in the owner's main chat)
        return for_chat(service, body.get("sessionId"))
    if op == "approve":
        return approve(service, str(body.get("id") or ""))
    if op == "dismiss":
        return dismiss(service, str(body.get("id") or ""))
    raise ValueError("Unknown initiative op")



def _harness_tick(service):
    """One daily repair admission on this existing timer; no second scheduler."""
    from .evolver_cycle import HarnessLoop
    from .rsi_policy import read as legacy_policy
    loop = HarnessLoop(service)
    if not loop.policy().get("enabled"):
        loop.finish_inline_tasks()
        return
    if legacy_policy(service.root)["enabled"]:
        loop._event("schedule-held", {"reason": "Legacy daily policy enabled; refusing a second daily job"})
        return
    def advance():
        try:
            loop.advance()
        except Exception as exc:
            loop._event("scheduled-error", {"error": str(exc)[:600]})
    service.spawn(advance, name="harness-daily-loop")
