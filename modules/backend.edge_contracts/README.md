# edge_contracts

Bounded, reproducible adversarial campaigns against the real contract host.

- **Public API:** `call`, `digest`, `example`, `invariant_digest`, `inventory`, `matrix`, `mutations`, `postcondition_campaign`, `proof_boundary`, `replaced`, `run`, `schema_campaign`, `summary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manual-checks.edge-contracts.status-reads-campaign`, `manual-checks.native-runtime.status-not-ok-when-nothing-ran`, `verify.worker.wall`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.edge_fixture_catalog](../backend.edge_fixture_catalog/README.md), [backend.edge_journeys](../backend.edge_journeys/README.md), [backend.edge_live_observations](../backend.edge_live_observations/README.md), [backend.edge_notes](../backend.edge_notes/README.md), [backend.native_arguments](../backend.native_arguments/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.proof_contracts](../backend.proof_contracts/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/edge_contracts.py](../../src/grant_agent/edge_contracts.py).
