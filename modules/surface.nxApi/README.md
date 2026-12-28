# nxApi

One call path for the desktop app (Tauri IPC into the Python bridge) and the browser/phone (authenticated HTTP to the PC service).

- **Public API:** `NxError`, `askForSignIn`, `backendBase`, `callNx`, `desktopService`, `isDesktopApp`, `plainFailure`, `signOutHere`, `subscribeEvents`, `usesFixtures`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxDevFixtures](../surface.nxDevFixtures/README.md), [surface.nxDeviceContinuity](../surface.nxDeviceContinuity/README.md), [surface.nxListCache](../surface.nxListCache/README.md), [surface.nxRequestPriority](../surface.nxRequestPriority/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md), [surface.nxVisibleStream](../surface.nxVisibleStream/README.md).
- **Owner:** Neyvia / nxApi.
- **Files:** [web/src/neyvia/next/nxApi.js](../../web/src/neyvia/next/nxApi.js).
