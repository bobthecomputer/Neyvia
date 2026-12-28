"""Versioned typed decisions and an injectable T20 hook; no app dependencies.

Two identical copies exist, because the service also runs without the app: ``tools/laya/laya_system1/contracts.py``
and ``src/grant_agent/laya_client/contracts.py``. ``tests/test_laya_memory.py`` keeps them equal.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
import urllib.request
from pathlib import Path

# Loopback LAYA calls never go through a system proxy: Windows proxy auto-detection made every
# 127.0.0.1 request take ~1.8 s (15 Oct), which the .25 s hot-path health check read as 'unavailable'.
_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                      allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8", "surrogatepass")).hexdigest()  # a text cut inside an emoji counts too


def labels(question):
    kind = question.get("type")
    criteria = question.get("criteria")
    if kind == "noul":
        return ["false", "true"]
    if kind == "choice" and isinstance(criteria, dict) and len(criteria) >= 2:
        return list(criteria)
    if kind == "score" and isinstance(criteria, list) and len(criteria) >= 2:
        return [str(i) for i in range(len(criteria))]
    raise ValueError("question requires noul, choice criteria mapping, or score criteria list")


def blank(value):
    """Nothing was observed: absent, false, zero, blank text or an empty collection."""
    return value is None or value is False or value == 0 or isinstance(value, str) and not value.strip() \
        or isinstance(value, (list, dict)) and not value


RULES = 2  # raise it when a comparison below changes its meaning: patterns learned under the old one stop matching


def folded(text):
    """One spelling for equal text: composed accents, no case."""
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", text).casefold())


def transfer_signature(question, state):
    """Explicit question-scoped abstractions; missing inputs never match memory."""
    spec = question.get("transfer_features")
    if spec is None:
        return None
    if not isinstance(spec, dict) or not 1 <= len(spec) <= 32:
        raise ValueError("transfer_features requires 1 to 32 named feature definitions")
    for name, feature in spec.items():
        if not isinstance(feature, dict):
            raise ValueError("transfer feature requires a definition object")
        if set(feature) != {"path", "op"}:
            raise ValueError("transfer feature requires path and op")
        path, op = feature["path"], feature["op"]
        if not isinstance(path, list) or not 1 <= len(path) <= 16 or any(not isinstance(k, str) for k in path):
            raise ValueError("transfer path requires 1 to 16 object keys")
        if op not in {"exact", "nonempty", "nonempty_each"}:
            raise ValueError("unknown transfer feature operation")
    result = {}
    for name, feature in spec.items():
        path, op = feature["path"], feature["op"]
        value = state
        for key in path:
            if not isinstance(value, dict) or key not in value:
                return None
            value = value[key]
        if value is None and op == "exact":
            return None
        if op == "nonempty_each":
            if not isinstance(value, dict) or not value:
                return None
            value = {key: not blank(item) for key, item in value.items()}
        elif op == "nonempty":
            value = not blank(value)
        result[name] = value
    # The rules and the definition belong to the pattern: equal values made by another rule mean something else.
    return digest({"rules": RULES, "features": spec, "values": result})


def validate_questions(questions):
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a nonempty object")
    for qid, question in questions.items():
        if not isinstance(qid, str) or not isinstance(question, dict):
            raise ValueError("each question must have a string ID and object definition")
        if not isinstance(question.get("instructions"), str) or not question["instructions"].strip():
            raise ValueError("question instructions must be nonempty")
        labels(question)
        for name in ("replay_requires", "abstract_answers", "identified_by"):
            listed = question.get(name)
            if listed is not None and (not isinstance(listed, list) or any(not isinstance(v, str) for v in listed)):
                raise ValueError(name + " must be a list of names")
        if not isinstance(question.get("replay", True), bool):
            raise ValueError("replay must be true or false")
        if set(question.get("abstract_answers") or []) - set(labels(question)):
            raise ValueError("abstract_answers must name existing options")
        # Validate the feature specification independently of state availability.
        if "transfer_features" in question:
            transfer_signature(question, {})
    return questions


def probabilities(answer, question):
    keys = labels(question)
    if question["type"] == "noul":
        p = float(answer["noul"])
        return {"false": 1.0 - p, "true": p}
    probs = answer["probabilities"]
    return {key: float(probs[key]) for key in keys}


def native_answer(question, probs):
    kind = question["type"]
    best = max(probs, key=probs.get)
    result = {"type": kind, "probabilities": probs}
    if kind == "noul":
        result["noul"] = probs["true"]
    else:
        result["choice" if kind == "choice" else "score"] = (
            best if kind == "choice" else sum(int(key) * p for key, p in probs.items()))
    return result


class QuestionSets:
    def __init__(self, directory=None):
        self.sets = {}
        if directory:
            for path in sorted(Path(directory).glob("*.json")):
                self.register(json.loads(path.read_text(encoding="utf-8")))

    def register(self, spec, *, replace=False):
        validate_questions(spec.get("questions"))
        if not isinstance(spec.get("id"), str) or not isinstance(spec.get("version"), int):
            raise ValueError("question set requires id and integer version")
        key = f"{spec['id']}@{spec['version']}"
        sha = digest(spec)
        if key in self.sets and self.sets[key]["hash"] != sha and not replace:
            raise ValueError("question set version is immutable; increment version")
        self.sets[key] = {"hash": sha, "spec": spec}
        return {"set": key, "hash": sha}

    def resolve(self, request):
        if not request.get("set"):
            return validate_questions(request.get("questions")), "ad-hoc"
        entry = self.sets[request["set"]]
        available = entry["spec"]["questions"]
        selected = request.get("questions") or list(available)
        if not isinstance(selected, list):
            raise ValueError("registered set questions must be a list of IDs")
        return validate_questions({key: available[key] for key in selected}), entry["hash"]


class T20Hook:
    """Callable installed by T20 only. Reject stale observations before inference."""
    def __init__(self, endpoint="http://127.0.0.1:8796", max_age_ms=5000,
                 timeout_s=30, transport=None):
        self.endpoint = endpoint.rstrip("/")
        self.max_age_ms = max_age_ms
        self.timeout_s = timeout_s
        self.transport = transport or self._post

    def _post(self, payload):
        request = urllib.request.Request(self.endpoint + "/v1/decide",
                                         canonical(payload).encode(),
                                         {"Content-Type": "application/json"})
        with _LOOPBACK.open(request, timeout=self.timeout_s) as response:
            return json.load(response)

    def __call__(self, call):
        if not isinstance(call.get("tabId"), (str, int)) or isinstance(call.get("tabId"), bool) or call["tabId"] == "":
            raise ValueError("hook requires a tabId")
        state = call.get("observed")
        if not isinstance(state, dict) or state.get("revision") is None:
            raise ValueError("observed CL-State requires revision")
        observed_at = state.get("observed_at_ms")
        if not isinstance(observed_at, (float, int)):
            raise ValueError("observed CL-State requires observed_at_ms epoch timestamp")
        age = time.time() * 1000 - observed_at
        if age < -1000 or age > self.max_age_ms:
            raise ValueError("observed CL-State is stale or has a future timestamp")
        question = call.get("question")
        if isinstance(question, str):
            payload = {"set": call.get("set") or "neyvia.cl-state@1", "questions": [question]}
        elif isinstance(question, dict):
            payload = {"questions": {"decision": question}}
        else:
            raise ValueError("hook question must be a registered ID or typed question")
        payload.update(state=state, client="t20-laya-hook",
                       scope={"domain": "CL-State"})  # no tabId: learned memory must apply across tabs
        response = self.transport(payload)
        response["observation"] = {"revision": state["revision"],
                                   "digest": digest(state), "age_ms": age}
        return response
