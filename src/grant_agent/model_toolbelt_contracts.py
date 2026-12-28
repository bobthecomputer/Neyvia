"""Contracts for per-model toolbelts (manuals/cl/toolbelt.cl, tool neyvia.toolbelt.check).

Each contract writes stand-in tool results into a disposable feedback store the way real turns do
(model_tool_intelligence.record_turn_capabilities, including the new per-call seconds) and reads the belt back:
ranking by results not by name, the family prior for a new model, an honest basis line, the explore slot, struggles
named but never removed, felt notes as a tie-breaker only, the chat's turn line and search order, and the picker
lines. No model call, no live state.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path


class _Router:
    def __init__(self, model, observations):
        self.original_model, self.asked, self.outcome, self.stepped_up = model, "Fix the sidebar spacing in the chat list", "completed", False
        self.tool_observations = observations

    def receipt(self):
        return {"seconds": 12.0, "costUsd": 0.0}


def _calls(store, model, tool, ok, bad=0, args_bad=0, ms=0, obstacle=""):
    for index in range(ok + bad):
        good = index < ok
        store.record({"callTarget": tool, "ok": good, "argumentValid": not (not good and index - ok < args_bad),
                      "durationMs": ms, "metadata": {"model": model, "provider": "x", "taskId": f"t-{model}-{tool}-{index}",
                                                      "harnessObstacle": "" if good else (obstacle or "tool-execution")}})


def checks() -> dict[str, bool]:
    from . import model_toolbelt as mt
    from .model_tool_intelligence import ToolFeedbackStore, record_turn_capabilities
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-toolbelt-contracts-"))
    try:
        empty = mt.recommend(base / "empty", "gemini-4-neon")
        out["empty_store_says_so"] = empty["basis"] == "none" and empty["tools"] == [] and "No tool results for Gemini 4 Neon yet" in empty["line"]

        root = base / "state"
        store = ToolFeedbackStore(root)
        # A model with its own numbers: fast reliable reads, a slow but reliable search, a tool it gets wrong.
        _calls(store, "gpt-6.1-sol", "neyvia.workspace.read", 20)
        _calls(store, "gpt-6.1-sol", "neyvia.tools.search", 10, ms=9000)
        _calls(store, "gpt-6.1-sol", "neyvia.forge.new", 3, bad=7, args_bad=5, obstacle="argument-schema")
        _calls(store, "gpt-6.1-sol", "mcp__neyvia__laya_glance", 6)
        # The Gemini family: Hydrogen has history, Neon is new today.
        _calls(store, "gemini-4-hydrogen", "neyvia.workspace.read", 12)
        _calls(store, "gemini-4-hydrogen", "neyvia.design.check", 15, bad=1)
        _calls(store, "gemini-4-hydrogen", "neyvia.terminal.exec", 3, bad=6, args_bad=6, obstacle="argument-schema")
        _calls(store, "gemini-4-neon", "neyvia.workspace.read", 2)
        # Others use a tool Neon never tried (the explore slot's pool).
        _calls(store, "claude-sonnet-5-5", "neyvia.atlas.look", 9)
        _calls(store, "claude-sonnet-5-5", "neyvia.workspace.read", 9)

        own = mt.recommend(root, "gpt-6.1-sol", day="2026-11-20")
        tools = [row["tool"] for row in own["belt"]]
        out["own_basis_ranks_by_results"] = own["basis"] == "own" and tools[:1] == ["workspace.read"] and "forge.new" not in tools \
            and tools.index("laya_glance") < tools.index("tools.search")
        out["struggles_named_with_reason"] = any(row["tool"] == "forge.new" and "wrong argument" in row["why"] and "argument-schema" in row["why"]
                                                 for row in own["struggles"])
        out["one_spelling_per_tool"] = mt.tool_name("mcp__neyvia__laya_glance") == "laya_glance" and mt.tool_name("neyvia.forge.new") == "forge.new"

        neon = mt.recommend(root, "neyvia-agent|gemini|gemini-4-neon", day="2026-11-20")
        out["family_prior_for_new_model"] = neon["basis"] == "family" and neon["ownCalls"] == 2 and "by Gemini models" in neon["line"] \
            and neon["belt"][0]["tool"] in {"design.check", "workspace.read"} and "terminal.exec" not in [r["tool"] for r in neon["belt"]]
        out["explore_slot_rarely_tried"] = bool(neon["explore"]) and neon["explore"]["tool"] not in [r["tool"] for r in neon["belt"]] \
            and "rarely tried" in neon["explore"]["why"]

        stranger = mt.recommend(root, "mistral-large-3", day="2026-11-20")
        out["everyone_basis_says_so"] = stranger["basis"] == "everyone" and "none of its own yet" in stranger["line"]

        # Never a cage: the search keeps every match, belt tools first.
        rows = [{"name": "neyvia.terminal.exec"}, {"name": "neyvia.forge.new"}, {"name": "neyvia.design.check"}, {"name": "neyvia.workspace.read"}]
        ordered = mt.belt_first(rows, ",".join(neon["tools"]))
        out["belt_first_drops_nothing"] = len(ordered) == len(rows) and {r["name"] for r in ordered} == {r["name"] for r in rows} \
            and ordered[0]["name"] in {"neyvia.design.check", "neyvia.workspace.read"} and mt.belt_first(rows, "") == rows

        # Felt notes only break ties: friction on one of two equal tools puts the other first.
        tie = base / "tie"
        tie_store = ToolFeedbackStore(tie)
        _calls(tie_store, "kimi-k3", "neyvia.alpha.read", 10)
        _calls(tie_store, "kimi-k3", "neyvia.beta.read", 10)
        from .tool_feelings import record as felt_record
        felt_record(tie, {"notes": [{"tool": "neyvia.alpha.read", "kind": "confusing", "words": "The path argument was unclear."}],
                          "model": "kimi-k3"}, session="s1", harness="native")
        tied = mt.recommend(tie, "kimi-k3", day="2026-11-20")
        out["felt_is_tie_breaker_only"] = [r["tool"] for r in tied["belt"]][:2] == ["beta.read", "alpha.read"] and tied["belt"][1].get("felt") == 2

        # The chat's turn line and the picker line.
        line = mt.turn_line(root, "gpt-6.1-sol", "Please refactor the sidebar so folders keep their order after a restart")
        out["turn_line_belt_first_catalog_open"] = line.startswith("Neyvia toolbelt for GPT-6.1 Sol") and "neyvia.tools.search" in line \
            and mt.turn_line(root, "gpt-6.1-sol", "hi") == ""
        # 21 Nov: the line had become every new chat's title. The chat's visible words (and so its title) drop it.
        from .memory_recall import visible_chat_text
        asked = "Please refactor the sidebar so folders keep their order after a restart"
        out["turn_line_never_the_title"] = visible_chat_text(line + asked) == asked
        picked = mt.picker_lines(root, ["gemini-4-neon", "gpt-6.1-sol"])
        out["picker_lines_measured"] = picked["gemini-4-neon"]["basis"] == "family" and picked["gpt-6.1-sol"]["line"].startswith("Works best on GPT-6.1 Sol") \
            and "calls" in picked["gpt-6.1-sol"]["line"]

        # Real turns now time each tool: record_turn_capabilities writes the seconds the toolbelt reads.
        timed = base / "timed"
        router = _Router("gemini-4-neon", {"call-1": {"name": "neyvia.workspace.read", "status": "completed", "_startedAt": 100.0, "_completedAt": 101.25}})
        try:
            record_turn_capabilities(timed, {"app": "neyvia", "runId": "run-1", "model": "gemini-4-neon"}, router)
            timed_rows = [r for r in ToolFeedbackStore(timed).recent() if r["callTarget"] == "neyvia.workspace.read"]
            out["tool_seconds_recorded"] = bool(timed_rows) and timed_rows[0]["durationMs"] == 1250 and \
                "about 1." in mt._why(mt.measure(timed)["models"]["gemini-4-neon"]["workspace.read"])
        except Exception as error:  # noqa: BLE001 - report which contract broke, not a traceback
            out["tool_seconds_recorded"] = False
            out["tool_seconds_error_" + type(error).__name__] = False
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
