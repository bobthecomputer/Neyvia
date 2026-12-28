"""Codex chat history contracts: every turn's page reads, however long the turn ran.

A five-hour Codex turn (2,204 items, 20 Oct) outgrew the 2,048 item numbers a turn had: every item past the cap got
the same seq, the page failed its order/identity check, and the chat showed empty on the phone and the desktop.
This reads a 2,300-item turn through the real adapter (CodexAdapter.read and its page check) against the scratch
Codex app-server peer (tests/fixtures/fake_codex_app_server.py) in a scratch CODEX_HOME. No live chat or provider.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

CONTRACTS = ("sessions.codex.long-turn",)
LONG_TURN_ITEMS = 2300  # more than the old 2,048 cap, like the real 2,204-item turn


def require(contract, value, message):
    if not value:
        raise ValueError(contract + ": " + message)


def _marathon(root: Path) -> list[dict]:
    """A long turn shaped like the real one: reasoning, commands, sub-agent calls, edits and answers."""
    items = [{"type": "userMessage", "id": "u-long", "content": [{"type": "text", "text": "Keep going until it works", "text_elements": []}]}]
    for n in range(LONG_TURN_ITEMS - 2):
        kind = n % 5
        if kind == 0:
            items.append({"type": "reasoning", "id": f"rs-{n}", "summary": [f"step {n}"], "content": []})
        elif kind in (1, 2):
            items.append({"type": "commandExecution", "id": f"exec-{n}", "command": f"build {n}", "cwd": str(root), "status": "completed",
                          "commandActions": [], "aggregatedOutput": str(n), "exitCode": 0})
        elif kind == 3:
            items.append({"type": "fileChange", "id": f"edit-{n}", "status": "completed",
                          "changes": [{"path": str(root / f"f{n}.txt"), "kind": {"type": "update"}, "diff": f"@@ -1 +1 @@\n-a\n+b{n}\n"}]})
        else:
            items.append({"type": "agentMessage", "id": f"msg-{n}", "text": f"progress {n}"})
    items.append({"type": "agentMessage", "id": "msg-last", "text": "It works now."})
    return items


def long_turn(scratch: Path) -> dict:
    from .connected_sessions import codex_items as ci
    from .proofs_a_providers import _CodexWorld
    c = "sessions.codex.long-turn"
    root = scratch / "codex-long"
    root.mkdir(parents=True, exist_ok=True)

    def turn(n, items, **fields):
        return {"id": f"turn-{n}", "items": items, "status": "completed", "startedAt": 1790000000 + n, "completedAt": 1790000100 + n, **fields}

    marathon = _marathon(root)
    turns = [turn(1, [{"type": "userMessage", "id": "u-1", "content": [{"type": "text", "text": "start", "text_elements": []}]},
                      {"type": "agentMessage", "id": "a-1", "text": "started"}]),
             turn(2, marathon, status="interrupted"),
             turn(3, [{"type": "userMessage", "id": "u-3", "content": [{"type": "text", "text": "continue", "text_elements": []}]},
                      {"type": "agentMessage", "id": "a-3", "text": "continued"}])]
    thread = {"id": "marathon", "name": "Tower Game", "cwd": str(root), "updatedAt": int(time.time()) - 600, "createdAt": 1790000000,
              "model": "scratch-model", "source": "vscode"}
    world = _CodexWorld(root / "world", {"threads": [thread], "turns": {"marathon": turns}, "config": {}})
    sid = ci.session_id_for("marathon", "proofcodex01")
    try:
        adapter = world.adapter()
        newest = adapter.read(sid, limit=4)  # a short page that still reaches into the long turn
        collected, page, pages = list(newest.items), newest, 1
        while page.has_earlier and pages < 200:
            page = adapter.read(sid, before_seq=collected[0].seq, limit=200)
            collected = page.items + collected
            pages += 1
        whole = [item for item in collected if ci.ordinal_from_seq(item.seq) == 1]
    finally:
        world.close()
    seqs = [item.seq for item in collected]
    require(c, len(set(seqs)) == len(seqs) and seqs == sorted(seqs) and len({item.id for item in collected}) == len(collected),
            f"every page of a chat with a {LONG_TURN_ITEMS}-item turn reads, in order, each item once ({len(collected)} items)")
    ids = {item.id for item in whole}
    require(c, {"u-long", "msg-last", f"exec-{LONG_TURN_ITEMS - 4}"} <= ids and not page.has_earlier and {"a-1", "a-3"} <= {item.id for item in collected},
            "the long turn's first, late and last items are all there, with the turns around it")
    last = next(item for item in whole if item.id == "msg-last")
    require(c, last.seq == ci.make_seq(1, LONG_TURN_ITEMS - 1) and ci.ordinal_from_seq(last.seq) == 1,
            f"an item far past index 2,047 keeps its own number in its own turn: {last.seq}")
    old_cap = {min(index, 2047) for index in range(LONG_TURN_ITEMS)}
    require(c, len(old_cap) < LONG_TURN_ITEMS, "the fixture turn is longer than the old cap (it would have failed before)")
    far = ci.make_seq(1_000_000, ci.SEQ_MAX_INDEX, 3)
    require(c, far < 2 ** 53 and ci.ordinal_from_seq(far) == 1_000_000, "a seq stays an exact JavaScript number for a million turns")
    return {"items": len(collected), "longTurnItems": len(whole), "pages": pages, "lastSeq": last.seq}


def continued_turn(scratch: Path) -> dict:
    """The newest turn read again once the app writes more of it (2 Nov: a 46 MB turn the Codex app was still writing
    read as "Turn stopped." with its last 20 minutes missing, because the mapped turn was kept forever and the file's
    modified time stayed at when the app opened it). The real CodexAdapter turn reader, with its app-server requests
    answered in-process and a scratch rollout whose modified time is held 11 hours old, as Windows does."""
    import os
    from .connected_sessions import codex_items as ci
    from .connected_sessions.codex import CodexAdapter
    c = "sessions.codex.long-turn"
    root = scratch / "codex-continued"
    root.mkdir(parents=True, exist_ok=True)
    rollout = root / "rollout-continued.jsonl"
    held_at = time.time() - 40_000

    def append(turn_id, kind, ago, row_type="event_msg"):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - ago)) + ".000Z"
        with rollout.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"timestamp": stamp, "type": row_type, "payload": {"type": kind, "thread_id": "continued", "turn_id": turn_id}}) + "\n")
        os.utime(rollout, (held_at, held_at))

    def message(n):
        return {"type": "agentMessage", "id": f"a-{n}", "text": f"words {n}"}

    old_turn = {"id": "turn-old", "status": "completed", "startedAt": 1790000000, "completedAt": 1790000100,
                "items": [{"type": "userMessage", "id": "u-0", "content": [{"type": "text", "text": "start", "text_elements": []}]}, message(0)]}
    live = {"status": "interrupted", "items": [{"type": "userMessage", "id": "u-1", "content": [{"type": "text", "text": "go on", "text_elements": []}]}, message(1)]}
    fetched = []

    def rpc(method, params, timeout=None):
        require(c, method == "thread/turns/list", f"only turn reads are asked: {method}")
        if params.get("itemsView") == "notLoaded":
            return {"data": [{"id": "turn-live"}] if params.get("limit") == 1 else [{"id": "turn-live"}, {"id": "turn-old"}], "nextCursor": None}
        if params.get("cursor") == "c-old":
            fetched.append("turn-old")
            return {"data": [old_turn], "nextCursor": None}
        fetched.append("turn-live")
        return {"data": [{"id": "turn-live", "startedAt": 1790000200, **live, "items": list(live["items"])}], "nextCursor": "c-old"}

    # No turn marker anywhere, as in the real 46 MB turn whose start lies far behind any bounded tail read.
    append("turn-old", "item_completed", 4000)
    append("other", "item_completed", -3600 * 24 * 365)  # stamped a year ahead: not when it was written
    adapter = CodexAdapter(command=[str(root / "no-codex-here")], state_root=root / "state", detached=False)
    adapter._rpc = rpc
    adapter._threads["continued"] = {"id": "continued", "path": str(rollout), "cwd": None}

    read_count = 0
    def read():
        nonlocal read_count
        read_count += 1
        fetched.clear()
        items = adapter._load_turns("continued", None, 50, None, None)[0]
        return [item.data.get("text") for item in items], list(fetched)

    try:
        require(c, not ci.rollout_activity(rollout, held=True)["inProgress"],
                "a held rollout whose newest trusted row is an hour old has no open turn (a future row time does not count)")
        first, asked = read()
        require(c, "words 1" in first and "Turn stopped." in first and asked == ["turn-live", "turn-old"],
                "a newest turn the app-server calls stopped, with no rows of it being written, reads as stopped")
        again, asked = read()
        require(c, again == first and asked == [], "an unchanged rollout serves both kept turns from memory")
        append("turn-live", "item_completed", 2)
        live["items"].append(message(2))
        grown, asked = read()
        require(c, "words 2" in grown and "Turn stopped." not in grown and asked == ["turn-live"],
                "once the app writes more of the newest turn it is read again, with its new words and not as stopped; the older turn stays kept")
        activity = ci.rollout_activity(rollout, held=True)
        require(c, activity["inProgress"] and activity["ageSeconds"] < 60,
                "a held rollout whose modified time is 11 h old but whose newest row is seconds old has an open turn")
        live["items"].append(message(3))
        later, asked = read()
        require(c, "words 3" in later and asked == ["turn-live"], "a turn still being written is never kept: every read gets its newest words")
        append("turn-live", "turn_aborted", 1)
        stopped, asked = read()
        require(c, "Turn stopped." in stopped and asked == ["turn-live"], "a real stop written to the rollout reads as stopped at once")
        kept, asked = read()
        require(c, kept == stopped and asked == [], "the stopped turn is kept again until the rollout grows")
        require(c, not ci.rollout_activity(rollout, held=True)["inProgress"], "a held rollout whose last turn row is its stop has no open turn")
        append("turn-live", "usage", 0, row_type="token_usage_record")
        append("turn-live", "token_count", 0)
        latest = ci.rollout_latest_turn(rollout)
        require(c, latest and latest["ended"], "trailing usage and token bookkeeping never reopen a stopped turn")
        stopped_again, asked = read()
        require(c, "Turn stopped." in stopped_again and asked == ["turn-live"], "a real stopped turn stays stopped after its trailing usage records")
        historic = ci._row_time({"timestamp": "0001-01-01T00:00:00Z"}, time.time())
        require(c, historic is None or historic < 0,
                "out-of-range native timestamps never crash activity reading")
    finally:
        adapter.close()
    return {"reads": read_count, "rolloutMtimeAgeHours": round((time.time() - held_at) / 3600, 1), "grownWords": grown[-1]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    scratch = Path(scratch or tempfile.mkdtemp(prefix="proofs-codex-pages-")).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    cases = []
    for contract, operation in (("sessions.codex.long-turn", lambda: long_turn(scratch)),
                                ("sessions.codex.long-turn", lambda: continued_turn(scratch))):
        if not wants(contract):
            continue
        try:
            cases.append({"id": contract, "contracts": [contract], "ok": True, "observed": operation()})
        except Exception as error:  # noqa: BLE001  a failed case is reported, not raised
            cases.append({"id": contract, "contracts": [contract], "ok": False, "error": type(error).__name__ + ": " + str(error)})
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": [identity for case in cases if case["ok"] for identity in case["contracts"]],
            "boundary": "scratch Codex app-server peer and CODEX_HOME, the real CodexAdapter read path; no live chat or provider"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
