# nxAgentsApi

The user side of the Conductor (plan 15 T9) and Autopilot (T17).

- **Public API:** `autopilotDismiss`, `autopilotGet`, `autopilotList`, `autopilotResume`, `autopilotStart`, `autopilotStop`, `cancelScheduled`, `conductorControl`, `conductorGet`, `conductorList`, `conductorPlan`, `conductorReview`, `runtimeMatrix`, `saveProfile`, `workflowDelete`, `workflowDraft`, `workflowEvolve`, `workflowGet`, `workflowList`, `workflowNightshift`, `workflowResume`, `workflowRun`, `workflowRunGet`, `workflowRuns`, `workflowSave`, `workflowSchedule`, `workflowStop`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `workflow.panel.in-chat`.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxBus](../surface.nxBus/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md).
- **Owner:** Neyvia / nxAgentsApi.
- **Files:** [web/src/neyvia/next/nxAgentsApi.js](../../web/src/neyvia/next/nxAgentsApi.js).
