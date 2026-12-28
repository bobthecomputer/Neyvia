# session_compaction

Durable semantic compaction at the model-input boundary.

- **Public API:** `CompactionError`, `SessionCompactor`, `kept_records`, `legal_cuts`, `lenient_fold`, `mechanical_fold`, `portable_checkpoint`, `restore_checkpoint`, `run_native_fold`, `split_packets`, `validate_evidence`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.context.measured-compaction`, `context.config.runtime-budget`, `context.native.compact-now`, `context.native.original-user-anchor`, `memory.compaction-fold-ladder`, `transparency.faithful-checkpoint`.
- **Dependencies:** [backend.chat_context](../backend.chat_context/README.md), [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.continuity_capsule](../backend.continuity_capsule/README.md), [backend.durability](../backend.durability/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.goal_loop](../backend.goal_loop/README.md), [backend.memory_recall](../backend.memory_recall/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/session_compaction.py](../../src/grant_agent/session_compaction.py).
