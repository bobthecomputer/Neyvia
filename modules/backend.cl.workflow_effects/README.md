# workflow_effects

CL effect family for neyvia.workflow.* (reusable one-click pipelines, plan 33 T8/T13).

- **Public API:** `checks_for`, `readonly`, `routine_snapshot`, `routine_verify`, `saved_id`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `workflow.cl.grounded-effects`, `workflow.full-access.observed-effects`, `workflow.notes-pdf-dictation.observed`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.__init__](../backend.cl.__init__/README.md), [backend.follow_ups](../backend.follow_ups/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift](../backend.nightshift/README.md).
- **Owner:** Neyvia / workflows.
- **Files:** [src/grant_agent/cl/workflow_effects.py](../../src/grant_agent/cl/workflow_effects.py).
