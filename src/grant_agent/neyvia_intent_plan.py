"""Model-authored intent plans; validation and publication make no provider call."""
from __future__ import annotations

import json
import re

INTENT_INSTRUCTIONS = """For a message with two or more asks (numbered items, several questions, "and also"), even quick ones, publish its intent checklist with every ask pending before you answer or change anything. Read the whole message; later corrections replace earlier asks, and retain dropped asks with their reason. For a long or dictated message, neyvia.intent.checklist (intent_checklist in MCP) gives the extraction prompt/schema; fill it yourself without another model call, and use doneWhen as observable acceptance. Publish the resulting asks with update_plan (Native: plan_json is a JSON array of {step,status}; MCP: plan_update with plan). Keep it updated after real progress: pending, in_progress, completed; at most one in_progress. Completion requires evidence; blocked work remains pending with an explanation. Preserve unfinished asks when the user steers the task. A message the person sends while you are working is answered at once (neyvia_mid_report on the native route, a short note elsewhere) and then the work continues; a question there never waits behind the checklist or the end of the turn. Mark an ask completed only after its answer or change exists, one update per finished ask, so the person watches it tick. For one simple ask, no checklist ceremony is needed."""

PLAN_FIELDS = {
    "plan": {"type": "array", "maxItems": 100, "items": {"type": "object", "properties": {
        "step": {"type": "string", "minLength": 1, "maxLength": 300},
        "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
        "doneWhen": {"type": "string", "minLength": 1, "maxLength": 12000,
                     "description": "CL 1.1 observer-based G expression; evaluated by the host before done()."}}, "required": ["step", "status"]}},
    "explanation": {"type": "string", "maxLength": 300},
    "sessionId": {"type": "string", "maxLength": 200},
}


# A bare ordinal introduces an ask at a list boundary. Inside a question
# such as "What was the third word?" it identifies the subject instead.
_ASK_MARKERS = re.compile(r"\b(?:also|and then|another thing|one more thing|secondly|thirdly|plus|after that|"
                          r"forget what i said|scratch that|no actually|instead)\b|"
                          r"(?:^|(?<=[.!?;,:]))[ \t]*(?:second|third)\b(?=[ \t,.:–—-])|"
                          r"\?|^[^\S\n]*(?:\d+[.)]|[-*•])\s", re.I | re.M)
# 11 Dec: "Plan Sunday lunch for six: menu, shopping list, and oven timings" holds three asks in one comma list; with no
# marker word the turn got no checklist, so the stop gate had nothing to hold an unfinished ask to. Three or more short
# items ending in "and"/"or" count as several asks; the note itself tells one simple ask to skip the checklist.
# A layout instruction between two commas (or before "and") doesn't
# introduce an extra deliverable. Keep counting other lists in the turn.
_LINE_LAYOUT = (r"(?:one(?:[ \t]+(?:word|item|entry|value|name|number))?[ \t]+(?:per|on each)[ \t]+(?:line|row)"
                r"|each[ \t]+on[ \t]+(?:its own|a separate|a new)[ \t]+(?:line|row))")
_ASK_LIST = re.compile(r"[^,;:.!?\n]{2,48},"
                       rf"(?![ \t]*{_LINE_LAYOUT}(?:[ \t]*,)?[ \t]+(?:and|or)\b)"
                       r"[^,;:.!?\n]{2,48},?\s+(?:and|or)\s+\S", re.I)


# 19 Oct: a film turn opened its video in Windows Media Player on Paul's desktop. Every turn started from Neyvia
# runs in the background on the person's own PC, so it is told never to put a window in front of them.
# 21 Nov, Paul: a quiet turn should say it is still working, and long commands must not hang or scan needlessly.
WORK_NOTE = ("Long work: write one short progress line at least every few minutes, so the person sees you are still "
             "working. Run a command that may take more than about two minutes in the background (run_in_background) "
             "and check on it instead of blocking silently; give every long command a timeout. Open the file or folder "
             "you already know before searching; never scan a whole drive, home folder or repository when a narrower "
             "path or glob answers it.")
SCREEN_NOTE = ("Neyvia note: you work in the background on the person's own PC while they use it. Never open a window, "
               "app or viewer on their screen: no start, Invoke-Item, explorer, os.startfile, xdg-open or open on a file "
               "or link. To show them a picture, video, page or document, open it inside Neyvia with neyvia.pane.show "
               "(kind \"file\", target the full path), or give the path in your reply.\n" + WORK_NOTE)
# The same rule for a turn that has no Neyvia tools (Claude Code with Neyvia's tools switched off): name none.
SCREEN_NOTE_PLAIN = ("Neyvia note: you work in the background on the person's own PC while they use it. Never open a window, "
                     "app or viewer on their screen: no start, Invoke-Item, explorer, os.startfile, xdg-open or open on a file "
                     "or link. To show them a picture, video, page or document, give its full path in your reply.\n"
                     + WORK_NOTE)


def needs_checklist(text: str) -> bool:
    """Cheap local gate (no model): long or several-ask messages get the checklist note on their turn."""
    text = text if isinstance(text, str) else ""
    return len(text.split()) >= 60 or len(_ASK_MARKERS.findall(text)) >= 2 or bool(_ASK_LIST.search(text))


def turn_note(tool: str, *, neyvia_tools: bool = True, compact: bool = True) -> str:
    """What a Claude Code / Codex turn started from Neyvia is told when the message holds several asks."""
    from .paul_manual import brief, home
    if compact and neyvia_tools:
        return ("Neyvia note: read the whole message; preserve one checklist item per ask in order, all pending. "
                f"Tools: {tool}. Later corrections replace only the named ask; record dropped asks and their reason. "
                "Keep optional work optional, keep the stated scope, and treat questions as asks. "
                "Use observable doneWhen conditions, one in_progress item, and mark completion only after evidence. "
                + (f'For ambiguous dictated names, load help("{home()}") or manual_load for reading/intent; '
                   "the detailed rules remain available on demand. " if home() != "intent" else "")
                + "One simple ask needs no checklist.")
    from .neyvia_awareness import INTENT_RULES
    manual = brief(level=1)
    if not neyvia_tools:  # its pointer to neyvia.manual.load would name a tool this turn cannot call
        manual = "\n".join(line for line in manual.split("\n") if "neyvia.manual.load(" not in line)
    return ("Neyvia note: the person's message may hold several asks, and it is often dictated. Before you act, read all of it, "
            f"then publish a checklist, one item per ask in their order, all pending. Tools: {tool}.\nRead the message this way:\n"
            + INTENT_RULES + ("\n" + manual if manual else "")
            + "\nA long dictated message often holds 15 or more asks: one item each, even then; never merge asks to "
            "shorten the list. In your first reply, name any ask you dropped and why, in one line. Keep the checklist current: "
            "one item in progress at a time, completed only once its result exists, one update per finished ask. "
            "For a single simple ask, skip the checklist.")


CLAUDE_TASK_TOOLS = "TaskCreate,TaskUpdate,TaskList,TaskGet"


def claude_context_note() -> str:
    """The same bounded discovery primer for native hooks and the headless fallback."""
    from .claude_code_host import _static_section
    return _static_section()


def claude_turn_args(text: str, *, neyvia_tools: bool = True) -> list[str]:
    """Headless Claude Code (claude -p) hides its task tools unless they are allowed by name; without them no
    checklist reaches Neyvia's dashboard. Several-ask messages also get the intent note. The CL primer only goes to a
    turn that has Neyvia's tools (the plugin): without them it would tell the model to call tools it cannot reach."""
    args = ["--allowedTools", CLAUDE_TASK_TOOLS]
    note = claude_context_note() + "\n" + SCREEN_NOTE if neyvia_tools else SCREEN_NOTE_PLAIN
    if needs_checklist(text):
        note += "\n" + turn_note(
            "TaskCreate (one task per ask), then TaskUpdate as each one moves. They may be deferred: load them with "
            "ToolSearch query \"select:TaskCreate,TaskUpdate\". On older Claude Code use TodoWrite", neyvia_tools=neyvia_tools)
    args += ["--append-system-prompt", note]
    from .proofs_c_intent import check_turn
    check_turn(text, args, neyvia_tools=neyvia_tools)
    return args


def codex_tools_note() -> str:
    """The exact exec names of the Neyvia gateway in a Codex chat. Codex reaches MCP tools only as nested tools of
    exec, so without their names the model searched ALL_TOOLS on most turns and after every compaction; each search
    put up to 40k characters into the context that every later request resent (30 Oct: about 10% of a long chat's input)."""
    from .neyvia_missions import GATEWAY_ENTRY_POINTS
    names = ", ".join(name[len("neyvia."):].replace(".", "_") for name in GATEWAY_ENTRY_POINTS)
    return ("Neyvia's tools are exec tools, already loaded: tools.mcp__neyvia__neyvia_<name> for " + names
            + ". Call them directly; never search ALL_TOOLS.")


def codex_thread_params(neyvia_tools: bool = False, shell: str = "") -> dict:
    """``shell`` is the gateway's command mode (neyvia_missions.gateway_shell): "prefer"/"only" add the note that sends
    plain reads through Neyvia's terminal.exec, the same note Neyvia-on-Codex chats get."""
    from .cl.protocol import primer_context
    # A connected gateway can fetch the full dictation manual on demand. Keep
    # the complete inline version for sessions without that discovery route.
    note = primer_context(include_index=not neyvia_tools) + "\n" + SCREEN_NOTE + "\n" + turn_note(
        "update_plan", neyvia_tools=neyvia_tools, compact=neyvia_tools)
    if neyvia_tools and shell:
        from .neyvia_agent import codex_shell_note
        note += "\n" + codex_tools_note() + "\n\n" + codex_shell_note(shell)
    elif neyvia_tools:
        note += "\n" + codex_tools_note()
    return {"developerInstructions": note}


def intent_instructions(text):
    from .intent_brief import manual_note
    note = manual_note()
    text = text if INTENT_INSTRUCTIONS in text else text.rstrip() + "\n\n" + INTENT_INSTRUCTIONS
    return text if note in text else text + "\n\n" + note


def validate_plan(steps):
    if not isinstance(steps, list) or len(steps) > 100:
        raise ValueError("plan must be an array of at most 100 steps")
    for row in steps:
        if not isinstance(row, dict) or set(row) - {"step", "status", "doneWhen"}:
            raise ValueError("Each plan step contains step, status and optional observer-based doneWhen")
        if not isinstance(row.get("step"), str) or not row["step"].strip() or len(row["step"]) > 300:
            raise ValueError("Each step needs 1–300 characters")
        if row.get("status") not in {"pending", "in_progress", "completed"}:
            raise ValueError("Use pending, in_progress or completed")
        if "doneWhen" in row:
            expression = row["doneWhen"]
            if not isinstance(expression, str) or not 1 <= len(expression) <= 12000:
                raise ValueError("doneWhen must be an observer-based CL expression of at most 12000 characters")
            import ast
            try:
                ast.parse(expression, mode="eval")
            except SyntaxError as exc:
                raise ValueError("doneWhen must be a valid CL observer expression") from exc
    if sum(row["status"] == "in_progress" for row in steps) > 1:
        raise ValueError("At most one plan step may be in_progress")
    return steps


def open_plan_steps(root, session_id):
    """The chat's published checklist steps that are not completed yet, in order (no provider call)."""
    from .ui_command_bus import bus_for
    plan = bus_for(root).get("plan:" + str(session_id or "unscoped")) or {}
    return [str(row.get("text")) for row in plan.get("items") or []
            if isinstance(row, dict) and row.get("text") and row.get("status") != "completed"]


def publish_plan(root, args):
    from .connected_sessions.plan import apply_op, replace_steps
    from .ui_command_bus import bus_for, now
    steps = validate_plan(args.get("plan"))
    session = args.get("sessionId") or "unscoped"
    if not isinstance(session, str) or len(session) > 200:
        raise ValueError("sessionId must contain at most 200 characters")
    explanation = args.get("explanation") or ""
    if not isinstance(explanation, str) or len(explanation) > 300:
        raise ValueError("explanation must contain at most 300 characters")
    bus = bus_for(root)
    previous_steps = bus.get("cl:task-goal-steps:" + session, {})
    steps = [{**row, **({"doneWhen": previous_steps[row["step"]]}
                         if "doneWhen" not in row and row["step"] in previous_steps else {})} for row in steps]
    goals = [row["doneWhen"] for row in steps if row.get("doneWhen")]
    previous_plan = bus.get("plan:" + session) or {}
    # Older saved plans predate per-step conditions. A pure status update of
    # the exact same steps preserves their existing aggregate goal as well.
    if (steps and not goals and not previous_steps
            and [row["step"] for row in steps] == [row["text"] for row in previous_plan.get("items", [])]):
        goals = bus.get("cl:task-goals:" + session, [])
    if goals:
        from .native_tools import NativeToolRegistry
        from .cl.goals import evaluate_goal
        registry = NativeToolRegistry(root)
        def readonly(name):
            exact = name if name in registry._specs else "neyvia." + name
            try:
                return registry.describe(exact).get("mutability_class") == "read"
            except KeyError:
                return False
        # Validate with an inert observer: publication never executes a goal's
        # calls, but a mutation/constant condition cannot replace valid goals.
        for expression in goals:
            checked = evaluate_goal(expression, lambda *_args: None, readonly)
            if not checked["observed"]:
                raise ValueError("doneWhen must read a grounded observer")
    op = replace_steps(steps, explanation, source="neyvia-intent")
    plan = apply_op(None, op, at=now())
    # UI plan folding intentionally projects step/status; retain executable
    # task-author conditions separately rather than losing them in that view.
    bus.put("cl:task-goals:" + session, goals)
    bus.put("cl:task-goal-steps:" + session, {row["step"]: row["doneWhen"] for row in steps if row.get("doneWhen")})
    bus.put("plan:" + session, plan)
    from .intent_brief import feed_plan
    feed_plan(root, session, steps)
    from .mission_timeline import changed, linked_ids
    changed(root, "chat:" + session, lambda: linked_ids(root, session))
    result = {"ok": True, "plan": plan, "planOp": op, "sessionId": session, "providerCalls": 0}
    notice = unticked_notice(steps)
    if notice:
        result["notice"] = notice
    return result


def unticked_notice(steps):
    """The person watches the ticks: moving on while earlier steps stay unticked reads as 0 done."""
    current = next((index for index, row in enumerate(steps) if row["status"] == "in_progress"), None)
    if current is None:
        return ""
    open_before = [str(index + 1) for index, row in enumerate(steps[:current]) if row["status"] == "pending"]
    if not open_before:
        return ""
    return (f"Step {current + 1} is in progress but step(s) {', '.join(open_before)} are still pending, so the "
            f"checklist shows them unticked. Mark every finished step completed in your next update.")


def unticked_notice(steps):
    """The person watches the ticks: moving on while earlier steps stay unticked reads as 0 done."""
    current = next((index for index, row in enumerate(steps) if row["status"] == "in_progress"), None)
    if current is None:
        return ""
    open_before = [str(index + 1) for index, row in enumerate(steps[:current]) if row["status"] == "pending"]
    if not open_before:
        return ""
    return (f"Step {current + 1} is in progress but step(s) {', '.join(open_before)} are still pending, so the "
            f"checklist shows them unticked. Mark every finished step completed in your next update.")


def native_plan_tool(root, session_id, function_tool, *, options_root=None, options_active=False):
    """Bind the real SDK FunctionTool without growing the main agent's tool factory."""
    @function_tool(name_override="update_plan", description_override="Publish your intent checklist. plan_json contains {step,status,doneWhen?}; doneWhen is an observer-based CL G expression. Mark each step completed as soon as it is done; the person watches the ticks. Empty array clears. No model call.")
    def update_plan(plan_json: str, explanation: str = "") -> str:
        nonlocal options_active
        steps = json.loads(plan_json)
        from .ui_command_bus import bus_for
        previous = bus_for(root).get("plan:" + session_id) or {}
        result = publish_plan(root, {"plan": steps, "explanation": explanation, "sessionId": session_id})
        if not options_active and steps and [s["step"] for s in steps] != [s["text"] for s in previous.get("items", [])]:
            options_active = True
            from .better_options import plan_contract
            result.update(plan_contract("Plan: " + "; ".join(s["step"] for s in steps), root=options_root or root, session_id=session_id))
        return json.dumps(result)
    return update_plan
