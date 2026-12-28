# proofs_capacity

Capacity contracts: "the model is at capacity" never ends a turn (plan 33 §1.1).

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.broker-same-session`, `capacity.native-cli-bridges`, `capacity.no-replay-boundaries`, `capacity.same-thread-retry`, `capacity.signal`, `capacity.stop-and-deadline`, `capacity.total-budget`, `capacity.transport-budget`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.codex_capacity_retry](../backend.codex_capacity_retry/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.nightshift_resume](../backend.nightshift_resume/README.md), [backend.proofs_a_sessions](../backend.proofs_a_sessions/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_capacity.py](../../src/grant_agent/proofs_capacity.py).
