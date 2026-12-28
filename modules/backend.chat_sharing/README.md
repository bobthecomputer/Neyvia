# chat_sharing

Whose model a chat is with, and whether its words may go to another model for Neyvia's own background work.

- **Public API:** `agent_of_model`, `app_of`, `asking_chat`, `asking_reader`, `cannot_run`, `chat_of`, `clean`, `for_this_chat`, `held_back`, `held_back_for`, `held_back_from`, `kept_from`, `kept_here`, `kept_here_env`, `last_look`, `other_companies`, `place`, `places`, `places_now`, `reader`, `reader_in`, `recaps_by_themselves`, `rules`, `runs_at_ollama`, `stays_here`, `turn_begins`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_work](../backend.chat_work/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.connected_sessions.opencode_history](../backend.connected_sessions.opencode_history/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.harness_mod_sessions](../backend.harness_mod_sessions/README.md), [backend.harness_registry](../backend.harness_registry/README.md), [backend.local_models](../backend.local_models/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_sharing.py](../../src/grant_agent/chat_sharing.py).
