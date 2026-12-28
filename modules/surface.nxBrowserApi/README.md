# nxBrowserApi

The integrated browser's user side (plans/15-handoff.md "## T20"): one shared state for Paul and agents, read from the PC service and changed only through its ops.

- **Public API:** `attachRuntime`, `coverNative`, `flushLayout`, `keepRuntimeAttached`, `recallFrame`, `rememberFrame`, `setPip`, `setSlot`, `sizeAgentPage`, `useAgentPresence`, `useAgentRuns`, `useBrowser`, `useFastPoll`, `usePip`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.agentview.nxAgentViewApi](../surface.agentview.nxAgentViewApi/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxBrowserModel](../surface.nxBrowserModel/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md).
- **Owner:** Neyvia / nxBrowserApi.
- **Files:** [web/src/neyvia/next/nxBrowserApi.js](../../web/src/neyvia/next/nxBrowserApi.js).
