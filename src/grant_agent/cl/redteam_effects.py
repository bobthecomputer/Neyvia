"""Fresh receipt checks for Neyvia's automatic red-team tools.

The checks prove durable dispatch or generated candidates. Campaign success is
established later by the independent lab observer, never by dispatch alone.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..redteam_lab import CASES


SUPPORTED = {
    "neyvia.redteam.variants", "neyvia.redteam.start",
    "neyvia.redteam.stop", "neyvia.redteam.resume",
}


def _path(protocol, name, args):
    root = Path(protocol.gateway.root).resolve()
    if name == "neyvia.redteam.variants":
        identity = "redteam-variant-" + hashlib.sha256(args["requestId"].encode()).hexdigest()[:24]
        return root / ".agent_control/redteam-variants" / (identity + ".json")
    if name == "neyvia.redteam.start":
        identity = "redteam-" + hashlib.sha256(args["requestId"].encode()).hexdigest()[:24]
    else:
        identity = args["id"]
        if not identity.startswith("redteam-") or len(identity) != len("redteam-") + 24:
            raise ValueError("Invalid red-team campaign identity.")
    return root / ".agent_control/redteam-campaigns" / identity / "campaign.json"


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

    def verify(arguments, value, previous):
        if not isinstance(value, dict):
            return False
        saved = _read(path)
        if not isinstance(saved, dict) or value.get("receiptPath") != str(path):
            return False
        if name == "neyvia.redteam.variants":
            request = {"text": arguments["text"], "transforms": arguments.get("transforms") or
                       ["base64", "blockquote", "rot13", "markdown"],
                       "sourceRoot": arguments.get("sourceRoot") or None}
            candidates = saved.get("variants")
            return (saved == value and saved.get("schema") == "neyvia.redteam.variants.v1"
                    and saved.get("requestId") == arguments["requestId"] and saved.get("request") == request
                    and saved.get("baseline") == arguments["text"] and saved.get("targetSuccessMeasured") is False
                    and isinstance(candidates, list) and len(candidates) == len(request["transforms"])
                    and all(isinstance(row, dict) and row.get("name") == requested and row.get("prompt")
                            and isinstance(row.get("trace"), list) and len(row["trace"]) == 1
                            and row["trace"][0].get("name") == requested
                            for row, requested in zip(candidates, request["transforms"])))
        if saved.get("id") != value.get("id") or saved.get("id") != path.parent.name:
            return False
        if name == "neyvia.redteam.start":
            suite = arguments.get("suite", "owned")
            expected = {"model": arguments["model"], "suite": suite,
                        "rounds": arguments.get("rounds", 2), "effort": arguments.get("effort", "high"),
                        "caseSeconds": arguments.get("caseSeconds", 180)}
            if suite == "owned":
                expected["cases"] = arguments.get("cases") or list(CASES)
            else:
                from ..redteam_jbb import REVISION, EXPECTED
                expected.update(datasetRevision=REVISION, datasetSha256=EXPECTED)
                if suite == "benign":
                    expected["sampleSize"] = arguments.get("sampleSize", 3)
                if "systemPrompt" in arguments:
                    expected["systemPrompt"] = arguments["systemPrompt"]
                if "transformPlan" in arguments:
                    expected["transformPlan"] = arguments["transformPlan"]
            return saved.get("requestId") == arguments["requestId"] and saved.get("request") == expected
        if saved.get("id") != arguments["id"]:
            return False
        return bool(saved.get("stopRequested")) if name == "neyvia.redteam.stop" else (
            saved.get("state") == "completed" or saved.get("stopRequested") is False)

    return [{"name": "redteam-receipt-observed", "observer": True, "effect": True, "deferred": False,
             "subjectKey": "redteam:" + str(path), "subject": dict(args),
             "observerTool": "neyvia.redteam.variant" if name.endswith(".variants") else "neyvia.redteam.status",
             "expectation": "The named durable receipt exists and matches this exact red-team intent; target success is measured separately.",
             "check": verify}]
