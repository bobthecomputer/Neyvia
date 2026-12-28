# codex_capacity_retry

Capacity recovery within an existing Codex thread, never a replay of its tools.

- **Public API:** `CapacityRetry`, `safe_fresh_retry`, `turn_failure`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.no-replay-boundaries`, `capacity.same-thread-retry`, `capacity.total-budget`.
- **Dependencies:** [backend.model_capacity](../backend.model_capacity/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/codex_capacity_retry.py](../../src/grant_agent/codex_capacity_retry.py).
