"""Persisted night periods and every harness attempt, including failed retries."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from .ui_command_bus import now

HARNESSES = ("codex", "claude-code", "neyvia", "opencode")


def timestamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def make_tables(db):
    columns = {row["name"] for row in db.execute("PRAGMA table_info(attempts)")}
    for key, kind in {"night_id": "TEXT", "harness": "TEXT", "started": "TEXT",
                      "finished": "TEXT", "elapsed": "REAL", "effective_limits": "TEXT"}.items():
        if key not in columns:
            db.execute(f"ALTER TABLE attempts ADD COLUMN {key} {kind}")
    db.execute("CREATE TABLE IF NOT EXISTS night_periods (night_id TEXT PRIMARY KEY, started TEXT NOT NULL, active INTEGER NOT NULL)")
    # The plan windows as read when a night begins and each attempt starts or ends: the recap's "limits used".
    db.execute("CREATE TABLE IF NOT EXISTS limit_marks (night_id TEXT NOT NULL, at TEXT NOT NULL, why TEXT NOT NULL, rows TEXT NOT NULL)")


def initialize(service):
    with service.lock:
        if getattr(service, "_night_ledger_ready", False):
            return
        with service.connect() as db:
            make_tables(db)
            period = db.execute("SELECT * FROM night_periods WHERE active=1").fetchone()
            if not period:
                identity, started = uuid.uuid4().hex, now()
                db.execute("INSERT INTO night_periods VALUES(?,?,1)", (identity, started))
            else:
                identity, started = period["night_id"], period["started"]
            # Older saved attempts remain accounted for; missing usage stays explicitly unknown.
            tasks = {task["id"]: task for task in service.tasks()}
            for row in db.execute("SELECT * FROM attempts WHERE night_id IS NULL").fetchall():
                task = tasks.get(row["task"], {})
                terminal = task.get("status") != "running" or task.get("runId") != row["run_id"]
                db.execute("UPDATE attempts SET night_id=?,harness=?,started=?,finished=?,elapsed=? WHERE run_id=?",
                           (identity, task.get("harness"), task.get("updatedAt") or started,
                            started if terminal else None, 0 if terminal else None, row["run_id"]))
        service._night_ledger_ready = True


def period(service):
    initialize(service)
    with service.connect() as db:
        row = db.execute("SELECT * FROM night_periods WHERE active=1").fetchone()
    return {"nightId": row["night_id"], "startedAt": row["started"]}


def mark_limits(service, why, night_id=None):
    """Save the plan windows as read now (with their read times); unreadable limits are saved as unknown."""
    try:
        from .connected_sessions.live_limits import service_for
        rows = [{key: row.get(key) for key in ("app", "window", "label", "usedPercent", "resetsAt", "at", "source", "stale", "fixture")}
                for row in service_for(service.broker.root).snapshot()["limits"]]
    except Exception as exc:  # noqa: BLE001 - a missing reading is recorded as such, never as zero use
        rows = [{"unknown": type(exc).__name__}]
    with service.connect() as db:
        db.execute("INSERT INTO limit_marks VALUES(?,?,?,?)", (night_id or period(service)["nightId"], now(), why, json.dumps(rows)))


def _reset_between(before, after):
    """The window reset between two readings: its reset time moved on by over an hour, or its use went down."""
    try:
        if before.get("resetsAt") and after.get("resetsAt") and (timestamp(after["resetsAt"]) - timestamp(before["resetsAt"])).total_seconds() > 3600:
            return True
    except ValueError:
        pass
    old, new = before.get("usedPercent"), after.get("usedPercent")
    return isinstance(old, (int, float)) and isinstance(new, (int, float)) and new < old - 0.5


def limits_used(service, since, until=None):
    """Per plan window: the first and last reading in the window, the points used and whether it reset in between."""
    initialize(service)
    with service.connect() as db:
        marks = [dict(row) for row in db.execute("SELECT * FROM limit_marks WHERE at >= ? AND at <= ? ORDER BY rowid",
                                                 (since or "", until or "9999"))]
    windows, unknown = {}, 0
    for mark in marks:
        for row in json.loads(mark["rows"]):
            if row.get("unknown") or not row.get("app"):
                unknown += 1
                continue
            entry = windows.setdefault((row["app"], row["window"]), {"app": row["app"], "window": row["window"], "label": row.get("label"),
                                                                    "first": row, "last": row, "resets": 0, "fixture": None})
            if _reset_between(entry["last"], row):
                entry["resets"] += 1
            entry["last"] = row
            entry["fixture"] = entry["fixture"] or row.get("fixture")
    result = []
    for entry in windows.values():
        start, end = entry["first"].get("usedPercent"), entry["last"].get("usedPercent")
        known = all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in (start, end))
        result.append({"app": entry["app"], "window": entry["window"], "label": entry["label"], "startPercent": start, "endPercent": end,
                       "usedPoints": round(end - start, 1) if known and not entry["resets"] else None, "resets": entry["resets"],
                       "from": entry["first"].get("at"), "to": entry["last"].get("at"), "resetsAt": entry["last"].get("resetsAt"),
                       "stale": bool(entry["last"].get("stale")), "fixture": entry["fixture"]})
    return {"windows": result, "marks": len(marks), "unknownReadings": unknown}


def refuse_while_running(service):
    if any(task["status"] == "running" for task in service.tasks()):
        raise ValueError("Stop or finish running tasks before starting a new night")


def begin(service):
    initialize(service)
    with service.lock:
        refuse_while_running(service)
        identity, started = uuid.uuid4().hex, now()
        with service.connect() as db:
            db.execute("UPDATE night_periods SET active=0 WHERE active=1")
            db.execute("INSERT INTO night_periods VALUES(?,?,1)", (identity, started))
        result = {"nightId": identity, "startedAt": started}
        mark_limits(service, "night began", identity)
        service.bus.emit("nightshift.night.started", result)
        from .mission_timeline import changed
        changed(service.root, "night:" + identity)
        resources = getattr(service, "resources", None)
        if resources:
            resources.refresh_timers()
        return result


def record(service, task, effective_limits=None):
    current = period(service)
    with service.lock, service.connect() as db:
        db.execute("INSERT OR IGNORE INTO attempts(run_id,task) VALUES(?,?)", (task["runId"], task["id"]))
        db.execute("UPDATE attempts SET night_id=COALESCE(night_id,?),harness=COALESCE(harness,?),"
                   "started=COALESCE(started,?),effective_limits=COALESCE(effective_limits,?) WHERE run_id=?",
                   (current["nightId"], task["harness"], now(), json.dumps(effective_limits or {}), task["runId"]))
    mark_limits(service, "started " + task["id"], current["nightId"])

    from .learning_results import advisory, decide, read
    advisory(decide, service.root, loop='nightshift', question=task.get('title') or task['id'],
           options=[{'harness': task['harness'], 'limits': effective_limits or {}}],
           chosen=task['harness'], source={'runId': task['runId']}, decision_id='nightshift:' + task['runId'])
    from .task_memory_maintenance import schedule
    schedule(service.root, 'recall')
    return {'learningResults': advisory(read, service.root, limit=10, default=[])}


def rename_run(service, old_id, new_id):
    if old_id != new_id:
        with service.connect() as db:
            db.execute("UPDATE attempts SET run_id=? WHERE run_id=?", (new_id, old_id))


def attempt(service, run_id):
    initialize(service)
    with service.connect() as db:
        row = db.execute("SELECT * FROM attempts WHERE run_id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def finish(service, task):
    """Capture transport usage before another task can consume the remaining budget."""
    initialize(service)
    with service.lock:
        row = attempt(service, task.get("runId"))
        if not row or row["finished"]:
            return
        try:
            run = service.broker.get_run(task["runId"])
        except Exception as exc:
            if getattr(exc, "code", None) != "run_not_found":
                raise
            run = {}
        if run.get("state") not in {None, "completed", "failed", "cancelled", "interrupted"}:
            raise ValueError("Cannot finish accounting for an active harness run")
        if run.get("neverSent"):
            # Its agent got nothing, so it used nothing and has no result. Kept, it would count as a run with unknown
            # tokens, and with a token limit no task of this agent would start again.
            with service.connect() as db:
                db.execute("DELETE FROM attempts WHERE run_id=?", (task["runId"],))
            return
        finished = now()
        elapsed = max(0.0, (timestamp(finished) - timestamp(row["started"])).total_seconds())
        # Prefer final transport usage; an absent final report may still have prior live usage.
        usage = run.get("usage") if run.get("usage") is not None else (json.loads(row["usage"]) if row["usage"] else None)
        with service.connect() as db:
            db.execute("UPDATE attempts SET finished=?,elapsed=?,usage=? WHERE run_id=? AND finished IS NULL",
                       (finished, elapsed, json.dumps(usage) if usage is not None else None, task["runId"]))
        mark_limits(service, "finished " + task["id"], row.get("night_id"))

        from .learning_results import advisory, decide, observe, read
        if not advisory(read, service.root, decision_id='nightshift:' + task['runId'], default=[]):
            advisory(decide, service.root, loop='nightshift', question=task.get('title') or task['id'], options=[],
                   chosen=task.get('harness'), source={'runId': task['runId'], 'startedAt': row['started'],
                   'optionsStatus': 'not recorded by the original attempt'}, decision_id='nightshift:' + task['runId'])
        advisory(observe, service.root, 'nightshift:' + task['runId'], 'completed' if run.get('state') == 'completed' else 'failed',
                {'runId': task['runId'], 'state': run.get('state'), 'usage': usage})


def _same_model(asked, ran):
    """An alias ("haiku") names the family of a full id ("claude-haiku-5-5")."""
    asked, ran = str(asked).casefold(), str(ran).casefold()
    return asked == ran or asked in ran.replace("_", "-").split("-")


def observe_model(service, task_id, expected_run=None):
    """After a run ends, keep the model that actually answered next to the one asked for.

    The app can answer with another model than the one Neyvia passed (Claude Code 2.1.295 runs a read-only plan-mode
    chat on Sonnet even when given --model haiku, measured 2 Nov), so the task says both and never only the request.
    Reads the chat's own transcript summary (model metadata only); stays silent when the chat cannot be read."""
    task = service.get(task_id)
    if not task or not task.get("runId") or (expected_run is not None and task["runId"] != expected_run):
        return None
    try:
        run = service.broker.get_run(task["runId"])
        summary = service.broker.find_summary(run["sessionId"], refresh=False)
    except Exception:  # noqa: BLE001 - an unreadable chat leaves the record as it was
        return None
    ran = getattr(summary, "model", None)
    if not ran:
        return None
    asked = task.get("model")
    note = None
    if asked and not _same_model(asked, ran):
        mode = task.get("permissionMode") or ""
        note = f"Asked for {asked}; {task.get('harness') or 'the app'} answered with {ran}" + (
            " (its plan mode)" if task.get("harness") == "claude-code" and mode == "plan" else "")
    with service.lock:
        current = service.get(task_id)
        if not current or current.get("runId") != task["runId"]:
            return None  # a retry/replacement started while the old transcript was being read
        body = {key: value for key, value in current.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
        body["ranModel"], body["modelNote"] = ran, note
        with service.connect() as db:
            db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), task_id))
    service.emit(task_id)
    return {"asked": asked, "ran": ran, "note": note}


def recover_claude_usage(service, row, usage):
    """Repair older terminal attempts from their exact saved session and turn window."""
    usage = usage if isinstance(usage, dict) else {}
    if row["harness"] != "claude-code" or not row["finished"]:
        return usage
    if usage.get("reportedByTransport") and all(isinstance(usage.get(key), int) for key in
                                                ("inputTokens", "outputTokens", "cachedInputTokens", "totalTokens")):
        return usage
    run = service.broker.store.load(row["run_id"])
    if not run or not all(run.get(key) for key in ("sessionId", "startedAt", "updatedAt")) or run.get("state") not in {"completed", "failed", "cancelled", "interrupted"}:
        return usage
    try:
        from .connected_sessions.claude_usage import ClaudeTranscriptUsage
        _, path = service.broker._adapter("claude-code")._locate(run["sessionId"])
        recovered = ClaudeTranscriptUsage(timestamp(run["startedAt"]), timestamp(run["updatedAt"])).poll(path)
    except (OSError, ValueError, RuntimeError):
        return usage  # The saved transcript may have been removed; never manufacture zero usage.
    if recovered is not None:
        with service.connect() as db:
            db.execute("UPDATE attempts SET usage=? WHERE run_id=? AND finished IS NOT NULL",
                       (json.dumps(recovered), row["run_id"]))
        return recovered
    return usage


def summary(service):
    current = period(service)
    current_time = datetime.now(timezone.utc)
    policy = service.resources.policy()
    rows_by_harness = {harness: {"reportedTokens": 0, "elapsedSeconds": 0.0,
                                "inputTokens": 0, "outputTokens": 0, "cachedInputTokens": 0, "tokenBreakdownUnknownRuns": 0,
                                "knownRuns": 0, "unknownRuns": 0, "unknownCompletedRuns": 0, "running": 0,
                                "maxTokens": (policy.get("perHarnessBudgets", {}).get(harness) or {}).get("maxTokens"),
                                "maxSeconds": (policy.get("perHarnessBudgets", {}).get(harness) or {}).get("maxSeconds")}
                       for harness in HARNESSES}
    with service.connect() as db:
        attempts = db.execute("SELECT * FROM attempts WHERE night_id=?", (current["nightId"],)).fetchall()
    known_attempts, unknown_attempts = [], []
    for row in attempts:
        harness = row["harness"]
        if harness not in rows_by_harness:
            continue
        target = rows_by_harness[harness]
        usage = recover_claude_usage(service, row, json.loads(row["usage"]) if row["usage"] else {})
        tokens = (usage or {}).get("totalTokens")
        known = isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0 and bool((usage or {}).get("reportedByTransport"))
        (known_attempts if known else unknown_attempts).append(row["run_id"])
        if known:
            target["reportedTokens"] += tokens
        # Input already includes cache writes and reads (model_usage receipts).
        # Keep budget totals unchanged; expose the Usage screen's separate counters.
        split = [(usage or {}).get(key) for key in ("inputTokens", "outputTokens", "cachedInputTokens")]
        if known and all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in split) and split[2] <= split[0]:
            for key, value in zip(("inputTokens", "outputTokens", "cachedInputTokens"), split):
                target[key] += value
        else:
            target["tokenBreakdownUnknownRuns"] += 1
        target["knownRuns" if known else "unknownRuns"] += 1
        if row["finished"]:
            if not known:
                target["unknownCompletedRuns"] += 1
            target["elapsedSeconds"] += row["elapsed"] or 0
        else:
            target["running"] += 1
            target["elapsedSeconds"] += max(0.0, (current_time - timestamp(row["started"])).total_seconds())
    for target in rows_by_harness.values():
        target["elapsedSeconds"] = round(target["elapsedSeconds"], 3)
    elapsed = round(sum(row["elapsedSeconds"] for row in rows_by_harness.values()), 3)
    from .learning_results import advisory, read
    return {"learningResults": advisory(read, service.root, limit=20, default=[]), "night": {**current, "elapsedSeconds": max(0.0, (current_time - timestamp(current["startedAt"])).total_seconds())},
            "perHarness": rows_by_harness, "elapsedSeconds": elapsed,
            "usage": {"reportedTokens": sum(row["reportedTokens"] for row in rows_by_harness.values()),
                      **{key: sum(row[key] for row in rows_by_harness.values())
                         for key in ("inputTokens", "outputTokens", "cachedInputTokens", "tokenBreakdownUnknownRuns")},
                      "knownRuns": sum(row["knownRuns"] for row in rows_by_harness.values()),
                      "unknownRuns": sum(row["unknownRuns"] for row in rows_by_harness.values()),
                      "attempts": len(attempts), "knownTasks": known_attempts,
                      "unknownTasks": unknown_attempts, "complete": not unknown_attempts, "cashCost": None}}
