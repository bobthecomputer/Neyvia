# neyvia_conversations

Read the latest durable goal checkpoint without treating model text as state.

- **Public API:** `NeyviaConversationStore`, `build_lead_workers_preset`, `generated_title`, `typed_plan_hash`, `utc_now_iso`, `validate_typed_lead_plan`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `native.saved-turn-keeps-proof`, `neyvia-core.conversation-activity`, `neyvia-core.conversation-deletion`, `neyvia-core.conversation-import`, `neyvia-core.conversation-pages`, `neyvia-core.conversation-question`, `neyvia-core.conversation-receipts`, `neyvia-core.conversation-turns`, `p22.chat-storage-compaction-outcome`, `proofs-b.engine.workflow`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_delta](../backend.agent_delta/README.md), [backend.conversation_activity](../backend.conversation_activity/README.md), [backend.durability](../backend.durability/README.md), [backend.efficient_workflow](../backend.efficient_workflow/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.kept_databases](../backend.kept_databases/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.proofs_d_neyvia](../backend.proofs_d_neyvia/README.md), [backend.search_words](../backend.search_words/README.md), [backend.semantic_missions](../backend.semantic_missions/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.verified_operations](../backend.verified_operations/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_conversations.py](../../src/grant_agent/neyvia_conversations.py).
