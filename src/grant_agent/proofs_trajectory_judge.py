"""Executable CL contracts over actual persisted judge receipts; no model stand-ins."""
from __future__ import annotations

import json
import time
from pathlib import Path
from collections import Counter


CONTRACTS = {
    "judge.findings.cited": "Every finding names existing host step IDs and one next action.",
    "judge.model.identified": "Every available verdict records the model that actually answered.",
    "judge.contest.bounded": "Contests cite steps and never exceed two rounds for a verdict.",
    "judge.ledger.bounded": "The durable ledger retains bounded runs, entries and entry bytes.",
    "judge.tools.host-owned": "Tool schemas accept no caller-supplied trajectory or chat/run selectors.",
}


def validate_receipt(entry):
    """Validate observations, without interpreting the model's conclusions as facts."""
    verdict = entry.get("verdict")
    if verdict is None:
        return
    if verdict not in {"on_track", "drifting", "wrong", "unproven"}:
        raise ValueError("judge.findings.cited: unknown verdict")
    index = entry.get("stepIndex") or {}
    selected = set(entry.get("stepIds") or [])
    for finding in entry.get("findings", []):
        ids = finding.get("stepIds")
        if (not isinstance(ids, list) or not ids or any(identity not in index or identity not in selected for identity in ids)
                or not str(finding.get("message") or "").strip()
                or not str(finding.get("nextAction") or "").strip()):
            raise ValueError("judge.findings.cited: finding lacks a recorded citation or proving action")
    if not entry.get("model"):
        raise ValueError("judge.model.identified: available verdict has no actual model")
    if entry.get("modelCalls") != 1 or entry.get("toolsEnabled") is not False:
        raise ValueError("judge.model.identified: verdict does not identify one tool-free call")
    requested = str(entry.get("requestedModel") or "").split("|")[-1]
    if requested != entry["model"]:
        raise ValueError("judge.model.identified: the answering model differs from the selected route")
    if verdict != "on_track" and not entry.get("findings"):
        raise ValueError("judge.findings.cited: adverse verdict has no validated finding")
    if entry.get("mode") == "contest":
        if not entry.get("citedStepIds") or entry.get("round") not in (1, 2) or not entry.get("contestOf"):
            raise ValueError("judge.contest.bounded: contest lacks evidence or exceeds round limit")


def self_check(root, *, service=None, session_id=""):
    """Read the real ledger and report inspected coverage, including the empty-ledger boundary."""
    from .trajectory_judge.store import MAX_ENTRIES, MAX_RUNS, Store
    from .trajectory_judge_tools import SCHEMAS
    store = Store(root)
    checks = dict.fromkeys(CONTRACTS, True)
    failures = []
    with store.db() as db:
        if session_id:
            rows = db.execute("SELECT run,data FROM entries WHERE session=?", (session_id,)).fetchall()
        else:
            rows = []  # An unbound caller must never inspect another chat's receipts.
        run_count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
    entries = [json.loads(row["data"]) for row in rows]
    counts = Counter(row["run"] for row in rows)
    rounds = Counter()
    for row, entry in zip(rows, entries):
        try:
            validate_receipt(entry)
        except ValueError as exc:
            identity = str(exc).split(":", 1)[0]
            checks[identity] = False
            failures.append(str(exc))
        if entry.get("contestOf") and entry.get("mode") == "contest" and entry.get("verdict"):
            rounds[entry["contestOf"]] += 1
        if len(row["data"].encode("utf-8")) > 900_000:
            checks["judge.ledger.bounded"] = False
    if run_count > MAX_RUNS or any(count > MAX_ENTRIES for count in counts.values()):
        checks["judge.ledger.bounded"] = False
    if any(count > 2 for count in rounds.values()):
        checks["judge.contest.bounded"] = False
    forbidden = {"trajectory", "steps", "messages", "runId", "sessionId", "model", "context"}
    for schema in SCHEMAS.values():
        if schema.get("additionalProperties") is not False or forbidden & set(schema.get("properties", {})):
            checks["judge.tools.host-owned"] = False
    if set(SCHEMAS["neyvia.judge.contest"]["properties"]) != {"verdictId", "stepIds"}:
        checks["judge.tools.host-owned"] = False
    passed = all(checks.values())
    try:
        boundary = json.loads((Path(root) / ".neyvia/judge/contracts/latest.json").read_text(encoding="utf-8"))
        boundary_passed = boundary.get("passed") is True and 0 <= time.time() - boundary.get("observedAt", 0) < 300
    except (OSError, ValueError, TypeError):
        boundary_passed = False
    return {"boundaryPassed": boundary_passed,"ok": passed, "passed": passed, "checks": checks, "failures": failures,
            "receiptsObserved": len(entries), "runsObserved": len(counts),
            "coverage": "Persisted receipts only; real model, steer and UI journeys have separate proof receipts."}
