#!/usr/bin/env python
"""How well does a plain sentence find the right tool? Runs bench/tool-intents.json against the tool search.

    python scripts/tool_intent_bench.py                       # tuning set: new ranking and the old one, side by side
    python scripts/tool_intent_bench.py tool-intents-heldout  # held-out set, never tuned against
    python scripts/tool_intent_bench.py tool-intents-heldout2 --quiet  # sealed set: totals only, misses never shown
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def old_search(registry, query, limit):
    """The ranking before night 40: count of query words found anywhere in a tool's text."""
    terms = {term for term in re.findall(r"[a-z0-9]+", str(query).lower()) if len(term) > 1}
    scored = []
    for row in registry.list_tools(include_unavailable=True):
        haystack = " ".join([row["name"], row["description"], row["category"], *row.get("aliases", [])]).lower()
        score = sum(4 if term in row["name"] else 1 for term in terms if term in haystack)
        if not terms or score:
            scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]["name"]))
    return [row for _, row in scored[:limit]]


def main():
    from grant_agent.native_tools import NativeToolRegistry
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    quiet = "--quiet" in sys.argv[1:]
    name_of_set = args[0] if args else "tool-intents"
    path = Path(name_of_set) if name_of_set.endswith(".json") else ROOT / "bench" / f"{name_of_set}.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    with tempfile.TemporaryDirectory() as folder:
        registry = NativeToolRegistry(Path(folder))
        registry.search("warm up", limit=1)
        from grant_agent.tool_intent import warm, meaning_enabled
        began = time.perf_counter()
        ready = warm(registry.list_tools(include_unavailable=True), wait=True)
        print(f"meaning vectors: {'ready' if ready else 'off' if not meaning_enabled() else 'not available'}"
              f" ({time.perf_counter() - began:.1f} s to prepare)")
        rows = {}
        raw = {"set": str(path), "meaning": "ready" if ready else "off" if not meaning_enabled() else "not available",
               "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "cases": [dict(case, ranked={}) for case in cases]}
        for name, fn in (("old", lambda q: old_search(registry, q, 5)), ("new", lambda q: registry.search(q, limit=5))):
            top1 = top3 = top5 = 0
            misses = []
            began = time.perf_counter()
            for index, case in enumerate(cases):
                names = [row["name"] for row in fn(case["say"])]
                raw["cases"][index]["ranked"][name] = names
                top1 += bool(names[:1] and names[0] in case["any"])
                top3 += any(n in case["any"] for n in names[:3])
                top5 += any(n in case["any"] for n in names[:5])
                if not any(n in case["any"] for n in names[:3]):
                    misses.append((case["say"], names[:3]))
            rows[name] = {"top1": top1, "top3": top3, "top5": top5, "ms": round(1000 * (time.perf_counter() - began) / len(cases)),
                          "misses": misses}
    total = len(cases)
    raw_to = next((arg.split("=", 1)[1] for arg in sys.argv[1:] if arg.startswith("--raw=")), "")
    if raw_to:
        # Every ranked list as returned, so the totals can be recounted from the file by anyone
        # (scripts/tool_intent_recount.py). Saving is not tuning: the sealed set stays untuned.
        raw["totals"] = {name: {k: rows[name][k] for k in ("top1", "top3", "top5", "ms")} for name in rows}
        Path(raw_to).write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"raw ranked lists saved: {raw_to}")
    print(f"{total} sentences; right tool first / in first 3 / in first 5, and ms per search")
    for name in ("old", "new"):
        r = rows[name]
        print(f"  {name}: {r['top1']}/{total}  {r['top3']}/{total}  {r['top5']}/{total}  {r['ms']} ms")
    if quiet:
        return
    print("misses of the new ranking (first 3 shown):")
    for say, names in rows["new"]["misses"]:
        print(f"  {say!r}: {names}")


if __name__ == "__main__":
    main()
