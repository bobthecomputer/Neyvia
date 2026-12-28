"""Redacted, fail-closed inventory of an owned Codex turn's provider items.

This is enumeration evidence, not proof that any operation or its descendants
are quiescent. Never put arguments, outputs, or provider errors in this record.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_IDENT = re.compile(r"^[A-Za-z0-9_.:/-]{1,256}$")
_NON_OPERATIONS = {"userMessage", "agentMessage", "reasoning", "plan"}
_TERMINAL = {"completed", "failed", "declined", "cancelled", "interrupted"}


def argument_digest(value: Any) -> str | None:
    """Hash a JSON object only; preserve types and never persist the input."""
    if isinstance(value, str):
        try:
            value = json.loads(value, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, TypeError):
            return None
    if not isinstance(value, dict):
        return None
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        return None
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _id(value: Any) -> str | None:
    return value if isinstance(value, str) and _IDENT.fullmatch(value) else None


def operation(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    typ = _id(item.get("type"))
    if not typ or typ in _NON_OPERATIONS:
        return None
    server, tool = _id(item.get("server")), _id(item.get("tool") or item.get("name"))
    status = _id(item.get("status"))
    if typ == "mcpToolCall" and server == "neyvia" and tool in {"neyvia.cl", "neyvia.cl.describe"}:
        kind = "cl_mcp"
    elif typ == "mcpToolCall":
        kind = "other_mcp"
    elif typ == "commandExecution":
        kind = "native_command"
    else:
        kind = "unsupported"
    row = {"itemId": _id(item.get("id")), "callId": None,
            "itemType": typ, "provider": "codex", "server": server, "tool": tool,
            "status": status, "classification": kind,
            "argumentDigest": argument_digest(item.get("arguments")) if typ == "mcpToolCall" else None}
    result = item.get('result')
    content = result.get('structuredContent') if isinstance(result, dict) else None
    if isinstance(content, dict) and '_neyviaHostRequest' in content:
        from .agent_host_history import validate_receipt
        try:
            row['hostReceipt'] = validate_receipt(content['_neyviaHostRequest'])
        except ValueError:
            row['hostReceiptUnavailable'] = True
    return row


def inventory(thread_id: str, turn_id: str, observed: list[dict[str, Any]], *,
              thread: Any = None, reason: str = "final_read_unavailable",
              source: str = "thread/read:includeTurns") -> dict[str, Any]:
    """Only a matching owned history RPC with full terminal items closes enumeration."""
    if source not in {"thread/read:includeTurns", "thread/turns/list:itemsView=full"}:
        raise ValueError("An authoritative provider history method is required")
    complete = False
    rows = list(observed)
    if _id(thread_id) and _id(turn_id) and isinstance(thread, dict) and thread.get("id") == thread_id and isinstance(thread.get("turns"), list):
        matches = [t for t in thread["turns"] if isinstance(t, dict) and t.get("id") == turn_id]
        if len(matches) == 1:
            turn = matches[0]
            items = turn.get("items")
            if turn.get("status") in {"completed", "failed", "interrupted"} and turn.get("itemsView") == "full" and isinstance(items, list):
                records = [operation(item) for item in items]
                # Every entry, including non-operations, must be identifiable and typed.
                shape_ok = all(isinstance(item, dict) and _id(item.get("id")) and _id(item.get("type")) for item in items)
                operation_rows = [row for row in records if row is not None]
                ids = [_id(item.get("id")) for item in items if isinstance(item, dict)]
                shape_ok = shape_ok and len(ids) == len(set(ids))
                shape_ok = shape_ok and all(row["itemId"] and row["status"] in _TERMINAL and
                    (row["itemType"] != "mcpToolCall" or (row["server"] and row["tool"] and row["argumentDigest"]))
                    for row in operation_rows)
                final_by_id = {row["itemId"]: row for row in operation_rows}
                shape_ok = shape_ok and all(row.get("itemId") in final_by_id and
                    row.get("itemType") == final_by_id[row["itemId"]]["itemType"] and
                    (not row.get("argumentDigest") or row.get("argumentDigest") == final_by_id[row["itemId"]].get("argumentDigest"))
                    for row in observed)
                if shape_ok:
                    rows, complete, reason = operation_rows, True, "authoritative_final_turn"
                else:
                    reason = "final_items_incomplete_or_unrecognized"
            else:
                reason = "final_turn_not_terminal_or_items_missing"
        else:
            reason = "final_turn_missing_or_ambiguous"
    elif thread is not None:
        reason = "thread_read_invalid"
    result = {"schema": "neyvia.codex-operation-inventory/v1", "provider": "codex",
              "threadId": _id(thread_id), "turnId": _id(turn_id), "complete": complete,
              "reason": reason, "source": source if complete else "live_observation",
              "operations": rows}
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    result["digest"] = "sha256:" + hashlib.sha256(canonical).hexdigest()
    return result


def read_final_turn(send, incoming, thread_id, turn_id, *, persistent=True, budget=3.0, interrupt=False):
    """Read this exact owned turn even during cancellation, with full pagination.

    Cancellation ends execution, not its evidence read. The bounded read never
    dispatches tools or another turn. Unrelated frames return to the owner queue.
    """
    import queue
    import time
    import uuid
    deferred = []
    until = time.monotonic() + max(0, min(float(budget), 10.0))
    source = 'thread/turns/list:itemsView=full' if persistent else 'thread/read:includeTurns'
    reason, error_code = 'final_read_timeout', None
    try:
        if interrupt:
            send({'id': 'checkpoint-stop-' + uuid.uuid4().hex, 'method': 'turn/interrupt',
                  'params': {'threadId': thread_id, 'turnId': turn_id}})
        cursor, seen = None, set()
        while time.monotonic() < until:
            identity = 'inventory-' + uuid.uuid4().hex
            params = {'threadId': thread_id, 'itemsView': 'full', 'limit': 100, 'sortDirection': 'desc'} if persistent else {
                'threadId': thread_id, 'includeTurns': True}
            if cursor is not None:
                params['cursor'] = cursor
            send({'id': identity, 'method': 'thread/turns/list' if persistent else 'thread/read', 'params': params})
            response = None
            while time.monotonic() < until:
                try:
                    item = incoming.get(timeout=min(.1, max(.001, until - time.monotonic())))
                except queue.Empty:
                    continue
                channel, raw = item
                try:
                    event = json.loads(raw) if channel == 'stdout' and raw else None
                except (ValueError, TypeError):
                    event = None
                if isinstance(event, dict) and event.get('id') == identity and not event.get('method'):
                    response = event
                    break
                deferred.append(item)
            if response is None:
                break
            result = response.get('result')
            if response.get('error') or not isinstance(result, dict):
                error = response.get('error')
                error_code = error.get('code') if isinstance(error, dict) else None
                return None, 'final_read_unavailable', source, error_code
            thread = {'id': thread_id, 'turns': result.get('data')} if persistent else result.get('thread')
            if not isinstance(thread, dict) or not isinstance(thread.get('turns'), list):
                return None, 'final_read_invalid', source, error_code
            matches = [t for t in thread['turns'] if isinstance(t, dict) and t.get('id') == turn_id]
            if len(matches) > 1:
                return None, 'final_turn_ambiguous', source, error_code
            if matches:
                if matches[0].get('status') in {'completed', 'failed', 'interrupted'}:
                    return {'id': thread['id'], 'turns': matches}, 'authoritative_final_turn', source, error_code
                # Interrupt acknowledgement may precede the provider's final
                # history commit. Re-read without treating inProgress as final.
                cursor = None
                time.sleep(min(.05, max(0, until - time.monotonic())))
                continue
            cursor = result.get('nextCursor') if persistent else None
            if not cursor or cursor in seen:
                return None, 'final_turn_missing', source, error_code
            seen.add(cursor)
            if len(seen) > 100:
                return None, 'final_history_budget_exhausted', source, error_code
    except (OSError, ValueError, TypeError):
        reason = 'final_read_unavailable'
    finally:
        for pending in deferred:
            incoming.put(pending)
    return None, reason, source, error_code


def check_inventory_contract():
    """Deterministic manual contract for cancellation reads and exact turn paging."""
    import queue
    incoming = queue.Queue()
    calls = []
    incoming.put(('stdout', json.dumps({'method': 'unrelated/notification', 'params': {}})))
    def send(request):
        calls.append(request['method'])
        if request['method'] == 'turn/interrupt':
            return
        params = request['params']
        result = ({'data': [{'id': 'other-turn', 'status': 'completed', 'itemsView': 'full', 'items': []}],
                   'nextCursor': 'next-page'} if 'cursor' not in params else
                  {'data': [{'id': 'owned-turn', 'status': 'interrupted', 'itemsView': 'full', 'items': []}],
                   'nextCursor': None})
        incoming.put(('stdout', json.dumps({'id': request['id'], 'result': result})))
    thread, reason, source, error = read_final_turn(send, incoming, 'owned-thread', 'owned-turn', interrupt=True)
    assert calls == ['turn/interrupt', 'thread/turns/list', 'thread/turns/list']
    assert inventory('owned-thread', 'owned-turn', [], thread=thread, source=source)['complete']
    assert json.loads(incoming.get_nowait()[1])['method'] == 'unrelated/notification'
    assert not inventory('different-thread', 'owned-turn', [], thread=thread)['complete']
    malformed = {'id': 'owned-thread', 'turns': [{'id': 'owned-turn', 'status': 'interrupted',
        'itemsView': 'full', 'items': [{'id': 'duplicate', 'type': 'agentMessage'},
                                     {'id': 'duplicate', 'type': 'reasoning'}]}]}
    assert not inventory('owned-thread', 'owned-turn', [], thread=malformed)['complete']
    return {'ok': True, 'checks': ['interrupt-before-final-read', 'exact-turn-full-pagination',
        'unrelated-notifications-retained', 'wrong-thread-and-duplicate-items-refused']}
