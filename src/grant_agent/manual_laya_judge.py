"""LAYA answers a CL manual judge declared ``kind: "laya"``; the owner decides whenever LAYA abstains.

The manual runner asks this at a laya judge before it stops for a person. A judge may name ``verdict``, a saved
result path (``<save>.<path>``) where an earlier step's tool already recorded a LAYA verdict for exactly this
judgement (artifact.publish records one on a changed output): that verdict is used and LAYA is not asked twice.
Otherwise LAYA is asked once through ``laya_service.triage`` with the judge's question and options and the run's
inputs and saved results as context. Only a valid answer (route "laya", one of the options) that names a confidence
of at least 0.95 decides, whether recorded or asked now, and a recorded one only for the judge it was given to.
Everything else stops at the judge for the owner with the reason recorded.
"""
from __future__ import annotations

import time

from .laya_hooks import GATE

TASK = "manual-judge"
_CONTEXT_CHARS = 12000


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _bounded(value):
    from .manual_compiler import canonical, digest
    text = canonical(value)
    if len(text) <= _CONTEXT_CHARS:
        return value
    return {"truncated": True, "sha256": digest(value), "head": text[:_CONTEXT_CHARS]}


def _at(results, path):
    value = results
    for part in str(path).split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def _confidence(value):
    return round(float(value), 4) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _sure(verdict):
    """On the number as it was given: rounded to four digits, 0.94996 would pass."""
    return _confidence(verdict.get("confidence")) is not None and GATE <= verdict["confidence"] <= 1


def answer(root, manual_id, chapter, name, judge, saved, *, triage=None) -> dict:
    """{judge, by:"laya", decision: option|None, route, confidence, reason, source, at} for this judge in this run."""
    options = list(judge["options"])
    base = {"judge": name, "by": "laya", "decision": None, "at": _now()}
    path = judge.get("verdict")
    if path:
        recorded = _at(saved.get("results") or {}, path)
        if isinstance(recorded, dict) and recorded.get("by") == "laya":
            option, route, confidence = recorded.get("option"), recorded.get("route") or "escalate", _confidence(recorded.get("confidence"))
            base = {**base, "source": "recorded:" + path, "confidence": confidence}
            if recorded.get("judge") != name:
                return {**base, "route": "escalate", "reason": "The recorded verdict belongs to another judge; held for the owner"}
            if route == "laya" and option in options and _sure(recorded):
                return {**base, "decision": option, "route": route, "reason": "LAYA's recorded verdict decided " + option}
            if route == "laya":
                return {**base, "route": "escalate", "reason": f"LAYA's recorded verdict names no valid option with a confidence of at least {GATE}; held for the owner"}
            return {**base, "route": route, "reason": "LAYA held this for the owner when it was recorded: " + str(recorded.get("reason") or route)[:300]}
    context = {"manual": manual_id, "chapter": chapter, "constraints": judge.get("constraints", ""),
               "inputs": _bounded(saved.get("inputs") or {}), "results": _bounded(saved.get("results") or {})}
    try:
        if triage is None:
            from .laya_service import triage
        reply = triage(root, TASK, judge["question"], options, context=context, path="manual.judge:" + manual_id + "/" + name,
                       whole_case=True)  # a value too long to show is still named by its checksum
    except Exception as exc:  # noqa: BLE001 - LAYA never breaks a run; it just doesn't decide
        reply = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
    route, decision, confidence = reply.get("route") or "unavailable", reply.get("decision"), _confidence(reply.get("confidence"))
    if route == "laya" and decision in options and _sure(reply):
        return {**base, "decision": decision, "route": route, "confidence": confidence, "source": "asked",
                "reason": f"LAYA decided {decision} with confidence {confidence}"}
    why = ("LAYA did not answer: " + str(reply.get("reason") or "it is not available")[:300] if route == "unavailable" else
           "LAYA was not confident (" + route + ")")
    return {**base, "route": "escalate" if route == "laya" else route, "confidence": confidence, "source": "asked",
            "reason": why + "; held for the owner"}
