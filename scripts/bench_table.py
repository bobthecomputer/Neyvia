#!/usr/bin/env python
"""One table from several real_task_bench result files (bench/real-tasks/results/<label>.json).

    python scripts/bench_table.py luna-base luna-after luna-base-run2 luna-after-run2

Per run: pass rate, median and total seconds per task, tool calls, failed calls, shell calls, shell calls that were file
work (read, list, search, write), Neyvia tool calls (the MCP tools: search, invoke), and the sum of time spent inside tools.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "bench" / "real-tasks" / "results"


def tool_seconds(row: dict) -> float:
    total = 0.0
    for stats in (row.get("perTool") or {}).values():
        total += stats["calls"] * (stats.get("medianSeconds") or 0.0)
    return total


def main() -> int:
    labels = sys.argv[1:]
    print("| run | passed | median s/task | total s | tool calls | failed | shell | shell file work | Neyvia tool calls | tool seconds (est.) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for label in labels:
        data = json.loads((RESULTS / f"{label}.json").read_text(encoding="utf-8"))
        rows = data["rows"]
        neyvia = sum(v["calls"] for row in rows for k, v in (row.get("perTool") or {}).items() if k.startswith("neyvia"))
        failed_tasks = ", ".join(row["id"][:2] for row in rows if not row["pass"]) or "none"
        print(f"| {label} | {data['passed']}/{data['tasks']} ({failed_tasks}) | {statistics.median(r['seconds'] for r in rows):.1f} | "
              f"{data['totalSeconds']:.0f} | {data['toolCalls']} | {data['failedCalls']} | {data['shellCalls']} | "
              f"{data['shellFileWorkCalls']} | {neyvia} | {sum(tool_seconds(r) for r in rows):.0f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
