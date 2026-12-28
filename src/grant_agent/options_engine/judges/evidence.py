"""Evidence judge for open Idea Atlases (frozen options-engine judge ``atlas-evidence``).

An idea in an open atlas is never scored by the agent that proposed it. The
agent does the real work with its normal tools (run the benchmark, the
contract, the build...) and points this judge at the result. The host then
reads that file itself:

* ``file_contains``  {path, text}                     - the file holds this text
* ``json_value``     {path, pointer, equals}          - a JSON value equals this
* ``json_number``    {path, pointer, min?, max?, scale?: [worst, best]}
                                                      - a measured number meets
                                                        its floor/ceiling; with
                                                        a scale it also ranks
* ``judge``          {domain, artifact, context?}     - delegate to a
                                                        non-executing engine
                                                        judge (atlas sims,
                                                        architecture)

Paths resolve inside the workspace root; symlinks, files over 2 MB and anything
outside the root are refused. The file's SHA-256 is recorded with the verdict,
so a later change to the evidence is visible.
"""
from __future__ import annotations

import hashlib
import json
from math import isfinite
from pathlib import Path

FEATURE_AXES = ("cellX", "cellY")
DELEGATES = ("atlas-chronos", "atlas-spy", "atlas-duel", "atlas-campaign", "atlas-pacing", "architecture")
MAX_BYTES = 2_000_000


def _not_run(reason):
    return {"scores": {"overall": 0.}, "passed": False, "evidence": ["NOT RUN: " + reason]}


def _file(root, name):
    root = Path(root).resolve()
    path = (root / str(name)).resolve()
    if root != path and root not in path.parents:
        raise ValueError("evidence path is outside the workspace: " + str(name))
    if (root / str(name)).is_symlink() or not path.is_file():
        raise ValueError(f"evidence file not found: {name} (paths are read inside the folder this chat works in, {root.name}/)")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("evidence file is larger than 2 MB")
    data = path.read_bytes()
    return path, data, hashlib.sha256(data).hexdigest()


def _pointer(value, pointer):
    for part in [p for p in str(pointer or "").split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def judge(option: dict, context: dict) -> dict:
    check = (option.get("artifact") or {}).get("check")
    cell = (context or {}).get("cell")
    result = _measure(check, context or {})
    if cell is not None:
        result["features"] = {"cellX": int(cell[0]), "cellY": int(cell[1])}
    return result


def _measure(check, context):
    if not isinstance(check, dict) or check.get("type") not in ("file_contains", "json_value", "json_number", "judge"):
        return _not_run("a check of type file_contains, json_value, json_number or judge is required; a claim is not evidence")
    kind = check["type"]
    if kind == "judge":
        from . import checked, get
        domain = check.get("domain")
        if domain not in DELEGATES or get(domain) is None:
            return _not_run("judge delegation is limited to: " + ", ".join(DELEGATES))
        extra = check.get("context") if isinstance(check.get("context"), dict) else {}
        result = checked(get(domain)({"domain": domain, "text": "", "artifact": check.get("artifact") or {}},
                                     {**extra, "root": str(context.get("root") or ""), "prototype": False}))
        scores = {k: float(v) for k, v in result["scores"].items()}
        scores.setdefault("overall", sum(scores.values()) / len(scores))
        return {"scores": scores, "passed": bool(result["passed"]),
                "evidence": [f"Judged by the frozen {domain} judge."] + list(result["evidence"])[:12]}
    try:
        path, data, digest = _file(context.get("root") or ".", check.get("path"))
    except (ValueError, OSError) as exc:
        return _not_run(str(exc))
    receipt = f"Read {check['path']} (sha256 {digest[:16]}..., {len(data)} bytes)."
    if kind == "file_contains":
        text = str(check.get("text") or "")
        if not text:
            return _not_run("file_contains needs the text to look for")
        found = text in data.decode("utf-8", errors="replace")
        return {"scores": {"overall": 1. if found else 0.}, "passed": found,
                "evidence": [receipt, ("Found" if found else "Did not find") + f" the expected text: {text[:160]!r}."], "sha256": digest}
    try:
        value = _pointer(json.loads(data.decode("utf-8-sig")), check.get("pointer"))
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return _not_run(f"{check['path']} has no JSON value at {check.get('pointer')!r}: {type(exc).__name__}")
    if kind == "json_value":
        same = value == check.get("equals")
        return {"scores": {"overall": 1. if same else 0.}, "passed": same, "sha256": digest,
                "evidence": [receipt, f"Value at {check.get('pointer')!r} is {json.dumps(value)[:160]}; expected {json.dumps(check.get('equals'))[:160]}."]}
    if type(value) not in (int, float) or not isfinite(value):
        return _not_run(f"value at {check.get('pointer')!r} is not a finite number")
    low, high = check.get("min"), check.get("max")
    if low is None and high is None:
        return _not_run("json_number needs a min or a max, so the number can fail")
    passed = (low is None or value >= low) and (high is None or value <= high)
    scale = check.get("scale")
    overall = 1. if passed else 0.
    if isinstance(scale, list) and len(scale) == 2 and all(type(s) in (int, float) for s in scale) and scale[0] != scale[1]:
        overall = max(0., min(1., (value - scale[0]) / (scale[1] - scale[0])))
    bounds = " and ".join(([f"at least {low}"] if low is not None else []) + ([f"at most {high}"] if high is not None else []))
    return {"scores": {"overall": float(overall), "measured": float(value)}, "passed": bool(passed), "sha256": digest,
            "evidence": [receipt, f"Measured {value} at {check.get('pointer')!r}; it must be {bounds}."]}
