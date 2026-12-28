# NxChecklist

The agent's own checklist, pinned just above the composer (plan 12 §1A).

- **Public API:** `NxChecklist`, `NxChecklistCard`, `NxPlanSteps`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.plan.readable-row`, `p22.agents.checklist-dashboard-journey`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxMorph](../surface.nxMorph/README.md), [surface.nxPlanModel](../surface.nxPlanModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxChecklist.
- **Files:** [web/src/neyvia/next/NxChecklist.jsx](../../web/src/neyvia/next/NxChecklist.jsx).

# nxChecklist

The agent's checklist above the composer (NxChecklist.jsx).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxChecklist.css](../../web/src/neyvia/next/nxChecklist.css).
