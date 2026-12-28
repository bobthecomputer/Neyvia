# native_context_recovery

Finite retries at the native provider boundary; completed tools are never retried.

- **Public API:** `AnswerCutShort`, `ContextOverflowExhausted`, `ProviderStreamError`, `is_context_overflow`, `overflow_provider`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `context.native.overflow`.
- **Dependencies:** [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.model_capacity](../backend.model_capacity/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/native_context_recovery.py](../../src/grant_agent/native_context_recovery.py).
