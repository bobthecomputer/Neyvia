"""Contracts for cards that learn (manuals/cl/cards.cl, tool neyvia.cards.check).

Each contract writes the events the card renderer and Neyvia's own card publisher write (seen, pick, removal, shown,
held) into a disposable, walled folder and reads the decision back: picks keep a card kind; three removals or three
ignored cards in a row hold that kind for that task kind; one held card in five still shows; a pick lifts the hold;
a card read twice counts once; the device Paul answers from shapes the agent's line; the line names what is held in
plain words; and the real turn boundary (intent_brief.begin_work) draws the brief only when the kind is not held.
No model call, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path


def _walled(root: Path) -> Path:
    (root / ".neyvia").mkdir(parents=True, exist_ok=True)
    (root / ".neyvia" / "walled-root").write_text("card sense contracts\n", encoding="utf-8")
    return root


def checks() -> dict[str, bool]:
    from . import card_sense as cs
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-cards-"))
    try:
        out["task_kinds_from_words"] = cs.task_kind("Fix the typo in the README title") == "small-fix" and \
            cs.task_kind("What time is it in Paris?") == "question" and cs.task_kind("") == "general"

        # Picks keep a kind; three removals in a row hold it, with the reason in plain words.
        root = _walled(base / "removals")
        for index in range(3):
            cs.shown(root, f"chat-{index}", f"fl-{index}", "first-look", "open")
            cs.observe(root, f"chat-{index}", f"fl-{index}", "dismiss", kind="first-look", device="desktop")
        cs.shown(root, "chat-k", "br-1", "brief", "open")
        cs.observe(root, "chat-k", "br-1", "answer", kind="brief", device="desktop")
        held = cs.decide(root, "first-look", "open")
        out["three_removals_hold_the_kind"] = held["held"] and not held["show"] and \
            "The last 3 First look cards on open design work were removed or skipped" in held["why"]
        out["picked_kind_keeps_showing"] = cs.decide(root, "brief", "open")["show"] and not cs.decide(root, "brief", "open")["held"]
        out["hold_is_per_task_kind"] = cs.decide(root, "first-look", "small-fix")["show"]

        # One held card in five still shows, so the habit can change back; a pick then lifts the hold.
        shows = []
        for index in range(5):
            state = cs.decide(root, "first-look", "open")
            shows.append(state["show"])
            cs.shown(root, "chat-x", f"held-{index}", "first-look", "open", held=not state["show"])
        out["one_in_five_still_shows"] = shows == [False, False, False, False, True]
        cs.shown(root, "chat-y", "fl-again", "first-look", "open")
        cs.observe(root, "chat-y", "fl-again", "answer", kind="first-look", device="desktop")
        out["a_pick_lifts_the_hold"] = cs.decide(root, "first-look", "open")["show"] and not cs.decide(root, "first-look", "open")["held"]

        # Ignored cards: a newer card in the same chat (or two hours) means the earlier one was skipped.
        ignored = _walled(base / "ignored")
        start = time.time() - 4 * 3600
        for index in range(3):
            cs._append(ignored, {"event": "seen", "session": "chat-i", "card": f"c-{index}", "kind": "custom", "device": "phone", "at": start + index})
        out["ignored_cards_count"] = cs.outcomes(ignored)[("custom", "general")] == ["ignored", "ignored", "ignored"] and \
            cs.decide(ignored, "custom", "general")["held"]

        # A card read every 15 s on two devices is one seen card.
        twice = _walled(base / "twice")
        for _ in range(4):
            cs.observe(twice, "chat-t", "card-t", "read", kind="custom", device="phone")
        out["seen_counts_once"] = sum(1 for row in cs._events(twice) if row["event"] == "seen") == 1

        # The agent's one line: what is held and, when Paul answers from his phone, at most three choices.
        line = cs.prompt_line(ignored, "Change the colours of the home screen")
        out["agent_line_plain_and_device_aware"] = line.startswith("Cards: the person removed or skipped the last 3 Choice cards on everyday tasks") and \
            "give those choices in plain text" in line and "at most three choices" in line and cs.prompt_line(base / "empty", "x") == ""
        board = cs.board(root)
        out["board_says_what_it_learned"] = any(row["kind"] == "first-look" and row["removed"] == 3 and row["picked"] == 1 for row in board["rows"]) and \
            "nobody is asked to label" in board["note"]

        # The real turn boundary: begin_work draws the brief card unless that kind is held for this task kind.
        try:
            from . import intent_brief
            drawn: list[dict] = []
            turn_root = _walled(base / "turns")
            request = ("Build the whole settings page again: every section should explain itself, work on a phone, keep the current "
                       "colours, and add a search box. Also keep folders in order after a restart. Show the version at the bottom.")
            task = cs.task_kind(request)
            original = intent_brief.publish_card
            intent_brief.publish_card = lambda session_id, card, **kwargs: drawn.append(card)
            try:
                intent_brief.begin_work(request, "chat-b1", root=turn_root, turn="run-b1")
                first = [card.get("report") for card in drawn]
                for index in range(3):
                    cs.shown(turn_root, f"chat-r{index}", f"b-{index}", "brief", task)
                    cs.observe(turn_root, f"chat-r{index}", f"b-{index}", "dismiss", kind="brief", device="desktop")
                drawn.clear()
                intent_brief.begin_work(request, "chat-b2", root=turn_root, turn="run-b2")
                second = [card.get("report") for card in drawn]
            finally:
                intent_brief.publish_card = original
            out["turn_boundary_holds_brief"] = "brief" in first and "brief" not in second and \
                any(row["event"] == "held" and row["kind"] == "brief" for row in cs._events(turn_root))
        except Exception as error:  # noqa: BLE001 - name the broken contract, never a traceback
            out["turn_boundary_holds_brief"] = False
            out["turn_boundary_error_" + type(error).__name__] = False
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
