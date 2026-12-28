"""Real-number contracts: what a run spent and what LAYA kept out are measured or shown as unknown, never guessed.

Pure: a fixture run object, a scratch LAYA ledger and the o200k tokenizer; no live chat, model or provider.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("usage.codex.resumed-run", "usage.cache.unknown-not-zero", "laya.tokens.counted", "laya.computer-use.receipts")


def require(contract, value, message):
    if not value:
        raise ValueError(contract + ": " + message)


def _tally(input_tokens, output_tokens, cached):
    return {"inputTokens": input_tokens, "outputTokens": output_tokens, "cachedInputTokens": cached,
            "totalTokens": input_tokens + output_tokens}


def codex_resumed():
    from .model_usage import CodexUsage, record_run_usage
    c = "usage.codex.resumed-run"
    # A resumed chat: the thread already holds 40,000 in and 6,000 out before this run's first call.
    run = SimpleNamespace(usage_tracker=CodexUsage(), data={})
    first = {"type": "usage.updated", "threadTotal": _tally(41_500, 6_300, 38_000), "last": _tally(1_500, 300, 1_200)}
    require(c, record_run_usage(run, first), "the first update is recorded")
    receipt = run.data["usage"]
    require(c, (receipt["inputTokens"], receipt["outputTokens"]) == (1_500, 300) and receipt["coverage"] == "reported",
            f"the first update of a resumed run counts only its own call (total minus last), not the thread's history: {receipt}")
    record_run_usage(run, {"type": "usage.updated", "threadTotal": _tally(43_600, 6_700, 39_900), "last": _tally(2_100, 400, 1_900)})
    receipt = run.data["usage"]
    require(c, (receipt["inputTokens"], receipt["outputTokens"], receipt["cachedInputTokens"]) == (3_600, 700, 3_100),
            f"later updates add to the run from the same baseline: {receipt}")
    # An explicit baseline from the app wins over the derived one.
    run = SimpleNamespace(usage_tracker=CodexUsage(), data={})
    record_run_usage(run, {"type": "usage.baseline", "threadTotal": _tally(40_000, 6_000, 37_000)})
    record_run_usage(run, {"type": "usage.updated", "threadTotal": _tally(41_000, 6_100, 37_500), "last": _tally(900, 90, 400)})
    require(c, run.data["usage"]["inputTokens"] == 1_000, "an explicit baseline is used as is")
    # Inconsistent numbers (last larger than the thread) never become a spend claim.
    run = SimpleNamespace(usage_tracker=CodexUsage(), data={})
    record_run_usage(run, {"type": "usage.updated", "threadTotal": _tally(500, 50, 0), "last": _tally(900, 90, 0)})
    receipt = run.data["usage"]
    require(c, receipt["inputTokens"] is None and receipt["coverage"] == "thread_total_only",
            f"when the run's share cannot be derived it says thread total only: {receipt}")
    return {"firstUpdate": [1_500, 300], "afterTwo": [3_600, 700, 3_100]}


def cache_unknown():
    from .model_usage import accumulate_sdk_usage, counters
    c = "usage.cache.unknown-not-zero"
    accumulated = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "totalTokens": 0,
                   "reportedByTransport": True, "cachedInputTokens": 0}
    reported = SimpleNamespace(requests=1, input_tokens=1_000, output_tokens=200, total_tokens=1_200,
                               input_tokens_details=SimpleNamespace(cached_tokens=600))
    accumulate_sdk_usage(accumulated, reported, 1)
    require(c, accumulated["cachedInputTokens"] == 600, "a reported cache count is kept")
    silent = SimpleNamespace(requests=1, input_tokens=800, output_tokens=100, total_tokens=900, input_tokens_details=None)
    accumulate_sdk_usage(accumulated, silent, 1)
    require(c, accumulated["cachedInputTokens"] is None and accumulated["inputTokens"] == 1_800,
            f"once a call does not report its cache, the run's cache share is unknown, not a smaller number: {accumulated}")
    require(c, counters({"inputTokens": 5, "outputTokens": 1})["cachedInputTokens"] is None, "a missing cache count reads as unknown")
    source = (Path(__file__).resolve().parent / "neyvia_agent.py").read_text(encoding="utf-8")
    require(c, 'usage.get("cached_input_tokens", 0)' not in source, "the native receipt does not default an unreported cache count to 0")
    return {"afterSilentCall": accumulated}


def laya_counted(scratch):
    from .cl.tokens import count_tokens
    from .laya_ledger import record, rows, _group
    c = "laya.tokens.counted"
    root = Path(scratch) / "laya"
    payload = json.dumps({"scene": {"title": "Owned drive", "elements": [{"id": "e1", "name": "Apply line"}]}, "goal": "Apply line"})
    answered = record(root, task="browser", path="laya", decision="click Apply line", outcome="answered", prompt_text=payload)
    require(c, answered["tokensCounted"] and answered["tokensKeptOut"] == count_tokens(payload) > 0,
            f"an answered decision counts the exact payload with the o200k tokenizer: {answered}")
    escalated = record(root, task="browser", path="laya", decision="unsure", outcome="escalated", prompt_text=payload)
    advisory = record(root, task="triage", path="laya", decision="hint", outcome="answered", prompt_text=payload, claims=False)
    blind = record(root, task="desktop", path="laya", decision="click", outcome="answered")
    require(c, not escalated["tokensCounted"] and not advisory["tokensCounted"] and not blind["tokensCounted"],
            "escalations, advisories the model still receives, and rows with no payload claim nothing")
    folder = root.resolve() / ".neyvia" / "laya"
    with (folder / "decisions.jsonl").open("a", encoding="utf-8") as stream:  # a row from before 19 Oct: estimate only
        stream.write(json.dumps({"at": "2026-10-10T10:00:00.000+00:00", "task": "browser", "path": "laya", "decision": "old",
                                 "outcome": "answered", "latencyMs": 3, "tokensSavedEstimate": 900}) + "\n")
    total = _group(rows(root))["tokensKeptOut"]
    require(c, total == count_tokens(payload), f"the total is the sum of counted rows only; old estimates are excluded: {total}")
    return {"payloadTokens": count_tokens(payload), "total": total}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    scratch = Path(scratch or tempfile.mkdtemp(prefix="proofs-real-numbers-")).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    cases = []
    from .proofs_trust_misc import computer_case
    for contract, operation in (("laya.computer-use.receipts", lambda: computer_case(scratch)), ("usage.codex.resumed-run", codex_resumed), ("usage.cache.unknown-not-zero", cache_unknown),
                                ("laya.tokens.counted", lambda: laya_counted(scratch))):
        if not wants(contract):
            continue
        try:
            cases.append({"id": contract, "contracts": [contract], "ok": True, "observed": operation()})
        except Exception as error:  # noqa: BLE001  a failed case is reported, not raised
            cases.append({"id": contract, "contracts": [contract], "ok": False, "error": type(error).__name__ + ": " + str(error)})
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": [identity for case in cases if case["ok"] for identity in case["contracts"]],
            "boundary": "fixture run, scratch LAYA ledger, o200k tokenizer; no live chat, model or provider"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
