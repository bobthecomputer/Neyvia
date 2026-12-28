"""Contracts for plain reports (manuals/cl/agents.cl, chapter live-overview, tool neyvia.reports.contracts).

Each contract drives the real code path in a disposable folder: the turn-end hook with a recorded transcript shape and
a stand-in broker, the notice outbox, the come-back brief and read state, the triage of an agent's question and the
stall line. No model calls, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path


class _Summary:
    title, project, cwd, archived, background = "Sidebar fix", "Neyvia", "", False, False


class _Broker:
    """The two broker calls the hook makes: read a chat's items, send it a message."""

    def __init__(self, items, accept=True, known=True):
        self.items, self.accept, self.known, self.sent = items, accept, known, []

    def read(self, session_id, limit=40):
        return {"items": self.items}

    def find_summary(self, session_id, refresh=False):
        return _Summary() if self.known else None

    def send(self, session_id, message, request_id, options=None, **kwargs):
        if not self.accept:
            raise RuntimeError("this chat cannot take a message")
        self.sent.append({"session": session_id, "text": message, "sender": kwargs.get("sender")})
        return {"ok": True}


def _item(kind, at, **data):
    return {"kind": kind, "at": at, "data": data}


def _items(reply, *, test_ok=True, looked=False):
    rows = [_item("user", "2026-11-18T10:00:00Z", text="Fix the sidebar"),
            _item("tool", "2026-11-18T10:01:00Z", category="edit", name="Edit", files=["NxSidebar.jsx"], status="ok"),
            _item("tool", "2026-11-18T10:02:00Z", category="command", name="Bash", command="npm run test:frontend",
                  title="npm run test:frontend", status="ok" if test_ok else "error", exitCode=0 if test_ok else 1)]
    if looked:
        rows.append(_item("tool", "2026-11-18T10:03:00Z", category="mcp", name="mcp__Claude_Browser__computer", status="ok"))
    rows.append(_item("assistant", "2026-11-18T10:04:00Z", text=reply))
    return rows


def _walled(root):
    """A disposable root marked as such: inside the running service the state-root override names Paul's live
    state, and an unmarked temp folder would write notices into his real bell (ui_command_bus.state_root)."""
    (root / ".neyvia").mkdir(parents=True, exist_ok=True)
    (root / ".neyvia" / "walled-root").write_text("plain reports contracts\n", encoding="utf-8")
    return root


def checks() -> dict:
    from . import plain_reports as pr
    from .neyvia_notify import _raise_run, notifier
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-plain-"))
    try:
        # 1. One plain summary per turn, stored once, carried by the notice and shown in Recent.
        root = base / "one"
        _walled(root)
        reply = ("Here is what I did. I fixed the sidebar crash in NxSidebar.jsx. The CL contracts pass and the tests pass. "
                 "The layout looks better on phones. Let me know if you want more.")
        event = {"type": "run.state", "state": "completed", "runId": "run-1", "sessionId": "chat-1", "startedAt": "2026-11-18T09:59:00Z"}
        broker = _Broker(_items(reply))
        report = pr.on_turn_end(root, broker, event, _Summary(), reply)
        notice = _raise_run(root, {**event, "endedAt": "2026-11-18T10:05:00Z"}, "Sidebar fix", reply, project="Neyvia", report=report)
        stored = pr.latest(root)["chat-1"]
        out["one_summary_per_turn"] = bool(stored["text"]) and stored["text"] == report["summary"]["text"] and \
            notice is not None and notice.get("summary") == stored["text"] and len(stored["lines"]) <= 3
        out["summary_skips_padding"] = not any(line["text"].lower().startswith(("here is", "let me know")) for line in stored["lines"])

        # 2. Marks: checked only with a real check behind it; claimed; felt; one mark per line.
        marks = {line["text"]: line["mark"] for line in stored["lines"]}
        out["marks_checked_needs_a_real_check"] = any(m == "checked" and "pass" in t for t, m in marks.items())
        out["marks_claim_without_check"] = any(m == "claimed" and "fixed" in t for t, m in marks.items())
        out["marks_felt_is_impression"] = any(m == "felt" and "looks better" in t for t, m in marks.items())
        failing = pr.summarize_turn("All tests pass now.", _items("All tests pass now.", test_ok=False))
        out["failed_test_is_not_checked"] = failing["lines"][0]["mark"] == "claimed"
        out["one_mark_per_line"] = all(line["mark"] in pr.MARKS for line in stored["lines"])
        claimed_only = pr.on_turn_end(base / "one", _Broker([]), {**event, "runId": "run-2"}, _Summary(), "Deployed the change and it is live.")
        live = _raise_run(root, {**event, "runId": "run-2", "endedAt": "2026-11-18T10:06:00Z"}, "Sidebar fix", "Deployed the change and it is live.",
                          project="Neyvia", report=claimed_only)
        out["claimed_result_never_reads_done"] = live is not None and live["title"].endswith("not checked") and live["strength"] == "claimed"

        # 3. No internal words in the summary or the notice.
        out["no_jargon_in_summary"] = not pr.jargon_hits(stored["text"]) and not pr.jargon_hits(notice["title"] + " " + notice["body"])
        out["plain_words_keep_meaning"] = pr.plain_words("All CL contracts pass and the receipt is saved.") == "All checks pass and the record is saved."

        # 4. Unread like mail: the come-back brief lists what finished, failed or needs Paul since he last looked.
        brief = pr.brief(root)
        out["brief_lists_unread"] = brief["unread"] == 1 and brief["items"][0]["sessionId"] == "chat-1" and brief["counts"]["finished"] == 1
        pr.record_turn(root, session_id="chat-2", run_id="run-3", title="Export", state="failed",
                       summary=pr.summarize_turn("", [], "failed", "The render stopped: disk full"))
        brief = pr.brief(root)
        out["brief_counts_failed"] = brief["counts"]["failed"] == 1 and "1 failed" in brief["line"] and brief["items"][0]["sessionId"] == "chat-2"
        after = pr.mark_read(root, "chat-1")
        out["opening_a_chat_reads_it"] = after["unread"] == 1 and all(item["sessionId"] != "chat-1" for item in after["items"])
        out["mark_all_read_clears"] = pr.mark_read(root, everything=True)["unread"] == 0
        time.sleep(0.01)
        pr.record_turn(root, session_id="chat-1", run_id="run-4", title="Sidebar fix", summary=pr.summarize_turn("Fixed the next crash in the list.", []))
        out["new_turn_is_unread_again"] = pr.brief(root)["unread"] == 1

        # 5. Internal questions go back to the agent; real decisions reach Paul.
        root = base / "ask"
        _walled(root)
        ask = "I finished the first part. Should I also run the full test suite?"
        broker = _Broker(_items(ask))
        report = pr.on_turn_end(root, broker, {**event, "runId": "run-5"}, _Summary(), ask)
        quiet = _raise_run(root, {**event, "runId": "run-5", "endedAt": "2026-11-18T10:07:00Z"}, "Sidebar fix", ask, report=report)
        out["internal_question_goes_back"] = report["sentBack"] != "" and len(broker.sent) == 1 and \
            broker.sent[0]["sender"].author == "overseer" and quiet["state"] == "done" and quiet["interrupt"] is False
        again = pr.on_turn_end(root, broker, {**event, "runId": "run-6"}, _Summary(), ask)
        out["second_question_reaches_paul"] = again["sentBack"] == "" and again["state"] == "needs_you" and len(broker.sent) == 1
        real = "The build is ready. Should I push it to main?"
        decision = pr.on_turn_end(base / "ask", _Broker(_items(real)), {**event, "sessionId": "chat-9", "runId": "run-7"}, _Summary(), real)
        asking = _raise_run(base / "ask", {**event, "sessionId": "chat-9", "runId": "run-7", "endedAt": "2026-11-18T10:08:00Z"}, "Release", real, report=decision)
        out["real_decision_reaches_paul"] = decision["state"] == "needs_you" and decision["sentBack"] == "" and             asking is not None and asking["state"] == "needs_you" and "push it to main" in asking["body"]
        closed = pr.on_turn_end(base / "ask", _Broker(_items(ask), accept=False), {**event, "sessionId": "chat-8", "runId": "run-8"}, _Summary(), ask)
        out["chat_that_cannot_take_it_keeps_question"] = closed["state"] == "needs_you" and closed["sentBack"] == ""
        out["triage_examples"] = all(pr.triage_question(q)["owner"] is owner for q, owner in (
            ("Should I also run the tests?", False), ("Do you want me to continue with step 3?", False),
            ("Which file should I edit next?", False), ("Shall I push it to main?", True),
            ("Which colour do you prefer for the header?", True), ("What is the API key for staging?", True),
            ("Is the meeting at 3?", True)))

        # 6. The stall line.
        out["stall_line_plain"] = pr.stall_line(12 * 60000, "the build to finish") == "No progress for 12 min: waiting on the build to finish" \
            and pr.stall_line(130 * 60000, "", "Run tests") == "No progress for 2 h 10 min: last step was Run tests" and pr.stall_line(60000) == ""

        # 7. A question the agent asks through a structured request is one "needs you" row in the brief.
        from .neyvia_notify import _record_question
        root = base / "request"
        _walled(root)
        _record_question(root, {"runId": "run-9", "sessionId": "chat-3"}, {"requestId": "r1", "questions": [{"question": "Which logo do you like?"}]},
                         _Broker([]))
        brief = pr.brief(root)
        out["asked_question_in_brief"] = brief["counts"]["needsYou"] == 1 and "Which logo" in brief["items"][0]["text"]
        with notifier(base / "one").connect() as db:
            feed = [json.loads(row[0]) for row in db.execute("SELECT payload FROM feed")]
        out["notice_carries_lines"] = any(row.get("lines") and row.get("strength") for row in feed)

        # 8. Names and file names are never reworded or lost; the question is read from what Paul saw; a turn whose
        # automatic notice was replaced by the agent's own notice is still in Recent and the brief.
        named = pr.plain_words("Ran proof_runner.py in neyvia-plain-proof and read `proof.json`; the proof passed.")
        out["names_are_kept"] = all(name in named for name in ("proof_runner.py", "neyvia-plain-proof", "`proof.json`")) and \
            "checks passed" in named
        span = pr.summarize_turn("I created `C:\\Users\\user\\demo\\hello.txt`, and reading it back shows the word `hello`.", [])
        out["code_span_kept"] = "hello.txt" in span["text"] and "created ," not in span["text"] and "word hello" in span["text"]
        root = base / "shown"
        _walled(root)
        shown = "I created hello.txt and read it back.\n\nShould I also add a README file?"
        echo = _Broker(_items(shown))
        late = pr.on_turn_end(root, echo, {**event, "sessionId": "chat-s", "runId": "run-10"}, _Summary(), "I created hello.txt and read it back.")
        out["question_from_shown_message"] = late["sentBack"] == "Should I also add a README file?" and len(echo.sent) == 1
        from .neyvia_notify import _describe_run, raise_attention
        root = base / "replaced"
        _walled(root)
        raise_attention(root, "run", "mod-turn", "done", "Claude Code turn", "I wrote the notes.", "/control?chat=chat-r", phase="owner-update")
        turn = {**event, "sessionId": "chat-r", "runId": "run-11", "quiet": True, "startedAt": "2000-01-01T00:00:00Z",
                "endedAt": "2999-01-01T00:00:00Z", "resultText": "I wrote the notes in notes.md and checked the file."}
        _describe_run(root, turn, _Broker(_items(turn["resultText"])))
        with notifier(root).connect() as db:
            rows = [json.loads(row[0]) for row in db.execute("SELECT payload FROM feed")]
        out["turn_recorded_when_notice_replaced"] = "chat-r" in pr.latest(root) and \
            sum("chat=chat-r" in str(row.get("href")) for row in rows) == 1
        # A chat started moments ago (not in the chat list yet) still gets its turn in Recent, titled by its task.
        fresh = {**event, "sessionId": "external:claude-code:pc:new-1", "runId": "run-12", "taskText": "Count the notes\nmore",
                 "workspaceRoot": str(base / "notes-folder"), "endedAt": "2999-01-01T00:00:00Z"}
        _describe_run(root, fresh, _Broker(_items("I counted 3 words in notes.txt."), known=False))
        entry = pr.latest(root).get("external:claude-code:pc:new-1") or {}
        out["new_chat_turn_recorded"] = entry.get("title") == "Count the notes" and entry.get("project") == "notes-folder" and \
            "3 words" in entry.get("text", "")
        # The mod's own turn notice names the chat by its raw id; Neyvia's automatic notice is not added twice.
        raise_attention(root, "run", "mod-turn-2", "done", "Claude Code turn", "I read the notes.", "/control?chat=raw-7", phase="owner-update")
        _describe_run(root, {**turn, "sessionId": "external:claude-code:pc:raw-7", "runId": "run-13"},
                      _Broker(_items(turn["resultText"])))
        with notifier(root).connect() as db:
            hrefs = [str(json.loads(row[0]).get("href")) for row in db.execute("SELECT payload FROM feed")]
        out["mod_notice_raw_id_not_doubled"] = sum("raw-7" in href for href in hrefs) == 1 and \
            "external:claude-code:pc:raw-7" in pr.latest(root)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
