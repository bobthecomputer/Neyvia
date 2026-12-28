"""Contracts for the morning brief (manuals/cl/morning-brief.cl, tool neyvia.reports.morning_check).

Each contract writes real records the way the service does (plain_reports.record_turn for turn results,
waiting_agents.record for decisions and holds, neyvia_notify.request_attention for an open approval) into a disposable,
walled folder and reads morning_brief.build back: what needs Paul comes first with why it waited, a decision says what
was chosen, why and who agreed, then what the chat finished; finished lines carry proof links and say when nothing
checked them; every chat appears once however many records it left; quiet until back; a chat Paul opened leaves.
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
    (root / ".neyvia" / "walled-root").write_text("morning brief contracts\n", encoding="utf-8")
    return root


def checks() -> dict[str, bool]:
    from . import morning_brief as mb
    from . import plain_reports as pr
    from .waiting_agents import record as waiting_record
    from .neyvia_notify import request_attention
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-morning-"))
    try:
        quiet = _walled(base / "quiet")
        pr.brief(quiet)  # the first reading starts the clock
        empty = mb.build(quiet)
        out["nothing_new_said_plainly"] = empty["items"] == [] and empty["line"] == "Nothing new since you last looked"

        root = _walled(base / "night")
        state = pr._load(root)
        state["startedAt"] = time.time() - 3600  # Paul last looked an hour ago
        pr._save(root, state)
        now = time.time() - 600  # results from the last ten minutes; Paul looks after them
        # Chat A finished with a real check and changed files, over two turns.
        pr.record_turn(root, session_id="chat-a", run_id="a-1", title="Sidebar spacing", project="Neyvia", state="done", at=now,
                       summary={"outcome": "finished", "text": "Moved the sidebar to the 8 px tokens.", "lines": [{"text": "Tokens applied.", "mark": "claimed"}]})
        pr.record_turn(root, session_id="chat-a", run_id="a-2", title="Sidebar spacing", project="Neyvia", state="done", at=now + 5,
                       summary={"outcome": "finished", "text": "Sidebar spacing fixed; the layout check passed.", "changedFiles": 2,
                                "checks": {"passed": 3}, "lines": [{"text": "The layout check passed.", "mark": "checked"}]})
        # Chat B finished but nothing checked it.
        pr.record_turn(root, session_id="chat-b", run_id="b-1", title="Release notes", state="done", at=now + 10,
                       summary={"outcome": "finished", "text": "Wrote the release notes.", "lines": [{"text": "Notes written.", "mark": "claimed"}]})
        # Chat C asked a question and waited, then waiting_agents decided it alone and the chat went on to finish.
        pr.record_turn(root, session_id="chat-c", run_id="c-1", title="Card spacing", state="needs_you", at=now + 20, question="8 px or 12 px?",
                       summary={"outcome": "needs_you", "text": "Should I use 8 px or 12 px?", "lines": []})
        waiting_record(root, {"key": "ask:q-c", "sessionId": "chat-c", "kind": "question", "title": "Card spacing", "project": "",
                              "question": "8 px or 12 px?", "why": "12 px matches the spacing tokens.", "waitedSeconds": 900,
                              "presence": {"away": True}, "held": False, "heldWhy": "", "choice": "12 px",
                              "evaluator": {"verdict": "go", "choice": "12 px", "reason": "It is reversible and matches the tokens.", "by": "evaluator"}})
        pr.record_turn(root, session_id="chat-c", run_id="c-2", title="Card spacing", state="done", at=time.time() + 0.01,
                       summary={"outcome": "finished", "text": "Cards now use 12 px gaps.", "lines": [{"text": "Gaps set.", "mark": "claimed"}]})
        # Chat D: an owner call waiting_agents held, plus the same approval still open in the bell.
        waiting_record(root, {"key": "req:run-d:r1", "sessionId": "chat-d", "kind": "approval", "title": "Publish site", "project": "",
                              "question": "Push the site to production?", "why": "It reaches outside the PC.", "waitedSeconds": 1800,
                              "presence": {"away": True}, "held": True, "heldWhy": "it reaches outside or cannot be undone", "choice": "",
                              "evaluator": {"verdict": "hold", "choice": "", "reason": "", "by": "rules"}})
        request_attention(root, "chat-d", {"requestId": "r1", "title": "Push the site to production?"}, run_id="run-d", title="Publish site")

        brief = mb.build(root)
        by = {row["sessionId"]: row for row in brief["items"]}
        out["one_line_per_chat"] = sorted(by) == ["chat-a", "chat-b", "chat-c", "chat-d"] and len(brief["items"]) == 4 and \
            len(set(brief["keys"])) == 4 and all(key.startswith("chat:") for key in brief["keys"])
        out["needs_you_first_with_why"] = brief["items"][0]["sessionId"] == "chat-d" and by["chat-d"]["section"] == "needs-you" and \
            "Push the site to production" in by["chat-d"]["line"] and "reaches outside" in by["chat-d"]["why"]
        decided = by["chat-c"]
        out["decision_says_choice_why_and_who"] = decided["section"] == "decided" and "Chose 12 px" in decided["line"] and \
            "Then: Cards now use 12 px gaps." in decided["line"] and "matches the spacing tokens" in decided["why"] and \
            "Checked by evaluator" in decided["why"] and any(link["label"] == "Decision record" for link in decided["proof"]) and \
            all(link["href"].startswith("/control?") for link in decided["proof"])
        out["finished_carries_proof_links"] = by["chat-a"]["section"] == "finished" and by["chat-a"]["turns"] == 2 and \
            {link["label"] for link in by["chat-a"]["proof"]} >= {"Open the chat", "Checked (3 passed)", "2 files changed"} and \
            all(link["href"].startswith("/control?") for link in by["chat-a"]["proof"])
        out["unchecked_said_plainly"] = by["chat-b"]["why"].startswith("Not checked yet") and \
            any(link["label"].startswith("Not checked") for link in by["chat-b"]["proof"])
        out["order_needs_decided_finished"] = [row["section"] for row in brief["items"]] == ["needs-you", "decided", "finished", "finished"]
        out["repeats_folded_and_counted"] = brief["foldedRepeats"] >= 3 and brief["line"] == "1 needs you, 1 decided on its own, 2 finished"
        out["what_happened_leaves_the_count_to_the_screen"] = brief["did"] == "1 decided on its own, 2 finished"
        # A report longer than a run keeps still starts at a sentence, and a raw first message is a short name.
        long = "Checked every lecture that United States agencies publish. " * 100
        from .owner_update_text import tail
        from .connected_sessions.titles import tidy_title
        out["a_line_never_starts_inside_a_word"] = len(tail(long, 4000)) <= 4000 and tail(long, 4000).startswith("Checked every") and tail("Short.", 4000) == "Short."
        out["a_first_message_is_a_short_name"] = tidy_title("Okay, so what I want you to do is find the best school laptop for a student who writes a lot and then comp…") == "Find the best school laptop for a student who writes" \
            and tidy_title("Sidebar spacing") == "Sidebar spacing"
        policy = mb.build(root, away=True)["desktop"]
        out["quiet_until_back"] = policy["notify"] == ["chat:chat-d"] and mb.build(root, away=False)["desktop"]["notify"] == ["brief"]

        pr.mark_read(root, "chat-a")
        after = mb.build(root)
        out["opened_chat_leaves_the_brief"] = "chat-a" not in {row["sessionId"] for row in after["items"]} and len(after["items"]) == 3
        out["greeting_by_time"] = mb.build(root, now=time.mktime((2026, 11, 20, 8, 0, 0, 0, 0, -1)))["greeting"] == "Good morning" and \
            mb.build(root, now=time.mktime((2026, 11, 20, 20, 0, 0, 0, 0, -1)))["greeting"] == "While you were away"
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
