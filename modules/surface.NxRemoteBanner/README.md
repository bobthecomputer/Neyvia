# NxRemoteBanner

Remote control's shared state (GET /api/ui/remote/state), polled once a second while this PC shares a window or uses another PC, every few seconds otherwise.

- **Public API:** `NxRemoteBanner`, `refreshRemote`, `useRemoteState`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxRemoteApi](../surface.nxRemoteApi/README.md), [surface.nxRemoteModel](../surface.nxRemoteModel/README.md), [surface.nxVisibleStream](../surface.nxVisibleStream/README.md).
- **Owner:** Neyvia / NxRemoteBanner.
- **Files:** [web/src/neyvia/next/NxRemoteBanner.jsx](../../web/src/neyvia/next/NxRemoteBanner.jsx).
