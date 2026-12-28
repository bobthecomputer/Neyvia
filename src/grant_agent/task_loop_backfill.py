"""Teach the task loop from Paul's existing Claude Code transcripts (~/.claude/projects), in the order things happened.

Only Paul's own prompts count: turns the desktop app marks as human (turnOrigin "human", entrypoint claude-desktop). Proof
runs typed by scripts (cli entrypoint), task notifications, other sessions' messages and resumed-summary prompts are skipped.
Each prompt becomes one run: its tokens, cost, model, seconds, tool calls and edits are summed over the assistant work up to
Paul's next prompt, and that next prompt settles the outcome, exactly as the live hooks do. Imported runs are on the "base"
arm (no playbook existed then), so they form the baseline the playbooks are measured against.
"""
from __future__ import annotations

import collections
import json
import os
import time
from datetime import datetime
from pathlib import Path

from .task_loop import TaskLoop, strip_reminders

EDIT_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}


def _stamp(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _human(entry: dict) -> bool:
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta"):
        return False
    if entry.get("turnOrigin") != "human" or entry.get("entrypoint") != "claude-desktop":
        return False
    content = (entry.get("message") or {}).get("content")
    return not (isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def turns(path: Path) -> list[dict]:
    """Paul's prompts in one transcript, each with the assistant work it caused."""
    out: list[dict] = []
    current = None
    usage: dict[str, dict] = {}
    with open(path, encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            if '"user"' not in line and '"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("isSidechain"):
                continue
            if _human(entry):
                if current is not None:
                    current["usage"] = list(usage.values())
                    out.append(current)
                at = _stamp(entry.get("timestamp"))
                if at is None:
                    current = None
                    continue
                current = {"session": entry.get("sessionId") or path.stem, "uuid": entry.get("uuid") or f"{path.stem}-{len(out)}",
                           "at": at, "end": at, "text": strip_reminders(_text((entry.get("message") or {}).get("content"))),
                           "answer": "", "tools": 0, "edits": 0, "models": collections.Counter(), "status": "completed", "project": path.parent.name}
                usage = {}
                continue
            if current is None or entry.get("type") != "assistant":
                continue
            message = entry.get("message") or {}
            at = _stamp(entry.get("timestamp"))
            if at:
                current["end"] = max(current["end"], at)
            model = message.get("model")
            if isinstance(model, str) and not model.startswith("<"):
                current["models"][model] += 1
            if isinstance(message.get("usage"), dict):
                usage[str(message.get("id") or entry.get("uuid"))] = message["usage"]  # streamed copies: the last one wins
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    current["tools"] += 1
                    current["edits"] += block.get("name") in EDIT_TOOLS
                elif block.get("type") == "text" and block.get("text", "").strip():
                    current["answer"] = block["text"]
    if current is not None:
        current["usage"] = list(usage.values())
        out.append(current)
    return out


def _sum_usage(rows: list[dict]) -> dict:
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {k: sum(int(r.get(k) or 0) for r in rows if isinstance(r.get(k), int)) for k in keys}


def _kinds(loop: TaskLoop) -> list[str]:
    with loop.db() as db:
        return [r["kind"] for r in db.execute("SELECT DISTINCT kind FROM runs WHERE human=1")]


def backfill(loop: TaskLoop, args: dict | None = None) -> dict:
    args = args or {}
    projects = Path(str(args.get("projects") or Path.home() / ".claude" / "projects")).expanduser()
    since = _stamp(args["since"]) if args.get("since") else None
    until = _stamp(args["until"]) if args.get("until") else None  # a time split: nothing from this moment on is imported
    limit = int(args.get("limit") or 100000)
    started = time.perf_counter()
    found = []
    for path in sorted(projects.glob("*/*.jsonl")):
        if since and path.stat().st_mtime < since:
            continue
        found.extend(t for t in turns(path) if t["text"] and (since is None or t["at"] >= since) and (until is None or t["at"] < until))
    found.sort(key=lambda t: t["at"])
    with loop.db() as db:
        known = {r["id"] for r in db.execute("SELECT id FROM runs WHERE source='claude-code-history'")}
    imported = skipped = 0
    try:
        for turn in found[:limit]:
            run = "cc-" + str(turn["uuid"]).replace("-", "")[:20]
            if run in known:  # already imported, or the same prompt copied into a resumed session's file
                skipped += 1
                continue
            known.add(run)
            loop.clock = lambda at=turn["at"]: at
            started_run = loop.begin(source="claude-code-history", session="claude-code:" + turn["session"], text=turn["text"],
                                     human=True, runtime="claude-code", arm="base", run_id=run)
            if not started_run["human"]:
                skipped += 1
                continue
            loop.clock = lambda at=turn["end"]: at
            model = turn["models"].most_common(1)[0][0] if turn["models"] else ""
            loop.finish(run, status=turn["status"], answer=turn["answer"], model=model, runtime="claude-code", usage=_sum_usage(turn["usage"]),
                        seconds=round(turn["end"] - turn["at"], 1), tools=turn["tools"], edits=turn["edits"])
            imported += 1
    finally:
        loop.clock = time.time
    settled = loop.settle_quiet()
    # Playbooks are built by learn(), after the raw sentences are distilled; a raw first version would only add noise to the trial.
    return {"ok": True, "prompts": len(found), "imported": imported, "skipped": skipped, "settledQuiet": settled, "kinds": _kinds(loop),
            "seconds": round(time.perf_counter() - started, 1), "projects": str(projects),
            "boundary": "Only prompts the desktop app marks as typed by a person are imported; scripted proof runs are skipped."}
