# proofs_projectless

CL checks for private chat files, ordinary grouping and same-conversation promotion. No model is mocked as real.

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sessions.projectless.grouping`, `sessions.projectless.make-project`, `sessions.projectless.preflight`, `sessions.projectless.private-home`.
- **Dependencies:** [backend.chat_projects](../backend.chat_projects/README.md), [backend.cl.__init__](../backend.cl.__init__/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.neyvia_cl](../backend.neyvia_cl/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_projectless.py](../../src/grant_agent/proofs_projectless.py).
