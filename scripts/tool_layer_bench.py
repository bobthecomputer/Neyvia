#!/usr/bin/env python
"""The tool layer on the 20 real tasks, without a model: what an agent's usual first calls cost, shell against fast path.

A model working a task reads the folder, reads the files, searches for a word, runs a small script. Those calls are
what the tool layer serves. For every task in bench/real-tasks/ this copies the fixture to a fresh folder and runs the
same list of ordinary commands twice through terminal.exec's own entry point (tool_repair.run_command): once the way
it worked before this night (fast path and quiet repair off: every call starts PowerShell), once as it works now.
The list includes the habits that fail on Windows (ls -la, grep, head, python3), because models write them.

    python scripts/tool_layer_bench.py                 # all 20 tasks, prints a table, writes results/tool-layer.json
    python scripts/tool_layer_bench.py --tasks 01,04

This measures the tool layer only. It does not say how well a model solves a task: that needs a provider key.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import real_task_bench as tasks_module  # noqa: E402
from grant_agent import tool_repair  # noqa: E402
from grant_agent.native_commands import execute_local_command  # noqa: E402

TEXT_SUFFIXES = {".py", ".md", ".json", ".js", ".jsx", ".css", ".html", ".txt", ".toml"}


def commands_for(workdir: Path) -> list[str]:
    files = sorted(p for p in workdir.rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES and ".agent_control" not in p.parts)
    rel = [str(p.relative_to(workdir)).replace("\\", "/") for p in files][:3]
    commands = ["ls -la", "Get-ChildItem -Recurse -Name"]
    word = ""
    for name in rel:
        text = (workdir / name).read_text(encoding="utf-8", errors="replace")
        found = re.findall(r"[A-Za-z_]{5,}", text)
        word = word or (found[0] if found else "")
        commands += [f"cat {name}", f"Get-Content -Raw {name}", f"head -n 20 {name}", f"wc -l {name}"]
    if word:
        commands += [f'grep -rn "{word}" .', f'rg -n "{word}"', f'rg -n "zzz_nothing_here_zzz"']
    py = [n for n in rel if n.endswith(".py")]
    if py:
        commands += [f'python3 -c "import ast;ast.parse(open(\'{py[0]}\').read());print(1)"']
    commands += ["git status --short", "git diff --stat"]
    return commands


def run_mode(command: str, workdir: Path, fast: bool) -> dict:
    flag = "1" if fast else "0"
    os.environ["NEYVIA_TOOL_FAST_PATH"] = flag
    os.environ["NEYVIA_TOOL_REPAIR"] = flag
    began = time.perf_counter()
    try:
        result = tool_repair.run_command({"command": command, "cwd": str(workdir), "shell": "powershell", "timeoutMs": 60000},
                                         default_cwd=workdir, execute=execute_local_command)
    except Exception as error:  # noqa: BLE001
        return {"ms": round((time.perf_counter() - began) * 1000, 1), "ok": False, "by": "error", "error": str(error)[:100]}
    return {"ms": round((time.perf_counter() - began) * 1000, 1), "ok": bool(result.get("ok")),
            "by": result.get("servedBy") or "shell", "repaired": bool(result.get("repairs"))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tasks", default="")
    parser.add_argument("--out", default=str(tasks_module.RESULTS / "tool-layer.json"))
    args = parser.parse_args()
    selected = tasks_module.load_tasks([t for t in args.tasks.split(",") if t])
    base = ROOT / ".neyvia" / "bench" / "tool-layer"
    rows = []
    for task in selected:
        workdir = base / task["id"]
        tasks_module.prepare(task, workdir)
        for command in commands_for(workdir):
            before = run_mode(command, workdir, fast=False)
            after = run_mode(command, workdir, fast=True)
            rows.append({"task": task["id"], "command": command[:100], "before": before, "after": after})
    os.environ.pop("NEYVIA_TOOL_FAST_PATH", None)
    os.environ.pop("NEYVIA_TOOL_REPAIR", None)

    def summary(key: str) -> dict:
        ms = [r[key]["ms"] for r in rows]
        return {"calls": len(rows), "failed": sum(not r[key]["ok"] for r in rows),
                "failedPct": round(100.0 * sum(not r[key]["ok"] for r in rows) / len(rows), 1),
                "shellServed": sum(r[key]["by"] == "shell" for r in rows),
                "medianMs": round(statistics.median(ms), 1), "totalSeconds": round(sum(ms) / 1000, 1)}
    report = {"tasks": len(selected), "before": summary("before"), "after": summary("after"),
              "repairedAfter": sum(bool(r["after"].get("repaired")) for r in rows),
              "at": time.strftime("%Y-%m-%d %H:%M:%S"), "rows": rows}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"{report['tasks']} tasks, {len(rows)} ordinary calls each way")
    print(f"{'':<12}{'failed':>8}{'failed %':>10}{'via shell':>11}{'median ms':>11}{'total s':>9}")
    for key in ("before", "after"):
        s = report[key]
        print(f"{key:<12}{s['failed']:>8}{s['failedPct']:>10}{s['shellServed']:>11}{s['medianMs']:>11}{s['totalSeconds']:>9}")
    print(f"repaired quietly in the after run: {report['repairedAfter']}")
    differing = [r for r in rows if r["before"]["ok"] != r["after"]["ok"]]
    print(f"calls whose success changed: {len(differing)}")
    for r in differing[:15]:
        print(f"  {r['task']} {r['command']}: before ok={r['before']['ok']} after ok={r['after']['ok']} ({r['after']['by']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
