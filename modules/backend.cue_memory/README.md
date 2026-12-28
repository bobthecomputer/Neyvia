# cue_memory

Private cue memory. The caller must supply a server-bound scope, never tool args.

- **Public API:** `CueMemoryStore`, `Generation`, `MemoryContext`, `MemoryRefusal`, `RevocationWatch`, `agent_context`, `auto_lesson`, `binding_changed`, `bindings_version`, `canonical`, `claim_fields`, `close_readers`, `file_busy`, `fingerprint`, `given_in`, `lesson_expiry`, `now`, `patiently`, `private_sessions`, `read_database`, `require_context`, `text`, `writes_active`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `connected.events.stream-fence`, `learn.switch-back`, `memory.automatic-procedures`, `memory.correction-security`, `memory.meaning-validity`, `memory.observed-use`, `memory.private-fence.cached`, `memory.project-facts`, `memory.revocation-watch.per-turn`, `memory.said-edit-forget`, `rsi.policy.memory-records`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.memory_capture](../backend.memory_capture/README.md), [backend.memory_facts](../backend.memory_facts/README.md), [backend.memory_scope](../backend.memory_scope/README.md), [backend.search_words](../backend.search_words/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/cue_memory.py](../../src/grant_agent/cue_memory.py).
