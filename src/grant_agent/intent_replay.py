"""Replay recorded multi-round work without a model or invented legacy scores.

Run on the PC with its normal NEYVIA_UI_STATE_ROOT:
python -m grant_agent.intent_replay --output docs/research/intent/T2.jsonl
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import best_so_far as versions
from .state_recovery import database_address


def _rows(path, query):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(database_address(path), uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(query)]


def replay(*, state_root=None):
    root = Path(state_root).resolve() if state_root else versions.runtime_root()
    store = versions.store_in(root) / "versions.sqlite3"
    saved_runs = _rows(store, "SELECT data FROM runs")
    saved_versions = _rows(store, "SELECT id,run,data FROM versions")
    entries = {v["id"]: json.loads(v["data"]) for v in saved_versions}
    measured, failures, pending = [], [], []
    for saved in saved_runs:
        run = json.loads(saved["data"])
        ids = run["versions"]
        if len(ids) < 2:
            continue
        if not run.get("deliveries"):
            pending.append(run["id"])
            continue  # A running task may still produce a better version.
        if not run["best"] or any(i not in entries for i in ids):
            failures.append({"runId": run["id"], "why": "Version history is incomplete."})
            continue
        def rank(version_id, brief=None):
            return versions.rank(entries[version_id], run["brief"] if brief is None else brief)
        regressed = 0
        for delivery in run.get("deliveries", []):
            chosen = delivery.get("version")
            if chosen not in entries:
                failures.append({"runId": run["id"], "why": "Delivery has no recorded version."})
                continue
            available = [i for i in ids if entries[i]["at"] <= delivery["at"]]
            # Only versions that existed at handover may be compared. Taste
            # decisions are replayed from receipts, never called again here.
            worse = any(rank(i, delivery.get("brief")) > rank(chosen, delivery.get("brief")) for i in available)
            if not worse:
                worse = any(p["by"] == "taste" and chosen in {p["a"], p["b"]} and p["winner"] != chosen
                            and p["winner"] in available and p["at"] <= delivery["at"] for p in run.get("pairs", []))
            regressed += bool(worse)
        last = run["deliveries"][-1]
        completed_ids = [i for i in ids if entries[i]["at"] <= last["at"]]
        if last["version"] not in completed_ids:
            failures.append({"runId": run["id"], "why": "The final delivery has no available version."})
            continue
        best = last["best"] if last.get("best") in completed_ids else last["version"]
        measured.append({"runId": run["id"], "rounds": len(completed_ids), "bestRound": completed_ids.index(best) + 1,
            "roundsAfterBest": len(completed_ids) - completed_ids.index(best) - 1, "deliveries": len(run.get("deliveries", [])),
            "worseDeliveries": regressed, "bestVersion": best,
            "pauseModelCalls": sum(p.get("modelCalls", 0) for p in run.get("pauses", []))})
    legacy = []
    receipts = root / ".agent_control/turn-loop/receipts.jsonl"
    if receipts.is_file():
        for line in receipts.read_bytes().splitlines():
            try:
                receipt = json.loads(line)
                if not isinstance(receipt, dict):
                    raise ValueError
            except ValueError:
                failures.append({"source": str(receipts), "why": "Malformed receipt row."})
                continue
            if len(receipt.get("rounds", [])) > 1 and not any(r["runId"] == receipt.get("runId") for r in measured):
                legacy.append({"runId": receipt.get("runId"), "source": "turn-loop", "rounds": len(receipt["rounds"]),
                               "why": "No immutable artifacts or comparable brief/findings were recorded."})
    from .trajectory_judge.store import recorded_runs
    for run in recorded_runs(root):
        if len(run["entries"]) > 1 and not any(r["runId"] == run["runId"] for r in measured):
            legacy.append({"runId": run["runId"], "source": "trajectory_judge", "checkpoints": len(run["entries"]),
                           "why": "Judge checkpoints are observations, not artifact versions or rounds."})
    task_path = root / ".agent_control/task-loop/loop.sqlite3"
    legacy_tasks = _rows(task_path, "SELECT id FROM runs WHERE finished_at IS NOT NULL")
    # Older task-loop stores only the final answer; overwritten rounds cannot
    # be recovered from a status or a judge's opinion.
    uncovered_tasks = [r["id"] for r in legacy_tasks if not any(json.loads(s["data"])["id"] == "task:" + r["id"] for s in saved_runs)]
    return {"metricId": "pause-wasted-rounds", "runs": measured, "sampleSize": len(measured),
        "roundsAfterBest": sum(r["roundsAfterBest"] for r in measured),
        "worseDeliveries": sum(r["worseDeliveries"] for r in measured),
        "deliveries": sum(r["deliveries"] for r in measured), "unmeasurable": legacy,
        "legacyTasksWithoutVersions": len(uncovered_tasks), "unfinishedRuns": pending, "failures": failures,
        "sources": ["intent-versions", "turn-loop receipts", "trajectory_judge ledger", "task-loop store"]}


def result_row(result, *, tag="runtime", evidence_status="runtime-records", seconds=0):
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    ci = {"method": "not-estimable", "reason": "Descriptive replay of retained runs; no population inference."}
    return {"schema": "neyvia.efficiency-result.v1", "id": "pause-wasted-rounds-" + today + "-" + tag,
        "metric_id": "pause-wasted-rounds", "date": datetime.now(timezone.utc).isoformat(),
        "study": "Best so far, stop rule and evidence-triggered pause", "evidence_status": evidence_status,
        "method": "Replay immutable version order, observed broken findings and brief passes; count rounds after the recorded best and compare each delivery with versions available at handover. Reuse recorded taste decisions; no model call. Legacy records without comparable artifacts are unmeasurable.",
        "sample_size": result["sampleSize"], "models": [], "cost": {"seconds": seconds, "modelCalls": 0, "costUsd": 0},
        "failures": result["failures"], "receipts": [],
        "metrics": [{"name": key, "value": result[key], "unit": "count", "ci": ci}
                    for key in ("roundsAfterBest", "worseDeliveries", "deliveries")],
        "replay": result,
        "limitations": ["Historical runs without saved facts cannot establish quality or a regression rate.",
                        "Container scripted tasks prove loop behavior, not the live acceptance rate."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tag", default="runtime")
    parser.add_argument("--evidence-status", default="runtime-records")
    args = parser.parse_args()
    started = time.perf_counter()
    result = replay(state_root=args.state_root)
    row = result_row(result, tag=args.tag, evidence_status=args.evidence_status, seconds=round(time.perf_counter() - started, 4))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
