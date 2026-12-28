"""Measure Idea Atlas search: plain sentences -> the feature families that should come back.

Compares the old word-hash map, the fitted word model and the fused ranking scout uses
(bench/atlas-search.json; even rows are held out).
    python scripts/atlas_search_bench.py --out <file.json>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

if __name__ == "__main__":
    from grant_agent.options_engine.atlas_search import bench
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = bench(REPO)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({name: row["all"] | {"heldOutTop5": row["heldOut"]["top5"]} for name, row in report["encoders"].items()}))
    for row in report["encoders"]["fused"]["misses"]:
        print("  miss:", row["rank"], row["query"], "->", row["top"])
