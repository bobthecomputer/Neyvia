"""The morning recap: what happened while the owner was away, built only from saved receipts.

``build`` folds the Night Shift database (nights, attempts, tasks, missions, evidence), the suggestions store
(taken, held by LAYA, given, newly proposed), the RSI loop's ledger (promoted, held, rolled back) and each run's
saved transcript (the agent's last message, the files it edited) into one readable structure, per mission and per
task, with its receipts: evidence type and path, contract receipts, run and session ids, elapsed time, tokens and
how often capacity got in the way. ``needsYou`` lists what waits for the owner (blocked, needs review with LAYA's
verdict and reason (nightshift_review), held at model capacity, waiting on Paul, LAYA holds, RSI candidates held).
Work LAYA accepted from a worker's report (no completion contract) is counted apart from contract-verified work.
``text`` is the same recap as Markdown for a chat or a file.

The recap is "unseen" when there is activity after the owner last marked it seen (``op: seen``, or the tool
``neyvia.nightshift.recap_seen``); the home screen shows it then, and ``seen`` says the owner has seen it all. Marking
it seen also keeps the latest night in memory (nightshift_memory). Nothing here changes a task, a suggestion or a run.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .nightshift import NOT_CHECKED, person_stopped
from .nightshift_resources import LIMIT_STOPS
from .nightshift_resume import retries_of
from .ui_command_bus import now

LAST_MESSAGE_CHARS = 400
MAX_FILES = 12
MAX_ITEMS = 200
_PATH_KEYS = ("file_path", "filePath", "path", "notebook_path", "target", "file")
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)
_EDIT_TOOLS = re.compile(r"(?:^|[._/])(?:edit|write|apply_patch|str_replace|multiedit|notebookedit|create_file|replace)", re.I)


def _timestamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _meta(service):
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS recap_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        return {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM recap_meta")}


def seen_at(service):
    return _meta(service).get("seenAt")


def mark_seen(service, at=None) -> dict:
    """The owner's Got it: the recap is seen up to ``at`` (default now; never later than now), persisted on the board.
    The latest night's recap is then kept in memory (nightshift_memory) so later chats recall it."""
    if at in (None, ""):
        at = now()
    else:
        try:
            parsed = _timestamp(at)
        except (TypeError, ValueError):
            raise ValueError("at must be an ISO timestamp such as the recap's until") from None
        at = _iso(min(parsed, datetime.now(timezone.utc)))
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS recap_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO recap_meta VALUES('seenAt', ?)", (at,))
    service.bus.emit("nightshift.recap.seen", {"seenAt": at})
    from .nightshift_memory import record_night
    return {"seenAt": at, "seen": True, "memory": record_night(service)}


# ---------------------------------------------------------------- receipts of one task

def _transcript(service, run_id):
    """The run's items (bounded), or [] when the broker cannot read them; the recap never fails on a lost chat."""
    try:
        run = service.broker.get_run(run_id)
        page = service.broker.read(run["sessionId"], limit=MAX_ITEMS)
        return run, [item for item in page.get("items", []) if (item.get("at") or "") >= (run.get("startedAt") or "")]
    except Exception:  # noqa: BLE001
        return None, []


def _args(data):
    raw = data.get("args") if data.get("args") is not None else data.get("input")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {"_text": raw}
    return raw if isinstance(raw, dict) else {}


def _files_and_last(items):
    files, last = [], ""
    for item in items:
        data = item.get("data") or {}
        if item.get("kind") == "assistant" and str(data.get("text") or "").strip():
            last = str(data["text"]).strip()
        if item.get("kind") != "tool":
            continue
        name = str(data.get("name") or data.get("tool") or "")
        args = _args(data)
        if name.endswith("tools_call") or name == "neyvia_native_call":
            inner = args.get("arguments") or args.get("arguments_json") or {}
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except ValueError:
                    inner = {}
            name, args = str(args.get("tool") or args.get("tool_id") or name), inner if isinstance(inner, dict) else {}
        if not _EDIT_TOOLS.search(name):
            continue
        for key in _PATH_KEYS:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                files.append(value.strip())
        text = args.get("patch") or args.get("input") or args.get("_text") or ""
        if isinstance(text, str):
            files.extend(match.strip() for match in _PATCH_FILE.findall(text))
    unique = list(dict.fromkeys(files))
    return unique[:MAX_FILES], len(unique), last[-LAST_MESSAGE_CHARS:] if last else ""


def _attempt_rows(service, task_ids):
    with service.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM attempts ORDER BY started")]
    return [row for row in rows if row["task"] in task_ids]


def _task_row(service, task, attempts, with_transcript=True) -> dict:
    mine = [row for row in attempts if row["task"] == task["id"]]
    tokens, elapsed, unknown = 0, 0.0, 0
    for row in mine:
        usage = json.loads(row["usage"]) if row.get("usage") else {}
        total = (usage or {}).get("totalTokens")
        if isinstance(total, int) and not isinstance(total, bool) and (usage or {}).get("reportedByTransport"):
            tokens += total
        else:
            unknown += 1
        elapsed += float(row.get("elapsed") or 0.0)
    evidence = task.get("evidence") or {}
    inner = evidence.get("evidence") if evidence.get("type") == "run" and isinstance(evidence.get("evidence"), dict) else evidence
    proof = {"type": inner.get("type"), "verified": bool(evidence.get("verified")),
             **{key: inner[key] for key in ("path", "hash", "receipt", "area", "contracts", "failedBefore", "runId", "sessionId",
                                            "decision", "confidence", "reason") if inner.get(key) is not None}}
    if evidence.get("type") == "run":
        proof.update(runId=evidence.get("runId"), sessionId=evidence.get("sessionId"))
        if evidence.get("verifiedBy"):
            proof["verifiedBy"] = evidence["verifiedBy"]  # "laya": LAYA accepted the worker's report (no completion contract)
    laya = task.get("laya") if isinstance(task.get("laya"), dict) else None
    row = {"id": task["id"], "title": task.get("title") or task["id"], "status": task["status"], "reason": task.get("reason"),
           "harness": task.get("harness"), "model": task.get("model"), "owner": task.get("owner"), "folder": task.get("folder"),
           "missionId": task.get("missionId"), "runId": task.get("runId"), "updatedAt": task.get("updatedAt"),
           "attempts": len(mine), "elapsedSeconds": round(elapsed, 1), "tokens": tokens, "tokensUnknownRuns": unknown,
           "capacityRetries": retries_of(task), "capacityHeld": bool((task.get("resume") or {}).get("held")) and task["status"] == "blocked",
           "laya": {key: laya.get(key) for key in ("decision", "why", "reason", "confidence", "advisory", "at")} if laya else None,
           "evidence": proof if evidence else None, "files": [], "filesTotal": 0, "lastMessage": "", "sessionId": None}
    if with_transcript and task.get("runId"):
        run, items = _transcript(service, task["runId"])
        if run:
            row["sessionId"] = run.get("sessionId")
            row["files"], row["filesTotal"], row["lastMessage"] = _files_and_last(items)
    return row


# ---------------------------------------------------------------- the recap

def _window(service, body):
    """Since the owner last saw the recap, or since the latest night with activity; until now."""
    explicit = body.get("since")
    seen = seen_at(service)
    with service.connect() as db:
        nights = [dict(row) for row in db.execute("SELECT * FROM night_periods ORDER BY started")]
        latest = db.execute("SELECT night_id, MIN(started) AS first FROM attempts WHERE night_id IS NOT NULL GROUP BY night_id ORDER BY first DESC LIMIT 1").fetchone()
    if body.get("nightId"):
        night = next((row for row in nights if row["night_id"] == body["nightId"]), None)
        if not night:
            raise ValueError("Unknown night")
        since = night["started"]
    elif isinstance(explicit, str) and explicit:
        since = _iso(_timestamp(explicit))
    elif body.get("scope") == "latest-night" and latest and latest["first"]:  # the owner reopens the recap after Got it
        since = min(latest["first"], next((row["started"] for row in nights if row["night_id"] == latest["night_id"]), latest["first"]))
    elif seen:
        since = seen
    elif latest and latest["first"]:
        since = min(latest["first"], next((row["started"] for row in nights if row["night_id"] == latest["night_id"]), latest["first"]))
    else:
        since = _iso(datetime.now(timezone.utc) - timedelta(hours=24))
    return since, now(), nights, seen


def build(service, body=None) -> dict:
    body = body if isinstance(body, dict) else {}
    since, until, nights, seen = _window(service, body)
    with_transcript = body.get("transcripts", True) is not False
    with service.connect() as db:
        attempts = [dict(row) for row in db.execute("SELECT * FROM attempts ORDER BY started")]
    in_window = [row for row in attempts if (row.get("started") or "") >= since or (row.get("finished") or "") >= since]
    tasks = service.tasks()
    touched = {row["task"] for row in in_window}
    active_ids = {task["id"] for task in tasks if task["status"] in {"running", "needs_review", "blocked", "waiting", "done"}
                  and (task.get("updatedAt") or "") >= since and (task.get("runId") or task["id"] in touched or task["status"] in {"needs_review", "blocked"})}
    selected = [task for task in tasks if task["id"] in touched | active_ids]
    rows = [_task_row(service, task, in_window, with_transcript) for task in selected]
    from .neyvia_missions import acceptance, records
    missions = []
    for mission in records(service):
        mine = [row for row in rows if row["missionId"] == mission["id"]]
        if not mine:
            continue
        try:  # the verifier's own verdict on the mission (accepted, or needs the owner with its reason)
            verdict, verification = acceptance(service, mission, [task for task in tasks if task.get("missionId") == mission["id"]])
        except Exception as exc:  # noqa: BLE001 - a broker hiccup must not hide the night
            verdict, verification = "unknown", {"reason": type(exc).__name__}
        missions.append({"id": mission["id"], "goal": mission.get("goal"), "status": mission.get("status"), "folder": mission.get("folder"),
                         "budget": mission.get("budget"), "tasks": mine, "acceptance": verdict,
                         "verificationReason": (verification or {}).get("reason"),
                         "counts": {state: sum(row["status"] == state for row in mine) for state in ("done", "running", "blocked", "needs_review", "waiting")}})
    standalone = [row for row in rows if not row["missionId"]]

    # nights in the window, with the ledger's measured usage for the active one
    night_rows = []
    for night in nights:
        mine = [row for row in in_window if row.get("night_id") == night["night_id"]]
        if not mine and (not night["active"] or night["started"] > until or since > until):
            continue
        finished = [row["finished"] for row in mine if row.get("finished")]
        night_rows.append({"nightId": night["night_id"], "startedAt": night["started"], "active": bool(night["active"]),
                           "attempts": len(mine), "firstActivity": min((row["started"] for row in mine), default=None),
                           "lastActivity": max(finished, default=None), "running": sum(1 for row in mine if not row.get("finished"))})
    from .nightshift_ledger import summary as ledger_summary
    usage = ledger_summary(service)

    # suggestions: what Night Shift took on its own (with LAYA's word), what LAYA held, what the owner gave, what is new
    from . import neyvia_suggest as s
    taken, held, given, proposed = [], [], [], []
    for row in s.suggestions(service.root, statuses=("taken", "open", "given"), limit=200):
        brief = {"id": row["id"], "title": row.get("title"), "why": row.get("why"), "project": row.get("project"),
                 "source": row.get("source"), "updatedAt": row.get("updatedAt"), "autoEligible": row.get("autoEligible")}
        if row["status"] == "taken" and (row.get("takenAt") or "") >= since:
            task = service.get(row.get("taskId") or "")
            taken.append({**brief, "takenBy": row.get("takenBy"), "laya": row.get("laya"), "taskId": row.get("taskId"),
                          "taskStatus": task["status"] if task else None, "taskReason": task.get("reason") if task else None})
        elif row["status"] == "open" and row.get("layaHold"):
            held.append({**brief, "layaHold": row["layaHold"]})
        elif row["status"] == "given":
            given.append({**brief, "nightShiftError": row.get("nightShiftError"), "givenAt": row.get("givenAt")})
        elif row["status"] == "open" and (row.get("createdAt") or "") >= since:
            proposed.append(brief)

    rsi = {"promoted": [], "held": [], "rolledBack": [], "building": [], "available": False}
    try:
        from .rsi_loop import recap_rows
        rsi = {**recap_rows(service.root, since), "available": True}
    except Exception as exc:  # noqa: BLE001 - the loop's ledger is optional for the recap
        rsi["error"] = type(exc).__name__

    needs = []
    for row in rows:
        if row["status"] == "needs_review":
            needs.append({"kind": "review", "id": row["id"], "title": row["title"], "why": row.get("reason") or "Completion evidence was not accepted",
                          "laya": row.get("laya"), "action": "board"})
        elif row["status"] == "blocked" and row.get("capacityHeld"):
            needs.append({"kind": "capacity", "id": row["id"], "title": row["title"], "why": row.get("reason") or "Held at model capacity", "action": "board"})
        elif row["status"] == "blocked" and not person_stopped(row):
            needs.append({"kind": "blocked", "id": row["id"], "title": row["title"], "why": row.get("reason") or "Blocked", "action": "board"})
        elif row["status"] == "waiting" and row.get("owner") == "Owner":
            needs.append({"kind": "yours", "id": row["id"], "title": row["title"], "why": "Waiting on you", "action": "board"})
    for mission in missions:
        if mission["acceptance"] == "needs_owner" and mission.get("status") != "stopped":
            needs.append({"kind": "mission", "id": mission["id"], "title": mission.get("goal"),
                          "why": mission.get("verificationReason") or "The verifier did not report a pass", "action": "mission"})
    for row in held:
        needs.append({"kind": "held", "id": row["id"], "title": row["title"], "why": (row["layaHold"] or {}).get("label") or "Held by LAYA", "action": "suggestion"})
    for row in rsi.get("held") or []:
        needs.append({"kind": "candidate", "id": row.get("id"), "title": row.get("title") or row.get("id"), "why": row.get("reason") or "A candidate waits for your keep or roll back", "action": "rsi",
                      "state": row.get("state")})  # held can be kept; failed only declined
    done = [row for row in rows if row["status"] == "done"]
    by_laya = [row for row in done if (row.get("evidence") or {}).get("verifiedBy") == "laya"]
    counts = {"tasks": len(rows), "done": len(done),
              "verified": sum(1 for row in done if (row.get("evidence") or {}).get("verified") and row not in by_laya),
              "layaAccepted": len(by_laya), "layaReviewed": sum(1 for row in rows if row["status"] == "needs_review" and row.get("laya")),
              "capacityHeld": sum(1 for row in rows if row.get("capacityHeld")),
              "running": sum(1 for row in rows if row["status"] == "running"), "blocked": sum(1 for row in rows if row["status"] == "blocked"),
              "needsReview": sum(1 for row in rows if row["status"] == "needs_review"), "attempts": len(in_window),
              "capacityRetries": sum(row["capacityRetries"] for row in rows), "missions": len(missions),
              "suggestionsTaken": len(taken), "suggestionsHeld": len(held), "needsYou": len(needs),
              "rsiPromoted": len(rsi.get("promoted") or []), "rsiRolledBack": len(rsi.get("rolledBack") or [])}
    last_activity = max([row.get("finished") or row.get("started") or "" for row in in_window] + [row.get("updatedAt") or "" for row in rows]
                        + [row.get("updatedAt") or "" for row in taken + held] + [str(row.get("at") or "") for row in (rsi.get("promoted") or []) + (rsi.get("rolledBack") or [])], default="")
    activity = bool(in_window or rows or taken or held or rsi.get("promoted") or rsi.get("rolledBack"))
    unseen = activity and (not seen or last_activity > seen)
    recap = {"schema": "neyvia.nightshift.recap.v1", "since": since, "until": until, "seenAt": seen,
             "unseen": unseen, "seen": bool(seen) and not unseen, "lastActivity": last_activity or None,
             "nights": night_rows, "missions": missions, "tasks": standalone, "suggestions": {"taken": taken, "held": held, "given": given, "proposed": proposed},
             "rsi": rsi, "needsYou": needs, "counts": counts,
             "usage": {"reportedTokens": usage["usage"]["reportedTokens"], "inputTokens": usage["usage"]["inputTokens"],
                       "outputTokens": usage["usage"]["outputTokens"], "cachedInputTokens": usage["usage"]["cachedInputTokens"],
                       "elapsedSeconds": usage["elapsedSeconds"], "unknownRuns": usage["usage"]["unknownRuns"]},
             "scope": "Saved background work receipts, suggestion and RSI ledgers and each run's own transcript; no model wrote this"}
    try:
        recap["limits"] = ledger_limits(service, since, until)
    except Exception as exc:  # noqa: BLE001 - shown as unknown, never as no use
        recap["limits"] = {"windows": [], "marks": 0, "unknownReadings": 0, "error": type(exc).__name__}
    waits = {}
    resources = getattr(service, "resources", None)
    if resources is not None:
        for row in resources.waits(since=since):
            waits.setdefault(row["task"], []).append({key: row[key] for key in ("kind", "reason", "since", "until", "seconds")})
    for row in [*standalone, *(task for mission in missions for task in mission["tasks"])]:
        row["waits"] = waits.get(row["id"], [])
        row["waitedSeconds"] = sum(item["seconds"] for item in row["waits"])
    recap["review"] = review(recap)
    recap["text"] = markdown(recap)
    return recap


def ledger_limits(service, since, until):
    from .nightshift_ledger import limits_used
    return limits_used(service, since, until)


def review(recap) -> dict:
    """The night as one handoff: done (with its proof), not done (with why), risks, and the plan limits it used."""
    rows = [*recap["tasks"], *(task for mission in recap["missions"] for task in mission["tasks"])]
    done = [{"id": row["id"], "title": row["title"], "sessionId": row.get("sessionId"),
             "proof": _proof_words(row.get("evidence")), "verifiedBy": (row.get("evidence") or {}).get("verifiedBy")}
            for row in rows if row["status"] == "done"]
    unchecked = [row for row in rows if row["status"] == "needs_review" and row.get("reason") == NOT_CHECKED]  # it ran to its end
    done += [{"id": row["id"], "title": row["title"], "sessionId": row.get("sessionId"),
              "proof": NOT_CHECKED.removeprefix("Finished. "), "verifiedBy": None} for row in unchecked]
    not_done = [{"id": row["id"], "title": row["title"], "status": row["status"], "sessionId": row.get("sessionId"),
                 "why": row.get("reason") or {"waiting": "Not started yet"}.get(row["status"], row["status"]),
                 "waitedSeconds": row.get("waitedSeconds", 0)}
                for row in rows if row["status"] not in {"done", "running"} and row not in unchecked]  # a running one is not left over; counts["running"] has it
    risks = []
    for row in rows:
        if row["status"] == "done" and (row.get("evidence") or {}).get("verifiedBy") == "laya":
            risks.append(f"{row['title']}: Neyvia read its report and accepted it, and nothing else checked it")
        if str(row.get("reason") or "").startswith(LIMIT_STOPS):
            risks.append(f"{row['title']}: {row['reason']}")
        if row.get("waitedSeconds", 0) >= 3600:
            longest = max(row["waits"], key=lambda item: item["seconds"])
            risks.append(f"{row['title']}: waited {_duration(row['waitedSeconds'])}, mostly: {longest['reason']}")
    limits = recap.get("limits") or {}
    used = []
    for window in limits.get("windows") or []:
        name = {"codex": "Codex", "claude-code": "Claude Code", "opencode": "OpenCode"}.get(window["app"], window["app"])
        label = {"five_hour": "5-hour", "seven_day": "weekly", "weekly": "weekly", "5h": "5-hour"}.get(window["window"], window.get("label") or window["window"])
        if window["usedPoints"] is not None:
            text = f"{name} {label}: {window['startPercent']}% -> {window['endPercent']}% ({window['usedPoints']:+} points)"
        elif window["resets"]:
            text = f"{name} {label}: reset during the night, now {window['endPercent']}%"
        else:
            continue  # nothing was measured, so there is nothing to say
        if window.get("fixture"):
            text += f" [scratch fixture: {window['fixture']}]"
            risks.append(f"{name} {label} figures came from a labelled scratch fixture, not the app")
        if window.get("stale"):
            text += " (last reading may be out of date)"
        used.append(text)
    return {"done": done, "notDone": not_done, "risks": list(dict.fromkeys(risks)), "limitsUsed": used}


def _proof_words(evidence) -> str:
    if not evidence:
        return "no evidence"
    kind = evidence.get("type") or "run"
    if kind == "contracts":
        return f"contracts {', '.join(evidence.get('contracts') or [])} passed" + (f" (receipt {evidence['receipt']})" if evidence.get("receipt") else "")
    if kind == "file":
        return f"file {evidence.get('path')} changed" + (" (checked)" if evidence.get("verified") else "")
    if evidence.get("verifiedBy") == "laya":
        return "LAYA accepted the report: " + str(evidence.get("reason") or "")[:160]
    if kind == "owner":
        return "you marked it done"
    return kind + (" (checked)" if evidence.get("verified") else " (not checked)")


# ---------------------------------------------------------------- the same recap as text

def _clock(value):
    try:
        return _timestamp(value).astimezone().strftime("%H:%M")
    except (ValueError, TypeError):
        return "?"


def _duration(seconds):
    seconds = int(seconds or 0)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def _tokens(value):
    value = int(value or 0)
    return f"{value / 1_000_000:.1f}M" if value >= 1_000_000 else f"{value // 1000}k" if value >= 1000 else str(value)


STATUS_WORD = {"done": "done", "running": "still running", "blocked": "blocked", "needs_review": "needs review", "waiting": "waiting"}


def _task_lines(row, indent="- "):
    evidence = row.get("evidence") or {}
    bits = [STATUS_WORD.get(row["status"], row["status"])]
    if evidence.get("type") == "laya":
        bits.append("no completion contract; LAYA accepted the worker's report against the brief"
                    + (f" ({evidence['confidence']:.2f})" if isinstance(evidence.get("confidence"), (int, float)) else ""))
    elif evidence.get("type") == "owner":
        bits.append("you marked it done")
    elif evidence.get("type"):
        where = evidence.get("path") or evidence.get("hash") or evidence.get("receipt") or (", ".join(evidence.get("contracts") or []) if evidence.get("contracts") else "")
        bits.append(("verified " if evidence.get("verified") else "") + str(evidence["type"]) + (" " + str(where) if where else ""))
        if evidence.get("failedBefore"):
            bits.append("failed before: " + ", ".join(evidence["failedBefore"]))
    if row["status"] in {"blocked", "needs_review", "waiting"} and row.get("reason"):
        bits.append(str(row["reason"]))
    meta = []
    if row.get("attempts"):
        meta.append(f"{row['attempts']} attempt{'s' if row['attempts'] != 1 else ''}")
    if row.get("elapsedSeconds"):
        meta.append(_duration(row["elapsedSeconds"]))
    if row.get("tokens"):
        meta.append(_tokens(row["tokens"]) + " tokens")
    if row.get("capacityRetries"):
        meta.append(f"{row['capacityRetries']} capacity retr{'ies' if row['capacityRetries'] != 1 else 'y'}")
    if row.get("harness"):
        meta.append(str(row["harness"]) + (" " + str(row["model"]) if row.get("model") else ""))
    lines = [indent + f"**{row['title']}** — " + "; ".join(bits) + ((" (" + ", ".join(meta) + ")") if meta else "")]
    if row.get("files"):
        more = f" (+{row['filesTotal'] - len(row['files'])} more)" if row.get("filesTotal", 0) > len(row["files"]) else ""
        lines.append("  " + indent.strip() + " files: " + ", ".join(row["files"]) + more)
    if row.get("lastMessage"):
        text = " ".join(str(row["lastMessage"]).split())
        lines.append("  " + indent.strip() + " agent: " + (text[:300] + ("…" if len(text) > 300 else "")))
    if row["status"] == "needs_review" and (row.get("laya") or {}).get("reason") and row["laya"]["reason"] not in str(row.get("reason") or ""):
        lines.append("  " + indent.strip() + " LAYA: " + str(row["laya"]["reason"]))
    for wait in row.get("waits") or []:  # why the scheduler held it, in its own words, with how long
        lines.append("  " + indent.strip() + f" waited {_duration(wait['seconds'])}: {wait['reason']}")
    if row.get("sessionId"):
        lines.append("  " + indent.strip() + " chat: " + str(row["sessionId"]))
    return lines


def markdown(recap) -> str:
    counts = recap["counts"]
    out = [f"# Night recap — {_clock(recap['since'])} to {_clock(recap['until'])}", ""]
    head = [f"{counts['done']} done ({counts['verified']} with verified evidence"
            + (f", {counts['layaAccepted']} accepted by LAYA from the worker's report" if counts.get("layaAccepted") else "") + ")"]
    if counts["running"]:
        head.append(f"{counts['running']} still running")
    if counts["blocked"]:
        head.append(f"{counts['blocked']} blocked")
    if counts["needsReview"]:
        head.append(f"{counts['needsReview']} need review")
    if counts["capacityRetries"]:
        head.append(f"{counts['capacityRetries']} capacity retries")
    usage = recap.get("usage") or {}
    head.append(f"{_tokens(usage.get('reportedTokens'))} tokens with cache reads, {_duration(usage.get('elapsedSeconds'))} of agent time this night")
    out.append("; ".join(head) + ".")
    if recap.get("nights"):
        out += ["", "## Nights"]
        for night in recap["nights"]:
            out.append(f"- {night['nightId']}: {night['attempts']} attempt{'s' if night['attempts'] != 1 else ''}, "
                       f"{_clock(night['firstActivity'])} to {_clock(night['lastActivity'])}")
    if not counts["tasks"] and not recap["suggestions"]["taken"] and not recap["suggestions"]["held"]:
        out.append("Nothing ran in this window.")
    groups = {}
    for mission in recap.get("missions") or []:  # rounds of one mission share a goal: one heading, one block per round
        groups.setdefault(str(mission.get("goal") or mission["id"]), []).append(mission)
    for goal, rounds in groups.items():
        total = {key: sum(mission["counts"][key] for mission in rounds) for key in ("done", "blocked", "needs_review", "waiting")}
        out += ["", f"## Mission: {goal}" + (f" ({len(rounds)} rounds)" if len(rounds) > 1 else f" ({rounds[0].get('status')})"),
                f"{total['done']} done · {total['blocked']} blocked · {total['needs_review']} need review · {total['waiting']} waiting"]
        for mission in rounds:
            if len(rounds) > 1:
                out.append(f"### {mission['id']} ({mission.get('status')})")
            for row in mission["tasks"]:
                out += _task_lines(row)
    if recap.get("tasks"):
        out += ["", "## Tasks"]
        for row in recap["tasks"]:
            out += _task_lines(row)
    suggestions = recap.get("suggestions") or {}
    if suggestions.get("taken") or suggestions.get("held") or suggestions.get("given"):
        out += ["", "## Suggestions"]
        for row in suggestions.get("taken") or []:
            verdict = (row.get("laya") or {})
            out.append(f"- took **{row['title']}** " + ("on its own (LAYA " + str(verdict.get("decision") or "?") + (f", {verdict['confidence']:.2f}" if isinstance(verdict.get("confidence"), (int, float)) else "") + ")" if row.get("takenBy") == "auto" else "(you gave it)")
                       + f" → task {row.get('taskStatus') or 'gone'}" + (f": {row['taskReason']}" if row.get("taskReason") else ""))
        for row in suggestions.get("held") or []:
            hold = row.get("layaHold") or {}
            out.append(f"- held **{row['title']}**: {hold.get('label') or 'held by LAYA'} ({_clock(hold.get('at'))})")
        for row in suggestions.get("given") or []:
            out.append(f"- given, not taken yet: **{row['title']}**" + (f" — {row['nightShiftError']}" if row.get("nightShiftError") else ""))
    rsi = recap.get("rsi") or {}
    if rsi.get("promoted") or rsi.get("held") or rsi.get("rolledBack") or rsi.get("building"):
        out += ["", "## Self-improvement loop"]
        for key, word in (("promoted", "promoted"), ("rolledBack", "rolled back"), ("held", "held"), ("building", "building")):
            for row in rsi.get(key) or []:
                out.append(f"- {word}: **{row.get('title') or row.get('id')}**" + (f" — {row['reason']}" if row.get("reason") else "")
                           + (f" ({', '.join(row['contracts'])})" if row.get("contracts") else ""))
    if recap.get("needsYou"):
        out += ["", "## Needs you"]
        for row in recap["needsYou"]:
            laya = (row.get("laya") or {}).get("reason")
            out.append(f"- {row['title']}: {row['why']}" + (f" — LAYA: {laya}" if laya and laya not in str(row["why"]) else ""))
    review = recap.get("review")
    if review:
        if review["limitsUsed"]:
            out += ["", "## Plan limits used"] + ["- " + line for line in review["limitsUsed"]]
        if review["notDone"]:
            out += ["", "## Not done"] + [f"- **{row['title']}** ({row['status']}): {row['why']}"
                                          + (f" — waited {_duration(row['waitedSeconds'])}" if row.get("waitedSeconds") else "") for row in review["notDone"]]
        if review["risks"]:
            out += ["", "## Risks"] + ["- " + line for line in review["risks"]]
    out += ["", f"_{recap.get('scope')}_"]
    return "\n".join(out)


# ---------------------------------------------------------------- entry point

def _a_tasks_chat(service, session_id, rows) -> bool:
    """This chat was started for one of these tasks (a task that went on in one of the person's own chats does not count)."""
    for task in (service.get(row["id"]) for row in rows if row.get("runId")):
        if not task or (task.get("continueChat") or {}).get("sessionId"):
            continue
        try:
            if service.broker.get_run(task["runId"]).get("sessionId") == session_id:
                return True
        except Exception:  # noqa: BLE001 - a run that is gone has no chat to compare
            continue
    return False


def chat_card(service, session_id) -> dict:
    """The morning review card for one chat (idea 23): shown in the owner's main chat, and in any chat whose project a
    night task worked in, once the work has ended and has something the owner has not seen. A task's own chat shows its
    work itself, so it gets no card. Built from the same saved receipts as the recap; Got it on the card is the recap's
    seen mark. Off: NEYVIA_REVIEW_IN_CHAT=0."""
    from .chat_work_team import switch
    if str(switch("NEYVIA_REVIEW_IN_CHAT", "1")).strip().lower() in {"0", "off", "false", "no"}:
        return {"show": False, "why": "switched off (NEYVIA_REVIEW_IN_CHAT=0)"}
    recap = build(service, {"transcripts": False})
    rows = [*recap["tasks"], *(task for mission in recap["missions"] for task in mission["tasks"])]
    if not recap["unseen"] or not rows:
        return {"show": False, "why": "nothing new from background work"}
    if any(row["status"] == "running" for row in rows):
        return {"show": False, "why": "background work is still going on"}
    from . import main_chat
    from .nightshift import folder_lock_key
    session_id = str(session_id or "")
    main = bool(session_id) and main_chat.is_main(service.root, session_id)
    here = False
    if not main and session_id:
        try:
            cwd = getattr(service.broker.find_summary(session_id, refresh=False), "cwd", None)
        except Exception:  # noqa: BLE001 - an unknown chat shows no card
            cwd = None
        if cwd:
            key = folder_lock_key(cwd)
            here = any(row.get("folder") and folder_lock_key(row["folder"]) == key for row in rows)
    if not (main or here):
        return {"show": False, "why": "no night task worked in this chat's project"}
    if not main and _a_tasks_chat(service, session_id, rows):
        return {"show": False, "why": "this is the chat of one of the tasks"}
    waiting = sum(1 for row in rows if row["status"] == "waiting")  # these are in review["notDone"] too
    return {"show": True, "where": "main chat" if main else "this project", "review": recap["review"], "counts": recap["counts"],
            "since": recap["since"], "until": recap["until"], "lastActivity": recap["lastActivity"], "running": 0, "waiting": waiting,
            "finished": not waiting, "nights": recap["nights"]}


def request(service, body) -> dict:
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "read")
    if op == "read":
        return build(service, body)
    if op == "chat":
        return chat_card(service, body.get("sessionId"))
    if op == "seen":
        return mark_seen(service, body.get("at"))
    if op == "text":
        return {"text": build(service, body)["text"]}
    if op == "remember":  # keep the latest night's recap in memory now (it is also kept when the night goes quiet and on Got it)
        from .nightshift_memory import record_night
        return record_night(service)
    raise ValueError("Use op read, chat, text, seen or remember")
