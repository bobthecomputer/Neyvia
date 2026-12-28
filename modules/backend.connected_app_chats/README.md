# connected_app_chats

Durable, idempotent dispatch for same-session connected app messages.

- **Public API:** `ConnectedAppChats`, `create_runs`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_claude_chats](../backend.connected_claude_chats/README.md), [backend.connected_codex_chats](../backend.connected_codex_chats/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_app_chats.py](../../src/grant_agent/connected_app_chats.py).
