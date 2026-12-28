"""One durable estimate review per revision, delivered to the same authorized chat."""
from __future__ import annotations

import json
import threading
from .neyvia_time_tools import EPOCH, measure, stamp, view

ACTIVE = {"queued", "running"}
PRESERVE = {"waiting_input", "waiting_approval", "cancelled"}


def paused(service, run):
    """Use the same durable chat lifecycle the sidebar uses; never undo a snooze."""
    if run.get("app") != "neyvia":
        return False
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(run["sessionId"])
    if not parsed:
        raise ValueError("Cannot verify this chat's lifecycle")
    row = service.backend.conversation_store.get_conversation(parsed[2], include_semantic=False)
    return bool(row.get("deletedAt") or row.get("archivedAt") or
                row.get("lifecycleState") in {"snoozed", "settled", "cancelled", "paused"})


OUTSIDE_SILENCE = 6 * 3600  # an outside chat that has not reported for this long has stopped, whatever it said last


def outside_work(service, session_id):
    """None for chats that are not linked through the Neyvia pack. For pack chats: "" while the reported work or a
    helper/linked chat it started is active, else the plain reason its estimate ends."""
    from datetime import datetime, timezone
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(session_id)
    if not parsed or parsed[0] != "neyvia" or not str(parsed[2]).startswith("mod_"):
        return None
    states = service.bus.get("harnessModSessions", {}) or {}
    own = states.get(parsed[2]) or {}
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(str(own.get("at")).replace("Z", "+00:00"))).total_seconds()
    except ValueError:
        age = OUTSIDE_SILENCE + 1
    if own.get("state") == "working" and age < OUTSIDE_SILENCE:
        return ""
    from .neyvia_helpers import DONE, helpers_of
    if any(record.get("status") not in DONE for record in helpers_of(service.bus.root, session_id)):
        return ""
    try:
        linked = service.broker()._adapter("neyvia")._query(
            "SELECT conversation_id FROM conversations WHERE deleted_at IS NULL AND conversation_id LIKE 'mod_%' "
            "AND json_extract(metadata_json, '$.parentSessionId') = ?", (session_id,))
    except Exception:  # noqa: BLE001 - no linked chats readable: judge by the chat's own reports
        linked = []
    if any((states.get(cid) or {}).get("state") == "working" for (cid,) in linked):
        return ""
    if own.get("state") == "working":
        return "No report from the outside chat for 6 hours"
    return "Outside chat reported an error" if own.get("state") == "error" else "Outside chat reported it finished"


def save(service, row):
    service.bus.put("timer:" + row["id"], row)
    service.bus.emit("timer.changed", {"timer": view(row, {})})


def finish(service, row, reason):
    elapsed = measure(row)
    row.update(status="stopped", stoppedAt=stamp().isoformat(), elapsedBase=elapsed["elapsedSeconds"])
    row["completion"] = {"reason": reason, "elapsedSeconds": elapsed["elapsedSeconds"],
                         "varianceSeconds": elapsed["elapsedSeconds"] - row["targetSeconds"] if row.get("targetSeconds") else None}
    save(service, row)


def deliver(service, timer_id, revision):
    """No workspace lock while the broker waits for an actual runtime ACK."""
    key = "timer:" + timer_id
    try:
        with service.lock:
            row = service.bus.get(key)
            if not row or row["status"] != "running" or row.get("review", {}).get("revision") != revision:
                return
        broker = service.broker()
        run = broker.latest_run(row["sessionId"])
        if not run or run["runId"] != row["runId"]:
            raise ValueError("The chat moved to another task; this estimate will not steer it")
        if paused(service, run):
            raise ValueError("The chat is paused, settled or archived; no automatic delivery")
        state = run["state"]
        if state in PRESERVE or state == "completed":
            with service.lock:
                fresh = service.bus.get(key)
                if fresh.get("review", {}).get("revision") == revision:
                    finish(service, fresh, "Agent turn finished" if state == "completed" else "Task stopped or waiting for you")
            return
        elapsed = measure(row)["elapsedSeconds"]
        message = (f"[Neyvia estimate review: {timer_id}, revision {revision}] Your estimate for {row['label']!r} was "
                   f"{row['targetSeconds']:.0f}s from the start; {elapsed:.0f}s have elapsed. Inspect actual task/tool progress. "
                   "Give a brief factual update: finished early, still working, blocked, or time lost; name the evidence and next action. "
                   f"If work remains, call neyvia.timer.revise(id={timer_id!r}, remainingSeconds=YOUR_ESTIMATE, "
                   "reason=EVIDENCE_BASED_CAUSE, revisionId=NEW_STABLE_ID). If finished, call neyvia.timer.stop. "
                   "An expired estimate is not completion. Continue only the already-authorized task; do not change permissions, "
                   "restart services, bypass checks or repeat completed actions. Keep the update concise.")
        if state in ACTIVE:
            if not run.get("canSteer"):
                raise ValueError("This active runtime does not support steering; no competing turn was started")
            receipt = broker.steer(run["runId"], message)
            delivery = (receipt.get("lastSteer") or {}).get("delivery", "accepted")
        elif state == "interrupted":
            # A timer is not authority to start another turn. Recovery must use
            # a separate admission that binds the original goal and reconciles effects.
            raise ValueError("Interrupted turn requires authorized recovery admission; estimate review did not resume it")
        else:
            raise ValueError("The chat is not in a resumable state")
        with service.lock:
            fresh = service.bus.get(key)
            if fresh and fresh["status"] == "running" and fresh.get("review", {}).get("revision") == revision:
                fresh["review"].update(status="requested", delivery=delivery, at=stamp().isoformat())
                save(service, fresh)
    except Exception as exc:
        with service.lock:
            fresh = service.bus.get(key)
            if fresh and fresh.get("review", {}).get("revision") == revision and fresh["status"] == "running":
                fresh["review"].update(status="unconfirmed", reason=str(exc)[:300], at=stamp().isoformat())
                save(service, fresh)
    finally:
        service._estimate_slots.release()
        service.wake.set()


def evaluate(service):
    """One existing scheduler tick; no model calls until a linked estimate is due."""
    with service.bus.connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'timer:%' AND json_extract(value,'$.status')='running'").fetchall()
    delay = None
    service._estimate_active = False
    for item in rows:
        row = json.loads(item[0])
        if not row.get("sessionId") or not row.get("targetSeconds"):
            continue
        service._estimate_active = True
        acquired = False
        with service.lock:
            row = service.bus.get("timer:" + row["id"])
            review = row.get("review") or {}
            if row["status"] != "running":
                continue
            if review.get("status") == "dispatching":
                if review.get("epoch") != EPOCH:
                    review.update(status="unconfirmed", reason="Service restarted during delivery; no automatic duplicate")
                    save(service, row)
                if review.get("status") == "dispatching":
                    continue
        try:
            if row.get("externalBinding"):
                summary = service.broker().require_summary(row["sessionId"])
                binding = row["externalBinding"]
                outside = outside_work(service, row["sessionId"])
                if outside is not None:
                    # An outside chat linked through the Neyvia pack reports in turns (pack_report), so its sidebar
                    # status and statusSince move with every report; its estimate runs while its reported work or
                    # a helper it started is active (3 Dec: a lead's timer ended after 30 s, leaving no ETA).
                    reason = ("Chat archived" if summary.archived else "Chat paused, settled or archived"
                              if paused(service, {"app": summary.app, "sessionId": row["sessionId"]}) else outside)
                else:
                    changed = binding.get("statusSince") and summary.status_since and binding["statusSince"] != summary.status_since
                    reason = ("Provider no longer reports the same active work period" if summary.archived or summary.status != "working"
                              or summary.live_owner != binding["owner"] or changed
                              or paused(service, {"app": summary.app, "sessionId": row["sessionId"]}) else "")
                if reason:
                    with service.lock:
                        fresh = service.bus.get("timer:" + row["id"])
                        if fresh and fresh["status"] == "running":
                            finish(service, fresh, reason)
                else:
                    delay = min(delay if delay is not None else 30, 30)
                continue  # never start a turn through a native app's send-or-continue command
            run = service.broker().latest_run(row["sessionId"])
            if not run or run["runId"] != row["runId"]:
                with service.lock:
                    fresh = service.bus.get("timer:" + row["id"])
                    if fresh.get("review", {}).get("revision") == review.get("revision") and fresh["status"] == "running":
                        if review.get("fromRunId") and review.get("status") in {"dispatching", "unconfirmed"}:
                            # The retry identity was bound before send. If send failed
                            # before persistence, a mismatch is not a new user task.
                            # Its effect is ambiguous: don't resend or claim completion.
                            fresh["review"].update(status="unconfirmed", reason="Resume delivery was not confirmed; reconcile its run identity before retrying")
                            save(service, fresh)
                        else:
                            finish(service, fresh, "Chat moved to another task")
                continue
            if paused(service, run):
                with service.lock:
                    fresh = service.bus.get("timer:" + row["id"])
                    if fresh and fresh["status"] == "running" and fresh.get("review", {}).get("revision") == review.get("revision"):
                        finish(service, fresh, "Chat paused, settled or archived")
                continue
            if run["state"] == "completed" or run["state"] in PRESERVE:
                with service.lock:
                    fresh = service.bus.get("timer:" + row["id"])
                    if fresh.get("review", {}).get("revision") == review.get("revision") and fresh["status"] == "running":
                        finish(service, fresh, "Agent turn finished" if run["state"] == "completed" else "Task stopped or waiting for you")
                continue
            if review.get("status") != "armed":
                delay = min(delay if delay is not None else 30, 30)
                continue
            remaining = row["targetSeconds"] - measure(row)["elapsedSeconds"]
            if remaining > 0:
                delay = min(delay if delay is not None else remaining, remaining, 30)
                continue
            if not service._estimate_slots.acquire(blocking=False):
                delay = min(delay if delay is not None else 1, 1)
                continue
            acquired = True
            with service.lock:
                fresh = service.bus.get("timer:" + row["id"])
                if fresh["status"] != "running" or fresh.get("review", {}).get("status") != "armed" or fresh["review"]["revision"] != review["revision"]:
                    service._estimate_slots.release()
                    acquired = False
                    continue
                fresh["review"].update(status="dispatching", epoch=EPOCH, at=stamp().isoformat())
                save(service, fresh)
            threading.Thread(target=deliver, args=(service, row["id"], review["revision"]), name="neyvia-estimate-review", daemon=True).start()
            acquired = False  # delivery thread owns the slot now
        except Exception as exc:
            if acquired:
                service._estimate_slots.release()
            with service.lock:
                fresh = service.bus.get("timer:" + row["id"])
                if fresh and fresh["status"] == "running" and fresh.get("review", {}).get("revision") == review.get("revision"):
                    fresh["review"].update(status="unconfirmed", reason=str(exc)[:300])
                    save(service, fresh)
    return delay
