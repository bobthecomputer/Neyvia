# NxAutopilot

Autopilot mode on a chat (plan 15 T17).

- **Public API:** `AutopilotPanel`, `AutopilotScope`, `AutopilotToggle`, `useAutopilotMode`, `useAutopilotRuns`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.autopilot.remove`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.nxAgentsApi](../surface.nxAgentsApi/README.md), [surface.nxAutopilotModel](../surface.nxAutopilotModel/README.md), [surface.nxConductorModel](../surface.nxConductorModel/README.md), [surface.nxOrchestraStore](../surface.nxOrchestraStore/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxAutopilot.
- **Files:** [web/src/neyvia/next/NxAutopilot.jsx](../../web/src/neyvia/next/NxAutopilot.jsx).

# nxAutopilot

Autopilot (NxAutopilot.jsx): the run above the composer, the switch and the scope inside it.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxAutopilot.css](../../web/src/neyvia/next/nxAutopilot.css).
