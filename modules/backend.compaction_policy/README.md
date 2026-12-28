# compaction_policy

Route-specific context admission. Pricing never silently becomes a stop budget.

- **Public API:** `CompactionPolicy`, `ContextMeter`, `estimate_tokens`, `price_threshold`, `resolve_policy`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.context.window-unknown`, `context.config.runtime-budget`, `memory.compaction-fold-ladder`, `p22.context-admission`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/compaction_policy.py](../../src/grant_agent/compaction_policy.py).
