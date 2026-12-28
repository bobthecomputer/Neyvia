# sources

Read only the named conversation stores, streaming; reject automation before learning.

- **Public API:** `append_neyvia`, `build_profile`, `classify`, `claude_turns`, `codex_turns`, `human`, `intake`, `is_feedback_memory`, `json_rows`, `neyvia_pairs`, `pairs`, `split_side`, `text_of`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.second_look.engine](../backend.second_look.engine/README.md), [backend.second_look.models](../backend.second_look.models/README.md), [backend.second_look.profile](../backend.second_look.profile/README.md), [backend.second_look.receipts](../backend.second_look.receipts/README.md), [backend.second_look.store](../backend.second_look.store/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.time_zones](../backend.time_zones/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/second_look/sources.py](../../src/grant_agent/second_look/sources.py).
