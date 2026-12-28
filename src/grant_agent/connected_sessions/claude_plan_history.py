"""Selective historical checklist scan; ordinary transcript text is never JSON-decoded here."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import json
import os
import threading
import re
from pathlib import Path

from .claude_items import apply_tool_result
from .model import Item
from .plan import plan_op

_PLAN_NAME = re.compile(br'"name"\s*:\s*"(?:TodoWrite|TaskCreate|TaskUpdate)"')
_RESULT_ID = re.compile(br'"tool_use_id"\s*:\s*"([^"\\]+)"')


def apply_plan_result(item: Item, record: dict) -> None:
    """Apply only matching results, preserving TaskCreate IDs and refused/failed operations."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") == item.id:
            raw = block.get("content")
            text = raw if isinstance(raw, str) else " ".join(str(part.get("text") or "") for part in raw if isinstance(part, dict)) if isinstance(raw, list) else ""
            apply_tool_result(item.data, text=text[:200], is_error=bool(block.get("is_error")), structured=record.get("toolUseResult"))


# Retain a small number of historical checklists across view/store eviction.
_history = OrderedDict()
_history_lock = threading.Lock()


def read_plan_history(path: Path, end: int, seq_shift: int) -> list[Item]:
    key = (path, seq_shift)
    with path.open("rb") as handle:
        stat = os.fstat(handle.fileno())
        end = min(end, stat.st_size)
        with _history_lock:
            previous = _history.get(key)
        start, items = 0, []
        if previous:
            prior, cursor, head, boundary, saved = previous
            same_file = (prior.st_dev, prior.st_ino) == (stat.st_dev, stat.st_ino)
            compatible = stat.st_size > prior.st_size or (
                stat.st_size == prior.st_size and stat.st_mtime_ns == prior.st_mtime_ns)
            if same_file and compatible and cursor <= end and handle.read(len(head)) == head:
                handle.seek(cursor - len(boundary))
                if handle.read(len(boundary)) == boundary:
                    start, items = cursor, deepcopy(saved)
        handle.seek(start)
        _scan_plan_lines(handle, end, seq_shift, items)
        # A partial line can be completed later. Never cache its cursor.
        handle.seek(max(0, end - 512))
        boundary = handle.read(min(512, end))
        if boundary.endswith(b"\n") and len(items) <= 1024:
            handle.seek(0)
            head = handle.read(min(512, end))
            with _history_lock:
                _history[key] = (stat, end, head, boundary, deepcopy(items))
                _history.move_to_end(key)
                if len(_history) > 16:
                    _history.popitem(last=False)
        return items


def _scan_plan_lines(handle, end, seq_shift, items):
    by_id = {item.id: item for item in items}
    while (offset := handle.tell()) < end:
        line = handle.readline(end - offset)
        if not line:
            break
        # Literal candidates run in C; retain the exact original regex
        # boundaries, IDs and failure handling for every possible match.
        call = (_PLAN_NAME.search(line) if b'TodoWrite' in line or b'TaskCreate' in line or b'TaskUpdate' in line else None)
        result_ids = ([match.group(1).decode("utf-8", errors="replace")
                      for match in _RESULT_ID.finditer(line)]
                      if by_id and b'"tool_use_id"' in line else [])
        if not call and not any(ident in by_id for ident in result_ids):
            continue
        try:
            record = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(record, dict) or record.get("isSidechain"):
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if record.get("type") == "assistant" and isinstance(content, list):
            for position, block in enumerate(content):
                if not isinstance(block, dict) or block.get("type") != "tool_use" or not block.get("id"):
                    continue
                op = plan_op(block.get("name"), block.get("input"))
                if op is not None:
                    item = Item(str(block["id"]), (offset << seq_shift) | min(position, 63), "tool",
                                record.get("timestamp"), {"plan": op, "status": "running"})
                    items.append(item)
                    by_id[item.id] = item
        elif record.get("type") == "user":
            for ident in result_ids:
                if ident in by_id:
                    apply_plan_result(by_id[ident], record)
