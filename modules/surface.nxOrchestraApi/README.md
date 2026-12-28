# nxOrchestraApi

The orchestration document over the real mission API (/api/ui/missions: list, create, control) and the agents overview (which run is which chat).

- **Public API:** `useChatWork`, `useMissionList`, `useRunChats`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxAgentsOverviewApi](../surface.nxAgentsOverviewApi/README.md), [surface.nxBus](../surface.nxBus/README.md), [surface.nxOrchestraModel](../surface.nxOrchestraModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md).
- **Owner:** Neyvia / nxOrchestraApi.
- **Files:** [web/src/neyvia/next/nxOrchestraApi.js](../../web/src/neyvia/next/nxOrchestraApi.js).
