"""User, bot and desktop access to the existing durable Night Shift engine."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ACTIONS = ("tasks", "task", "create", "edit", "reparent", "import", "tick", "start", "stop", "block", "resources", "summary", "begin",
           "recap", "repair", "recap_seen", "scheduler", "initiative", "colleagues", "recipes")  # recap: the morning recap (nightshift_recap); repair: contract-verified source repairs
# (nightshift_repair); recap_seen: the owner's Got it on the recap (persisted; also keeps the night in memory, nightshift_memory)
# suggestions: the owner's side of neyvia.suggest (cards in chats, the Night Shift queue); a command, not a model tool.
# accept (Mark it done) and remove (take it off the list) are the person's own click in Neyvia: commands, never tools.
PERSON_ONLY = frozenset({"accept", "remove"})
COMMANDS = frozenset("nightshift_" + action + "_command" for action in (*ACTIONS, "suggestions", *PERSON_ONLY))
TEXT = {"type": "string"}
TASK = {**{key: TEXT for key in ("id", "title", "prompt", "owner", "folder", "harness", "model", "effort", "permissionMode", "transport")},
        "mode": {"type": "string", "enum": ["autonomous", "night"]},
        "needs": {"type": "array", "items": TEXT}, "requiresGpu": {"type": "boolean"}, "heavy": {"type": "boolean"},
        "limits": {"type": "object"}, "completionEvidence": {"type": "object"}}
DEFINITIONS = [
    ("nightshift.tasks", "Read the saved task graph, evidence and launch reasons: every unfinished task and the newest finished ones, "
     "whose long texts are shortened. nightshift.task reads one in full, ids several; earlier, given back as cursor, reads the finished ones before.",
     {"ids": {"type": "array", "items": TEXT}, "cursor": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 500}}, []),
    ("nightshift.task", "Observe one saved task before editing or checking its result.", {"id": TEXT}, ["id"]),
    ("nightshift.create", "Store a dormant task that works on its own once started (mode autonomous; night is retired and stored as autonomous: while the owner is away, a waiting question is decided on the safe path with an evaluator's OK, see neyvia.waiting.check). needs are task IDs. Nothing runs until explicitly started.", TASK, ["prompt"]),
    ("nightshift.edit", "Edit a dormant unattempted task with its observed updatedAt; disarms it until explicitly started again.",
     {"id": TEXT, "patch": {"type": "object", "properties": {key: value for key, value in TASK.items() if key != "id"},
                             "additionalProperties": False}, "expectedUpdatedAt": TEXT}, ["id", "patch", "expectedUpdatedAt"]),
    ("nightshift.reparent", "Replace dormant task prerequisites; missing tasks and dependency cycles are refused; disarms the task.",
     {"id": TEXT, "needs": {"type": "array", "items": TEXT}, "expectedUpdatedAt": TEXT}, ["id", "needs", "expectedUpdatedAt"]),
    ("nightshift.import", "Import TASKS.md dormant; source checkboxes do not count as execution evidence.",
     {"text": TEXT, "path": TEXT, "folder": TEXT, "folders": {"type": "object"}, "defaults": {"type": "object"}}, []),
    ("nightshift.tick", "Complete a task with task-matching file change, commit, tool receipt or verifier-accepted result; transport completion alone needs review.",
     {"id": TEXT, "evidence": {"type": "object"}}, ["id", "evidence"]),
    ("nightshift.start", "Arm explicit task IDs under approved prompts/routes, prerequisites and saved resource policy.",
     {"ids": {"type": "array", "items": TEXT}}, ["ids"]),
    ("nightshift.stop", "Stop an owned task; active repository lock stays until terminal harness state.", {"id": TEXT}, ["id"]),
    ("nightshift.block", "Block a non-active task with a reason; completed evidence is immutable.", {"id": TEXT, "reason": TEXT}, ["id", "reason"]),
    ("nightshift.resources", "Read resource policy or request an owner-approved patch. Token limits use reported transport usage.",
     {**{key: {"type": ["integer", "null"]} for key in ("maxConcurrent", "maxTaskSeconds", "maxTaskTokens", "maxNightSeconds", "holdAtPlanPercent",
                                                         "minFreeGb", "minFreeCommitGb", "minFreeRamGb", "heavySlots", "paceBelowHoldPercent", "unknownPaceParallel")},
      "heavySlotDir": {"type": ["string", "null"]}, "unknownLimit": {"type": "string", "enum": ["pace", "hold"]},
      "paused": {"type": "boolean"}, "perHarness": {"type": "object"}, "perHarnessBudgets": {"type": "object"},
      "gpuReservedFor": {"type": ["string", "null"]}, "quietGpuHours": {"type": ["object", "null"]}}, []),
    ("nightshift.scheduler", "Read what Night Shift's admission weighs right now, each reading with its time: Codex and Claude plan windows "
     "(a window the app does not report is listed as not reported), free RAM, commit and pagefile, disk, heavy slots, GPU reservation, "
     "and every waiting task with its plain reason and how long it has waited.", {}, []),
    ("nightshift.initiative", "Read Night Shift's own proposed next steps for failed, stuck or long-waiting tasks and its daily "
     "self-measurement (op list, the default). Proposals never run until the owner approves them in Neyvia; op scan looks again.",
     {"op": {"type": "string", "enum": ["list", "scan"]}}, []),
    ("nightshift.colleagues", "This project's colleagues Builder, Reviewer, Designer and Tester: op list shows their model, preferences "
     "and remembered decisions; op call (name, ask) stores a dormant Night Shift task for that colleague with its memory, which "
     "the owner starts. Editing, forgetting and reset are the owner's.",
     {"op": {"type": "string", "enum": ["list", "get", "call"]}, "folder": TEXT, "name": TEXT, "ask": TEXT, "title": TEXT,
      "completionEvidence": {"type": "object"}}, ["folder"]),
    ("nightshift.recipes", "Saved recipes: orchestrations that finished and were kept, with their goal and workers (op list or get). "
     "Rerunning one on another project is the owner's click.", {"op": {"type": "string", "enum": ["list", "get"]}, "id": TEXT}, []),
    ("nightshift.summary", "Read morning evidence, blockers, what waits on the person, measured time and token coverage; brief shortens finished tasks.",
     {"brief": {"type": "boolean"}}, []),
    ("nightshift.begin", "Begin a fresh explicit night budget period only with no running tasks; preserves history.", {}, []),
    ("nightshift.recap", "Read the morning recap of the last night(s): per mission and task what was done, its evidence, failures, capacity retries, suggestions LAYA took or held, RSI promotions, and what needs the owner; built only from saved receipts.",
     {"nightId": TEXT, "since": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, []),
    ("nightshift.recap_seen", "Mark the morning recap seen (the owner's Got it): persisted on the board, so the recap reports seen and the home "
     "screen stops showing it until something new happens; the latest night is also kept in memory for later chats. at defaults to now.",
     {"at": TEXT}, []),
    ("nightshift.repair", "Store a dormant repair task for Neyvia's own source: a worker in a Neyvia checkout must make the named CL contracts of a proof area pass; Night Shift verifies by running those contracts when the worker finishes. Nothing runs until the owner starts it.",
     {"area": TEXT, "contracts": {"type": "array", "items": TEXT, "minItems": 1}, "folder": TEXT, "harness": TEXT, "model": TEXT, "effort": TEXT,
      "permissionMode": TEXT, "goal": TEXT, "notes": {"type": "array", "items": TEXT}}, ["area", "contracts"]),
]


def request(service, action, args):
    return service.request(action, args, "GET" if action in {"tasks", "task", "summary", "recap", "scheduler"} or (action == "resources" and not args) else "POST")


def _needs_yes(workspace, service, action, args):
    """The person's yes to start tasks, to begin one new budget period or to change the limits. It counts for what the card
    showed: these tasks as they were, this one period with these limits, this one change from the limits there were."""
    from .neyvia_workspace_tools import danger_mode
    from .nightshift_ledger import period, refuse_while_running
    from .nightshift_resources import validate_policy
    intent, once = {"action": action, "args": args, "tasks": [service.get(identity) for identity in args.get("ids", [])]}, False
    if action == "begin":
        refuse_while_running(service)
        limits = service.resources.policy()
        intent.update(period=period(service), limits=limits)
        text, once = ("Let Night Shift begin one new budget period. What was used until now stops counting, and tasks that wait for "
                      "budget go on. " + _budget(limits)), True
    elif action == "resources":
        before = service.resources.policy()
        after = validate_policy(before, args)
        changed = [key for key in after if after[key] != before.get(key)]
        if not changed:
            return None
        intent["before"] = {key: before.get(key) for key in changed}
        text, once = "Change Night Shift's limits: " + "; ".join(
            f"{_words(key)} from {_value(before.get(key))} to {_value(after[key])}" for key in changed), True
    else:
        text = "Let Night Shift start " + "; ".join(
            f"\"{task.get('title') or task['id']}\" in {task['folder']} ({task.get('permissionMode') or 'read-only'})" for task in intent["tasks"] if task)
    fingerprint = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
    root = workspace.owner_bus().root
    refusal = workspace.require_approval("nightshift:" + fingerprint, text, intent, always_ask=once and not danger_mode(root))
    if not refusal and action == "start" and danger_mode(root) and not workspace.owner_bus().get("grant:nightshift:" + fingerprint, False):
        # Danger mode said yes for the person: the full access of these tasks ends with it (Nightshift.launch).
        from .danger_access import record
        from .nightshift import LENT
        LENT.set({"since": record(root).get("changedAt"), "own": "read-only"})
    return refusal


def _words(name):
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower()


def _value(value):
    return "no limit" if value is None else json.dumps(value) if isinstance(value, (dict, list)) else str(value)


def _budget(limits):
    parts = [f"{limits['maxNightSeconds']} seconds in all"] if limits.get("maxNightSeconds") else []
    for app, budget in (limits.get("perHarnessBudgets") or {}).items():
        parts += [f"{app} {budget[key]} {word}" for key, word in (("maxTokens", "tokens"), ("maxSeconds", "seconds")) if budget.get(key)]
    return "Its budget: " + ", ".join(parts) + "." if parts else "No budget is set, so only the other limits hold it."


def call(workspace, name, args):
    from .nightshift import AGENT_STOP, PERSON_STOPS, nightshift_for
    action = name.removeprefix("nightshift.")
    if action not in ACTIONS:
        raise ValueError("Unknown Night Shift tool")
    service = nightshift_for(workspace.bus.root, workspace.backend)
    if action == "create" and args.get("mode") == "night":
        args = {**args, "mode": "autonomous"}  # Night Shift is no longer a separate mode (waiting_agents, 19 Nov)
    if action == "import":
        args = {**args, "ticked": "keep"}  # for an agent a ticked line is no proof that its work was done
    if action == "tick" and (args.get("evidence") or {}).get("type") == "command":
        raise ValueError("Command evidence is an owner submission; use verified file, commit or run evidence from a bot")
    if action in {"initiative", "colleagues", "recipes"}:
        if str(args.get("op") or "list") not in {"list", "scan", "get", "call"}:
            raise ValueError("Approving, editing or resetting is the owner's click in Neyvia")
        args = {**args, "_agent": True}  # an agent's call by name stores the task dormant; the owner starts it
    if action == "repair":
        from .nightshift_repair import create
        return create(service, {key: value for key, value in args.items() if key != "start"}, start=False)
    if action in {"start", "begin"} or (action == "resources" and args):
        from .nightshift import LENT
        LENT.set(None)
        refusal = _needs_yes(workspace, service, action, args)
        if refusal:
            return refusal
    if action == "stop":
        result = service.stop(args["id"], AGENT_STOP)
    else:
        if action == "block" and str(args.get("reason") or "").startswith(PERSON_STOPS):
            args = {**args, "reason": "An agent held this back: " + args["reason"]}  # these words are the person's own stop
        result = request(service, action, args)
    # The task's lifecycle is data. A successful request to stop or block a
    # task must not be classified as a failed operation by the native registry.
    return {"ok": True, "task": result} if action in {"stop", "block"} else result


# What only the person's own window does as itself: it lets work run, changes the limits, or says in their name what
# became of a task. The reads beside these stay open to every program.
_THEIR_OPS = {"initiative": {"approve", "dismiss"}, "colleagues": {"set", "reset", "forget", "call"},
              "recipes": {"save", "edit", "remove", "rerun"}, "repair": {"create"}}


def is_the_persons(action, args):
    if action == "suggestions":
        return str(args.get("op") or "list") not in {"list", "queue"} and not (args.get("op") == "policy" and not args.get("patch"))
    if action in _THEIR_OPS:
        return str(args.get("op") or ("create" if action == "repair" else "list")) in _THEIR_OPS[action]
    return action in {"start", "begin", "stop", "block", "tick"} or action == "resources" and bool(args)


def for_program(backend, action, args):
    """The same from a program that has the person's sign-in, such as an agent's script: what the agent's own tool does,
    so starting work asks the person first."""
    from .neyvia_workspace_tools import workspace_for
    if action == "suggestions":
        raise PermissionError("Only you can do this, with its button in Neyvia.")
    result = call(workspace_for(backend.root, backend), "nightshift." + action, args)
    return result["task"] if action in {"stop", "block"} else result


def handle_command(backend, name, args, *, person=False, program=False):
    """``program``: it came over HTTP, and not from one of Neyvia's own pages."""
    from .nightshift import ON_HOLD, nightshift_for
    if name not in COMMANDS:
        raise ValueError("Unknown Night Shift command")
    expected = args.get("_expectedStateRoot")
    if expected and Path(expected).resolve() != Path(backend.root).resolve():
        raise ValueError("Night Shift service state root does not match the desktop request")
    action = name[len("nightshift_"):-len("_command")]
    if action in PERSON_ONLY:
        if not person:
            raise PermissionError("Only you can do this, with its button in Neyvia.")
        return getattr(nightshift_for(backend.root, backend), action)(str(args.get("id") or ""))
    said = {key: value for key, value in args.items() if key != "_expectedStateRoot"}
    if program and is_the_persons(action, said):
        return for_program(backend, action, said)
    if action == "block" and person and str(args.get("reason") or "").strip():
        args = {**args, "reason": ON_HOLD + str(args["reason"]).strip().removeprefix(ON_HOLD)}  # their own hold, not a failure
    if action == "suggestions":
        from .neyvia_suggest import request as suggestions
        return suggestions(nightshift_for(backend.root, backend), {key: value for key, value in args.items() if key != "_expectedStateRoot"})
    return request(nightshift_for(backend.root, backend), action, {key: value for key, value in args.items() if key != "_expectedStateRoot"})


def respond(handler, backend, name, args):
    from .neyvia_browser import from_person
    from .web_backend import _json_response
    session = backend.authenticated_session(handler)
    if not session or str(session.get("username") or "").casefold() != backend.username.casefold():
        _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required for Night Shift commands"})
        return
    try:
        person = from_person(handler)
        _json_response(handler, 200, {"ok": True, "data": handle_command(backend, name, args or {}, person=person, program=not person)})
    except PermissionError as exc:
        _json_response(handler, 403, {"ok": False, "error": str(exc)})
    except (ValueError, KeyError, TypeError) as exc:
        _json_response(handler, 400, {"ok": False, "error": str(exc)})
