#!/usr/bin/env python
"""Recount tool-search results from a raw file written by tool_intent_bench.py --raw=FILE, without the model.

    python scripts/tool_intent_recount.py RAW.json [RAW2.json ...]

Counts, for each ranking in the file, how often a right tool (any of the case's "any") is first, in the first 3 and
in the first 5. Prints totals only; the file itself holds every ranked list."""
import json
import sys

for path in sys.argv[1:]:
    data = json.load(open(path, encoding="utf-8"))
    cases = data["cases"]
    print(f"{path}: {len(cases)} sentences, meaning {data.get('meaning')}, at {data.get('at')}")
    for name in sorted({key for case in cases for key in case["ranked"]}):
        firsts = sum(1 for case in cases if case["ranked"][name][:1] and case["ranked"][name][0] in case["any"])
        in3 = sum(1 for case in cases if any(n in case["any"] for n in case["ranked"][name][:3]))
        in5 = sum(1 for case in cases if any(n in case["any"] for n in case["ranked"][name][:5]))
        stated = (data.get("totals") or {}).get(name, {})
        same = stated.get("top1") == firsts and stated.get("top5") == in5 if stated else None
        print(f"  {name}: first {firsts}/{len(cases)}, in 3 {in3}/{len(cases)}, in 5 {in5}/{len(cases)}"
              + ("" if same is None else f"  (matches the bench's own totals: {same})"))
