"""Run-notice contract: a chat's notice names the chat and says what happened (neyvia_notify.run_event).

Scratch attention store and a fixture broker; no live chat, model or delivery is touched.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("attention.run.names-chat",)


def require(value, message):
    if not value:
        raise ValueError("attention.run.names-chat: " + message)


class _Broker:
    def __init__(self):
        self.summaries = {
            "external:codex:dev:art": SimpleNamespace(title="Tower Game: stage art", background=False, archived=False, project=None, cwd=None),
            "external:codex:dev:worker": SimpleNamespace(title="codex exec worker", background=True, archived=False),
            "external:codex:dev:old": SimpleNamespace(title="Old chat", background=False, archived=True),
        }

    def find_summary(self, session_id, refresh=True):
        return self.summaries.get(session_id)

    def read(self, session_id, limit=40):
        return {"items": [{"kind": "assistant", "data": {"text": "**Wired** stages 1-3 into `Tower Run`. Then I checked frame 42."}}, {"kind": "tool", "data": {}}]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    from . import neyvia_notify as notify
    if not wants("attention.run.names-chat"):
        return {"ok": False, "cases": [], "contracts": []}
    root = Path(scratch or tempfile.mkdtemp(prefix="proofs-run-notice-")).resolve() / "neyvia"
    root.mkdir(parents=True, exist_ok=True)
    broker = _Broker()
    run = lambda run_id, session, state, **extra: {"type": "run.state", "runId": run_id, "sessionId": session, "state": state, **extra}
    events = [run("r1", "external:codex:dev:art", "completed"), run("r2", "external:codex:dev:art", "failed", error="Copy timed out after 120 s"),
              run("r3", "external:codex:dev:art", "waiting_approval", pendingRequest={"requestId": "ask-3", "title": "Allow writing to the game folder?"}),
              run("r4", "external:codex:dev:worker", "completed"), run("r5", "external:codex:dev:old", "completed"),
              run("r6", "external:codex:dev:sub-agent-thread", "completed"), run("r7", "external:codex:dev:art", "running")]
    for event in events:
        notify.run_event(root, event, broker)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and any(t.name == "neyvia-run-attention" for t in threading.enumerate()):
        time.sleep(0.05)
    feed = {"run:" + e["runId"] if e.get("requestId") else e["ref"]: e for e in notify.notifier(root).feed()["events"]}
    require(set(feed) == {"run:r1", "run:r2", "run:r3"}, f"only chats in the sidebar raise notices (no background workers, archived chats, sub-agent threads or running states): {sorted(feed)}")
    require([feed["run:" + i]["title"] for i in ("r1", "r2", "r3")] == ["Tower Game: progress update", "Tower Game: work stopped", "Tower Game: stage art"],
            f"each notice names its work and what happened, and a question names its chat: {[e['title'] for e in feed.values()]}")
    require(feed["run:r1"]["body"].startswith("Wired stages 1-3 into Tower Run.") and feed["run:r1"]["state"] == "done", f"a finished run says its reply's first sentence: {feed['run:r1']['body']}")
    require(feed["run:r2"]["body"] == "Copy timed out after 120 s." and feed["run:r2"]["level"] == "error", "a failed run says its error")
    require(feed["run:r3"]["body"] == "Allow writing to the game folder?", "a run waiting on you says its question")
    require("chat=external" in feed["run:r1"]["href"], "the notice opens its chat")
    plain = notify.run_event(root, run("r8", "chat-proof", "completed"))
    require(isinstance(plain, dict) and plain["title"].startswith("Agent run"), "without the broker it still raises a plain notice")
    return {"ok": True, "contracts": list(CONTRACTS),
            "cases": [{"id": "run.notice", "contracts": list(CONTRACTS), "ok": True, "observed": {ref: [e["title"], e["body"]] for ref, e in feed.items()}}],
            "boundary": "scratch attention store, fixture broker; no live chat, model or delivery"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
