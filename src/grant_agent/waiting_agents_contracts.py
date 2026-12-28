"""Contracts for waiting on the person (manuals/cl/agents.cl, chapter waiting-for-the-person, tool neyvia.waiting.contracts).

Each contract drives the real sweep in a disposable folder with a stand-in broker and a stand-in evaluator: presence
from given PC signals, the plain why line, owner calls held, the evaluator's go and hold, one decision per question,
Neyvia's answers never becoming standing permission, and the come-back brief listing what was decided. No model
calls, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path


class _Summary:
    title, project, cwd, archived, background = "Sidebar fix", "Neyvia", "", False, False


class _Run:
    def __init__(self, run_id, session_id, pending, state="waiting_approval"):
        self.data = {"runId": run_id, "sessionId": session_id, "state": state, "pendingRequest": pending}
        self.terminal, self.answered, self.cwd = False, set(), "C:/work/neyvia"


class _Broker:
    def __init__(self, live=(), latest=None):
        self._lock = threading.Lock()
        self._live = {run.data["runId"]: run for run in live}
        self.sent, self.answers, self.latest = [], [], latest or {}

    def stored_questions(self):
        return {}

    def find_summary(self, session_id, refresh=False):
        return _Summary()

    def read(self, session_id, limit=60):
        return {"items": [{"kind": "user", "data": {"text": "Fix the sidebar spacing"}},
                          {"kind": "assistant", "data": {"text": "The gap comes from the list padding. Should I use 8 px or 12 px? (12 px matches the tokens)"}}]}

    def latest_run(self, session_id):
        return self.latest.get(session_id, {"state": "completed", "startedAt": "2026-11-19T00:00:00Z", "model": "opus", "permissionMode": "default"})

    def send(self, session_id, message, request_id, options=None, **kwargs):
        self.sent.append({"session": session_id, "text": message, "options": options, "sender": kwargs.get("sender")})
        return {"runId": "run-next"}

    def answer(self, run_id, request_id, response, session_id=None, *, by_owner=True):
        self.answers.append({"run": run_id, "request": request_id, "response": response, "byOwner": by_owner})
        return {"ok": True}


def _walled(root):
    (root / ".neyvia").mkdir(parents=True, exist_ok=True)
    (root / ".neyvia" / "walled-root").write_text("waiting contracts\n", encoding="utf-8")
    from .waiting_agents import save_settings
    save_settings(root, {"enabled": True})  # off on a new installation, which every folder here is
    return root


def _last(hour, minute):
    """The latest time the clock showed this. A fixed date would age out: old questions are left alone."""
    at = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (at if at < datetime.now() else at - timedelta(days=1)).timestamp()


NIGHT, DAY = _last(2, 40), _last(14, 10)
ASLEEP = {"idleSeconds": 3120, "front": "Neyvia.exe", "fullscreen": False}
HERE = {"idleSeconds": 4, "front": "Neyvia.exe", "fullscreen": False}
GAME = {"idleSeconds": 2, "front": "EldenRing.exe", "fullscreen": True}
TYPING = {"idleSeconds": 1, "front": "Code.exe", "fullscreen": False}


def _go(choice="12 px"):
    calls = []

    def call(payload):
        calls.append(payload)
        return {"verdict": "go", "choice": choice, "reason": "12 px matches the spacing tokens and is easy to change."}, {"model": "stand-in"}
    call.calls = calls
    return call


def _hold(payload):
    return {"verdict": "hold", "choice": "", "reason": "This is a matter of taste."}, {"model": "stand-in"}


def _broken(payload):
    raise RuntimeError("no model route")


def checks() -> dict:
    from . import plain_reports as pr
    from . import waiting_agents as wa
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-waiting-"))
    try:
        root = _walled(base / "a")
        # Presence: the time and the PC's signals decide where Paul is and how long to wait.
        asleep = wa.presence(root, now=NIGHT, signals=ASLEEP)
        out["presence_asleep_at_night"] = asleep["state"] == "asleep" and asleep["lateNight"] and asleep["waitMinutes"] == 10
        out["presence_busy_in_fullscreen"] = wa.presence(root, now=DAY, signals=GAME)["state"] == "busy"
        out["presence_elsewhere_typing"] = wa.presence(root, now=DAY, signals=TYPING)["state"] == "elsewhere"
        here = wa.presence(root, now=DAY, signals=HERE)
        out["presence_here_waits_longest"] = here["state"] == "here" and here["waitMinutes"] == 45
        out["presence_unknown_waits_like_here"] = wa.presence(root, now=DAY, signals={"error": "no reading"})["waitMinutes"] == 45
        line = wa.why_line(asleep, 14 * 60)
        out["why_line_plain"] = line.startswith("No answer for 14 min") and "02:40" in line and "asleep" in line and \
            not pr.jargon_hits(line)
        out["why_line_names_game"] = "EldenRing" in wa.why_line(wa.presence(root, now=DAY, signals=GAME), 25 * 60)
        # The owner reads the line, so it says "you", never a name (N9); an agent gets it in the third person.
        lines = [wa.why_line(wa.presence(root, now=when, signals=sig), 25 * 60) for when, sig in
                 ((NIGHT, ASLEEP), (DAY, GAME), (DAY, TYPING), (DAY, HERE), (DAY, {"error": "no reading"}))]
        agent = wa.why_line(asleep, 14 * 60, "the owner")
        out["why_line_speaks_to_you"] = all(" you " in f" {line} " and "Paul" not in line for line in lines) and \
            "the owner is probably asleep" in agent and "Paul" not in agent

        # Owner calls stay with Paul.
        out["owner_calls_held"] = (wa.owner_call("Should I buy the $20 plan?") == "money" and
                                   wa.owner_call("Can you sign in to GitHub for me?") == "access" and
                                   wa.owner_call("Which logo do you prefer?") == "taste" and
                                   wa.owner_call("Please plug in the drive, ok?") == "a physical action" and
                                   wa.owner_call("Shall I push it to main?") != "" and
                                   wa.owner_call("Should I use 8 px or 12 px?") == "")
        out["approval_still_asks_held"] = (wa.owner_call("", {"kind": "approval", "command": "git push --force origin main"}, "C:/work/neyvia") != "" and
                                           wa.owner_call("", {"kind": "approval", "command": "npm run build", "title": "Run npm run build"}, "C:/work/neyvia") == "")

        # An example env file and a connected service's look-up are not his calls; a real env file and a send still are.
        from .owner_trust import still_asks

        def asks(**card):
            return still_asks(card, "C:/work/neyvia")

        out["look_ups_and_example_files_do_not_ask"] = (
            asks(tool="Bash", command="cat .env.example") is None and asks(tool="Bash", command="cat .env") == "credential" and
            asks(tool="mcp__gmail__search_threads", input={"q": "x"}) is None and asks(tool="mcp__stripe__get_invoice", input={"q": "x"}) is None and
            asks(tool="mcp__gmail__send_message", input={"q": "x"}) == "send" and asks(tool="mcp__gmail__get_and_send", input={"q": "x"}) == "send" and
            asks(tool="mcp__shop__get_checkout_link", input={"q": "x"}) == "spend")

        # An ended turn's question: Paul asleep, it waited 14 min, the evaluator agrees, the chat gets the choice.
        sid = "external:claude-code:pc:chat-1"
        pr.record_turn(root, session_id=sid, run_id="run-1", title="Sidebar fix", state="needs_you",
                       summary={"text": "Asks: 8 px or 12 px?", "lines": [], "outcome": "needs_you"}, at=NIGHT - 14 * 60,
                       question="Should I use 8 px or 12 px? (12 px matches the tokens)")
        broker, evaluator = _Broker(), _go()
        done = wa.sweep(root, broker, model_call=evaluator, signals=ASLEEP, now=NIGHT)
        first = done[0] if done else {}
        out["ended_question_decided"] = (len(done) == 1 and not first.get("held") and first.get("choice") == "12 px" and
                                         len(broker.sent) == 1 and "12 px" in broker.sent[0]["text"] and "asleep" in broker.sent[0]["text"])
        out["continue_keeps_chat_settings"] = bool(broker.sent) and broker.sent[0]["options"] == {"model": "opus", "permissionMode": "default"}
        out["evaluator_sees_why_and_request"] = bool(evaluator.calls) and "asleep" in evaluator.calls[0]["why"] and \
            "sidebar" in evaluator.calls[0]["chatRequest"].lower()
        again = wa.sweep(root, broker, model_call=evaluator, signals=ASLEEP, now=NIGHT + 120)
        out["one_decision_per_question"] = again == [] and len(broker.sent) == 1
        brief = pr.brief(root)
        out["brief_lists_decided"] = brief["counts"].get("decided") == 1 and "decided on its own" in brief["line"] and \
            brief["decided"][0]["choice"] == "12 px" and "asleep" in brief["decided"][0]["why"]
        row = pr.latest(root).get(sid) or {}
        out["recent_row_says_decided"] = row.get("outcome") == "decided" and "Decided on its own" in row.get("text", "")

        # Too early: Paul at the PC with Neyvia in front, only 14 min waited: nothing happens.
        root_b = _walled(base / "b")
        pr.record_turn(root_b, session_id=sid, run_id="run-2", title="Sidebar fix", state="needs_you",
                       summary={"text": "Asks", "lines": [], "outcome": "needs_you"}, at=DAY - 14 * 60, question="Should I use 8 px or 12 px?")
        quiet = _Broker()
        out["here_waits_before_deciding"] = wa.sweep(root_b, quiet, model_call=_go(), signals=HERE, now=DAY) == [] and not quiet.sent

        # Owner-only question: held, recorded, never sent, never evaluated.
        root_c = _walled(base / "c")
        pr.record_turn(root_c, session_id=sid, run_id="run-3", title="Plans", state="needs_you",
                       summary={"text": "Asks", "lines": [], "outcome": "needs_you"}, at=NIGHT - 30 * 60,
                       question="Should I buy the $20 Pro plan to get more runs?")
        owner, owner_eval = _Broker(), _go()
        held = wa.sweep(root_c, owner, model_call=owner_eval, signals=ASLEEP, now=NIGHT)
        out["owner_question_held"] = (len(held) == 1 and held[0]["held"] and held[0]["heldWhy"] == "money" and not owner.sent
                                      and not owner_eval.calls)
        out["held_question_in_brief"] = pr.brief(root_c)["held"][0]["heldWhy"] == "money" and \
            (pr.latest(root_c).get(sid) or {}).get("outcome") == "needs_you"

        # Evaluator says hold: nothing is sent, the question stays with Paul.
        root_d = _walled(base / "d")
        pr.record_turn(root_d, session_id=sid, run_id="run-4", title="Sidebar fix", state="needs_you",
                       summary={"text": "Asks", "lines": [], "outcome": "needs_you"}, at=NIGHT - 30 * 60, question="Should we keep going?")
        declined = _Broker()
        result = wa.sweep(root_d, declined, model_call=_hold, signals=ASLEEP, now=NIGHT)
        out["evaluator_hold_keeps_question"] = len(result) == 1 and result[0]["held"] and not declined.sent

        # Evaluator cannot run: only an option the agent marked (Recommended) may go ahead.
        out["no_evaluator_recommended_only"] = (wa.evaluate(root, {"question": "Which port?", "options": ["5173 (Recommended)", "8080"]}, model_call=_broken)["verdict"] == "go"
                                                and wa.evaluate(root, {"question": "Which port?", "options": ["5173", "8080"]}, model_call=_broken)["verdict"] == "hold")

        # A live approval: routine command allowed once, never as Paul (no standing permission); force-push held.
        # Only where the person turned that on: a new installation leaves every approval to them.
        root_e = _walled(base / "e")
        asks = _Run("run-8", sid, {"requestId": "req-8", "kind": "approval", "title": "Run npm run build", "command": "npm run build"})
        by_default, unasked = _Broker([asks]), _go("Allow once")
        wa.sweep(root_e, by_default, model_call=unasked, signals=ASLEEP, now=NIGHT)
        left = wa.sweep(root_e, by_default, model_call=unasked, signals=ASLEEP, now=NIGHT + 11 * 60)
        out["approval_waits_for_you_unless_turned_on"] = (len(left) == 1 and left[0]["held"] and not by_default.answers and not unasked.calls)
        wa.save_settings(root_e, {"answerApprovals": True})
        routine = _Run("run-5", sid, {"requestId": "req-1", "kind": "approval", "title": "Run npm run build", "command": "npm run build"})
        push = _Run("run-6", "external:codex:pc:chat-2", {"requestId": "req-2", "kind": "approval", "title": "Run git push",
                                                           "command": "git push --force origin main"})
        live = _Broker([routine, push])
        first_sweep = wa.sweep(root_e, live, model_call=_go("Allow once"), signals=ASLEEP, now=NIGHT)  # first seen now
        later = wa.sweep(root_e, live, model_call=_go("Allow once"), signals=ASLEEP, now=NIGHT + 11 * 60)
        allowed = [row for row in later if not row["held"]]
        out["approval_waits_then_allowed_once"] = (first_sweep == [] and len(allowed) == 1 and live.answers and
                                                   live.answers[0]["response"]["decision"] == "approve" and live.answers[0]["byOwner"] is False)
        out["force_push_approval_held"] = any(row["held"] and row["kind"] == "approval" and "PC" in row["heldWhy"] for row in later) and \
            all(answer["request"] != "req-2" for answer in live.answers)

        # A chat on a model on this PC: its question waits, and nobody else's model reads it.
        root_g = _walled(base / "g")
        native = "external:neyvia:pc:chat-3"
        pr.record_turn(root_g, session_id=native, run_id="run-9", title="Private", state="needs_you",
                       summary={"text": "Asks", "lines": [], "outcome": "needs_you"}, at=NIGHT - 30 * 60, question="Should I use 8 px or 12 px?")
        private, reader = _Broker(latest={native: {"state": "completed", "startedAt": "2026-11-19T00:00:00Z", "model": "neyvia-agent|local|qwen3-8b"}}), _go()
        stays = wa.sweep(root_g, private, model_call=reader, signals=ASLEEP, now=NIGHT)
        out["local_chat_question_stays_on_this_pc"] = (len(stays) == 1 and stays[0]["held"] and "on this PC" in stays[0]["heldWhy"]
                                                       and not reader.calls and not private.sent)

        # Switched off: nothing happens.
        root_f = _walled(base / "f")
        wa.save_settings(root_f, {"enabled": False})
        pr.record_turn(root_f, session_id=sid, run_id="run-7", title="x", state="needs_you",
                       summary={"text": "Asks", "lines": [], "outcome": "needs_you"}, at=NIGHT - 60 * 60, question="Should I use 8 px?")
        out["switch_off_stops_it"] = wa.sweep(root_f, _Broker(), model_call=_go(), signals=ASLEEP, now=NIGHT) == []

        # The agent-side tool (packs, sub-agents): away + evaluator go → continue; owner call → ask Paul.
        asker = {"app": "claude-code"}
        tool = wa.check(root, "Should I use 8 px or 12 px?", proposal="12 px", waited_minutes=12, model_call=_go(), signals=ASLEEP, asker=asker)
        held_tool = wa.check(root, "Should I pay for the plan?", waited_minutes=60, model_call=_go(), signals=ASLEEP, asker=asker)
        here_tool = wa.check(root, "Should I use 8 px or 12 px?", waited_minutes=2, model_call=_go(), signals=HERE, asker=asker)
        local_reader = _go()
        local_tool = wa.check(root, "Should I use 8 px or 12 px?", waited_minutes=60, model_call=local_reader, signals=ASLEEP, asker={"provider": "local"})
        out["local_agent_check_stays_on_this_pc"] = not local_tool["go"] and "on this PC" in local_tool["heldWhy"] and not local_reader.calls
        out["agent_check_tool"] = tool["go"] and tool["choice"] == "12 px" and not held_tool["go"] and \
            held_tool["heldWhy"] == "money" and not here_tool["go"]
        # A question that goes to Paul carries its context (3 Dec): missing parts are named, a complete one becomes a card.
        from .question_context import check_card
        full = {"why": "The sidebar spacing looked cramped on the phone.", "affects": ["sidebar on every screen"], "unknown": [],
                "options": [{"label": "8 px", "effect": "Denser; matches the overview."}, {"label": "12 px", "effect": "Airier; two fewer rows fit."}],
                "recommended": {"choice": "12 px", "why": "Easier to tap on the phone."}}
        bare = wa.check(root, "Should I use 8 px or 12 px?", waited_minutes=2, model_call=_go(), signals=HERE)
        carded = wa.check(root, "Should I use 8 px or 12 px?", waited_minutes=2, model_call=_go(), signals=HERE, question_context=full)
        out["held_question_carries_context"] = (len(bare["contextMissing"]) == 5 and "card" not in bare and carded["contextMissing"] == []
                                                and check_card(carded["card"])["ok"] and "12 px (recommended)" in carded["card"])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
