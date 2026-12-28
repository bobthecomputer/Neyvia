"""Read orchestration owners into the shared graph without activating workers."""
from __future__ import annotations

import json
import sqlite3
import time

from .agents_overview import node, stamp
from .state_recovery import database_address, readable
from .ui_command_bus import now


def session_subagents(items, parent, broker=None):
    """Settle cached transcript activity against the current persisted parent. With the broker, each helper also
    carries its own checklist, read from the helper's own thread (a Claude Code sidechain file, or a child chat) by
    the same reader the chat's run view uses; a helper that kept none stays without a plan."""
    from .claude_code_activity import settle_subagents
    from .connected_sessions.dashboard import subagents
    rows = subagents(settle_subagents(items, parent) if parent.get("app") == "claude-code" else items)
    if broker is None or not parent.get("id"):
        return rows
    from .connected_run_view import _child_items
    for row in rows:
        app = row.get("app") or parent.get("app")
        if row.get("plan") or not (row.get("childId") or (app == "claude-code" and row.get("toolId"))):
            continue
        try:
            _, _, plan, _ = _child_items(broker, parent["id"], {**row, "app": app})
        except Exception:  # noqa: BLE001 - an unreadable helper keeps "No plan recorded", never a guess
            plan = None
        if plan and plan.get("items"):
            row["plan"] = plan
    return rows


def orchestration(service, rows, edges, source):
    def put(identity, kind, title, raw, parent=None, app="neyvia", session=None, run=None):
        # A lane/task and its connected session are one agent, with the richer
        # session activity/actions retained under the orchestration parent.
        key = "session:" + session if session and "session:" + session in rows else identity
        previous = rows.get(key)
        row = node(key, kind, title, raw, parent=parent, app=app, session=session, run=run)
        if previous:
            row = {**row, **previous, "parentId": parent, "source": kind,
                   "worktree": raw.get("worktree") or previous.get("worktree"),
                   "branch": raw.get("branch") or previous.get("branch")}
        rows[key] = row
        return row

    def tasks():
        path = service.bus.root / ".agent_control" / "nightshift.sqlite3"
        if not path.exists():
            return [], []
        with sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2) as db:
            db.row_factory = sqlite3.Row
            saved = [{**body, "id": row["id"], "status": row["status"],
                      "runId": row["run_id"], "reason": row["reason"], "updatedAt": row["updated"]}
                     for row in db.execute("SELECT * FROM tasks") if (body := readable(row["body"])) is not None]
            have_missions = db.execute("SELECT name FROM sqlite_master WHERE name='missions'").fetchone()
            missions = [{**json.loads(row["body"]), "id": row["id"], "status": row["status"], "updatedAt": row["updated"]}
                        for row in db.execute("SELECT * FROM missions")] if have_missions else []
        return saved, missions

    saved = source("nightshift", tasks)
    tasks, missions = saved if saved else ([], [])
    for mission in missions:
        root = put("mission:" + mission["id"], "missions", mission.get("goal"), mission)
        root["isAgent"] = False
        root["openTarget"] = {"kind": "mission", "target": mission["id"]}
        if mission.get("status") == "running":
            root["actions"]["stop"] = {"kind": "mission", "id": mission["id"]}
    source("missions", lambda: missions)
    task_ids = {}
    for task in tasks:
        try:  # a task whose run was removed (or never saved) still shows; one missing run never fails the whole list
            run = service.broker().get_run(task["runId"]) if task.get("runId") else {}
        except Exception:  # noqa: BLE001 - ConnectedError run_not_found and store read errors alike
            run = {}
        parent = "mission:" + task["missionId"] if task.get("missionId") else None
        row = put("nightshift:" + task["id"], "missions" if parent else "nightshift", task.get("title"),
                  {**task, "usage": run.get("usage"), "startedAt": run.get("startedAt")},
                  parent=parent, app=task.get("harness"), session=run.get("sessionId"), run=task.get("runId"))
        if str(task.get("owner") or "").casefold() in {"owner", "paul"}:
            row["app"], row["isAgent"] = "you", False
        if task.get("status") == "waiting" and not row.get("isAgent") is False:
            row["state"] = "unknown"  # a dormant queue item is not waiting for the person
        row["openTarget"] = {"kind": "mission", "target": "nightshift"}
        if task.get("status") == "running":
            row["actions"]["stop"] = {"kind": "nightshift", "id": task["id"]}
        task_ids[task["id"]] = row["id"]
    for task in tasks:
        for need in task.get("needs") or []:
            if need in task_ids:
                edges.append({"from": task_ids[task["id"]], "to": task_ids[need], "kind": "waiting on"})

    from .neyvia_conductor import request
    for job in source("conductor", lambda: request(service.bus.root, "list", {"limit": 100})["jobs"]):
        tree = job.get("conductor") or (job.get("result") or {}).get("conductor") or {}
        intent = (job.get("request") or {}).get("intent") or {}
        root = put("conductor:" + job["id"], "conductor", intent.get("goal"),
                   {**job, "state": tree.get("phase") or job.get("status"), "folder": intent.get("folder")})
        root["isAgent"] = False
        root["openTarget"] = {"kind": "mission", "target": "conductor:" + job["id"]}
        root["actions"]["stop"] = {"kind": "conductor", "id": job["id"]} if job.get("status") == "running" else None
        keys = {}
        for task in tree.get("tasks") or []:
            run = task.get("run") or {}
            row = put(root["id"] + ":" + task["id"], "conductor", task.get("title"),
                      {**task, "folder": intent.get("folder")}, parent=root["id"], app=task.get("harness"),
                      session=task.get("sessionId") or run.get("sessionId"), run=task.get("runId") or run.get("runId"))
            row["openTarget"] = root["openTarget"]
            keys[task["id"]] = row["id"]
        for task in tree.get("tasks") or []:
            for need in task.get("needs") or []:
                if need in keys:
                    edges.append({"from": keys[task["id"]], "to": keys[need], "kind": "waiting on"})

    def parallel():
        # Public owner API; never read the parallel files or create worktrees.
        return service.call("parallel.state", {}).get("runs", [])

    for run in source("parallel", parallel):
        main = run.get("main") or {}
        root = put("parallel:" + run["id"], "parallel", run.get("goal"),
                   {**run, **main, "state": main.get("liveState") or run.get("state"), "repo": run.get("repo")},
                   app=main.get("agent"), session=main.get("session"), run=main.get("runId"))
        root["openTarget"] = {"kind": "parallel", "target": run["id"]}
        if run.get("state") not in {"finished", "settled", "stopped", "failed"}:
            root["actions"]["stop"] = {"kind": "parallel", "id": run["id"]}
        for lane in run.get("tracks") or []:
            child = put("parallel:" + run["id"] + ":" + lane["id"], "parallel", lane.get("title"),
                        {**lane, "state": lane.get("liveState") or lane.get("state"), "repo": run.get("repo")},
                        parent=root["id"], app=lane.get("agent"), session=lane.get("session"), run=lane.get("runId"))
            child["openTarget"] = root["openTarget"]
            for question in lane.get("questions") or []:
                edges.append({"from": child["id"] if not question.get("answer") else root["id"],
                              "to": root["id"] if not question.get("answer") else child["id"],
                              "kind": "asked" if not question.get("answer") else "answered", "questionId": question["id"]})
                if not question.get("answer"):
                    child["state"], child["activity"] = "asking", question.get("question")

    # Autopilot runs (plan 15 T17) and running timers belong in "What's running" too: a person who asked
    # Autopilot for something must see whether it is still going, held, or done, next to every other run.
    def autopilot_runs():
        from datetime import datetime, timezone
        from .neyvia_autopilot import storage
        runs = []
        for path in sorted(storage(service).glob("*.json")):
            try:
                run = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(run, dict) or not isinstance(run.get("runId"), str) or not run["runId"]:
                continue  # a half-written or foreign file never fails the whole source
            run["items"] = [row for row in (run.get("items") if isinstance(run.get("items"), list) else []) if isinstance(row, dict)]
            started = run.get("startedAt")
            iso = lambda value: datetime.fromtimestamp(float(value), timezone.utc).isoformat().replace("+00:00", "Z")
            run["startedAt"] = iso(started) if isinstance(started, (int, float)) else started
            try:
                run["updatedAt"] = iso(path.stat().st_mtime)
            except OSError:
                pass
            runs.append(run)
        return runs

    for run in source("autopilot", autopilot_runs):
        items = run.get("items") or []
        current = next((row for row in items if row.get("status") == "in_progress"), None)
        done = sum(row.get("status") == "completed" for row in items)
        activity = (current or {}).get("ask") or run.get("error") or (f"{done} of {len(items)} items done" if items else "Making the checklist")
        title = (run.get("label") or str(run.get("text") or "Autopilot").splitlines()[0])[:140]
        # A run still making its checklist ("planning") is working: the generic state map does not know the word.
        # Its own row, never merged into the chat it runs in: the chat row keeps the chat's actions,
        # this one carries the run's progress and its Stop.
        identity = "autopilot:" + run["runId"]
        row = rows[identity] = node(identity, "autopilot", title,
                                    {**run, "state": "working" if run.get("status") == "planning" else run.get("status"), "activity": activity, "usage": run.get("tokens")},
                                    run=run["runId"])
        session = run.get("sessionId") or None
        row["sessionId"] = session
        row["actions"]["chat"] = bool(session)
        row["isAgent"] = False  # the chat's agent is already counted; Autopilot is the work it was given
        if run.get("status") in {"planning", "running"}:
            row["actions"]["stop"] = {"kind": "autopilot", "id": run["runId"]}
        row["progress"] = {"done": done, "total": len(items)} if items else None

    # Routine (workflow) runs are long, unattended pipelines: a person who started one, scheduled one or gave one to
    # Night Shift must see it next to every other run, with the step it is on, a capacity wait, and its Stop.
    def routine_runs():
        from .neyvia_workflows import list_runs, _stranded
        runs = []
        for run in list_runs(service, limit=50):
            if not isinstance(run.get("runId"), str) or not isinstance(run.get("steps"), list):
                continue
            # A run whose thread died with the service still says "running" on disk; it is stopped until resumed.
            run["stranded"] = _stranded(service, run)
            runs.append(run)
        return runs

    for run in source("routines", routine_runs):
        steps = [step for step in run["steps"] if isinstance(step, dict)]
        current = next((step for step in steps if step.get("status") in {"running", "retrying"}), None)
        done = sum(step.get("status") in {"completed", "skipped"} for step in steps)
        status = run.get("status")
        if run["stranded"]:
            status, activity = "stopped", "Interrupted by a restart; Resume continues from the step that did not finish"
        elif status == "waiting_capacity":
            status, activity = "running", "Waiting for model capacity, then retrying " + str((current or {}).get("title") or "the step")
        elif status in {"queued", "running"}:
            activity = (current or {}).get("title") or ("Starting" if status == "queued" else f"{done} of {len(steps)} steps done")
        else:
            activity = run.get("error") or f"{done} of {len(steps)} steps done"
        identity = "routine:" + run["runId"]
        row = rows[identity] = node(identity, "routines", run.get("workflowTitle") or run.get("workflowId") or "Routine",
                                    {**run, "state": status, "activity": activity, "finishedAt": run.get("endedAt"),
                                     "usage": None}, run=run["runId"])
        row["sessionId"] = run.get("sessionId") or None
        row["actions"]["chat"] = bool(row["sessionId"])
        row["isAgent"] = False  # a routine is work given to tools and agents; its agent turns are counted where they run
        row["progress"] = {"done": done, "total": len(steps)} if steps else None
        row["tokens"] = (run.get("totals") or {}).get("tokens")
        if status in {"queued", "running"}:
            row["actions"]["stop"] = {"kind": "routine", "id": run["runId"]}

    # The apps' own background work (Unity and Roblox runs, scans, hidden editors, red-team runs), from app_desks.
    def app_jobs():
        from .app_desks import running_rows
        return running_rows(service.bus.root)

    for job in source("apps", app_jobs):
        identity = "app:" + job["id"]
        name = {"unity": "Unity", "roblox": "Roblox", "security": "Security tools", "decompile": "Reverse engineering"}.get(job["app"], job["app"])
        row = rows[identity] = node(identity, "apps", job["title"], {**job, "state": job["status"]}, app=name, run=job["id"])
        row["isAgent"] = False
        row["openTarget"] = {"kind": "app", "target": job["app"]}
        if job.get("stop"):
            row["actions"]["stop"] = job["stop"]

    def running_timers():
        from .neyvia_time_tools import call as time_call
        measured = now()  # the estimate counts down from this reading, not from when a cached copy is served
        return [{**timer, "measuredAt": measured} for timer in time_call(service, "timer.list", {"status": "running", "limit": 200}).get("timers", [])]

    from .agents_overview_work import eta_from_timer
    for timer in source("timers", running_timers):
        # An estimate linked to a chat on this list is that chat's ETA (remaining time, finish clock, revisions),
        # not a row of its own beside it; a timer with no chat here stays its own row.
        linked = "session:" + str(timer.get("sessionId") or "")
        if timer.get("sessionId") and linked in rows and not rows[linked].get("eta"):
            eta = eta_from_timer(timer, timer.get("measuredAt"))
            if eta:
                rows[linked]["eta"] = eta
                continue
        row = put("timer:" + str(timer["id"]), "timers", timer.get("label") or timer["id"],
                  {**timer, "state": "running", "activity": f"{timer.get('phase') or 'running'}"
                   + (f" · target {int(timer['targetSeconds'])}s" if timer.get("targetSeconds") else "")})
        row["isAgent"] = False
        row["actions"]["stop"] = {"kind": "timer", "id": timer["id"]}

    # Computer use: an agent driving an app on the agent desktop (neyvia_cua sessions, saved by their owner on every
    # change). Read from that record so this read never starts the driver; Stop is the session's own End.
    def computer_use():
        path = service.bus.root / ".neyvia" / "cua" / "sessions.json"
        if not path.is_file():
            return []
        recent = time.time() - 3600
        return [row for row in json.loads(path.read_text(encoding="utf-8")).get("sessions", [])
                if isinstance(row, dict) and row.get("id") and (row.get("status") != "ended" or (stamp(row.get("lastActionAt") or row.get("startedAt")) or 0) > recent)]

    for session in source("computer-use", computer_use):
        apps = ", ".join(sorted({str(grant.get("app")) for grant in session.get("allow") or [] if isinstance(grant, dict) and grant.get("app")})) or "an app"
        counts = session.get("counts") or {}
        if session.get("status") == "pending":
            status, activity = "waiting_approval", "Waiting for you to allow it to use " + apps
        elif session.get("status") == "ended":
            status, activity = "ended", f"Ended after {counts.get('agent', 0)} agent actions in {apps}"
        elif session.get("control") in {"owner", "paul"}:
            status = "paused"
            activity = "Paused: Neyvia restarted; give control back to continue in " + apps if session.get("pausedReason") == "backend_restarted" else "Paused: you have control of " + apps
        else:
            status, activity = "running", f"Using {apps} on the agent desktop · {counts.get('agent', 0)} actions so far"
        owner = session.get("owner") or {}
        identity = "cua:" + session["id"]
        row = rows[identity] = node(identity, "computer-use", owner.get("title") or "Computer use", {**session, "state": status, "activity": activity,
                                    "lastActivityAt": session.get("lastActionAt"), "finishedAt": session.get("lastActionAt")}, app=owner.get("app") or "neyvia",
                                    run=session["id"])
        row["isAgent"] = False  # the agent driving it is already counted with its chat
        if session.get("status") != "ended":
            row["actions"]["stop"] = {"kind": "cua", "id": session["id"]}
