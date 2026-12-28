# agent_message_authority

Server-side destination decisions for messages from non-person senders.

- **Public API:** `admit`, `admit_plan`, `message_sender`, `mod_call_admission`, `observed`, `plan_destination`, `resolve_destination`, `same_destination`, `same_team`, `sender_session`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c2.scoped-delivery`.
- **Dependencies:** [backend.connected_sessions.answers](../backend.connected_sessions.answers/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agent_message_authority.py](../../src/grant_agent/agent_message_authority.py).
