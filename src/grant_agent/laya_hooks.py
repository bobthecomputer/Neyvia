"""Small, self-contained hooks that put LAYA's learned decisions in front of the big model.

Three decisions, one question set (tools/laya/question_sets/neyvia.learned.json):
  taste_triage  after the deterministic page checks: repair first, or ask the model critique?
  page_done     browser: is the goal complete (required evidence on the page plus an action receipt)?
  cl_route      Connected Language: does this request belong to the proposed manual layer?

Each answers above the same 0.95 gate only through admitted, labelled outcomes in the service's memory
(exact or abstract match). Everything else is handed up, so a caller always keeps its checked route:
``{"route": "laya" | "escalate" | "unavailable", "decision": value-or-None}``. Every call leaves a receipt in
the LAYA ledger (answered / escalated / unavailable), which the status-strip panel shows; only while the person has
LAYA switched off or stopped, nothing is answered, learned or written.

This module imports nothing from the taste, browser or CL code, so those can call it without a merge conflict.
Call site for the taste loop (one line, after ``page_checks`` runs)::

    from grant_agent.laya_hooks import triage_taste; verdict = triage_taste(root, checks)  # verdict["decision"]
"""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request

# Loopback LAYA calls never go through a system proxy: Windows proxy auto-detection made every
# 127.0.0.1 request take ~1.8 s (15 Oct), which the .25 s hot-path health check read as 'unavailable'.
_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))
from pathlib import Path

SET = "neyvia.learned@5"
GATE = 0.95
SCOPES = {"taste_triage": {"domain": "taste-triage"}, "page_done": {"domain": "CL-State"}, "cl_route": {"domain": "cl-route"}}
TASKS = {"taste_triage": "taste-triage", "page_done": "browser", "cl_route": "cl-route"}
PATHS = {"taste_triage": "laya.taste_triage", "page_done": "browser.page_done", "cl_route": "cl.route_layer"}
CHECKS = ("theme-dark", "side-void", "visible-dash", "stock-phrase", "abstract-art")
VOCAB_FILE = Path(__file__).resolve().parents[2] / "tools" / "laya" / "route_vocab.json"


def laya_ready() -> bool:
    """True when a LAYA service is configured and (for the owned one) ready; no network call."""
    import os
    if os.environ.get("NEYVIA_LAYA_URL"):
        return True
    from .laya_host import current_url
    return current_url() is not None


def _endpoint(root=None):
    from .laya_service import endpoint
    return endpoint(root)


def decide(root, question: str, state: dict, *, timeout_s: float = 8.0, label: str = "", estimate_savings=True) -> dict:
    """Ask one learned question. Never raises; a failure is an `unavailable` receipt."""
    from .laya_host import off
    from .laya_ledger import record
    if reason := off(root):
        return {"route": "unavailable", "decision": None, "reason": reason}
    started = time.monotonic()
    text = json.dumps(state, default=str)  # the payload the model gets when LAYA hands up

    def finish(outcome, result, **extra):
        record(root, task=TASKS[question], path=PATHS[question], decision=label or question, outcome=outcome,
               latency_ms=(time.monotonic() - started) * 1000, confidence=extra.pop("confidence", None),
               prompt_text=text, detail=extra.pop("detail", ""), **extra)
        return result

    options = ['repair_first', 'ask_critic'] if question == 'taste_triage' else ['false', 'true']
    try:
        from .laya_instant import query
        instant = query(root, 'hook:' + question, state, labels=options)
    except Exception as exc:  # the service below can still answer without the in-process lessons
        instant = {'escalate': True, 'reason': type(exc).__name__}
    if not instant.get('escalate') and instant.get('confidence', 0) >= GATE:
        value = instant['answer'] if question == 'taste_triage' else instant['answer'] == 'true'
        return finish('answered', {'route': 'laya', 'decision': value, 'confidence': instant['confidence'],
            'source': instant['source'], 'confidenceKind': instant.get('confidenceKind')},
            confidence=instant['confidence'], detail=instant.get('confidenceKind', 'laya-instant'),
            **({} if estimate_savings and not (question == 'cl_route' and value is False)
               else {'claims': False}))
    if instant.get('conflict'):
        return finish('escalated', {'route': 'escalate', 'decision': None, 'reason': 'episode-conflict'})
    try:
        url = _endpoint(root)
    except ValueError as exc:
        return finish("unavailable", {"route": "unavailable", "decision": None, "reason": str(exc)[:160]}, detail=str(exc)[:160])
    payload = json.dumps({"set": SET, "questions": [question], "state": state, "scope": SCOPES[question], "client": "neyvia-" + question},
                         sort_keys=True).encode()
    try:
        request = urllib.request.Request(url + "/v1/decide", payload, {"Content-Type": "application/json"})
        with _LOOPBACK.open(request, timeout=timeout_s) as response:
            body = json.load(response)
        answer = body["answers"][question]
    except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
        from .laya_service import why
        reason = why(exc)
        return finish("unavailable", {"route": "unavailable", "decision": None, "reason": reason}, detail=reason)
    probability = float(answer.get("top_probability") or 0)
    accepted = str(answer.get("policy", "")).startswith("answer") and probability >= GATE and not answer.get("conflict")
    source = str(answer.get("source") or "")
    if accepted:
        value = answer["answer"]
        if question != "taste_triage":
            value = value == "true"
        return finish("answered", {"route": "laya", "decision": value, "confidence": probability, "source": source,
                                   "decisionId": body.get("decision_id"),
                                   "confidenceKind": answer.get("confidence_kind")}, confidence=probability,
                      detail=answer.get("confidence_kind") or source,
                      **({} if estimate_savings and not (question == 'cl_route' and value is False)
                         else {'claims': False}))
    reason = "conflict" if answer.get("conflict") else str(answer.get("policy_reason") or "below-gate")
    return finish("escalated", {"route": "escalate", "decision": None, "confidence": probability, "source": source,
                                "decisionId": body.get("decision_id"), "reason": reason}, confidence=probability,
                  detail=reason + ":" + source)


def learn_outcome(root, question, state, correct, evidence, *, verdict=None):
    """Admit an independent app receipt locally and to the service; never label a guess."""
    if question not in SCOPES or evidence.get('passed') is not True or not evidence.get('receipt') or \
            evidence.get('verifier') in {None, '', 'laya', 'self', 'user'}:
        return {'learned': False, 'reason': 'independent-verification-required'}
    from .laya_host import absent
    if reason := absent(root):
        return {'learned': False, 'skipped': True, 'reason': reason}
    value = str(correct).lower() if isinstance(correct, bool) else correct
    # Two memories keep the lesson; one of them being unavailable must not lose it for the other.
    result = {'learned': False}
    try:
        from .laya_instant import store
        result = store(str(Path(root).resolve())).learn('hook:' + question, state, value,
            source=str(evidence['receipt']), evidence=evidence)
    except Exception as exc:
        result['reason'] = type(exc).__name__
    try:
        from .laya_outcomes import enqueue
        result = {**result, **enqueue(root, question, state, value, evidence, (verdict or {}).get('decisionId'))}
        from .laya_instant_ingest import watch
        watch(root)
    except Exception as exc:
        result.setdefault('reason', type(exc).__name__)
    return result


def learn_route(root, task, actual_layer, receipt, *, verdict=None):
    """A successful tool of the proposed manual proves the match. One of another manual proves nothing: a request about
    pictures often starts by reading a file, and LAYA learned "no" for the right manual from that. Only when LAYA itself
    had chosen the manual does its host report a finished task that went another way, and that corrects the choice."""
    layer = (verdict or {}).get('layer') or candidate_layer(task)
    # A manual is named after its subject, a tool after its layer ("image-studio" works through "image").
    right = actual_layer in (layer, *load_vocab('tools').get(layer, ()))
    if not layer or not right and (verdict or {}).get('route') != 'laya':
        result = {'learned': False, 'skipped': True, 'reason': 'another-manual-was-used' if layer else 'no-single-candidate'}
    else:
        result = learn_outcome(root, 'cl_route', route_state(task, layer), right,
            {'receipt': receipt, 'verifier': 'cl-successful-dispatch', 'passed': True, 'actualLayer': actual_layer},
            verdict=verdict)
    if result.pop('skipped', False) and Path(receipt).parent == Path(root) / '.neyvia/laya/route-outcomes':
        Path(receipt).unlink(missing_ok=True)  # it holds the request, and no lesson refers to it
    return result


# ---- taste triage -----------------------------------------------------------------------------

def taste_state(checks: dict, page_id: str = "") -> dict:
    """The question's state from `taste_checks.page_checks` output (or an equivalent dict)."""
    by_name = {row["check"]: row for row in checks.get("checks", [])}
    return {"checks": {name: {"passed": bool(by_name[name]["passed"]), "hits": len(by_name[name].get("hits") or [])}
                       for name in CHECKS if name in by_name},
            "blocks": int(checks.get("blocks", 0)), "renderValid": bool(checks.get("renderValid", True)), "pageId": page_id}


def triage_taste(root, checks: dict, page_id: str = "") -> dict:
    """decision: "repair_first" (skip the critique, repair the check hits) | "ask_critic" | None (not confident)."""
    state = taste_state(checks, page_id)
    if set(state["checks"]) != set(CHECKS):
        return {"route": "escalate", "decision": None, "reason": "incomplete-checks"}
    return decide(root, "taste_triage", state, label="repair-or-critic", estimate_savings=False)


# ---- browser page_done ------------------------------------------------------------------------

def page_done_state(goal, page, current, action_receipts, evidence, observation_digest=None) -> dict:
    """Receipts are split in two: what a verified success says, and everything still open, failed or unclear.

    ``observation_digest`` names the whole page when ``current`` is only a part of it. A cut page without one is never
    taken for a page seen before."""
    if observation_digest is None and isinstance(current, dict) and not any(value for key, value in current.items() if "runcated" in key):
        observation_digest = hashlib.sha256(json.dumps(current, sort_keys=True, default=str).encode()).hexdigest()
    receipts = [row for row in action_receipts if row] if isinstance(action_receipts, list) else []

    def told(rows):
        return "; ".join(str((row.get("summary") or row.get("action") or row.get("status") or row)
                             if isinstance(row, dict) else row)[:80] for row in rows)[:300]
    done = [row for row in receipts if succeeded(row)]
    return {"goal": goal, "page": page, "current": current, "action_receipts": receipts,
            "evidence": evidence if isinstance(evidence, str) else "", "receipt_summary": told(done),
            "receipts_open": told([row for row in receipts if not succeeded(row)]), "observation_digest": observation_digest}


_DONE = {"ok", "done", "success", "succeeded", "completed", "complete", "confirmed", "verified", "passed"}


def succeeded(receipt) -> bool:
    """True only when the receipt itself says the action happened. A plain sentence proves nothing."""
    if not isinstance(receipt, dict) or receipt.get("error") or receipt.get("ok") is False or receipt.get("passed") is False:
        return False
    said = [str(receipt[key]).strip().lower() for key in ("status", "effect", "outcome", "state") if receipt.get(key)]
    return all(word in _DONE for word in said) and (bool(said) or receipt.get("ok") is True or receipt.get("passed") is True)


# ---- Connected Language routing ---------------------------------------------------------------

_STOP = set("a an and are as at be by do does for from has have how i in into is it its of on or that the this to up use was what when where which with you your can not no new all any each per via also then than their them they these those will would should may might must".split())
_vocab_cache = None


def tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z][a-z0-9]{2,}", str(text).lower()) if t not in _STOP}


def load_vocab(part: str = "layers") -> dict:
    """``layers``: the words that name each manual. ``tools``: the tool layers each manual works through."""
    global _vocab_cache
    if _vocab_cache is None:
        try:
            _vocab_cache = json.loads(VOCAB_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _vocab_cache = {}
    return _vocab_cache.get(part) or {}


def route_state(task: str, layer: str, vocab: dict | None = None) -> dict:
    vocab = load_vocab() if vocab is None else vocab
    words = tokens(task)
    mine = sorted(words & set(vocab.get(layer, [])))
    rivals = sorted(f"{other}:{w}" for other, terms in vocab.items() if other != layer for w in sorted(words & set(terms)))
    count = len(mine)
    # The text is cut for the model; the digest tells two long requests with the same beginning apart.
    return {"task": str(task)[:2000], "task_digest": hashlib.sha256(str(task).encode("utf-8", "replace")).hexdigest(),
            "layer": layer, "layer_hit": ",".join(mine), "layer_hit_count": str(count) if count < 4 else "4+",
            "rival_hit": ",".join(rivals[:6])}


def candidate_layer(task: str, vocab: dict | None = None):
    """The layer whose vocabulary matches the request best; None when nothing matches or two tie."""
    vocab = load_vocab() if vocab is None else vocab
    words = tokens(task)
    scores = sorted(((len(words & set(terms)), layer) for layer, terms in vocab.items()), reverse=True)
    if not scores or scores[0][0] == 0 or (len(scores) > 1 and scores[1][0] == scores[0][0]):
        return None
    return scores[0][1]


def route_layer(root, task: str) -> dict:
    """decision: the layer name when LAYA confirms the best candidate, else None (the model routes)."""
    vocab = load_vocab()
    layer = candidate_layer(task, vocab)
    if not layer:
        return {"route": "escalate", "decision": None, "reason": "no-single-candidate"}
    # The request waits for this answer, so a slow service is worth less than none.
    verdict = decide(root, "cl_route", route_state(task, layer, vocab), label="route:" + layer, timeout_s=1.0)
    if verdict["route"] == "laya":
        return {**verdict, "decision": layer if verdict["decision"] else None, "layer": layer,
                **({} if verdict["decision"] else {"route": "escalate", "reason": "laya-says-no"})}
    return {**verdict, "layer": layer}


# ---- one call for any harness loop ------------------------------------------------------------

def verify(question: str, candidate, evidence: dict, *, root=None, timeout_s: float = 8.0) -> dict:
    """A fast, cheap check for a model that is unsure of its own output.

    ``question``   "taste_triage" | "page_done" | "cl_route" | "tool_outcome" | "repair_retention"
    ``candidate``  the answer the caller proposes (taste: "repair_first"/"ask_critic"; page_done: bool;
                   cl_route: the layer name)
    ``evidence``   taste_triage: the `taste_checks.page_checks` dict; page_done: {goal, page, current,
                   action_receipts, evidence}; cl_route: {task} (the candidate is the layer asked about);
                   tool_outcome: the whole step receipt
    Returns ``{"answer", "confidence", "escalate", "agrees", "source", "ms"}``. ``escalate`` is True whenever LAYA
    is not confident above the 0.95 gate (or unavailable): then run the big-model check as before.
    ``agrees`` says whether LAYA's answer equals the candidate (None when it escalated). Never raises.
    """
    from pathlib import Path
    from .laya_host import off
    root = Path(root) if root else Path.cwd()
    started = time.monotonic()
    if reason := off(root):
        return {"answer": None, "confidence": None, "escalate": True, "agrees": None, "source": "unavailable", "reason": reason, "ms": 0}
    domain = 'retention' if question == 'repair_retention' else 'verify:' + question
    observation = evidence.get('input', evidence) if question == 'repair_retention' else {'candidate': candidate, 'evidence': evidence}
    try:
        from .laya_instant import query
        if question == 'tool_outcome':
            from .laya_curriculum import checked_outcome, outcome_input
            domain, observation = 'outcomes', outcome_input(evidence)
        else:
            from .neyvia_laya_capabilities import _pictures
            observation = _pictures(root, observation)  # LAYA opens the pictures it names
        instant = query(root, domain, observation, user=str(evidence.get('user', '')),
                        **({'labels': [False, True]} if question == 'repair_retention' else {}))
        if question == 'tool_outcome':
            instant = checked_outcome(evidence, instant)  # earlier successes never vouch for a receipt that reports a failure
    except Exception as exc:  # the in-process lessons are optional; the service below may still answer
        instant = {'answer': None, 'confidence': None, 'escalate': True, 'source': 'unavailable',
                   'reason': str(exc) if isinstance(exc, (ValueError, OSError)) and str(exc) else type(exc).__name__}  # written for the person
    if not instant.get('escalate'):
        # The episode label is the string 'true'/'false'; compare it the way the service path does.
        if question == 'cl_route':
            agrees = str(instant['answer']).lower() == 'true'
        elif isinstance(candidate, bool):
            agrees = str(instant['answer']).lower() == str(candidate).lower()
        else:
            agrees = instant['answer'] == candidate
        return {**instant, 'agrees': agrees}
    if instant.get('conflict'):
        return {**instant, 'agrees': None}
    if question in {'repair_retention', 'tool_outcome'}:
        return {**instant, 'agrees': None}
    try:
        if question == "taste_triage":
            state = taste_state(evidence, str(evidence.get("pageId", "")))
            verdict = decide(root, "taste_triage", state, timeout_s=timeout_s, label="verify", estimate_savings=False) \
                if set(state["checks"]) == set(CHECKS) else {"route": "escalate", "reason": "incomplete-checks"}
        elif question == "page_done":
            state = page_done_state(evidence.get("goal"), evidence.get("page"), evidence.get("current"),
                                    evidence.get("action_receipts"), evidence.get("evidence"))
            verdict = decide(root, "page_done", state, timeout_s=timeout_s, label="verify", estimate_savings=False)
        elif question == "cl_route":
            layer = str(candidate)
            verdict = decide(root, "cl_route", route_state(str(evidence.get("task", "")), layer), timeout_s=timeout_s, label="verify:" + layer,
                             estimate_savings=False)
        else:
            return {"answer": None, "confidence": None, "escalate": True, "agrees": None, "source": "unknown-question", "ms": 0}
    except Exception as exc:
        verdict = {"route": "unavailable", "decision": None, "reason": type(exc).__name__}
    answered = verdict.get("route") == "laya" and verdict.get("decision") is not None
    answer = verdict.get("decision") if answered else None
    return {"answer": answer, "confidence": verdict.get("confidence"), "escalate": not answered,
            "agrees": (answer is True if question == "cl_route" else answer == candidate) if answered else None,
            "source": verdict.get("source") or verdict.get("reason"), "ms": round((time.monotonic() - started) * 1000, 1)}


def select_memory(root, candidates):
    """Finite-choice advisory over opaque IDs; deterministic scope/lifecycle wins.

    No learned memory head or automatic outcome admission is claimed. A missing
    or uncertain local service preserves the caller's deterministic cue result.
    """
    from .laya_service import triage
    return triage(root, 'cue-memory', 'Select the most relevant cue match, or none.',
                  [row['id'] for row in candidates] + ['none'], context={'candidates': candidates},
                  path='memory.recall', timeout_s=.25)
