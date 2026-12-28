#!/usr/bin/env python
"""Each chat defect check fails on the code that had the defect and passes on this tree (wave 42, feel3).

    python scripts/feel3_fix_contracts.py [NAME ...] [--receipt plans/logs/nx42/feel3/fix-contracts.json]

Like scripts/fix_contract.py, but the trees also carry web/src and scripts, because these fixes are in the web UI.
"Before" is the fixing commit's parent, or this lane's base (29cd61045) for fixes made in this lane. Old trees are
unpacked with git archive into a temporary folder (no checkout, no branch change). Writes only that folder and the
receipt. The check code always comes from this tree's src/grant_agent/feel3_checks.py.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "src" / "grant_agent" / "feel3_checks.py"
RUNNER = """
import importlib.util, json, sys
sys.path.insert(0, sys.argv[1] + "/src")
spec = importlib.util.spec_from_file_location("feel3_checks_under_test", sys.argv[2])
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
print(json.dumps(module.run(sys.argv[3], sys.argv[1]), default=str))
"""


def tree(commit: str, folder: Path) -> Path:
    archive = folder / "tree.tar"
    with open(archive, "wb") as handle:
        subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", commit, "src", "web/src", "scripts", "config", "manuals"],
                       stdout=handle, check=True)
    with tarfile.open(archive) as bundle:
        bundle.extractall(folder / "tree", filter="data")
    archive.unlink()
    return folder / "tree"


def run_check(root: Path, name: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="feel3-fix-state-") as state:
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("NEYVIA_", "NX_"))}
        env.update(NEYVIA_UI_STATE_ROOT=state, NEYVIA_TASK_MEMORY_ROOT=state, PYTHONPATH="", PYTHONUTF8="1")
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-c", RUNNER, str(root), str(CHECKS), name], capture_output=True, text=True,
                              encoding="utf-8", env=env, cwd=state, timeout=900, creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        result = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result = {"ok": False, "error": (done.stderr or done.stdout).strip()[-400:]}
    result["seconds"] = round(time.perf_counter() - started, 2)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*")
    parser.add_argument("--receipt", default=str(ROOT / "plans/logs/nx42/feel3/fix-contracts.json"))
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "src"))
    from grant_agent.feel3_checks import DEFECTS, OWN_BASE
    rows, trees = [], {}
    with tempfile.TemporaryDirectory(prefix="feel3-fix-trees-") as folder:
        for name in args.names or list(DEFECTS):
            commit, claim, _ = DEFECTS[name]
            before = commit if commit == OWN_BASE else commit + "^"
            if before not in trees:
                place = Path(folder) / before.replace("^", "-parent")
                place.mkdir()
                trees[before] = tree(before, place)
            runs = {"before": run_check(trees[before], name), "now": run_check(ROOT, name)}
            holds = not runs["before"]["ok"] and runs["now"]["ok"]
            rows.append({"id": "fix." + name, "fixedBy": commit if commit != OWN_BASE else "this lane (n41/feel3)",
                         "beforeTree": before, "claim": claim, "holds": holds, **runs})
            print(f"fix.{name:26} before {before:12} {'pass' if runs['before']['ok'] else 'FAIL'}   now {'pass' if runs['now']['ok'] else 'FAIL'}"
                  f"   -> {'contract holds' if holds else 'NOT a valid contract'}", flush=True)
            if runs["before"].get("error"):
                print("      before: " + runs["before"]["error"][:300], flush=True)
            if runs["now"].get("error"):
                print("      now:    " + runs["now"]["error"][:300], flush=True)
    receipt = Path(args.receipt)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "src", "web/src", "scripts"], capture_output=True, text=True).stdout.strip())
    receipt.write_text(json.dumps({"schema": "neyvia.fix-contracts.v1", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "head": head,
                                   "workingTreeChanged": dirty, "contracts": rows}, indent=1), encoding="utf-8")
    print(f"{sum(row['holds'] for row in rows)}/{len(rows)} hold (fail before, pass now); receipt {receipt}")
    return 0 if all(row["holds"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
