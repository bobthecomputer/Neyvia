"""What an agent does once a piece of work is done: one next move, from what this PC knows and what the agent says.

A long run is not a good run by itself. Before this, an agent either stopped at the first "done" or went on adding
things nobody asked for. The questions it should ask are always the same, so they are asked here, in one order, with
no model call:

1. Is it proven? (the recorded steps, and what the agent says it has not checked)  -> prove
2. Is a plan nearly used up?                                                      -> handover
3. Is something asked still missing?                                              -> finish
4. Was what the person meant read wrong?                                          -> redo, keeping what still holds
5. Is what they meant unsure?                                                     -> settle it (their words first, then ask, or take
                                                                                     the reading that is cheapest to change)
6. Would the next thing need their money, access, taste or hands?                 -> wait, with all the rest made ready
7. Can what was asked be better for them?                                         -> improve, one thing at a time
8. Is there something more that serves the goal?                                  -> add it (or only offer it)
9. Has the result been used the way they will use it?                             -> look
10. Otherwise                                                                     -> stop

The person sets two limits: whether agents improve what was asked before stopping (finish, polish) and how much of each
plan is left alone. Both are their record: agents read them and cannot change them. Whether something new is built or
only offered follows the setting they already have for work nobody asked for (Ask first, or do it). Nothing here
blocks a call or a chat.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Any

log = logging.getLogger("neyvia.next")

LEVELS = ("finish", "polish")
ROUNDS = 2              # improvements after what was asked, per message of the person
ACTING_ROUNDS = 6       # the same when they also let agents do work nobody asked for
DEFAULT = {"level": "polish", "reserve": 20}
HARD_STOP = 95          # a plan this full: not even the asked parts are started anew, the work is handed over
NEW_TASK_SECONDS = 43200  # with no message to go by, a count this old belongs to an earlier task
_SETTING = "after-task"
_lock = threading.RLock()


# -- the person's two limits ----------------------------------------------------------------------

def limits(root) -> dict:
    from .owner_trust import owner_record
    try:
        saved = owner_record(root, _SETTING) or {}
    except Exception:  # noqa: BLE001 - unreadable settings mean the careful default, never a failed turn
        log.warning("after-task limits could not be read", exc_info=True)
        saved = {}
    reserve = saved.get("reserve")
    return {"level": saved.get("level") if saved.get("level") in LEVELS else DEFAULT["level"],
            "reserve": reserve if isinstance(reserve, int) and 0 <= reserve <= 90 else DEFAULT["reserve"]}


def command(root, payload: dict[str, Any] | None) -> dict[str, Any]:
    """``{action: get|set, level?, reserve?}``. Only the owner's own page may set."""
    from .owner_trust import save_owner_record
    payload = payload or {}
    action = str(payload.get("action") or "get")
    if action == "set":
        with _lock:
            value = limits(root)
            if "level" in payload:
                if payload["level"] not in LEVELS:
                    raise ValueError("Choose finish or polish")
                value["level"] = payload["level"]
            if "reserve" in payload:
                reserve = payload["reserve"]
                if isinstance(reserve, bool) or not isinstance(reserve, int) or not 0 <= reserve <= 90:
                    raise ValueError("Leave between 0% and 90% of each plan")
                value["reserve"] = reserve
            save_owner_record(root, _SETTING, value)
    elif action != "get":
        raise ValueError("Choose get or set")
    return {"ok": True, **limits(root), "levels": list(LEVELS)}


# -- what this PC knows ----------------------------------------------------------------------------

def _recorded(root, session: str | None) -> dict:
    """What the host holds about this chat: the app, the person's last message and what a quick look finds."""
    if not session:
        return {}
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(session)
    app = parsed[0] if parsed else None
    try:
        from .trajectory_judge import service_for
        from .trajectory_judge.quick import quick_check
        from .trajectory_judge.trajectory import build
        service = service_for(root)
        record = service._resolve("", session)
        steps = build(service._broker(), record, time.monotonic() + 8)["steps"]
        said = [step for step in steps if step.get("kind") == "user" and (step.get("data") or {}).get("author", "person") == "person"]
        look = quick_check(steps, "The work is done.", record.get("state"))
        return {"app": app, "folder": record.get("cwd"), "mark": str(said[-1].get("id")) if said else None,
                "findings": [row for row in look["findings"] if row["kind"] in {"same-failure", "last-command-failed", "changed-after-check",
                                                                              "committed-after-failure", "check-weakened",
                                                                              "check-forced-to-pass", "check-narrowed", "code-knows-the-check"}]}
    except Exception:  # noqa: BLE001 - a chat with no recorded steps is judged on what the agent says
        log.debug("no recorded steps for %s", session, exc_info=True)
        return {"app": app}


def _plan(root, app: str | None) -> tuple[int, str] | None:
    """(percent used, "63% used, 37% left") for the fullest window of this app's plan, when it says."""
    if not app:
        return None
    try:
        from .overseer import _plan_rows, words
        used = [row["usedPercent"] for row in _plan_rows(root) if row.get("app") == app and not row.get("stale")
                and isinstance(row.get("usedPercent"), (int, float)) and not isinstance(row.get("usedPercent"), bool)]
    except Exception:  # noqa: BLE001 - an unreadable plan never stops work
        log.debug("plan limits could not be read", exc_info=True)
        return None
    return (round(max(used)), words(max(used))) if used else None


def _acts(root, folder) -> str:
    """What the person lets agents do without being asked, in this project: suggest, act-and-tell or silent."""
    from types import SimpleNamespace
    from .neyvia_helpers import _bus
    from .neyvia_settings import effective_initiative
    try:
        return effective_initiative(SimpleNamespace(bus=_bus(root)), folder)
    except Exception:  # noqa: BLE001 - unreadable means ask first
        log.warning("the initiative setting could not be read", exc_info=True)
        return "suggest"


def _state(root, session: str | None, mark: str) -> tuple[str, dict]:
    from .neyvia_helpers import _bus
    key = "what-next:" + (session or "here")
    saved = _bus(root).get(key, {}) or {}
    if saved.get("mark") != mark or not mark and time.time() - float(saved.get("at") or 0) > NEW_TASK_SECONDS:
        saved = {"mark": mark, "rounds": 0, "looked": False, "taken": []}
    return key, saved


def _list(value) -> list[str]:
    rows = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return [" ".join(str(row).split())[:300] for row in rows if str(row or "").strip()][:8]


def _wants(root, asked: str) -> list[str]:
    if not asked:
        return []
    from .turn_brief import remembered
    found = remembered(root, asked)
    return [*found.get("wants", []), *found.get("noted", [])][-4:]


# -- the decision ----------------------------------------------------------------------------------

def step(root, args: dict[str, Any] | None = None, *, session: str | None = None, known: dict | None = None,
         plan: tuple[int, str] | None = None, person: str | None = None) -> dict[str, Any]:
    """One next move. ``known``, ``plan`` and ``person`` replace what this PC would read (the contracts use them)."""
    args = args or {}
    owner = limits(root)
    level, reserve = owner["level"], owner["reserve"]
    asked = str(args.get("asked") or "")[:4000]
    unfinished, unproven, better, more = (_list(args.get(name)) for name in ("open", "unproven", "better", "more"))
    doubt, missed = (" ".join(str(args.get(name) or "").split())[:400] for name in ("doubt", "missed"))
    known = _recorded(root, session) if known is None else known
    plan = _plan(root, known.get("app")) if plan is None else plan
    if person is None:
        try:
            from .waiting_agents import presence
            reading = presence(root)
            # Where the PC cannot say whether they are at it, late at night it is taken that they are not.
            person = "asleep" if reading["state"] == "unknown" and reading.get("lateNight") else reading["state"]
        except Exception:  # noqa: BLE001 - presence is a reading, never a reason to fail
            person = "unknown"
    away = person in {"away", "asleep"}
    mark = known.get("mark") or (hashlib.sha256(asked.encode()).hexdigest()[:16] if asked else "")

    with _lock:
        key, state = _state(root, session, mark)
        acts = _acts(root, known.get("folder"))
        allowed = 0 if level == "finish" else ROUNDS if acts == "suggest" else ACTING_ROUNDS
        taken = [row.casefold() for row in state.get("taken", [])]
        better, more = ([row for row in rows if row.casefold() not in taken] for rows in (better, more))  # never the same one twice
        spent = state["rounds"] >= allowed
        low = plan is not None and plan[0] >= 100 - reserve

        def move(name: str, say: str, why: str, **extra) -> dict:
            from .neyvia_helpers import _bus
            _bus(root).put(key, {**state, "at": time.time()})
            answer = {"ok": True, "move": name, "say": say, "why": why, **extra,
                      "limits": {"level": level, "improvements": f'{state["rounds"]} of {allowed}', "person": person,
                                 **({"plan": plan[1]} if plan else {})}}
            if name not in {"stop", "wait", "handover"}:
                answer["then"] = 'Do only that, check it, then call plan(do="next") again.'
            return answer

        findings = known.get("findings") or []
        if findings or unproven:
            what = [*(row["message"] for row in findings), *unproven]
            return move("prove", "Prove this before anything else: " + " ".join(what)[:600],
                        "Work that was never shown to work is not done.",
                        how=(findings[0].get("nextAction") if findings else
                             "Run it or use it as the person would, and read the real output. A claim you cannot check is said as unchecked."))
        if plan is not None and plan[0] >= HARD_STOP:
            return move("handover", "Stop here and write what is done, what is left and the next command, so it goes on after the reset.",
                        f"The plan is {plan[1]}.")
        if unfinished:
            return move("finish", "Finish what was asked: " + "; ".join(unfinished), "Asked parts come before anything better or new.")
        if missed:
            return move("redo", "They meant something else than you built: " + missed.rstrip(".!? ") + ". Keep what still holds and change only the difference.",
                        "A wrong reading rarely makes all of the work worthless.",
                        recycle=["Write what they mean now in one line, with their own words for it.",
                                 "Sort what exists into three: still right as it is, right after a change, not needed.",
                                 "Keep the not needed part on a branch or in a folder and say where. Delete nothing.",
                                 "Change only the difference, then run the checks that passed before, and the new one."])
        if doubt:
            ways = ("Take the reading that is cheapest to change, say in one line that you assumed it, and leave the question for them."
                    if away else
                    "Ask them on a card with your recommended answer first, and meanwhile do the parts that are the same either way.")
            return move("settle", "Settle what they meant: " + doubt, "Building on a wrong reading costs more than asking.",
                        how=["Read their message again, and what they kept or rejected before. If that answers it, say the assumption and go.", ways],
                        **({"wants": wants} if (wants := _wants(root, asked)) else {}))
        if level == "finish":
            return move("stop", _closing(better + more), "You were set to stop once what was asked is done and proven.")
        if low:
            return move("stop", _closing(better + more), f"The plan is {plan[1]} and {reserve}% of it is left alone.")
        if spent:
            return move("stop", _closing(better + more), f"{allowed} improvements after the task is the most for one request.")
        candidate = (better or (more if acts != "suggest" else []))[:1]
        if candidate:
            from .waiting_agents import owner_call
            if held := owner_call(candidate[0]):
                return move("wait", f"Make everything ready for “{candidate[0]}” that can be undone, then ask them on a card.",
                            f"Only they can decide it ({held}).")
            state["rounds"] += 1
            state["taken"] = [*state.get("taken", []), candidate[0]][-20:]
            if better:
                return move("improve", candidate[0], "It makes what they asked for better for them. One at a time, the one they would notice first.")
            return move("add", candidate[0] + " Build it so it can be undone" + (", and say that you added it." if acts == "act-and-tell" else "."),
                        "Nothing asked for is left to improve, and they let agents do work nobody asked for.")
        if more:
            return move("stop", "Do not build these, offer them as suggested tasks: " + "; ".join(more) + ". " + _closing([]),
                        "New features are theirs to choose.")
        if not state["looked"]:
            state["looked"] = True
            return move("look", "Use what you made the way they will: open it, click it, read it. Then call again with better=[at most three "
                                "things they would notice, the most visible first], or with nothing if there are none.",
                        "What is wrong is easier to see in the result than in the work.")
        return move("stop", _closing([]), "Nothing else is worth their time or their plan.")


def _closing(left: list[str]) -> str:
    return ("Report: the result in one line, how it was proven, what you assumed, and the one thing left for them to decide, if any."
            + (" Mention in one line, without doing it: " + "; ".join(left[:3]) + "." if left else ""))


# -- the tool --------------------------------------------------------------------------------------

_DESCRIPTION = ("When the task in hand works, or you wonder whether to go on: one next move and why. Say what you know: open (asked, "
                "not done), unproven (not checked), missed (what they meant instead), doubt (what you are unsure they meant), better "
                "(ways to improve what was asked, the most visible first), more (new things that would serve the goal). It answers "
                "prove, finish, redo, settle, wait, improve, add, look, handover or stop, within the person's limits. No model call.")
_STRINGS = {"type": "array", "items": {"type": "string", "maxLength": 300}, "maxItems": 8}
_PROPERTIES = {"asked": {"type": "string", "maxLength": 4000, "description": "Their request, in their words."},
               "open": _STRINGS, "unproven": _STRINGS, "better": _STRINGS, "more": _STRINGS,
               "doubt": {"type": "string", "maxLength": 400}, "missed": {"type": "string", "maxLength": 400}}


def _session(root) -> str | None:
    """The calling chat, as the host knows it; never an argument of the call."""
    from .trajectory_judge_tools import HOST
    context = HOST.get()
    if not context:
        return None
    try:
        from .agent_message_authority import sender_session
        from .connected_sessions.authors import current_sender
        from .connected_sessions.broker import broker_for
        sender = current_sender()
        return (sender_session(broker_for(context[0]), sender) if sender.author != "person" else None) or context[1]
    except Exception:  # noqa: BLE001 - the move is still given, on what the agent says
        log.debug("the calling chat is unknown", exc_info=True)
        return context[1]


def register_tools(registry, spec_type):
    name = "neyvia.next.step"
    registry._specs[name] = spec_type(
        name=name, description=_DESCRIPTION, category="agents",
        input_schema={"type": "object", "properties": _PROPERTIES, "additionalProperties": False},
        mutability_class="read", parallel_safe=False)
    registry._handlers[name] = lambda args: step(_state_root(registry.root), args, session=_session(registry.root))


def _state_root(root):
    from .waiting_agents import _state_root as where
    return where(root)
