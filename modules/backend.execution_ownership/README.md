# execution_ownership

Single-host execution ownership, independent of a browser connection.

- **Public API:** `ExecutionOwnership`, `atomic_file_replace`, `file_write`, `run_owned`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `awareness.exclusive.atomic`, `proofs-b.harness.independent-leases`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.resource_admission](../backend.resource_admission/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/execution_ownership.py](../../src/grant_agent/execution_ownership.py).
