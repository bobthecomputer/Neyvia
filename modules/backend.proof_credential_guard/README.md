# proof_credential_guard

Proof workers refuse saved credentials outside their disposable state.

- **Public API:** `authorize_provider_transport`, `check_access`, `check_process`, `disposable`, `install`, `prepare_broker_fixture`, `prepared_here`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs.saved-credential-boundary`, `verify.worker.wall`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/proof_credential_guard.py](../../src/grant_agent/proof_credential_guard.py).
