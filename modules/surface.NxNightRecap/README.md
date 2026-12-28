# NxNightRecap

The morning recap on the home screen (plan 33 T4): what Night Shift, its suggestions and the self-improvement loop did while you were away, per mission and task, with each task's receipts (evidence, files it edited, its last words, the chat

- **Public API:** `NxNightRecap`, `recapHeadline`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.recap`, `nightshift.loop.recap-seen`, `nightshift.reads.shared`, `nightshift.truth.headless-ui`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxNightShiftParts](../surface.NxNightShiftParts/README.md), [surface.NxRsiHistory](../surface.NxRsiHistory/README.md), [surface.nxNightShiftApi](../surface.nxNightShiftApi/README.md), [surface.nxNightShiftModel](../surface.nxNightShiftModel/README.md), [surface.nxNightShiftReads](../surface.nxNightShiftReads/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxWhen](../surface.nxWhen/README.md).
- **Owner:** Neyvia / NxNightRecap.
- **Files:** [web/src/neyvia/next/NxNightRecap.jsx](../../web/src/neyvia/next/NxNightRecap.jsx).

# nxNightRecap

The night recap on the home screen (NxNightRecap.jsx).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxNightRecap.css](../../web/src/neyvia/next/nxNightRecap.css).
