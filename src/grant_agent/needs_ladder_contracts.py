"""Plan 41 L1 contracts: the needs step and one ladder (manuals/cl/needs-ladder.cl).

Run in disposable local state; no model call. The replayed failed turns come from config/needs_ladder_replays.json
(real requests from Neyvia's chat logs where they exist); the live before/after replay against a weak model is
scripts/p41_replay_needs.py, whose results are in plans/41/L1.md.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _cases() -> dict[str, dict]:
    data = json.loads((REPO / "config" / "needs_ladder_replays.json").read_text(encoding="utf-8"))
    return {case["id"]: case for case in data["cases"]}


def _first(answer: dict) -> str:
    rows = answer["needs"]
    return rows[0]["matches"][0]["id"] if rows and rows[0]["matches"] else ""


def _replay(case_id: str) -> bool:
    """The need a weak model writes for the failed turn lands first on the rung that would have prevented the failure,
    and that rung's contrast names the failure itself."""
    from . import needs_ladder as n
    case = _cases()[case_id]
    with tempfile.TemporaryDirectory() as root:
        answer = n.answer(case["needs"], root)
    first = answer["needs"][0]["matches"][0] if answer["needs"][0]["matches"] else {}
    if first.get("id") != case["expectFirst"]:
        return False
    line = first["line"].lower()
    contrast = {"question": ("no buttons",), "signin": ("obscura", "cannot see"),
                "search": ("research.journey",), "research": ("web.search",)}[case_id]
    return all(word in line for word in contrast)


def question_as_prose_replay() -> bool:
    from . import needs_ladder as n
    case = _cases()["question"]
    card = n.ladder("ui:question-card", 2, ".")
    # The weak model is told at the start, and the card says what happens to a prose question.
    told = "questions go through the question tool" in n.instructions("required").lower()
    return _replay("question") and told and "no buttons" in card["notThisOne"] and bool(case["request"])


def signin_pane_hidden_replay() -> bool:
    from . import needs_ladder as n
    card = n.ladder("ui:browser-pane", 2, ".")
    steps = card["how"]
    ordered = steps.find('engine="webview2"') < steps.find('pane.show(kind="browser")') < steps.find("ask_user")
    prefilled = "open a page for Paul to act on" in n.prefill(_cases()["signin"]["request"])
    return _replay("signin") and ordered and prefilled


def search_vs_research_replay() -> bool:
    from .native_tools import NativeToolRegistry
    with tempfile.TemporaryDirectory() as root:
        aliases = " ".join(NativeToolRegistry(Path(root)).describe("web.search").get("aliases") or [])
    return _replay("search") and _replay("research") and "research" not in aliases.lower()


def weak_model_needs_required() -> bool:
    from . import needs_ladder as n
    saved = os.environ.pop("NEYVIA_NEEDS_STEP", None)
    try:
        weak = all(n.needs_mode("opencode-go", m) == "required" for m in ("deepseek-v4.1-flash", "glm-5.3-flash", "claude-haiku-4-5", "gpt-5.6-luna"))
        strong = all(n.needs_mode("x", m) == "optional" for m in ("claude-opus-5-5", "gpt-6.1-sol", "claude-sonnet-5-5"))
        os.environ["NEYVIA_NEEDS_STEP"] = "off"
        off = n.needs_mode("opencode-go", "deepseek-v4.1-flash") == "off"
    finally:
        os.environ.pop("NEYVIA_NEEDS_STEP", None)
        if saved is not None:
            os.environ["NEYVIA_NEEDS_STEP"] = saved
    return weak and strong and off


def first_call_gate() -> bool:
    """A weak model's first non-needs tool call is refused once with the reason; later calls pass (never a loop)."""
    from .neyvia_agent import _needs_gate

    @dataclasses.dataclass
    class Tool:
        name: str
        on_invoke_tool: object

    async def original(context, arguments):
        return "ran"

    class Gateway:
        needs_written: list = []

    gateway = Gateway()
    gated = _needs_gate(Tool("neyvia_native_call", original), gateway)
    first = asyncio.run(gated.on_invoke_tool(None, "{}"))
    second = asyncio.run(gated.on_invoke_tool(None, "{}"))
    gateway2 = Gateway()
    gateway2.needs_written = ["ask Paul"]
    after_needs = asyncio.run(_needs_gate(Tool("x", original), gateway2).on_invoke_tool(None, "{}"))
    return "needs_first" in str(first) and second == "ran" and after_needs == "ran"


def weak_model_slim_start() -> bool:
    from . import needs_ladder as n
    from .manual_first import INSTRUCTIONS
    slim = n.slim_primer()
    return ("L judge v2" in INSTRUCTIONS and "L judge v2" not in slim and "Neyvia UI:" not in slim
            and len(slim) * 4 < len(INSTRUCTIONS) and "neyvia_needs" in slim)


def strong_model_optional() -> bool:
    from . import needs_ladder as n
    text = n.instructions("optional")
    return "optional" in text.lower() and "before anything else" not in text and n.instructions("off") == ""


def taste_behind_level2() -> bool:
    from . import needs_ladder as n
    with tempfile.TemporaryDirectory() as root:
        level1 = n.answer("the design manual for Neyvia's look and themes", root)
    line = next((m["line"] for row in level1["needs"] for m in row["matches"] if m["id"] == "skill:design"), "")
    card = n.ladder("skill:design", 2, ".")
    return bool(line) and "X " not in line and len(card["tasteLines"]) >= 3 and all(t[:2] in {"X ", "M "} for t in card["tasteLines"])


def ladder_three_levels() -> bool:
    from . import needs_ladder as n
    ok = True
    for rung in n.TOOL_RUNGS + n.UI_RUNGS + n.OFFER_RUNGS:
        words = len(rung.line().split())
        card = n.ladder(rung.id, 2, ".")
        source = n.ladder(rung.id, 3, ".")
        ok &= words <= 70 and card["id"] == rung.id and bool(card["use"]) and source["level"] == 3
        ok &= bool(source.get("text") or source.get("next") or source.get("chapters") or source.get("tool"))
    return ok


def memory_slot_open() -> bool:
    """CC1 plugs memory into the same shape: a registered source's rungs appear next to tools, levels 2 and 3 resolve."""
    from . import needs_ladder as n
    rung = n.Rung("memory:ep-1", "memory", "invoice export, 7 Nov", "you built an invoice export on 7 Nov; it stopped at the sign-in.",
                  how="Worked: one file per site. Failed: one script for every site.", source="memory:ep-1")
    saved = n.sources().get("memory")
    n.register_source(n.Source("memory", match=lambda need, root, limit: [rung] if "export" in need else [],
                               card=lambda rid, root: rung if rid == rung.id else None,
                               level3=lambda rid, root: {"source": "memory", "text": "full notes"}))
    try:
        with tempfile.TemporaryDirectory() as root:
            answer = n.answer("past work on the invoice export", root)
            ids = [m["id"] for m in answer["needs"][0]["matches"]]
            card = n.ladder("memory:ep-1", 2, root)
            full = n.ladder("memory:ep-1", 3, root)
    finally:
        if saved is not None:
            n.register_source(saved)
        else:
            with n._LOCK:
                n._SOURCES.pop("memory", None)
    return "memory:ep-1" in ids and card["how"].startswith("Worked") and full["text"] == "full notes"


def contrast_override() -> bool:
    from . import needs_ladder as n
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / ".agent_control" / "ladder" / "contrasts.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"tool:web.search": "learned: research.journey when Paul says 'sources'."}), encoding="utf-8")
        answer = n.answer("quick web lookup", root)
    return "learned: research.journey" in answer["needs"][0]["matches"][0]["line"]


def harness_parity() -> bool:
    from . import needs_ladder as n
    from .manual_first import core_tools
    from .tool_doors import choose, tools_behind
    listed = {row["name"] for row in core_tools()}
    routes = set(json.loads((REPO / "plugins/neyvia/parity.json").read_text(encoding="utf-8"))["tools"])
    with tempfile.TemporaryDirectory() as root:
        names = {h: n.answer("ask Paul a question", root, harness=h)["text"] for h in ("native", "codex", "claude-code")}
    asked = choose("find", {"do": "needs", "needs": "ask a question"}, {"neyvia.needs"}, {})
    return ("neyvia.find" in listed and {"neyvia.needs", "neyvia.ladder"} <= set(tools_behind()) and asked["tool"] == "neyvia.needs" and {"neyvia.needs", "neyvia.ladder", "neyvia.needs-ladder.contracts"} <= routes
            and "neyvia_ask_user" in names["native"] and "neyvia.ask_user" in names["codex"] and "AskUserQuestion" in names["claude-code"])


def needs_line_parsed() -> bool:
    from . import needs_ladder as n
    needs, rest = n.parse_needs_line("needs: ask Paul a question; open a page for him\nHere is the plan.")
    return needs == ["ask Paul a question", "open a page for him"] and rest == "Here is the plan."


def needs_chips_in_chat() -> bool:
    """The chat draws the needs as chips with the steps they belong to, and a tap opens a correction that goes back to the model."""
    web = REPO / "web/src/neyvia/next"
    groups = (web / "nxThreadGroups.js").read_text(encoding="utf-8")
    thread = (web / "NxThread.jsx").read_text(encoding="utf-8")
    chips = (web / "NxNeedsChips.jsx").read_text(encoding="utf-8")
    model = (web / "nxNeedsModel.js").read_text(encoding="utf-8")
    return ("isNeedsCall" in groups and 'type: "needs"' in groups and "NxNeedsChips" in thread
            and "export function needsOf" in model and "steerRun" in chips and 'aria-label' in chips)


CHECKS = {
    "question_as_prose_replay": question_as_prose_replay,
    "signin_pane_hidden_replay": signin_pane_hidden_replay,
    "search_vs_research_replay": search_vs_research_replay,
    "weak_model_needs_required": weak_model_needs_required,
    "first_call_gate": first_call_gate,
    "weak_model_slim_start": weak_model_slim_start,
    "strong_model_optional": strong_model_optional,
    "taste_behind_level2": taste_behind_level2,
    "ladder_three_levels": ladder_three_levels,
    "memory_slot_open": memory_slot_open,
    "contrast_override": contrast_override,
    "harness_parity": harness_parity,
    "needs_line_parsed": needs_line_parsed,
    "needs_chips_in_chat": needs_chips_in_chat,
}


def self_check() -> dict:
    contracts, errors = {}, {}
    for name, check in CHECKS.items():
        try:
            contracts[name] = bool(check())
        except Exception as exc:  # noqa: BLE001 - one failing contract is reported, never hides the others
            contracts[name] = False
            errors[name] = f"{type(exc).__name__}: {str(exc)[:300]}"
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts,
            **({"errors": errors} if errors else {})}
