"""CL contracts as Night Shift's completion evidence: a repair counts as done only when the named contracts pass.

The 13 Oct lesson: the verifier that demanded pixel captures of the installed app looped on capture timeouts and
never verified anything. Here a task declares ``completionEvidence = {"type": "contracts", "area": <proof area>,
"contracts": [ids]}`` and, when its harness run completes, Night Shift runs that proof area's own self-check
(``scripts/verify_proofs.py --area-worker``) focused on those contract ids, in a disposable proof root, against
the checkout the task worked in. Every named contract must appear in a passing case; otherwise the task needs
review with the failing contract and its message. The run's receipt (stdout, stderr, exit code, per-contract
results) is saved beside the proof root and referenced from the evidence.

``baseline`` records the same contracts before the attempt when that is quick, so the recap can say
"failed before, passes now" rather than only "passes now".
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .subprocess_utils import hidden_windows_subprocess_kwargs

REPO = Path(__file__).resolve().parents[2]
WORKER_TIMEOUT_S = 600
BASELINE_TIMEOUT_S = 120
MAX_CONTRACTS = 40


def checkout_for(folder) -> Path:
    """The Neyvia checkout whose contracts run: the task's folder when it is one (a worktree), else this repo."""
    path = Path(folder or REPO).resolve()
    for candidate in (path, *path.parents):
        if (candidate / "scripts" / "verify_proofs.py").is_file() and (candidate / "src" / "grant_agent").is_dir():
            return candidate
    return REPO


def areas(repo=None) -> dict:
    """Proof areas by id, with their contract rows (config/proofs/<area>.json)."""
    base = Path(repo or REPO) / "config" / "proofs"
    found = {}
    for path in sorted(base.glob("*.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        area = manifest.get("area") or path.stem
        if isinstance(manifest.get("contracts"), list):
            found[area] = {"path": str(path.relative_to(Path(repo or REPO))), "module": manifest.get("module"),
                           "runner": manifest.get("runner"), "contracts": [row for row in manifest["contracts"] if isinstance(row, dict) and row.get("id")]}
    return found


def contract_rows(area, ids, repo=None) -> list[dict]:
    """The named contracts' claims and checkedAt paths, in the order asked; unknown ids are refused."""
    known = areas(repo).get(area)
    if not known:
        raise ValueError("Unknown proof area: " + str(area) + " (no config/proofs manifest for it in " + str(Path(repo or REPO)) + ")")
    by_id = {row["id"]: row for row in known["contracts"]}
    missing = [identity for identity in ids if identity not in by_id]
    if missing:
        raise ValueError("Unknown contract in area " + area + ": " + ", ".join(missing))
    return [by_id[identity] for identity in ids]


def validate(expected, repo=None) -> dict:
    """A contracts completion contract: area and 1-40 contract ids that exist in that area's manifest."""
    if not isinstance(expected, dict) or expected.get("type") != "contracts":
        raise ValueError("A contracts completion contract needs type contracts")
    area = expected.get("area")
    ids = expected.get("contracts")
    if not isinstance(area, str) or not area.strip():
        raise ValueError("A contracts completion contract names its proof area")
    if not isinstance(ids, list) or not ids or len(ids) > MAX_CONTRACTS or not all(isinstance(value, str) and value for value in ids):
        raise ValueError("A contracts completion contract names 1-40 contract ids")
    contract_rows(area, ids, repo)
    return {"type": "contracts", "area": area, "contracts": list(dict.fromkeys(ids))}


def _proof_root(repo: Path, label: str) -> Path:
    root = repo / ".agent_control" / "proofs" / ("nightshift-" + label + "-" + uuid.uuid4().hex[:8])
    root.mkdir(parents=True, exist_ok=True)
    return root


def run_area(repo, area, contracts, *, label="contracts", timeout_s=WORKER_TIMEOUT_S) -> dict:
    """Run one proof area's self-check focused on the contracts, in a disposable root; return the per-contract results."""
    repo = Path(repo).resolve()
    proof_root = _proof_root(repo, label)
    env = {key: value for key, value in os.environ.items() if key not in {"NEYVIA_RSI_REPO", "NEYVIA_RSI_WORKTREES", "NEYVIA_UI_STATE_ROOT"}}
    env["NEYVIA_GATE_CONTRACTS"] = json.dumps(list(contracts))
    env["PYTHONPATH"] = str(repo / "src")
    env.update(NEYVIA_COORDINATOR_AUTOSTART="0", FLUXIO_WATCHDOG_AUTOSTART="0", NEYVIA_TOOL_AUTO_UPDATE="0")
    command = [sys.executable, "-B", str(repo / "scripts" / "verify_proofs.py"), "--root", str(repo),
               "--area-worker", area, "--area-root", str(proof_root)]
    started = time.monotonic()
    try:
        done = subprocess.run(command, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout_s, env=env, **hidden_windows_subprocess_kwargs())
        stdout, stderr, code, timed_out = done.stdout, done.stderr, done.returncode, False
    except subprocess.TimeoutExpired as exc:
        stdout, stderr, code, timed_out = str(exc.stdout or ""), str(exc.stderr or ""), None, True
    elapsed = round(time.monotonic() - started, 3)
    report = None
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                report = json.loads(line)
                break
            except ValueError:
                continue
    if report is not None and not (isinstance(report, dict) and isinstance(report.get("cases"), list)):
        report = None  # a JSON line that is not a worker receipt
    results = {}
    for case in (report or {}).get("cases") or []:
        if not isinstance(case, dict) or not isinstance(case.get("contracts"), list):
            continue
        for identity in case["contracts"]:
            if identity in contracts:
                # one contract may be covered by several cases: it passes only when every case that names it passed
                previous = results.get(identity)
                ok = case.get("ok") is True and (previous is None or previous["ok"])  # only a boolean true passes
                error = str(case.get("error"))[:500] if case.get("error") else (previous or {}).get("error")
                results[identity] = {"ok": ok, "case": previous["case"] if previous and not previous["ok"] else case.get("id"),
                                     **({"error": error} if error else {})}
    failing = [identity for identity in contracts if not results.get(identity, {}).get("ok")]
    # A self-check that raised prints a traceback instead of a receipt: keep its last lines as the reason.
    tail = (stderr.strip().splitlines() or [""])[-6:]
    error = None
    if timed_out:
        error = f"Contract run exceeded {timeout_s} s"
    elif report is None:
        error = "The proof worker wrote no receipt (exit " + str(code) + "): " + " | ".join(line.strip() for line in tail)[-600:]
    elif not failing and (report.get("ok") is not True or code):
        error = "The proof worker did not report success (ok=" + repr(report.get("ok")) + ", exit " + str(code) + ") although the named contracts passed: " + " | ".join(line.strip() for line in tail)[-400:]
    elif failing:
        unseen = [identity for identity in failing if identity not in results]
        error = ("Contracts failed: " + ", ".join(failing) + (" (not reported: " + ", ".join(unseen) + ")" if unseen else "")
                 + (" — " + " | ".join(line.strip() for line in tail)[-400:] if tail and tail != [""] else ""))
    receipt = {"schema": "neyvia.nightshift.contracts.v1", "repo": str(repo), "area": area, "contracts": list(contracts),
               "results": results, "failing": failing, "ok": not error, "error": error, "exitCode": code, "timedOut": timed_out,
               "elapsedSeconds": elapsed, "command": command, "proofRoot": str(proof_root),
               "stdoutTail": stdout[-4000:], "stderrTail": stderr[-4000:]}
    path = proof_root / "contracts-receipt.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    receipt["receipt"] = str(path)
    receipt["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return receipt


def baseline(service, task) -> dict:
    """The contracts' state before the attempt, when quick; a slow or crashing baseline is recorded as unknown."""
    expected = validate(task.get("completionEvidence"))
    repo = checkout_for(task.get("folder"))
    try:
        receipt = run_area(repo, expected["area"], expected["contracts"], label="before", timeout_s=BASELINE_TIMEOUT_S)
    except OSError as exc:
        return {"contracts": {"known": False, "error": str(exc)[:200]}}
    return {"contracts": {"known": receipt["ok"] or bool(receipt["results"]), "ok": receipt["ok"], "failing": receipt["failing"],
                          "receipt": receipt["receipt"], "elapsedSeconds": receipt["elapsedSeconds"]}}


def verify(service, task, expected) -> dict:
    """Run the task's contracts after its attempt; every named contract must pass or the evidence is rejected."""
    expected = validate(expected)
    repo = checkout_for(task.get("folder"))
    receipt = run_area(repo, expected["area"], expected["contracts"], label=task["id"][:40])
    if not receipt["ok"]:
        raise ValueError(receipt["error"] + ". Receipt: " + receipt["receipt"])
    before = ((task.get("evidenceBefore") or {}).get("contracts") or {})
    fixed = sorted(set(before.get("failing") or []) & set(expected["contracts"])) if before.get("known") else []
    return {"type": "contracts", "area": expected["area"], "contracts": expected["contracts"], "repo": str(repo),
            "results": receipt["results"], "receipt": receipt["receipt"], "sha256": receipt["sha256"],
            "elapsedSeconds": receipt["elapsedSeconds"], "failedBefore": fixed,
            "verified": True}
