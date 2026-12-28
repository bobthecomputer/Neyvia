"""Replay a copy of a long native chat through PromptContract + fading + SessionCompactor, call by call.

usage: python scripts/compaction_replay.py <src_root> <copy of sessions.sqlite3> <scratch_state_dir> <fake|real> <out.json> [start_record] [key_root]
Run it on a COPY of a chat's .agent_control/neyvia_agent/sessions.sqlite3 (sqlite backup API), never the live file,
with every NEYVIA_*/FLUXIO_*/NX_* variable unset (the script drops them too). <src_root> picks the code under test, so
the same replay runs on an older tree (git archive) for a before/after. "real" reads the OpenCode Go key from
<key_root>/.agent_control/provider_secrets.json (the service's own store) in-process and never prints it.
Every model call of the chat is simulated at each step start (a user record, or a model response after tool
results), with a memory packet and a continuity packet that change every call, like the live ones. It also measures
how much of each request repeats the previous one byte for byte (what provider prompt caching can reuse).
Only the fold summarizer may call a model ("real": the chat's own route, opencode-go/deepseek-v4.1-flash).
"""
import asyncio
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

src, db, state, mode, out = sys.argv[1:6]
start_record = int(sys.argv[6]) if len(sys.argv) > 6 else 200
sys.path.insert(0, src)
for name in list(os.environ):
    if name.startswith(("NEYVIA_", "FLUXIO_", "NX_")):
        del os.environ[name]

from grant_agent.prompt_contract import PromptContract  # noqa: E402
from grant_agent.fading_history import FadingHistory, step_starts  # noqa: E402
from grant_agent.session_compaction import SessionCompactor  # noqa: E402
from grant_agent.compaction_policy import CompactionPolicy, ContextMeter, estimate_tokens  # noqa: E402

items = [json.loads(row[0]) for row in sqlite3.connect(db).execute("select message_data from agent_messages order by id")]
state = Path(state)
state.mkdir(parents=True, exist_ok=True)
# The chat's route as resolve_policy reads it today (documented DeepSeek 1M window, 400k ceiling, 64k reserve).
policy = CompactionPolicy("opencode-go/deepseek-v4.1-flash", 1_000_000, 1_000_000, 64_000,
                          source="documented-deepseek-context-2026-09-28")
instructions = "Fixed native instructions. " + "x" * 25_400  # ~8.5k estimated tokens: the chat's instructions+manuals+tools
meter = ContextMeter(instructions, [])
calls = []  # one row per fold request


async def fake_summarize(previous, rows):
    calls.append({"inputTokens": estimate_tokens(json.dumps({"previous_checkpoint": previous, "new_records": rows}, ensure_ascii=False)),
                  "rows": len(rows), "seconds": 0})
    return json.dumps({"goals": ["User request: install the Cyberpunk mods (fixture fold)"], "constraints": [], "decisions": [],
                       "completed_actions": ["Tool result: fixture"], "pending_work": [], "failures": [], "important_files": [],
                       "next_steps": [], "permissions": [], "tool_results": [], "keep_list": []})


summarize = fake_summarize
if mode == "real":
    # The chat route's own stored key (the one the live service uses), loaded in-process only, never printed.
    key_root = Path(sys.argv[7]) if len(sys.argv) > 7 else Path.cwd()
    _store = json.loads((key_root / ".agent_control/provider_secrets.json").read_text(encoding="utf-8"))
    os.environ["OPENCODE_API_KEY"] = _store["secrets"]["opencode-go"]
    from grant_agent.neyvia_agent import NeyviaAgentConfig, _provider_from_config
    from grant_agent.compaction_model import summarize as model_summarize
    selected = NeyviaAgentConfig(root=state, session_id="conversation_replay", model="deepseek-v4.1-flash", provider_id="opencode-go",
                                 base_url="https://opencode.ai/zen/go/v1", api_key_env="OPENCODE_API_KEY",
                                 transport="chat-completions")

    async def summarize(previous, rows):
        provider, _ = _provider_from_config(selected)
        usage = {}

        class Counted:
            def get_model(self, name):
                actual = provider.get_model(name)

                class Model:
                    async def get_response(self, **kwargs):
                        response = await actual.get_response(**kwargs)
                        u = response.usage
                        usage.update(input=getattr(u, "input_tokens", None), output=getattr(u, "output_tokens", None),
                                     cached=getattr(getattr(u, "input_tokens_details", None), "cached_tokens", None))
                        return response
                return Model()

        started = time.monotonic()
        try:
            return await model_summarize(Counted(), selected, compactor, previous, rows)
        finally:
            calls.append({"inputTokensEstimated": estimate_tokens(json.dumps({"previous_checkpoint": previous, "new_records": rows}, ensure_ascii=False)),
                          "rows": len(rows), "seconds": round(time.monotonic() - started, 1), "usage": usage})


events = []
compactor = SessionCompactor(state / "compaction" / "route.json", summarize, emit=events.append, policy=policy, meter=meter)
(state / "compaction").mkdir(exist_ok=True)
contract = PromptContract()
agent = SimpleNamespace(instructions=instructions)
contract.register(agent)
contract.compactor = compactor
contract.compaction_agent = id(agent)
contract.fading = FadingHistory(state / "fading", session_id="conversation_replay", recent_steps=24,
                                recent_budget=max(8_000, min(int(policy.trigger * 0.4), 48_000)), meter=meter, measure=meter.measure)


class Continuity:
    """Stands in for the continuity capsule: its packet changes every call, like the live one (it archives each call)."""
    START = "<neyvia-continuity>"

    def __init__(self):
        self.n = 0

    def capture_history(self, items):
        self.n += 1

    def text(self):
        return f"{self.START}\nContinuity capsule after {self.n} calls: " + "ask " * 200 + "\n</neyvia-continuity>"

    def split(self, items):  # current code
        return [i for i in items if not str(i.get("content", "")).startswith(self.START)], self.text()

    def inject(self, items):  # code before 11 Nov (packets in front)
        return [{"role": "user", "content": self.text()}, *items]


contract.continuity = Continuity()
memory = {"n": 0}
# The live memory packet is recalled each call (and the main chat's feed changes as other chats finish).
contract.memory_provider = lambda: {"section": f"<neyvia-memory>\nRecall packet for call {memory['n']}: " + "memory " * 300
                                    + "\n</neyvia-memory>", "tokens": 0}


def rows_of(items):
    return [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in items]


previous_rows = []


@dataclass
class ModelData:
    instructions: str
    input: list


points = [s for s in step_starts(items) if s >= start_record] + [len(items)]
rows = []
wall = time.monotonic()


async def main():
    for n, end in enumerate(points):
        global previous_rows
        memory["n"] = n
        model_input = list(items[:end])
        before_calls = len(calls)
        started = time.monotonic()
        result = contract(SimpleNamespace(agent=agent, model_data=ModelData(instructions, model_input)))
        if asyncio.iscoroutine(result):
            result = await result
        sent = result.input
        # The provider caches the longest prefix this request shares with the last one; whole matching records are
        # counted here (a record that only gained a suffix counts as fresh: a lower bound).
        sent_rows = rows_of(sent)
        common = 0
        while common < min(len(sent_rows), len(previous_rows)) and sent_rows[common] == previous_rows[common]:
            common += 1
        previous_rows = sent_rows
        sent_tokens = meter.measure(sent)
        prefix_tokens = meter.overhead + sum(estimate_tokens(r) for r in sent_rows[:common])
        rows.append({"call": n, "records": end, "originalTokens": meter.measure(model_input),
                     "sentTokens": sent_tokens, "prefixTokens": prefix_tokens, "freshTokens": sent_tokens - prefix_tokens,
                     "sentRecords": len(sent), "foldCalls": len(calls) - before_calls,
                     "seconds": round(time.monotonic() - started, 2), "status": compactor.stats.get("status")})


asyncio.run(main())
summary = {
    "src": src, "mode": mode, "records": len(items), "modelCallsSimulated": len(rows),
    "wallSeconds": round(time.monotonic() - wall, 1),
    "foldRequests": len(calls), "foldInputTokens": sum(c.get("inputTokens") or (c.get("usage") or {}).get("input") or c.get("inputTokensEstimated") or 0 for c in calls),
    "foldSeconds": round(sum(c["seconds"] for c in calls), 1),
    "compactionPasses": sum(1 for e in events if e.get("data", {}).get("eventType") == "context.compaction.completed"),
    "failedPasses": sum(1 for e in events if e.get("data", {}).get("eventType") == "context.compaction.failed"),
    "maxSentTokens": max(r["sentTokens"] for r in rows), "lastSentTokens": rows[-1]["sentTokens"],
    "sentTokensTotal": sum(r["sentTokens"] for r in rows),
    "freshTokensTotal": rows[0]["sentTokens"] + sum(r["freshTokens"] for r in rows[1:]),
    "prefixShare": round(sum(r["prefixTokens"] for r in rows[1:]) / max(1, sum(r["sentTokens"] for r in rows[1:])), 3),
    "freshMedian": sorted(r["freshTokens"] for r in rows)[len(rows) // 2],
    "lastOriginalTokens": rows[-1]["originalTokens"],
    "fadingRebuilds": contract.fading.stats.get("rebuilt") if contract.fading else None,
    "compactorStats": {k: v for k, v in compactor.stats.items() if k != "policy"},
}
Path(out).write_text(json.dumps({"summary": summary, "calls": calls, "rows": rows,
                                 "events": [e.get("data") for e in events]}, indent=1, default=str), encoding="utf-8")
print(json.dumps(summary, indent=1, default=str))
