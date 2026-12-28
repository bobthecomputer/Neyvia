"""Contracts for the plan-act-check-repair loop (turn_loop.py), run by the CL manual `turn-loop`.

Every check runs in a disposable folder with no model call: the second checker is replaced by a stand-in that answers
like the real one, and the real checker's command line is read, never started.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class _Verdict:
    """A stand-in for the second checker: answers like the real one, starts nothing."""

    def __init__(self, verdict: str, reason: str = ""):
        self.provider, self.model, self.process, self.skipped = "claude", "stand-in", None, ""
        self.answer = {"provider": "claude", "model": "stand-in", "verdict": verdict, "reason": reason, "seconds": 0.0,
                       "warmSeconds": 0.0, "usage": {}}
        self.asked = 0

    def warm(self):
        pass

    def close(self):
        pass

    def ask(self, prompt):
        self.asked += 1
        self.prompt = prompt
        return dict(self.answer)


class _Warming(_Verdict):
    """The stand-in, also counting starts: like the real checker, warm() starts a process and ask()/close() end it."""

    def __init__(self, verdict: str, reason: str = ""):
        super().__init__(verdict, reason)
        self.warms = self.closes = 0

    def warm(self):
        if self.process is None:
            self.warms += 1
            self.process = "waiting for its prompt"

    def close(self):
        if self.process is not None:
            self.closes += 1
        self.process = None

    def ask(self, prompt):
        self.process = None
        return super().ask(prompt)


def _folder(base: Path, name: str) -> Path:
    folder = base / name
    folder.mkdir(parents=True)
    (folder / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    return folder


def _edit(loop, folder: Path, ident: str = "e1"):
    loop.observe({"tool": "edit", "callId": ident, "status": "started", "input": {"path": "calc.py"}})
    (folder / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    loop.observe({"tool": "edit", "callId": ident, "status": "completed", "input": {"path": "calc.py"}})


def _run(loop, folder: Path, code: str, ident: str = "s1"):
    command = f'"{sys.executable}" -c "{code}"'
    loop.observe({"tool": "shell", "callId": ident, "status": "started", "command": command})
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, shell=True)
    loop.observe({"tool": "shell", "callId": ident, "status": "completed", "command": command, "exitCode": done.returncode,
                  "output": done.stdout + done.stderr})


def _message_contracts(base: Path) -> dict[str, bool]:
    """Exercise the public turn boundary and both live and saved chat projections."""
    import asyncio
    import contextlib
    import io
    from types import SimpleNamespace
    from agents import RunContextWrapper
    from . import turn_loop
    from .connected_sessions.neyvia_items import LiveTurn, turn_items
    from .goal_loop import GoalLoop
    from .neyvia_agent import _worker_function_tool
    from .turn_messages import FINAL_ANSWER, MID_REPORT, mid_report_tool, sdk_message_kind, sdk_answer_end_events
    from .web_backend_receipts import activity_segments_from_timeline
    from .web_backend import _chat_runtime_evidence_from_process

    checks = {}
    goal = GoalLoop(base, "turn-boundary")
    goal.activate("Fix calc.py and ask which file to do next")
    before = dict(goal.state)
    checks["mid_report_continues_active_goal"] = bool(goal.after_round(
        requests=1, pending_question=False, final_output="The first change is ready; checking it now.", message_kind=MID_REPORT))
    checks["final_question_stops_active_goal"] = (goal.after_round(
        requests=1, pending_question=False, final_output="Finished. Which file should I do next?", message_kind=FINAL_ANSWER) is None
        and goal.stop_reason == FINAL_ANSWER and goal.state == before
        and json.loads(goal.path.read_text(encoding="utf-8"))["checkpoint"]["status"] == "active")
    answer = SimpleNamespace(new_items=[], final_output="Done. Should I change anything else?")
    commentary = SimpleNamespace(new_items=[SimpleNamespace(type="message_output_item", raw_item={"phase": "commentary"})], final_output="Checking now.")
    checks["unphased_sdk_answer_is_final"] = (sdk_message_kind(answer) == FINAL_ANSWER
        and sdk_message_kind(commentary) == MID_REPORT and sdk_message_kind(answer, batch_limit=True) is None)
    completed = SimpleNamespace(id="__fake_id__", output=[SimpleNamespace(type="message", id="item-1", phase=None)])
    end = next(sdk_answer_end_events(completed, "actual-response"))
    checks["sdk_message_end_keeps_stream_identity"] = end["data"] == {
        "responseId": "actual-response", "itemId": "item-1", "outputIndex": 0, "messageKind": FINAL_ANSWER}

    folder = _folder(base, "final-boundary")
    loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
    loop.checker = _Verdict("missing", "The file has not run")
    loop.ready()
    _edit(loop, folder)
    cl = {"active": True, "status": "incomplete", "reason": "done() has not passed"}
    send, receipt = loop.finish("Finished the edit. Which file next?", cl=cl, message_kind=FINAL_ANSWER)
    checks["final_answer_never_repairs_open_cl"] = (send is None and not loop.sent_back and loop.checker.asked == 0
        and receipt["verifiedOutcome"] != "done" and receipt["issues"])
    calls = []
    result = turn_loop.codex_rounds(loop, {"output": "Done. Which file next?", "messageKind": FINAL_ANSWER},
        lambda *args: calls.append(args), "Fix calc.py", lambda event: None, cl=lambda: cl, stop_at_final=True)
    checks["native_codex_final_never_restarts"] = (not calls and not loop.sent_back
        and result["output"].startswith("Done. Which file next?")
        and result["turnCompletion"]["filesVersion"] == result["turnCompletion"]["versionHistory"][-1]["version"])

    saved_stream = os.environ.get("NEYVIA_STREAM_EVENTS")
    try:
        os.environ["NEYVIA_STREAM_EVENTS"] = "1"
        output = io.StringIO()
        tool = mid_report_tool(_worker_function_tool)
        with contextlib.redirect_stdout(output):
            posted = json.loads(asyncio.run(tool.on_invoke_tool(RunContextWrapper(context=None), json.dumps({"text": "Checking the result now."}))))
        events = [json.loads(line.removeprefix("FLUXIO_EVENT:")) for line in output.getvalue().splitlines()]
    finally:
        if saved_stream is None:
            os.environ.pop("NEYVIA_STREAM_EVENTS", None)
        else:
            os.environ["NEYVIA_STREAM_EVENTS"] = saved_stream
    checks["mid_report_tool_does_not_wait"] = posted["continues"] is True and posted["messageKind"] == MID_REPORT
    events += [{"kind": "runtime.answer_start", "data": {"itemId": "final"}},
               {"kind": "runtime.answer_delta", "message": "Done. Which file next?", "data": {"itemId": "final"}},
               {"kind": "runtime.answer_end", "data": {"itemId": "final", "messageKind": FINAL_ANSWER}}]
    live = LiveTurn("native:contract", "turn-contract", 0)
    live.apply(events)
    timeline, _, _ = _chat_runtime_evidence_from_process({},
        stdout="\n".join("FLUXIO_EVENT:" + json.dumps(event) for event in events), now="2026-11-10T00:00:00Z", elapsed_ms=1)
    segments = activity_segments_from_timeline(timeline)
    turn = {"turnId": "turn-contract", "role": "assistant", "content": "Done. Which file next?", "metadata": {
        "runtimeResult": {"status": "completed", "turnReceipt": {"activitySegments": segments}}}}
    saved, _ = turn_items(turn, 0)
    live_kinds = [item.data.get("messageKind") for item in live.items.values() if item.kind == "assistant"]
    saved_kinds = [item.data.get("messageKind") for item in saved if item.kind == "assistant"]
    checks["chat_message_kinds_survive_reload"] = live_kinds == saved_kinds == [MID_REPORT, FINAL_ANSWER]
    return {key: bool(value) for key, value in checks.items()}


def version_contracts(base: Path) -> dict:
    """Scripted real loop, immutable artifacts and fact-only pauses; no model calls."""
    from . import best_so_far as store, pause_step, turn_loop
    from .version_loop import VersionLoop
    checks = {}
    folder = _folder(base, "best-version")
    path = folder / "calc.py"
    brief = {"done": [{"id": "math", "check": "math", "text": "Addition gives the right answer"},
                       {"id": "proof", "check": "proof", "text": "The proof is complete"}],
             "keep": ["Keep the public function name"], "onPurpose": ["overlap"], "bold": .5}
    run = VersionLoop("contract-best-" + base.name, brief=brief, rounds=8)
    path.write_text("def add(a,b): return a+b\n", encoding="utf-8")
    first = run.record({"answer": "working addition"}, paths=[path], findings=[
        {"check": "math", "kind": "unusual", "passed": True}, {"check": "proof", "kind": "broken"}])
    path.write_text("def add(a,b): return a-b\n", encoding="utf-8")
    run.record({"answer": "regressed addition"}, paths=[path], findings=[
        {"check": "math", "kind": "broken"}, {"check": "proof", "kind": "broken"}])
    run.record({"answer": "more broken"}, paths=[path], findings=[
        {"check": "math", "kind": "broken"}, {"check": "proof", "kind": "broken"}, {"check": "syntax", "kind": "broken"}])
    delivered = run.deliver()
    checks["intent_delivery_never_regresses"] = delivered["version"] == first and delivered["value"]["answer"] == "working addition"
    checks["intent_snapshot_survives_overwrite"] = Path(store.version(run.run_id, first)["artifacts"][0]["path"]).read_text() == "def add(a,b): return a+b\n"
    pauses = store.run_state(run.run_id)["pauses"]
    checks["intent_pause_facts_no_model"] = pauses[0]["answer"] == "polish_only" and pauses[-1]["answer"] == "change_direction" and all(p["modelCalls"] == 0 for p in pauses)
    checks["intent_keep_list_carried"] = "Addition gives the right answer" in run.continuation() and "Keep the public function name" in run.continuation()
    checks["intent_plateau_stops"] = run.stopped()["stop"] and "Two rounds" in run.stopped()["why"]
    checks["intent_pause_needs_new_evidence"] = pause_step.pause(run.run_id, judge=lambda text: (_ for _ in ()).throw(AssertionError("unexpected model call"))) is None

    done = VersionLoop("contract-done-" + base.name, brief=brief, rounds=4)
    done.record({}, findings=[{"check": "math", "kind": "unusual", "passed": True},
                             {"check": "proof", "kind": "unusual", "passed": True},
                             {"check": "overlap", "kind": "broken"}])
    checks["intent_unusual_on_purpose_do_not_block"] = done.stopped()["stop"] and done.last_pause["answer"] == "stop"
    unknown = VersionLoop("contract-unknown-" + base.name, brief=brief, rounds=2)
    unknown.record({}, findings=[])
    checks["intent_missing_check_not_passed"] = not unknown.stopped()["stop"]
    checks["intent_half_budget_is_evidence"] = unknown.last_pause["trigger"] == "half_budget"
    checks["intent_time_budget_stops"] = store.stop_rule(unknown.run_id, elapsed=1300)["why"] == "The time budget is spent."
    unknown.record({}, findings=[])
    checks["intent_round_budget_stops"] = unknown.stopped()["why"] == "The round budget is spent."
    checks["intent_tie_keeps_newest"] = store.best(unknown.run_id) == store.history(unknown.run_id)[-1]["version"]
    response = '```json\n' + json.dumps({"neyviaUi": "Pause", "report": "pause", "id": "pause-" + store.history(unknown.run_id)[-1]["version"], "state": {}, "pick": {"choice": "polish_only"}}) + '\n```'
    checks["intent_card_reply_parsed"] = pause_step.reply(unknown.run_id, response)["answer"] == "polish_only"

    from types import SimpleNamespace
    from unittest.mock import patch
    taste_id = "contract-taste-" + base.name
    store.configure(taste_id)
    taste_a = store.record(taste_id, [], [])
    taste_b = store.record(taste_id, [], [])
    taste = SimpleNamespace(proven=lambda kind: True, judge=lambda a, b, brief: {"better": "unsure"})
    import grant_agent  # T8 merged: the real module may already be a package attribute, which `from . import` prefers
    with patch.dict(sys.modules, {"grant_agent.taste_judge_pair": taste}), patch.object(grant_agent, "taste_judge_pair", taste, create=True):
        checks["intent_unsure_keeps_tie"] = store.compare(taste_id, taste_b) == {"winner": taste_b, "by": "tie", "why": "Facts tie. Keep the newest version."}
        taste.judge = lambda a, b, brief: {"better": "b", "why": "Recorded pair preference"}
        taste_c = store.record(taste_id, [], [])
        checks["intent_proven_pair_can_win"] = store.compare(taste_id, taste_c)["winner"] == taste_c
        taste.judge = lambda a, b, brief: {"better": "a rating of ten"}
        checks["intent_only_a_or_b_accepted"] = store.compare(taste_id, store.record(taste_id, [], []))["by"] == "tie"
        taste.proven = lambda kind: False
        taste.judge = lambda *a: (_ for _ in ()).throw(AssertionError("unproven taste was called"))
        latest = store.record(taste_id, [], [])
        checks["intent_unproven_taste_silent"] = store.compare(taste_id, latest)["by"] == "tie"
        checks["intent_facts_before_taste"] = store.compare(taste_id, store.record(taste_id, [], [{"check": "failed-run", "kind": "broken"}]))["winner"] == latest

    fresh_id = "contract-fresh-" + base.name
    store.configure(fresh_id, brief=brief)
    store.record(fresh_id, [], [], "WORKING CONVERSATION MUST NOT REACH THE ROLE")
    prompts = []
    def fresh_judge(text):
        prompts.append(text)
        return {"answer": "keep_going", "improve": "Observe the remaining checks", "why": "The brief is still unverified"}
    verdict = pause_step.pause(fresh_id, judge=fresh_judge)
    pause_step.pause(fresh_id, judge=fresh_judge)
    checks["intent_fresh_role_one_call"] = len(prompts) == 1 and verdict["answer"] == "keep_going"
    checks["intent_fresh_role_only_cl_facts"] = all("S pause." + key + "=" in prompts[0] for key in ("brief", "best", "new", "history")) and "WORKING CONVERSATION" not in prompts[0]
    bold_id = "contract-bold-" + base.name
    store.configure(bold_id, brief={**brief, "bold": .9})
    store.record(bold_id, [], [])
    with patch.dict(sys.modules, {"grant_agent.creative_guard": SimpleNamespace(sameness=lambda kind: .95)}):
        checks["intent_measured_go_bolder"] = pause_step.pause(bold_id)["answer"] == "go_bolder"

    # The production repair loop never writes in the person's folder: the last round's files stay, also when the round
    # before it checked better, with what somebody else saved meanwhile; the answer says so and names the saved copies.
    scripted = _folder(base, "scripted-regression")
    loop = turn_loop.start(scripted, route="contract", built_by="codex", request="Fix addition")
    loop.checker = _Verdict("missing", "The result has not been independently confirmed")
    _edit(loop, scripted)
    def worse(prompt, text):
        checks["intent_real_continuation_carries_keep"] = "KeepList" in text
        loop.observe({"tool": "edit", "callId": "e2", "status": "started", "input": {"path": "calc.py"}})
        (scripted / "calc.py").write_text("def add(a,b): return a-b\n", encoding="utf-8")
        (scripted / "notes.txt").write_text("saved by the person meanwhile\n", encoding="utf-8")
        loop.observe({"tool": "edit", "callId": "e2", "status": "completed", "input": {"path": "calc.py"}})
        _run(loop, scripted, "import calc; assert calc.add(2,3)==5", "failed-second-check")
        return {"output": "later broken answer"}
    result = turn_loop.codex_rounds(loop, {"output": "earlier answer"}, worse, "Fix addition", lambda event: None)
    said = result["output"]
    checks["intent_real_loop_keeps_newest_files"] = ("return a-b" in (scripted / "calc.py").read_text() and (scripted / "notes.txt").is_file()
        and said.startswith("later broken answer") and "nothing was put back" in said and result["turnCompletion"]["deliveryPaths"])
    checks["intent_real_loop_records_reason"] = len(result["turnCompletion"]["versionHistory"]) == 2 and bool(result["turnCompletion"]["stopReason"])

    # 18 Nov (robot24): a changed dashboard/auth.py made the store refuse the round ("Cannot snapshot credential
    # material"), the error escaped finish(), and a turn whose final reply had arrived was saved as failed with an empty
    # reply. Now such a file is left out of the saved copies and named in the receipt, and the turn ends as it would.
    named = _folder(base, "secret-named")
    loop = turn_loop.start(named, route="contract", built_by="codex", request="Add a login check")
    loop.checker = _Verdict("holds")
    loop.observe({"tool": "edit", "callId": "a1", "status": "started", "input": {"path": "auth.py"}})
    (named / "auth.py").write_text("def allowed(user):\n    return bool(user)\n", encoding="utf-8")
    loop.observe({"tool": "edit", "callId": "a1", "status": "completed", "input": {"path": "auth.py"}})
    _run(loop, named, "import auth; assert auth.allowed('x'); print('auth ok')", "a2")
    text, receipt = loop.finish("Added the login check and ran it: auth ok.", message_kind="final_answer")
    kept = [a["source"] for row in store.history(loop.run_id) for a in store.version(loop.run_id, row["version"])["artifacts"]]
    checks["intent_secret_named_file_never_fails_turn"] = (text is None and receipt.get("notSnapshotted") == ["auth.py"]
                                                          and "versionError" not in receipt and bool(kept)
                                                          and not any(Path(source).name == "auth.py" for source in kept))
    # Any other error while keeping the saved copies is after-turn work too: the receipt says so, the turn still ends.
    folder = _folder(base, "version-error")
    loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
    loop.checker = _Verdict("holds")
    _edit(loop, folder)
    _run(loop, folder, "from calc import add; assert add(2, 3) == 5; print('add ok')")
    with patch("grant_agent.version_loop.turn_round", side_effect=OSError("the saved-copies folder is full")):
        text, receipt = loop.finish("Fixed add; ran the check: add ok.")
    checks["intent_version_error_never_fails_turn"] = (text is None and "saved-copies folder is full" in receipt.get("versionError", "")
                                                      and any("could not keep a saved copy" in line for line in receipt["proof"]["notChecked"]))
    # And an error anywhere in the after-turn check keeps the reply that arrived, with one plain line under it.
    broken = turn_loop.start(_folder(base, "after-turn-error"), route="contract", built_by="codex", request="Fix addition")
    broken.finish = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("the judge store is locked"))
    after = turn_loop.codex_rounds(broken, {"output": "Fixed add."}, lambda *args: {"output": "not asked"}, "Fix addition",
                                   lambda event: None, stop_at_final=True)
    checks["intent_after_turn_error_keeps_reply"] = (after["output"].startswith("Fixed add.\n\n" + turn_loop.AFTER_TURN_FAILED)
                                                     and after["turnCompletion"]["afterTurnError"].startswith("RuntimeError"))
    return {key: bool(value) for key, value in checks.items()}


def self_check() -> dict:
    from . import turn_loop
    checks: dict[str, bool] = {}
    saved = {k: os.environ.get(k) for k in (turn_loop.OFF_ENV, turn_loop.CHECKER_ENV, turn_loop.ALWAYS_ENV, turn_loop.REWARM_ENV,
                                           turn_loop.CLAUDE_EFFORT_ENV, "NEYVIA_UI_STATE_ROOT")}
    base = Path(tempfile.mkdtemp(prefix="turn-loop-contracts-"))
    try:
        os.environ["NEYVIA_UI_STATE_ROOT"] = str(base / "state")
        os.environ.pop(turn_loop.CHECKER_ENV, None)

        os.environ[turn_loop.OFF_ENV] = "0"
        checks["off_switch_turns_everything_off"] = (turn_loop.start(_folder(base, "off"), route="contract", built_by="codex") is None
                                                     and turn_loop.checker_provider("codex", base / "state") is None)
        os.environ.pop(turn_loop.OFF_ENV, None)

        from .ui_command_bus import UICommandBus
        settings = UICommandBus(base / "state")
        settings.put("settings", {"otherCompanyModels": True})
        checks["checker_is_the_other_provider"] = (turn_loop.checker_provider("codex", base / "state") == "claude"
                                                   and turn_loop.checker_provider("claude", base / "state") == "codex")
        settings.put("settings", {"otherCompanyModels": False})
        checks["checker_stays_with_the_chats_company"] = (turn_loop.checker_provider("codex", base / "state") == "codex"
                                                          and turn_loop.checker_provider("claude", base / "state") == "claude")
        settings.put("settings", {"otherCompanyModels": True})
        checks["a_chat_on_this_pc_has_no_checker"] = turn_loop.checker_provider(
            "qwen3-8b", base / "state", {"models": ["neyvia-agent|local|qwen3-8b"]}) is None
        os.environ[turn_loop.CHECKER_ENV] = "0"
        checks["checker_has_its_own_off_switch"] = turn_loop.checker_provider("codex", base / "state") is None and turn_loop.enabled()
        os.environ.pop(turn_loop.CHECKER_ENV, None)

        claude = turn_loop.Checker("claude", root=base / "state").argv("claude")
        codex = turn_loop.Checker("codex", root=base / "state").argv("codex")
        checks["checker_only_reads"] = (claude[claude.index("--tools") + 1] == "" and "--strict-mcp-config" in claude
                                        and codex[codex.index("--sandbox") + 1] == "read-only" and "mcp_servers={}" in codex)
        # The Claude checker runs at --effort low unless NEYVIA_TURN_CHECKER_CLAUDE_EFFORT names another level; empty leaves
        # Claude Code's own default.
        os.environ[turn_loop.CLAUDE_EFFORT_ENV] = ""
        plain = turn_loop.Checker("claude", root=base / "state").argv("claude")
        os.environ[turn_loop.CLAUDE_EFFORT_ENV] = "high"
        high = turn_loop.Checker("claude", root=base / "state").argv("claude")
        os.environ.pop(turn_loop.CLAUDE_EFFORT_ENV, None)
        default = turn_loop.Checker("claude", root=base / "state").argv("claude")
        checks["claude_checker_effort_switch"] = ("--effort" not in plain and high[high.index("--effort") + 1] == "high"
                                                  and default[default.index("--effort") + 1] == turn_loop.CLAUDE_CHECK_EFFORT == "low")

        checks["verdict_parsing"] = (turn_loop.parse_verdict("PROOF HOLDS\nran it")["verdict"] == "holds"
                                     and turn_loop.parse_verdict("Proof missing: nothing ran calc.py")["reason"] == "nothing ran calc.py"
                                     and turn_loop.parse_verdict("Looks fine to me") is None)
        checks["card_command_drops_work_folder"] = (turn_loop.shown_command('cd "C:/w/task" && python check.py') == "python check.py"
                                                    and turn_loop.shown_command("node a.js") == "node a.js")

        # A chat reply: no scan result, no checker, nothing sent back.
        loop = turn_loop.start(_folder(base, "chat"), route="contract", built_by="codex")
        stand_in = loop.checker = _Verdict("holds")
        text, receipt = loop.finish("The add function lives in calc.py.")
        checks["chat_reply_untouched"] = text is None and receipt.get("chatOnly") is True and stand_in.asked == 0

        # A final reply that is a tool call written as text ran nothing: sent back once, and the card says so; a reply
        # that is JSON data the person asked for stays a chat reply (cxb-05).
        loop = turn_loop.start(_folder(base, "leaked"), route="contract", built_by="codex", request="Write summarize.py")
        loop.checker = _Verdict("holds")
        leaked, first = loop.finish(json.dumps({"cmd": "python - <<'PY'\nprint(1)\nPY", "workdir": "."}))
        again, second = loop.finish('{"cmd":"python summarize.py"}')
        data = turn_loop.start(_folder(base, "json-data"), route="contract", built_by="codex", request="Print the totals as JSON")
        data.checker = _Verdict("holds")
        plain, plain_receipt = data.finish('{"food": 12.5, "rent": 900}')
        checks["leaked_tool_call_sent_back"] = (bool(leaked) and "tool call written as text" in leaked and not first.get("chatOnly")
                                                and again is None
                                                and "the reply is a tool call written as text; nothing in it ran" in second["proof"]["notChecked"]
                                                and plain is None and plain_receipt.get("chatOnly") is True)

        # Native Neyvia over Codex: a CL task with no successful done() is sent back once, naming done(); after the
        # round that calls done() nothing more is sent. With no CL task, a chat reply stays untouched (clmk-1235).
        state = {"cl": {"active": True, "status": "incomplete", "doneStatus": "unverified",
                        "reason": "Explicit successful done required in this run"}}
        rounds = []
        def again(turn_text=None, carry=None):
            rounds.append(turn_text)
            state["cl"] = {"active": True, "status": "completed", "doneStatus": "ok",
                           "goalChecks": [{"name": "files.mkdir", "passed": True, "observed": True}]}
            return {"output": "Made drafts and done() passed.", "toolEvents": ["mcpToolCall"]}
        loop = turn_loop.start(_folder(base, "cl-task"), route="contract", built_by="codex", request="Make drafts with CL")
        loop.checker = _Verdict("holds")
        sent = turn_loop.codex_rounds(loop, {"output": "Created the drafts folder.", "toolEvents": ["mcpToolCall"]}, again,
                                      "Make drafts with CL", lambda event: None, cl=lambda: state["cl"])
        quiet = turn_loop.start(_folder(base, "cl-none"), route="contract", built_by="codex", request="Where is add?")
        untouched = turn_loop.codex_rounds(quiet, {"output": "add is in calc.py."}, again, "Where is add?", lambda event: None,
                                           cl=lambda: {"active": False, "status": "not_applicable"})
        checks["codex_cl_task_sent_back_once"] = (len(rounds) == 1 and "done(\"summary\")" in rounds[0]
                                                  and sent["turnLoop"]["sentBack"] is True and sent["turnCompletion"]["verifiedOutcome"] == "done"
                                                  and untouched["turnCompletion"].get("chatOnly") is True and len(rounds) == 1
                                                  and sent["proof"]["verdict"] == "shown"
                                                  and "CL done() checked files.mkdir effect" in sent["proof"]["checked"])

        # Edited, never ran, says it works: sent back once with the evidence; a second finish never sends back again.
        folder = _folder(base, "unrun")
        loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
        loop.checker = _Verdict("holds")
        _edit(loop, folder)
        text, receipt = loop.finish("Done: fixed add. It works.")
        again, final = loop.finish("Done.")
        checks["edit_without_run_sent_back"] = (bool(text) and receipt["proof"] is None
            and any(issue.get("code") == "unverified" and "calc.py" in issue.get("files", []) for issue in receipt["issues"]))
        checks["one_send_back_only"] = again is None and final["turnLoop"]["sentBack"] is True
        checks["unproven_after_send_back_is_marked"] = (final["proof"]["verdict"] == "partial"
                                                        and any("nothing ran calc.py" in line for line in final["proof"]["notChecked"]))

        # Edited and ran it: proof is the observed run, nothing is sent back, the checker reads the diff.
        folder = _folder(base, "proven")
        loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
        stand_in = loop.checker = _Verdict("holds")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; assert add(2, 3) == 5; print('add ok')")
        text, receipt = loop.finish("Fixed add; ran the check: add ok.")
        checks["observed_run_is_proof"] = (text is None and receipt["verifiedOutcome"] == "done"
                                           and receipt["proof"]["verdict"] == "shown" and bool(receipt["proof"]["checked"]))
        checks["easy_turn_skips_checker"] = stand_in.asked == 0 and receipt["turnLoop"].get("checkerSkipped")

        # With NEYVIA_TURN_CHECKER_ALWAYS=1 the same turn is read by the second checker: the diff and the observed output.
        os.environ[turn_loop.ALWAYS_ENV] = "1"
        folder = _folder(base, "always")
        loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
        stand_in = loop.checker = _Verdict("holds")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; assert add(2, 3) == 5; print('add ok')")
        loop.finish("Fixed add; ran the check: add ok.")
        os.environ.pop(turn_loop.ALWAYS_ENV, None)
        checks["checker_reads_diff_and_evidence"] = (stand_in.asked == 1 and "+    return a + b" in stand_in.prompt
                                                     and "add ok" in stand_in.prompt)

        # A message the person adds while the turn runs (a Codex steer: a second userMessage in the same turn) is part of
        # what the checker judges; the turn's own first message and a send-back turn's input are not (steer-1323).
        os.environ[turn_loop.ALWAYS_ENV] = "1"
        folder = _folder(base, "steered")
        loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
        stand_in = loop.checker = _Verdict("holds")
        said = lambda turn, text: loop.observe_codex("item/completed", {"turnId": turn, "item": {"type": "userMessage",
                                                     "content": [{"type": "text", "text": text}]}})
        said("t1", "Fix add in calc.py")
        _edit(loop, folder)
        said("t1", "Also print the sum.")
        said("t2", "Neyvia sent this turn back once")
        _run(loop, folder, "from calc import add; assert add(2, 3) == 5; print('add ok')")
        listing = "dir /b" if os.name == "nt" else "ls"
        loop.observe({"tool": "shell", "callId": "s2", "status": "started", "command": listing})
        listed = subprocess.run(listing, cwd=folder, capture_output=True, text=True, shell=True)
        loop.observe({"tool": "shell", "callId": "s2", "status": "completed", "command": listing, "exitCode": listed.returncode,
                      "output": listed.stdout})
        _, steered = loop.finish("Fixed add and printed the sum.")
        os.environ.pop(turn_loop.ALWAYS_ENV, None)
        checks["checker_reads_steered_messages"] = (stand_in.asked == 1
                                                    and "Added by the person while it worked: Also print the sum." in stand_in.prompt
                                                    and "Neyvia sent this turn back once" not in stand_in.prompt
                                                    and steered["turnLoop"].get("steers") == 1)
        # A command that exercises no changed file (a folder listing) still reaches the checker as context, never as a check.
        checks["checker_sees_other_commands"] = (f"- ran (does not exercise a changed file) `{listing}` -> exit 0" in stand_in.prompt
                                                 and "calc.py" in stand_in.prompt.split(f"`{listing}`", 1)[1][:400]
                                                 and not any(listing == c.get("command") for c in loop.gate.checks))

        # A run whose output says the tool was missing, behind exit 0 (a pipe): not an easy turn, the checker reads it.
        folder = _folder(base, "masked")
        loop = turn_loop.start(folder, route="contract", built_by="claude")
        stand_in = loop.checker = _Verdict("missing", "go was not found, so nothing ran")
        _edit(loop, folder)
        _run(loop, folder, "import calc; print('go: command not found')")
        text, receipt = loop.finish("Fixed add.")
        checks["masked_failure_still_checked"] = stand_in.asked == 1 and bool(text)

        # A failing check after the change: sent back with the command and its output.
        folder = _folder(base, "failing")
        loop = turn_loop.start(folder, route="contract", built_by="codex")
        loop.checker = _Verdict("holds")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; assert add(2, 3) == 6, 'add gave 5'")
        text, receipt = loop.finish("Done.")
        checks["failed_check_sent_back"] = bool(text) and "last check failed" in text and "add gave 5" in text

        # Stopped right after a tool call with no final answer: sent back to finish.
        folder = _folder(base, "stopped")
        loop = turn_loop.start(folder, route="contract", built_by="codex")
        loop.checker = _Verdict("holds")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; print(add(2, 3))")
        text, receipt = loop.finish("")
        checks["stopped_early_sent_back"] = bool(text) and "stopped before finishing" in text

        # The gate is satisfied but the second checker finds no proof: sent back once with its reason. (Asked even for a clean
        # run here, as with NEYVIA_TURN_CHECKER_ALWAYS=1: the run imports calc but never calls add.)
        os.environ[turn_loop.ALWAYS_ENV] = "1"
        folder = _folder(base, "checker")
        loop = turn_loop.start(folder, route="contract", built_by="codex")
        loop.checker = _Verdict("missing", "the run never called add")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; print('imported')")
        text, receipt = loop.finish("Fixed add.")
        checks["checker_missing_sends_back"] = bool(text) and "the run never called add" in text
        _, final = loop.finish("Fixed add, still not run.")
        checks["checker_missing_is_marked"] = any("second check" in line for line in final["proof"]["notChecked"])

        # The checker objects, the send-back comes back, and the second check does not answer: the objection stands.
        folder = _folder(base, "silent")
        loop = turn_loop.start(folder, route="contract", built_by="codex")
        loop.checker = _Verdict("missing", "only greps were run")
        _edit(loop, folder)
        _run(loop, folder, "print(open('calc.py').read().count('+'))")
        loop.finish("Fixed add.")
        loop.checker.answer = {**loop.checker.answer, "verdict": "skipped", "reason": "the checker did not answer"}
        _, final = loop.finish("Fixed add; checked with grep.")
        checks["silent_second_check_keeps_objection"] = (final["proof"]["verdict"] == "partial"
                                                         and any("only greps were run" in line for line in final["proof"]["notChecked"]))

        # The re-check after a send-back finds its checker already started: the first ask ended the first process, the
        # send-back starts the next one while the repair round works (re-checks ran cold, 3-4 s each). Off: REWARM=0.
        def rewarm(name):
            folder = _folder(base, name)
            loop = turn_loop.start(folder, route="contract", built_by="codex")
            stand_in = loop.checker = _Warming("missing", "the run never called add")
            _edit(loop, folder)
            _run(loop, folder, "from calc import add; print('imported')")
            sent, _ = loop.finish("Fixed add.")
            waiting = stand_in.process is not None
            loop.finish("Fixed add; ran it.")
            return bool(sent), waiting, stand_in
        sent, waiting, stand_in = rewarm("rewarm")
        os.environ[turn_loop.REWARM_ENV] = "0"
        _, cold, off = rewarm("rewarm-off")
        os.environ.pop(turn_loop.REWARM_ENV, None)
        checks["recheck_checker_started_during_repair"] = (sent and waiting and stand_in.warms == 2 and stand_in.asked == 2
                                                          and stand_in.process is None and not cold and off.warms == 1)

        # A repair round that ends without a re-check (it failed) stops the checker started for it, never leaves it waiting.
        folder = _folder(base, "rewarm-unused")
        loop = turn_loop.start(folder, route="contract", built_by="codex")
        stand_in = loop.checker = _Warming("missing", "the run never called add")
        _edit(loop, folder)
        _run(loop, folder, "from calc import add; print('imported')")
        sent, _ = loop.finish("Fixed add.")
        last, _ = loop.finish("", reported="failed", failure=True)
        checks["unused_checker_stopped"] = (bool(sent) and last is None and stand_in.asked == 1 and stand_in.process is None
                                            and stand_in.warms == 2 and stand_in.closes == 1)
        os.environ.pop(turn_loop.ALWAYS_ENV, None)

        # Claude Code's Bash results carry no exit code on success; a clean result still counts as a passing run.
        folder = _folder(base, "claude")
        loop = turn_loop.start(folder, route="contract", built_by="claude")
        loop.checker = _Verdict("holds")
        loop.ready()  # a real model takes seconds before its first tool; the contract waits for the starting scan likewise
        loop.observe_claude_start("t1", "Edit", {"file_path": str(folder / "calc.py")})
        (folder / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        loop.observe_claude_result("t1", "The file has been updated.", False)
        command = f'"{sys.executable}" -c "from calc import add; print(add(2, 3))"'
        loop.observe_claude_start("t2", "Bash", {"command": command})
        output = subprocess.run(command, cwd=folder, capture_output=True, text=True, shell=True).stdout
        loop.observe_claude_result("t2", output, False)
        text, receipt = loop.finish("Fixed add; it prints 5.")
        checks["claude_route_observed"] = text is None and receipt["verifiedOutcome"] == "done"

        # Claude's Read and Grep after a change are readbacks like Codex's Get-Content: enough for a stylesheet.
        folder = base / "claude-css"
        folder.mkdir(parents=True)
        (folder / "site.css").write_text(".btn { color: #2f9e44; }\n", encoding="utf-8")
        loop = turn_loop.start(folder, route="contract", built_by="claude")
        loop.checker = _Verdict("holds")
        loop.ready()
        loop.observe_claude_start("r0", "Read", {"file_path": str(folder / "site.css")})
        loop.observe_claude_result("r0", ".btn { color: #2f9e44; }", False)
        loop.observe_claude_start("e1", "Edit", {"file_path": str(folder / "site.css")})
        (folder / "site.css").write_text(".btn { color: var(--nx-accent); }\n", encoding="utf-8")
        loop.observe_claude_result("e1", "The file has been updated.", False)
        loop.settle()
        loop.observe_claude_start("g1", "Grep", {"pattern": "#2f9e44|var\\(--nx-accent\\)", "path": str(folder / "site.css")})
        loop.observe_claude_result("g1", "1:.btn { color: var(--nx-accent); }", False)
        text, receipt = loop.finish("Replaced the colour; grep shows only the token.")
        checks["claude_readback_counts_for_styles"] = (text is None and receipt["verifiedOutcome"] == "done"
                                                       and receipt["proof"]["verdict"] == "shown")

        # Sent back for an unread stylesheet; the agent greps it in the second round and the checker agrees: proof shown.
        folder = base / "claude-css-late"
        folder.mkdir(parents=True)
        (folder / "site.css").write_text(".btn { color: #2f9e44; }" + chr(10), encoding="utf-8")
        loop = turn_loop.start(folder, route="contract", built_by="claude")
        loop.checker = _Verdict("holds")
        loop.ready()
        loop.observe_claude_start("e1", "Edit", {"file_path": str(folder / "site.css")})
        (folder / "site.css").write_text(".btn { color: var(--nx-accent); }" + chr(10), encoding="utf-8")
        loop.observe_claude_result("e1", "The file has been updated.", False)
        first, _ = loop.finish("Replaced the colour.")
        loop.observe_claude_start("g1", "Grep", {"pattern": "nx-accent", "path": str(folder / "site.css")})
        loop.observe_claude_result("g1", "1:.btn { color: var(--nx-accent); }", False)
        again, receipt = loop.finish("Grep shows the token.")
        checks["late_readback_agreed_is_shown"] = bool(first) and again is None and receipt["proof"]["verdict"] == "shown"

        # Changed logic that was only read back: the checker says missing, so it is still sent back.
        folder = _folder(base, "claude-code-readback")
        loop = turn_loop.start(folder, route="contract", built_by="claude")
        loop.checker = _Verdict("missing", "a readback does not show add works")
        loop.ready()
        loop.observe_claude_start("e1", "Edit", {"file_path": str(folder / "calc.py")})
        (folder / "calc.py").write_text("def add(a, b):" + chr(10) + "    return a + b" + chr(10), encoding="utf-8")
        loop.observe_claude_result("e1", "The file has been updated.", False)
        loop.settle()
        loop.observe_claude_start("r1", "Read", {"file_path": str(folder / "calc.py")})
        loop.observe_claude_result("r1", "def add(a, b):" + chr(10) + "    return a + b", False)
        text, receipt = loop.finish("Fixed add.")
        checks["readback_of_logic_still_sent_back"] = bool(text) and loop.checker.asked == 1 and receipt["proof"] is None

        # Connected Codex chat with an active goal: the goal starts its own next turn, so nothing is sent back on its
        # thread; the same unproven turn without a goal is sent back.
        from . import turn_completion_codex

        class _Adapter:
            def __init__(self, goals):
                self._goals, self.calls = goals, []

            def _rpc(self, method, params, timeout=0):
                self.calls.append(method)
                return {"turn": {"id": "t2"}}

            def _set_turn(self, run, turn_id, turn):
                pass

        class _CodexRun:
            def __init__(self):
                self.thread_id, self.run_id, self.session_id, self.stream = "th1", "r1", "external:codex:x:th1", None
                self.interrupt_requested, self.pending, self.completion_params, self.emitted = False, None, {"threadId": "th1"}, []

            def emit(self, event):
                self.emitted.append(event)

        sent = {}
        for name, goals in (("goal", {"th1": {"status": "active", "objective": "finish"}}), ("plain", {})):
            folder = _folder(base, "codex-" + name)
            loop = turn_loop.start(folder, route="contract", built_by="codex", request="Fix add in calc.py")
            loop.checker = _Verdict("holds")
            loop.ready()
            _edit(loop, folder)
            adapter, run = _Adapter(goals), _CodexRun()
            sent[name] = (turn_completion_codex._finish_loop(adapter, run, loop, "completed"), adapter.calls, run.emitted)
        goal_receipt = (sent["goal"][2] or [{}])[-1]
        checks["active_goal_not_sent_back"] = (sent["goal"][0] is False and not sent["goal"][1]
                                               and (goal_receipt.get("proof") or {}).get("verdict") == "partial"
                                               and sent["plain"][0] is True and sent["plain"][1] == ["turn/start"])

        checks.update(_message_contracts(base))
        checks.update(version_contracts(base))
        rows =(base / "state" / ".agent_control" / "turn-loop" / "receipts.jsonl").read_text(encoding="utf-8").splitlines()
        parsed = [json.loads(row) for row in rows]
        checks["receipts_recorded"] = (len(parsed) >= 4 and all(row["schema"] == turn_loop.SCHEMA for row in parsed)
                                       and any(row["sentBack"] for row in parsed))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(base, ignore_errors=True)
    # 9 Nov: no CL rule stops a turn; the forms agents write run or come back with the fix (cl/guard_contracts.py).
    from .cl.guard_contracts import checks as cl_guard_checks
    checks.update(cl_guard_checks())
    # 10 Nov: a reply the model already gave is never lost; the CL send-back is bounded (keep_replies_contracts.py).
    from .keep_replies_contracts import checks as keep_replies_checks
    checks.update(keep_replies_checks())
    # 17 Nov: a question sent mid-turn is answered at the next step; Codex reasoning shows step by step (midturn_contracts.py).
    from .midturn_contracts import checks as midturn_checks
    checks.update(midturn_checks())
    return {"passed": all(checks.values()), "count": len(checks), "contracts": checks}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
