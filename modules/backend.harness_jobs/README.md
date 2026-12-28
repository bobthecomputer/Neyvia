# harness_jobs

Derive truthful metrics without mutating legacy durable receipts.

- **Public API:** `HarnessJobStore`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conductor.verifier.cross-checked`, `proofs-b.browser.blocked-receipt`, `proofs-b.harness.admission`, `proofs-b.harness.budget`, `proofs-b.harness.identity`, `proofs-b.harness.independent-leases`, `proofs-b.harness.lifecycle`, `proofs-b.harness.lock-recovery`, `proofs-b.harness.observation`, `proofs-b.harness.policy`.
- **Dependencies:** [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_b_harness](../backend.proofs_b_harness/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_jobs.py](../../src/grant_agent/harness_jobs.py).
