"""Precise clocks and durable elapsed timers; timers never cancel agent work."""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

EPOCH = uuid.uuid4().hex
ESTIMATE_GUIDANCE = (
    "When you give the person a task-duration estimate, use neyvia.timer.start with a stable id, "
    "label, targetSeconds and this connected chat's chatId. Do not invent estimates for every step. "
    "Use timer.lap for meaningful milestones. At a reassessment, inspect real progress, explain a delay briefly "
    "and call timer.revise with remainingSeconds, reason and a stable revisionId, or timer.stop when finished. "
    "Expiry means review, not completion. Timers do not authorize new work or override Stop, pauses or approvals."
    " In CL use lasting timer facts for G (the linked sessionId or saved revisions), not a running-state "
    "goal that becomes false when you stop the timer. The action's effect observer still verifies each transition."
)
S = {"type": "string"}
PHASE = {"type": "string", "enum": ["planning", "execution", "verification", "review", "other"]}
PAGE = {"offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}
DEFINITIONS = [
    ("time.now", "Read precise UTC and local time without a model inference.", {}, []),
    ("time.budget", "Inspect deadline risk and verification reserve; advisory only, never stops required work.",
     {"deadlineAt": S, "estimatedNextSeconds": {"type": "number", "minimum": 0}, "verificationReserveSeconds": {"type": "number", "minimum": 0}, "optional": {"type": "boolean"}}, []),
    ("timer.start", "When giving a chat time estimate, start this persistent timer with chatId (the connected chat id) and targetSeconds. It appears in that chat and requests one reassessment at the estimate, without interrupting work or resuming Stop/paused tasks. Same ID replays identical intent; target is not completion.",
     {"id": S, "label": S, "phase": PHASE, "targetSeconds": {"type": "number", "exclusiveMinimum": 0}, "chatId": S}, ["id", "label"]),
    ("timer.revise", "Revise the remaining estimate after inspecting actual progress. Explain the cause in reason (1-200 characters); retains original estimate and prior revisions. A revision schedules one new reassessment.",
     {"id": S, "remainingSeconds": {"type": "number", "exclusiveMinimum": 0},
      "reason": {"type": "string", "minLength": 1, "maxLength": 200}, "revisionId": S}, ["id", "remainingSeconds", "reason", "revisionId"]),
    ("timer.read", "Read elapsed time and paged laps; monotonic while live, explicitly wall-clock estimated across restarts.", {"id": S, **PAGE}, ["id"]),
    ("timer.lap", "Record a named timing checkpoint exactly once per lapId; no model or CPU-time claim.", {"id": S, "lapId": S, "label": S, "phase": PHASE}, ["id", "lapId", "label"]),
    ("timer.stop", "Stop the elapsed timer; repeated stops return the saved measurement.", {"id": S}, ["id"]),
    ("timer.list", "Read a paged timer inventory without scanning provider transcripts.", {"status": {"type": "string", "enum": ["running", "stopped", "all"]}, "chatId": S, **PAGE}, []),
    ("schedule.after", "Schedule one follow-up in seconds, using the existing durable scheduler and exact requestId retries.",
     {"seconds": {"type": "number", "exclusiveMinimum": 0}, "prompt": S, "scope": {"type": "object", "x-empty-text-is-empty-object": True, "description": "Empty object means notification only. An empty text transport wrapper uses this same safe scope."}, "requestId": S}, ["seconds", "prompt", "scope", "requestId"]),
]


def stamp():
    return datetime.now(timezone.utc)


def positive(value):
    if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
        raise ValueError("Seconds must be finite and positive")
    return value


def identity(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("Use a stable nonempty ID of at most 160 characters")
    return value


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError(f"Use a timing label or reason of 1–200 characters (this one has {len(value) if isinstance(value, str) else 0})")
    return value


def measure(row, *, wall=None, monotonic=None):
    delta, recovered = 0, row.get("recovered", False)
    if row["status"] == "running":
        if row["epoch"] == EPOCH:
            delta = max(0, (time.monotonic() if monotonic is None else monotonic) - row["anchorMonotonic"])
        else:
            delta = ((wall or stamp()) - datetime.fromisoformat(row["anchorUtc"])).total_seconds()
            recovered = True
    elapsed = row["elapsedBase"] + max(0, delta)
    return {"elapsedSeconds": round(elapsed, 6), "clockBasis": "wall_clock_recovered_estimate" if recovered else "monotonic",
            "clockAnomaly": delta < 0 or row.get("clockAnomaly", False), "targetSeconds": row.get("targetSeconds"),
            "remainingSeconds": max(0, row["targetSeconds"] - elapsed) if row.get("targetSeconds") else None,
            "targetExceeded": elapsed > row["targetSeconds"] if row.get("targetSeconds") else False}


def view(row, args):
    offset, limit = args.get("offset", 0), args.get("limit", 20)
    laps = row["laps"]
    return {**{key: row.get(key) for key in ("id", "label", "phase", "status", "startedAt", "stoppedAt", "sessionId", "runId", "review", "originalTargetSeconds", "completion")}, **measure(row),
            **({"ownerChat": row["ownerChat"]} if row.get("ownerChat") else {}),
            "revisions": row.get("revisions", [])[-20:],
            "laps": laps[offset:offset + limit], "lapCount": len(laps), "nextOffset": offset + limit if len(laps) > offset + limit else None,
            "scope": "elapsed time, not CPU time or provider cost; target is advisory"}


def call(service, name, args):
    # Agent/MCP processes share the owner's durable service and scheduler. A
    # private in-process timer cannot wake the real chat after that process ends.
    if service.backend is None and os.environ.get("NEYVIA_QUESTION_ROOT"):
        from .connected_sessions.forward import forward_connected_command
        from pathlib import Path
        return forward_connected_command(Path(os.environ["NEYVIA_QUESTION_ROOT"]), "neyvia_time_tool_command",
                                         {"tool": name, "arguments": args})
    if name == "time.now":
        current = stamp()
        return {"ok": True, "utc": current.isoformat().replace("+00:00", "Z"), "unixSeconds": current.timestamp(),
                "timezone": "UTC", "local": current.astimezone().isoformat()}
    if name == "time.budget":
        if args.get("deadlineAt") and datetime.fromisoformat(args["deadlineAt"].replace("Z", "+00:00")).tzinfo is None:
            raise ValueError("deadlineAt requires an explicit timezone")
        from .crashproof import CrashProofStore
        return {"ok": True, **CrashProofStore(service.bus.root).time_snapshot(deadline_at=args.get("deadlineAt"),
                estimated_next_seconds=args.get("estimatedNextSeconds", 0), verification_reserve_seconds=args.get("verificationReserveSeconds", 0), optional=args.get("optional", False)),
                "advisory": True}
    if name == "schedule.after":
        seconds = positive(args["seconds"])
        from .follow_ups import find
        old = find(service.bus, identity(args["requestId"]))
        if old:
            if old.get("relativeSeconds") != seconds or any(old.get(key) != args[key] for key in ("scope", "prompt")):
                raise ValueError("requestId already represents a different follow-up")
            return {"ok": True, "schedule": old, "replayed": True}
        return service.schedule("schedule.create", {key: value for key, value in args.items() if key != "seconds"} |
                                {"when": (stamp() + timedelta(seconds=seconds)).isoformat(), "relativeSeconds": seconds})
    if name == "timer.list":
        status = args.get("status", "all")
        with service.bus.connect() as db:
            rows = db.execute("SELECT value FROM state WHERE key LIKE 'timer:%' AND (?='all' OR json_extract(value,'$.status')=?) "
                              "AND (? IS NULL OR json_extract(value,'$.sessionId')=?) ORDER BY rowid DESC LIMIT ? OFFSET ?",
                              (status, status, args.get("chatId"), args.get("chatId"), args.get("limit", 20) + 1, args.get("offset", 0))).fetchall()
        limit, offset = args.get("limit", 20), args.get("offset", 0)
        return {"ok": True, "timers": [view(json.loads(row[0]), {"limit": 1}) for row in rows[:limit]],
                "nextOffset": offset + limit if len(rows) > limit else None}
    key = "timer:" + identity(args["id"])
    row = service.bus.get(key)
    if name == "timer.start":
        intended = {"label": label(args["label"]), "phase": args.get("phase", "execution"), "targetSeconds": positive(args["targetSeconds"]) if args.get("targetSeconds") is not None else None,
                    "sessionId": str(args.get("chatId") or "").strip() or None}
        if row:
            if any((row.get("originalTargetSeconds", row.get(field)) if field == "targetSeconds" else row.get(field)) != value for field, value in intended.items()):
                raise ValueError("Timer ID already represents a different intent; use a new ID")
            return {"ok": True, "timer": view(row, {}), "replayed": True}
        current = stamp().isoformat()
        from .chat_reading import made_in
        owner = made_in(service.bus.root)
        row = {"id": args["id"], **intended, **({"ownerChat": owner} if owner else {}), "status": "running", "startedAt": current, "anchorUtc": current,
               "anchorMonotonic": time.monotonic(), "epoch": EPOCH, "elapsedBase": 0, "laps": [],
               "originalTargetSeconds": intended["targetSeconds"], "revisions": []}
        if row["sessionId"]:
            run = service.broker().latest_run(row["sessionId"])
            if run and run.get("state") in {"queued", "running"} and not run.get("delivery") and (run.get("waiting") or {}).get("reason") != "elsewhere":
                row.update(runId=run["runId"], review={"revision": 0, "status": "armed"})
            else:
                summary = service.broker().require_summary(row["sessionId"])
                from .timer_reassessment import outside_work, paused
                # A pack-linked outside chat counts as active while its reported work or a helper it started is.
                outside_active = outside_work(service, row["sessionId"]) == ""
                if (not outside_active and (summary.status != "working" or summary.live_owner not in {"app", "cli"})) or summary.archived or paused(service, {"app": summary.app, "sessionId": row["sessionId"]}):
                    raise ValueError("A linked estimate needs an active chat; waiting choices and stopped tasks are not resumed")
                # A completed message-delivery receipt is not the native app's model run.
                # Measure its observed work period without manufacturing a broker run or resuming it.
                row.update(externalBinding={"app": summary.app, "owner": summary.live_owner, "statusSince": summary.status_since},
                           review={"revision": 0, "status": "unavailable", "reason": "External work is measured; this app does not expose atomic same-turn steering, so no automatic message or resume is sent."})
    else:
        if not row:
            raise ValueError("Unknown timer")
        if name == "timer.read":
            return {"ok": True, "timer": view(row, args)}
        current, anchor = stamp(), time.monotonic()
        measured = measure(row, wall=current, monotonic=anchor)
        if name == "timer.revise":
            if row["status"] != "running":
                raise ValueError("A finished timer cannot be revised")
            revision_id = identity(args["revisionId"])
            reason = label(args["reason"])
            remaining = positive(args["remainingSeconds"])
            previous = next((entry for entry in row.get("revisions", []) if entry["id"] == revision_id), None)
            if previous:
                if previous["remainingSeconds"] != remaining or previous["reason"] != reason:
                    raise ValueError("revisionId already represents a different estimate")
                return {"ok": True, "timer": view(row, args), "replayed": True}
            if len(row.get("revisions", [])) >= 100:
                raise ValueError("Use a new timer after 100 revisions")
            row.setdefault("revisions", []).append({"id": revision_id, "at": current.isoformat(), "reason": reason,
                    "remainingSeconds": remaining, "elapsedSeconds": measured["elapsedSeconds"], "previousTargetSeconds": row.get("targetSeconds")})
            row["targetSeconds"] = measured["elapsedSeconds"] + remaining
            if row.get("sessionId"):
                row["review"] = {"revision": len(row["revisions"]), "status": "unavailable" if row.get("externalBinding") else "armed",
                                 **({"reason": "External work is measured without automatic steering or resume."} if row.get("externalBinding") else {})}
        elif name == "timer.lap":
            lap_id = identity(args["lapId"])
            previous = next((lap for lap in row["laps"] if lap["id"] == lap_id), None)
            intended = {"label": label(args["label"]), "phase": args.get("phase", row["phase"])}
            if previous:
                if any(previous[field] != value for field, value in intended.items()):
                    raise ValueError("lapId already represents a different checkpoint")
                return {"ok": True, "lap": previous, "replayed": True}
            if row["status"] != "running" or len(row["laps"]) >= 1000:
                raise ValueError("Laps require a running timer with fewer than 1,000 checkpoints; use a new timer for longer histories")
            last = row["laps"][-1]["elapsedSeconds"] if row["laps"] else 0
            lap = {"id": lap_id, **intended, **measured, "intervalSeconds": round(measured["elapsedSeconds"] - last, 6), "at": current.isoformat()}
            row["laps"].append(lap)
        elif name == "timer.stop":
            if row["status"] == "stopped":
                return {"ok": True, "timer": view(row, args), "replayed": True}
            row.update(status="stopped", stoppedAt=current.isoformat())
            row["completion"] = {"elapsedSeconds": measured["elapsedSeconds"], "varianceSeconds":
                    measured["elapsedSeconds"] - row["targetSeconds"] if row.get("targetSeconds") else None}
        else:
            raise ValueError("Unknown time tool")
        row.update(elapsedBase=measured["elapsedSeconds"], recovered=measured["clockBasis"] != "monotonic", clockAnomaly=measured["clockAnomaly"], anchorUtc=current.isoformat(), anchorMonotonic=anchor, epoch=EPOCH)
    service.bus.put(key, row)
    timer = view(row, args)
    event = service.bus.emit("timer.changed", {"timer": timer})
    service.start_timers()
    service.wake.set()
    return {"ok": True, "timer": timer, "event": event, **({"lap": lap} if name == "timer.lap" else {})}
