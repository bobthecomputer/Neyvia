# nxAgentViewApi

The agent view's user side (src/grant_agent/neyvia_agentview.py): GET  /api/ui/agentview/runs                                   every run with its surfaces and latest steps GET  /api/ui/agentview/frame?run=&surface=&since=&fps=&after=  chan

- **Public API:** `holdExampleRuns`, `keyframeUrl`, `listRuns`, `readFrame`, `readTimeline`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.agentview.nxAgentViewExample](../surface.agentview.nxAgentViewExample/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md).
- **Owner:** Neyvia / nxAgentViewApi.
- **Files:** [web/src/neyvia/next/agentview/nxAgentViewApi.js](../../web/src/neyvia/next/agentview/nxAgentViewApi.js).
