"""LAYA desktop adapter over the existing isolated, owner-granted CUA service.

Episodes contain semantic selectors and independent native postconditions. They
never carry HWNDs, snapshot tokens, executable code or a grant to the desktop.
"""
from __future__ import annotations

from contextvars import ContextVar
import hashlib
import json
import re
import time

DECIDER = ContextVar("cua_task_decider", default="agent")
INTERNAL = ContextVar("cua_task_internal", default=False)
SELECTOR_KEYS = {"role", "label", "automationId", "className"}
VERBS = {"click", "type_text", "set_value", "press_key", "hotkey", "scroll"}
EXPECTATION_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["element"],
    "properties": {"element": {"type": "object", "additionalProperties": False,
        "required": ["selector"], "minProperties": 2, "maxProperties": 2,
        "properties": {"selector": {"type": "object", "minProperties": 1, "additionalProperties": False,
            "properties": {k: {"type": "string"} for k in sorted(SELECTOR_KEYS | {"label_contains"})}},
            "value_equals": {"type": "string"}, "label_equals": {"type": "string"},
            "enabled_equals": {"type": "boolean"}, "exists": {"type": "boolean"},
            "selected_equals": {"type": "boolean"}, "toggle_equals": {"type": "integer", "minimum": 0, "maximum": 2},
            "expand_equals": {"type": "integer", "minimum": 0, "maximum": 3}}}}}
WALL = re.compile(r"\b(delete|remove|erase|send|submit|pay|buy|purchase|publish|overwrite|replace|discard|sign[ -]?in|log[ -]?in|password|save|supprimer|envoyer|payer|acheter|enregistrer|connexion)\b", re.I)
PROPERTIES = {
    "sessionId": {"type": "string"}, "window_id": {"type": "integer"},
    "goal": {"type": "string", "minLength": 1, "maxLength": 12000},
    "inputs": {"type": "object"}, "expect": {"type": "array", "minItems": 1, "maxItems": 8},
    "allowModel": {"type": "boolean"}, "learnOnly": {"type": "boolean"},
    "maxSteps": {"type": "integer", "minimum": 1, "maximum": 24},
    "model": {"type": "string", "enum": ["gpt-6-luna", "gpt-6.1-sol", "claude-haiku-5-5"]},
}
ACTION_SCHEMA = {"type": "object", "additionalProperties": False,
    "properties": {"verb": {"enum": sorted(VERBS)},
        "target": {"type": "object", "minProperties": 1, "additionalProperties": False,
                   "properties": {k: {"type": "string"} for k in sorted(SELECTOR_KEYS)}},
        "args": {"type": "object"}, "expect": {"type": "array", "minItems": 1, "maxItems": 8, "items": EXPECTATION_SCHEMA}},
    "required": ["verb", "target", "args", "expect"]}
_STRING = {"type": "string", "maxLength": 16000}
_ARGUMENTS = {"click": ({}, []), "type_text": ({"text": _STRING}, ["text"]),
    "set_value": ({"value": _STRING}, ["value"]), "press_key": ({"key": _STRING}, ["key"]),
    "hotkey": ({"keys": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "minLength": 1}}}, ["keys"]),
    "scroll": ({"direction": {"enum": ["up", "down", "left", "right"]},
                "amount": {"type": "integer", "minimum": 1, "maximum": 10}}, ["direction"])}
ACTION_SCHEMA["anyOf"] = [{"properties": {"verb": {"const": verb}, "args": {
    "type": "object", "properties": properties, "required": required, "additionalProperties": False}}}
    for verb, (properties, required) in _ARGUMENTS.items()]


def fingerprint(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _bound(value, inputs):
    if isinstance(value, dict):
        return {k: _bound(v, inputs) for k, v in value.items()}
    if isinstance(value, list):
        return [_bound(v, inputs) for v in value]
    # Native values are data; bind exact nonempty strings only. Labels and
    # geometry are deliberately excluded from this normalisation.
    matches = [k for k, v in inputs.items() if isinstance(v, str) and v and value == v]
    return {"$input": matches[0]} if len(matches) == 1 else value


def scene(window, observation, inputs=None):
    """Stable semantic state; a renamed/moved control changes the fingerprint, and so does another title: often only that
    tells one record or document from the next."""
    controls = []
    origin = window.get("bounds", {})
    for element in observation.get("elements", []):
        row = {k: element[k] for k in ("role", "label", "automationId", "className", "enabled",
               "offscreen", "protected", "readOnly", "actions", "selected", "toggleState", "expandState") if k in element}
        if not element.get("protected") and "value" in element:
            row["value"] = _bound(element["value"], inputs or {})
            if element.get("role") in {"Edit", "Document"} and element.get("label") == element["value"]:
                row["label"] = "<editable-value>"
        frame = element.get("frame", {})
        if all(k in frame for k in ("x", "y", "width", "height")):
            row["frame"] = {"x": round(frame["x"] - origin.get("x", 0)),
                            "y": round(frame["y"] - origin.get("y", 0)),
                            "width": round(frame["width"]), "height": round(frame["height"])}
        if element.get("visualId"):
            row["visual"] = True
        controls.append(row)
    fallback = observation.get("fallback", {})
    return {"app": window.get("processName"), "executable": window.get("exe"),
        "className": window.get("className"), "title": window.get("title"), "controls": controls,
        "source": observation.get("source"), "complete": observation.get("elements_complete", False),
        "perception": {k: fallback[k] for k in ("status", "stable", "frameSha256") if k in fallback}}


def selector(element):
    fields = {k: str(element.get(k, "")) for k in SELECTOR_KEYS if element.get(k)}
    if element.get("role") in {"Edit", "Document"} and element.get("label") == element.get("value"):
        fields.pop("label", None)
    return fields


def unique_selector(element, observation):
    """Use IDs or unique role/class first; labels stay exact when required."""
    fields = {k: str(element[k]) for k in ("role", "className", "automationId") if element.get(k)}
    matches = [e for e in observation.get("elements", []) if all(e.get(k) == v for k, v in fields.items())]
    return fields if fields and len(matches) == 1 else selector(element)


def irreversible(action, element=None):
    keys = str(action.get("args", {}).get("keys", "")) + str(action.get("args", {}).get("key", ""))
    names = set(re.findall(r"[a-z0-9]+", keys.casefold()))
    guarded_keys = (bool(names & {"delete", "del", "enter", "return", "win", "windows", "meta"})
        or bool(names & {"ctrl", "control", "ctl"}) and bool(names & {"s", "w", "x", "c", "v"})
        or "alt" in names and "f4" in names)
    return bool(action.get("ownerWall") or action.get("irreversible") or
        (element or {}).get("protected") or WALL.search(str(action.get("target", {})) + " " + str((element or {}).get("label", ""))) or
        guarded_keys or (element or {}).get("visualId"))


def may_repeat(action, element):
    """May LAYA take this step without the agent? Never when its words send, pay or delete in one of the six languages
    the browser knows, nor when LAYA's own rule refuses it, which can need what was seen of the control."""
    from inspect import signature
    from .browser_owner_steps import DELETE, STEP
    from .laya_drive import autonomous
    words = " ".join(str(value) for value in (*action["target"].values(), (element or {}).get("label", "")))
    if irreversible(action, element) or STEP.search(words) or DELETE.search(words):
        return False
    return autonomous(action, element or {}) if len(signature(autonomous).parameters) > 1 else autonomous(action)


def validate(action, adaptation):
    if not isinstance(action, dict) or set(action) - {"verb", "target", "args", "expect", "irreversible", "ownerWall"}:
        raise ValueError("invalid_desktop_action")
    if action.get("verb") not in VERBS or not isinstance(action.get("args"), dict):
        raise ValueError("invalid_desktop_verb_or_arguments")
    target = action.get("target")
    if not isinstance(target, dict) or not target or set(target) - SELECTOR_KEYS or any(not isinstance(v, str) for v in target.values()):
        raise ValueError("require_semantic_target")
    permitted = {"click": set(), "type_text": {"text"}, "set_value": {"value"},
                 "press_key": {"key"}, "hotkey": {"keys"}, "scroll": {"direction", "amount"}}
    if set(action["args"]) - permitted[action["verb"]]:
        raise ValueError("untrusted_action_argument")
    for key, value in action["args"].items():
        if key == "amount":
            if type(value) is not int or not 1 <= value <= 10:
                raise ValueError("invalid_scroll_amount")
        elif key == "keys":
            if not isinstance(value, list) or not value or len(value) > 4 or any(not isinstance(k, str) or not k for k in value):
                raise ValueError("invalid_hotkey")
        elif not isinstance(value, str) or len(value) > 16000:
            raise ValueError("invalid_action_value")
    required = {"type_text": "text", "set_value": "value", "press_key": "key", "hotkey": "keys", "scroll": "direction"}
    if action["verb"] in required and required[action["verb"]] not in action["args"]:
        raise ValueError("missing_action_argument")
    adaptation.validate_expectations(action.get("expect"))


class DesktopTask:
    def __init__(self, service, session, window, goal, inputs=None, expect=None):
        from .laya_drive import Driver
        from .neyvia_cua import canonical_client
        self.service, self.session, self.window = service, session, window
        self.inputs, self.expect = dict(inputs or {}), expect
        # The session's owner chat: its Excel/desktop steps are that chat's own work, wherever cua.state shows them.
        owner = canonical_client(dict(session.get("owner") or {}))
        self.driver = Driver(service.root, "computer", goal, inputs=self.inputs,
                             scope=str(window.get("exe") or window["processName"]), chat=owner.get("chatId") or "")
        self.last_state, self.last_data, self.pending = None, None, None
        self.last_verifier, self.previous_value = None, None

    def current(self):
        self.service.check_input(self.session)
        if self.session["status"] != "active" or self.session["control"] != "agent":
            raise ValueError("paused_by_user")
        self.window = self.service.target(self.session, {"window_id": int(self.window["windowId"]), "pid": self.window["pid"]})
        return self.window

    def observe(self):
        with self.service.action_lock:
            window = self.current()
            value = self.service.snapshot(self.session, window, image=False, max_elements=2000)
            if value.get("isError"):
                raise ValueError("desktop_observation_unavailable")
            self.last_data = value["structuredContent"]
            self.last_state = scene(window, self.last_data, self.inputs)
            return self.last_state

    def verify(self, expectations):
        token = INTERNAL.set(True)
        try:
            self.last_verifier = self.service.driver({"tool": "verify_state", "sessionId": self.session["id"],
                "client": self.session["owner"], "arguments": {"window_id": int(self.window["windowId"]),
                "expect": expectations, "timeout_ms": 1500}})
            value = self.last_verifier.get("structuredContent", {})
            return not self.last_verifier.get("isError") and value.get("status") == "satisfied" and value.get("stable") is True
        finally:
            INTERNAL.reset(token)

    def allowed(self, action, alone=False):
        validate(action, self.service.adaptation)
        self.current()
        if not alone:
            return not irreversible(action)
        found = [e for e in (self.last_data or {}).get("elements", []) if all(e.get(k) == v for k, v in action["target"].items())]
        return may_repeat(action, found[0] if len(found) == 1 else None)

    def transformer(self):
        """Ask the existing LAYA hook over grounded safe action candidates.

        The uncalibrated desktop region may abstain. No new head, heuristic
        decision, or provider substitution is introduced by this adapter.
        """
        from .laya_service import triage
        candidates = {}
        for rule in self.expect or []:
            item = rule.get("element", {})
            target = item.get("selector", {})
            if not target or set(target) - SELECTOR_KEYS:
                continue
            matches = [e for e in (self.last_data or {}).get("elements", [])
                if e.get("enabled") and not e.get("protected") and all(e.get(k) == v for k, v in target.items())]
            if len(matches) != 1:
                continue
            element = matches[0]
            action = None
            if "value_equals" in item and "set_value" in element.get("actions", []) and element.get("value") != item["value_equals"]:
                action = {"verb": "set_value", "target": target, "args": {"value": item["value_equals"]}, "expect": [rule]}
            elif "toggle_equals" in item and "toggleState" in element and element["toggleState"] != item["toggle_equals"]:
                action = {"verb": "click", "target": target, "args": {}, "expect": [rule]}
            elif item.get("selected_equals") is True and element.get("selected") is False:
                action = {"verb": "click", "target": target, "args": {}, "expect": [rule]}
            if action and may_repeat(action, element):
                candidates["action-" + str(len(candidates) + 1)] = action
        if not candidates:
            return {"route": "escalate", "reason": "no-grounded-transformer-candidate"}
        verdict = triage(self.service.root, "computer-next-action", "Choose one next safe action towards the goal, or abstain.",
            list(candidates) + ["abstain"], context={"goal": self.driver.goal, "state": self.last_state, "actions": candidates},
            path="cua.task.run", timeout_s=4, estimate_savings=False)
        return {**verdict, "action": candidates.get(verdict.get("decision")), "source": "laya-transformer",
                "route": "laya" if verdict.get("route") == "laya" and verdict.get("decision") in candidates else "escalate"}

    def dispatch(self, action, who="laya"):
        validate(action, self.service.adaptation)
        with self.service.action_lock:
            expected = fingerprint(self.last_state)
            self.observe()
            if fingerprint(self.last_state) != expected:
                raise ValueError("desktop_state_changed_before_action")
            element = self.service.adaptation.resolve(self.session, self.window, action["target"], 1000)
            # Resolve takes another observation. Bind the action to that scene,
            # as well as the driver token, before allowing any effect.
            data = self.service.snapshots[(self.session["id"], str(self.window["windowId"]))]["data"]
            if fingerprint(scene(self.window, data, self.inputs)) != expected:
                raise ValueError("desktop_state_changed_during_resolve")
            if not element.get("visualId") and action["verb"] not in element.get("actions", []) and action["verb"] not in {"press_key", "hotkey"}:
                raise ValueError("desktop_action_unsupported")
            if who == "laya" and not may_repeat(action, element):
                raise ValueError("owner_wall")
            self.previous_value = element.get("value") if action["verb"] in {"type_text", "set_value"} else None
            internal, decided = INTERNAL.set(True), DECIDER.set(who)
            try:
                return self.service.driver({"tool": action["verb"], "sessionId": self.session["id"],
                    "client": self.session["owner"], "arguments": {**action["args"],
                    "window_id": int(self.window["windowId"]), "element_token": element["element_token"]}})
            finally:
                DECIDER.reset(decided)
                INTERNAL.reset(internal)

    def postcheck(self, action, effect):
        preservation = effect.get("_meta", {}).get("neyvia/preservation", {})
        meta, output = effect.get("_meta", {}), effect.get("structuredContent", {})
        delivered = output.get("effect") == "confirmed" or output.get("delivery", {}).get("delivered_count", 0) > 0
        passed = (not effect.get("isError") and not meta.get("neyvia/outcomeUnknown")
            and not meta.get("neyvia/nativeRoute", {}).get("noRetry") and output.get("effect") != "refused" and delivered
            and preservation.get("foregroundPreserved") is True and preservation.get("cursorPreserved") is True
            and self.verify(action["expect"]))
        self.service.postchecked(self.session, effect, passed)
        return passed

    def rollback(self, action, effect):
        # Unknown delivery is never replayed or rolled back speculatively.
        if self.previous_value is None or effect.get("isError") or effect.get("structuredContent", {}).get("effect") != "confirmed":
            return
        previous = self.previous_value
        self.observe()
        restore = {"verb": "set_value", "target": action["target"], "args": {"value": previous},
                   "expect": [{"element": {"selector": action["target"], "value_equals": previous}}]}
        if self.allowed(restore):
            restored = self.dispatch(restore, who="driver")
            self.service.record(self.session, "driver", "task_rollback", outcome={"verified": self.postcheck(restore, restored)})

    def watch_before(self, tool, arguments, element):
        if INTERNAL.get() or tool not in VERBS or not element:
            return
        cached = self.service.snapshots.get((self.session["id"], str(self.window["windowId"])))
        if not cached:
            return
        if self.pending:
            self.finish_watch(False, None)
        state = scene(self.window, cached["data"], self.inputs)
        action = {"verb": tool, "target": selector(element), "args": {k: v for k, v in arguments.items()
            if k in {"text", "value", "key", "keys", "direction", "amount"}}, "expect": arguments.get("expect")}
        if irreversible(action, element):
            action["ownerWall"] = True
        if not action["expect"] and tool in {"set_value", "type_text"}:
            expected = arguments.get("value", "") if tool == "set_value" else str(element.get("value", "")) + arguments.get("text", "")
            action["expect"] = [{"element": {"selector": action["target"], "value_equals": expected}}]
        self.pending = {"state": state, "action": action, "started": time.perf_counter(), "effect": None}

    def watch_after(self, effect):
        if INTERNAL.get() or not self.pending:
            return
        self.pending["effect"] = effect
        if effect.get("isError") or effect.get("structuredContent", {}).get("effect") == "refused" or effect.get("_meta", {}).get("neyvia/outcomeUnknown"):
            self.finish_watch(False, None)
        elif self.pending["action"].get("expect"):
            self.finish_watch(self.postcheck(self.pending["action"], effect), self.pending["action"]["expect"])

    def watch_verify(self, expectations, value):
        if INTERNAL.get() or not self.pending or self.pending["effect"] is None:
            return
        stable = value.get("structuredContent", {})
        preservation = self.pending["effect"].get("_meta", {}).get("neyvia/preservation", {})
        intact = preservation.get("foregroundPreserved") is True and preservation.get("cursorPreserved") is True
        passed = intact and stable.get("status") == "satisfied" and stable.get("stable") is True
        self.service.postchecked(self.session, self.pending["effect"], passed)
        self.finish_watch(passed, expectations)

    def finish_watch(self, passed, expectations):
        pending, self.pending = self.pending, None
        action = pending["action"]
        action["expect"] = expectations or action.get("expect") or []
        if not action["expect"]:
            passed = False
        try:
            validate(action, self.service.adaptation)
        except ValueError:
            passed = False
        learning = self.driver.learn_by_watching(pending["state"], action, verified=passed,
            evidence={"passed": passed, "receipt": self.driver.task_id + ":" + str(self.service.sequence),
                      "verifier": "cua.verify Windows UI Automation/T18 stable native postcondition"},
            latency_ms=(time.perf_counter() - pending["started"]) * 1000, tokens=None, source="agent-cua-tool")
        self.service.event("laya.step", self.session, learning.get("row", {}))
        self.publish()

    def publish(self):
        self.session["layaDrive"] = self.driver.summary()
        self.service.changed(self.session)


def receipt(value):
    """What stays of a desktop task on disk: how it ended, how long it took and which control each step used. The window's
    contents and what was typed go to the caller only."""
    from .browser_retention import drive_receipt
    return drive_receipt({key: value[key] for key in ("ok", "status", "window_id", "sessionId", "elapsedMs",
                                                      "taskId", "layaSteps", "totalSteps", "tokensKeptOut", "steps") if key in value})


def task_for(service, session, window):
    tasks = getattr(service, "laya_tasks", None)
    if tasks is None:
        service.laya_tasks = tasks = {}
    key = (session["id"], int(window["windowId"]))
    if key not in tasks:
        tasks[key] = DesktopTask(service, session, window, "Agent computer-use in " + window["processName"])
    return tasks[key]


def run(service, session, args):
    """Default System-1 drive, bounded agent planning only with allowModel."""
    if session.get("_ephemeral"):
        raise ValueError("agent_desktop_required: remote ephemeral sessions cannot train or run desktop tasks")
    from jsonschema import Draft202012Validator
    schema = {"type": "object", "properties": PROPERTIES, "required": ["window_id", "goal", "expect"], "additionalProperties": False}
    Draft202012Validator(schema).validate(args)
    service.adaptation.validate_expectations(args["expect"])
    window = service.target(session, args)
    task = DesktopTask(service, session, window, args["goal"], args.get("inputs"), args["expect"])
    started, last_decision = time.perf_counter(), None
    task_for(service, session, window)
    service.laya_tasks[(session["id"], int(window["windowId"]))] = task
    try:
        state = task.observe()
    except (ValueError, RuntimeError, TimeoutError) as error:
        task.driver.escalate(str(error))
        return {"ok": False, "status": "agent_required", "reason": str(error), **task.driver.summary()}

    def report(status, reason=None, action=None):
        value = {"ok": status == "complete", "status": status, "reason": reason, "action": action,
                 "window_id": int(window["windowId"]), "sessionId": session["id"],
                 "state": task.last_state, "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
                 "lastDecision": last_decision, **task.driver.summary()}
        from .durability import atomic_write_json
        from .browser_retention import trim
        atomic_write_json(service.directory / "tasks" / (task.driver.task_id + ".json"), receipt(value))
        trim(service.directory / "tasks")
        task.publish()
        return value

    if args.get("learnOnly"):
        return report("watching", "Agent actions will be learned only after independent native verification")
    for _ in range(args.get("maxSteps", 16)):
        try:
            task.current()
            if task.verify(task.expect):
                return report("complete")
            state = task.observe()
        except (ValueError, RuntimeError, TimeoutError) as error:
            task.driver.escalate(str(error), state=task.last_state)
            return report("agent_required", str(error))
        decision = task.driver.ask(state, fallback=task.transformer)
        last_decision = decision
        if decision.get("route") == "laya":
            effect = task.driver.execute(state, decision, dispatch=task.dispatch,
                postcheck=task.postcheck, allowed=lambda step: task.allowed(step, alone=True), rollback=task.rollback)
            if not effect.get("ok"):
                return report("agent_required", effect.get("reason") or "postcheck_or_guard_failed", effect.get("action"))
            service.event("laya.step", session, effect["row"])
            continue
        task.driver.escalate(decision.get("reason") or "unseen_state", state=state, latency_ms=decision.get("latencyMs", 0))
        if args.get("allowModel") is not True:
            return report("agent_required", decision.get("reason") or "unseen_state")
        from .cua_task_model import decide
        try:
            planned = decide(task, state, args.get("model", "gpt-6-luna"))
        except (ValueError, RuntimeError, TimeoutError) as error:
            return report("agent_required", "agent_planner_failed: " + str(error))
        action = planned["action"]
        try:
            if not task.allowed(action):
                return report("owner_required", "Irreversible/owner-wall step requires the supervising agent and existing owner approval", action)
            step_started = time.perf_counter()
            effect = task.dispatch(action, who="agent")
            verified = task.postcheck(action, effect)
        except (ValueError, RuntimeError, TimeoutError) as error:
            task.driver.escalate(str(error), state=state, action=action)
            return report("agent_required", str(error), action)
        learned = task.driver.learn_by_watching(state, action, verified=verified,
            evidence={"passed": verified, "receipt": planned["receipt"], "verifier": "cua.verify stable native postcondition"},
            latency_ms=planned["latencyMs"] + (time.perf_counter() - step_started) * 1000,
            tokens=planned.get("tokens"), source=args.get("model", "gpt-6-luna"))
        service.event("laya.step", session, learned.get("row", {}))
        if not verified:
            task.rollback(action, effect)
            return report("agent_required", "agent_postcheck_failed", action)
    return report("complete" if task.verify(task.expect) else "agent_required", "step_budget_exhausted")
