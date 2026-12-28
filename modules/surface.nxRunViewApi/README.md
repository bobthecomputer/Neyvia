# nxRunViewApi

One read of a chat's run view (connected_session_run_view_command) shared by every surface that shows it: the chat's run deck, the images after each step and the live preview pane.

- **Public API:** `refreshRunView`, `useCachedRunView`, `useRunView`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSummaryCadence](../surface.nxSummaryCadence/README.md).
- **Owner:** Neyvia / nxRunViewApi.
- **Files:** [web/src/neyvia/next/nxRunViewApi.js](../../web/src/neyvia/next/nxRunViewApi.js).
