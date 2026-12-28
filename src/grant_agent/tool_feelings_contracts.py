"""Executable contracts for how the tools felt (tool_feelings.py) and for agent tool noise (the skill generators).

self_check() runs in a walled temporary folder: it never reads or writes the person's live state, starts no model and
needs no running service. Cited by the @proof lines in manuals/cl/tools-depth.cl and manuals/cl/harness-mods.cl.
"""
from __future__ import annotations

import json
import runpy
import shutil
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = "neyvia.pdf.open"
AUTHORED = {TOOL: "Open a PDF.", "neyvia.notes.list": "List notes."}


def _root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="tool-feelings-contracts-"))
    (root / ".neyvia").mkdir(parents=True)
    (root / ".neyvia" / "walled-root").write_text("tool feelings contracts\n", encoding="utf-8")  # state_root keeps it
    return root


def _refused(call) -> bool:
    try:
        call()
    except ValueError:
        return True
    return False


def check_feelings() -> dict[str, bool]:
    from . import tool_feelings as tf
    checks: dict[str, bool] = {}
    root = _root()
    try:
        tf._names[str(root)] = (time.monotonic() + 3600, {"pdf_open": TOOL, TOOL: TOOL, "notes.list": "neyvia.notes.list"})
        tf._names["authored:" + str(root)] = (time.monotonic() + 3600, dict(AUTHORED))
        rows_path = tf.folder(root) / "felt.jsonl"
        checks["state_stays_in_the_given_folder"] = str(tf.folder(root)).startswith(str(root))

        # Asked only after real tool work, once per chat in the cooldown, never on a continued stop.
        checks["no_question_after_a_turn_without_tool_work"] = tf.stop_ask(root, {"session": "a", "tools": 1}) is None
        ask = tf.stop_ask(root, {"session": "a", "tools": 4, "toolNames": ["Bash", "mcp__neyvia__pdf_open"]})
        checks["question_after_tool_work_says_felt_not_proof"] = bool(ask) and "felt" in ask and "never as proof" in ask
        checks["one_question_per_chat_per_cooldown"] = tf.stop_ask(root, {"session": "a", "tools": 9}) is None
        checks["never_stacked_on_a_continued_stop"] = tf.stop_ask(root, {"session": "b", "tools": 9, "stopHookActive": True}) is None
        checks["a_failed_tool_is_enough_to_ask"] = bool(tf.stop_ask(root, {"session": "c", "tools": 1, "toolErrors": 1}))
        # 11 Dec: loading tools and the pack's lifecycle calls are bookkeeping, not tool work worth a question.
        checks["no_question_after_bookkeeping_only"] = tf.stop_ask(root, {"session": "d", "tools": 4, "neyviaTools": 3, "toolNames": [
            "ToolSearch", "mcp__neyvia__pack_context", "mcp__neyvia__pack_report"]}) is None
        # 11 Dec: the felt note it asks for was reachable only through tools_call, so a Default-mode Neyvia-run Claude chat
        # ended on an approval card for it. Through the remember door it is still that one tool, and no other memory write
        # gets past the card with it.
        from .connected_sessions.claude_stream import quiet_runner_call
        checks["felt_note_needs_no_card"] = 'do="felt"' in tf.ASK and all(
            quiet_runner_call(server + "__remember", {"do": "felt", "notes": []}) and not quiet_runner_call(server + "__remember", {"do": "save", "content": "x"})
            for server in ("mcp__plugin_neyvia_neyvia", "mcp__neyvia"))

        # Records: marked felt, never proof; shape checked; nothing-to-report is a record too.
        checks["unknown_kind_refused"] = _refused(lambda: tf.record(root, {"notes": [{"tool": TOOL, "kind": "angry", "words": "bad"}]}, session="a"))
        checks["empty_words_refused"] = _refused(lambda: tf.record(root, {"notes": [{"tool": TOOL, "kind": "slow", "words": ""}]}, session="a"))
        got = tf.record(root, {"notes": [{"tool": "mcp__neyvia__pdf_open", "kind": "confusing", "words": "I could not tell it needs an absolute path.",
                                          "better": "Opens a PDF on this PC by its full path in the PDF reader, before reading or marking it up."}]},
                        session="a", harness="claude-code")
        stored = [json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines()]
        checks["record_is_marked_felt_never_proof"] = (got["mark"] == "felt" and got["proof"] is False
                                                      and all(row["mark"] == "felt" and row["proof"] is False for row in stored))
        checks["mcp_names_map_to_the_neyvia_tool"] = stored[-1]["tool"] == TOOL
        checks["nothing_to_report_is_kept"] = tf.record(root, {"none": True}, session="c")["recorded"] == 1
        board = tf.board(root)
        checks["board_counts_the_answered_question"] = board["totals"]["asked"] == 2 and board["totals"]["answered"] == 2
        # A scoped Neyvia run answers under its Neyvia chat id, not the Claude Code session the stop gate saw.
        tf.stop_ask(root, {"session": "claude-session-x", "tools": 5})
        tf.record(root, {"none": True}, session="external:neyvia:pc:mod_x")
        checks["answer_under_another_chat_id_still_counts"] = tf.board(root)["totals"]["answered"] == 3
        # The manual's declared answers accept what the tools really return (18 Nov: a closed empty object refused it).
        import jsonschema
        manual = json.loads((REPO / "manuals/tools-depth.manual.json").read_text(encoding="utf-8"))
        actions = manual["chapters"]["tool-feelings"]["actions"]
        answers = {"record": got, "undo": {"ok": False, "error": "x"}, "asking": {"ok": True, "asking": True}}
        checks["manual_returns_accept_the_real_answers"] = all(
            jsonschema.Draft202012Validator(actions[key]["returns"]).is_valid(value) for key, value in answers.items())
        checks["board_is_labelled_felt_not_proof"] = board["mark"] == "felt" and board["proof"] is False and "not proof" in board["explain"]

        # One chat is not enough to add a line to a description; two different chats with a sentence of what it does are.
        checks["one_chat_never_adds_a_line"] = not tf.rewrite_pass(root, authored=AUTHORED) and not tf.active(root)
        tf.record(root, {"notes": [{"tool": TOOL, "kind": "misleading", "words": "It says open but it also needs the reader pane open.",
                                    "better": "Opens the fail-closed semantic receipt integrity pane for the PDF frontier."}]}, session="d")
        jargon_blocked = not tf.active(root)
        applied = tf.rewrite_pass(root, authored=AUTHORED)
        checks["jargon_sentence_never_applied"] = jargon_blocked or all("semantic" not in row["after"] for row in applied)
        if not applied:  # the record's own pass reads the real registry; here the authored text is given
            applied = tf.rewrite_pass(root, authored=AUTHORED)
        current = tf.active(root).get(TOOL)
        checks["two_chats_add_the_plain_sentence"] = bool(current) and current["after"].startswith("Opens a PDF on this PC")
        rows = tf.overlay(root, [{"name": TOOL, "description": AUTHORED[TOOL]}, {"name": "neyvia.notes.list", "description": "List notes."}])
        checks["the_tools_own_description_stays_whole_and_first"] = (rows[0]["description"].startswith(AUTHORED[TOOL] + " ")
                                                                    and rows[0]["description"].endswith(current["after"]) and rows[1]["description"] == "List notes.")

        # Undo: the added line is gone and never comes back.
        undone = tf.undo(root, TOOL)
        checks["undo_takes_the_added_line_off"] = undone["ok"] and not tf.active(root) and tf.overlay(root, [{"name": TOOL, "description": "x"}])[0]["description"] == "x"
        for session in ("e", "f"):
            tf.record(root, {"notes": [{"tool": TOOL, "kind": "confusing", "words": "Still unclear which path it wants.",
                                        "better": current["after"]}]}, session=session)
        checks["undone_sentence_never_returns"] = not tf.rewrite_pass(root, authored=AUTHORED) and not tf.active(root)

        # 15 Dec: twelve tools had lost their description to a wish such as "Say it only judges steps it recorded".
        # A wish from any number of chats is a to-do, and one an older Neyvia stored as a rewrite stops applying unedited.
        wish = "Say that it only judges the steps it recorded, and show the exact call."
        for session in ("g", "h", "i"):
            tf.record(root, {"notes": [{"tool": "notes.list", "kind": "misleading", "words": "It looked clean with nothing recorded.", "better": wish}]}, session=session)
        stored = tf._state(root)
        stored["history"].append({"id": "rw-old", "tool": "neyvia.notes.list", "before": "List notes.", "authored": "List notes.",
                                  "after": wish, "at": "2026-12-13T08:00:00Z", "why": "stored by an older Neyvia"})
        tf._save_state(root, stored)
        shown = tf.overlay(root, [{"name": "neyvia.notes.list", "description": "List notes."}])[0]["description"]
        checks["a_wish_never_reaches_a_description"] = shown == "List notes." and not tf.rewrite_pass(root, authored=AUTHORED)
        asked = next((row for row in tf.todo(root) if row["tool"] == "neyvia.notes.list"), {})
        row = next((row for row in tf.board(root)["tools"] if row["tool"] == "neyvia.notes.list"), {})
        checks["a_wish_is_a_visible_to_do"] = asked.get("chats") == 3 and len(row.get("todo") or []) == 3 and row["todo"][0]["ask"] == wish
        closed = tf.undo(root, close=row["todo"][0]["id"])
        checks["a_to_do_can_be_closed"] = closed["ok"] and len(next(r for r in tf.todo(root) if r["tool"] == "neyvia.notes.list")["asks"]) == 2
        checks["wishes_and_descriptions_told_apart"] = all(tf.describes(text) for text in (
            "Draws flipbook sheets and reports ok when files are written and checks pass.",
            "Takes several readings and prints the lowest.")) and not any(tf.describes(text) for text in (
            "Checks a finished claim against recorded steps; say up front that it needs a neyvia.cl goal.",
            "Return the id first.", "The fit field should be a list.", "Always print the path.", "Each result is nested twice."))

        # The front door (discovery and pack verbs) maps to Neyvia's tools, also for rows stored before the mapping.
        import sys
        import types
        stub = types.SimpleNamespace(NativeToolRegistry=lambda root: types.SimpleNamespace(_specs={}))
        real = sys.modules.get("grant_agent.native_tools")
        front_root = str(root) + "-front"
        try:
            sys.modules["grant_agent.native_tools"] = stub  # type: ignore[assignment]
            tf._names.pop(front_root, None)
            checks["front_door_names_map_to_neyvia_tools"] = (tf.tool_name(front_root, "mcp__neyvia__tools_search") == "neyvia.tools.search"
                                                              and tf.tool_name(front_root, "pack_report") == "neyvia.pack.report")
        finally:
            if real is not None:
                sys.modules["grant_agent.native_tools"] = real
            tf._names.pop(front_root, None)

        # 11 Dec: calls over the "neyvia" MCP server are recorded as "neyvia.<tool>", so every Neyvia tool read
        # "no calls recorded"; and the latest-5000 window let busy tools push quiet ones out. The board reads each
        # tool's own calls under both names.
        from .model_tool_intelligence import ToolFeedbackStore
        from .ui_command_bus import state_root
        store = ToolFeedbackStore(state_root(root))
        for ok in (True, True, False):
            store.record({"callTarget": "neyvia." + TOOL, "ok": ok, "durationMs": 40})
        store.record({"callTarget": TOOL, "ok": True, "durationMs": 20})
        row = next((item for item in tf.board(root)["tools"] if item["tool"] == TOOL), {})
        checks["board_counts_calls_under_the_mcp_server_name"] = (row.get("measured") or {}).get("calls") == 4

        # A call through the tools_call gateway is recorded under the tool it reached, so it counts on that tool's
        # row (judge.quick and helper.start read "no calls recorded" while agents called them all day).
        from .model_tool_intelligence import record_turn_capabilities

        class _Turn:
            original_model, asked, outcome, stepped_up = "m", "open the pdf", "completed", False
            tool_observations = {"c1": {"name": "mcp__neyvia__tools_call", "status": "completed",
                                        "input": {"tool": TOOL.removeprefix("neyvia."), "arguments": {"path": "a.pdf"}}}}

            def receipt(self):
                return {"seconds": 1.0, "costUsd": 0.0}
        record_turn_capabilities(state_root(root), {"app": "claude-code", "runId": "run-gateway", "model": "m"}, _Turn())
        row = next((item for item in tf.board(root)["tools"] if item["tool"] == TOOL), {})
        checks["board_counts_calls_made_through_tools_call"] = (row.get("measured") or {}).get("calls") == 5

        # The board's switch stops the question but keeps the records.
        tf.set_asking(root, False)
        checks["stop_asking_switch_stops_the_question"] = tf.stop_ask(root, {"session": "z", "tools": 9}) is None and tf.board(root)["totals"]["notes"] >= 3
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return checks


def check_skill_noise() -> dict[str, bool]:
    checks: dict[str, bool] = {}
    builder = runpy.run_path(str(REPO / "scripts/build_claude_plugin_skills.py"))
    from .tool_doors import table
    pages = builder["skill_names"]()
    checks["one_page_and_one_per_door"] = pages == ["neyvia", *("neyvia-" + name for name in table())]
    for folder in ("plugins/neyvia", "plugins/neyvia-core"):
        listed = {path.parent.name for path in (REPO / folder / "skills").glob("*/SKILL.md")
                  if "scripts/build_claude_plugin_skills.py" in path.read_text(encoding="utf-8")}
        checks[f"{folder}: no other generated page in the agent skill list"] = listed == set(pages)
    named = {identity for rows in builder["families"]().values() for identity, _ in rows}
    checks["real_manuals_are_named"] = {"forge", "pdf", "workspace", "memory", "neyvia", "agents", "browser"} <= named
    checks["no_case_family_is_named"] = not any(builder["is_case_family"](identity) for identity in named) and len(named) > 100
    checks["no_named_manual_has_an_empty_description"] = builder["empty_descriptions"]() == []
    return checks


def check_mod_turn_bootstrap() -> dict[str, bool]:
    """The stop gate (contracts and the end-of-turn question) needs the mod's bootstrap. Neyvia's stream-mode launches
    reached turns without one (18 Nov), so turn.start bootstraps when session.start did not. Read from the hook source:
    the hooks run inside Claude Code, which this confined check does not start."""
    source = (REPO / "plugins/neyvia/hooks/register.ts").read_text(encoding="utf-8")
    start = source.find("on('turn.start'")
    block = source[start:source.find("on('prompt.submit'", start)] if start >= 0 else ""
    gate = (REPO / "plugins/neyvia/hooks/gate.ts").read_text(encoding="utf-8")
    import types
    from . import tool_feelings as tf
    registry = types.SimpleNamespace(root=REPO, _specs={}, _handlers={})
    tf.register_tools(registry, types.SimpleNamespace)
    classes = {name: spec.mutability_class for name, spec in registry._specs.items()}
    return {"felt_note_needs_no_mutation_grant": classes.get("neyvia.feelings.record") == "none"
                and classes.get("neyvia.feelings.undo") == "workspace_write" and classes.get("neyvia.feelings.asking") == "workspace_write",
            "broken_plugin_store_never_costs_the_bootstrap": "get: key => storeSafe($, () => $.store.get(key), undefined)" in source
                and "keys: () => storeSafe(" in source,
            "mod_bootstraps_at_turn_start_when_session_start_did_not":
                "if (!mod.boot)" in block and "loadBootstrap(io, 'turn.start')" in block and "registerTools(io, boot)" in block,
            # 18 Nov: the screen stopped at the tool receipt (it has a schema too) and showed an empty board.
            "board_screen_reads_past_the_tool_receipt": "value.schema !== BOARD" in (REPO / "web/src/neyvia/next/NxToolFriction.jsx").read_text(encoding="utf-8"),
            "stop_gate_sends_the_turn_tool_counts": "...turnTools()" in gate and "keepAnswer(" in gate}


def check_pack_results() -> dict[str, bool]:
    """Outside agents call tools through the pack MCP server. Claude Code shows the model structuredContent instead of
    the text when both exist, so the tool's own value must be inside it (18 Nov: only the screen-state line came back,
    and the full-toolbelt A/B arm failed two of three tasks on empty results)."""
    checks: dict[str, bool] = {}
    core = runpy.run_path(str(REPO / "plugins/neyvia-core/mcp/neyvia_mcp.py"))
    seen = {"whatPersonSees": "No question card is showing.", "uiVisibility": {"fresh": True}}
    answers = {"neyvia.files.stat": {"ok": True, "result": {"path": "C:/x.cl", "size": 41, "event": {"kind": "x"}, **seen}},
               "neyvia.files.list": {"ok": False, "error": "No such folder", "result": {"ok": False, **seen}}}

    class Stub:
        def request(self, path, body=None, timeout=None):
            return answers[body["tool"]]

    server = core["Server"](Stub())
    server.names = {"tools_call": "tools_call"}
    server.catalog = {name: {"name": name} for name in answers}
    good = server.call("tools_call", {"tool": "neyvia.files.stat", "arguments": {"path": "C:/x.cl"}})
    shown = good.get("structuredContent") or {}
    checks["pack_result_value_reaches_the_model"] = shown.get("size") == 41 and shown.get("path") == "C:/x.cl"
    checks["pack_result_keeps_what_person_sees"] = shown.get("whatPersonSees") == seen["whatPersonSees"] and "event" not in shown
    bad = server.call("tools_call", {"tool": "neyvia.files.list", "arguments": {}})
    checks["pack_failure_reason_reaches_the_model"] = bad.get("isError") is True and (bad.get("structuredContent") or {}).get("error") == "No such folder"
    return checks


def self_check() -> dict:
    checks = {**check_feelings(), **check_skill_noise(), **check_pack_results(), **check_mod_turn_bootstrap()}
    failing = sorted(name for name, passed in checks.items() if not passed)
    return {"ok": not failing, "checks": checks, "failing": failing}


if __name__ == "__main__":
    result = self_check()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
