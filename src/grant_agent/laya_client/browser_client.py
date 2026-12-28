"""Small adapter for the merged T20 two-argument advisory provider hook.

Attach to a BrowserService in the backend process, then call client.decide.
Fresh acquisition happens outside T20's decide lock; existing cached DOM is
never given a new observation timestamp. No browser actions are executed here.
"""
from __future__ import annotations

import copy
import json
import math
import os
import threading
import time

from .contracts import T20Hook, digest, validate_questions


# Bounds for the default projection (CPU service budget 8192 characters per rendered question view).
TEXT_CHARS = 2400
MAX_CONTROLS = 40
CONTROL_TEXT_CHARS = 120
TABLE_CHARS = 1200
MIN_TEXT_CHARS = 600
MIN_CONTROLS = 8
ANSWER_AT = .95  # below this LAYA hands up; a question may ask for more certainty, never for less
VIEW_CHARS = 7000  # the whole projection, rendered; the service's budget is 8192 per question view


def grounded_action_instructions(goal, decision_profile=None):
    return ("Choose the candidate that advances the user's goal using only observed page evidence. "
            "Do not assume pending actions succeeded. Goal: " + goal)


def grounded_action_view(decision_profile=None):
    # Explicit control intent is encoded once. Repeating every candidate name
    # as evidence makes both alternatives look equally relevant to this model.
    return ["goal", "current"] if decision_profile == "public_explicit_intent@1" else ["goal", "controls", "current", "progress", "action_receipts"]


def explicit_intent_safe(observation, context):
    """Scope admission only; the model still chooses the candidate unchanged."""
    from grant_agent.laya_drive import autonomous
    options = context.get("options", [])
    if len(options) != 2 or context.get("goal") not in [o.get("description") for o in options]:
        return False
    for option in options:
        args = option.get("args") or {}
        control = next((e for e in observation.get("elements", []) if e.get("id") == args.get("element")), None)
        if not control or args.get("action") != "click" or control.get("role") not in {"link", "button"}:
            return False
        name = " ".join(str(control.get("name") or "").split())
        if (not name or len(name) > 120 or control.get("secret") or not control.get("enabled")
                or control.get("nameTruncated") or "click" not in control.get("actions", [])
                or not autonomous({"action": "click", "target": {"role": control["role"], "name": name}}, control, observation.get("url"))
                or option.get("description") != f'Click {control["role"]} "{name}".'):
            return False
        if sum(e.get("role") == control["role"] and " ".join(str(e.get("name") or "").split()) == name
               for e in observation.get("elements", [])) != 1:
            return False
    return len({o["args"]["element"] for o in options}) == 2


_SHOWN = ("role", "name", "value", "enabled", "checked", "selected", "expanded", "pressed", "secret")


def observation_digest(observation):
    """Names everything the page showed, also the text, tables and controls the projection below leaves out: a page is
    the same only when all of it is. None when the page itself came cut, because then nobody knows the rest."""
    elements = observation.get("elements") or []
    if any(value for row in (observation, *elements) for key, value in row.items() if "runcated" in key):
        return None
    return digest({**{key: observation.get(key) for key in ("url", "title", "text", "tables", "readyState", "authentication")},
                   "elements": [{key: bool(row.get(key)) if key == "value" and row.get("secret") else row.get(key)
                                 for key in _SHOWN} for row in elements]})


def project_grounded_state(observation, context):
    """One model projection shared by live decisions and recorded calibration."""
    if context.get("decision_profile") == "public_explicit_intent@1":
        return {"goal": context.get("goal"), "current": {
            "title": observation.get("title"), "readyState": observation.get("readyState")}}
    if context.get("decision_profile") == "public_observed_fields@1":
        text = observation.get("text") or ""
        start = max(0, text.find("Meaning of"))
        usable = [element for element in observation.get("elements", []) if {"fill", "click"} & set(element.get("actions", []))]
        return {"page": {"url": observation.get("url"), "title": observation.get("title")},
                "controls": [{key: (str(element.get(key) or "")[:120] if key == "name" else "[secret]" if key == "value" and element.get("secret") else element.get(key))
                              for key in ("id", "role", "name", "value", "enabled", "secret", "actions")}
                             for element in usable[:16]],
                "current": {"text": text[start:start+1600], "tables": observation.get("tables"),
                            "readyState": observation.get("readyState"), "authentication": observation.get("authentication"),
                            **({"controlsTruncated": True} if len(usable) > 16 else {})}}
    controls = [{key: element.get(key) for key in
                 ("id", "role", "name", "value", "enabled", "checked", "actions",
                  "secret", "nameTruncated", "valueTruncated")}
                for element in observation.get("elements", [])]
    for control in controls:
        if control["secret"]:
            control["value"] = "[secret]"
        for key in ("name", "value"):
            if isinstance(control.get(key), str) and len(control[key]) > CONTROL_TEXT_CHARS:
                control[key] = control[key][:CONTROL_TEXT_CHARS]
                control[key + "Truncated"] = True
    options = context.get("options")
    if isinstance(options, list):
        targets = {option.get("args", {}).get("element") for option in options
                   if isinstance(option, dict) and isinstance(option.get("args"), dict)}
        if targets:
            controls = [control for control in controls if control["id"] in targets]
    public_controls = context.get("decision_profile") == "public_document_controls@1"
    keys = ("title", "readyState", "authentication") if public_controls else (
        "text", "title", "url", "truncated", "tables", "tablesTruncated", "readyState", "authentication")
    current = {key: observation.get(key) for key in keys}
    # The CPU service encodes each question view as one text with an 8192-character budget
    # (laya_system1 shared_state.encode). A real public page (docs.python.org: 285 controls,
    # 60 kB of text) must be bounded here or every live decision is refused with HTTP 400.
    if len(controls) > MAX_CONTROLS:
        actionable = [c for c in controls if set(c.get("actions") or ()) & {"click", "fill", "select", "check", "choose"}]
        controls = (actionable + [c for c in controls if c not in actionable])[:MAX_CONTROLS]
        current["controlsTruncated"] = True
    if isinstance(current.get("text"), str) and len(current["text"]) > TEXT_CHARS:
        current["text"] = current["text"][:TEXT_CHARS]
        current["truncated"] = True
    if isinstance(current.get("tables"), list):
        tables = current["tables"]
        while tables and len(json.dumps(tables, ensure_ascii=False)) > TABLE_CHARS:
            tables = tables[:-1] if len(tables) > 1 else []  # one oversized table is dropped too
            current["tablesTruncated"] = True
        current["tables"] = tables
    projected = {"goal": context.get("goal"), "controls": controls, "current": current,
                 "progress": context.get("progress"), "action_receipts": context.get("action_receipts")}
    return _within_budget(projected)


def page_was_cut(observation, state, view):
    """Whether something of the page is missing in the fields a question looks at. The model cannot know: it sees only
    what was sent."""
    def marked(value):
        if isinstance(value, dict):
            return any("runcated" in key and part is True or marked(part) for key, part in value.items())
        return isinstance(value, list) and any(map(marked, value))
    seen = {key: state.get(key) for key in view or state if key in ("controls", "current")}
    current = seen.get("current") or {}
    if marked(seen) or any(key in current and (observation.get(mark) or current[key] != observation.get(key))
                           for key, mark in (("text", "truncated"), ("tables", "tablesTruncated"))):
        return True
    names = {control["id"]: control.get("name") for control in seen.get("controls") or []}
    return any(row["id"] in names and (row.get("nameTruncated") or row.get("valueTruncated") or names[row["id"]] != row.get("name"))
               for row in observation.get("elements") or [])


def _within_budget(projected):
    """Field caps are independent; the rendered whole still has to fit the service budget."""
    current = projected["current"]

    def size():
        return len(json.dumps(projected, ensure_ascii=False))

    if size() > VIEW_CHARS and current.get("tables"):
        current["tables"] = []
        current["tablesTruncated"] = True
    while size() > VIEW_CHARS and isinstance(current.get("text"), str) and len(current["text"]) > MIN_TEXT_CHARS:
        current["text"] = current["text"][:max(MIN_TEXT_CHARS, len(current["text"]) // 2)]
        current["truncated"] = True
    while size() > VIEW_CHARS and len(projected["controls"]) > MIN_CONTROLS:
        projected["controls"] = projected["controls"][:-1]
        current["controlsTruncated"] = True
    return projected


class BrowserClient:
    def __init__(self, browser_service, endpoint="http://127.0.0.1:8796", **hook_options):
        self.browser = browser_service
        self.hook = T20Hook(endpoint, **hook_options)
        self.captures = {}
        self.questions = {}
        self._tab_locks = {}
        self._tab_locks_guard = threading.Lock()
        calibration_path = os.environ.get("NEYVIA_LAYA_BROWSER_CALIBRATION")
        self.calibration, self.calibration_problem = None, None
        if calibration_path:
            from .calibration import BrowserCalibration
            try:
                calibration = BrowserCalibration(calibration_path)
                if not isinstance(calibration.spec.get("identity_digest"), str):
                    raise ValueError("it does not name the model it was measured on")
                self.calibration = calibration
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                # Without it LAYA picks no control by itself; the pages and the other questions keep working.
                self.calibration_problem = ("The file named by NEYVIA_LAYA_BROWSER_CALIBRATION could not be used, so LAYA chooses no "
                                            f"page control by itself. Remove the setting or name a valid file. ({type(error).__name__}: {error})")

    def register_question(self, name, question):
        if not isinstance(name, str) or not name or name in {'next_action', 'relevance', 'page_done', 'page_changed'}:
            raise ValueError('Custom question needs a distinct provider name')
        validate_questions({'decision': question})
        question = {**copy.deepcopy(question), "thresholds": {"answer": ANSWER_AT, **(question.get("thresholds") or {})}}
        if question.get("view"):  # the page fields are cut to fit; only the same whole page may repeat an earlier answer
            question["identified_by"] = [*dict.fromkeys([*(question.get("identified_by") or question["view"]), "observation_digest"])]
            question["replay_requires"] = [*dict.fromkeys([*(question.get("replay_requires") or []), "observation_digest"])]
        threshold = question["thresholds"]["answer"]
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not threshold >= ANSWER_AT:
            raise ValueError(f"A page question may not be answered below {ANSWER_AT} confidence")
        if name in self.questions and digest(self.questions[name]) != digest(question):
            raise ValueError('Named question is immutable; use a new version/name')
        self.questions[name] = question
        return name

    def attach(self):
        with self.browser.lock:
            if self.browser.laya_provider not in (None, self):
                raise ValueError("T20 already has a different LAYA provider")
            self.browser.laya_provider = self
        return self

    def detach(self):
        with self.browser.lock:
            if self.browser.laya_provider is self:
                self.browser.laya_provider = None
            self.captures.clear()

    def _tab_lock(self, tab_id):
        with self._tab_locks_guard:
            return self._tab_locks.setdefault(tab_id, threading.RLock())

    def observe(self, tab_id, *, context=None):
        with self._tab_lock(tab_id):
            return self._observe(tab_id, context=context)

    def _observe(self, tab_id, *, context=None):
        context = copy.deepcopy(context or {})
        allowed = {"goal", "options", "progress", "action_receipts", "query", "result", "previous", "decision_profile", "advisory_field", "evidence"}
        if not isinstance(context, dict) or set(context) - allowed:
            raise ValueError("Context must contain only CL-State task fields")
        # This is a conservative age: queueing/wait time counts as observation age.
        started_ms = time.time() * 1000
        observed = self.browser.request("observe", {"tabId": tab_id, "cached": False})
        if observed.get("actionId"):
            from grant_agent.neyvia_browser import wait_observation
            observed = wait_observation(self.browser, observed)
        if observed.get("tabId") != tab_id or not observed.get("revision"):
            raise ValueError("T20 did not return a bound native observation")
        if observed.get("readyState") != "complete":
            raise ValueError("T20 native observation is still loading")
        with self.browser.lock:
            self.captures[tab_id] = {"digest": digest(observed), "observed_at_ms": started_ms,
                                     "context": context}
        return observed

    def decide(self, tab_id, question="page_changed", *, context=None):
        # A second decision on this tab cannot replace the first call's goal.
        with self._tab_lock(tab_id):
            return self._decide(tab_id, question, context=context)

    def _decide(self, tab_id, question="page_changed", *, context=None):
        advisory = question == "calibrated_advisory"
        if context and context.get("advisory_field") and not advisory:
            raise ValueError("Advisory field checks require the calibrated_advisory question")
        if question == "grounded_action" or advisory:
            context = copy.deepcopy(context or {})
            options = context.get("options")
            if not isinstance(context.get("goal"), str) or not context["goal"].strip():
                raise ValueError("Grounded browser decision requires a goal")
            if not isinstance(options, list) or not 2 <= len(options) <= 12:
                raise ValueError("Grounded browser decision requires 2 to 12 candidates")
            criteria = {}
            for option in options:
                if not isinstance(option, dict) or set(option) - {"id", "description", "args"}:
                    raise ValueError("Candidate requires id, description and optional args")
                key, description = option.get("id"), option.get("description")
                if not isinstance(key, str) or not 1 <= len(key) <= 128 or key in criteria or not isinstance(description, str) or not description.strip() or len(description) > 1000:
                    raise ValueError("Candidates require unique nonempty IDs and descriptions")
                args = option.get("args")
                if args is not None and (not isinstance(args, dict) or set(args) - {"element", "action", "value", "tabId", "revision", "expect"}
                                         or args.get("action") not in {"click", "fill", "select", "scroll"}
                                         or not isinstance(args.get("element"), str)):
                    raise ValueError("Candidate args must describe a grounded browser.action")
                if args is not None:
                    from grant_agent.browser_verification import validate_expect
                    validate_expect(args)
                criteria[key] = description
            question = {"type": "choice", "view": grounded_action_view(context.get("decision_profile")),
                        "instructions": grounded_action_instructions(context["goal"], context.get("decision_profile")),
                        "criteria": criteria, "thresholds": {"answer": max(ANSWER_AT, self.calibration.threshold) if self.calibration else ANSWER_AT},
                        "stakes": {"default": "reversible_costly"}}
            if advisory:
                if context.get("decision_profile") != "public_observed_fields@1" or context.get("advisory_field") not in {"title", "url", "readyState", "hostname"} or any(option.get("args") for option in options):
                    raise ValueError("Calibrated advisory uses observed fields and never action candidates")
                question = {"type": "choice", "instructions": context["goal"], "criteria": criteria,
                            "view": ["page", "controls", "current"],
                            "thresholds": {"answer": max(ANSWER_AT, self.calibration.spec.get("advisory_threshold", 1.000001)) if self.calibration else 1.000001}}
        if isinstance(question, dict):
            question = self.register_question('q_' + digest(question), question)
        self.observe(tab_id, context=context)
        return self.browser.request("decide", {"tabId": tab_id, "question": question})

    def __call__(self, observation, question):
        tab_id = observation.get("tabId")
        captured = self.captures.get(tab_id)
        if captured is None or captured["digest"] != digest(observation):
            raise ValueError("Acquire a fresh native observation with BrowserClient.observe first")
        # The executor retains geometry/engine metadata in its exact projection.
        # Typed judgments need visible content first, without repeated DOM data
        # displacing goal evidence from the small encoder's context window.
        projected = project_grounded_state(observation, captured["context"])
        state = {"revision": observation["revision"], "observed_at_ms": captured["observed_at_ms"],
                 "trust": observation.get("trust"),
                 "page": {"url": observation.get("url"), "title": observation.get("title")},
                 **projected}
        if captured["context"].get("decision_profile") != "public_observed_fields@1":
            state.update(captured["context"], observation_digest=observation_digest(observation))
        else:
            # Exact original fitting projection; metadata is checked separately.
            state = projected
            state.update(revision=observation["revision"], observed_at_ms=captured["observed_at_ms"])
        definition = self.questions.get(question, question) if isinstance(question, str) else question
        call = {"tabId": tab_id, "observed": state, "question": definition}
        if definition == "page_done" and isinstance(state.get("evidence"), str) and state["evidence"].strip():
            # The caller named the evidence that proves completion: LAYA's learned page_done applies.
            from grant_agent.laya_hooks import SET, page_done_state
            learned = page_done_state(state.get("goal"), state.get("page"), state.get("current"), state.get("action_receipts"), state["evidence"],
                                      state["observation_digest"] or "")  # "": the page came cut, do not look at the rest instead
            state.update({key: learned[key] for key in ("action_receipts", "receipt_summary", "receipts_open")})
            call["set"] = SET
        response = self.hook(call)
        current = self.browser.projection(tab_id)
        if digest(current) != captured["digest"]:
            raise ValueError("T20 observation changed during LAYA inference; refresh before deciding")
        if time.time() * 1000 - captured["observed_at_ms"] > self.hook.max_age_ms:
            raise ValueError("T20 observation became stale during LAYA inference")
        response["t20"] = {"tabId": tab_id, "revision": observation["revision"],
                           "projection_digest": captured["digest"], "advisory_only": True,
                           "execution_authority": "T20 owner grants and fresh revision checks"}
        if captured["context"].get("advisory_field"):
            field = captured["context"]["advisory_field"]
            answer = response.get("answers", {}).get("decision", {})
            confidence = self.calibration.advisory_confidence(response, answer, definition,
                field=field, url=observation.get("url")) if self.calibration else None
            threshold = definition.get("thresholds", {}).get("answer", 1.000001)
            candidate = next((option for option in captured["context"].get("options", []) if option["id"] == answer.get("answer")), None)
            expected = observation.get(field)
            if field == "hostname":
                from urllib.parse import urlsplit
                expected = urlsplit(observation.get("url") or "").hostname
            verified = bool(candidate and candidate["description"] == expected)
            accepted = bool(confidence is not None and confidence >= threshold and verified and not answer.get("cut") and (
                answer.get("policy") == "answer" or answer.get("policy_reason") == "uncalibrated_estimate"))
            response["selected_action"] = None
            response["accepted_decision"] = answer.get("answer") if accepted else None
            response["decision_policy"] = {"policy": "answer+postcheck" if accepted else "escalate",
                "reason": "fresh_native_field_postcheck" if accepted else "scope_confidence_or_postcheck_failed",
                "threshold": threshold, "confidence": confidence, "field": field,
                "postcheck_passed": verified, "advisory_only": True}
            return response
        options = captured["context"].get("options")
        if options and isinstance(definition, dict):
            answer = response.get("answers", {}).get("decision", {})
            threshold = definition.get("thresholds", {}).get("answer", ANSWER_AT)
            top_probability = answer.get("top_probability")
            confidence = self.calibration.confidence(response, answer,
                decision_profile=captured["context"].get("decision_profile"), url=observation.get("url")) if self.calibration else None
            page_cut = page_was_cut(observation, state, definition.get("view"))
            trusted = (not page_cut and not isinstance(confidence, bool) and isinstance(confidence, (float, int))
                       and math.isfinite(confidence) and 0 <= confidence <= 1 and confidence >= threshold
                       # The service hands up every estimate it has no calibration for; this one was calibrated here.
                       and (answer.get("policy") in {"answer", "answer+postcheck"}
                            or answer.get("policy_reason") == "uncalibrated_estimate")
                       and answer.get("source") == "laya" and not answer.get("cut"))
            candidate = next((option for option in options if option.get("id") == answer.get("answer")), None)
            selected = None
            reason = "below_confidence_threshold_or_uncalibrated_memory"
            if self.calibration and confidence is None:
                reason = "action_calibration_scope_or_identity_unproven"
            elif page_cut:
                reason = "evidence_was_cut"
            authentication = observation.get("authentication") or {}
            if authentication.get("required"):
                reason = "owner_authentication_required"
            elif captured["context"].get("decision_profile") == "public_explicit_intent@1" and not explicit_intent_safe(observation, captured["context"]):
                reason = "explicit_intent_scope_or_control_postcheck_failed"
            elif trusted and candidate and candidate.get("args"):
                args = candidate["args"]
                element = next((element for element in observation.get("elements", []) if element.get("id") == args.get("element")), None)
                if element and element.get("enabled", True) and not element.get("secret") and args["action"] in element.get("actions", []):
                    selected = {**args, "tabId": tab_id, "revision": observation["revision"]}
                    reason = "fresh_observed_candidate"
                else:
                    reason = "candidate_is_not_a_current_safe_control"
            elif trusted and candidate:
                reason = "candidate_requires_inspection_or_completion_check"
            response["selected_action"] = selected
            response["browser_policy"] = {"policy": "ask" if authentication.get("required") else "answer+postcheck" if selected else "escalate",
                "reason": reason, "threshold": threshold, "top_probability": top_probability,
                "model_confidence_definition": "raw_model_top_probability; acceptance gate fitted on separate real decisions" if self.calibration else "raw_model_top_probability; uncalibrated_for_browser_actions",
                "decision_confidence": confidence,
                "confidence_definition": "model_probability_with_heldout_validated_acceptance_gate" if self.calibration and confidence is not None else "browser action calibration unproven",
                "calibration_scope": self.calibration.spec.get("decision_scope") if self.calibration else None,
                "fallback": "existing_checked_model_or_owner", "advisory_only": True}
            if self.calibration_problem:
                response["browser_policy"]["calibration_problem"] = self.calibration_problem
        return response


def attach(browser_service, endpoint="http://127.0.0.1:8796", **hook_options):
    return BrowserClient(browser_service, endpoint, **hook_options).attach()
