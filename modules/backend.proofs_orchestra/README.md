# proofs_orchestra

Orchestration in the chat: a sub-agent's own thread, writing to it, and starting a proposed plan's chosen steps.

- **Public API:** `ExchangeTransport`, `exchange_broker`, `self_check`, `wait_idle`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `orchestra.message.settles`, `orchestra.start-chosen-steps`, `orchestra.subagent-message`, `orchestra.subagent-thread`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_message](../backend.agents_message/README.md), [backend.agents_subthread](../backend.agents_subthread/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude](../backend.connected_sessions.claude/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proofs_a_providers](../backend.proofs_a_providers/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_orchestra.py](../../src/grant_agent/proofs_orchestra.py).
