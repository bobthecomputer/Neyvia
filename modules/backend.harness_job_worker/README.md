# harness_job_worker

Return remaining wall-clock budget measured from persisted launch time.

- **Public API:** `ExecutionPlace`, `main`, `run_harness_job`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-b.harness.budget`, `proofs-b.harness.budget-input`, `proofs-b.harness.execution`, `proofs-b.harness.lifecycle`.
- **Dependencies:** [backend.harness_execution_capacity](../backend.harness_execution_capacity/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.neyvia_conductor](../backend.neyvia_conductor/README.md), [backend.proofs_b_harness](../backend.proofs_b_harness/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_job_worker.py](../../src/grant_agent/harness_job_worker.py).
