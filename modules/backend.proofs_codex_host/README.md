# proofs_codex_host

Codex host contract (connected_sessions/codex_host.py): a turn's running command survives a service restart.

- **Public API:** `require`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `codex.host.commands-survive-restart`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.codex](../backend.connected_sessions.codex/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_codex_host.py](../../src/grant_agent/proofs_codex_host.py).
