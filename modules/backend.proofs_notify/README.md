# proofs_notify

Attention contracts: production transitions and local encrypted push, never external services.

- **Public API:** `feed_and_wait`, `interrupted_delivery`, `local_delivery_and_http`, `opened_push`, `require`, `run_state`, `self_check`, `settle`, `surfaces`, `transition_truth`, `transitions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `attention.agent.surfaces`, `attention.delivery.local-push`, `attention.failure-and-input`, `attention.feed.durable`, `attention.http.settings`, `attention.mission.review-before-done`, `attention.transitions.once`, `attention.transitions.retry`, `attention.wait.signalled`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.claude_code_mods](../backend.claude_code_mods/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.neyvia_workflows](../backend.neyvia_workflows/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.proofs_workflows](../backend.proofs_workflows/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_notify.py](../../src/grant_agent/proofs_notify.py).
