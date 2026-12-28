# agents_message_effects

Observe the exact durable message/stop receipt, including idempotent replay.

- **Public API:** `checks_for`, `readonly`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_message_authority](../backend.agent_message_authority/README.md), [backend.agents_message](../backend.agents_message/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cl/agents_message_effects.py](../../src/grant_agent/cl/agents_message_effects.py).
