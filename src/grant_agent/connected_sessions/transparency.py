"""Shared transparency vocabulary; only text actually exposed by a harness is shown."""
from __future__ import annotations

import hashlib
import json
from typing import Any

PAYLOAD_LIMIT = 256 * 1024
LABELS = {"codex": "Codex", "claude-code": "Claude Code", "opencode": "OpenCode"}


def bounded_text(value: Any, limit: int = PAYLOAD_LIMIT) -> tuple[str, bool]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text, False
    return text[:limit] + f"\n[… {len(text) - limit} characters omitted]", True


def whole_file_mark(text: str) -> str:
    """What a diff says next to a created or deleted file, so that its exact text can be read back from the diff's lines:
    those alone do not say whether the file ended with a newline (see change_history.exact_content)."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def reasoning_data(provider: str, text: str | None, *, source: str, exposure: str = "thinking",
                   pending: bool = False, withheld: bool = False) -> dict[str, Any]:
    summary, truncated = bounded_text(text or "")
    shared = bool(summary.strip())
    label = LABELS.get(provider, provider)
    return {"summary": summary or None, "hidden": not shared and not pending,
            "provider": provider, "source": source,
            "exposure": exposure if shared else "pending" if pending else "withheld" if withheld else "not_reported",
            "notice": None if shared or pending else (
                # Codex sends its full reasoning only encrypted: a step with no summary says so plainly, and no
                # made-up summary stands in its place (17 Nov).
                "Codex kept this step's reasoning encrypted and shared no summary." if withheld and provider == "codex" else
                f"{label} withheld its reasoning for this step." if withheld else
                f"{label} didn't share its reasoning for this step."), "truncated": truncated}


def normalize_item(provider: str, kind: str, data: dict[str, Any]) -> None:
    """Add provider/availability fields without guessing missing measurements."""
    data.setdefault("provider", provider)
    if kind == "reasoning":
        if data.get("summary"):
            data["hidden"] = False
            data.setdefault("exposure", "summary" if provider == "codex" else "thinking")
            data["notice"] = None
        elif data.get("hidden"):
            data.setdefault("exposure", "not_reported")
            data.setdefault("notice", f"{LABELS.get(provider, provider)} didn't share its reasoning for this step.")
    elif kind == "tool":
        for key in ("exitCode", "durationMs"):
            data.setdefault(key, None)
        for field in ("input", "args", "command", "output"):
            if isinstance(data.get(field), str):
                data[field], truncated = bounded_text(data[field])
                if truncated:
                    data[field + "Truncated"] = True


def settle_tool_activity(items, session, run=None):
    """An open transcript call is not proof of work after its owning turn ends.

    Project only; preserve provider history and never invent output, exit or duration.
    A completed delivery receipt cannot end an external app's actual model turn.
    """
    from datetime import datetime
    def instant(value):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp() if parsed.tzinfo else None
        except (AttributeError, TypeError, ValueError):
            return None
    run = run or {}
    owned = run if not run.get("delivery") else {}
    active = owned.get("state") in {"queued", "running", "waiting_input", "waiting_approval"} or session.get("status") in {"working", "waiting_input", "waiting_approval"}
    began = instant(owned.get("startedAt") if owned.get("state") in {"queued", "running", "waiting_input", "waiting_approval"} else session.get("status_since") if active else None)
    terminal = owned.get("state") in {"completed", "failed", "interrupted", "cancelled"} or session.get("status") in {"idle", "completed", "done", "failed", "interrupted", "cancelled"}
    asks_for = (owned.get("pendingRequest") or {}).get("toolUseId")
    projected = []
    for item in items:
        data = item.get("data") or {}
        at = instant(data.get("startedAt") or item.get("at"))
        # Some apps write whole seconds: a step of the second in which its turn began is that turn's own.
        earlier = active and began is not None and at is not None and at < (int(began) if at == int(at) else began)
        if owned.get("state") == "waiting_approval" and asks_for and item.get("id") == asks_for:
            earlier = False  # it has not run: it waits for the person's yes
        if item.get("kind") == "tool" and data.get("status") == "running" and (earlier or terminal and not active):
            item = {**item, "data": {**data, "status": "unknown", "resultAvailability": "not_reported",
                    "activityEnd": {"source": "parent-turn", "runId": owned.get("runId"),
                                    "reason": "A later turn started" if earlier else "The chat turn ended without this tool's result"}}}
        projected.append(item)
    return projected
