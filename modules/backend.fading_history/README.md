# fading_history

Fading chat history: constant-size, age-faded replay of a long native chat, with zoomable detail.

- **Public API:** `FadingHistory`, `authored_request`, `exchange_starts`, `history_for`, `history_root`, `history_setting`, `is_output`, `page_records`, `project_note`, `project_records`, `record_text`, `replay_model_input`, `request_text`, `step_starts`.
- **Manual:** [manage.cl](../../manuals/cl/manage.cl), [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `context.native.original-user-anchor`, `context.native.tool-mask`, `efficiency.manual.fading-history-observes-goal`, `manage.switch.owner-only`, `memory.compaction-fold-ladder`, `memory.fading-history`, `memory.fading-history-recovery`.
- **Dependencies:** [backend.capability_contracts](../backend.capability_contracts/README.md), [backend.chat_context](../backend.chat_context/README.md), [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.context_window](../backend.context_window/README.md), [backend.durability](../backend.durability/README.md), [backend.fading_memory](../backend.fading_memory/README.md), [backend.goal_loop](../backend.goal_loop/README.md), [backend.prompt_contract](../backend.prompt_contract/README.md), [backend.session_compaction](../backend.session_compaction/README.md).
- **Owner:** Neyvia / manage.
- **Files:** [src/grant_agent/fading_history.py](../../src/grant_agent/fading_history.py).
