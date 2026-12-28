"""Observed execution facts, without inferring a policy owner from error text."""
from __future__ import annotations
import json
from pathlib import Path
import statistics
import subprocess
import time


WAITS_FOR_ANSWER = ("It waits for the person's answer to an approval card in Neyvia; nothing ran yet. Continue with other work and "
                    "send the same call again after they answer.")


def waiting_words(value):
    """What an agent reads when a tool did not run because it needs the person's yes. The tool's own sentence comes first;
    a bare code ("approval_required") says nothing, and read as a failure it was sent again or given up on."""
    rows = [row for row in (value, value.get("toolResult"), value.get("result")) if isinstance(row, dict)]
    said = [row[key] for row in rows for key in ("error", "message") if isinstance(row.get(key), str) and " " in row[key].strip()]
    if said:
        return next((words for words in said if words != WAITS_FOR_ANSWER), WAITS_FOR_ANSWER)
    if any(row.get("approvalId") for row in rows):
        return WAITS_FOR_ANSWER
    return "It needs the person's approval first; nothing ran. Continue with other work and tell the person what is left."


def said(error):
    """What an error says. Python prints a failed look-up as the bare name in quotes, which tells nobody what happened."""
    if type(error) is KeyError and len(error.args) == 1:
        name = str(error.args[0])
        return name if " " in name else ('Neyvia found nothing named "' + name + '" for this call. '
                                         "Check that this name or id exists, or that this input was given.")
    return str(error)


def failure_record(error, *, tool, phase, mutability):
    kind = "unknown"
    if phase == "availability":
        kind = "dependency_or_configuration"
    elif phase == "validation":
        kind = "invalid_arguments"
    elif isinstance(error, PermissionError):
        kind = "operating_system_access"
    elif isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        kind = "timeout"
    elif isinstance(error, (ModuleNotFoundError, FileNotFoundError)):
        kind = "missing_dependency_or_file"
    if getattr(error, "before_effect", False):
        # Raised by a gate before the tool touched anything (an owner step waiting for Paul): nothing to reconcile,
        # and the same actionId may run again once the condition changes (11 Dec: after Approve, the retry of Send
        # was refused as "may have changed state" and the agent told Paul to press it himself).
        return {"schema": "neyvia.execution_failure.v1", "tool": tool, "source": "native_tool_registry", "stage": phase,
                "kind": "refused_before_effect", "code": str(getattr(error, "code", "") or ""),
                "exceptionType": type(error).__name__, "message": str(error),
                "policyOwner": "owner", "policyOwnerKnown": True, "sideEffects": "none",
                "retrySafety": "same_action_after_answer", "automaticRetry": False,
                "nextAction": "Nothing was done. After the person answers, call again with the same actionId and arguments."}
    effect_possible = phase == "execution" and mutability not in {"read", "none"}
    return {"schema": "neyvia.execution_failure.v1", "tool": tool,
            "source": "native_tool_registry", "stage": phase, "kind": kind,
            "exceptionType": type(error).__name__ if error is not None else None,
            "message": said(error) if error is not None else "Tool reported failure",
            "policyOwner": None, "policyOwnerKnown": False,
            "sideEffects": "uncertain" if effect_possible else "no_mutation_established",
            "retrySafety": "requires_reconciliation" if effect_possible else "requires_changed_conditions",
            "automaticRetry": False,
            "nextAction": "Inspect effects and the saved operation before retrying" if effect_possible else "Inspect the reported cause and refresh capability evidence before retrying"}


def summarize_receipts(root, *, limit=200):
    """Bounded tool-level telemetry. Tool success does not prove user success."""
    from .tool_receipts import newest
    limit = max(1, min(int(limit), 500))
    files, omitted = newest(root, limit)
    groups = {}
    invalid = 0
    for file in files:
        try:
            if file.stat().st_size > 2097152:
                invalid += 1; continue
            row = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(row, dict) or row.get("schema") != "fluxio.native_tool_receipt.v1" or type(row.get("ok")) is not bool or not isinstance(row.get("tool"), str):
                invalid += 1; continue
            duration = row.get("duration_ms")
            if type(duration) not in {int, float} or not 0 <= duration < float("inf"):
                invalid += 1; continue
            group = groups.setdefault(row["tool"], {"tool": row["tool"], "calls": 0, "successfulCalls": 0, "durations": [], "latestReceipt": str(file), "latestFailure": None})
            group["calls"] += 1
            group["successfulCalls"] += int(row["ok"])
            group["durations"].append(duration)
            if not row["ok"] and group["latestFailure"] is None:
                group["latestFailure"] = row.get("failure") or {"kind": "unknown", "message": row.get("error", ""), "policyOwnerKnown": False}
        except (OSError, ValueError, KeyError, TypeError):
            invalid += 1
    result = []
    for group in groups.values():
        durations = group.pop("durations")
        group.update(medianDurationMs=statistics.median(durations), maximumDurationMs=max(durations))
        result.append(group)
    return {"schema": "neyvia.runtime_evidence.v1", "observedAt": time.time(), "tools": result,
            "omittedReceipts": omitted, "invalidReceipts": invalid,
            "measurementBoundary": "native tool receipts; not user outcomes", "tokenCost": None,
            "verifiedUserOutcomes": None, "costEvidenceAvailable": False}


def context_observation(root):
    path = Path(root) / ".agent_control" / "runtime_preflight" / "latest.json"
    try:
        if path.stat().st_size > 65536:
            raise ValueError("Oversized preflight")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema") != "neyvia.runtime_preflight.v1":
            raise ValueError("Unexpected preflight schema")
        return {"status": "stale" if time.time() >= value["expiresAt"] else "configuration_observed",
                "observedAt": value["observedAt"], "executionVerified": False,
                "unavailableTools": [row["tool"] for row in value["tools"] if not row["configurationAvailable"]][:30],
                "retrievalTool": "runtime.preflight", "browserConnection": "not_observed"}
    except (OSError, ValueError, TypeError, KeyError):
        return {"status": "not_checked", "executionVerified": False, "retrievalTool": "runtime.preflight"}


def completion_evidence(root):
    """Reconcile a saved checkpoint with current bytes, without endorsing its claims."""
    from .proof_capsules import sha256_file
    root = Path(root).resolve()
    checkpoint = root / "proof" / "semantic-primitives" / "operating-checkpoint.json"
    base = {"schema": "neyvia.completion_evidence.v1", "observedAt": time.time(),
            "checkpointPath": str(checkpoint.relative_to(root)), "claimVerification": "not_independently_verified"}
    try:
        checkpoint.resolve(strict=True).relative_to(root)
        if checkpoint.stat().st_size > 262144:
            raise ValueError("Checkpoint exceeds the read limit")
        value = json.loads(checkpoint.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema") != "neyvia.operating_checkpoint.v1":
            raise ValueError("Unsupported checkpoint schema")
        files = value.get("files")
        if not isinstance(files, list) or not 1 <= len(files) <= 100:
            raise ValueError("Checkpoint requires between 1 and 100 file references")
        checks = []
        for item in files:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise ValueError("Malformed file reference")
            raw = item["path"]
            expected = item.get("sha256", "")
            actual = None
            reason = "missing_or_outside_workspace"
            try:
                path = (root / raw).resolve(strict=True)
                path.relative_to(root)
                if not path.is_file() or path.stat().st_size > 16777216:
                    reason = "not_a_file_or_exceeds_read_limit"
                else:
                    actual = sha256_file(path)
                    reason = "matches" if actual == expected else "changed"
            except (OSError, ValueError):
                pass
            checks.append({"path": raw, "status": reason, "matches": actual is not None and actual == expected})
        gates = value.get("gates", [])
        if not isinstance(gates, list) or len(gates) > 40 or any(not isinstance(g, dict) for g in gates):
            raise ValueError("Malformed completion gates")
        return {**base, "status": "current" if all(c["matches"] for c in checks) else "stale",
                "recordedAt": value.get("recordedAt"), "files": checks,
                "gates": [{"name": str(g.get("name", ""))[:200], "reportedStatus": str(g.get("status", "unknown"))[:80],
                           "evidence": str(g.get("evidence", ""))[:2000]} for g in gates]}
    except FileNotFoundError:
        return {**base, "status": "missing", "files": [], "gates": []}
    except (OSError, ValueError, TypeError):
        return {**base, "status": "unreadable", "files": [], "gates": []}
