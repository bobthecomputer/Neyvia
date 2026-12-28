"""Optional two-hour summaries of fresh, committed attention events."""
from __future__ import annotations

import json
import time
from datetime import datetime

from .neyvia_notify import notifier, preferences, route


def reset(owner):
    """Enabling starts a new window; old results never become a new digest."""
    with owner.connect() as db:
        cursor = db.execute("SELECT coalesce(max(cursor),0) FROM feed").fetchone()[0]
        db.execute("INSERT OR REPLACE INTO metadata VALUES('digest',?)", (json.dumps({"cursor": cursor, "sentAt": time.time()}),))


def tick(service):
    if not preferences(service.bus.get("settings", {}).get("notifications"))["digest"]:
        return None
    owner = notifier(service.bus.root)
    broker = getattr(service, "_usage_broker", None)
    return flush(owner, working=bool(broker and broker.store.active()))


def flush(owner, *, working):
    """Called by the existing service timer. No sender or polling thread of its own."""
    stamp = time.time()
    with owner.connect() as db:
        saved = db.execute("SELECT value FROM metadata WHERE key='digest'").fetchone()
        rows = db.execute("SELECT cursor,payload FROM feed ORDER BY cursor").fetchall()
    if saved is None:
        reset(owner)
        return 60
    state = json.loads(saved[0])
    if not working or stamp - state["sentAt"] < 7200:
        return 60
    fresh = {}
    for row in rows:
        event = json.loads(row["payload"])
        if row["cursor"] <= state["cursor"] or event.get("phase") == "owner-digest":
            continue
        if stamp - datetime.fromisoformat(event["at"].replace("Z", "+00:00")).timestamp() > 7200:
            continue
        fresh[event["ref"]] = event
    if not fresh:
        return 60
    events = list(fresh.values())
    counts = {state: sum(e["state"] == state and e.get("interrupt") is not False for e in events) for state in ("done", "needs_you", "failed")}
    progress = sum(e.get("interrupt") is False for e in events)
    parts = [f"{counts['done']} result{'s' if counts['done'] != 1 else ''}" if counts['done'] else "",
             f"{progress} progress update{'s' if progress != 1 else ''}" if progress else "",
             f"{counts['needs_you']} needs you" if counts['needs_you'] else "",
             f"{counts['failed']} failed" if counts['failed'] else ""]
    # Quote an actual event result rather than infer merges or milestones from run counts.
    latest = max(events, key=lambda event: int(event["id"]))
    body = ", ".join(part for part in parts if part) + "; " + latest["title"] + ": " + latest["body"]
    owner.raise_event("job", "job:digest:owner", "done", "Neyvia", body,
                      route("job", chatSessionId=""), transition=str(rows[-1]["cursor"]), phase="owner-digest")
    return 60
