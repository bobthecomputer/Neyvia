# NxRsiHistory

"What got better": the self-improvement loop's promoted changes, inside the normal chat (orchestration lives in the chat, never a separate screen).

- **Public API:** `NxRsiHistory`, `decidedLabel`, `rsi`, `useRsiHistory`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rsi.loop.history-card`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxRsiHistory.
- **Files:** [web/src/neyvia/next/NxRsiHistory.jsx](../../web/src/neyvia/next/NxRsiHistory.jsx).

# nxRsiHistory

What got better (NxRsiHistory.jsx): one closed line at the foot of a chat, opened only while a change waits for you.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxRsiHistory.css](../../web/src/neyvia/next/nxRsiHistory.css).
