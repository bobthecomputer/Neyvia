"""Read-only task progress shared by the dashboard, overview and chat roster."""
from __future__ import annotations

import json


STATUS = {"completed": "done", "ok": "done", "failed": "error", "cancelled": "interrupted",
          "stopped": "interrupted", "working": "running", "waiting_input": "blocked", "waiting_approval": "blocked",
          "needs_attention": "blocked", "resume_pending": "waiting", "pending": "waiting", "queued": "waiting",
          "ended": "interrupted", "errored": "error", "started": "running", "starting": "running", "finished": "done"}


def delegated_roster(broker, parent_id):
    """Workers started by the main-chat work owner; do not start or control it."""
    from .ui_command_bus import bus_for
    from .connected_run_view import APP_LABEL
    bus = bus_for(broker.root)
    with bus.connect() as db:
        saved = db.execute("SELECT value FROM state WHERE key LIKE 'chat-work:%' AND json_extract(value,'$.mainChatId')=?",
                           (parent_id,)).fetchall()
    rows = []
    for (value,) in saved:
        work = json.loads(value)
        for worker in work.get("workers") or []:
            child = worker.get("sessionId")
            run, error = {}, ""
            if worker.get("runId"):
                try:
                    run = broker.get_run(worker["runId"])
                except Exception as exc:
                    error = "Run record unavailable: " + str(exc)[:160]
            child = child or (run or {}).get("sessionId")
            status = (run or {}).get("state") or worker.get("status") or "unknown"
            rows.append({"id": f"work:{work['id']}:{worker['id']}", "workId": work["id"], "source": "main-chat-work",
                         "title": str(worker.get("task") or worker.get("role") or "Delegated task").splitlines()[0][:160],
                         "app": worker.get("app") or "neyvia", "harness": APP_LABEL.get(worker.get("app"), worker.get("app") or "Neyvia"),
                         "status": STATUS.get(status, status), "childId": child, "readable": bool(child),
                         "toolId": None, "threadId": None, "parentAgent": None, "model": worker.get("model"),
                         "startedAt": (run or {}).get("startedAt"), "endedAt": (run or {}).get("finishedAt"),
                         "lastAt": (run or {}).get("updatedAt"), "lastActiveAt": (run or {}).get("updatedAt"),
                         "lastAction": "", "lastOutput": worker.get("summary") or "", "toolCount": None,
                         "brief": worker.get("task") or "", "sawStart": bool((run or {}).get("startedAt")),
                         "readError": error,
                         "blocker": (run or {}).get("error") or (worker.get("summary") if STATUS.get(status, status) == "blocked" else "")})
    from .neyvia_helpers import roster as helper_roster  # helpers it started with neyvia.helper.start, and CLIs linked by lineage
    try:
        rows += helper_roster(broker, parent_id)
    except Exception:  # noqa: BLE001 - a helper record never breaks the chat's run view
        pass
    return rows


def child_progress(items, session, plan):
    from .connected_run_view import progress_points, _epoch
    session = session or {}
    stamps = [item.get("at") for item in items if item.get("at") and item.get("kind") != "user"]
    if (plan or {}).get("updatedAt"):
        stamps.append(plan["updatedAt"])
    result = {"plan": plan, "progress": progress_points(items, plan),
              "lastActiveAt": max(stamps, key=lambda value: _epoch(value) or 0) if stamps else None}
    status = session.get("status")
    if status:
        result["sessionStatus"] = status
    if status in ("waiting_input", "waiting_approval", "blocked"):
        waiting = next((item for item in reversed(items) if item.get("kind") in ("question", "approval")), None)
        data = (waiting or {}).get("data") or {}
        result["blocker"] = str(data.get("title") or data.get("question") or "Waiting for your answer")[:400]
    return result


def task_progress(broker, parent_id, items, app):
    from .connected_run_view import _cached
    return _cached(f"task-progress:{id(broker)}:{parent_id}", 4, lambda: _task_progress(broker, parent_id, items, app))


def _task_progress(broker, parent_id, items, app):
    """No image scanning or provider execution; read each child's own persisted checklist."""
    from .connected_run_view import roster, _child_items, _action_of, _history, MAX_PARENT_ITEMS
    # A still-working child may have been spawned far above the parent's tail.
    # Share the run view's progressive history rather than silently losing it.
    history, _, parent_coverage = _history(broker, parent_id, MAX_PARENT_ITEMS)
    rows = roster(history, parent_id=parent_id, app=app)
    known = {row.get("childId") for row in rows if row.get("childId")}
    rows += [row for row in delegated_roster(broker, parent_id) if not row.get("childId") or row["childId"] not in known]
    queue, rows, seen = list(rows), [], {parent_id}
    while queue:
        row = queue.pop(0)
        identity = row.get("childId") or row["id"]
        if identity in seen:
            continue
        seen.add(identity)
        rows.append(row)
        row["parentCoverage"] = parent_coverage
        if not row.get("readable"):
            continue
        try:
            own, session, plan, coverage = _child_items(broker, parent_id, row)
            row.update(child_progress(own, session, plan), coverage=coverage)
            if row["status"] not in ("done", "error", "interrupted") and row.get("sessionStatus"):
                row["status"] = STATUS.get(row["sessionStatus"], row["sessionStatus"])
            action = next((item for item in reversed(own) if item.get("kind") == "tool" and not (item.get("data") or {}).get("agentActivity")), None)
            row["lastAction"] = _action_of(action) if action else row.get("lastAction") or ""
            row["lastActionAt"] = (action or {}).get("at")
            row["lastActionRunning"] = row["status"] == "running" and ((action or {}).get("data") or {}).get("status") == "running"
            own_path = str(row.get("path") or "").rstrip("/")
            for child in roster(own, parent_id=row.get("childId") or parent_id, app=row.get("app") or app):
                if child.get("threadId") and not child.get("path") and not child.get("toolId"):
                    continue  # A lifecycle mention alone does not establish that this agent spawned it.
                if child.get("childId") in seen or (child.get("path") and (not own_path or not child["path"].startswith(own_path + "/"))):
                    continue
                queue.append({**child, "id": f"{row['id']}>{child['id']}", "parentAgent": row["id"]})
        except Exception as exc:
            row["readError"] = str(exc)[:200]
            if row["status"] == "running":
                row["status"] = "unknown"
    return rows
