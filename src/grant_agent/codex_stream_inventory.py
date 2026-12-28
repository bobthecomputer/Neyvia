"""Reassemble redacted inventories from an existing, closed Native JSONL stream.

Expected invocation/round identities and exact provider thread/turn are read from
the private Native execution store. A caller cannot supply an expected map.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_HEX = re.compile(r"^[0-9a-f]{32}$")
_LIMIT = 64 * 1024 * 1024
_PREFIX = "codex.operation_inventory."


def read_inventory(root: Path, chat_turn_id: str, session_id: str) -> dict[str, Any]:
    """Return complete inventories or an unavailable reason, never partial authority.

    The caller names its canonical Native turn/session. Independent controller
    expectation, registered writer, closure and per-round digests are required.
    """
    try:
        from .codex_invocation_store import read_expected
        expected, digests = read_expected(root, chat_turn_id, session_id)
        result = _read(root, chat_turn_id, expected)
        for inventory in result['inventories']:
            if inventory['digest'] != digests[inventory['invocationId']][inventory['roundId']]:
                raise ValueError('Private inventory digest differs from saved stream')
        if read_expected(root, chat_turn_id, session_id) != (expected, digests):
            raise ValueError('Native provenance changed during inspection')
        return result
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, OverflowError):
        return {"available": False, "reason": "inventory_unavailable"}


def _read(root: Path, chat_turn_id: str, expected: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    if not isinstance(chat_turn_id, str) or not _SAFE.fullmatch(chat_turn_id) or not isinstance(expected, dict) or not expected:
        raise ValueError("unbound stream")
    wanted = {}
    for invocation, rounds in expected.items():
        if not isinstance(invocation, str) or not _HEX.fullmatch(invocation) or not isinstance(rounds, list) or not rounds:
            raise ValueError("unbound invocation")
        ids = []
        for row in rounds:
            if not isinstance(row, dict) or set(row) != {"roundId", "threadId", "turnId"}:
                raise ValueError("bad binding")
            rid = row["roundId"]
            if not isinstance(rid, str) or not _HEX.fullmatch(rid) or rid in wanted or not all(isinstance(row[k], str) and row[k] for k in ("threadId", "turnId")):
                raise ValueError("bad round")
            wanted[rid] = (invocation, row)
            ids.append(rid)
    path = Path(root) / ".agent_control" / "chat_streams" / (chat_turn_id + ".jsonl")
    with path.open("rb") as f:
        before = __import__("os").fstat(f.fileno())
        if before.st_size > _LIMIT:
            raise ValueError("stream too large")
        raw = f.read(_LIMIT + 1)
        after = __import__("os").fstat(f.fileno())
    if len(raw) != before.st_size or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns or not raw.endswith(b"\n"):
        raise ValueError("unstable or torn stream")
    final = json.loads(raw.splitlines()[-1])
    if (not isinstance(final, dict) or final.get('kind') != 'runtime.done'
            or final.get('status') not in {'completed', 'cancelled', 'failed', 'interrupted', 'incomplete'}):
        raise ValueError('Native stream has not persisted its final frame')
    starts, ends, items, manifests = {}, {}, {}, {}
    for line in raw.splitlines():
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("bad frame")
        data = event.get("data")
        if not isinstance(data, dict) or not str(data.get("eventType", "")).startswith(_PREFIX):
            continue
        typ, inv = data["eventType"][len(_PREFIX):], data.get("invocationId")
        if inv not in expected:
            raise ValueError("unaccounted invocation")
        if typ == "invocation_end":
            if inv in ends or data.get("roundIds") != [x["roundId"] for x in expected[inv]]:
                raise ValueError("round coverage")
            ends[inv] = True
            continue
        rid = data.get("roundId")
        if rid not in wanted or wanted[rid][0] != inv or inv in ends:
            raise ValueError("unexpected round")
        if typ == "start":
            if rid in starts or data.get("threadId") != wanted[rid][1]["threadId"] or data.get("roundIndex") != [x["roundId"] for x in expected[inv]].index(rid):
                raise ValueError("start mismatch")
            starts[rid] = True
        elif typ == "item":
            if rid not in starts or rid in manifests:
                raise ValueError("item order")
            index = data.get("index")
            if type(index) is not int or index < 0 or (rid, index) in items:
                raise ValueError("duplicate item")
            items[rid, index] = (data.get("digest"), data.get("operation"))
        elif typ == "manifest":
            if rid not in starts or rid in manifests:
                raise ValueError("duplicate manifest")
            manifests[rid] = (data.get("operationInventory"), data.get("operationCount"))
        else:
            raise ValueError("unknown frame")
    if set(ends) != set(expected) or set(starts) != set(wanted) or set(manifests) != set(wanted):
        raise ValueError("incomplete coverage")
    inventories = []
    for rid, (inv, binding) in wanted.items():
        manifest, count = manifests[rid]
        if not isinstance(manifest, dict) or type(count) is not int or count < 0 or count > 100000:
            raise ValueError("invalid manifest")
        if {i for r, i in items if r == rid} != set(range(count)):
            raise ValueError("missing item")
        rows = [items[rid, i][1] for i in range(count)]
        digest = manifest.get("digest")
        if any(items[rid, i][0] != digest for i in range(count)) or any(not isinstance(x, dict) for x in rows):
            raise ValueError("invalid item")
        ids = [x.get("itemId") for x in rows]
        if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
            raise ValueError("item identity")
        body = {**manifest, "operations": rows}
        body.pop("digest", None)
        actual = "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()
        if digest != actual or manifest.get("schema") != "neyvia.codex-operation-inventory/v1" or manifest.get("provider") != "codex" or manifest.get("complete") is not True or manifest.get("source") not in {"thread/read:includeTurns", "thread/turns/list:itemsView=full"} or manifest.get("threadId") != binding["threadId"] or manifest.get("turnId") != binding["turnId"]:
            raise ValueError("manifest mismatch")
        inventories.append({"invocationId": inv, "roundId": rid, **manifest, "operations": rows})
    return {"available": True, "inventories": inventories}
