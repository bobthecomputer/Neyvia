"""Per-model toolbelts from measured results (20 Nov, Paul: each model gets the tools and tool order that suit it).

Nothing here is a guess. A belt is built from what Neyvia already counts for every real turn
(model_tool_intelligence.record_turn_capabilities: one row per tool call with the model, ok or not, the obstacle,
and since 20 Nov the seconds it took), plus how the tools felt to agents (tool_feelings, marked felt, used only as a
small tie-breaker) and how many efficiency-log studies cover the model (docs/research/results.jsonl, a note only).

* **Own, then family, then everyone.** A model with enough calls of its own gets its own belt; a new model (Gemini 4
  Neon on its first day) starts from its family's numbers; with neither, the belt is what works across all models,
  and the line says which basis it used and how many calls it rests on.
* **Reason line.** One plain line for the model picker ("Works best here: …, from 212 calls").
* **Explore slot.** One place goes to a tool this model has rarely tried, so the numbers never freeze on old habits.
* **Never a cage.** Tools the model struggled with are named with the reason, never removed: the whole catalog stays
  reachable through neyvia.tools.search, and a chat only sees its belt first (a turn line and search order).
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
import re
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = "neyvia.model-toolbelt.v1"
OWN_CALLS = 30       # a model's own numbers lead once it has this many tool calls
MIN_TOOL_CALLS = 3   # a tool needs this many calls by the basis to be ranked
BELT_SIZE = 6
DAYS = 30
ENV = "NEYVIA_TOOLBELT"  # the belt a native chat process was started with (comma-separated tool names)
_cache: dict[str, Any] = {}
ADVICE_BUDGET_SECONDS = .75  # optional historical analytics must not delay sending or opening the picker
_measure_cache: OrderedDict[str, tuple] = OrderedDict()
_measure_lock = threading.Lock()
_picker_cache: dict[tuple, tuple] = {}  # picker_lines: (measured snapshot, when, lines)
_FAMILIES = (
    ("gemini", r"^(gemini|gemma)"), ("claude", r"^(claude|opus|sonnet|haiku|fable)"), ("gpt", r"^(gpt|o\d|codex)"),
    ("deepseek", r"^deepseek"), ("kimi", r"^(kimi|moonshot)"), ("grok", r"^grok"), ("glm", r"^(glm|zai)"),
    ("qwen", r"^qwen"), ("minimax", r"^minimax"), ("mistral", r"^(mistral|codestral|devstral)"),
)


def model_name(model: str) -> str:
    """'neyvia-agent|gemini|gemini-4-neon' or 'google/gemini-4-neon' -> 'gemini-4-neon'."""
    text = str(model or "").strip().split("|")[-1]
    return text.split("/")[-1].lower()


def family(model: str) -> str:
    name = model_name(model)
    return next((fam for fam, pattern in _FAMILIES if re.match(pattern, name)), name.split("-")[0] if name else "")


def tool_name(raw: str) -> str:
    """One spelling per tool across harnesses: mcp__neyvia__forge_new / neyvia.forge.new / forge.new -> forge.new."""
    text = str(raw or "").strip()
    text = re.sub(r"^mcp__[^_]+(?:_[^_]+)*?__", "", text) if text.startswith("mcp__") else text
    text = re.sub(r"^neyvia[._]", "", text)
    return text


def _label(model: str) -> str:
    from .connected_sessions.neyvia_options import model_label
    return model_label(model_name(model))


# ------------------------------------------------------------------------------------------ measure

def _rows(root: Path, days: int) -> list[dict[str, Any]]:
    from .model_tool_intelligence import ToolFeedbackStore
    cutoff = time.time() - days * 86400
    out = []
    for row in ToolFeedbackStore(root).recent_model_events(limit=10000):
        meta = row.get("metadata") or {}
        target = str(row.get("callTarget") or "")
        if not meta.get("model") or not target or target == "model.task.outcome" or target == "unknown-tool":
            continue
        try:
            from datetime import datetime
            stamp = datetime.fromisoformat(str(row.get("createdAt")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if stamp >= cutoff:
            out.append(row)
    return out


def measure(root: str | Path, *, days: int = DAYS, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Counts per model and per family: tool -> calls, ok, wrong arguments, seconds (when timed)."""
    root = Path(root)
    rows = _rows(root, days) if rows is None else rows
    models: dict[str, dict[str, dict[str, Any]]] = {}
    families: dict[str, dict[str, dict[str, Any]]] = {}
    everyone: dict[str, dict[str, Any]] = {}
    for row in rows:
        meta = row.get("metadata") or {}
        model, tool = model_name(meta["model"]), tool_name(row["callTarget"])
        for table in (models.setdefault(model, {}), families.setdefault(family(model), {}), everyone):
            cell = table.setdefault(tool, {"calls": 0, "ok": 0, "argumentErrors": 0, "ms": [], "obstacles": {}})
            cell["calls"] += 1
            cell["ok"] += bool(row.get("ok"))
            cell["argumentErrors"] += row.get("argumentValid") is False
            if row.get("durationMs"):
                cell["ms"].append(int(row["durationMs"]))
            obstacle = meta.get("harnessObstacle")
            if obstacle:
                cell["obstacles"][obstacle] = cell["obstacles"].get(obstacle, 0) + 1
    return {"models": models, "families": families, "everyone": everyone, "rows": len(rows), "days": days}


def bounded_advice(work, *, while_waiting=None):
    """One guarded optional analytics worker per service; never queue behind a stuck reader."""
    from .connected_sessions.registry import parallel
    ok, value = parallel({"feedback": work}, ADVICE_BUDGET_SECONDS, guard="model-advice",
                         while_waiting=while_waiting)["feedback"]
    if ok:
        return "ready", value
    code = getattr(value, "code", "")
    return {"adapter_timeout": "deferred", "adapter_busy": "busy"}.get(code, "unavailable"), None


def _shared_measure(root: Path) -> dict[str, Any]:
    """Reuse one recent measured snapshot across sends, picker rows and native launches."""
    from .model_tool_intelligence import ToolFeedbackStore
    root = root.resolve()
    key = str(root)
    with _measure_lock:
        try:
            stat = ToolFeedbackStore(root).path.stat()
            signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        except OSError:
            signature = None
        cached = _measure_cache.get(key)
        now = time.monotonic()
        if cached and cached[0] == signature and now - cached[1] < 30:
            _measure_cache.move_to_end(key)
            return cached[2]
        data = measure(root)
        # Keep only the latest snapshot of each root, rather than one large dictionary per receipt append.
        _measure_cache[key] = (signature, now, data)
        _measure_cache.move_to_end(key)
        while len(_measure_cache) > 4:
            _measure_cache.popitem(last=False)
        return data


def _wilson(ok: int, calls: int) -> float:
    """Lower bound of the success rate: three calls that all worked rank below thirty that mostly worked."""
    if not calls:
        return 0.0
    z, p = 1.64, ok / calls
    return (p + z * z / (2 * calls) - z * math.sqrt(p * (1 - p) / calls + z * z / (4 * calls * calls))) / (1 + z * z / calls)


def _felt_rows(root: Path) -> list[dict[str, Any]]:
    try:
        from .tool_feelings import felt
        return felt(root)
    except Exception:  # noqa: BLE001 - no feelings yet is a normal state
        return []


def _felt(root: Path, model: str, rows=None) -> dict[str, int]:
    """Friction notes per tool (felt, never proof); a note naming this model counts double."""
    if rows is None:
        rows = _felt_rows(root)
    out: dict[str, int] = {}
    for row in rows:
        if row.get("kind") not in {"confusing", "slow", "missing", "misleading"}:
            continue
        weight = 2 if model_name(row.get("model") or "") == model else 1
        out[tool_name(row.get("tool") or "")] = out.get(tool_name(row.get("tool") or ""), 0) + weight
    return out


def _studies(root: Path, model: str) -> int:
    path = Path(__file__).resolve().parents[2] / "docs" / "research" / "results.jsonl"
    key = (str(path), model)
    if key in _cache:
        return _cache[key]
    count = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if model and model in line.lower():
                count += 1
    except OSError:
        pass
    _cache[key] = count
    return count


def _score(cell: dict[str, Any], friction: int) -> float:
    calls = cell["calls"]
    ms = sorted(cell["ms"])
    p50 = ms[len(ms) // 2] if ms else 0
    return (_wilson(cell["ok"], calls) - 0.5 * cell["argumentErrors"] / calls - min(0.2, p50 / 50000)
            - min(0.2, 0.05 * friction) + 0.02 * math.log1p(calls))


def _why(cell: dict[str, Any]) -> str:
    ms = sorted(cell["ms"])
    p50 = ms[len(ms) // 2] if ms else 0
    text = f"{cell['ok']} of {cell['calls']} worked"
    if cell["argumentErrors"]:
        text += f", {cell['argumentErrors']} wrong argument{'s' if cell['argumentErrors'] != 1 else ''}"
    if p50:
        text += f", about {p50 / 1000:.1f} s"
    return text


# ------------------------------------------------------------------------------------------ recommend

def recommend(root: str | Path, model: str, *, size: int = BELT_SIZE, measured: dict[str, Any] | None = None,
              day: str | None = None, felt_rows=None) -> dict[str, Any]:
    """The toolbelt for one model: ranked tools with reasons, one explore slot, struggles named, basis said."""
    root = Path(root)
    name = model_name(model)
    data = measured if measured is not None else _shared_measure(root)
    own = data["models"].get(name, {})
    fam = data["families"].get(family(name), {})
    count = lambda table: sum(cell["calls"] for cell in table.values())
    if count(own) >= OWN_CALLS:
        basis, table, said = "own", own, f"based on {count(own)} of its own tool calls"
    elif count(fam) >= OWN_CALLS:
        basis, table, said = "family", fam, f"based on {count(fam)} calls by {family(name).capitalize()} models, {count(own)} of its own"
    elif data["everyone"]:
        basis, table, said = "everyone", data["everyone"], f"based on {count(data['everyone'])} calls across all models, none of its own yet"
    else:
        basis, table, said = "none", {}, "no tool calls measured on this PC yet"
    friction = _felt(root, name, felt_rows)
    ranked = sorted(((tool, cell, _score(cell, friction.get(tool, 0))) for tool, cell in table.items()
                     if cell["calls"] >= MIN_TOOL_CALLS), key=lambda item: (-item[2], -item[1]["calls"], item[0]))
    belt = [{"tool": tool, "why": _why(cell), "calls": cell["calls"], "score": round(score, 3),
             **({"felt": friction[tool]} if friction.get(tool) else {})}
            for tool, cell, score in ranked if cell["ok"] / cell["calls"] >= 0.5][:max(1, size - 1)]
    chosen = {row["tool"] for row in belt}
    # Explore: a tool that works well for everyone but this model has barely tried; rotates by day.
    candidates = [tool for tool, cell, _ in sorted(((t, c, _score(c, 0)) for t, c in data["everyone"].items()
                                                    if c["calls"] >= MIN_TOOL_CALLS and c["ok"] / c["calls"] >= 0.7),
                                                   key=lambda item: -item[2])[:20]
                  if tool not in chosen and own.get(tool, {}).get("calls", 0) < MIN_TOOL_CALLS]
    explore = None
    if candidates:
        seed = int(hashlib.sha256((name + (day or time.strftime("%Y-%m-%d"))).encode()).hexdigest()[:8], 16)
        pick = candidates[seed % len(candidates)]
        explore = {"tool": pick, "why": f"rarely tried by this model ({own.get(pick, {}).get('calls', 0)} calls); "
                                        f"works for others ({_why(data['everyone'][pick])})"}
    struggles = [{"tool": tool, "why": _why(cell) + (" (" + max(cell["obstacles"], key=cell["obstacles"].get) + ")" if cell["obstacles"] else "")}
                 for tool, cell in sorted(own.items()) if cell["calls"] >= 5 and
                 (cell["ok"] / cell["calls"] < 0.5 or cell["argumentErrors"] / cell["calls"] > 0.3)]
    label = _label(name) if name else "this model"
    tools = [row["tool"] for row in belt] + ([explore["tool"]] if explore else [])
    if tools:
        line = f"Works best on {label}: " + ", ".join(row["tool"] for row in belt[:3]) + f". {said[:1].upper() + said[1:]}."
    else:
        line = f"No tool results for {label} yet: it starts with Neyvia's usual tools and learns from its first turns."
    studies = _studies(root, name)
    return {"schema": SCHEMA, "model": name, "label": label, "family": family(name), "basis": basis, "calls": count(table),
            "ownCalls": count(own), "belt": belt, "explore": explore, "struggles": struggles, "tools": tools,
            "line": line, "studies": studies, "catalogReachable": True, "days": data["days"],
            "note": "Recommended tools come first; every other tool stays reachable through neyvia.tools.search."}


def picker_lines(root: str | Path, models: list[str]) -> dict[str, dict[str, Any]]:
    """One measured line per picker model, from a single read of the counts (cached on the feedback file). The lines
    are kept as long as those counts are: every Neyvia chat list asked for them again, and scoring every tool for
    every model took 4% of the service's one interpreter (18 Dec)."""
    root = Path(root)
    data = _shared_measure(root)
    key = (str(root), tuple(models), time.strftime("%Y-%m-%d"))
    with _measure_lock:
        held = _picker_cache.get(key)
    if held is not None and held[0] is data and time.monotonic() - held[1] < 30:
        return {model: {**line, "tools": list(line["tools"])} for model, line in held[2].items()}
    felt_rows = _felt_rows(root)
    out = {}
    for model in models:
        row = recommend(root, model, measured=data, felt_rows=felt_rows)
        out[model] = {"line": row["line"], "basis": row["basis"], "calls": row["calls"], "tools": row["tools"][:4]}
    with _measure_lock:
        if len(_picker_cache) >= 16:
            _picker_cache.pop(next(iter(_picker_cache)))
        _picker_cache[key] = (data, time.monotonic(), {model: {**line, "tools": list(line["tools"])} for model, line in out.items()})
    return out


def turn_line(root: str | Path, model: str, asked: str = "") -> str:
    """The line a chat on this model gets before its message: its belt first, the full catalog still there."""
    if len(str(asked or "").strip()) < 40:
        return ""  # greetings and one-liners get no toolbelt
    try:
        row = recommend(root, model)
    except Exception:  # noqa: BLE001 - a missing store never blocks a turn
        return ""
    if not row["tools"] or row["basis"] == "none":
        return ""
    return ("Neyvia toolbelt for " + row["label"] + " (measured, " + row["basis"] + " basis, " + str(row["calls"])
            + " calls): try " + ", ".join(row["tools"][:6]) + " first. Every other tool stays reachable through "
            "neyvia.tools.search.\n\n")


def belt_env(root: str | Path, model: str) -> dict[str, str]:
    try:
        row = recommend(root, model)
    except Exception:  # noqa: BLE001
        return {}
    return {ENV: ",".join(row["tools"][:8])} if row["tools"] and row["basis"] != "none" else {}


def belt_first(rows: list[dict[str, Any]], belt: str | None = None) -> list[dict[str, Any]]:
    """Search results with this chat's belt tools first among the matches; nothing is dropped."""
    import os
    names = [tool_name(name) for name in str(belt if belt is not None else os.environ.get(ENV, "")).split(",") if name.strip()]
    if not names:
        return rows
    order = {name: index for index, name in enumerate(names)}
    return sorted(rows, key=lambda row: order.get(tool_name(str(row.get("name") or "")), len(order)))


# ------------------------------------------------------------------------------------------ tool

DEFINITIONS = [
    ("toolbelt.recommend", "The measured toolbelt for a model: the tools that worked best for it (own numbers, else its "
     "family's, else everyone's), one rarely-tried tool to explore, the tools it struggled with and why, and the plain "
     "line the model picker shows. Read-only; never restricts tools.",
     {"model": {"type": "string", "description": "A model id or picker route, e.g. gemini-4-neon"},
      "size": {"type": "integer", "minimum": 2, "maximum": 12}}, ["model"]),
    ("toolbelt.check", "Run the toolbelt contracts on stand-in measurements: no model call, about a second.", {}, []),
]
MUTABILITY = {"toolbelt.recommend": "read", "toolbelt.check": "read"}


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "toolbelt.check":
        from .model_toolbelt_contracts import self_check
        return self_check()
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    return recommend(root, str(args.get("model") or ""), size=int(args.get("size") or BELT_SIZE))


if __name__ == "__main__":
    import sys
    print(json.dumps(recommend(Path(sys.argv[1]), sys.argv[2]), indent=1))
