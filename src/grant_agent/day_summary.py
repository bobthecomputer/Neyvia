"""Morning and evening summaries for chat home, folded from records other owners already keep.

- Chats: the connected run store (each turn's state, error, usage and the turn loop's proof verdict, so a finish keeps
  loop's checked/unproven split), plus the chat's changed files (change_history, the existing diff items).
- Night Shift: the morning recap's review (nightshift_recap via the Night Shift service; org owns it). It is read,
  never rebuilt, so there is one source of truth for the night.
- Time: the owner's timezone (an IANA name from the client, else this PC's local time). Morning covers the night,
  from 18:00 the day before; evening covers the day from 05:00.
- Notifications: at most one per (day, period) across every device; the first reader claims an exclusive marker
  file and only that reader is told to notify.

Nothing here changes a run, a chat or a task. Off switch: NEYVIA_DAY_SUMMARY=0.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

SCHEMA = "neyvia.day-summary.v1"
DONE, FAILED, STOPPED = {"completed", "done", "finished"}, {"failed", "error"}, {"interrupted", "cancelled", "stopped"}


def enabled() -> bool:
    return os.environ.get("NEYVIA_DAY_SUMMARY", "1") != "0"


def _zone(name: str | None) -> tzinfo | None:
    if not name:
        return None
    try:
        from .time_zones import zone
        return zone(str(name))
    except Exception:  # noqa: BLE001 - unknown name or no tz database: fall back to this PC's time
        return None


def _stamp(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) / (1000 if value > 1e12 else 1)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def window(period: str | None, now: float, zone: tzinfo | None) -> tuple[str, datetime, datetime, str]:
    """(period, start, end, day label). Morning: the night from 18:00 before this morning. Evening: the day from 05:00."""
    current = datetime.fromtimestamp(now, zone) if zone else datetime.fromtimestamp(now).astimezone()
    if period not in {"morning", "evening"}:
        period = "morning" if 5 <= current.hour < 18 else "evening"
    if period == "morning":
        day = current.date()
        start = datetime.combine(day - timedelta(days=1), datetime.min.time(), zone).replace(hour=18)
    else:
        day = current.date() if current.hour >= 5 else current.date() - timedelta(days=1)
        start = datetime.combine(day, datetime.min.time(), zone).replace(hour=5)
    if zone is None:
        start = start.astimezone()  # the offset of that moment, which is another one when the clocks changed since
    return period, start, max(current, start), day.isoformat()


def _runs(broker: Any, since: float) -> list[dict[str, Any]]:
    with broker.store.connect() as db:
        rows = [json.loads(row[0]) for row in db.execute(
            "SELECT data FROM connected_session_runs ORDER BY started DESC LIMIT 1000")]
    return [run for run in rows if (_stamp(run.get("updatedAt") or run.get("startedAt")) or 0) >= since]


def _proof(run: dict[str, Any]) -> dict[str, Any]:
    proof = run.get("proof") if isinstance(run.get("proof"), dict) else {}
    verdict = proof.get("verdict") if proof.get("verdict") in {"shown", "partial", "unproven", "none"} else None
    return {"verdict": verdict, "checked": [str(x) for x in proof.get("checked") or []][:5],
            "notChecked": [str(x) for x in proof.get("notChecked") or []][:5],
            "seen": proof.get("source") == "observed"}


def chats(broker: Any, since: float, until: float, changed: dict[str, dict[str, Any]],
          runs_in_window: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    by_session: dict[str, list[dict[str, Any]]] = {}
    for run in runs_in_window if runs_in_window is not None else _runs(broker, since):
        if isinstance(run.get("sessionId"), str) and (_stamp(run.get("startedAt")) or 0) <= until:
            by_session.setdefault(run["sessionId"], []).append(run)
    out = []
    for session, runs in by_session.items():
        runs.sort(key=lambda r: _stamp(r.get("startedAt")) or 0)
        last = runs[-1]
        state = str(last.get("state") or "")
        summary = broker.find_summary(session, refresh=False) if hasattr(broker, "find_summary") else None
        public = summary.public() if summary else {}
        tokens = [r.get("usage", {}).get("totalTokens") for r in runs if isinstance(r.get("usage"), dict)
                  and r["usage"].get("coverage") != "thread_total_only" and isinstance(r["usage"].get("totalTokens"), int)]
        proof = _proof(last)
        if state in FAILED:
            outcome = "failed"
        elif state in STOPPED:
            outcome = "stopped"
        elif state in DONE:
            outcome = "checked" if proof["verdict"] == "shown" else "unproven" if proof["verdict"] in {"unproven", "none"} else \
                "partly checked" if proof["verdict"] == "partial" else "finished, no check recorded"
        else:
            outcome = "working" if state in {"running", "starting", "queued", "active"} else "waiting" if "waiting" in state else state or "unknown"
        files = changed.get(session, {})
        out.append({"sessionId": session, "title": public.get("title") or str(last.get("taskText") or "Chat").splitlines()[0][:120],
                    "app": public.get("app") or last.get("app"), "model": last.get("model"), "project": public.get("project"),
                    "turns": len(runs), "outcome": outcome, "proof": proof, "error": str(last.get("error") or "")[:300] or None,
                    "pending": bool(last.get("pendingRequest")), "lastAt": last.get("updatedAt") or last.get("startedAt"),
                    "tokens": sum(tokens) if tokens else None, "tokensBasis": f"{len(tokens)} of {len(runs)} turns reported their own count" if runs else None,
                    "files": files.get("files", [])[:12], "changes": len(files.get("changes", []))})
    out.sort(key=lambda c: _stamp(c["lastAt"]) or 0, reverse=True)
    return out


def night(backend: Any, since: float) -> dict[str, Any] | None:
    """Org's morning recap for the same window (nightshift_recap ``since``), its review as is. None when nothing ran."""
    try:
        from .neyvia_nightshift import handle_command
        recap = handle_command(backend, "nightshift_recap_command",
                               {"since": datetime.fromtimestamp(since).astimezone().isoformat(timespec="seconds"), "transcripts": False})
    except Exception as exc:  # noqa: BLE001 - unavailable is reported as unavailable, never as an empty night
        return {"available": False, "error": str(exc)[:200]}
    if not isinstance(recap, dict):
        return {"available": False, "error": "Night Shift returned no recap"}
    review = recap.get("review") if isinstance(recap.get("review"), dict) else {}
    if not (review.get("done") or review.get("notDone") or recap.get("needsYou")):
        return None
    keep = lambda rows, keys: [{k: row.get(k) for k in keys if row.get(k) is not None} for row in rows or [] if isinstance(row, dict)][:8]
    return {"available": True, "since": recap.get("since"), "until": recap.get("until"),
            "done": keep(review.get("done"), ("id", "title", "sessionId", "proof", "verifiedBy")),
            "notDone": keep(review.get("notDone"), ("id", "title", "status", "sessionId", "why", "waitedSeconds")),
            "risks": [str(r) for r in review.get("risks") or []][:8], "limitsUsed": review.get("limitsUsed") or [],
            "needsYou": keep(recap.get("needsYou"), ("kind", "id", "title", "why")),
            "unseen": bool(recap.get("unseen")), "lastActivity": recap.get("lastActivity")}


def claim(root: Path, key: str) -> bool:
    """True exactly once per key across processes and devices (exclusive create)."""
    folder = Path(root) / ".neyvia" / "day-summary"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(folder / (key.replace(":", "_") + ".notified"), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(datetime.now().astimezone().isoformat(timespec="seconds"))
    return True


def build(backend: Any, *, period: str | None = None, tz: str | None = None, now: float | None = None,
          notify: bool = False) -> dict[str, Any]:
    started = time.time()
    if not enabled():
        return {"ok": True, "schema": SCHEMA, "off": True}
    from .connected_sessions.broker import broker_for
    from . import change_history
    broker = broker_for(backend.root, backend)
    now = now or time.time()
    zone = _zone(tz)
    period, start, end, day = window(period, now, zone)
    since = start.timestamp()
    # File detail only for chats that ran in the window (from the run store), through Today's shared cached scan,
    # within a time budget; chats past the budget are named, never silently dropped.
    changed: dict[str, dict[str, Any]] = {}
    unscanned: list[str] = []
    commands: dict[str, int] = {}
    window_runs = _runs(broker, since)
    ran = {}
    for run in window_runs:
        if isinstance(run.get("sessionId"), str):
            ran.setdefault(run["sessionId"], run.get("updatedAt") or run.get("startedAt"))
    for session, updated in ran.items():
        try:  # the chat's own updated time, as Today uses it: a repeat read of an unchanged chat costs nothing
            known = broker.find_summary(session, refresh=False) if hasattr(broker, "find_summary") else None
            updated = getattr(known, "updated_at", None) or updated
        except Exception:  # noqa: BLE001
            pass
        if time.time() - started > change_history.SCAN_BUDGET_S:
            unscanned.append(session)
            continue
        try:
            scanned = change_history.scan(broker, session, updated, since)
            found = scanned["changes"]
        except Exception:  # noqa: BLE001 - the summary still reports the chat's runs without file detail
            unscanned.append(session)
            continue
        commands[session] = scanned["commands"]
        if found:
            try:
                cwd = broker.session_cwd(session)
            except Exception:  # noqa: BLE001 - paths then stay as recorded
                cwd = None
            changed[session] = {"files": sorted({change_history.shown(cwd, c) for c in found}), "changes": [c.id for c in found]}
    rows = chats(broker, since, end.timestamp(), changed, window_runs)
    for row in rows:
        row["filesUnknown"] = row["sessionId"] in unscanned
        row.update(change_history._commands_note(commands.get(row["sessionId"], 0), alone=not row["files"]))
    recap = night(backend, since) if period == "morning" else None
    unfinished = [c for c in rows if c["outcome"] in {"failed", "stopped", "unproven", "working", "waiting", "partly checked"} or c["pending"]]
    key = f"{day}:{period}"
    has_content = bool(rows or (recap and recap.get("available") and (recap.get("done") or recap.get("notDone"))))
    title = ("Good morning" if period == "morning" else "This evening") + (": " + _headline(rows, recap) if has_content else "")
    morning = None
    if period == "morning":
        # The morning brief (morning_brief.py) is the one read of what the chats did while Paul was away; Today's
        # morning title says the same line so the notice and the brief never disagree or repeat each other.
        try:
            from .morning_brief import build as morning_brief
            morning = morning_brief(Path(backend.root), now=now)
            if morning["items"]:
                title, has_content = "Good morning" + (": " + morning["did"] if morning["did"] else ""), True
        except Exception:  # noqa: BLE001 - Today keeps its own headline
            morning = None
    result = {"ok": True, "schema": SCHEMA, "period": period, "key": key, "title": title,
              "window": {"from": start.isoformat(timespec="minutes"), "to": end.isoformat(timespec="minutes"),
                         "timezone": tz if zone else str(end.tzinfo), "basis": "Owner's timezone" if zone else "This PC's local time"},
              "chats": rows, "unfinished": [{"sessionId": c["sessionId"], "title": c["title"], "outcome": c["outcome"],
                                             "why": c["error"] or (c["proof"]["notChecked"][0] if c["proof"]["notChecked"] else None)} for c in unfinished],
              "night": recap, "counts": {"chats": len(rows), "checked": sum(c["outcome"] == "checked" for c in rows),
                                         "unproven": sum(c["outcome"] in {"unproven", "finished, no check recorded"} for c in rows),
                                         "failed": sum(c["outcome"] == "failed" for c in rows),
                                         "filesChanged": sum(len(v["files"]) for v in changed.values())},
              "morning": morning, "empty": not has_content, "builtMs": 0}
    result["notify"] = bool(notify and has_content and claim(Path(backend.root), key))
    result["builtMs"] = int((time.time() - started) * 1000)
    return result


def _headline(rows: list[dict[str, Any]], recap: dict[str, Any] | None) -> str:
    parts = []
    if rows:
        checked = sum(c["outcome"] == "checked" for c in rows)
        parts.append(f"{len(rows)} {'chat' if len(rows) == 1 else 'chats'} worked" + (f", {checked} checked" if checked else ""))
    open_rows = sum(c["outcome"] in {"failed", "stopped", "unproven", "waiting", "partly checked"} for c in rows)
    if open_rows:
        parts.append(f"{open_rows} not finished or not checked")
    if recap and recap.get("available") and recap.get("done"):
        parts.append(f"{len(recap['done'])} finished on their own")
    return "; ".join(parts)


def http(backend: Any, method: str, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """GET /api/ui/day-summary?period=morning|evening&tz=Europe/Paris[&notify=1]."""
    args = {key: values[0] for key, values in query.items()} if method == "GET" else body
    period = args.get("period") if args.get("period") in {"morning", "evening"} else None
    try:
        return build(backend, period=period, tz=str(args.get("tz") or "") or None,
                     notify=str(args.get("notify") or "") in {"1", "true", "True"} or args.get("notify") is True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:300]}
