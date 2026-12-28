"""Measure how deeply each Neyvia feature family (manual) is proven, from the repo itself.

For every manual in config/neyvia_manuals.json: its contracts, how many of them point at code or a
proof runner that exists in this checkout ("anchored"), whether a self_check adapter exists, its
actions (tools), declared checks, admitted limits (frontier lines) and whether the compiled artifact is present.
No judgement and no model: counts only. Used as evidence for the Idea Atlas audit of Neyvia.

    python scripts/measure_manual_depth.py --out <file.json>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def anchored(ref: str) -> bool:
    ref = str(ref).split(" ")[0]
    if ref.startswith("grant_agent."):
        parts = ref.split(".")
        return any((REPO / "src" / Path(*parts[:n])).with_suffix(".py").is_file() for n in range(len(parts), 1, -1))
    head = ref.split(":")[0]
    return "/" in head and not head.startswith(("D:", "C:")) and (REPO / head).exists()


def level(contracts: int, anchored_contracts: int, self_check: bool, checks: int = 0) -> int:
    if not contracts:
        return 1 if checks else 0  # checks are declared, but nothing says where they are proven
    if anchored_contracts >= 8 and self_check:
        return 3
    if anchored_contracts >= 3:
        return 2
    return 1


def measure() -> dict:
    rows = []
    for row in json.loads((REPO / "config/neyvia_manuals.json").read_text(encoding="utf-8"))["manuals"]:
        path = REPO / row["path"]
        if not path.is_file():
            rows.append({"id": row["id"], "description": row.get("description", ""), "missingArtifact": True, "proven": 0,
                         "contracts": 0, "anchoredContracts": 0, "selfCheck": False, "actions": 0, "checks": 0, "frontier": 0, "chapters": []})
            continue
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        contracts = (data.get("proofs") or {}).get("contracts") or []
        refs = [ref for c in contracts for ref in c.get("checkedAt", [])]
        hit = sum(1 for c in contracts if any(anchored(ref) for ref in c.get("checkedAt", [])))
        self_check = any(str(ref).endswith("self_check") and anchored(ref) for ref in refs)
        chapters = data.get("chapters") or {}
        actions = sum(len(ch.get("actions") or {}) for ch in chapters.values())
        frontier = sum(len(ch.get("frontier") or []) for ch in chapters.values())
        checks = sum(len(ch.get("checks") or {}) for ch in chapters.values())
        ui = any(str(ref).startswith("web/src/") for ref in refs)
        rows.append({"id": row["id"], "description": row.get("description", ""), "kind": data.get("kind"),
                     "chapters": [ch.get("title") or name for name, ch in chapters.items()][:6],
                     "contracts": len(contracts), "anchoredContracts": hit, "selfCheck": self_check, "actions": actions,
                     "checks": checks, "frontier": frontier, "uiChecked": ui, "proven": level(len(contracts), hit, self_check, checks)})
    by_level = {str(n): sum(r["proven"] == n for r in rows) for n in range(4)}
    return {"schema": "neyvia.manual-depth.v1", "manuals": len(rows), "byProvenLevel": by_level,
            "contracts": sum(r["contracts"] for r in rows), "anchoredContracts": sum(r["anchoredContracts"] for r in rows),
            "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = measure()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}))
