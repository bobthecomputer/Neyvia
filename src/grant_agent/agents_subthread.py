"""A sub-agent's own thread, read from inside its parent chat (orchestration lives in the chat).

Claude Code keeps each Agent/Task sub-agent in ``<session>/subagents/agent-<id>.jsonl`` next to the parent
transcript, linked to the parent's tool call by ``agent-<id>.meta.json`` (``toolUseId``). This reads that file
with the same item mapper as the parent (``claude_transcript.ItemStore``), so the chat renders the sub-agent's
thinking, commands and replies with its own components. Sub-agents that are chats of their own (Codex
collab threads, Neyvia lanes) are read through ``connected_session_read_command`` instead.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Any

_AGENT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_TOOL_ID = re.compile(r"[A-Za-z0-9_:#.-]{1,200}")
_STORES: "OrderedDict[str, Any]" = OrderedDict()
_LOCK = threading.Lock()
_INDEXES: "OrderedDict[str, Any]" = OrderedDict()  # one SubagentIndex per session folder: it reads only new .meta.json files


def _index(session_dir):
    from .connected_sessions.claude_transcript import SubagentIndex
    key = str(session_dir)
    with _LOCK:
        index = _INDEXES.get(key)
        if index is None:
            index = _INDEXES[key] = SubagentIndex(session_dir)
        _INDEXES.move_to_end(key)
        while len(_INDEXES) > 16:
            _INDEXES.popitem(last=False)
        return index


def _store(path, name: str, cwd: str | None):
    """A small LRU of sub-agent item stores; each maps its own file as a main thread (sidechain marks dropped)."""
    from .connected_sessions.claude_transcript import ItemStore

    class SubagentStore(ItemStore):
        def _feed(self, offset, record, live, older):
            super()._feed(offset, {**record, "isSidechain": False} if record.get("isSidechain") else record, live, older)

    key = str(path)
    with _LOCK:
        store = _STORES.get(key)
        if store is None:
            store = _STORES[key] = SubagentStore(path, name, cwd)
        _STORES.move_to_end(key)
        while len(_STORES) > 8:
            _STORES.popitem(last=False)
        return store


def locate(broker, session_id: str, tool_id: str, agent_hint: str | None = None) -> dict[str, Any]:
    """The sub-agent file behind one Agent/Task call of a Claude Code chat: {sid, agentId, path, meta, cwd}."""
    from .connected_sessions.broker import ConnectedError
    if not isinstance(tool_id, str) or not _TOOL_ID.fullmatch(tool_id):
        raise ConnectedError("invalid_request", "toolId is the sub-agent's tool call id.")
    app, _ = broker._host_check(session_id)
    if app != "claude-code":
        raise ConnectedError("not_supported", "Only Claude Code keeps sub-agents inside the chat; open the sub-agent's own chat instead.", 409)
    adapter = broker._adapter(app)
    try:
        sid, path = adapter._locate(session_id)
    except Exception as exc:  # noqa: BLE001
        raise ConnectedError("session_not_found", "That chat was not found on this PC.", 404) from exc
    index = _index(path.parent / sid)
    index._scan()
    agent_id = index.by_tool.get(tool_id) or (agent_hint if agent_hint and _AGENT_ID.fullmatch(agent_hint) else None)
    if not agent_id:
        raise ConnectedError("agent_not_found", "Claude Code hasn't written this sub-agent's transcript yet.", 404)
    file = index.dir / f"agent-{agent_id}.jsonl"
    if not file.is_file():
        raise ConnectedError("agent_not_found", "Claude Code hasn't written this sub-agent's transcript yet.", 404)
    cwd = None
    try:
        cwd = adapter._index(path).cwd
    except Exception:  # noqa: BLE001
        pass
    return {"sid": sid, "agentId": agent_id, "path": file, "meta": index.meta.get(agent_id, {}), "cwd": cwd}


def read(broker, session_id: str, tool_id: str, *, agent_hint: str | None = None, cursor: str | None = None,
         before_seq: int | None = None, limit: int = 80) -> dict[str, Any]:
    """One page of a Claude Code sub-agent's own items; ``cursor`` returns only what changed since."""
    from .connected_sessions.broker import ConnectedError
    from .connected_sessions.plan import latest_plan
    from .connected_sessions.claude_transcript import SEQ_SHIFT
    from .connected_sessions.registry import jsonable
    found = locate(broker, session_id, tool_id, agent_hint)
    store = _store(found["path"], f"{found['sid']}:{found['agentId']}", found["cwd"])
    try:
        items, has_earlier, new_cursor = store.page(cursor=cursor, before_seq=before_seq, limit=max(1, min(int(limit or 80), 200)))
        plan = store.plan()
    except OSError as exc:
        raise ConnectedError("session_unavailable", "The sub-agent's transcript could not be read right now.") from exc
    rows = [jsonable(item.public()) for item in items]
    # The sidechain's first line is the parent's brief, written as a user message: it is the task, not the person.
    for row in rows:
        if row.get("kind") == "user" and isinstance(row.get("seq"), int) and row["seq"] >> SEQ_SHIFT == 0:
            row["data"] = {**(row.get("data") or {}), "brief": True}
    meta = found["meta"]
    return {"items": rows, "cursor": new_cursor, "hasEarlier": has_earlier, "plan": plan or latest_plan(rows),
            "agent": {"agentId": found["agentId"], "type": meta.get("agentType"), "description": meta.get("description"),
                      "model": meta.get("model"), "effort": meta.get("effort"), "background": meta.get("requestShape") == "background"}}
