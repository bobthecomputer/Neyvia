# memory_recall

Situation matching, local LAYA advisory selection and exact bounded M data.

- **Public API:** `data_literal`, `lesson_terms`, `matched_cues`, `packet_from_rows`, `packet_from_store`, `prepare_recall`, `prompt_situation`, `recall`, `record_line`, `refused_guidance`, `visible_chat_text`, `words`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.agent-turn.lessons`, `memory.shared-decisions`, `memory.work-ladder`, `rsi.policy.memory-records`, `sessions.presentation`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.cl.tokens](../backend.cl.tokens/README.md), [backend.context_engine](../backend.context_engine/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.memory_capture](../backend.memory_capture/README.md), [backend.memory_facts](../backend.memory_facts/README.md), [backend.memory_ladder](../backend.memory_ladder/README.md), [backend.memory_scope](../backend.memory_scope/README.md), [backend.search_words](../backend.search_words/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.working_memory](../backend.working_memory/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/memory_recall.py](../../src/grant_agent/memory_recall.py).
