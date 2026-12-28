"""One way to say what is left of each plan and what a model costs, wherever a model or a session is chosen.

Every app always gets a line. A reading that is old says when it was read, a window that has started again says so, and
an app nobody has read yet says when its numbers will show: a missing line was read as "plenty left".
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path

from .reading_freshness import epoch, reading

log = logging.getLogger(__name__)

APPS = {"claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "neyvia": "Neyvia"}
_WINDOWS = {"five_hour": "5 hours", "5h": "5 hours", "seven_day": "Week", "weekly": "Week"}


def used_left(used) -> str:
    share = max(0, min(100, round(float(used))))
    return f"{share}% used, {100 - share}% left"


def _clock(seconds: float, now: float) -> str:
    then, today = datetime.fromtimestamp(seconds), datetime.fromtimestamp(now)
    if then.date() == today.date():
        return then.strftime("%H:%M")
    return f"{then.strftime('%a')} {then.day} {then.strftime('%b %H:%M')}"


def window_line(row: dict, now: float | None = None) -> dict:
    """{text, tone} for one plan window, however old the reading is."""
    now = time.time() if now is None else now
    name = _WINDOWS.get(row.get("window")) or row.get("label") or str(row.get("window") or "Plan").replace("_", " ")
    if name == row.get("label") and name in ("Weekly", "Session"):
        name = "Week" if name == "Weekly" else "5 hours"
    used = row.get("usedPercent")
    known = isinstance(used, (int, float)) and not isinstance(used, bool)
    meta = reading(row.get("at"), "limits", now=now, resets_at=row.get("resetsAt"))
    read, resets = epoch(row.get("at")), epoch(row.get("resetsAt"))
    if meta["expired"]:
        was = f" (was {round(used)}% used)" if known else ""
        return {"text": f"{name}: started again {_clock(resets, now)}{was}. New numbers after its next use.", "tone": "old"}
    if row.get("status") == "rejected" and not known:
        said, tone = "used up", "low"
    elif not known:
        said, tone = "not told how full it is", "old"
    else:
        said, tone = used_left(used), "low" if used >= 90 else "mid" if used >= 70 else "ok"
    text = f"{name}: {said}"
    if resets:
        text += f" · starts again {_clock(resets, now)}"
    if meta["stale"] and read:
        text += f" · as of {_clock(read, now)}"
    return {"text": text, "tone": tone}


def _saved_rows(root: Path) -> tuple[list[dict], dict]:
    """The newest reading of each window, an ended one too, with what each app answered."""
    from .connected_sessions import plan_limits
    from .connected_sessions.live_limits import service_for
    rows: dict[tuple, dict] = {}
    for row in plan_limits.claude_limits(root):
        rows[(row["app"], row["window"])] = row
    with plan_limits._lock:  # claude_limits drops an ended window; the line must still say it started again
        for row in plan_limits._claude_for(root).values():
            rows[(row["app"], row["window"])] = row
    providers: dict = {}
    try:
        live = service_for(root)  # reads the plans in the background, as the Usage page does
        live.snapshot()
        with live.lock:
            providers = {app: dict(said) for app, said in live.providers.items()}
            for row in live.rows.values():
                rows[(row["app"], row["window"])] = dict(row)
    except Exception:  # noqa: BLE001 - a plan that cannot be read still gets a line
        log.warning("plan limits could not be read", exc_info=True)
    order = {"five_hour": 0, "5h": 0, "seven_day": 1, "weekly": 1}
    return sorted(rows.values(), key=lambda row: order.get(row.get("window"), 2)), providers


def route_app(app: str, model: str | None) -> str:
    """Whose plan a Neyvia chat on this route uses: "codex", "opencode", "local" or "" when it has none of those."""
    if app != "neyvia":
        return app
    from .connected_sessions.neyvia_options import parse_route_id
    route = parse_route_id(str(model or ""))
    provider = str(route[1] if route else "").lower()
    if provider == "local":
        return "local"
    if provider.startswith("openai") or provider == "codex":
        return "codex"
    return "opencode" if provider.startswith("opencode") else "claude-code" if provider in {"anthropic", "claude-code"} else ""


def price_words(app: str, model: str | None) -> dict:
    """{text, paid}: in the plan, free, or paid with the list price per million tokens."""
    from . import agent_starts, usage_report
    if route_app(app, model) == "local":
        return {"text": "Free: runs on this computer", "paid": False}
    why = agent_starts.paid_words(app, model)
    if not why:
        # A chat Neyvia starts runs Claude Code's print mode, which a plan pays from its monthly Agent SDK credit.
        how = " (uses the monthly Agent SDK credit)" if app == "claude-code" else ""
        return {"text": f"In your plan: no extra cost{how}", "paid": False}
    name = str(model or "").split("|")[-1].split("/")[-1]
    price = usage_report.price_for(name, usage_report._prices()) if name else None
    listed = f": ${price['input']:g} in, ${price['output']:g} out per million tokens" if price else "; price not on file"
    return {"text": ("Paid credits" if "paid" in why else "May cost money") + listed, "paid": True}


def plans(root, now: float | None = None) -> dict:
    """{app: {name, lines: [{text, tone}]}} for every app, always with at least one line."""
    rows, providers = _saved_rows(Path(root))
    found = {}
    for app, name in APPS.items():
        lines = [window_line(row, now) for row in rows if row.get("app") == app]
        if not lines:
            said = providers.get(app) or {}
            if app == "neyvia":
                text = "Uses the plan or key of the model you pick."
            elif said.get("noPlan"):
                text = "This sign-in has no plan limit."
            elif said.get("status") == "unavailable" and said.get("error"):
                text = "Could not be read just now. It is tried again by itself."
            else:
                text = "Not read yet: the numbers show after its next answer."
            lines = [{"text": text, "tone": "old"}]
        found[app] = {"name": name, "lines": lines}
    return found


def command(backend, body: dict) -> dict:
    """neyvia_plans_command: {} for every app's plan; {app, model} also says what that choice costs."""
    answer = {"ok": True, "apps": plans(backend.root)}
    app = str(body.get("app") or "")
    if app in APPS:
        answer["price"] = price_words(app, body.get("model"))
    return answer
