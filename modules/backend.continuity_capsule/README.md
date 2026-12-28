# continuity_capsule

Deterministic CL continuity around provider history, never a replacement for it.

- **Public API:** `ContinuityCapsule`, `capture_direct`, `finish_direct`, `for_config`, `for_gateway`, `is_capsule`, `prepare_direct`, `preserve_direct`, `project_record`, `record_cl`, `record_cl_result`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `transparency.connected-restore`.
- **Dependencies:** [backend.action_receipts](../backend.action_receipts/README.md), [backend.agent_questions](../backend.agent_questions/README.md), [backend.chat_context](../backend.chat_context/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.cl.tokens](../backend.cl.tokens/README.md), [backend.cl.turn_context](../backend.cl.turn_context/README.md), [backend.connected_history_archive](../backend.connected_history_archive/README.md), [backend.connected_recall](../backend.connected_recall/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.durability](../backend.durability/README.md), [backend.goal_loop](../backend.goal_loop/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.intent_brief](../backend.intent_brief/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.session_compaction](../backend.session_compaction/README.md), [backend.task_briefing](../backend.task_briefing/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/continuity_capsule.py](../../src/grant_agent/continuity_capsule.py).
