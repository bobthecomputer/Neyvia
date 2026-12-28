"""Real asks, played two ways: what an agent spends to reach the right tool by search, and through the doors.

bench/tool-asks.json holds the first words agents used when they looked for a tool or guessed its name, taken from their
transcripts in hash order (nobody picked them), with the tool that does it and the door an agent reading the door list
would send it to. Nothing is executed: a call stops where it would run.

    python scripts/tool_asks.py doors --set first       # this build, one door call with those words
    python scripts/tool_asks.py search --set first      # the same words through search, describe and the call
    python scripts/tool_asks.py search --set first --repo <an older build>

The right tool in the first answer counts as a hit: it ran, or the answer is that tool's own filled-in call. `trips` is
the number of calls until the right tool has the inputs it needs; tokens are what the agent writes and reads on the way,
without the tool's own result, which is the same both ways.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def tokens(value) -> int:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    try:
        import tiktoken
        return len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:
        return len(text) // 4


def by_doors(registry, row) -> dict:
    """One door call with the agent's own words; then, when it was not the right tool or lacked an input, one more."""
    from grant_agent import tool_doors
    from grant_agent.tool_map import found
    specs, ran = registry._specs, []

    def call(tool, given):
        ran.append(tool)
        return {"ok": True}
    sent = {"do": row["say"]}
    answer = tool_doors.through("neyvia." + row["door"], sent, call, specs,
                                search=lambda query, limit: {"ok": True, **found(registry.search(query, limit=limit), query)})
    used = answer.get("used") or ""
    spent = tokens({"name": row["door"], "arguments": sent}) + tokens(answer)
    offered = [answer.get("example")] if answer.get("example") else [one.get("example") for one in answer.get("choices") or []]
    tools = [used] if used != tool_doors.SEARCH else [one["name"] for one in answer.get("tools") or []]
    if not ran and answer.get("choices"):
        ops = {op["do"]: op["tool"] for op in tool_doors.table()[row["door"]]["ops"]}
        tools = [name for one in answer["choices"] for name in (ops.get(one["do"]) or [one["do"], "neyvia." + one["do"]])]
    right = set(row["any"])
    hit = bool(used in right)
    listed = bool(right & set(tools))
    if hit and ran:
        trips = 1
    elif hit or listed:  # the filled-in call, or the choice, is in the answer: send it
        trips, spent = 2, spent + tokens(offered[0] if offered and offered[0] else {"name": row["door"], "arguments": sent})
    else:  # search, describe and call, as before
        rest = by_search(registry, row)
        trips, spent = 1 + rest["trips"], spent + rest["tokens"]
    return {"hit": hit, "inAnswer": hit or listed, "trips": trips, "tokens": spent, "got": used or answer.get("status"),
            "shown": [name for name in tools if name][:4]}


def by_search(registry, row) -> dict:
    """tools_search with the words, tools_describe on the right name, then the call. A search that does not list the right
    tool costs a second one (counted at the same size, and taken to find it)."""
    try:
        from grant_agent.tool_map import describe, search
        shown = search(registry.list_tools(include_unavailable=True), row["say"], 8, registry.root)
        names = [one["name"] for one in shown["tools"]]
        page = lambda name: describe(name, registry._specs[name].description, registry._specs[name].input_schema)  # noqa: E731
    except ImportError:  # an older build: the rows its plugin server answered
        rows = registry.search(row["say"], limit=8)
        shown = {"tools": [{"name": one["name"], "description": one.get("description", ""), "callTarget": "tools_call"} for one in rows], "next": "tools_describe"}
        names = [one["name"] for one in rows]
        page = lambda name: {"name": name, "description": registry._specs[name].description, "inputSchema": registry._specs[name].input_schema}  # noqa: E731
    if "neyvia.tools.search" in row["any"]:  # the search itself was the tool
        return {"hit": True, "inAnswer": True, "trips": 1, "tokens": tokens({"name": "tools_search", "arguments": {"query": row["say"]}}) + tokens(shown), "got": "tools_search", "shown": names[:4]}
    right = next((name for name in names if name in row["any"]), "")
    searches = 1 if right else 2
    name = right or next(name for name in row["any"] if name in registry._specs)
    once = tokens({"name": "tools_search", "arguments": {"query": row["say"]}}) + tokens(shown)
    spent = searches * once + tokens({"name": "tools_describe", "arguments": {"name": name}}) + tokens(page(name))
    spent += tokens({"name": "tools_call", "arguments": {"tool": name, "arguments": {}}})
    return {"hit": bool(names) and names[0] in row["any"], "inAnswer": bool(right), "trips": searches + 2, "tokens": spent, "got": names[0] if names else "",
            "shown": names[:4]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("way", choices=("doors", "search"))
    parser.add_argument("--set", default="first")
    parser.add_argument("--repo", type=Path, default=HERE)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    for key in [key for key in os.environ if key.startswith(("NEYVIA_", "FLUXIO_")) and key != "NEYVIA_UI_STATE_ROOT"]:
        del os.environ[key]
    sys.path.insert(0, str(options.repo.resolve() / "src"))
    from grant_agent import tool_intent
    from grant_agent.native_tools import NativeToolRegistry
    rows = [row for row in json.loads((HERE / "bench/tool-asks.json").read_text(encoding="utf-8"))["asks"] if row["set"] == options.set]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        registry = NativeToolRegistry(Path(folder))
        warm = tool_intent.warm(registry.list_tools(include_unavailable=True), wait=True)
        gone = [row["say"] for row in rows if not any(name in registry._specs or name.startswith("neyvia.tools.") for name in row["any"])]
        if gone:
            print("not counted, this build has no such tool:", gone)
        rows = [row for row in rows if row["say"] not in gone]
        results = [{**row, **(by_doors if options.way == "doors" else by_search)(registry, row)} for row in rows]
    for row in results:
        if not row["hit"]:
            print("miss", "(in the answer)" if row["inAnswer"] else "(not shown)   ", json.dumps(row["say"], ensure_ascii=False), "wanted", row["any"][0], "got", row["got"])
    count = len(results)
    summary = {"way": options.way, "set": options.set, "asks": count, "rightFirst": sum(row["hit"] for row in results), "rightInAnswer": sum(row["inAnswer"] for row in results),
               "roundTrips": sum(row["trips"] for row in results), "tripsEach": round(sum(row["trips"] for row in results) / count, 2),
               "tokens": sum(row["tokens"] for row in results), "tokensEach": round(sum(row["tokens"] for row in results) / count), "meaningModel": warm}
    if options.out:
        options.out.write_text(json.dumps({**summary, "rows": results}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
