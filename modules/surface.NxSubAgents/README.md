# NxSubAgents

Sub-agents inside the chat that started them (orchestration lives in the chat): one row per agent with its name, what it is doing and for how long.

- **Public API:** `NxSubAgents`, `SubAgentCard`, `SubAgentDetail`.
- **Manual:** [harness-mods.cl](../../manuals/cl/harness-mods.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `helpers.card.states`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxRunProgress](../surface.NxRunProgress/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPlanModel](../surface.nxPlanModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxRunViewApi](../surface.nxRunViewApi/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSubAgentModel](../surface.nxSubAgentModel/README.md), [surface.nxSubAgentThreads](../surface.nxSubAgentThreads/README.md).
- **Owner:** Neyvia / NxSubAgents.
- **Files:** [web/src/neyvia/next/NxSubAgents.jsx](../../web/src/neyvia/next/NxSubAgents.jsx).

# nxSubAgents

Sub-agents inside the chat that started them (NxSubAgents.jsx): one row each, motion only while it works.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxSubAgents.css](../../web/src/neyvia/next/nxSubAgents.css).
