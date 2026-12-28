"""One live pairwise taste entry point, proven separately for each medium."""
from __future__ import annotations

from functools import lru_cache
import json
import math

from . import taste_memory as memory
from .taste_judge import _train


def _delta(a, b):
    left, right = memory.measured(a), memory.measured(b)
    return {key: left[key] - right[key] for key in left.keys() & right.keys()}


def _pairs(rows):
    for row in rows:
        for rejected in row["rejected"]:
            delta = _delta(row["chosen"], rejected)
            if delta:
                yield delta, row.get("learningWeight", 1) / max(1, len(row["rejected"]))


@lru_cache(maxsize=24)
def _fit(encoded):
    rows = json.loads(encoded)
    pairs = list(_pairs(rows))
    axes = sorted({key for delta, _ in pairs for key in delta})
    scales = [math.sqrt(sum(delta.get(key, 0) ** 2 for delta, _ in pairs) / max(1, len(pairs))) or 1 for key in axes]
    observations = []
    for delta, weight in pairs:
        vector = [max(-5, min(5, delta.get(key, 0) / scale)) for key, scale in zip(axes, scales)]
        # Mirror to remove a left/right bias. Contrary picks get three votes.
        for _ in range(max(1, round(weight * 3))):
            observations.extend([(vector, 1), ([-v for v in vector], 0)])
    return {"axes": axes, "scales": scales, "weights": _train(observations) if observations else [],
            "events": len(rows)}


def _split(rows):
    held = [row for row in rows if row["heldBack"]]
    def version_key(version):
        content = {k: v for k, v in version.items() if k not in {'id', 'version', 'facts', 'wildCard', 'at'}}
        return memory.digest({'content': content, 'facts': memory.measured(version)})
    reserved = {tuple(sorted((version_key(row["chosen"]), version_key(other))))
                for row in held for other in row["rejected"]}
    training = [row for row in rows if not row["heldBack"] and
                not any(tuple(sorted((version_key(row["chosen"]), version_key(other)))) in reserved
                        for other in row["rejected"])]
    return training, held


def _predict(a, b, model):
    delta = _delta(a, b)
    if not delta or model["events"] < 8 or not model["weights"]:
        return {"better": "unsure", "why": "There are too few comparable measured picks."}
    contributions = {key: weight * max(-5, min(5, delta.get(key, 0) / scale))
                     for key, scale, weight in zip(model["axes"], model["scales"], model["weights"]) if key in delta}
    margin = sum(contributions.values())
    confidence = 1 / (1 + math.exp(-min(30, abs(margin))))
    if confidence < .68:
        return {"better": "unsure", "why": "The measured differences do not give a confident preference."}
    strongest = sorted(contributions, key=lambda key: abs(contributions[key]), reverse=True)[:2]
    side = "a" if margin > 0 else "b"
    labels = []
    for key in strongest:
        label = ('colour and layout' if key.startswith('pixels.') else 'word choice' if key.startswith('text.lexical.')
                 else next((part.replace('_', ' ') for part in reversed(key.split('.')) if not part.isdigit()), key))
        if label not in labels:
            labels.append(label)
    return {"better": side, "why": f"Version {side.upper()} better matches your past choices in {' and '.join(labels)}."}


def validation(kind, *, root=None):
    kind = memory.work_kind(kind)
    rows = memory.picks(kind, root=root)
    train, held = _split(rows)
    model = _fit(json.dumps(train, sort_keys=True))
    trials = []
    for row in held[-10:]:
        predictions = [_predict(row["chosen"], other, model)["better"] for other in row["rejected"]]
        trials.append({"id": row["id"], "right": bool(predictions) and all(p == "a" for p in predictions)})
    right = sum(row["right"] for row in trials)
    result = {"kind": kind, "picks": len(rows), "training": len(train), "heldBack": len(held),
              "right": right, "total": len(trials), "proven": len(rows) >= 30 and len(trials) == 10 and right >= 8,
              "trials": trials}
    memory.metric("taste-match", kind + "-" + str(len(rows)),
                  {"right": right, "total": len(trials), "picks": len(rows), "proven": result["proven"]},
                  root=root, method="Last ten immutable held-back normal-use events, absent from learning and retrieval; abstentions and missing facts count as misses.",
                  failures=[] if result["proven"] else ["Not proven; live judge stays unsure."])
    return result


def proven(kind):
    return validation(kind)["proven"]


def _sentence(value):
    import re
    return re.split(r'(?<=[.!?])\s+', " ".join(str(value or '').split()), maxsplit=1)[0][:400] or "No confident comparison is available."


def judge(a, b, brief=None, *, root=None, model_call=None):
    """Compare only; callers keep all options and Paul's explicit pick wins.

    judge itself is a judgement point. Ranking callers set judgementPoint=False
    so an option loop never makes a model call. At most one fallback invocation.
    """
    brief = brief or {}
    kind = memory.kind_of(a, brief)
    status = validation(kind, root=root)
    result = {"better": "unsure", "why": "Taste is not proven for this kind of work yet."}
    calls = 0
    if status["proven"]:
        training, _ = _split(memory.picks(kind, root=root))
        result = _predict(a, b, _fit(json.dumps(training, sort_keys=True)))
        if result["better"] == "unsure" and brief.get("judgementPoint", True):
            calls = 1
            result = _model_pair(a, b, brief, training, root=root, model_call=model_call)
    memory.remember_comparison(kind, a, b, result, root=root, model_calls=calls)
    return result


def _model_pair(a, b, brief, training, *, root=None, model_call=None):
    from .taste_fewshot import lexical_embedding, similarity
    from .creative_guard import guidance, distance
    query = lexical_embedding(json.dumps([brief, memory.measured(a), memory.measured(b)]))
    def relevance(row):
        measured_distance = distance(a, row['chosen'])
        lexical = similarity(query, lexical_embedding(json.dumps([memory.measured(row['chosen']), row['words']])))
        return (1 - measured_distance if measured_distance is not None else 0) + .1 * lexical
    past = sorted(training, key=relevance, reverse=True)[:4]
    lines = guidance("taste-pair")
    for side, version in (("a", a), ("b", b)):
        lines += [f"S taste.version {side} -- measured facts", "E " + json.dumps(memory.measured(version), ensure_ascii=False)]
    lines += ["S taste.brief -- task data", "E " + json.dumps(brief, ensure_ascii=False)]
    for row in past:
        lines += ["S taste.pick " + row["id"], "E " + json.dumps({"chosen": row["chosen"], "rejected": row["rejected"], "words": row["words"]}, ensure_ascii=False)]
    images = []
    for version in (a, b):
        screens = version.get("screens") or []
        images += [s["screenshot"] for s in screens if isinstance(s, dict) and s.get("screenshot")]
        if version.get("image"):
            images.append(version["image"])
    # No hidden media: the invocation receives both manifests, plus ordered images.
    lines += ["S taste.media -- A then B", "E " + json.dumps([a, b], ensure_ascii=False)]
    try:
        if model_call is None:
            from .design_coach import _codex_json
            import subprocess
            answer = _codex_json("\n".join(lines), images, subprocess.run)
        else:
            answer = model_call("\n".join(lines), images)
        side = str(answer.get("better", "unsure")).lower()
        return {"better": side if side in {"a", "b"} else "unsure", "why": _sentence(answer.get("why"))}
    except (OSError, ValueError, TypeError, KeyError):
        return {"better": "unsure", "why": "The pairwise comparison was unavailable."}
