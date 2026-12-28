# proofs_trajectory_judge

Executable CL contracts over actual persisted judge receipts; no model stand-ins.

- **Public API:** `self_check`, `validate_receipt`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `judge.contest.bounded`, `judge.findings.cited`, `judge.ledger.bounded`, `judge.model.identified`, `judge.tools.host-owned`.
- **Dependencies:** [backend.trajectory_judge.store](../backend.trajectory_judge.store/README.md), [backend.trajectory_judge_tools](../backend.trajectory_judge_tools/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_trajectory_judge.py](../../src/grant_agent/proofs_trajectory_judge.py).
