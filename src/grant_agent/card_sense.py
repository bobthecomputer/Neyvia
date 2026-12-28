"""Cards that learn from what the person does with them.

The chat's cards (brief, first look, pause, comparison, scoreboard and the agents' own neyvia-ui choices) used to show
from fixed rules every time. This keeps a small record of what happened to each card, never asking Paul to label
anything, and turns it into three decisions:

* **Fewer, better cards.** Per card kind and task kind (a small fix, a large task, planning, an open design, a
  question), the last outcomes decide: picked keeps the card; removed, or seen and left until the chat moved on, three
  times in a row holds that kind back for that task kind and the chat answers in plain words instead. One held card
  in five still shows, so a habit can change back; a pick on it lifts the hold at once.
* **The agent hears it in one line.** Agents that write their own cards get "Paul removed or skipped the last 3 …;
  give those choices in plain text this time" with the turn, only while a hold exists.
* **The device shapes the card.** Each read says phone or desktop; the card renderer folds details on a phone, and
  the agent line says when Paul mostly answers from his phone (at most three choices).

Store: <state>/.neyvia/card-sense/events.jsonl (one line per seen, pick, removal or card shown by Neyvia).
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .durability import read_jsonl

SCHEMA = "neyvia.card-sense.v1"
HOLD_AFTER = 3            # this many removed/ignored outcomes in a row, with no pick, hold a kind for a task kind
EXPLORE_EVERY = 5         # one held card in this many still shows
IGNORED_AFTER = 2 * 3600  # a card the person saw and left for two hours, or until a newer one came, was ignored
KINDS = {"brief": "Brief", "first-look": "First look", "comparison": "Comparison", "pause": "Pause",
         "scoreboard": "Scoreboard", "custom": "Choice"}
TASKS = {"small-fix": "small fixes", "large-task": "large tasks", "planning": "planning", "open": "open design work",
         "high-risk": "risky changes", "question": "questions", "general": "everyday tasks"}
_lock = threading.RLock()


def folder(root: str | Path) -> Path:
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".neyvia" / "card-sense"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _append(root: str | Path, row: dict[str, Any]) -> None:
    with _lock, (folder(root) / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": time.time(), **row}, ensure_ascii=False) + "\n")


def _events(root: str | Path) -> list[dict[str, Any]]:
    try:
        return read_jsonl(folder(root) / "events.jsonl")[-20000:]
    except OSError:
        return []


def task_kind(text: str) -> str:
    """The kind of task a card belonged to, from the request's own words (no model)."""
    words = str(text or "").strip()
    if not words:
        return "general"
    try:
        from .first_look import applies
        if applies(words):
            return "open"
    except Exception:  # noqa: BLE001 - the policy file may be missing in a frozen check
        pass
    if words.endswith("?") and len(words) < 160:
        return "question"
    try:
        from .model_routing import task_profile
        profile = task_profile(words)
    except Exception:  # noqa: BLE001
        profile = {}
    if profile.get("planning"):
        return "planning"
    if profile.get("risk"):
        return "high-risk"
    if profile.get("size") == "large":
        return "large-task"
    if re.search(r"\b(fix|typo|rename|bump|tweak|adjust|nudge)\b", words, re.I) and len(words) < 240:
        return "small-fix"
    return "general"


# ------------------------------------------------------------------------------------------ record

def shown(root: str | Path, session: str, card_id: str, kind: str, task: str, *, held: bool = False) -> None:
    """Neyvia showed (or held back) one of its own cards for this task kind."""
    _append(root, {"event": "held" if held else "shown", "session": session, "card": card_id, "kind": kind, "task": task})


def observe(root: str | Path, session: str, card_id: str, action: str, *, kind: str = "", device: str = "") -> None:
    """A card read (seen), answered (pick) or removed on a device. A seen card is recorded once."""
    kind = kind if kind in KINDS else "custom"
    device = device if device in {"phone", "desktop"} else ""
    event = {"read": "seen", "seen": "seen", "answer": "pick", "dismiss": "remove"}.get(action)
    if not event or not session or not card_id:
        return
    if event == "seen":
        with _lock:
            known = _seen_cache.setdefault(str(folder(root)), _load_seen(root))
            if (session, card_id) in known:
                return
            known.add((session, card_id))
    _append(root, {"event": event, "session": session, "card": card_id, "kind": kind, "device": device})


_seen_cache: dict[str, set[tuple[str, str]]] = {}


def _load_seen(root: str | Path) -> set[tuple[str, str]]:
    return {(row.get("session"), row.get("card")) for row in _events(root) if row.get("event") == "seen"}


# ------------------------------------------------------------------------------------------ learn

def outcomes(root: str | Path, *, now: float | None = None) -> dict[tuple[str, str], list[str]]:
    """Per (card kind, task kind): each card's outcome in order (pick, remove or ignored); open cards are left out."""
    return _outcomes(_events(root), now)


def _outcomes(events, now=None):
    now = now or time.time()
    cards: dict[tuple[str, str], dict[str, Any]] = {}
    drawn: dict[str, tuple[str, str]] = {}  # Neyvia's own cards: a new chat gets its id after its first card is drawn
    for row in events:
        key = (row.get("session", ""), row.get("card", ""))
        if row["event"] == "shown":
            drawn[key[1]] = key
        elif key not in cards:
            key = drawn.get(key[1], key)
        if row["event"] in {"shown", "seen"}:
            card = cards.setdefault(key, {"kind": row.get("kind") or "custom", "task": row.get("task") or "general", "at": row["at"],
                                          "chat": key[0], "seen": 0, "outcome": ""})
            if row["event"] == "shown":
                card["task"] = row.get("task") or card["task"]
                card["kind"] = row.get("kind") or card["kind"]
            else:
                card.update(chat=row.get("session", ""), seen=card["seen"] or row["at"])
        elif row["event"] in {"pick", "remove"} and key in cards and not cards[key]["outcome"]:
            cards[key]["outcome"] = row["event"]
    newest: dict[str, float] = {}
    for card in cards.values():
        newest[card["chat"]] = max(newest.get(card["chat"], 0), card["at"])
    out: dict[tuple[str, str], list[str]] = {}
    for card in sorted(cards.values(), key=lambda card: card["at"]):
        # Only a card the person had on their screen can be one they skipped: helpers and tasks get cards too, in chats
        # nobody opens.
        outcome = card["outcome"] or ("ignored" if card["seen"] and (now - card["seen"] > IGNORED_AFTER or newest[card["chat"]] > card["seen"]) else "")
        if outcome:
            out.setdefault((card["kind"], card["task"]), []).append(outcome)
    return out


def decide(root: str | Path, kind: str, task: str, *, now: float | None = None) -> dict[str, Any]:
    """Show this kind of card for this kind of task? Held after HOLD_AFTER removed/ignored in a row; a pick lifts it."""
    events = _events(root)
    return _decision(events, _outcomes(events, now), kind, task)


def _decision(events, seen, kind, task):
    recent = seen.get((kind, task), [])[-HOLD_AFTER:]
    if len(recent) < HOLD_AFTER or "pick" in recent:
        return {"show": True, "held": False, "recent": recent, "why": ""}
    held_count = sum(1 for row in events if row.get("event") == "held" and row.get("kind") == kind and row.get("task") == task)
    explore = held_count % EXPLORE_EVERY == EXPLORE_EVERY - 1
    words = f"The last {HOLD_AFTER} {KINDS.get(kind, kind)} cards on {TASKS.get(task, task)} were removed or skipped"
    return {"show": explore, "held": True, "explore": explore, "recent": recent,
            "why": words + (": shown once more to check the habit still holds." if explore else ": answered in plain words instead.")}


def device_of(root: str | Path, session: str = "") -> str:
    """The device Paul mostly answers cards from lately (this chat first, then everywhere)."""
    return _device(_events(root), session)


def _device(events, session=""):
    rows = [row for row in events[-400:] if row.get("device") and row.get("event") in {"pick", "remove", "seen"}]
    mine = [row["device"] for row in rows if row.get("session") == session][-10:]
    pool = mine or [row["device"] for row in rows][-20:]
    return max(set(pool), key=pool.count) if pool else ""


def prompt_line(root: str | Path, text: str = "", session: str = "") -> str:
    """The one line an agent gets with its turn while a hold exists, plus the phone note."""
    task = task_kind(text)
    # One snapshot per prompt. Five reads of the same history could exhaust
    # the advisory budget before the model received any of its guidance.
    events = _events(root)
    seen = _outcomes(events)
    held = [kind for kind in ("custom", "first-look", "brief", "comparison") if _decision(events, seen, kind, task)["held"]]
    parts = []
    if held:
        names = ", ".join(KINDS[kind] for kind in held)
        parts.append(f"Cards: the person removed or skipped the last {HOLD_AFTER} {names} cards on {TASKS.get(task, task)}; "
                     "give those choices in plain text this time.")
    if _device(events, session) == "phone":
        parts.append("Lately the person answers cards from their phone: at most three choices, the question first.")
    return (" ".join(parts) + "\n\n") if parts else ""


def board(root: str | Path) -> dict[str, Any]:
    """What the cards learned, in plain words (the tool's answer)."""
    events = _events(root)
    seen = _outcomes(events)
    rows = []
    for (kind, task), results in sorted(seen.items()):
        state = _decision(events, seen, kind, task)
        rows.append({"kind": kind, "task": task, "picked": results.count("pick"), "removed": results.count("remove"),
                     "ignored": results.count("ignored"), "held": state["held"],
                     "line": f"{KINDS.get(kind, kind)} on {TASKS.get(task, task)}: {results.count('pick')} picked, "
                             f"{results.count('remove')} removed, {results.count('ignored')} ignored" + (" (held: plain words instead)" if state["held"] else "")})
    return {"schema": SCHEMA, "rows": rows, "device": _device(events), "holdAfter": HOLD_AFTER, "exploreEvery": EXPLORE_EVERY,
            "note": "Learned from picks, removals and ignored cards only; nobody is asked to label a card."}


# ------------------------------------------------------------------------------------------ tool

DEFINITIONS = [
    ("cards.sense", "What the chat's cards learned from the person's picks, removals and ignored cards, per card kind and task "
     "kind: which kinds are held back (answered in plain words), and the device they answer from. Read-only; pass text "
     "to get the one line an agent should follow before writing its own cards.",
     {"text": {"type": "string", "description": "The request this turn answers (optional)."}}, []),
    ("cards.check", "Run the card-learning contracts in a disposable folder: no model call, about a second.", {}, []),
]
MUTABILITY = {"cards.sense": "read", "cards.check": "read"}


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "cards.check":
        from .card_sense_contracts import self_check
        return self_check()
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    result = board(root)
    if args.get("text"):
        result["taskKind"] = task_kind(str(args["text"]))
        result["agentLine"] = prompt_line(root, str(args["text"])).strip()
    return result
