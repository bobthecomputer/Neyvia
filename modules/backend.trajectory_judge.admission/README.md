# admission

Deterministic admission for live progress assessments; it never invents a positive verdict.

- **Public API:** `claim_type`, `validate_admission`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.second_look.receipts](../backend.second_look.receipts/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/trajectory_judge/admission.py](../../src/grant_agent/trajectory_judge/admission.py).
