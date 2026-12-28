"""How the tools felt: agents say, at the end of a working turn, what was confusing, slow, missing or misleading.

This is the agent's own impression, kept apart from everything Neyvia measures. Every record is marked
``"mark": "felt"`` and ``"proof": false``; nothing here may be quoted as evidence that work passed.

Three things grow from normal use, with no extra work for Paul:

* records: one short step after a working turn (the Claude Code mod's stop gate asks once, the outside-agent pack takes
  ``felt`` on its final report, and any agent may call ``neyvia.feelings.record``);
* the tool friction board (``neyvia.feelings.board``, the "How tools feel" screen): per tool, what agents felt next to
  what Neyvia measured (calls, wrong-argument errors, corrections), in plain words;
* the to-do list: what agents asked a tool to do better (``better`` on a felt note) stays on the board, per tool, until
  someone closes it. Of the 202 sentences agents wrote by 15 Dec, 199 were wishes ("say that...", "return the..."),
  and 12 of them had replaced a whole description, so agents could no longer read what those tools were;
* added lines: a tool's own description is written in code and always comes first. When agents in two different chats
  found a tool confusing and one of them wrote a sentence that says what the tool does (``describes``), that sentence
  is added after it. ``neyvia.feelings.undo`` takes it off, and it is never added again.

Store: <state>/.neyvia/feelings/ (felt.jsonl, asks.jsonl, rewrites.json). NEYVIA_FEELINGS=0 switches all of it off;
the board's "Stop asking" switch stops only the end-of-turn question.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .state_recovery import read_quietly, read_saved

SCHEMA = "neyvia.tool-feelings.v1"
SWITCH = "NEYVIA_FEELINGS"
KINDS = ("confusing", "slow", "missing", "misleading", "good")
FRICTION = {"confusing", "slow", "missing", "misleading"}
REWRITE_KINDS = {"confusing", "misleading", "missing"}
PROMOTE_CHATS = 2            # friction on one tool from two different chats can add one line to its description
MIN_TOOLS = 3                # a turn with fewer tool calls (and no failure, no Neyvia tool) is not asked
ANSWER_WINDOW_SECONDS = 600  # an answer under another chat id still answers the latest open question
COOLDOWN_SECONDS = 30 * 60   # at most one question per chat per half hour
DAILY_ASKS = 60              # and at most this many questions a day across all chats
MAX_NOTES = 8
WORDS = 300
FELT_NOTE = "Kept as felt (how the tools seemed to this agent), never as proof that anything works."
_LOCK = threading.RLock()
_cache: dict[str, tuple[float, Any]] = {}
# A sentence about the tool starts with what it does ("Reads...", "Draws..."). A wish starts with an order ("Say...",
# "Return...") or says what should change. Anything unclear is a wish: it goes on the to-do list, never in a description.
_DOES = re.compile(r"^(?:This tool )?(?:Adds|Answers|Applies|Asks|Builds|Captures|Changes|Checks|Cleans|Compares|Converts|Copies|"
                   r"Creates|Cuts|Draws|Edits|Exports|Finds|Gives|Imports|Keeps|Lists|Loads|Makes|Measures|Moves|Opens|Plays|"
                   r"Publishes|Puts|Reads|Records|Removes|Renders|Reports|Returns|Runs|Saves|Searches|Sends|Shows|Starts|Stops|"
                   r"Takes|Tells|Turns|Updates|Waits|Watches|Writes)\b", re.I)
_WISH = re.compile(r"\b(?:should|could|would|must|needs? to|please|ought|wish|instead of|rather than|does not say|doesn't say|"
                   r"say|show|return|name|accept|add|let|make|tell|list|warn|print|report(?= the| whether| when| what))\b", re.I)
# Words that make a description harder for an agent to pick a tool by; a proposed sentence with them is not applied.
_JARGON = re.compile(r"\b(?:invariant|semantic|fail[- ]closed|receipt integrity|CL\s?1(?:\.1)?|PROOFS-|C7[a-z]|idempotent|"
                     r"monotonic|admission|frontier)\b", re.I)


def enabled() -> bool:
    return os.environ.get(SWITCH, "1") != "0"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def folder(root: str | Path) -> Path:
    from .ui_command_bus import state_root
    return state_root(Path(root)) / ".neyvia" / "feelings"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return []
    key = str(path)
    hit = _cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a torn last line from a crash is skipped, never fatal
        if isinstance(row, dict):
            rows.append(row)
    _cache[key] = (stamp, rows)
    return rows


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def _state(root: str | Path, read=read_quietly) -> dict[str, Any]:
    path = folder(root) / "rewrites.json"
    empty = {"schema": SCHEMA, "asking": True, "history": [], "refused": {}}
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        stamp = None
    hit = _cache.get(str(path))
    if hit and hit[0] == stamp:
        return hit[1]
    data = read(path, root, "What agents changed in the descriptions of Neyvia's tools could not be read, so the descriptions are back to normal.",
                instead=empty, whole=lambda saved: isinstance(saved.get("history"), list))
    if data is None:
        return empty
    _cache[str(path)] = (stamp, data)
    return data


def _save_state(root: str | Path, data: dict[str, Any]) -> None:
    path = folder(root) / "rewrites.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temp, path)
    _cache.pop(str(path), None)


# ---------------------------------------------------------------- tool names

# The front door every agent sees first: discovery and the outside-session pack verbs (18 Nov: a felt note on
# tools_search landed as "Agent's own tool" because these are host verbs, not registry specs).
FRONT_DOOR = {"tools_search": "neyvia.tools.search", "tools.search": "neyvia.tools.search",
              "tools_describe": "neyvia.tools.describe", "tools.describe": "neyvia.tools.describe",
              "tools_call": "neyvia.tools.call", "tools.call": "neyvia.tools.call",
              "pack_context": "neyvia.pack.context", "pack_inbox": "neyvia.pack.inbox", "pack_report": "neyvia.pack.report"}
_names: dict[str, Any] = {}


def _registered(root: str | Path) -> dict[str, str]:
    """mcp-style and short names -> registered neyvia.* names (built once per process, refreshed every 10 minutes)."""
    hit = _names.get(str(root))
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    mapping: dict[str, str] = {}
    try:
        from .native_tools import NativeToolRegistry
        for spec in NativeToolRegistry(Path(root))._specs.values():
            name = spec.name
            mapping[name] = name
            short = name.removeprefix("neyvia.")
            mapping[short] = name
            mapping[re.sub(r"[^A-Za-z0-9_-]", "_", short)[:64]] = name
    except Exception:  # noqa: BLE001 - names stay as given when the registry cannot load
        mapping = {}
    for alias, name in FRONT_DOOR.items():  # discovery and pack verbs are not registry specs but are Neyvia's tools
        mapping.setdefault(alias, name)
    _names[str(root)] = (time.monotonic(), mapping)
    return mapping


def tool_name(root: str | Path, raw: Any) -> str:
    text = " ".join(str(raw or "").split())[:120]
    if not text:
        return "(no tool)"
    bare = re.sub(r"^mcp__(?:plugin_neyvia_)?neyvia__", "", text)
    return _registered(root).get(bare) or _registered(root).get(text) or text


# ---------------------------------------------------------------- records

def _clean(value: Any, limit: int = WORDS) -> str:
    return " ".join(str(value or "").split())[:limit]


def validate(args: dict[str, Any]) -> tuple[list[dict[str, str]], bool]:
    if not isinstance(args, dict):
        raise ValueError("Send an object: notes=[{tool, kind, words, better?}] or none=true.")
    nothing = args.get("none") is True
    notes = args.get("notes")
    if notes is None and nothing:
        return [], True
    if not isinstance(notes, list) or not notes:
        raise ValueError("Send notes=[{tool, kind, words}] (kind is one of " + ", ".join(KINDS) + "), or none=true when nothing stood out.")
    clean = []
    for row in notes[:MAX_NOTES]:
        if not isinstance(row, dict):
            raise ValueError("Each note is an object: {tool, kind, words, better?}.")
        kind = str(row.get("kind") or "").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)} (got {kind or 'nothing'}).")
        words = _clean(row.get("words"))
        if len(words) < 3:
            raise ValueError("Each note needs words: what happened, in a sentence.")
        clean.append({"tool": _clean(row.get("tool"), 120), "kind": kind, "words": words,
                      **({"better": _clean(row.get("better"))} if _clean(row.get("better")) else {})})
    return clean, False


def record(root: str | Path, args: dict[str, Any], *, session: str = "", harness: str = "", source: str = "tool") -> dict[str, Any]:
    if not enabled():
        return {"ok": True, "recorded": 0, "off": True, "note": "Tool feelings are switched off on this PC (NEYVIA_FEELINGS=0)."}
    notes, nothing = validate(args)
    turn = _clean(args.get("turn") or args.get("turnId"), 120)
    at = _now()
    session = _clean(session or args.get("session"), 200) or "unknown"
    base = {"schema": SCHEMA, "mark": "felt", "proof": False, "at": at, "session": session,
            "harness": _clean(harness or args.get("harness"), 40) or "unknown", "source": source, "turn": turn}
    if _clean(args.get("model"), 120):
        base["model"] = _clean(args.get("model"), 120)  # lets the per-model toolbelts weigh this model's own notes
    rows = []
    with _LOCK:
        path = folder(root) / "felt.jsonl"
        if nothing:
            rows.append({**base, "id": _id(base, "none"), "none": True})
        for note in notes:
            row = {**base, **note, "tool": tool_name(root, note["tool"]) if note["tool"] else "(no tool)"}
            row["id"] = _id(row, note["words"])
            rows.append(row)
        for row in rows:
            _append(path, row)
        _mark_answered(root, session, at)
        applied = rewrite_pass(root)
    return {"ok": True, "recorded": len(rows), "mark": "felt", "proof": False, "note": FELT_NOTE,
            "addedLines": [{"tool": row["tool"], "line": row["after"]} for row in applied]}


def _id(row: dict[str, Any], salt: str) -> str:
    return "felt-" + hashlib.sha256((row["session"] + row["at"] + str(row.get("tool")) + salt).encode()).hexdigest()[:12]


def felt(root: str | Path) -> list[dict[str, Any]]:
    return [row for row in _read_jsonl(folder(root) / "felt.jsonl") if row.get("mark") == "felt"]


# ---------------------------------------------------------------- the end-of-turn question

# The one line that closes the feelings step. A turn ending with no text makes Claude Code ask the model to "continue
# and produce a user-visible response", and it repeated its whole answer (11 Dec, L4 and B5 takes); the chat hides
# exactly this line (web nxTransparencyModel FELT_MARK).
FELT_MARK = "Tools noted."

ASK = ("Neyvia, one short separate step (kept as felt, never as proof): how did the tools feel this turn? "
       "Call Neyvia's remember tool once (it needs no approval) with do=\"felt\" and "
       "notes=[{tool, kind, words}] where kind is confusing, slow, missing, misleading or good: only what really stood out, "
       "a sentence each. Add better when one change would have saved you time: it goes on that tool's to-do list. "
       "Nothing stood out: send none=true. Your answer above stands, so do not repeat it: end your turn with "
       f"only the line {FELT_MARK} (Neyvia hides that line from the chat).")


def _asks(root: str | Path) -> list[dict[str, Any]]:
    return _read_jsonl(folder(root) / "asks.jsonl")


def _mark_answered(root: str | Path, session: str, at: str) -> None:
    rows = _asks(root)[-400:]
    done = {row.get("askId") for row in rows if row.get("answered")}
    waiting = [row for row in rows if row.get("id") and row["id"] not in done]
    match = next((row for row in reversed(waiting) if row.get("session") == session), None)
    if match is None:  # a scoped Neyvia run answers under its Neyvia chat id, not the Claude Code session the gate saw
        recent = time.time() - ANSWER_WINDOW_SECONDS
        match = next((row for row in reversed(waiting) if float(row.get("epoch") or 0) >= recent), None)
    if match is not None:
        _append(folder(root) / "asks.jsonl", {"session": session, "askId": match["id"], "answered": at})


_BOOKKEEPING = re.compile(r"^(?:ToolSearch|mcp__(?:plugin_neyvia_)?neyvia__pack_(?:context|inbox|report))$")


def stop_ask(root: str | Path, body: dict[str, Any]) -> str | None:
    """The question to hand back at a Claude Code stop, or None to let the stop go on."""
    if not enabled() or not _state(root).get("asking", True):
        return None
    if body.get("stopHookActive") is True:
        return None  # already continuing from a block this turn: never stack a second question
    session = _clean(body.get("session"), 200)
    if not session:
        return None
    tools = int(body.get("tools") or 0)
    neyvia = int(body.get("neyviaTools") or 0)
    failed = int(body.get("toolErrors") or 0)
    if tools < MIN_TOOLS and not neyvia and not failed:
        return None
    names = {str(name) for name in (body.get("toolNames") or [])}
    if not failed and names and all(_BOOKKEEPING.search(name) for name in names):
        # 11 Dec: a turn whose only tools were loading and the pack's lifecycle calls has nothing to say about how tools
        # felt; asking anyway added an approval card and a second "I logged the note" reply to a plain answer.
        return None
    now = time.time()
    with _LOCK:
        asks = _asks(root)
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        if sum(1 for row in asks if str(row.get("at", "")).startswith(today) and row.get("id")) >= DAILY_ASKS:
            return None
        for row in reversed(asks[-400:]):
            if row.get("session") == session and row.get("id"):
                if now - float(row.get("epoch") or 0) < COOLDOWN_SECONDS:
                    return None
                break
        ask = {"id": "ask-" + hashlib.sha256(f"{session}{now}".encode()).hexdigest()[:12], "session": session, "at": _now(),
               "epoch": now, "tools": tools, "neyviaTools": neyvia, "toolErrors": failed,
               "toolNames": [_clean(name, 80) for name in (body.get("toolNames") or [])[:20]]}
        _append(folder(root) / "asks.jsonl", ask)
    return ASK


# ---------------------------------------------------------------- added lines and the to-do list

def describes(text: str) -> bool:
    """Whether a sentence says what the tool does, so it may stand after the tool's own description."""
    return bool(_DOES.match(text)) and not _WISH.search(text)


def plain_enough(text: str, before: str = "") -> str | None:
    """None when the proposed description can be applied, else the plain reason it cannot."""
    if not describes(text):
        return "asks for a change to the tool instead of saying what it does"
    if len(text) < 25:
        return "too short to say what the tool does and when to use it"
    if len(text) > WORDS:
        return "longer than one or two sentences"
    if "```" in text or "\n" in text:
        return "not plain prose"
    if _JARGON.search(text):
        return "uses internal words an agent cannot pick a tool by"
    if " ".join(text.split()).casefold() == " ".join(str(before).split()).casefold():
        return "the same as the current description"
    return None


def _authored(root: str | Path) -> dict[str, str]:
    """Registered tool -> its authored description (built once per process, refreshed every 10 minutes)."""
    key = "authored:" + str(root)
    hit = _names.get(key)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    try:
        from .native_tools import NativeToolRegistry
        mapping = {spec.name: spec.description for spec in NativeToolRegistry(Path(root))._specs.values()}
    except Exception:  # noqa: BLE001
        mapping = {}
    _names[key] = (time.monotonic(), mapping)
    return mapping


def active(root: str | Path) -> dict[str, dict[str, Any]]:
    """tool -> the added line in force (latest, not undone). Read through ``describes`` every time, so a wish that an
    older Neyvia stored as a rewrite stops applying without touching the stored history."""
    found: dict[str, dict[str, Any]] = {}
    for row in _state(root)["history"]:
        if not row.get("undoneAt") and describes(str(row.get("after") or "")):
            found[row["tool"]] = row  # the latest sentence wins; undone ones never count
    return found


def todo(root: str | Path, *, limit: int = 60) -> list[dict[str, Any]]:
    """What agents asked the tools to do better and nobody closed yet, most asked-about tools first."""
    closed = set(_state(root).get("closed") or [])
    tools: dict[str, dict[str, Any]] = {}
    for row in felt(root):
        text = str(row.get("better") or "")
        if not text or describes(text) or row.get("id") in closed:
            continue
        name = tool_name(root, row.get("tool")) if row.get("tool") else "(no tool)"
        item = tools.setdefault(name, {"tool": name, "chats": set(), "asks": []})
        item["chats"].add(row.get("session"))
        item["asks"].append({"id": row.get("id"), "ask": text, "because": row.get("words"), "kind": row.get("kind"), "at": row.get("at"), "session": row.get("session")})
    ranked = sorted(tools.values(), key=lambda item: (item["tool"].startswith("neyvia.") is False, -len(item["chats"]), item["tool"]))
    return [{"tool": item["tool"], "chats": len(item["chats"]), "asks": sorted(item["asks"], key=lambda a: str(a["at"]), reverse=True)}
            for item in ranked[:limit]]


def rewrite_pass(root: str | Path, *, authored: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Add one line after a tool's own description where friction repeats across chats. Returns what it added."""
    if not enabled():
        return []
    rows = felt(root)
    data = _state(root, read_saved)
    current = active(root)
    refused = data.get("refused") or {}
    authored = authored if authored is not None else None
    applied: list[dict[str, Any]] = []
    by_tool: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("kind") in REWRITE_KINDS and str(row.get("tool", "")).startswith("neyvia."):
            by_tool.setdefault(row["tool"], []).append(row)
    for tool, notes in by_tool.items():
        since = max([str(current.get(tool, {}).get("at", ""))] + [str(h.get("undoneAt", "")) for h in data["history"] if h.get("tool") == tool])
        fresh = [row for row in notes if str(row.get("at", "")) > since]
        if len({row.get("session") for row in fresh}) < PROMOTE_CHATS:
            continue
        if authored is None:
            authored = _authored(root)
        if tool not in authored:
            continue
        before = authored[tool]
        # The line is read by every model, so it is never the sentence of a chat that stays on this PC.
        from .chat_reading import stays_here
        proposals = [row for row in reversed(fresh) if row.get("better") and not stays_here(root, row.get("session"))]
        chosen = next((row for row in proposals if plain_enough(row["better"], before) is None
                       and row["better"] not in refused.get(tool, [])), None)
        if chosen is None:
            continue
        entry = {"id": "rw-" + hashlib.sha256((tool + chosen["better"] + _now()).encode()).hexdigest()[:12], "tool": tool,
                 "before": before, "authored": authored[tool], "after": chosen["better"], "at": _now(),
                 "because": [row["id"] for row in fresh][-10:], "chats": len({row.get("session") for row in fresh}),
                 "mark": "felt", "why": "Agents in different chats found this tool's description " +
                 " or ".join(sorted({row["kind"] for row in fresh})) + "; one of them wrote this sentence."}
        data["history"].append(entry)
        applied.append(entry)
    if applied:
        _save_state(root, data)
    return applied


def undo(root: str | Path, tool: str = "", *, close: str = "") -> dict[str, Any]:
    if close:
        with _LOCK:
            row = next((item for item in felt(root) if item.get("id") == close and item.get("better")), None)
            if row is None:
                return {"ok": False, "error": f"No to-do has the id {close}. neyvia.feelings.board lists them under todo."}
            data = _state(root, read_saved)
            if close not in data.setdefault("closed", []):
                data["closed"].append(close)
                _save_state(root, data)
        return {"ok": True, "closed": close, "tool": row.get("tool"), "ask": row["better"]}
    if not tool:
        return {"ok": False, "error": "Send tool to take its added line off, or close with a to-do id from neyvia.feelings.board."}
    tool = tool_name(root, tool)
    with _LOCK:
        data = _state(root, read_saved)
        current = active(root).get(tool)
        if not current:
            return {"ok": False, "error": f"{tool} has no added line: agents read its own description."}
        for row in data["history"]:
            if row.get("id") == current["id"]:
                row["undoneAt"] = _now()
        data.setdefault("refused", {}).setdefault(tool, []).append(current["after"])
        _save_state(root, data)
    return {"ok": True, "tool": tool, "description": current["authored"], "removed": current["after"],
            "note": "Agents read the tool's own description alone within two minutes; this sentence will not be added again."}


def set_asking(root: str | Path, asking: bool) -> dict[str, Any]:
    with _LOCK:
        data = _state(root, read_saved)
        data["asking"] = bool(asking)
        _save_state(root, data)
    return {"ok": True, "asking": bool(asking)}


def overlay(root: str | Path, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows with an added line carry it after the tool's own description, which is never shortened or replaced."""
    if not enabled():
        return rows
    try:
        current = active(root)
    except Exception:  # noqa: BLE001 - a damaged store never breaks the catalog
        return rows
    if not current:
        return rows
    result = []
    for row in rows:
        hit = current.get(str(row.get("name") or ""))
        # When the tool's own description changed (its behaviour changed), the sentence written next to the old text goes.
        if hit and hit.get("authored", row.get("description")) == row.get("description"):
            own = str(row.get("description") or "").rstrip()
            row = {**row, "description": f"{own} Agents add: {hit['after']}", "descriptionNote": "The last sentence came from agents who used it; neyvia.feelings.undo takes it off."}
        result.append(row)
    return result


# ---------------------------------------------------------------- the board

def _aliases(name: str) -> tuple[str, ...]:
    """Every name a tool's calls are recorded under.

    A Neyvia tool reached over the MCP server named "neyvia" is recorded as "neyvia.<tool>" ("neyvia.neyvia.cl" for
    neyvia.cl); one reached through tools_call is recorded under the name the agent passed, often without "neyvia.";
    Claude's direct calls before 11 Dec were recorded as "mcp__neyvia__<tool>"."""
    short = name.removeprefix("neyvia.")
    return tuple(dict.fromkeys((name, "neyvia." + name, short, "mcp__neyvia__" + re.sub(r"[^A-Za-z0-9_-]", "_", short))))


def _measured_for(measured: dict[str, Any], name: str) -> dict[str, Any] | None:
    """Calls recorded for a tool under any of its names (_aliases); a lookup by the plain name alone found nothing,
    so every Neyvia tool read "no calls recorded"."""
    rows = [measured[key] for key in _aliases(name) if measured.get(key)]
    if len(rows) < 2:
        return rows[0] if rows else None
    total = {key: sum(row.get(key) or 0 for row in rows) for key in ("calls", "successes", "argumentErrors", "userCorrections")}
    total["p50LatencyMs"] = max(rows, key=lambda row: row.get("calls") or 0).get("p50LatencyMs")
    return total


def board(root: str | Path, *, limit: int = 40) -> dict[str, Any]:
    rows = felt(root)
    asks = _asks(root)
    asked = [row for row in asks if row.get("id")]
    answered = {row.get("askId") for row in asks if row.get("answered")}
    current = active(root)
    tools: dict[str, dict[str, Any]] = {}
    missing = []
    for row in rows:
        if row.get("none"):
            continue
        name = tool_name(root, row.get("tool")) if row.get("tool") else "(no tool)"  # older rows: names mapped later
        if row.get("kind") == "missing" and name in {"(no tool)", ""}:
            missing.append({"words": row["words"], "at": row["at"], "harness": row.get("harness"), "session": row.get("session")})
            continue
        item = tools.setdefault(name, {"tool": name, "felt": {kind: 0 for kind in KINDS}, "chats": set(), "latest": []})
        item["felt"][row["kind"]] += 1
        item["chats"].add(row.get("session"))
        item["latest"].append({"kind": row["kind"], "words": row["words"], "at": row["at"], "harness": row.get("harness"), "session": row.get("session")})
    asks_of = {item["tool"]: item["asks"] for item in todo(root, limit=500)}
    try:  # each tool's own latest calls, under its plain and its MCP-server name
        from .model_tool_intelligence import ToolFeedbackStore
        from .ui_command_bus import state_root
        measured = ToolFeedbackStore(state_root(Path(root))).for_targets(
            [alias for name in tools for alias in _aliases(name)])
    except Exception:  # noqa: BLE001 - the measured side is optional
        measured = {}
    out = []
    for name, item in tools.items():
        friction = sum(item["felt"][kind] for kind in FRICTION)
        stats = _measured_for(measured, name)
        rewrite = current.get(name)
        out.append({"tool": name, "kind": "Neyvia tool" if name.startswith("neyvia.") else "Agent's own tool",
                    "felt": item["felt"], "friction": friction, "chats": len(item["chats"]),
                    "latest": sorted(item["latest"], key=lambda r: r["at"], reverse=True)[:5],
                    "todo": asks_of.get(name, []),
                    "measured": {key: stats[key] for key in ("calls", "argumentErrors", "userCorrections", "p50LatencyMs") if key in stats} if stats else None,
                    "added": {"text": rewrite["after"], "own": rewrite["authored"], "at": rewrite["at"], "why": rewrite["why"]} if rewrite else None})
    out.sort(key=lambda r: (-r["friction"], -r["chats"], r["tool"]))
    return {"schema": SCHEMA, "mark": "felt", "proof": False, "on": enabled(), "asking": _state(root).get("asking", True),
            "explain": "What agents said about the tools at the end of their turns. This is how the tools felt to them, "
                       "not proof; measured numbers come from Neyvia's own records of the calls.",
            "totals": {"notes": sum(1 for row in rows if not row.get("none")), "nothingToReport": sum(1 for row in rows if row.get("none")),
                       "chats": len({row.get("session") for row in rows}), "asked": len(asked),
                       "answered": sum(1 for row in asked if row["id"] in answered),
                       "addedLines": len(current), "todo": sum(len(asks) for asks in asks_of.values())},
            "tools": out[:max(1, min(int(limit), 200))], "missing": sorted(missing, key=lambda r: r["at"], reverse=True)[:20]}


# ---------------------------------------------------------------- registry

RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "notes": {"type": "array", "maxItems": MAX_NOTES, "items": {"type": "object", "properties": {
            "tool": {"type": "string", "description": "The tool's name as you called it; leave empty for a tool you wished existed."},
            "kind": {"type": "string", "enum": list(KINDS)},
            "words": {"type": "string", "maxLength": WORDS, "description": "What happened, in one sentence."},
            "better": {"type": "string", "maxLength": WORDS, "description": "Optional: the one change that would have helped. It goes on the tool's to-do list."}},
            "required": ["kind", "words"], "additionalProperties": False}},
        "none": {"type": "boolean", "description": "True when nothing about the tools stood out this turn."},
        "turn": {"type": "string"},
    },
    "additionalProperties": False,
}


def _caller() -> str:
    try:
        from .chat_work import CALLER_CHAT
        return str(CALLER_CHAT.get() or "")
    except Exception:  # noqa: BLE001
        return ""


def register_tools(registry, spec_type) -> None:
    root = registry.root
    specs = [
        ("neyvia.feelings.record",
         "Say how the tools felt this turn (confusing, slow, missing, misleading or good), with the one change that would have helped; "
         "kept as felt, never proof. Use when Neyvia asks at the end of a turn, or whenever a tool got in your way.",
         RECORD_SCHEMA, "none", lambda args: record(root, args, session=_caller(), source="tool")),  # the agent's own note, like remember note
        ("neyvia.feelings.board",
         "Read the tool friction board: per tool, what agents felt next to measured calls and errors, and the to-do list of "
         "changes they asked for. Use to see which tools confuse agents before changing one.",
         {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200}}, "additionalProperties": False},
         "read", lambda args: board(root, limit=int(args.get("limit") or 40))),
        ("neyvia.feelings.undo",
         "Close a to-do on the tool friction board (close: its id), or take off the line agents added after a tool's "
         "description (tool: its name); a line taken off is never added again.",
         {"type": "object", "properties": {"tool": {"type": "string", "description": "Take this tool's added line off."},
                                           "close": {"type": "string", "description": "A to-do id from neyvia.feelings.board."}}, "additionalProperties": False},
         "workspace_write", lambda args: undo(root, str(args.get("tool") or ""), close=str(args.get("close") or ""))),
        ("neyvia.feelings.asking",
         "Turn the end-of-turn question about how the tools felt on or off (records and the board stay).",
         {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"], "additionalProperties": False},
         "workspace_write", lambda args: set_asking(root, bool(args.get("on")))),
    ]
    for name, description, schema, mutability, handler in specs:
        registry._specs[name] = spec_type(name=name, description=description, category="tools", input_schema=schema,
                                          mutability_class=mutability, parallel_safe=name != "neyvia.feelings.undo")
        registry._handlers[name] = handler
