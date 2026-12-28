# launch_card

The start card: an agent proposes the sessions in its chat, the person adjusts them and starts them with one click.

- **Public API:** `command`, `said_yes`, `start`, `view`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `packs.start.card`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_helpers](../backend.neyvia_helpers/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/launch_card.py](../../src/grant_agent/launch_card.py).
