"""Intent-driven execution using grounded manuals, checks and compiled evidence.

Models return data at selection/judgement/frontier boundaries; they never execute
tools, approve actions, promote patches or declare an item done.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from difflib import SequenceMatcher
from pathlib import Path

from jsonschema import Draft202012Validator

from .chat_run_control import this_worker, worker_place
from .durability import atomic_write_json
from . import neyvia_manuals as manuals
from .manual_compiler import canonical, digest, compiled_index
from .neyvia_app_sdk import GOAL as APP_GOAL

TEXT = {"type": "string"}
START = {"requestId": {"type": "string", "minLength": 1, "maxLength": 160},
         "text": {"type": "string", "minLength": 1, "maxLength": 40000},
         "sessionId": TEXT, "scopeTools": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 100},
         "background": {"type": "boolean"},
         "efficiency": {"type": "boolean"},
         "appGoal": APP_GOAL,
         "maxModelCalls": {"type": "integer", "minimum": 1, "maximum": 200},
         "maxSeconds": {"type": "integer", "minimum": 10, "maximum": 86400},
         # The chat's own choices (model, effort, permission_mode, transport) for the turns its agent works.
         "turnOptions": {"type": "object"}}
# A run started from a chat works through that chat's agent: real work takes hours, not Autopilot's 10 minutes.
CHAT_MAX_SECONDS = 6 * 3600
CHAT_MAX_MODEL_CALLS = 60
DEFINITIONS = [
    ("autopilot.start", "Complete an intent through scoped manuals and executable checks; models only decide branches. Retry requestId safely.", START, ["requestId", "text", "scopeTools"]),
    ("autopilot.get", "Read the durable checklist, actual model usage and per-item execution receipts. runId is run.runId from "
                      "autopilot.start's reply; a chat that did not start the run (an outside session) finds it with autopilot.list.",
     {"runId": TEXT}, ["runId"]),
    ("autopilot.list", "List durable autopilot runs in this workspace.", {}, []),
    ("autopilot.stop", "Stop before the next action; retain all receipts and completed work.", {"runId": TEXT}, ["runId"]),
    ("autopilot.resume", "Continue a stopped run without replaying completed or uncertain effects; original scope cannot widen.", {"runId": TEXT, "background": {"type": "boolean"}, "scopeTools": {"type": "array", "items": TEXT}}, ["runId"]),
]
COMMANDS = frozenset("autopilot_" + name + "_command" for name in ("start", "get", "list", "stop", "resume", "dismiss"))

def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

VERIFY = obj({"tool": TEXT, "argsJson": TEXT, "path": TEXT,
              "op": {"enum": ["eq", "contains", "exists"]}, "expectedJson": TEXT})
SELECT = obj({"id": TEXT, "chapter": TEXT, "procedure": TEXT, "inputsJson": TEXT, "verify": VERIFY})
PLAN = obj({"items": {"type": "array", "minItems": 1, "maxItems": 30,
                      "items": obj({"ask": TEXT, "doneWhen": TEXT, "selection": SELECT})},
            "dropped": {"type": "array", "items": obj({"ask": TEXT, "reason": TEXT})},
            "needsPerson": {"type": "array", "items": TEXT}})
DECISION = obj({"option": TEXT, "confident": {"type": "boolean"}, "reason": TEXT})
RECOVERY = obj({"selection": SELECT, "guidance": TEXT, "reason": TEXT})
_LOCK = threading.RLock()
_ACTIVE = set()
_WORKERS = {}  # (root, runId) -> the thread executing that run, while it runs
STOP_WAIT_SECONDS = 10.0
RESTART_STOP = "Neyvia restarted while this run was working"

def storage(service):
    folder = service.bus.root / ".neyvia" / "autopilot"
    folder.mkdir(parents=True, exist_ok=True)
    return folder

def state_path(service, identity):
    if not re.fullmatch(r"[a-f0-9]{32}", identity or ""):
        raise ValueError("runId must be a returned autopilot identity")
    return storage(service) / (identity + ".json")

def load(service, identity):
    return completion_truth(json.loads(state_path(service, identity).read_text(encoding="utf-8")))

@contextmanager
def state_lock(service, identity):
    folder = storage(service) / "state-locks" / identity
    folder.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 5
    while True:
        guard = manuals.execution_lock(folder)
        try:
            guard.__enter__()
            break
        except RuntimeError:
            if time.monotonic() > deadline:
                raise
            time.sleep(.01)
    try:
        yield
    finally:
        guard.__exit__(None, None, None)

def event_run(run):
    """What a window needs of a run that changed. While it works the window also reads the run itself, so what a manual
    read and a failed try's whole receipt stay in the saved run instead of going into every event again."""
    told = {key: value for key, value in run.items()
            if key not in {"cascade", "cascadeScope", "manualResolutions", "manualSelectionRetries", "learnedTransitions"}}
    if run["status"] not in {"planning", "running"}:
        return told
    def item(row):
        row = {key: value for key, value in row.items() if key != "failedReceipt"}
        if isinstance(row.get("receipt"), dict):
            row["receipt"] = {key: row["receipt"][key] for key in ("runId", "status", "checks", "error", "receiptPath") if key in row["receipt"]}
        if row.get("frontier"):
            row["frontier"] = [{key: value for key, value in patch.items() if key != "observed"} for patch in row["frontier"]]
        return row
    return {**told, "items": [item(row) for row in run["items"]]}


def save(service, run, *, control=None):
    worker_usage(service, run)
    path = state_path(service, run["runId"])
    with _LOCK, state_lock(service, run["runId"]):
        if control == "stop":
            current = load(service, run["runId"])
            if current["status"] != "completed":
                current.update(stopRequested=True, status="stopped")
            run.clear()
            run.update(current)
        clear = run.pop("_clearStop", False)
        if path.exists() and not clear:
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            if on_disk.get("stopRequested"):
                run["stopRequested"] = True
                if run["status"] != "completed":
                    run["status"] = "stopped"
            if on_disk.get("dismissed"):  # the owner removed it from the chat; a late save never brings it back
                run["dismissed"], run["dismissedAt"] = True, on_disk.get("dismissedAt")
        run["elapsedMs"] = int((time.time() - run["startedAt"]) * 1000)
        atomic_write_json(path, run)
    publish(service, run)


def publish(service, run, *, checklist=True):
    # The same bus drives both the future chat UI and the existing checklist.
    service.bus.put("autopilot:" + run["runId"], run)
    service.bus.emit("autopilot.state", {"run": event_run(run)})
    if checklist and run.get("sessionId") and run["items"] and not run.get("dismissed"):
        service.call("plan.update", {"sessionId": run["sessionId"], "plan": [
            {"step": row["ask"], "status": row["status"] if row["status"] in {"in_progress", "completed"} else "pending"}
            for row in run["items"]], "explanation": run.get("error", "Autopilot")[:300]})

def mirrors_plan(run, plan):
    """True when the chat's checklist is this run's own mirror (save() publishes the asks as its steps)."""
    asks = [row.get("ask") for row in run.get("items") or []]
    return bool(asks) and [row.get("text") for row in (plan or {}).get("items") or []] == asks


def dismiss(service, run):
    """The owner's Remove on a run that is not working: it leaves the chat for good, with the checklist (and so the
    chat's Mission card) it mirrored there, and it is off for good: it never resumes (start a new run instead).
    Its status, receipts and completed work are kept as recorded."""
    if run["status"] in {"planning", "running"} or (str(service.bus.root), run["runId"]) in _ACTIVE:
        return {"ok": False, "run": run, "error": "This run is still working. Stop it first, then remove it."}
    with _LOCK, state_lock(service, run["runId"]):
        current = load(service, run["runId"])
        current.update(dismissed=True, dismissedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        atomic_write_json(state_path(service, current["runId"]), current)
    service.bus.put("autopilot:" + current["runId"], current)
    service.bus.emit("autopilot.state", {"run": event_run(current)})
    session = current.get("sessionId")
    cleared = False
    if session and mirrors_plan(current, service.bus.get("plan:" + session)):
        # An explicit None is a clear the native chat read honours; the stop-gate goals went with that checklist.
        service.bus.put("plan:" + session, None)
        service.bus.put("cl:task-goals:" + session, [])
        service.bus.put("cl:task-goal-steps:" + session, {})
        from .mission_timeline import changed, linked_ids
        changed(service.bus.root, "chat:" + session, lambda: linked_ids(service.bus.root, session))
        cleared = True
    return {"ok": True, "run": current, "clearedChecklist": cleared}


def catalog(service, registry, scope):
    rows = []
    for record in manuals.records():
        _, sha, data = manuals.get_manual(record["id"], service.bus.root / ".neyvia")
        for chapter_id, chapter in data["chapters"].items():
            for name, procedure in chapter["procedures"].items():
                tools = {chapter["actions"][s["action"]]["tool"] for s in procedure["steps"] if "action" in s}
                tools |= {chapter["checks"][s["check"]]["tool"] for s in procedure["steps"] if s.get("check")}
                if tools.issubset(scope):
                    rows.append({"id": data["id"], "chapter": chapter_id, "procedure": name,
                                 "goal": procedure["goal"], "inputs": procedure["inputs"], "sha256": sha,
                                 "checks": list(chapter["checks"]), "judges": chapter["judge"]})
    return rows

def model(service, run, reason, prompt, schema, *, large=False, validate=None, normalize=None):
    from .autopilot_model import decide
    def budget():
        if stopped(service, run):
            raise RuntimeError("Stopped before the next model decision")
        remaining = run["maxSeconds"] - (time.time() - run["startedAt"])
        if remaining <= 1:
            raise RuntimeError("Autopilot elapsed-time budget reached")
        return min(120, remaining)

    small_model = os.environ.get("NEYVIA_AUTOPILOT_SMALL_MODEL", "gpt-6-luna")
    if small_model not in {"gpt-6-luna", "gpt-6.1-sol"}:
        raise ValueError("NEYVIA_AUTOPILOT_SMALL_MODEL must name a supported route")

    def provider(prompt, schema, root, model=None, timeout=120):
        model = model or small_model
        if len(run["models"]) >= run["maxModelCalls"]:
            raise RuntimeError("Autopilot model-call budget reached")
        timeout = min(timeout, budget())
        try:
            # The owner's Stop ends a running model call at once instead of after it (autopilot.get then reads active:false).
            result = decide(prompt, schema, root, model=model, timeout=timeout,
                            should_stop=lambda: stop_requested(service, run["runId"]))
        except Exception as exc:
            path = getattr(exc, "receipt_path", "")
            receipt = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
            row = {"model": model, "reason": reason, "status": "failed", "tokens": receipt.get("tokens") or {},
                   "usageKnown": receipt.get("tokens") is not None, "elapsedMs": receipt.get("elapsedMs"), "receiptPath": path}
            account(row)
            raise
        row = {key: result[key] for key in ("model", "tokens", "elapsedMs", "receiptPath")}
        row.update(reason=reason, status="completed", usageKnown=True)
        account(row)
        if normalize:
            normalize(result["answer"])
        return result

    def account(row):
        run["models"].append(row)
        for key, value in row["tokens"].items():
            if isinstance(value, (int, float)):
                run["tokens"][key] = run["tokens"].get(key, 0) + value
        save(service, run)

    timeout = budget()
    if run.get("efficiency", True):
        from .efficiency_cascade import Cascade
        def grounded(answer):
            if normalize:
                normalize(answer)
            Draft202012Validator(schema).validate(answer)
            return validate(answer) if validate else True
        try:
            result = Cascade(service.bus.root).decide(
                prompt, schema, scope={**run["cascadeScope"], "harness": "autopilot", "path": "autopilot:" + reason},
                preconditions={"intentSha256": digest(run["text"]), "promptSha256": digest(prompt)},
                validate=grounded, provider=provider, force_big=large, timeout=timeout,
                small_model=small_model)
        except Exception as exc:
            path = getattr(exc, "receipt_path", "")
            if path:
                failed = json.loads(Path(path).read_text(encoding="utf-8"))
                run.setdefault("cascade", []).append({"reason": reason, **{
                    key: failed.get(key) for key in ("route", "modelCalls", "elapsedMs", "receiptPath", "trace")}})
                save(service, run)
            raise
        run.setdefault("cascade", []).append({"reason": reason, **{
            key: result.get(key) for key in ("route", "modelCalls", "elapsedMs", "receiptPath", "trace")}})
        save(service, run)
    else:
        result = provider(prompt, schema, service.bus.root, model="gpt-6.1-sol" if large else small_model, timeout=timeout)
    if normalize:
        normalize(result["answer"])
    Draft202012Validator(schema).validate(result["answer"])
    if validate:
        validate(result["answer"])
    return result["answer"]


class ManualSelectionError(ValueError):
    """A planner guess that needs catalog correction before any execution."""


def resolve_manual_id(identity, rows, *, chapter="", procedure=""):
    """Resolve only unique live catalog identities; never invent an alias target."""
    identities = sorted({row["id"] for row in rows})
    if identity in identities:
        return identity
    if not isinstance(identity, str):
        raise ManualSelectionError("Manual selection must name a live catalog ID")

    def key(value):
        value = value.strip().casefold()
        value = re.sub(r"^(?:neyvia\.)?(?:manuals?[.:/])?", "", value)
        value = re.sub(r"\.manual(?:\.json)?$", "", value)
        return re.sub(r"[^a-z0-9]", "", value)

    # A chapter/procedure pair is stronger evidence than spelling similarity.
    matching = sorted({row["id"] for row in rows
                       if row["chapter"] == chapter and row["procedure"] == procedure})
    # Older planners marked an unknown alias as a frontier but retained the
    # exact live chapter/procedure. That unique ownership still grounds it.
    if identity == "":
        return matching[0] if len(matching) == 1 else ""
    candidates = matching or identities
    aliases = [value for value in candidates if key(value) == key(identity)]
    if len(aliases) == 1:
        return aliases[0]
    scored = sorted(((SequenceMatcher(None, key(identity), key(value)).ratio(), value)
                     for value in candidates), reverse=True)
    if scored and scored[0][0] >= .82 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= .08):
        return scored[0][1]
    if len(matching) == 1:
        return matching[0]
    raise ManualSelectionError("No unique live manual matches the planner selection")


def selection_model(service, run, reason, prompt, schema, rows, *, large=False, validate=None):
    """Constrain IDs to this live scoped index and retry one invalid selection."""
    schema = deepcopy(schema)
    selection_schema = (schema["properties"]["items"]["items"]["properties"]["selection"]
                        if "items" in schema["properties"] else schema["properties"]["selection"])
    selection_schema["properties"]["id"] = {"type": "string", "enum": ["", *sorted({row["id"] for row in rows})]}
    prompt += ("\nManual IDs must be exact live catalog IDs in the schema. The host resolves unique manual aliases "
               "and typos, so choose their canonical live IDs rather than treating alias spelling as a frontier. "
               "Empty id means no safe catalog route.")
    rejected = []

    def normalize(answer):
        selections = ([item["selection"] for item in answer["items"]]
                      if "items" in answer else [answer["selection"]])
        for selected in selections:
            original = selected["id"]
            try:
                resolved = resolve_manual_id(original, rows, chapter=selected["chapter"], procedure=selected["procedure"])
            except ManualSelectionError as exc:
                rejected.append(str(exc))
                raise
            if resolved != original:
                selected["id"] = resolved
                run.setdefault("manualResolutions", []).append({"from": original, "to": resolved,
                    "chapter": selected["chapter"], "procedure": selected["procedure"], "reason": reason})

    for attempt in range(2):
        rejected.clear()
        try:
            return model(service, run, reason, prompt, schema, large=large, validate=validate, normalize=normalize)
        except Exception:
            if not rejected:
                raise
            if attempt:
                raise ManualSelectionError("Planner could not select a live manual after one catalog retry") from None
            run.setdefault("manualSelectionRetries", []).append({"reason": reason, "error": rejected[-1]})
            save(service, run)
            prompt += "\nThe previous selection did not resolve to a unique live manual. Retry once using only the supplied catalog."

def decode_selection(selection):
    selected = {key: selection[key] for key in ("id", "chapter", "procedure")}
    selected["inputs"] = json.loads(selection["inputsJson"])
    verification = selection["verify"]
    selected["verify"] = {"tool": verification["tool"], "args": json.loads(verification["argsJson"]),
                          "expect": {"path": verification["path"], "op": verification["op"],
                                     "value": json.loads(verification["expectedJson"])}}
    return selected

def checked_selection(service, selected, registry, run):
    if not selected["id"]:
        raise ManualSelectionError("No safe scoped manual procedure was selected")
    rows = run.get("cascadeScope", {}).get("manuals", [])
    if rows:
        selected["id"] = resolve_manual_id(selected["id"], rows, chapter=selected["chapter"], procedure=selected["procedure"])
    _, sha, data = manuals.get_manual(selected["id"], service.bus.root / ".neyvia")
    manuals.validate(data, registry)
    _, chapter, procedure = manuals.chapter_entry(data, selected["chapter"], "procedures", selected["procedure"])
    Draft202012Validator(procedure["inputs"]).validate(selected["inputs"])
    verify = selected["verify"]
    if verify["tool"] not in run["scopeTools"]:
        raise PermissionError("Acceptance observer is outside the allowed scope")
    spec = registry.describe(verify["tool"])
    if spec["mutability_class"] not in {"read", "none"} or verify["tool"] not in SAFE_READS:
        raise PermissionError("Acceptance must use an observational tool")
    Draft202012Validator(spec["inputSchema"]).validate(verify["args"])
    for position, step in enumerate(procedure["steps"]):
        if "action" not in step:
            continue
        action = chapter["actions"][step["action"]]
        if action["tool"] not in run["scopeTools"]:
            raise PermissionError("Manual action is outside the allowed scope")
        if action["tool"] not in SAFE_READS | {"workspace.write"}:
            raise PermissionError("Action requires explicit irreversible/external approval: " + action["tool"])
        if action["tool"] == "workspace.write":
            source = next((s for s in procedure["steps"][:position] if s.get("save") == "before"), None)
            if step.get("check") and not source and "expectedSha256" not in step["args"]:
                continue  # a new file: the tool refuses a path that exists, and the step reads back what it wrote
            if (not step.get("check") or not source or chapter["actions"][source["action"]]["tool"] != "workspace.read" or
                    step["args"].get("expectedSha256") != {"$result": "before.sha256"} or
                    source["args"].get("path") != step["args"].get("path")):
                raise PermissionError("Automatic writes require saved source on the same path, CAS hash and executable readback")
    return sha, data, chapter

# Ordinary local observations and CAS edits can run unattended. Everything else
# remains an explicit authority boundary, even if a manual says reversible.
SAFE_READS = frozenset({"workspace.read", "workspace.search", "runtime.environment", "neyvia.manual.compiled",
                       "neyvia.manual.versions", "neyvia.manual.index", "neyvia.notes.list", "neyvia.notes.read",
                       "neyvia.files.list", "neyvia.files.stat", "neyvia.files.read", "neyvia.app_sdk.describe", "neyvia.app_sdk.state"})


def verify_app_goal(service, run, dispatch):
    """A caller-authorized live journey is required before an app run can finish."""
    goal = run.get("appGoal")
    if not goal:
        return
    if "neyvia.app_sdk.verify" not in run["scopeTools"]:
        raise PermissionError("App completion requires app_sdk.verify in the original caller scope")
    recovering = run.get("appGoalAttemptStatus") == "executing"
    if not recovering:
        run["appGoalAttempt"] = int(run.get("appGoalAttempt", 0)) + 1
        run["appGoalActionId"] = "autopilot:" + str(run.get("runId", "app-goal")) + ":app-goal:" + str(run["appGoalAttempt"])
    action_id = run["appGoalActionId"]
    run["appGoalAttemptStatus"] = "executing"
    if run.get("runId"):
        save(service, run)
    result = dispatch("neyvia.app_sdk.verify", goal, action_id=action_id)
    run["appGoalVerification"] = result
    run["appGoalAttemptStatus"] = "returned"
    observed = manuals.unwrap(result)
    run["appGoalVerification"] = observed
    if observed.get("ok") is not True:
        raise RuntimeError("Running app failed its goal checks; Autopilot cannot mark this run done")
    if recovering:
        # The prior intent is reconciled first; its saved result cannot supply
        # fresh completion evidence after the process was interrupted.
        verify_app_goal(service, run, dispatch)


def completed_response(service, run, dispatch):
    """Completed app runs are rechecked when retried or resumed, never replayed."""
    if run.get("status") == "completed" and run.get("appGoal"):
        try:
            verify_app_goal(service, run, dispatch)
        except Exception as exc:
            run.update(status="blocked", error=str(exc)[:2000])
        save(service, run)
    return {"ok": run["status"] == "completed", "run": run, "replayed": True}

def explore(service, run, item, rows, registry, dispatch, failure):
    """Observe the frontier, propose a quarantined patch and use a grounded route."""
    observer = "runtime.environment"
    observed = manuals.unwrap(dispatch(observer, {}, action_id="")) if observer in run["scopeTools"] else {"catalog": rows}
    prompt = ("An autopilot item met a manual frontier. Choose a current existing procedure that fulfills the ask, "
              "and a concise guidance patch explaining the discovered mapping. Never request promotion or tools outside scope. "
              "Empty id means no safe route. Return selection with a final observational verifier proving the exact ask.\n" +
              canonical({"intent": run["text"], "item": item, "failure": failure, "observed": observed, "catalog": rows}))
    def grounded(answer):
        selected = decode_selection(answer["selection"])
        if selected["id"]:
            checked_selection(service, selected, registry, run)
        return True
    answer = selection_model(service, run, "frontier: explored scoped observation and repair", prompt, RECOVERY,
                             rows, large=True, validate=grounded)
    selected = decode_selection(answer["selection"])
    if not selected["id"]:
        raise ManualSelectionError("No safe scoped manual procedure fulfills this ask")
    patch_id = selected["id"]
    _, sha, data = manuals.get_manual(patch_id, service.bus.root / ".neyvia")
    chapter = selected["chapter"] if selected["chapter"] in data["chapters"] else next(iter(data["chapters"]))
    from .manual_versions import quarantine
    from .manual_state import escape
    patch = quarantine(service.bus.root / ".neyvia", patch_id, sha, answer["reason"],
                       {"autopilotRun": run["runId"], "ask": item["ask"], "failure": failure, "observed": observed},
                       [{"op": "add", "path": "/chapters/" + escape(chapter) + "/guidance/-", "value": answer["guidance"]}])
    item.setdefault("frontier", []).append({**patch, "observed": observed, "reason": answer["reason"]})
    checked_selection(service, selected, registry, run)
    item["selection"] = selected
    save(service, run)

# -- delegated work -----------------------------------------------------------
# A chat run hands a step no manual covers to the chat's own agent, held to the run's saved scope by the broker
# (connected_sessions/tool_scope.py), never by prompt text. "Look only" goes out as a read-only tool scope: each provider
# runs in its own read-only setup and the broker denies every approval that is not a read, so the agent cannot write.
# "Look and edit" allows only Autopilot's checked (CAS) edits, which no chat agent can be held to: that delegation is
# still refused before anything is sent. Reports stay assertions; agent_check needs a fresh outcome observation.
AGENT_ATTEMPTS = 3
AGENT_POLL_SECONDS = 2.0
AGENT_BUSY_WAIT_SECONDS = 5.0
_AGENT_ACTIVE = {"queued", "running", "waiting_approval", "waiting_input"}
_REPORT_CHARS = 6000
EDIT_DELEGATION_REFUSED = ("Autopilot could not do this step with its own checked file edits. In Look and edit it may not hand the step to "
                           "the chat's agent, which can't be held to those, so no agent turn was sent. Ask for this in the chat instead.")


def delegation_scope(run):
    """The broker tool scope a delegated step runs under, or None when the saved scope cannot be enforced on an agent."""
    tools = set(run.get("scopeTools") or [])
    return {"name": "read-only", "tools": sorted(tools)} if tools and tools <= SAFE_READS else None


def _closing_line(report):
    """The agent's own last 'Done:'/'Blocked:' line; a harness may append its own status lines after it."""
    marked = [line for line in report.splitlines() if re.match(r"\s*\**(?:done|blocked):", line, re.I)]
    return marked[-1] if marked else ""


def agent_prompt(run, item, number, attempts):
    lines = [f"Autopilot is driving this chat: step {number + 1} of {len(run['items'])}. Do this step now and finish it "
             "yourself. Do not stop at a plan or ask me to choose.",
             "This step may only look: reading and searching work, while edits, commands that change things, the web and "
             "sub-agents are switched off for this turn and any request for them is refused.",
             "Step: " + item["ask"], "Done when: " + item["doneWhen"], "My whole ask, for context: " + run["text"][:4000]]
    if attempts:
        last = attempts[-1]
        lines.append("Your last try is not done yet: " + (last.get("gap") or last.get("error") or "no report came back")
                     + ". Close exactly that gap.")
    lines.append("End your reply with one line that starts with 'Done:' (what you found and how you checked it) or "
                 "'Blocked:' (the exact reason, for example the edit this step would need).")
    return "\n\n".join(lines)


def _agent_report(broker, session_id, after_seq):
    """The chat agent's final words in this turn: the last assistant message after ``after_seq``."""
    page = broker.read(session_id, limit=60)
    texts = [str((it.get("data") or {}).get("text") or "") for it in page.get("items") or []
             if it.get("kind") == "assistant" and int(it.get("seq") or 0) > after_seq]
    texts = [text for text in texts if text.strip()]
    return texts[-1][-_REPORT_CHARS:] if texts else ""


def _last_seq(broker, session_id):
    items = broker.read(session_id, limit=1).get("items") or []
    return max((int(it.get("seq") or 0) for it in items), default=0)


def agent_turn(service, run, item, number, attempts):
    """Send one scoped turn to the chat's agent and wait for it; Stop or the time budget ends the turn too."""
    scope = delegation_scope(run)
    if scope is None:
        run["delegatedScope"] = {"tools": list(run["scopeTools"]), "enforced": False}
        save(service, run)
        raise PermissionError((str(run.get("plannerNote") or "") + " " + EDIT_DELEGATION_REFUSED).strip())
    from .connected_sessions.registry import ConnectedError
    broker = service.broker()
    session_id = run.get("delegatedSessionId")
    prompt = agent_prompt(run, item, number, attempts)
    # The chat's model, effort and transport carry over; its permission pick never does: the scope replaces it.
    options = {key: value for key, value in (run.get("turnOptions") or {}).items() if key in {"model", "effort", "transport"}}
    options["toolScope"] = scope
    from .connected_sessions.authors import automation
    sender = automation("autopilot", run["runId"])
    options["parentSessionId"] = run["sessionId"]
    run["delegatedScope"] = {"tools": scope["tools"], "name": scope["name"], "enforced": True, "by": "broker"}
    # One id per turn for the run's whole life (Try again and re-planning included): a chat never sees an id twice.
    run["agentTurnSeq"] = int(run.get("agentTurnSeq") or 0) + 1
    request_id = "autopilot-" + run["runId"][:16] + "-" + str(number) + "-" + str(run["agentTurnSeq"]) + "-" + uuid.uuid4().hex[:8]
    while True:
        if stopped(service, run):
            raise RuntimeError("Stopped before the next agent turn")
        try:
            after = _last_seq(broker, session_id) if session_id else 0
            if session_id:
                started = broker.send(session_id, prompt, request_id, options, sender=sender)
            else:
                parent = broker.require_summary(run["sessionId"])
                from .connected_sessions.titles import task_creation
                folder = run.get("folder") or parent.cwd
                started = broker.new("neyvia", folder, prompt, request_id, options, sender=sender,
                                     creation=task_creation(item["ask"], run["text"], folder))
                session_id = started.get("sessionId")
                run["delegatedSessionId"] = session_id
            break
        except ConnectedError as exc:
            if exc.code == "tool_scope_unsupported":
                save(service, run)
                raise PermissionError(exc.message) from exc
            # The person (or another run) is using the chat: wait for it instead of failing the step.
            if exc.code not in {"session_busy", "session_live_elsewhere", "adapter_busy", "app_server_starting"}:
                raise
            time.sleep(AGENT_BUSY_WAIT_SECONDS)
    turn = {"runId": started.get("runId"), "sessionId": session_id, "requestId": request_id, "startedAt": _now(), "state": started.get("state"),
            "toolScope": scope["name"]}
    item.setdefault("agentTurns", []).append(turn)
    held = started.get("toolScope") or {}
    if held.get("name") != scope["name"]:
        # A transport that dropped the scope would run the agent with the chat's own rights: end it before it acts.
        try:
            broker.stop(turn["runId"])
        finally:
            turn.update(state="refused", endedAt=_now(), error="The broker did not confirm the look-only scope")
            save(service, run)
        raise PermissionError("Agent delegation refused: the broker did not confirm the look-only tool scope, so the turn was stopped.")
    turn["enforcedBy"] = list(held.get("enforcedBy") or [])
    save(service, run)
    record = started
    try:
        while record.get("state") in _AGENT_ACTIVE:
            if stopped(service, run):
                broker.stop(turn["runId"])
                raise RuntimeError("Stopped while the chat's agent was working; the turn was ended")
            if record.get("state") == "waiting_input" and run.get("waiting") is None:
                run["waiting"] = {"item": number, "reason": "The chat's agent is waiting for your answer in the chat"}
                save(service, run)
            time.sleep(AGENT_POLL_SECONDS)
            record = broker.get_run(turn["runId"])
            if not session_id and record.get("sessionId"):
                session_id = record["sessionId"]
                run["delegatedSessionId"] = session_id
                turn["sessionId"] = session_id
            if record.get("state") != "waiting_input" and run.get("waiting"):
                run.pop("waiting", None)
                save(service, run)
    except RuntimeError as exc:
        if "budget" in str(exc):
            broker.stop(turn["runId"])
        raise
    refusals = list((record.get("toolScope") or {}).get("refusals") or [])
    turn.update(state=record.get("state"), error=record.get("error"), endedAt=_now(), scopeRefusals=refusals,
                report=_agent_report(broker, session_id, after))
    save(service, run)
    return turn


def agent_check(service, run, item, turn, *, triage=None, registry=None, dispatcher=None):
    """Reports are assertions. Only a fresh scoped outcome observation can finish an item."""
    report = turn.get("report") or ""
    base = {"done": False, "by": "observation", "reportedDone": bool(re.match(r"\s*\**done:", _closing_line(report), re.I)),
            "needsReview": True, "gap": "Reported done — not verified" if report else "No outcome has been verified"}
    if turn.get("state") != "completed" or not turn.get("runId"):
        return {**base, "gap": "The worker turn did not complete"}
    acceptance = item.get("acceptance") or {}
    verify = acceptance.get("verify")
    if not verify or acceptance.get("doneWhen") != item.get("doneWhen") or acceptance.get("ask") != item.get("ask"):
        if run.get("plannerNote"):
            return {**base, "gap": base["gap"] + ". " + run["plannerNote"] + " So there is no check to run on what the chat's agent did: look at it yourself."}
        return {**base, "gap": base["gap"] + ": no saved outcome check bound to this ask and Done when"}
    try:
        registry, dispatch = manuals.context(service, dispatcher, registry)
        tool = verify["tool"]
        spec = registry.describe(tool)
        if tool not in run["scopeTools"] or tool not in SAFE_READS or spec["mutability_class"] not in {"read", "none"}:
            raise PermissionError("Outcome check is outside the saved read-only scope")
        Draft202012Validator(spec["inputSchema"]).validate(verify["args"])
        if verify["expect"].get("op") not in {"eq", "contains", "exists"}:
            raise ValueError("Unsupported outcome comparison")
        observed = manuals.unwrap(dispatch(tool, verify["args"], action_id=""))
        passed = isinstance(observed, dict) and observed.get("ok") is not False and not observed.get("error") and manuals.expect(observed, verify["expect"], {}, {}, workplace(service, run))
        witness = {**deepcopy(verify), "passed": passed, "observed": observed, "observedAt": _now(),
                   "basis": "outcome-observation", "doneWhen": item["doneWhen"], "ask": item["ask"],
                   "bindingSha256": digest(acceptance), "workerRunId": turn.get("runId")}
        item["verification"] = witness
        return {**base, "done": passed, "needsReview": not passed, "verification": witness,
                "gap": "" if passed else "The fresh outcome observation did not satisfy Done when"}
    except Exception as exc:
        return {**base, "gap": base["gap"] + ": " + str(exc)[:400]}


def worker_usage(service, run):
    """Join distinct worker run IDs, including prior attempts; never sum thread totals."""
    from .model_usage import counters
    turns = [turn for item in run.get("items") or [] for turn in
             [*(item.get("earlierTurns") or []), *(item.get("agentTurns") or [])]]
    seen, rows = set(), []
    for turn in turns:
        identity = turn.get("runId")
        if not identity or identity in seen:
            continue
        seen.add(identity)
        try:
            record = service.broker().get_run(identity)
            usage = record.get("usage") or {}
        except Exception:
            usage = {}
        measured = counters(usage) if usage.get("coverage") != "thread_total_only" else None
        requests = usage.get("requests") if usage.get("coverage") != "thread_total_only" else None
        requests = requests if isinstance(requests, int) and not isinstance(requests, bool) and requests >= 0 else None
        row = {"runId": identity, "tokens": measured["totalTokens"] if measured else None,
               "calls": requests, "coverage": usage.get("coverage", "reported" if measured else "unknown")}
        turn["executionUsage"] = row
        rows.append(row)
    unknown_ids = sum(not turn.get("runId") for turn in turns)
    def summary(rows):
        return {"tokens": sum(row["tokens"] or 0 for row in rows), "calls": sum(row["calls"] or 0 for row in rows),
                "unknownTokenRuns": sum(row["tokens"] is None for row in rows),
                "unknownCallRuns": sum(row["calls"] is None for row in rows)}
    orchestration = []
    for call in run.get("models") or []:
        token = call.get("tokens") or {}
        total = token.get("total")
        if total is None and all(isinstance(token.get(key), int) for key in ("input", "output")):
            total = token["input"] + token["output"]
        orchestration.append({"tokens": total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None, "calls": 1})
    execution = summary(rows)
    execution["unknownTokenRuns"] += unknown_ids
    execution["unknownCallRuns"] += unknown_ids
    run["usage"] = {"orchestration": summary(orchestration), "execution": execution, "workers": rows}
    return run


def completion_truth(run):
    """Legacy report-only success remains an assertion when read or resumed."""
    if "needsPaul" in run:  # the key of runs saved before 15 Dec
        run["needsPerson"] = run.pop("needsPaul")
    for item in run.get("items") or []:
        if item.get("route") != "agent" or item.get("status") != "completed":
            continue
        witness = item.get("verification") or {}
        acceptance = item.get("acceptance") or {}
        if not (witness.get("basis") == "outcome-observation" and witness.get("passed") is True
                and witness.get("observedAt") and witness.get("bindingSha256") == digest(acceptance)
                and acceptance.get("doneWhen") == item.get("doneWhen") and acceptance.get("ask") == item.get("ask")):
            item.update(status="needs_review", reportedDone=True)
            run.update(status="needs_review", error="Reported done — not verified")
    return run


def agent_item(service, run, item, number, *, reason="", registry=None, dispatcher=None):
    """Work one step through the chat's agent until it is checked done; raise when it cannot be."""
    item.update(route="agent", status="in_progress", effectUncertain=False)
    if reason:
        item["agentReason"] = reason[:500]
    save(service, run)
    attempts = [turn for turn in item.get("agentTurns") or [] if turn.get("checked")]
    item["agentTurns"] = attempts
    while len(attempts) < AGENT_ATTEMPTS:
        turn = agent_turn(service, run, item, number, attempts)
        verdict = agent_check(service, run, item, turn, registry=registry, dispatcher=dispatcher)
        refused = turn.get("scopeRefusals") or []
        if refused and not verdict["done"]:
            # The broker's own words come first: what the agent tried that this look-only step may not do.
            verdict["gap"] = refused[-1]["reason"] + (" " + verdict["gap"] if verdict.get("gap") else "")
        turn.update(checked=True, done=verdict["done"], reportedDone=verdict.get("reportedDone", False), by=verdict["by"], gap=verdict.get("gap", ""), checkedAt=_now())
        attempts = item["agentTurns"]
        save(service, run)
        if verdict.get("needsReview"):
            item["status"] = "needs_review"
            run.update(status="needs_review", error=verdict["gap"])
            save(service, run)
            raise RuntimeError(verdict["gap"])
        if verdict["done"]:
            item["status"] = "completed"
            save(service, run)
            return
        if verdict.get("blocked") and len(attempts) >= 2 and attempts[-2].get("gap") == verdict["gap"]:
            break  # the agent says the same thing twice: it truly can't go on alone
    raise RuntimeError("The chat's agent could not finish this step after " + str(len(attempts)) + " tries: "
                       + (attempts[-1].get("gap") if attempts else "no turn ran"))


def stop_requested(service, identity):
    """The durable stop flag only (no budget check): polled while a model call runs."""
    try:
        return bool(load(service, identity).get("stopRequested"))
    except (OSError, ValueError):
        return False


def stopped(service, run):
    saved = load(service, run["runId"])
    if saved.get("stopRequested"):
        run.update(status="stopped", stopRequested=True)
        return True
    if time.time() - run["startedAt"] > run["maxSeconds"]:
        raise RuntimeError("Autopilot elapsed-time budget reached")
    return False


LAYA_JUDGE_TASK = "autopilot-judge"
_LAYA_CONTEXT_CHARS = 12000


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _bounded(value):
    text = canonical(value)
    if len(text) <= _LAYA_CONTEXT_CHARS:
        return value
    return {"truncated": True, "sha256": digest(value), "head": text[:_LAYA_CONTEXT_CHARS]}


def laya_judgement(service, run, item, judge, receipt, *, triage=None):
    """LAYA's answer to a grounded manual judgement, recorded as {judge, by:"laya", decision|None, route, reason}.

    A confident, valid LAYA answer (route "laya", one of the offered options) decides; anything else abstains and the
    caller keeps the model route. A judgement bound to a screenshot/artifact (kind model) is not LAYA's to read, and a
    LAYA judge the manual runner already asked (judge.laya) is not asked twice."""
    base = {"judge": judge["id"], "by": "laya", "decision": None, "at": _now()}
    if judge.get("kind") == "model":
        return {**base, "route": "not-asked", "confidence": None,
                "reason": "This judgement is bound to a screenshot or artifact LAYA cannot read; the model decides"}
    prior = judge.get("laya")
    if isinstance(prior, dict) and prior.get("by") == "laya" and not prior.get("decision"):
        return {**base, "route": prior.get("route") or "escalate", "confidence": prior.get("confidence"), "askedBy": "manual-runner",
                "reason": "LAYA already abstained in the manual runner (" + str(prior.get("route")) + "); the model decides"}
    context = {"intent": run["text"][:4000], "ask": item["ask"], "doneWhen": item["doneWhen"],
               "constraints": judge.get("constraints", ""), "inputs": _bounded(item["selection"]["inputs"]),
               "observed": _bounded(receipt.get("results") or {})}
    try:
        if triage is None:
            from .laya_service import triage
        answer = triage(service.bus.root, LAYA_JUDGE_TASK, judge["question"], list(judge["options"]), context=context,
                        path="autopilot.judge:" + judge["id"])
    except Exception as exc:  # noqa: BLE001 - LAYA never stops a run; it just doesn't decide
        answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
    route, decision, confidence = answer.get("route"), answer.get("decision"), answer.get("confidence")
    confidence = round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None
    if route == "laya" and decision in judge["options"]:
        return {**base, "decision": decision, "route": route, "confidence": confidence,
                "reason": "LAYA decided " + decision + " with confidence " + str(confidence)}
    return {**base, "route": route or "unavailable", "confidence": confidence,
            "reason": "LAYA was not confident (" + str(route or "unavailable") + "); the model decides"}


def learn_completed(service, run, item):
    """Publish executable, scoped transitions only after real acceptance passes."""
    if not run.get("efficiency", True) or item.get("transitionId"):
        return
    from .transition_memory import TransitionStore
    store = TransitionStore(service.bus.root)
    selected = item["selection"]
    completed = [{"selectionSha256": digest(row["selection"]),
                  "verificationSha256": digest(row["verification"])}
                 for row in run["items"] if row is not item and row["status"] == "completed"
                 and row.get("route") != "agent"]  # agent steps carry no manual verification
    before = {"type": "autopilot.verified_state", "intentSha256": digest(run["text"]),
              "scopeSha256": digest(run["cascadeScope"]), "completed": completed}
    effect = {**before, "completed": completed + [{"selectionSha256": digest(selected),
                                                  "verificationSha256": digest(item["verification"])}]}
    args = {"scriptId": item["scriptId"], "inputs": selected["inputs"]} if item["route"] == "script" else {
        key: selected[key] for key in ("id", "chapter", "procedure", "inputs")}
    args["scopeTools"] = run["scopeTools"]
    operation = {"type": "manual.script.run" if item["route"] == "script" else "manual.run", "args": args,
                 "acceptance": {key: selected["verify"][key] for key in ("tool", "args", "expect")}}
    proof = {"status": "completed", "operation": operation, "effect": effect,
             "checks": [{"kind": "manual-completed", "passed": item["receipt"]["status"] == "completed"},
                        {"kind": "acceptance", "passed": item["verification"]["passed"]}],
             "manualReceipt": item["receipt"], "verification": item["verification"],
             "autopilotRunId": run["runId"]}
    path = storage(service) / run["runId"] / ("transition-" + str(run["items"].index(item)) + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, proof)
    row = store.learn(goal={"type": "autopilot.item", "ask": item["ask"], "doneWhen": item["doneWhen"]},
                      preconditions=before, operation=operation, effect=effect,
                      failure={"type": "escalate", "on": ["changed_scope", "changed_precondition", "failed_acceptance"],
                               "requires": "reconcile before any effect replay"},
                      receipt={"receiptPath": str(path)}, scope=run["cascadeScope"])
    item["transitionId"] = row["id"]
    run.setdefault("learnedTransitions", []).append(row)


def replay_completed(service, run, item, registry, dispatch, rows):
    """Reuse a checked operation, with fresh observation and unchanged authority."""
    if not run.get("efficiency", True):
        return False
    started = time.monotonic()
    from .transition_memory import TransitionStore
    selected = item["selection"]
    _, _, chapter = checked_selection(service, selected, registry, run)
    procedure = chapter["procedures"][selected["procedure"]]
    # A remembered judgement cannot authorize a fresh effect. Those paths keep
    # the ordinary grounded judgement loop, including its model budget.
    if any("judge" in step for step in procedure["steps"]):
        return False
    completed_items = [row for row in run["items"] if row is not item and row["status"] == "completed"
                       and row.get("route") != "agent"]
    before = {"type": "autopilot.verified_state", "intentSha256": digest(run["text"]),
              "scopeSha256": digest(run["cascadeScope"]), "completed": [
                  {"selectionSha256": digest(row["selection"]), "verificationSha256": digest(row["verification"])}
                  for row in completed_items]}
    store = TransitionStore(service.bus.root)
    found = store.lookup({"type": "autopilot.item", "ask": item["ask"], "doneWhen": item["doneWhen"]},
                         before, run["cascadeScope"])
    if found["status"] == "conflict":
        item["memoryConflict"] = [row["id"] for row in found["rows"]]
        item["quarantinedMemoryTransitions"] = item["memoryConflict"]
        explore(service, run, item, rows, registry, dispatch,
                {"kind": "executable-memory-conflict", "transitionIds": item["memoryConflict"],
                 "instruction": "Reconcile through the current grounded catalog; disputed memory cannot execute."})
        return False
    if found["status"] != "match":
        return False
    row = found["row"]
    expected_args = {key: selected[key] for key in ("id", "chapter", "procedure", "inputs")}
    expected_args["scopeTools"] = run["scopeTools"]
    expected_operation = {"type": "manual.run", "args": expected_args, "acceptance": selected["verify"]}
    if row["operation"] != expected_operation:
        item["quarantinedMemoryTransitions"] = [row["id"]]
        explore(service, run, item, rows, registry, dispatch,
                {"kind": "executable-memory-selection-disagreement", "transitionIds": [row["id"]]})
        return False
    def observe():
        live = []
        for prior in completed_items:
            verify = prior["selection"]["verify"]
            observed = manuals.unwrap(dispatch(verify["tool"], verify["args"], action_id=""))
            passed = isinstance(observed, dict) and observed.get("ok") is not False and not observed.get("error") and manuals.expect(observed, verify["expect"], {}, {}, workplace(service, run))
            verification = {"passed": passed, "observed": observed, **verify}
            if not passed or verification != prior["verification"]:
                raise RuntimeError("A previously completed effect changed; memory escalation required")
            live.append({"selectionSha256": digest(prior["selection"]), "verificationSha256": digest(verification)})
        if item.get("receipt"):
            verify = selected["verify"]
            observed = manuals.unwrap(dispatch(verify["tool"], verify["args"], action_id=""))
            passed = isinstance(observed, dict) and observed.get("ok") is not False and not observed.get("error") and manuals.expect(observed, verify["expect"], {}, {}, workplace(service, run))
            item["verification"] = {"passed": passed, "observed": observed, **verify}
            if not passed:
                raise RuntimeError("Replayed operation failed fresh acceptance; reconcile effects")
            live.append({"selectionSha256": digest(selected), "verificationSha256": digest(item["verification"])})
        return {**before, "completed": live}
    def execute_operation(operation):
        checked_selection(service, selected, registry, run)
        item.update(effectUncertain=True, route="memory", memoryTransitionId=row["id"])
        save(service, run)
        receipt = manuals.call(service, operation["type"], operation["args"], dispatcher=dispatch, registry=registry)
        item["receipt"] = receipt
        save(service, run)
        if receipt["status"] != "completed":
            raise RuntimeError("Memory replay did not complete; reconcile effects before retrying")
        return receipt
    try:
        replay = store.replay(row, execute_operation, observe, run["cascadeScope"], before)
    except ValueError as exc:
        if not (item.get("receipt") and (item.get("verification") or {}).get("passed")):
            raise
        # What was remembered holds every byte that was read then. The file changed since, the step ran again now and its own
        # fresh check passed: that is what was asked. The memory stays as it was.
        replay = {"status": "completed", "changedSince": str(exc)[:300], "transitionId": row["id"], "goal": row["goal"]}
        item["transitionId"] = row["id"]
    elapsed = round((time.monotonic() - started) * 1000, 3)
    replay["elapsedMs"] = elapsed
    item.update(effectUncertain=False, memoryReplay=replay)
    run.setdefault("cascade", []).append({"reason": "executable item replay", "route": "memory",
                                          "modelCalls": [], "transitionId": row["id"], "elapsedMs": elapsed})
    save(service, run)
    return True


def learn_journey(service, run):
    rows = run.get("learnedTransitions", [])
    if len(rows) < 2 or run.get("journeyTransitionId"):
        return
    from .transition_memory import TransitionStore
    operation = {"type": "sequence", "steps": [{"operation": row["operation"],
                  "preconditions": row["preconditions"], "effect": row["effect"]} for row in rows]}
    path = storage(service) / run["runId"] / "journey-transition.json"
    atomic_write_json(path, {"status": "completed", "operation": operation, "effect": rows[-1]["effect"],
                            "checks": [{"kind": "all-items-completed-and-accepted", "passed": True}],
                            "autopilotRunId": run["runId"], "transitionIds": [row["id"] for row in rows]})
    row = TransitionStore(service.bus.root).compose(
        rows, goal={"type": "autopilot.journey", "intent": run["text"]},
        receipt={"receiptPath": str(path)}, scope=run["cascadeScope"])
    run["journeyTransitionId"] = row["id"]

def execute(service, identity, registry, dispatch):
    key = (str(service.bus.root), identity)
    with _LOCK:
        _WORKERS[key] = threading.current_thread()
    lockroot = storage(service) / identity
    lockroot.mkdir(exist_ok=True)
    try:
        with manuals.execution_lock(lockroot):
            return _execute(service, identity, registry, dispatch)
    except RuntimeError as exc:
        with _LOCK:
            _ACTIVE.discard(key)
        return {"ok": False, "run": load(service, identity), "error": str(exc)}
    finally:
        with _LOCK:
            if _WORKERS.get(key) is threading.current_thread():
                _WORKERS.pop(key, None)


def worker_alive(service, identity):
    """True only while a worker thread for this run is admitted and really running."""
    key = (str(service.bus.root), identity)
    with _LOCK:
        thread = _WORKERS.get(key)
        return key in _ACTIVE and thread is not None and thread.is_alive()


def wait_quiet(service, identity, seconds=STOP_WAIT_SECONDS):
    """Wait (bounded) for this run's worker to return after a stop; a model call in flight is ended by the stop."""
    key = (str(service.bus.root), identity)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with _LOCK:
            thread = _WORKERS.get(key)
        if thread is None or thread is threading.current_thread() or not thread.is_alive():
            break
        thread.join(min(.1, max(0.0, deadline - time.monotonic())))
    return worker_alive(service, identity)

def settle_cut_off(service):
    """After a restart: every run that was at work when Neyvia stopped is shown as turned off, and goes on when the person
    turns it back on. Answers how many another program of this PC still works on (an old service that is ending): look again."""
    elsewhere = 0
    for path in sorted(storage(service).glob("*.json")):
        try:
            if (run := json.loads(path.read_text(encoding="utf-8")))["status"] not in {"planning", "running"}:
                continue
            identity, place = run["runId"], worker_place(run.get("worker"))
            if place == "gone":
                lockroot = storage(service) / identity
                lockroot.mkdir(exist_ok=True)
                try:
                    with manuals.execution_lock(lockroot):
                        with _LOCK, state_lock(service, identity):
                            run = _cut_off(service, path)
                        if run:  # The chat may have another checklist by now: only this run's own is brought up to date.
                            publish(service, run, checklist=mirrors_plan(run, service.bus.get("plan:" + str(run.get("sessionId") or ""))))
                except RuntimeError:  # a worker holds it
                    place = "elsewhere"
            elsewhere += place == "elsewhere"
        except Exception:  # noqa: BLE001 - one damaged run never holds up the others
            import logging
            logging.getLogger(__name__).exception("Autopilot run %s could not be shown as turned off", path.stem)
    return elsewhere


def _cut_off(service, path):
    run, left = load(service, path.stem), path.stat().st_mtime
    if run["status"] not in {"planning", "running"}:
        return None
    current = next((number for number, item in enumerate(run["items"]) if item["status"] != "completed"), None)
    item = run["items"][current] if current is not None else {}
    unsure = item.get("effectUncertain") and item.get("route") != "agent"
    if unsure:  # its change may be made already: resume refuses that step, so nothing offers it
        item["status"] = "blocked"
        rest = (f", and it is not certain whether step {current + 1} had already made its change. It is not done again. Look at "
                "what is there, then start a new run for what is left.")
    else:
        if item.get("status") == "in_progress":
            item["status"] = "pending"
        rest = f". Turn it back on and it goes on with step {current + 1}." if item else ". Turn it back on and it goes on."
    run.pop("waiting", None)
    run.update(status="blocked" if unsure else "stopped", error=RESTART_STOP + rest, cutOff=not unsure)
    atomic_write_json(path, run)
    os.utime(path, (left, left))  # it stopped then, not now
    return run


def _execute(service, identity, registry, original_dispatch):
    run = load(service, identity)
    def dispatch(tool, arguments, action_id=""):
        if tool not in run["scopeTools"]:
            raise PermissionError("Nested action/check is outside the original caller scope")
        if stopped(service, run):
            raise RuntimeError("Stopped before the next manual action")
        if tool == "workspace.write" and "expectedSha256" in arguments:
            current = manuals.unwrap(original_dispatch("workspace.read", {"path": arguments["path"]}, action_id=""))
            if current.get("truncated") or current["sha256"] != arguments.get("expectedSha256"):
                raise PermissionError("Write source changed or was truncated; reconcile before overwriting")
        return original_dispatch(tool, arguments, action_id=action_id)
    try:
        rows = catalog(service, registry, set(run["scopeTools"]))
        run["cascadeScope"] = {"workspace": str(service.bus.root.resolve()), "tools": sorted(run["scopeTools"]), "manuals": [
            {key: row[key] for key in ("id", "chapter", "procedure", "sha256")} for row in rows]}
        if workplace(service, run) != service.bus.root.resolve():  # what worked in one project is not remembered for another
            run["cascadeScope"]["folder"] = run["folder"]
        if not run["items"]:
            from .neyvia_awareness import intent_checklist
            rules = intent_checklist({"text": run["text"]})["prompt"]
            prompt = (rules + "\nFor each kept ask select a catalog procedure and exact JSON inputs, plus an observational tool "
                      "and executable eq/contains/exists expectation proving doneWhen. Never invent procedure names. "
                      "Empty id denotes a frontier. doneWhen always states, in plain words, what is true once the ask is done (never a "
                      "frontier or catalog note). Tools never run in this model call. Preserve all asks; corrections go in dropped. "
                      "Output schema uses selection.inputsJson and verify.argsJson/expectedJson as JSON strings. "
                      "Tool result shapes: workspace.read -> {content:string,path:string,sha256:string}; "
                      "workspace.search -> {matches:[{path,line,snippet}],count:int,complete:bool,truncated:bool}. "
                      "Use path 'matches.0.path' eq the requested file, or 'matches.0.snippet' contains the query; "
                      "never test whether a string is contained in an array of objects. runtime.environment -> {workspaceRoot,executables,python}.\n" +
                      canonical({"catalog": rows, "scopeTools": run["scopeTools"]}))
            chat_run = bool(run.get("sessionId"))
            agent_reasons = {}
            run.pop("plannerNote", None)
            def grounded_plan(answer):
                for number, item in enumerate(answer["items"]):
                    selected = decode_selection(item["selection"])
                    if selected["id"]:
                        try:
                            checked_selection(service, selected, registry, run)
                        except (PermissionError, ValueError, KeyError) as exc:
                            # A chat run keeps the step and gives it to the chat's agent instead of rejecting the plan.
                            if not chat_run:
                                raise
                            agent_reasons[number] = "Its manual pick didn't check out: " + str(exc)
                return True
            try:
                answer = selection_model(service, run, "intent checklist and manual selection", prompt, PLAN,
                                         rows, validate=grounded_plan)
            except Exception as exc:  # noqa: BLE001 - a chat run never dies on a planner hiccup
                if not chat_run or stopped(service, run) or "budget" in str(exc):
                    raise
                # The planner model was busy or wrong: the chat's agent works the whole ask as one step.
                run["plannerFallback"] = (type(exc).__name__ + ": " + str(exc))[:500]
                from .chat_sharing import last_look
                run["plannerNote"] = "Autopilot could not plan steps with checks. " + (last_look(service.bus.root, "openai") or "Its planner did not answer.")
                answer = {"dropped": [], "needsPerson": [], "items": [{"ask": run["text"][:4000], "doneWhen":
                    "The requested outcome is observed: " + run["text"][:4000], "selection": None}]}
                agent_reasons[0] = "Autopilot's planner was unavailable, so the chat's agent works the whole ask."
            run["dropped"], run["needsPerson"] = answer["dropped"], answer["needsPerson"]
            def planned(number, item):
                row = {**item, "status": "pending", "modelReasons": []}
                row["selection"] = decode_selection(item["selection"]) if item.get("selection") else {
                    "id": "", "chapter": "", "procedure": "", "inputs": {}, "verify": None}
                if chat_run and (number in agent_reasons or not row["selection"]["id"]):
                    row.update(route="agent", agentReason=agent_reasons.get(number, "No manual procedure covers this step"))
                else:
                    row["route"] = "manual"
                row["acceptance"] = {"ask": row["ask"], "doneWhen": row["doneWhen"], "verify": deepcopy(row["selection"].get("verify"))}
                return row
            run["items"] = [planned(number, item) for number, item in enumerate(answer["items"])]
            run["status"] = "running"
            save(service, run)
        for number, item in enumerate(run["items"]):
            if item["status"] == "completed":
                continue
            if stopped(service, run):
                break
            # A chat's run hands any step its manuals can't do to the chat's own agent (agent route above).
            by_agent = bool(run.get("sessionId"))
            if item.get("route") == "agent":
                agent_item(service, run, item, number, registry=registry, dispatcher=dispatch)
                continue
            item["status"] = "in_progress"
            save(service, run)
            if item.get("effectUncertain"):
                raise RuntimeError("Interrupted item needs reconciliation; no effect replay")
            try:
                checked_selection(service, item["selection"], registry, run)
            except PermissionError as exc:
                if by_agent:
                    agent_item(service, run, item, number, registry=registry, dispatcher=dispatch, reason="Outside Autopilot's own manual scope: " + str(exc))
                    continue
                run.update(status="waiting_approval", waiting={"item": number, "reason": str(exc)})
                item["status"] = "blocked"
                break
            except (ValueError, KeyError) as exc:
                if by_agent:
                    agent_item(service, run, item, number, registry=registry, dispatcher=dispatch, reason="No manual procedure covers this step")
                    continue
                explore(service, run, item, rows, registry, dispatch, str(exc))
            selected = item["selection"]
            if not item.get("receipt"):
                scripts = compiled_index(service, {"id": selected["id"]})["scripts"]
                script = next((s for s in scripts if not s["stale"] and s["chapter"] == selected["chapter"] and
                               s["procedure"] == selected["procedure"] and s["inputSha256"] == digest(selected["inputs"])), None)
                if not script:
                    replay_completed(service, run, item, registry, dispatch, rows)
                    selected = item["selection"]
            if not item.get("receipt"):
                item["route"] = "script" if script else "manual"
                if script:
                    item["scriptId"] = script["scriptId"]
                # Saved before dispatch: a crash cannot create a fresh child and repeat writes.
                item["effectUncertain"] = True
                save(service, run)
                args = {"scriptId": script["scriptId"], "inputs": selected["inputs"]} if script else {
                    key: selected[key] for key in ("id", "chapter", "procedure", "inputs")}
                args["scopeTools"] = run["scopeTools"]
                receipt = manuals.call(service, "manual.script.run" if script else "manual.run", args,
                                       dispatcher=dispatch, registry=registry)
                item.update(receipt=receipt, effectUncertain=False)
                save(service, run)
            receipt = item["receipt"]
            while receipt["status"] == "judge":
                if stopped(service, run):
                    break
                judge = receipt["judge"]
                # LAYA decides first where it can; the model is the recorded fallback only when LAYA abstains.
                verdict = laya_judgement(service, run, item, judge, receipt)
                item.setdefault("judgements", []).append(verdict)
                save(service, run)
                if verdict["decision"]:
                    answer = {"option": verdict["decision"], "confident": True, "reason": verdict["reason"]}
                    run["layaJudgements"] = int(run.get("layaJudgements", 0)) + 1
                else:
                    prompt = ("Choose exactly one offered option from this grounded manual judgement. Compare observed results "
                              "with the ask and doneWhen; confident=false on disagreement/incomplete evidence. No tools or approvals. "
                              "The caller already authorized reversible operations within scopeTools. An explicit request to replace "
                              "a file supplies authority; review its full saved before-content and requested replacement. Different "
                              "before/new text is intended, not a disagreement. CAS uses the observed hash to protect concurrent edits. "
                              "Decide only this item; other pending files are inspected and handled separately.\n" +
                              canonical({"intent": run["text"], "ask": item["ask"], "doneWhen": item["doneWhen"],
                                         "judge": judge, "inputs": selected["inputs"], "observed": receipt["results"]}))
                    grounded_judge = lambda answer: answer["confident"] and answer["option"] in judge["options"]
                    answer = model(service, run, "judgement: " + judge["id"], prompt, DECISION, validate=grounded_judge)
                    if not answer["confident"] or answer["option"] not in judge["options"]:
                        answer = model(service, run, "disagreement: " + judge["id"], prompt + "\nSmall-model judgement: " + canonical(answer), DECISION, large=True, validate=grounded_judge)
                    if not answer["confident"] or answer["option"] not in judge["options"]:
                        raise RuntimeError("Models disagree or cannot decide the grounded judgement")
                    item["modelReasons"].append(answer["reason"])
                    item["judgements"].append({"judge": judge["id"], "by": "model", "fallbackFrom": "laya", "decision": answer["option"],
                                               "reason": answer["reason"][:500], "at": _now()})
                if stopped(service, run):
                    break
                item["effectUncertain"] = True
                save(service, run)
                args = {"scriptId": item["scriptId"]} if item["route"] == "script" else {
                    key: selected[key] for key in ("id", "chapter", "procedure")}
                args.update(runId=receipt["runId"], decisions={judge["id"]: answer["option"]}, scopeTools=run["scopeTools"])
                receipt = manuals.call(service, "manual.script.run" if item["route"] == "script" else "manual.run", args,
                                       dispatcher=dispatch, registry=registry)
                item.update(receipt=receipt, effectUncertain=False)
                save(service, run)
            if run["status"] == "stopped":
                item["status"] = "pending"
                break
            if receipt["status"] != "completed":
                # Explore once, preserve failed receipts, never retry partial effects.
                item["failedReceipt"] = receipt
                if by_agent:
                    # The agent sees the chat and the failed receipt's reason, and works from the real state.
                    agent_item(service, run, item, number, registry=registry, dispatcher=dispatch, reason="The manual procedure did not complete: " + str(receipt.get("error") or receipt["status"]))
                    continue
                explore(service, run, item, rows, registry, dispatch, receipt)
                raise RuntimeError("Manual failed; explored quarantine saved, effect reconciliation required")
            verification = selected["verify"]
            observed = manuals.unwrap(dispatch(verification["tool"], verification["args"], action_id=""))
            passed = manuals.expect(observed, verification["expect"], {}, {}, workplace(service, run))
            item["verification"] = {"passed": passed, "observed": observed, **verification}
            if not passed:
                item["failedVerification"] = item["verification"]
                if by_agent:
                    agent_item(service, run, item, number, registry=registry, dispatcher=dispatch, reason="The manual ran but its final check did not pass")
                    continue
                explore(service, run, item, rows, registry, dispatch, {"kind": "acceptance-shape-frontier", "verification": item["verification"]})
                repaired = item["selection"]
                if any(repaired[key] != selected[key] for key in ("id", "chapter", "procedure", "inputs")):
                    raise RuntimeError("Frontier repair requires another procedure; completed effects require reconciliation")
                verification = repaired["verify"]
                observed = manuals.unwrap(dispatch(verification["tool"], verification["args"], action_id=""))
                passed = manuals.expect(observed, verification["expect"], {}, {}, workplace(service, run))
                item["verification"] = {"passed": passed, "observed": observed, **verification}
                if not passed:
                    raise RuntimeError("Acceptance verifier failed after explored repair; checklist item stays incomplete")
            item["status"] = "completed"
            item["zeroTokenSteps"] = sum(1 for s in receipt.get("checks", []))
            learn_completed(service, run, item)
            save(service, run)
        if all(item["status"] == "completed" for item in run["items"]):
            if run.get("needsPerson"):
                run.update(status="waiting_approval", waiting={"reason": "Unresolved authority or scope", "asks": run["needsPerson"]})
            else:
                verify_app_goal(service, run, dispatch)
                run["status"] = "completed"
                learn_journey(service, run)
    except Exception as exc:
        # A stop that ended a model call mid-flight is a stop, not a failure: the item waits, unless an effect is uncertain.
        halted = bool(run.get("stopRequested") or stop_requested(service, run["runId"]))
        run.update(status="stopped" if halted else "needs_review" if run.get("status") == "needs_review" else "blocked", error=str(exc)[:2000])
        for item in run["items"]:
            if item["status"] == "in_progress":
                item["status"] = "pending" if halted and not item.get("effectUncertain") else "blocked"
        if getattr(exc, "receipt_path", None):
            run["failedModelReceipt"] = str(exc.receipt_path)
    finally:
        save(service, run)
        with _LOCK:
            _ACTIVE.discard((str(service.bus.root), identity))
    return {"ok": run["status"] == "completed", "run": run}

def launch(service, run, registry, dispatch, background):
    key = (str(service.bus.root), run["runId"])
    with _LOCK:
        if key in _ACTIVE:
            return {"ok": True, "run": load(service, run["runId"]), "reattached": True}
        _ACTIVE.add(key)
    from .chat_sharing import chat_of, for_this_chat
    work = for_this_chat(service.bus.root, execute, run.get("askedFor") or chat_of(service.bus.root, run.get("sessionId")))
    if background:
        worker = threading.Thread(target=work, args=(service, run["runId"], registry, dispatch), daemon=True,
                                  name="autopilot-" + run["runId"][:8])
        with _LOCK:
            _WORKERS[key] = worker
        worker.start()
        return {"ok": True, "run": run, "active": True}
    return work(service, run["runId"], registry, dispatch)

def workplace(service, run):
    """Where this run's relative paths are read; a run from before folders were kept was in Neyvia's data folder."""
    return Path(run.get("folder") or service.bus.root.resolve())


def run_folder(service, name, args, *, person=False):
    """The folder a run works in: the one it was started with, else that of the chat it is started from."""
    from .caller_paths import chat_folder, standing_folder, work_folder
    if name.endswith(".resume") or not args.get("requestId"):
        try:
            run = load(service, args["runId"])
        except (KeyError, FileNotFoundError, ValueError):
            return service.bus.root  # there is no such run, and call() says so
        # A run from before folders were kept has none: it goes on in its chat's project, not where it was.
        folder = standing_folder(run["folder"]) if run.get("folder") else work_folder(service, run.get("sessionId"), person=True)
        mine = None if person else chat_folder(service.bus.root)
        if mine is not None and mine != folder:
            raise PermissionError("This run works in the folder of another chat. Resume it from that chat.")
        return folder
    started = state_path(service, hashlib.sha256(str(args["requestId"]).encode()).hexdigest()[:32])
    if started.exists() and (kept := json.loads(started.read_text(encoding="utf-8")).get("folder")):
        return Path(kept)  # the same request again
    return work_folder(service, args.get("sessionId"), person=person)


def may_write(service, run, access=None):
    """A chat that may only read gets no writer by way of Autopilot. ``access``: what the person chose for the chat now."""
    if "workspace.write" not in run["scopeTools"] or not run.get("sessionId"):
        return
    from .neyvia_workflows import HARNESS_ACCESS, chat_access
    if (HARNESS_ACCESS.get(str(access)) if access else chat_access(service, run["sessionId"])) == "read-only":
        raise PermissionError("This chat is Read only, so Autopilot may not change files here. Choose Look only, or give the chat "
                              "Workspace access, send it one message and start again.")


def call(service, name, args, *, registry=None, dispatcher=None, access=None, folder=None):
    # Only start and resume execute anything: reads and stop never pay for building the tool registry.
    if name in {"autopilot.start", "autopilot.resume"}:
        if registry is None:
            registry = manuals.folder_registry(service.bus.root, run_folder(service, name, args))
        registry, dispatch = manuals.context(service, dispatcher, registry)
        # Where its tools work; ``folder`` names the project itself when they work in a chat's own copy of it.
        folder = str(Path(folder or getattr(registry, "root", None) or service.bus.root).resolve())
    if name == "autopilot.list":
        from .state_recovery import each_record
        runs, unreadable = each_record(sorted(storage(service).glob("*.json")), service.bus.root,
                                       "One saved Autopilot run is damaged, so it is missing from the list. The others are there.")
        return {"ok": True, "runs": [worker_usage(service, completion_truth(run)) for run in runs], **({"unreadable": unreadable} if unreadable else {})}
    if name == "autopilot.start":
        schema = {"type": "object", "properties": START, "required": ["requestId", "text", "scopeTools"], "additionalProperties": False}
        Draft202012Validator(schema).validate(args)
        for required in ("requestId", "text", "scopeTools"):
            if required not in args:
                raise ValueError(required + " is required")
        allowed = SAFE_READS | {"workspace.write"} | ({"neyvia.app_sdk.verify"} if args.get("appGoal") else set())
        if any(tool not in allowed for tool in args["scopeTools"]):
            raise PermissionError("Scope contains unsupported automatic actions; select local observations/CAS writes only")
        if args.get("appGoal") and "neyvia.app_sdk.verify" not in args["scopeTools"]:
            raise PermissionError("appGoal requires neyvia.app_sdk.verify in scopeTools")
        identity = hashlib.sha256(args["requestId"].encode()).hexdigest()[:32]
        fingerprint = digest({key: args.get(key) for key in ("text", "sessionId", "scopeTools", "maxModelCalls", "maxSeconds", "efficiency", "appGoal", "turnOptions")})
        chat = bool(args.get("sessionId"))
        turn_options = {key: value for key, value in (args.get("turnOptions") or {}).items()
                        if key in {"model", "effort", "permission_mode", "transport"} and isinstance(value, str) and value}
        with _LOCK, manuals.execution_lock(storage(service)):
            path = state_path(service, identity)
            if path.exists():
                run = load(service, identity)
                if run["fingerprint"] != fingerprint:
                    raise ValueError("requestId is already bound to different intent or scope")
                return completed_response(service, run, dispatch) if run["status"] == "completed" else {"ok": True, "run": run, "replayed": True}
            from .chat_sharing import chat_of
            run = {"schema": "neyvia.autopilot.v1", "runId": identity, "requestId": args["requestId"],
                   "askedFor": chat_of(service.bus.root, args.get("sessionId")),
                   "fingerprint": fingerprint, "text": args["text"], "sessionId": args.get("sessionId", ""),
                   "scopeTools": args["scopeTools"], "folder": folder, "efficiency": args.get("efficiency", True),
                   "appGoal": args.get("appGoal"),
                   "status": "planning", "items": [], "models": [], "cascade": [], "tokens": {},
                   "startedAt": time.time(), "worker": this_worker(), "maxSeconds": args.get("maxSeconds", CHAT_MAX_SECONDS if chat else 600),
                   "maxModelCalls": args.get("maxModelCalls", CHAT_MAX_MODEL_CALLS if chat else 12),
                   **({"turnOptions": turn_options} if turn_options else {})}
            may_write(service, run, access)
            save(service, run)
        return launch(service, run, registry, dispatch, args.get("background", False))
    if not args.get("runId"):
        raise ValueError("Pass runId: run.runId from autopilot.start's reply, or a runId from autopilot.list (lists this workspace's runs).")
    try:
        run = load(service, args["runId"])
    except FileNotFoundError:
        raise ValueError(f"No autopilot run {args['runId']} in this workspace; autopilot.list lists the runs there are.") from None
    if name == "autopilot.get":
        # active: a worker thread for this run is really alive now (a saved "running" status alone can outlive a crash).
        return {"ok": True, "run": worker_usage(service, run), "active": worker_alive(service, run["runId"])}
    if name == "autopilot.stop":
        with _LOCK:
            save(service, run, control="stop")
        # The stop ends a model call in flight; wait (bounded) for the worker to return so the reply says whether it did.
        active = wait_quiet(service, run["runId"])
        return {"ok": True, "run": load(service, run["runId"]) if not active else run, "active": active}
    if name == "autopilot.dismiss":
        return dismiss(service, run)
    if name == "autopilot.resume":
        if (str(service.bus.root), run["runId"]) in _ACTIVE:
            return {"ok": False, "run": run, "error": "Worker is still stopping/running; resume after it returns"}
        if "scopeTools" in args and set(args["scopeTools"]) != set(run["scopeTools"]):
            raise PermissionError("Resume must retain original caller tool scope")
        if run["status"] == "completed":
            return completed_response(service, run, dispatch)
        if run.get("dismissed"):
            return {"ok": False, "run": run, "error": "This run was removed from its chat; start a new one instead"}
        stuck = [item for item in run["items"] if item["status"] == "blocked"]
        # A chat run blocked while planning has no steps yet: Try again simply plans it again.
        by_agent = run["status"] == "blocked" and run.get("sessionId") and (not run["items"] or stuck and all(
            item.get("route") == "agent" or not item.get("effectUncertain") for item in stuck))
        if run["status"] in {"waiting_approval", "blocked"} and not by_agent:
            return {"ok": False, "run": run, "error": "Reconcile blocked effects/authority before resuming"}
        may_write(service, run, access)
        lockroot = storage(service) / run["runId"]
        lockroot.mkdir(exist_ok=True)
        with manuals.execution_lock(lockroot):
            run = load(service, args["runId"])
            if run.get("sessionId"):
                run["startedAt"] = time.time()  # a chat run's time budget counts from when it is turned back on
            elif run.get("cutOff"):  # the time Neyvia was off is not time this run worked
                run["startedAt"] = time.time() - (run.get("elapsedMs") or 0) / 1000
            run.pop("cutOff", None)
            run["worker"] = this_worker()
            if by_agent:
                # Turning a stuck chat run back on gives each stuck step a fresh set of agent tries; earlier tries are kept.
                for item in run["items"]:
                    if item["status"] == "blocked":
                        item["earlierTurns"] = list(item.get("earlierTurns") or []) + list(item.get("agentTurns") or [])
                        item.update(agentTurns=[], status="pending", route="agent", effectUncertain=False)
                run["status"] = "stopped"
            if run.get("status") == "stopped":
                run.pop("error", None)  # the stop's own note; a resumed run reports only its new outcome
            run["folder"] = folder
            run.update(stopRequested=False, _clearStop=True, status="running" if run["items"] else "planning")
            save(service, run)
        return launch(service, run, registry, dispatch, args.get("background", False))
    raise ValueError("Unknown autopilot operation")

def request(backend, operation, args, *, owner=False):
    """``owner``: the person's own click. Only that may name the access chosen for the chat, and any chat of theirs."""
    from .neyvia_workspace_tools import workspace_for
    from .neyvia_agent import NeyviaToolGateway
    service = workspace_for(backend.root, backend)
    if operation in {"get", "list", "stop", "dismiss"}:
        return call(service, "autopilot." + operation, args)
    from .native_access import mutation_tools_for_mode
    args = dict(args)
    chosen = args.pop("access", None)
    access = chosen if owner else None  # what the person chose in the composer, as with a routine
    allowed_mutations = set(mutation_tools_for_mode("workspace"))
    goal_run = load(service, args["runId"]) if operation == "resume" and args.get("runId") else args
    if goal_run.get("appGoal") and "neyvia.app_sdk.verify" in goal_run.get("scopeTools", []):
        allowed_mutations.add("neyvia.app_sdk.verify")
    gateway = NeyviaToolGateway(backend.root, allow_mutations=True, permission_mode="workspace",
                               allowed_mutation_tools=allowed_mutations)
    gateway = gateway.working_in(run_folder(service, "autopilot." + operation, args, person=owner))
    return call(service, "autopilot." + operation, args, registry=gateway.native, dispatcher=gateway.call_native, access=access)

def forward_command(root, name, payload):
    import http.cookiejar
    import os
    import urllib.request
    try:
        port = int(os.environ.get("NEYVIA_AUTOPILOT_SERVICE_PORT") or os.environ.get("NEYVIA_CONNECTED_SERVICE_PORT") or os.environ.get("NEYVIA_WEB_PORT") or 0)
    except ValueError:
        port = 0
    if not (48191 <= port <= 48199 or 48541 <= port <= 48549):
        return {"ok": False, "error": "Autopilot requires an explicit isolated T17 or App SDK service port"}
    operation = name.removeprefix("autopilot_").removesuffix("_command")
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def post(path, value):
        req = urllib.request.Request(base + path, data=json.dumps(value).encode(), headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            return json.load(response)
    try:
        post("/api/auth/local-session", {})
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        answer = post("/api/ui/autopilot", {**inner, "operation": operation, "background": True, "_expectedStateRoot": str(root)})
        return answer.get("data", answer)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": "Autopilot service unavailable: " + str(exc)[:200]}
    finally:
        try:
            post("/api/auth/logout", {})
        except (OSError, ValueError):
            pass
