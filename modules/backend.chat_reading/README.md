# chat_reading

What an agent that uses Neyvia's tools may learn of the other chats, by the rule in ``chat_sharing``.

- **Public API:** `asking`, `because`, `chat_named`, `from_readable_chats`, `held`, `is_helper`, `kept`, `made_in`, `memory_chat`, `not_told`, `note_keeper`, `note_source`, `one_company`, `one_work`, `ran`, `readable_memories`, `shown`, `stays_here`, `told`, `why_not`, `why_not_record`, `why_not_sent`, `written_by`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.harness_mod_sessions](../backend.harness_mod_sessions/README.md), [backend.main_chat](../backend.main_chat/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_reading.py](../../src/grant_agent/chat_reading.py).
