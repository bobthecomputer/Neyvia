# said_memory

Words the person said, handed to every new chat whichever agent runs it (PRODUCT-NEEDS N6, N7, N8, N39).

- **Public API:** `begin_turn`, `block`, `collect`, `day`, `delivered`, `handed`, `memory_line`, `note_saved`, `pack_lines`, `persist`, `rank`, `row_text`, `rule_line`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.said-edit-forget`, `memory.said-handover`, `memory.said-only-person-words`, `memory.said-pack-parity`, `memory.said-saved-row`.
- **Dependencies:** [backend.chat_reading](../backend.chat_reading/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.claude_code_mods](../backend.claude_code_mods/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.durability](../backend.durability/README.md), [backend.intent_brief](../backend.intent_brief/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.memory_facts](../backend.memory_facts/README.md), [backend.neyvia_memory_tools](../backend.neyvia_memory_tools/README.md), [backend.search_words](../backend.search_words/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/said_memory.py](../../src/grant_agent/said_memory.py).
