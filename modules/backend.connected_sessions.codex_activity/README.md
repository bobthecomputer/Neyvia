# codex_activity

Bounded provider activity observations; no timestamp is refreshed by polling.

- **Public API:** `activity_times`, `backing_owners`, `owned_backing`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/codex_activity.py](../../src/grant_agent/connected_sessions/codex_activity.py).
