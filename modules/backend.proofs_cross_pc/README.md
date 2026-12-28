# proofs_cross_pc

Cross-PC proofs over two really paired loopback peers (plan 37 B12).

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `xpc.reads.checked`, `xpc.transfer.integrity`, `xpc.transfers.newest-first`.
- **Dependencies:** [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.proof_ports](../backend.proof_ports/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_cross_pc.py](../../src/grant_agent/proofs_cross_pc.py).
