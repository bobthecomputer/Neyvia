# connected_recall

Connected history retention and lookup. No provider calls or inferred authority.

- **Public API:** `HistoryUnreadable`, `bound_history`, `boundary_key`, `capture_connected`, `completed_compaction`, `drop_unopened_copy`, `enabled`, `history_tool`, `launched_history`, `mark_boundary`, `native_history`, `note_opened`, `nothing_recorded`, `recall_arm`, `restore`, `schedule_capture`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [transparency.cl](../../manuals/cl/transparency.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `transparency.connected-recall`.
- **Dependencies:** [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.connected_recall_opencode](../backend.connected_recall_opencode/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.continuity_capsule](../backend.continuity_capsule/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / transparency.
- **Files:** [src/grant_agent/connected_recall.py](../../src/grant_agent/connected_recall.py).
