"""The morning brief: what the chats did while Paul was away, as one short read (20 Nov).

Night Shift is no longer a mode; since 19 Nov a waiting chat decides the safe part itself (waiting_agents.py). Before
this, one turn could reach Paul four times: a bell row, a Recent line, the waiting record's own Recent line and a
toast. The brief folds every source into **one line per chat, in one place**, keyed by the chat:

1. **Needs you**: a question or approval still open (held by waiting_agents, a needs_you turn, or an unanswered bell
   row), with why it waited for him.
2. **Decided on its own**: what the chat chose, why, and who agreed (the evaluator's reason), then what it finished.
3. **Finished** (or failed): the chat's own one-line result, how strong the proof is (checked, or only claimed),
   files changed.

Every line carries proof links (the chat, and the check or decision record), the number of turns folded into it, and a
stable key so the bell, Recent, desktop notices and the come-back toast can point to the same line instead of
repeating it. Quiet until back: while Paul is away only "needs you" may reach the desktop; the rest waits here.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

SCHEMA = "neyvia.morning-brief.v1"
MAX_ITEMS = 12


def _href(session_id: str) -> str:
    from .neyvia_notify import route
    return route("run", chatSessionId=session_id)


def _sentence(text: Any, limit: int = 200) -> str:
    from .neyvia_notify import plain
    words = plain(text, limit)
    ask = str(text or "").strip().endswith("?")  # a question stays a question
    return (words + ("?" if ask else ".")) if words and words[-1] not in ".?!…”\"" else words


def _short_title(title: Any, limit: int = 52) -> str:
    """A chat's name for one brief line: chats without a name carry their whole first prompt as the title."""
    from .connected_sessions.titles import tidy_title
    from .owner_update_text import clip
    return clip(tidy_title(title), limit)


def _proof(turn: dict[str, Any] | None, decision: dict[str, Any] | None, session_id: str) -> list[dict[str, str]]:
    links = [{"label": "Open the chat", "href": _href(session_id)}]
    if turn:
        strength = turn.get("strength") or "claimed"
        checks = turn.get("checks") or {}
        if strength == "checked":
            links.append({"label": "Checked" + (f" ({checks.get('passed')} passed)" if isinstance(checks, dict) and checks.get("passed") else ""),
                          "href": _href(session_id) + "&focus=checks"})
        else:
            links.append({"label": "Not checked: the chat's own words", "href": _href(session_id)})
        if turn.get("changedFiles"):
            links.append({"label": f"{turn['changedFiles']} file{'s' if turn['changedFiles'] != 1 else ''} changed",
                          "href": _href(session_id) + "&focus=changes"})
    if decision:
        # Opens the chat at the decision (the same route as every other proof link), never a raw API page.
        links.append({"label": "Decision record", "href": _href(session_id) + "&focus=decision&decision=" + str(decision.get("id") or "")})
    return links


def build(root: str | Path, *, now: float | None = None, away: bool | None = None) -> dict[str, Any]:
    """One line per chat since Paul last looked: needs you, then decided on its own, then finished."""
    from .plain_reports import _load, brief
    root = Path(root)
    base = brief(root)
    since = float(base["since"])
    data = _load(root)
    turns_by_chat: dict[str, list[dict[str, Any]]] = {}
    for row in data.get("turns", []):
        if row["at"] > max(since, float(data.get("readAt", {}).get(row["sessionId"], 0))):
            turns_by_chat.setdefault(row["sessionId"], []).append(row)
    decided = {row["sessionId"]: row for row in reversed(base.get("decided", []))}  # newest decision per chat
    held = {row["sessionId"]: row for row in reversed(base.get("held", []))}
    asks = _open_asks(root)
    chats = set(turns_by_chat) | set(decided) | set(held) | set(asks)
    items, folded = [], 0
    for sid in chats:
        rows = sorted(turns_by_chat.get(sid, []), key=lambda r: r["at"])
        work = [r for r in rows if not str(r.get("id", "")).startswith("waiting:")]  # the waiting record's own line folds in
        last = work[-1] if work else None
        newest = last or (rows[-1] if rows else {})
        title = _short_title(newest.get("title") or (decided.get(sid) or held.get(sid) or asks.get(sid) or {}).get("title")) or "Untitled chat"
        project = (last or {}).get("project") or (decided.get(sid) or held.get(sid) or {}).get("project") or ""
        count = len(work) or len(rows)
        folded += max(0, len(rows) - 1) + (1 if sid in asks and (sid in held or (last and last.get("outcome") == "needs_you")) else 0)
        at = max([r["at"] for r in rows] + [float((decided.get(sid) or held.get(sid) or {}).get("at") or 0)] + [float(asks.get(sid, {}).get("at") or 0)])
        item: dict[str, Any] = {"key": "chat:" + sid, "sessionId": sid, "title": title, "project": project, "at": at,
                                "turns": count, "href": _href(sid)}
        if sid in held or (last and last.get("outcome") == "needs_you") or sid in asks:
            hold = held.get(sid) or {}
            question = hold.get("question") or (last or {}).get("question") or asks.get(sid, {}).get("question") or (last or {}).get("text")
            why = ("It waited for you: " + hold["heldWhy"] + ".") if hold.get("heldWhy") else asks.get(sid, {}).get("why", "")
            # What the same chat decided on its own while Paul was away stays in its line: the needs-you section used to
            # hide it (12 Dec, L6 run 3: two allowed note writes vanished behind the one held question).
            own = [row for row in base.get("decided", []) if row.get("sessionId") == sid and row.get("choice")]
            if own:
                newest_own = max(own, key=lambda row: float(row.get("at") or 0))
                # The evaluator's first clause is the why ("a small, local, easily deleted step"); the rest repeats the hold.
                reason = re.split(r",\s+(?:but|so|and so)\s+|;\s+|\.\s+", ((newest_own.get("evaluator") or {}).get("reason") or "").strip())[0][:180]
                why = (why + " " if why else "") + _sentence(
                    f"Meanwhile it decided {len(own)} thing{'s' if len(own) > 1 else ''} on its own: "
                    f"{newest_own.get('choice')} for “{newest_own.get('question')}”" + (f" ({reason.rstrip('.')})" if reason else ""), 320)
            item.update(section="needs-you", line=_sentence(question, 220), why=why, proof=_proof(last, hold or None, sid), decidedToo=len(own))
        elif sid in decided:
            choice = decided[sid]
            then = f" Then: {_sentence(last.get('text'), 160)}" if last and last["at"] >= choice.get("at", 0) and last.get("outcome") in {"finished", "failed"} else ""
            agreed = ((choice.get("evaluator") or {}).get("reason") or "").strip()
            item.update(section="decided", line=_sentence(f"Chose {choice.get('choice')} for “{choice.get('question')}”", 220) + then,
                        why=_sentence(choice.get("why") or "", 200) + (f" Checked by {(choice.get('evaluator') or {}).get('by') or 'the evaluator'}: {_sentence(agreed, 160)}" if agreed else ""),
                        proof=_proof(last, choice, sid))
        elif last:
            failed = last.get("outcome") == "failed"
            item.update(section="failed" if failed else "finished", line=_sentence(last.get("text") or ("Failed." if failed else "Finished."), 220),
                        why="" if last.get("strength") == "checked" else "Not checked yet: this is the chat's own account.",
                        proof=_proof(last, None, sid))
        else:
            continue
        items.append(item)
    order = {"needs-you": 0, "decided": 1, "failed": 2, "finished": 3}
    items.sort(key=lambda row: (order[row["section"]], -row["at"]))
    counts = {name: sum(row["section"] == name for row in items) for name in order}
    parts = [f"{counts['needs-you']} need{'s' if counts['needs-you'] == 1 else ''} you" if counts["needs-you"] else "",
             f"{counts['decided']} decided on {'its' if counts['decided'] == 1 else 'their'} own" if counts["decided"] else "",
             f"{counts['finished']} finished" if counts["finished"] else "",
             f"{counts['failed']} failed" if counts["failed"] else ""]
    line = ", ".join(part for part in parts if part)
    # What happened, without who needs him: a screen counts that live (homeOverview in nxOverviewPresentation.js), and two
    # counts of one thing disagree (17 Dec: "Nobody needs you" above "29 need you").
    did = ", ".join(part for part in parts[1:] if part)
    hour = time.localtime(now or time.time()).tm_hour
    greeting = "Good morning" if 4 <= hour < 12 else "While you were away"
    return {"schema": SCHEMA, "since": since, "greeting": greeting, "line": (line[:1].upper() + line[1:]) if line else "Nothing new since you last looked",
            "did": did[:1].upper() + did[1:], "counts": counts, "items": items[:MAX_ITEMS], "more": max(0, len(items) - MAX_ITEMS), "foldedRepeats": folded,
            "keys": [row["key"] for row in items], "desktop": desktop_policy(items, away=away)}


def _open_asks(root: Path) -> dict[str, dict[str, Any]]:
    """Unanswered bell questions and approvals, newest per chat (the bell keeps them; the brief lists each once)."""
    try:
        from .neyvia_notify import notifier
        pending = notifier(root).feed(limit=200).get("pending", [])
    except Exception:  # noqa: BLE001 - without the bell store the brief still has turns and decisions
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in pending:
        sid = str(row.get("sessionId") or "")
        if sid and row.get("state") == "needs_you" and not row.get("resolvedAt"):
            out[sid] = {"title": row.get("title"), "question": row.get("body") or row.get("title"), "at": _epoch(row.get("at")),
                        "why": "An approval or question is open in the bell."}
    return out


def _epoch(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def desktop_policy(items: list[dict[str, Any]], *, away: bool | None) -> dict[str, Any]:
    """Quiet until back: away, only needs-you lines may raise a desktop notice; back, one brief notice at most."""
    needs = [row["key"] for row in items if row["section"] == "needs-you"]
    return {"away": away, "notify": needs if away else (["brief"] if items else []),
            "rule": "While you are away only what needs you reaches the desktop; everything else waits for this brief."}


# ------------------------------------------------------------------------------------------ tool

DEFINITIONS = [
    ("reports.morning", "The morning brief: what each chat did while the person was away, one line per chat in one place: "
     "what needs them (and why it waited), what each chat decided on its own and why, what finished or failed, with "
     "proof links and how many repeats were folded. Read-only.", {}, []),
    ("reports.morning_check", "Run the morning-brief contracts in a disposable folder: no model call, about a second.", {}, []),
]
MUTABILITY = {"reports.morning": "read", "reports.morning_check": "read"}


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "reports.morning_check":
        from .morning_brief_contracts import self_check
        return self_check()
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    return build(root)
