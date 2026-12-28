# proofs_remote

Remote (Other PCs: apps) proofs on a live loopback share (plan 37 B12).

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `remote.checks.bound`, `remote.invite.single-use`, `remote.kill.stops-now`, `remote.password.refused`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_remote](../backend.neyvia_remote/README.md), [backend.proof_ports](../backend.proof_ports/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_remote.py](../../src/grant_agent/proofs_remote.py).
