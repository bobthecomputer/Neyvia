"""Typed advisory LAYA attachment; unavailable service never gains authority."""
from __future__ import annotations

import http.client
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request

# Loopback LAYA calls never go through a system proxy: Windows proxy auto-detection made every
# 127.0.0.1 request take ~1.8 s (15 Oct), which the .25 s hot-path health check read as 'unavailable'.
_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))
from pathlib import Path
from urllib.parse import urlsplit
from .laya_client.contracts import T20Hook, canonical, digest


def why(exc) -> str:
    """A failed call in plain words. A refusal by LAYA is not the same as LAYA being away."""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            said = json.loads(exc.read(4096)).get("error", "")
        except (OSError, ValueError, AttributeError):
            said = ""
        return f"LAYA refused this question: {str(said)[:160] or exc.reason}"
    # urllib wraps a failure to connect in URLError: nothing was reached, also when that shows as a time limit, as on
    # Windows, which takes 2 s to give up on a port nobody listens on. A bare TimeoutError is a service gone silent.
    if isinstance(exc, TimeoutError):
        return "LAYA did not answer in time"
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return "LAYA service is unavailable"
    return f"LAYA answered in an unexpected form ({type(exc).__name__})"


def endpoint(root=None, *, timeout_s=.5):
    """Where to send a question now. Ask each time: LAYA moves, and only Neyvia's own service proves itself (laya_host.proven).
    ``root`` is the workspace whose LAYA is meant, for programs that run outside the backend."""
    value = os.environ.get("NEYVIA_LAYA_URL", "").rstrip("/")
    if not value:
        # The backend owns the service by default (laya_host); the variable only overrides it.
        from .laya_host import proven
        try:
            return proven(root, timeout_s=timeout_s)["url"]
        except ValueError as exc:
            raise ValueError(f"LAYA service is not running: {exc}") from None
    parsed = urlsplit(value)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"} or not parsed.port or parsed.port == 47881 or parsed.username or parsed.password or parsed.path:
        raise ValueError("NEYVIA_LAYA_URL must be an explicit loopback HTTP service port")
    return value


def service_health(root=None, *, timeout_s=.5):
    """(address, health) of the LAYA to ask now; ValueError or OSError when there is none."""
    address = endpoint(root=root, timeout_s=timeout_s)
    with _LOOPBACK.open(address + "/v1/health", timeout=timeout_s) as response:
        return address, json.load(response)


def attach_browser(browser):
    from .laya_client.browser_client import attach
    if browser.laya_provider is not None and getattr(browser, "laya_client", None) is None:
        # The owner configured the explicit legacy advisory endpoint (NEYVIA_BROWSER_LAYA_URL); that explicit
        # choice stays in charge and is named here, instead of the integrated client raising on attach.
        browser.laya_status = "legacy_env_provider"
        browser.laya_reason = "NEYVIA_BROWSER_LAYA_URL is set; the integrated LAYA service is not attached while it is"
        return
    root = getattr(browser, "root", None)
    try:
        configured = endpoint(root=root)
    except ValueError as exc:
        browser.laya_status = "configuration_needed"
        browser.laya_reason = str(exc)
        return
    # Browser hot-path admission requires the resident fast CPU family or GPU.
    # The separate typed service route can still use a larger CPU off this path.
    browser.laya_client = client = attach(browser, endpoint=configured, timeout_s=5)

    def ask(payload):
        # Reading the page took a while. Whoever sits on LAYA's old port by now must not get it.
        try:
            client.hook.endpoint = endpoint(root=root)
        except ValueError as exc:
            raise ConnectionError(str(exc)) from None
        return client.hook._post(payload)
    client.hook.transport = ask
    browser.laya_status = "attached"
    browser.laya_health = None


def _browser_model_allowed(identity):
    """Browser questions wait for the answer: a measured small model on the CPU, or a frozen model on a GPU."""
    if not isinstance(identity, dict):
        return False
    if str(identity.get("device", "")).split(":")[0] in {"cuda", "mps"}:
        return identity.get("weights_frozen") is True
    from .laya_models import is_measured
    return identity.get("device") == "cpu" and is_measured(identity)


def browser_status(browser):
    if getattr(browser, "laya_client", None) is None and browser.laya_provider is None:
        attach_browser(browser)  # the backend-owned service may have become ready after the browser started
    client = getattr(browser, "laya_client", None)
    if client is None:
        return {"available": False, "status": getattr(browser, "laya_status", "not_attached"),
                "reason": getattr(browser, "laya_reason", "LAYA provider is not attached")}
    cached = getattr(browser, "laya_health", None)
    if cached is None or time.monotonic() - cached["checkedAt"] > 2:
        try:
            client.hook.endpoint, value = service_health(getattr(browser, "root", None),
                                                         timeout_s=getattr(browser, "laya_health_timeout", .25))
            model_allowed = _browser_model_allowed(value.get("browser_identity", value.get("identity")))
            ready = value.get("status") == "ready" and model_allowed
            browser.laya_status = "ready" if ready else "fast_cpu_or_gpu_required" if value.get("status") == "ready" else "service_unavailable"
        except (OSError, http.client.HTTPException, ValueError):
            ready = False
            browser.laya_status = "service_unavailable"
        cached = {"checkedAt": time.monotonic(), "available": ready, "status": browser.laya_status}
        browser.laya_health = cached
    return {"available": cached["available"], "status": cached["status"]}


def _browser_decide(browser, args, *, owner=False):
    # Refuse a wrong tab, but do not queue a native observation when the
    # advisory service is already known to be unavailable.
    with browser.lock:
        browser.tab(args)
    if getattr(browser, "laya_client", None) is None and browser.laya_provider is None:
        attach_browser(browser)
    client = getattr(browser, "laya_client", None)
    if client is None:
        if browser.laya_provider is not None:
            return browser.request("decide", args, owner=owner)
        return {"ok": True, "available": False, "status": getattr(browser, "laya_status", "not_attached"),
                "tabId": args["tabId"], "decision": None,
                "selected_action": None, "browser_policy": {"policy": "escalate", "reason": "configuration_needed"},
                "reason": getattr(browser, "laya_reason", "LAYA provider is not attached")}
    health = browser_status(browser)
    if not health["available"]:
        return {"ok": True, "available": False, "status": health["status"],
                "tabId": args["tabId"], "decision": None,
                "selected_action": None, "browser_policy": {"policy": "escalate", "reason": health["status"]},
                "reason": "Browser decisions need the measured small LAYA model, or a frozen model on a GPU" if health["status"] == "fast_cpu_or_gpu_required" else "LAYA service is unavailable; use the existing checked model route"}
    try:
        result = client.decide(args["tabId"], args.get("question", "page_changed"), context=args.get("context"))
        if not _browser_model_allowed(result.get("decision", {}).get("identity")):
            browser.laya_status = "fast_cpu_or_gpu_required"
            browser.laya_health = None
            return {"ok": True, "available": False, "status": browser.laya_status,
                    "tabId": args["tabId"], "decision": None, "selected_action": None,
                    "browser_policy": {"policy": "escalate", "reason": "hot_path_model_identity_changed"},
                    "reason": "Refresh the warm fast CPU or GPU service identity before deciding"}
        if args.get("question") == "grounded_action":
            decision = result.get("decision", {})
            result["selected_action"] = decision.get("selected_action")
            result["browser_policy"] = decision.get("browser_policy", {"policy": "escalate", "reason": "missing_decision"})
        elif args.get("question") == "calibrated_advisory":
            decision = result.get("decision", {})
            result["selected_action"] = None
            result["accepted_decision"] = decision.get("accepted_decision")
            result["decision_policy"] = decision.get("decision_policy", {"policy": "escalate", "reason": "missing_advisory_decision"})
        browser.laya_status = "ready"
        browser.laya_health = {"checkedAt": time.monotonic(), "available": True, "status": "ready"}
        return result
    except urllib.error.HTTPError as exc:
        return {"ok": True, "available": True, "status": "question_refused",
                "tabId": args["tabId"], "decision": None, "selected_action": None,
                "browser_policy": {"policy": "escalate", "reason": "question_refused"}, "reason": why(exc)}
    except (OSError, http.client.HTTPException):
        browser.laya_status = "service_unavailable"
        browser.laya_health = {"checkedAt": time.monotonic(), "available": False, "status": browser.laya_status}
        return {"ok": True, "available": False, "status": getattr(browser, "laya_status", "not_attached"),
                "tabId": args["tabId"], "decision": None,
                "selected_action": None, "browser_policy": {"policy": "escalate", "reason": "service_timeout_or_unavailable"},
                "reason": "LAYA service is unavailable; refresh or use the existing checked model route"}
    except ValueError as exc:
        if str(exc) not in {"T20 observation changed during LAYA inference; refresh before deciding",
                            "T20 observation became stale during LAYA inference",
                            "observed CL-State is stale or has a future timestamp"}:
            raise
        return {"ok": True, "available": True, "status": "observation_refresh_required",
                "tabId": args["tabId"], "decision": None, "selected_action": None,
                "browser_policy": {"policy": "escalate", "reason": "observation_stale_or_changed"},
                "reason": "Refresh the page before deciding again"}


def _question(schema, instructions):
    if schema.get("type") == "boolean":
        return {"type": "noul", "instructions": instructions, "thresholds": {"answer": .95}}
    values = schema.get("enum")
    if isinstance(values, list) and len(values) >= 2:
        return {"type": "choice", "instructions": instructions,
                "criteria": {canonical(value): canonical(value) for value in values},
                "thresholds": {"answer": .95}}
    raise ValueError("LAYA supports Boolean and finite-choice decision fields")


# LAYA was never taught or measured on such a question. That is no doubt about this case: the normal order goes on.
NO_OPINION = {"uncalibrated_estimate", "not_taught_yet"}


def system1(prompt, schema, *, scope, preconditions, timeout_s=2):
    """One typed answer. ``available: False`` with ``undecided: True`` means that LAYA runs and has no opinion."""
    try:
        scalar = schema.get("type") != "object"
        fields = {"decision": schema} if scalar else schema.get("properties", {})
        if not fields or not scalar and set(fields) != set(schema.get("required", [])):
            return {"available": False, "reason": "LAYA requires a scalar or fully required flat typed decision"}
        # The field comes first: a long prompt is cut at its end, and then every field would be the same question.
        questions = {key: _question(spec, prompt if scalar else f"Field {key}: {prompt}") for key, spec in fields.items()}
        payload = {"questions": questions, "state": preconditions, "scope": scope,
                   "client": "neyvia-cascade-system1", "base_cache": False}
        health_budget = .05 if isinstance(scope, dict) and scope.get("application") == "memory-relevance" else .5
        workspace = scope.get("workspace") if isinstance(scope, dict) else None
        response = T20Hook(endpoint(root=workspace, timeout_s=min(health_budget, timeout_s)), timeout_s=timeout_s)._post(payload)
        values = response["answers"]
        handed_up = {str(values[key].get("policy_reason")) for key in fields if values[key]["policy"] != "answer"}
        if handed_up and handed_up <= NO_OPINION and not any(values[key].get("conflict") for key in fields):
            return {"available": False, "undecided": True, "reason": "LAYA has not been taught this kind of question",
                    "policyReason": ",".join(sorted(handed_up)), "decisionId": response["decision_id"],
                    "identity": response["identity"], "providerResponse": response}
        if any(values[key]["answer"] not in {"true", "false"} for key, spec in fields.items() if spec.get("type") == "boolean"):
            return {"available": False, "reason": "LAYA returned an unknown Boolean option"}
        answer = {key: values[key]["answer"] == "true" if spec.get("type") == "boolean" else json.loads(values[key]["answer"]) for key, spec in fields.items()}
        confidence = min(values[key]["top_probability"] for key in fields)
        return {"available": True, "answer": answer["decision"] if scalar else answer,
                "confidence": confidence, "escalate": any(values[key]["policy"] != "answer" for key in fields),
                "source": ",".join(sorted({str(values[key].get("source")) for key in fields})),
                "confidenceKind": ",".join(sorted({str(values[key].get("confidence_kind")) for key in fields})),
                "decisionId": response["decision_id"], "identity": response["identity"],
                "binding": {"preconditionsSha256": digest(preconditions), "scopeSha256": digest(scope)},
                "providerResponse": response}
    except (OSError, http.client.HTTPException) as exc:
        return {"available": False, "reason": why(exc)}
    except ValueError as exc:
        return {"available": False, "reason": str(exc)}
    except (KeyError, TypeError, AttributeError) as exc:
        return {"available": False, "reason": why(exc)}


def browser_decide(browser, args, *, owner=False):
    """Advisory browser decision with a receipt of who answered, how fast, and what was handed up."""
    started = time.monotonic()
    result = _browser_decide(browser, args, owner=owner)
    try:
        from .laya_ledger import classify_browser, record
        outcome, confidence, detail = classify_browser(result)
        question = args.get("question", "page_changed")
        record(browser.root, task="browser", path="browser.decide",
               decision=question if isinstance(question, str) else "custom-question", outcome=outcome,
               latency_ms=(time.monotonic() - started) * 1000, confidence=confidence,
               prompt_text=json.dumps(args.get("context") or {}, default=str), detail=detail,
               **({'claims': False} if args.get('question') == 'calibrated_advisory' or args.get('claims') is False else {}))
    except Exception:
        pass
    return result


def triage(root, task, question, options, *, context=None, path="triage", threshold=.95, system1_fn=None, timeout_s=8, estimate_savings=True,
           whole_case=False):
    """Ask LAYA a routine routing question; hand it up unless it is confident, valid and available.

    The same acceptance gate as the cascade: the answer must be one of ``options`` and the
    provider must report an answer-policy at or above ``threshold``. Every call leaves a receipt.
    Returns ``{"route": "laya" | "escalate" | "unavailable", "decision": value-or-None, ...}``;
    the caller keeps the existing checked route for anything but ``laya``.

    ``whole_case``: question and context hold everything the answer depends on, uncut. Only then may an earlier decision
    be repeated. Counts and shortened texts are the same for a harmless and a harmful case.
    """
    from .laya_host import off
    from .laya_ledger import record
    values = list(options)
    if len(values) < 2 or not all(isinstance(v, str) for v in values):
        raise ValueError("triage needs at least two string options")
    if reason := off(root):
        return {"route": "unavailable", "decision": None, "confidence": None, "reason": reason}
    started = time.monotonic()
    prompt = str(question)
    scope = {"application": task, "workspace": str(Path(root).resolve()), "options": values}
    routing = task == 'manual-routing'  # the prompt is the whole request, and the answer only preloads help
    try:
        from .learning_results import relevant
        prior_results = relevant(root, prompt + ' ' + canonical(context or {}), limit=3)
    except (sqlite3.Error, OSError, ValueError, TypeError):  # a damaged file of examples; the question stands without them
        prior_results = []
    preconditions = {"context": context or {}, "priorResults": prior_results,
                     "priorResultsPolicy": "Dated advisory examples; no completion or authority for this task"}
    call = system1_fn or system1
    try:
        from .laya_instant import query
        domain = 'routing' if routing else 'triage:' + task
        observation = prompt if routing else {'question': prompt, 'context': context or {}, 'options': values}
        response = query(root, domain, observation, labels=values)
        if response.get('warming'):
            response = {"available": False, "reason": response["reason"]}
        elif not response.get('conflict') and (
                response.get('escalate') or not (routing or whole_case and response.get('confidenceKind') == 'explicit-exact-replay')):
            # Some of these answers open a website or keep a change, so only a lesson of the same whole case counts for them.
            response = call(prompt + " " + canonical(preconditions), {"type": "string", "enum": values},
                        scope=scope, preconditions=preconditions, **({"timeout_s": timeout_s} if system1_fn is None else {}))
            if response and response.get('source') == 'm0' and not (routing or whole_case):
                response = {**response, 'escalate': True}  # the service repeats an earlier decision the same way
    except Exception as exc:  # a broken service must not stop the gate
        response = {"available": False, "reason": type(exc).__name__}
    text = prompt + " " + canonical(preconditions)  # exactly what call() sends the model
    elapsed = (time.monotonic() - started) * 1000
    if not response or response.get("available") is False and not response.get("undecided"):
        record(root, task=task, path=path, decision=prompt[:100], outcome="unavailable", latency_ms=elapsed,
               prompt_text=text, options=values, chosen=None, detail=str((response or {}).get("reason", "")), **({} if estimate_savings else {"claims": False}))
        return {"route": "unavailable", "decision": None, "confidence": None, "reason": str((response or {}).get("reason") or "")}
    confidence = response.get("confidence")
    accepted = (not response.get("escalate") and isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
                and confidence >= threshold and response.get("answer") in values)
    record(root, task=task, path=path, decision=prompt[:100], outcome="answered" if accepted else "escalated", latency_ms=elapsed,
           confidence=confidence if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
           prompt_text=text, options=values, chosen=response.get("answer") if accepted else None,
           detail="" if accepted else response.get("policyReason") or "below-threshold-or-invalid", **({} if estimate_savings else {"claims": False}))
    return {"route": "laya" if accepted else "escalate", "decision": response.get("answer") if accepted else None,
            "confidence": confidence, 'source': response.get('source'), 'confidenceKind': response.get('confidenceKind')}


def verify(question, candidate, evidence, *, root=None, timeout_s=8):
    """Shared verification entry; hooks retain the existing typed fallback."""
    from .laya_hooks import verify as verify_hook
    return verify_hook(question, candidate, evidence, root=root, timeout_s=timeout_s)
