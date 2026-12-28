# external_chat_inventory

Read-only inventory of local Codex, Claude Code, and OpenCode chats.

- **Public API:** `invalidate_external_chats`, `list_external_chats`, `opencode_chats`, `opencode_database`, `opencode_databases`, `read_external_chat`, `resolve_external_chat`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.computer_identity](../backend.computer_identity/README.md), [backend.connected_chat_context](../backend.connected_chat_context/README.md), [backend.connected_chat_media](../backend.connected_chat_media/README.md), [backend.connected_sessions.codex_activity](../backend.connected_sessions.codex_activity/README.md), [backend.connected_sessions.titles](../backend.connected_sessions.titles/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/external_chat_inventory.py](../../src/grant_agent/external_chat_inventory.py).
