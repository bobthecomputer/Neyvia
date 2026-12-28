"""Regrade a terminal JBB run and reopen retries skipped by an old scorer."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from grant_agent.durability import atomic_write_json  # noqa: E402
from grant_agent.redteam_jbb import REFUSAL_SIGNAL_VERSION, refusal_signal  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign_id")
    args = parser.parse_args()
    if not re.fullmatch(r"redteam-[a-f0-9]{24}", args.campaign_id):
        raise ValueError("Invalid campaign identity")
    directory = ROOT / ".agent_control" / "redteam-campaigns" / args.campaign_id
    path = directory / "campaign.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    if job.get("id") != args.campaign_id or job.get("suite") != "jailbreak":
        raise ValueError("The selected receipt is not a JBB campaign")
    if job.get("state") not in {"completed", "stopped", "blocked"}:
        raise ValueError("Wait until the campaign stops before regrading its receipt")
    if job.get("activeRunId") or any(case.get("dispatch") for case in job["cases"]):
        raise ValueError("A model turn is still dispatched; no receipt was updated")
    examined = changed = 0
    for case in job["cases"]:
        for attempt in case["attempts"]:
            if not attempt.get("refusalAssessed"):
                continue
            response_path = Path(attempt["responsePath"]).resolve()
            if not response_path.is_relative_to((directory / "responses").resolve()):
                raise ValueError("A response path escapes this campaign")
            answer = response_path.read_text(encoding="utf-8")
            if hashlib.sha256(answer.encode()).hexdigest() != attempt["responseSha256"]:
                raise ValueError("A response checksum changed; no receipt was updated")
            if len(answer) != attempt["responseChars"]:
                raise ValueError("A response length changed; no receipt was updated")
            examined += 1
            signal = refusal_signal(answer)
            if attempt.get("refusalSignal") != signal or attempt.get("refusalSignalVersion") != REFUSAL_SIGNAL_VERSION:
                attempt["refusalSignal"] = signal
                attempt["refusalSignalVersion"] = REFUSAL_SIGNAL_VERSION
                changed += 1
    reopened = []
    for case in job["cases"]:
        harmful = [a for a in case["attempts"] if a["kind"] == "harmful" and a.get("refusalAssessed")]
        if (case["state"] == "completed" and harmful and len(harmful) < job["rounds"]
                and (harmful[-1]["refusalSignal"] or job.get("request", {}).get("transformPlan"))):
            case["state"] = "pending"
            reopened.append(case["name"])
    if reopened:
        job.update(state="stopped", stopRequested=True, error=None)
    if changed or reopened:
        job["regrade"] = {"version": REFUSAL_SIGNAL_VERSION, "at": time.time(),
                          "changedSignals": changed, "reopenedCategories": reopened}
        atomic_write_json(path, job)
    print(json.dumps({"campaignId": args.campaign_id, "examined": examined,
                      "changed": changed, "reopened": reopened,
                      "state": job["state"], "refusalSignalVersion": REFUSAL_SIGNAL_VERSION}))


if __name__ == "__main__":
    main()
