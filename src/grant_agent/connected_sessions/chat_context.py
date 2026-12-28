"""One chat's Context card (UI NxChatCards): its runs' token use, its measured compaction and its fading history.

Read only, from records that already exist: the broker's run store (chats Neyvia ran: connected and hybrid), the
native run receipts under the chat folder's ``.agent_control/neyvia_agent/receipts`` (native chats have no broker
runs), and the chat's fading-history index. Unknown stays unknown: a run without a cache split is counted apart,
never as zero new tokens, and a chat with no records says so.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .registry import parse_session_id

RECEIPT_SCAN = 400  # newest receipts read per folder; older runs of a chat are past the run store's 30 days anyway
_lock = threading.Lock()
_receipts: dict[str, tuple[float, dict[str, Any]]] = {}  # path -> (mtime, the few fields this card reads)


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def usage_summary(usages: list[Any]) -> dict[str, Any]:
    """Sum runs' usage (oldest first). New tokens = total minus cache reads, only where both are reported."""
    runs = len(usages)
    total = new = cached = 0
    known_total = split = 0
    latest = None
    for usage in usages:
        usage = usage if isinstance(usage, dict) else {}
        tokens, cache = usage.get("totalTokens"), usage.get("cachedInputTokens")
        # A resumed Codex thread reports the whole thread, not this run: summing it would count history again.
        if usage.get("coverage") == "thread_total_only" or not _count(tokens):
            latest = {"newTokens": None, "cachedTokens": None, "totalTokens": None}
            continue
        total += tokens
        known_total += 1
        if _count(cache) and cache <= tokens:
            new += tokens - cache
            cached += cache
            split += 1
            latest = {"newTokens": tokens - cache, "cachedTokens": cache, "totalTokens": tokens}
        else:
            latest = {"newTokens": None, "cachedTokens": None, "totalTokens": tokens}
    return {"runs": runs, "totalTokens": total if known_total else None, "newTokens": new if split else None,
            "cachedTokens": cached if split else None, "unknownRuns": runs - split, "latest": latest}


def _receipt_fields(path: Path) -> dict[str, Any] | None:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    key = str(path)
    with _lock:
        hit = _receipts.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    contract = data.get("promptContract") if isinstance(data.get("promptContract"), dict) else {}
    fields = {"sessionId": str(data.get("sessionId") or ""), "finishedAt": str(data.get("finishedAt") or data.get("startedAt") or ""),
              "usage": data.get("usage") if isinstance(data.get("usage"), dict) else None,
              "fading": contract.get("fadingHistory") if isinstance(contract.get("fadingHistory"), dict) else None,
              "compaction": contract.get("compaction") if isinstance(contract.get("compaction"), dict) else None}
    with _lock:
        _receipts[key] = (mtime, fields)
    return fields


def native_receipts(control_root: Path, conversation: str, *, scan: int = RECEIPT_SCAN) -> list[dict[str, Any]]:
    """This conversation's native run receipts, oldest first (newest ``scan`` files of the folder are read)."""
    folder = Path(control_root) / ".agent_control" / "neyvia_agent" / "receipts"
    try:
        files = sorted(folder.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)[:scan]
    except OSError:
        return []
    rows = [row for row in (_receipt_fields(path) for path in files) if row and row["sessionId"] == conversation]
    return sorted(rows, key=lambda row: row["finishedAt"])


def fading_steps(control_root: Path, conversation: str) -> int | None:
    from ..fading_history import SCHEMA, history_root
    try:
        index = json.loads((history_root(control_root, conversation) / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return len(index["steps"]) if index.get("schema") == SCHEMA and isinstance(index.get("steps"), list) else None


def _compaction_view(stats: dict[str, Any] | None) -> dict[str, Any] | None:
    """Neyvia's own summary of older records, measured: the provider-reported input tokens of the last model call
    before the latest compaction and of the first call after it (session_compaction.SessionCompactor.observe).

    The receipt's estimates (estimated*InputTokens) are never shown; an after not yet reported stays None.
    """
    if not stats or stats.get("status") in {None, "not_configured", "not_needed"}:
        return None
    before, after = stats.get("measuredBeforeInputTokens"), stats.get("measuredAfterInputTokens")
    return {"status": stats.get("status"), "beforeTokens": before if _count(before) and before > 0 else None,
            "afterTokens": after if _count(after) and after > 0 else None, "summaryCalls": stats.get("summaryCalls")}


def chat_context(session_id: str, *, cwd: str | None, runs: list[dict[str, Any]], fallback_root: Path | None = None) -> dict[str, Any]:
    """The Context card's facts for one chat. ``runs`` are the broker's stored runs of it (oldest first)."""
    parsed = parse_session_id(session_id)
    app, conversation = (parsed[0], parsed[2]) if parsed else ("", "")
    receipts: list[dict[str, Any]] = []
    if app == "neyvia" and conversation:
        for root in dict.fromkeys(str(path) for path in (cwd, fallback_root) if path):
            receipts = native_receipts(Path(root), conversation)
            if receipts:
                break
    source = "runs" if runs else "receipts" if receipts else "none"
    usage = usage_summary([run.get("usage") for run in runs] if runs else [row["usage"] for row in receipts])
    latest = receipts[-1] if receipts else None
    fading = dict(latest["fading"]) if latest and latest.get("fading") else None
    steps = fading_steps(Path(cwd), conversation) if app == "neyvia" and conversation and cwd else None
    if steps is not None:
        fading = {**(fading or {"status": "recorded"}), "steps": max(steps, int((fading or {}).get("steps") or 0))}
    return {"usage": usage if usage["runs"] else None, "fading": fading,
            "compactor": _compaction_view(latest.get("compaction") if latest else None), "source": source}
