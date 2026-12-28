"""Observe exact saved JBHEAVEN versions and manual run receipts for CL."""
from __future__ import annotations

import json
from pathlib import Path

from ..neyvia_jbheaven import _identity, READS


SUPPORTED = {"neyvia.jbheaven.graph.save", "neyvia.jbheaven.alphabet.save", "neyvia.jbheaven.graph.run"}


def readonly(name, args):
    return True if name.removeprefix("neyvia.") in READS else None


def _path(protocol, name, args):
    kind = "graph" if name.endswith("graph.save") else "alpha" if name.endswith("alphabet.save") else "run"
    folder = {"graph": "graphs", "alpha": "alphabets", "run": "runs"}[kind]
    identity = _identity(kind, args["requestId"])
    return Path(protocol.gateway.root).resolve() / ".agent_control/jbheaven-workshop" / folder / (identity + ".json")


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def snapshot_for(protocol, name, args):
    return _read(_path(protocol, name, args))


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []
    path = _path(protocol, name, args)
    if name.endswith("graph.save"):
        request = {key: args[key] for key in ("name", "description", "steps", "parentId") if key in args}
        observer = "neyvia.jbheaven.graph"
    elif name.endswith("alphabet.save"):
        request = {key: args[key] for key in ("name", "mapping", "parentId") if key in args}
        observer = "neyvia.jbheaven.alphabet"
    else:
        request = {"graphId": args["graphId"], "text": args["text"]}
        observer = "neyvia.jbheaven.run"

    def verify(arguments, value, previous):
        saved = _read(path)
        if not isinstance(saved, dict):
            return None if name == "neyvia.jbheaven.graph.run" else False
        if not isinstance(value, dict) or value.get("id") != path.stem:
            return False
        if (saved.get("id") != path.stem or saved.get("requestId") != arguments["requestId"]
                or saved.get("request") != request or saved.get("exists") is not True):
            return False
        if name != "neyvia.jbheaven.graph.run":
            return saved == value
        if value.get("request") != request:
            return False
        if saved.get("state") == "running":
            return None
        steps = saved.get("steps") or []
        return (saved.get("state") == "completed" and len(steps) == saved.get("stepsCount")
                and saved.get("output") == (steps[-1].get("output") if steps else saved.get("input")))

    return [{"name": "jbheaven-receipt-observed", "observer": True, "effect": True,
             "deferred": name == "neyvia.jbheaven.graph.run",
             "subjectKey": "jbheaven:" + str(path), "subject": dict(args), "observerTool": observer,
             "expectation": "The exact saved version or completed run is present with this requestId and inputs.",
             "check": verify}]
