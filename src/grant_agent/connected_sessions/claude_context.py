"""Claude window measurements and documented defaults for recognized Claude Code models."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from .claude_items import context_used, int_or_none
from .model import ContextUsage


# Claude Code defaults, checked 2026-10-30 against:
# https://code.claude.com/docs/en/model-config#extended-context
# https://platform.claude.com/docs/en/build-with-claude/context-windows
# Opus/Sonnet 4.6 need the [1m] variant; newer listed models use 1M by default.
# Keep this a closed list: an unknown alias or future model is not evidence of a limit.
_NATIVE_1M = frozenset({
    "claude-opus-4-7", "claude-opus-4-8", "claude-opus-5", "claude-opus-5-5",
    "claude-sonnet-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5", "claude-fable-5-1",
    "claude-mythos-5", "claude-mythos-5-1", "claude-mythos-preview",
})
_EXTENDED_1M = frozenset({"claude-opus-4-6", "claude-sonnet-4-6"})
_STANDARD_200K = frozenset({
    "claude-opus-4", "claude-opus-4-1", "claude-opus-4-5", "claude-sonnet-4", "claude-sonnet-4-5", "claude-haiku-4-5",
    "claude-3-opus", "claude-3-sonnet", "claude-3-haiku", "claude-3-5-sonnet", "claude-3-5-haiku", "claude-3-7-sonnet",
})


def known_window(model: str | None, *, disable_1m: bool = False) -> int | None:
    identity = str(model or "").lower()
    extended = identity.endswith("[1m]")
    identity = re.sub(r"-\d{8}$", "", identity.removesuffix("[1m]"))
    if identity in _NATIVE_1M or (extended and identity in _EXTENDED_1M):
        return 200_000 if disable_1m else 1_000_000
    return 200_000 if identity in _STANDARD_200K or identity in _EXTENDED_1M else None


def positive(value):
    value = int_or_none(value)
    return value if value is not None and value > 0 else None


def reported_windows(record: dict) -> dict[str, int]:
    usage = record.get("modelUsage")
    if not isinstance(usage, dict):
        return {}
    return {model: window for model, data in usage.items() if isinstance(data, dict)
            and (window := positive(data.get("contextWindow"))) is not None}


def status_context(data: dict) -> tuple[str | None, ContextUsage]:
    window = data.get("context_window")
    window = window if isinstance(window, dict) else {}
    model = data.get("model")
    model = model.get("id") if isinstance(model, dict) else None
    return model, ContextUsage(used_tokens=context_used(window.get("current_usage")),
                               window_tokens=positive(window.get("context_window_size")),
                               source="claude-statusline")


def window_path(root: Path, session_id: str) -> Path:
    # Provider session ids are UUIDs. Reject paths even when called outside the adapter.
    identity = str(uuid.UUID(session_id))
    return Path(root) / ".agent_control" / "connected" / "claude-context" / f"{identity}.json"


def save_window(root: Path | None, session_id: str, model: str | None, context: ContextUsage) -> None:
    window = positive(context.window_tokens)
    if root is None or not model or window is None:
        return
    path = window_path(root, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Store counters and identity only; never the status line's paths, cost or transcript text.
    row = {"model": model, "windowTokens": window,
           "autoCompactTokens": positive(context.auto_compact_tokens), "source": context.source}
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(row), encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                # Windows refuses the swap while a reader holds the file for a moment (WinError 5 failed a whole
                # turn on 2 Nov); this is a cache of the window size, never worth failing a turn.
                time.sleep(0.05 * (attempt + 1))
    except OSError:
        pass
    finally:
        temp.unlink(missing_ok=True)


def load_window(root: Path | None, session_id: str, model: str | None) -> dict:
    if root is None or not model:
        return {}
    try:
        row = json.loads(window_path(root, session_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return row if isinstance(row, dict) and row.get("model") == model else {}
