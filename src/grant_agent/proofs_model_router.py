"""Prove per-step model routing (model_router.py and its broker, settings and benchmark wiring).

Every case runs the real router on the normalized chat items the adapters emit (tool items with category, status and
exit code; assistant text streamed as item.delta), with no model and no service. Whether routing makes a cheap model
deliver better work is measured by scripts/real_task_bench.py on real models, not claimed here.
"""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("model-routing.table", "model-routing.hand-picked-kept", "model-routing.off-switch",
             "model-routing.step-up", "model-routing.final-check", "model-routing.side-run", "model-routing.wired")


def _require(ok, contract, why):
    if not ok:
        raise AssertionError(f"{contract}: {why}")


def _options(**fields):
    base = dict(model="claude-haiku-5-5", routing=None, model_picked=False, tool_scope=None, fork_from=None,
                permission_mode="bypassPermissions")
    return SimpleNamespace(**{**base, **fields})


class _Feed:
    """Emit adapter-shaped events into a router."""

    def __init__(self, router):
        self.router, self.n = router, 0

    def tool(self, category, status, command="", exit=None, files=(), name="", output=None):
        self.n += 1
        ident = f"t{self.n}"
        if output is None:
            output = "AssertionError: expected 4" if status == "error" else "ok"
        for state in ("running", status):
            self.router.observe({"type": "item.updated", "item": {"id": ident, "kind": "tool", "data": {
                "category": category, "name": name, "status": state, "input": command, "exitCode": exit if state != "running" else None,
                "output": output, "files": list(files)}}})

    def say(self, text):
        self.n += 1
        ident = f"a{self.n}"
        self.router.observe({"type": "item.added", "item": {"id": ident, "kind": "assistant", "data": {"text": ""}}})
        self.router.observe({"type": "item.delta", "itemId": ident, "textDelta": text})


def _table_case():
    from .model_router import DEFAULTS, STEPS, merged, table, validate
    rows = table(None, "claude-code")
    _require([r["step"] for r in rows] == list(STEPS), "model-routing.table", "every step has one row")
    _require(all(r["why"] and r["model"] for r in rows), "model-routing.table", "each row names a model and why")
    _require({r["step"]: r["tier"] for r in rows} == {"work": "cheap", "repair": "cheap", "step-up": "strong",
                                                      "hand-back": "cheap", "final-check": "strong"},
             "model-routing.table", "volume on the cheap model, key moments on the strong one")
    _require(DEFAULTS["enabled"] is False, "model-routing.table", "routing is off until the owner turns it on")
    changed = validate({}, {"enabled": True, "models": {"claude-code": {"cheap": "claude-sonnet-5-5"}}})
    _require(changed["enabled"] and changed["models"]["claude-code"] == {"cheap": "claude-sonnet-5-5", "strong": "claude-opus-5-5"},
             "model-routing.table", "a settings patch changes one model and keeps the rest")
    for bad in ({"steps": {"work": "giant"}}, {"enabled": "yes"}, {"maxSteps": 99}, {"surprise": 1}, {"strongIn": {"x": "y"}}):
        try:
            validate({}, bad)
        except ValueError:
            continue
        raise AssertionError("model-routing.table: accepted " + json.dumps(bad))
    return {"rows": [(r["step"], r["tier"], r["model"]) for r in rows], "default": merged({})["enabled"]}


def _decide_case(monkey_env):
    from .model_router import decide, merged
    on, off = merged({"enabled": True}), merged({})
    seen = {
        "picked, settings on": decide("claude-code", _options(model_picked=True), on),
        "picked, turn on": decide("claude-code", _options(model_picked=True, routing="on"), off),
        "not picked, settings on": decide("claude-code", _options(), on),
        "not picked, settings off": decide("claude-code", _options(), off),
        "turn off": decide("claude-code", _options(routing="off"), on),
        "scoped": decide("claude-code", _options(tool_scope={"name": "read-only"}), on),
        "unknown app": decide("opencode", _options(routing="on"), on),
    }
    _require(seen["picked, settings on"][0] is False, "model-routing.hand-picked-kept", "a hand-picked model was replaced")
    _require(seen["picked, turn on"][0] is True, "model-routing.hand-picked-kept", "turning routing on for a turn routes it")
    _require(seen["not picked, settings on"][0] and not seen["not picked, settings off"][0], "model-routing.hand-picked-kept",
             "the owner setting decides chats with no picked model")
    _require(not seen["turn off"][0] and not seen["scoped"][0] and not seen["unknown app"][0],
             "model-routing.hand-picked-kept", "off turns, scoped turns and apps without a pair keep their model")
    monkey_env("NEYVIA_MODEL_ROUTING", "0")
    try:
        _require(decide("claude-code", _options(routing="on"), on)[0] is False, "model-routing.off-switch",
                 "NEYVIA_MODEL_ROUTING=0 must stop routing even for a turn that asks for it")
    finally:
        monkey_env("NEYVIA_MODEL_ROUTING", None)
    return {key: value[1] for key, value in seen.items()}


def _step_up_case():
    from .model_router import DEFAULTS, Router, merged
    router = Router("neyvia", merged({}), _options(model="x", routing="on"), "fix the failing test", "test")
    feed = _Feed(router)
    _require(router.first().endswith("gpt-6-luna"), "model-routing.step-up", "the work starts on the cheap model")
    feed.tool("edit", "ok", files=["cache.py"]); feed.tool("command", "error", "python test_cache.py", 1); feed.say("Fixed it.")
    message, model = router.next_step()
    _require(router.steps[-1]["step"] == "repair" and model.endswith("gpt-6-luna") and "python test_cache.py" in message,
             "model-routing.step-up", "a first failed check is repaired by the cheap model with the coach's evidence")
    feed.tool("edit", "ok", files=["cache.py"]); feed.tool("command", "error", "python test_cache.py", 1); feed.say("Done now.")
    message, model = router.next_step()
    _require(router.steps[-1]["step"] == "step-up" and model.endswith("gpt-6.1-sol"), "model-routing.step-up",
             "the same failure twice steps up to the strong model")
    _require("what was tried so far" in message and "repair" in message, "model-routing.step-up",
             "the step-up carries a note of what was tried")
    feed.tool("edit", "ok", files=["cache.py"]); feed.tool("command", "ok", "python test_cache.py", 0); feed.say("Fixed the expiry.")
    message, model = router.next_step()
    _require(router.steps[-1]["step"] == "hand-back" and model.endswith("gpt-6-luna"), "model-routing.step-up",
             "after the strong fix the cheap model finishes")
    feed.tool("command", "ok", "python test_cache.py", 0); feed.say("All checks pass.")
    _require(router.next_step() is None, "model-routing.step-up", "a clean hand-back ends the turn")
    receipt = router.receipt()
    _require(receipt["steppedUp"] and [s["step"] for s in receipt["steps"]] == ["work", "repair", "step-up", "hand-back"],
             "model-routing.step-up", "the receipt keeps every step in order")
    # Task 32 on Haiku: its own checks failed again and again, it rewrote the test until it agreed, then said done.
    def struggling(settings):
        churn = Router("claude-code", merged(settings), _options(routing="on"), "add grouped undo to editor.py", "test")
        churn.first()
        cf = _Feed(churn)
        cf.tool("edit", "ok", files=["editor.py"])
        cf.tool("command", "error", "grep -n undo notes.txt", 1, output="")  # a lookup with no match is not a failed check
        for _ in range(3):
            cf.tool("command", "error", "python /tmp/check.py .", 1, output="Traceback ...\nAssertionError: ('ab', 'a')")
        cf.tool("command", "ok", "python /tmp/check.py .", 0); cf.say("editor.py now implements the spec in full.")
        return churn, churn.next_step()
    churn, (message, model) = struggling({"struggleAfter": 3})
    _require(churn.steps[-1]["step"] == "step-up" and model == "claude-opus-5-5" and churn.current_side()
             and "failed 3 times" in churn.steps[-2]["stuck"] and "python /tmp/check.py" in message
             and "own quick checks" in message, "model-routing.step-up",
             "a cheap step whose own checks failed 3 times before it said done steps up, even though its last check passed")
    churn._final, churn._last_text_after = "Fixed the backspace grouping; my checks pass.", len(churn._order)
    message, model = churn.next_step()
    _require(churn.steps[-1]["step"] == "hand-back" and model == "claude-haiku-5-5" and "backspace grouping" in message,
             "model-routing.step-up", "after the strong side fix the cheap model finishes in the chat")
    calm, _ = struggling({})
    _require(DEFAULTS["struggleAfter"] == 0 and calm.steps[-1]["step"] == "final-check" and not calm.stepped_up,
             "model-routing.step-up", "the struggle step-up is off by default (struggleAfter 0): the final check runs instead")
    return {"stuckThenHandBack": [(s["step"], s["label"], s.get("issues"), s.get("stuck")) for s in receipt["steps"]],
            "struggled": [(s["step"], s["label"], s.get("stuck")) for s in churn.steps]}


def _final_check_case():
    from .model_router import Router, merged
    router = Router("neyvia", merged({}), _options(model="x", routing="on"), "add a flag", "test")
    feed = _Feed(router)
    router.first()
    feed.tool("edit", "ok", files=["app.py"]); feed.tool("command", "ok", "python app.py --flag", 0); feed.say("Added --flag.")
    message, model = router.next_step()
    _require(router.steps[-1]["step"] == "final-check" and model.endswith("gpt-6.1-sol") and "Final check" in message,
             "model-routing.final-check", "a clean turn that changed files gets the strong final check")
    feed.say("Final check: passed. The flag works.")
    _require(router.next_step() is None and router.steps[-1]["verdict"] == "passed", "model-routing.final-check",
             "a passed check ends the turn")
    native = Router("neyvia", merged({}), _options(model="x", routing="on"), "fix cache.py", "test")
    native.first()
    nf = _Feed(native)
    nf.tool("other", "ok", '[{"path":"C:/w/cache.py","kind":"update"}]', name="fileChange")
    nf.tool("command", "ok", "python test_cache.py", 0); nf.say("Fixed.")
    _require(native.next_step() is not None and native.steps[-1]["step"] == "final-check", "model-routing.final-check",
             "a Codex-route fileChange (filed under other by the Native item rules) counts as an edit")
    unrun = Router("claude-code", merged({}), _options(routing="on"), "make the buttons green", "test")
    unrun.first()
    _Feed(unrun).tool("edit", "ok", files=["styles.css"]); _Feed(unrun).say("Done.")
    _require(unrun.next_step() is not None and unrun.steps[-1]["step"] == "final-check", "model-routing.final-check",
             "edits nobody ran go straight to the strong final check, not to a cheap repair round or a step-up")
    quiet = Router("neyvia", merged({}), _options(model="x", routing="on"), "what does app.py do?", "test")
    quiet.first()
    _Feed(quiet).say("It prints a greeting.")
    _require(quiet.next_step() is None, "model-routing.final-check", "a turn that changed nothing gets no check")
    off = Router("neyvia", merged({"finalCheck": False}), _options(model="x", routing="on"), "x", "test")
    off.first(); f = _Feed(off); f.tool("edit", "ok", files=["a.py"]); f.tool("command", "ok", "python a.py", 0); f.say("ok")
    _require(off.next_step() is None, "model-routing.final-check", "finalCheck false turns the check off")
    return {"verdict": router.steps[-1]["verdict"], "steps": [s["step"] for s in router.steps]}


def _side_case():
    from .model_router import Router, merged, side_env
    env = side_env({"NEYVIA_UI_BACKEND_URL": "http://127.0.0.1:47881", "CLAUDE_CODE_PLUGIN_DIRS": "x", "CLAUDECODE": "1",
                    "PATH": "p", "USERPROFILE": "u"})
    _require(set(env) == {"PATH", "USERPROFILE", "PYTHONIOENCODING"}, "model-routing.side-run",
             "a side run must carry no Neyvia or parent Claude Code variables")
    router = Router("claude-code", merged({}), _options(routing="on"), "rename x", "test")
    feed = _Feed(router)
    router.first()
    feed.tool("edit", "ok", files=["a.py"]); feed.tool("command", "ok", "python a.py", 0); feed.say("Renamed.")
    message, model = router.next_step()
    _require(router.current_side() and model == "claude-opus-5-5" and "rename x" in message and "a.py" in message,
             "model-routing.side-run", "Claude Code's strong check runs on the side with the request and the changed files")
    router._final, router._last_text_after = "Final check: fixed. One call site was missed.", len(router._order)
    router.steps[-1]["costUsd"] = 0.08
    message, model = router.next_step()
    _require(router.steps[-1]["step"] == "hand-back" and model == "claude-haiku-5-5" and "One call site was missed" in message,
             "model-routing.side-run", "a side fix is reported back into the chat for the cheap model to re-check")
    feed.tool("command", "error", "python a.py", 1); feed.say("The check still fails; should I look further?")
    _require(router.next_step() is None and router.steps[-1].get("stop", "").startswith("open after the final check"),
             "model-routing.side-run", "the re-check after the final check ends the turn and records what is still open (no second step-up)")
    # The person's standing rules reach a strong side run (learned_rules.instructions for the chat's folder), nothing else.
    import types
    real = sys.modules.get("grant_agent.learned_rules")
    fake = types.ModuleType("grant_agent.learned_rules")
    asked = []
    fake.instructions = lambda state_root=None, scope=None: asked.append(scope) or ("Standing rules: never use python3" if scope else "")
    sys.modules["grant_agent.learned_rules"] = fake
    try:
        ruled = Router("claude-code", merged({}), _options(routing="on"), "x", "test")
        ruled.start("final-check", "check it")
        command = ruled.side_command("check it", "C:/work/app")
        _require(command[command.index("--append-system-prompt") + 1] == "Standing rules: never use python3" and asked == ["C:/work/app"],
                 "model-routing.side-run", "a strong side run gets the standing rules of the chat's folder")
        fake.instructions = lambda state_root=None, scope=None: ""  # learning off, or every rule removed
        _require("--append-system-prompt" not in ruled.side_command("check it", "C:/work/app"), "model-routing.side-run",
                 "with no rules in force (NEYVIA_LEARNING=0 or removed) the side run gets no rules text")
        _require("--strict-mcp-config" in command and "project" in command, "model-routing.side-run",
                 "the side run still loads no plugins, MCP servers or user settings")
    finally:
        if real is not None:
            sys.modules["grant_agent.learned_rules"] = real
        else:
            sys.modules.pop("grant_agent.learned_rules", None)
    return {"env": sorted(env), "steps": [(s["step"], s["where"]) for s in router.steps], "rulesScope": asked}


def _wired_case():
    from .connected_sessions import broker, model as model_types, runs
    from . import neyvia_settings
    source = inspect.getsource(broker.ConnectedBroker._worker)
    for needle in ("Router.for_turn", "router.observe(event)", "router.next_step()", "router.current_side()",
                   "router.run_side(", 'run.data["modelRouting"]', "stop_requested"):
        _require(needle in source, "model-routing.wired", "broker._worker lacks " + needle)
    fields = {f for f in model_types.TurnOptions.__dataclass_fields__}
    _require({"routing", "model_picked"} <= fields, "model-routing.wired", "TurnOptions carries routing and model_picked")
    picked = broker.ConnectedBroker._turn_options({"model": "claude-opus-5-5"})
    plain = broker.ConnectedBroker._turn_options({"routing": "on"})
    _require(picked.model_picked and not plain.model_picked and plain.routing == "on", "model-routing.wired",
             "a model sent with the turn counts as picked by hand")
    _require("modelRouting" in runs.public_run({"runId": "r", "state": "completed", "modelRouting": {"steps": []}}),
             "model-routing.wired", "the run record shows the routing receipt")
    _require("modelRouting" in neyvia_settings.DEFAULTS, "model-routing.wired", "the routing table lives in the owner settings")
    web = Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next"
    ui = {"NxSettingsAgents.jsx": ("<ModelRoutingCard />",), "NxModelRouting.jsx": ('aria-label="Model for each step"', "modelRouting: patch"),
          "nxTurnSummary.js": ("routingLine(ownRun?.modelRouting)", "!isRoutedStep(item.data)"),
          "NxTurnSummary.jsx": ('data-model-routing="receipt"',), "NxThread.jsx": ("isRoutedStep(data)",),
          "nxSettingsIndex.js": ('id: "model-routing"',)}
    if web.is_dir():  # a source tree; an installed service without web sources skips the UI wiring
        for name, needles in ui.items():
            text = (web / name).read_text(encoding="utf-8")
            for needle in needles:
                _require(needle in text, "model-routing.wired", f"{name} lacks {needle}: the Settings card, the finish-card "
                                                                "models line or the folded routed step is not wired")
    return {"brokerHooks": 7, "turnOptions": sorted({"routing", "model_picked"}), "uiChecked": web.is_dir()}


def self_check(scratch=None) -> dict:
    import os
    from .contract_gate import wants

    def monkey_env(name, value):
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    saved = os.environ.get("NEYVIA_MODEL_ROUTING")
    os.environ.pop("NEYVIA_MODEL_ROUTING", None)
    procedures = [(("model-routing.table",), _table_case),
                  (("model-routing.hand-picked-kept", "model-routing.off-switch"), lambda: _decide_case(monkey_env)),
                  (("model-routing.step-up",), _step_up_case), (("model-routing.final-check",), _final_check_case),
                  (("model-routing.side-run",), _side_case), (("model-routing.wired",), _wired_case)]
    cases = []
    try:
        for contracts, procedure in procedures:
            if any(wants(c) for c in contracts):
                cases.append({"id": contracts[0], "contracts": list(contracts), "ok": True, "observed": procedure()})
    finally:
        if saved is not None:
            os.environ["NEYVIA_MODEL_ROUTING"] = saved
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "the real router, broker hooks and settings validation on adapter-shaped events; no model or service "
                        "runs here (scripts/real_task_bench.py measures real models)"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
