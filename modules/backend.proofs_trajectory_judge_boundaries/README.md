# proofs_trajectory_judge_boundaries

Authored CL failure contracts. These never invoke a model or claim an agent succeeded.

- **Public API:** `failure_contracts`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `judge.boundary.budget-durable`, `judge.boundary.budget-once`, `judge.boundary.budget-pre-read`, `judge.boundary.citations-dropped`, `judge.boundary.completion-unproven-preserved`, `judge.boundary.contest-atomic`, `judge.boundary.contest-refusal-durable`, `judge.boundary.contest-supersedes-pending`, `judge.boundary.deadline-durable`, `judge.boundary.invalid-findings-refused`, `judge.boundary.observed-deviation-preserved`, `judge.boundary.observer-stops`, `judge.boundary.progress-unproven-refused`, `judge.boundary.reader-retired`.
- **Dependencies:** [backend.trajectory_judge.__init__](../backend.trajectory_judge.__init__/README.md), [backend.trajectory_judge.admission](../backend.trajectory_judge.admission/README.md), [backend.trajectory_judge.store](../backend.trajectory_judge.store/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_trajectory_judge_boundaries.py](../../src/grant_agent/proofs_trajectory_judge_boundaries.py).
