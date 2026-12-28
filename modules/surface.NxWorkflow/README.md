# NxWorkflow

Workflows (plan 33 T8), in the normal chat above the composer: Paul describes a multi-step job in plain words with the Workflow switch on; Neyvia drafts it (steps = tools, manual procedures, agent turns, a check per step) and the draft show

- **Public API:** `RoutineLibrary`, `WorkflowPanel`, `WorkflowToggle`, `draftWorkflow`, `useWorkflowMode`, `useWorkflowRuns`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.routines.manage`, `workflow.panel.in-chat`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxAgentsApi](../surface.nxAgentsApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxRoutineDrafts](../surface.nxRoutineDrafts/README.md), [surface.nxWorkflowModel](../surface.nxWorkflowModel/README.md).
- **Owner:** Neyvia / NxWorkflow.
- **Files:** [web/src/neyvia/next/NxWorkflow.jsx](../../web/src/neyvia/next/NxWorkflow.jsx).

# nxWorkflow

Workflows (NxWorkflow.jsx): the draft card, the run above the composer and the switch.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxWorkflow.css](../../web/src/neyvia/next/nxWorkflow.css).
