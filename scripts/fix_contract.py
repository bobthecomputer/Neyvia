#!/usr/bin/env python
"""A bug fix becomes a contract that failed before the fix and passes after it (plan 41, idea 43).

    python scripts/fix_contract.py [NAME ...] [--receipt docs/proof/fix-contracts/receipt.json]
    python scripts/fix_contract.py --candidates [--since 2026-10-25]

For each check in src/grant_agent/fix_checks.py (all when no NAME), the same check runs three times in a fresh
process: on the code of the fix commit's parent (git archive, no checkout; it must FAIL), on the fix commit (must
PASS) and on this working tree (must PASS). A check that passes before the fix proves nothing and is reported.
The script prints the @proof line to add to manuals/cl/memory.cl for each check that holds.

--candidates lists last week's commits whose subject says fix, repair or stop and that touch Python, with
whether a check already exists, so the next fix is turned into a contract the same way.
Writes only a temporary folder and the receipt.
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
CHECKS = ROOT / "src" / "grant_agent" / "fix_checks.py"
RUNNER = """
import importlib.util, json, sys
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("fix_checks_under_test", sys.argv[2])
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
import grant_agent
print(json.dumps({**module.run(sys.argv[3]), "package": grant_agent.__file__}))
"""


def tree(commit: str, folder: Path) -> Path:
    """The src/, config/ and manuals/ of one commit, unpacked without touching the working tree or the branch."""
    archive = folder / "tree.tar"
    with open(archive, "wb") as handle:
        subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", commit, "src", "config", "manuals"], stdout=handle, check=True)
    with tarfile.open(archive) as bundle:
        bundle.extractall(folder / "tree", filter="data")
    archive.unlink()
    return folder / "tree" / "src"


def run_check(source: Path, name: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="fix-state-") as state:
        env = {**os.environ, "NEYVIA_UI_STATE_ROOT": state, "NEYVIA_TASK_MEMORY_ROOT": state, "PYTHONPATH": "",
               "PYTHONUTF8": "1"}
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-c", RUNNER, str(source), str(CHECKS), name], capture_output=True,
                              text=True, env=env, cwd=state, timeout=120)
    try:
        result = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result = {"ok": False, "error": (done.stderr or done.stdout).strip()[-300:]}
    result["seconds"] = round(time.perf_counter() - started, 2)
    result["package"] = str(Path(result.get("package", "")).parent)
    return result


def candidates(since: str) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from grant_agent.fix_checks import FIXES
    covered = {commit for commit, _, _ in FIXES.values()}
    log = subprocess.run(["git", "-C", str(ROOT), "log", f"--since={since}", "--no-merges", "-i", "-E",
                          "--grep=(^|[ :])(fix|fixes|fixed|repair|repairs|stop|stops)( |$)", "--format=%h %s"], capture_output=True, text=True, check=True).stdout
    for line in log.splitlines():
        commit = line.split()[0]
        files = subprocess.run(["git", "-C", str(ROOT), "show", "--name-only", "--format=", commit],
                               capture_output=True, text=True).stdout.split()
        python = [name for name in files if name.startswith("src/") and name.endswith((".py", ".json"))]
        print(("has check  " if commit in covered else ("no check   " if python else "no Python  ")) + line[:150])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*")
    parser.add_argument("--receipt", default=str(ROOT / "docs" / "proof" / "fix-contracts" / "receipt.json"))
    parser.add_argument("--candidates", action="store_true")
    parser.add_argument("--since", default="7 days ago")
    args = parser.parse_args()
    if args.candidates:
        candidates(args.since)
        return 0
    sys.path.insert(0, str(ROOT / "src"))
    from grant_agent.fix_checks import FIXES
    names = args.names or list(FIXES)
    rows, trees = [], {}
    with tempfile.TemporaryDirectory(prefix="fix-trees-") as folder:
        for name in names:
            commit, claim, _ = FIXES[name]
            runs = {}
            for label, revision in (("before", commit + "^"), ("after", commit)):
                if revision not in trees:
                    place = Path(folder) / revision.replace("^", "-parent")
                    place.mkdir()
                    trees[revision] = tree(revision, place)
                runs[label] = run_check(trees[revision], name)
            runs["now"] = run_check(ROOT / "src", name)
            holds = not runs["before"]["ok"] and runs["after"]["ok"] and runs["now"]["ok"]
            rows.append({"id": "fix." + name, "commit": commit, "claim": claim, "holds": holds, **runs})
            print(f"fix.{name:24} {commit}  before {'pass' if runs['before']['ok'] else 'FAIL'}"
                  f"  after {'pass' if runs['after']['ok'] else 'FAIL'}  now {'pass' if runs['now']['ok'] else 'FAIL'}"
                  f"  -> {'contract holds' if holds else 'NOT a valid contract'}"
                  + (f"\n      before: {runs['before']['error']}" if runs["before"].get("error") else ""))
    receipt = Path(args.receipt)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({"schema": "neyvia.fix-contracts.v1", "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "head": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                                          capture_output=True, text=True).stdout.strip(),
                                   "contracts": rows}, indent=1), encoding="utf-8")
    print(f"{sum(row['holds'] for row in rows)}/{len(rows)} hold (fail before the fix, pass after and now); receipt {receipt}")
    for row in rows:
        if row["holds"]:
            print("-- @proof " + json.dumps({"checkedAt": ["src/grant_agent/fix_checks.py:" + FIXES[row["id"][4:]][2].__name__,
                                                           "scripts/fix_contract.py"], "claim": row["claim"], "id": row["id"],
                                             "impact": [f"Fix {row['commit']}"], "phase": "invariant"}, sort_keys=True))
    return 0 if all(row["holds"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
