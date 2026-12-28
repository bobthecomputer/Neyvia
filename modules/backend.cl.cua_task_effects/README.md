# cua_task_effects

Observer-bound desktop task effects on the existing isolated CUA owner.

- **Public API:** `checks_for`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cua.drive.task-effect`, `workflow.full-access.observed-effects`.
- **Dependencies:** [backend.cua_task](../backend.cua_task/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md).
- **Owner:** Neyvia / workflows.
- **Files:** [src/grant_agent/cl/cua_task_effects.py](../../src/grant_agent/cl/cua_task_effects.py).
