# NxNightShift

"A list for while you're away": one line and Enter adds a task; the list says what needs you, what came out, what is being done and what is next.

- **Public API:** `ListRow`, `NxNightShift`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift.cl](../../manuals/cl/nightshift.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `calm.night.queue`, `nightshift.completion.authorable`, `nightshift.evidence.ui-payload`, `nightshift.truth.headless-ui`, `p22.nightshift.local-policy-ui-journey`.
- **Dependencies:** [surface.NxNightAdd](../surface.NxNightAdd/README.md), [surface.NxNightLimits](../surface.NxNightLimits/README.md), [surface.NxNightShiftOrg](../surface.NxNightShiftOrg/README.md), [surface.NxNightShiftSuggestions](../surface.NxNightShiftSuggestions/README.md), [surface.NxNightTask](../surface.NxNightTask/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxWorkAsk](../surface.NxWorkAsk/README.md), [surface.nxAwayModel](../surface.nxAwayModel/README.md), [surface.nxNightShiftApi](../surface.nxNightShiftApi/README.md), [surface.nxNightShiftModel](../surface.nxNightShiftModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxTaskAttention](../surface.nxTaskAttention/README.md), [surface.nxWhen](../surface.nxWhen/README.md), [surface.nxWorkPlace](../surface.nxWorkPlace/README.md).
- **Owner:** Neyvia / NxNightShift.
- **Files:** [web/src/neyvia/next/NxNightShift.jsx](../../web/src/neyvia/next/NxNightShift.jsx).

# nxNightShift

Pieces of the list for while you're away that also show elsewhere (NxNightShiftParts.jsx): last night in a few lines and what proves a task is done.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxNightShift.css](../../web/src/neyvia/next/nxNightShift.css).
