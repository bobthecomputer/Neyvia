# nxNightShiftApi

Night Shift over the generic backend command (plan 15 T10 contract): nightshift_<action>_command, the same call on the desktop (Tauri IPC) and in a browser (owner-authenticated HTTP).

- **Public API:** `lastList`, `nightshift`, `useNightShift`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift.cl](../../manuals/cl/nightshift.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.reads.shared`, `p22.nightshift.local-policy-ui-journey`.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxAwayFixture](../surface.nxAwayFixture/README.md), [surface.nxNightShiftReads](../surface.nxNightShiftReads/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / nxNightShiftApi.
- **Files:** [web/src/neyvia/next/nxNightShiftApi.js](../../web/src/neyvia/next/nxNightShiftApi.js).
