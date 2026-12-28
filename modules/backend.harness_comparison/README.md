# harness_comparison

Deterministic, receipt-backed comparison for installed Neyvia harnesses.

- **Public API:** `capability_coverage`, `eligibility`, `grade_output`, `parse_marked_result`, `run_contract_pair`, `run_owned_contracts`, `select_leader`, `summarize_attempts`, `task_by_id`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `adapters.comparison.grading`, `adapters.comparison.leader`, `c5.comparison.cold-state`, `c5.evidence.boundary`.
- **Dependencies:** [backend.behavioral_experiments](../backend.behavioral_experiments/README.md), [backend.durability](../backend.durability/README.md), [backend.evolver_workspace](../backend.evolver_workspace/README.md), [backend.proofs_b_adapters](../backend.proofs_b_adapters/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_comparison.py](../../src/grant_agent/harness_comparison.py).
