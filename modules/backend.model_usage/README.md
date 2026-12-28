# model_usage

Usage receipts: context size and cumulative thread spend are different facts.

- **Public API:** `CodexUsage`, `accumulate_sdk_usage`, `add_summary_usage`, `claude_receipt`, `counters`, `include_compaction`, `record_run_usage`, `runtime_usage`, `sdk_receipt`, `spent_before`, `stream_sdk_usage`.
- **Manual:** [efficiency.cl](../../manuals/cl/efficiency.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `context.config.runtime-budget`, `p22.compaction-bookkeeping`, `usage.cache.unknown-not-zero`, `usage.codex.resumed-run`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / efficiency.
- **Files:** [src/grant_agent/model_usage.py](../../src/grant_agent/model_usage.py).
