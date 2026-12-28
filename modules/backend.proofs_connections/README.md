# proofs_connections

Pure cases for the connections screen's invariants (track CONN): no process, network or credential is touched.

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.access.bound-observation`, `conn.chat.tools-reachable`, `conn.checks.bound`, `conn.claude.one-sign-in`, `conn.forget-key.neyvia-store`, `conn.harness.catalog-sources`, `conn.install.lifecycle`, `conn.keys.every-provider`, `conn.opencode-go.renew`, `conn.read.no-probe`, `conn.screen.invariants`, `conn.signin.generic`, `conn.signout.own-logout`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.claude](../backend.connected_sessions.claude/README.md), [backend.connected_sessions.claude_login](../backend.connected_sessions.claude_login/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_contracts](../backend.proof_contracts/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.proofs_chat_tools](../backend.proofs_chat_tools/README.md), [backend.proofs_connections_auth](../backend.proofs_connections_auth/README.md), [backend.proofs_harness_sources](../backend.proofs_harness_sources/README.md), [backend.proofs_trust_misc](../backend.proofs_trust_misc/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_connections.py](../../src/grant_agent/proofs_connections.py).
