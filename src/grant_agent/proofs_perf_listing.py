"""Chat-list contracts on real disposable SQLite stores, without provider calls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import tempfile
import threading
import time


CONTRACT = "perf.listing.shared-context"


def self_check(root: Path):
    from .connected_sessions import neyvia as n
    from .neyvia_conversations import NeyviaConversationStore

    parent = Path(root).resolve()
    repo = Path(__file__).resolve().parents[2]
    if parent == repo or parent == repo.parent / "Neyvia":
        raise ValueError("Listing proofs require disposable state")
    parent.mkdir(parents=True, exist_ok=True)
    state = Path(tempfile.mkdtemp(prefix="listing-", dir=parent)).resolve()
    assert state.is_relative_to(parent) and not list(state.iterdir())
    store = NeyviaConversationStore(state)
    store.create_conversation(conversation_id="chat", title="Listing proof")
    # Large receipts must not be read for authored timestamps.
    receipt = {"runtimeResult": {"status": "completed"}, "padding": "x" * 512_000}
    store.append_turn("chat", role="user", content="hello", turn_id="u", now="2026-01-01T00:00:00Z")
    store.append_turn("chat", role="assistant", content="answer", turn_id="a", metadata=receipt,
                      now="2026-01-01T00:00:01Z")
    backend = SimpleNamespace(root=state, neyvia_mcp=SimpleNamespace(conversations=store))
    adapters = [n.NeyviaAdapter(backend) for _ in range(10)]
    barrier = threading.Barrier(10)

    def read(adapter):
        barrier.wait(timeout=10)
        return adapter._context()

    with ThreadPoolExecutor(max_workers=10) as pool:
        contexts = list(pool.map(read, adapters))
    entry = n._LISTING_CONTEXTS[str(store.database_path.resolve())]
    assert entry.computations == 1 and entry.hits == 9
    assert all(c.last_user["chat"] == "2026-01-01T00:00:00Z"
               and c.last_assistant["chat"] == "2026-01-01T00:00:01Z"
               and c.latest_status["chat"] == "completed" for c in contexts)
    contexts[0].last_user.clear()
    assert adapters[1]._context().last_user["chat"] == "2026-01-01T00:00:00Z"
    # Live ownership is adapter-local and is never captured in the shared cache.
    adapters[0]._runs["owned"] = SimpleNamespace(conversation_id="chat", turn_id="a")
    assert adapters[0]._context().active == {"chat": "neyvia"}
    assert adapters[1]._context().active == {}
    adapters[0]._runs.clear()
    before = entry.computations
    store.append_turn("chat", role="user", content="next", turn_id="u2", now="2026-01-01T00:00:02Z")
    assert adapters[1]._context(["chat"]).last_user["chat"] == "2026-01-01T00:00:02Z"
    assert entry.computations == before  # scoped action reads bypass the list cache
    assert adapters[1]._context().last_user["chat"] == "2026-01-01T00:00:02Z"
    assert adapters[1]._context().latest_status["chat"] is None
    assert entry.computations == before + 1
    assert adapters[1]._context([]).last_user == {}
    with store._connection() as connection:
        plans = [connection.execute(
            "EXPLAIN QUERY PLAN SELECT MAX(created_at) FROM conversation_turns "
            "INDEXED BY idx_conversation_turns_status WHERE conversation_id=? AND role=? AND meaningful=1",
            ("chat", role)).fetchall() for role in ("user", "assistant")]
    assert all(any("COVERING INDEX" in str(row[3]) for row in plan) for plan in plans)
    # A failed refresh must release the single-flight lock, then recover on the
    # next real query; no empty success or permanently cached exception.
    with store._connection() as connection:
        connection.execute("DROP INDEX idx_conversation_turns_status")
        connection.commit()
    failed = False
    try:
        adapters[1]._context()
    except sqlite3.OperationalError:
        failed = True
    assert failed
    with store._connection() as connection:
        connection.execute("CREATE INDEX idx_conversation_turns_status ON conversation_turns "
                           "(conversation_id, meaningful, turn_kind, created_at, turn_id, role)")
        connection.commit()
    assert adapters[1]._context().last_user["chat"] == "2026-01-01T00:00:02Z"
    before = entry.computations
    time.sleep(n._LISTING_CONTEXT_TTL + 0.01)
    adapters[1]._context()
    assert entry.computations == before + 1
    other = Path(tempfile.mkdtemp(prefix="other-", dir=parent)).resolve()
    assert other.is_relative_to(parent)
    other_store = NeyviaConversationStore(other)
    other_adapter = n.NeyviaAdapter(SimpleNamespace(root=other, neyvia_mcp=SimpleNamespace(conversations=other_store)))
    assert other_adapter._context().latest_status == {}
    return {"ok": True, "contracts": [CONTRACT], "firstRefreshComputations": 1, "firstRefreshHits": 9,
            "checks": ["ten source instances share one flight", "covering timestamp index", "scoped reads stay fresh",
                       "writes invalidate", "TTL expires", "live owners stay local", "caller mutation is isolated",
                       "failed refresh recovers", "state roots stay isolated"], "stateRoot": str(state)}


if __name__ == "__main__":
    print(json.dumps(self_check(Path(tempfile.mkdtemp(prefix="neyvia-listing-contract-")))))
