"""Freshness of observations, shared by UI, native tools and Claude Code mods.

A cache hit or failed refresh never advances readAt. Reset windows disappear.
"""
from datetime import datetime, timezone
import math
import time

# Seconds per source: (refresh cadence, stale window).
WINDOWS = {"limits": (180, 360), "runs": (15, 45), "health": (30, 60),
           "preview": (5, 15), "usage": (60, 120)}


def epoch(value):
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            result = value / 1000 if value > 10_000_000_000 else value
        else:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        return result if math.isfinite(result) and result > 0 else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def reading(at, source, *, now=None, unavailable=False, resets_at=None):
    current = time.time() if now is None else now
    stamp, reset = epoch(at), epoch(resets_at)
    refresh, stale_after = WINDOWS[source]
    age = max(0, current - stamp) if stamp is not None else None
    expired = reset is not None and reset <= current
    stale = unavailable or stamp is None or stamp > current + 5 or age > stale_after or expired
    return {"readAt": at, "sourceKind": source, "refreshSeconds": refresh,
            "staleAfterSeconds": stale_after, "ageSeconds": age, "stale": bool(stale),
            "expired": expired, "freshnessNote": "may be out of date" if stale else None}


def limit_rows(rows, *, now=None, unavailable=False):
    result = []
    for row in rows:
        meta = reading(row.get("at"), "limits", now=now,
                       unavailable=unavailable or row.get("availability") in {"error", "unavailable"},
                       resets_at=row.get("resetsAt"))
        if not meta["expired"]:
            used = row.get("usedPercent")
            if isinstance(used, (int, float)) and not isinstance(used, bool):
                meta = {**meta, "words": f"{round(used)}% used, {100 - round(used)}% left"}  # never a bare percentage
            result.append({**row, **meta})
    return result
