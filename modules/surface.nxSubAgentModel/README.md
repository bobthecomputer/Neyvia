# nxSubAgentModel

Sub-agents a chat started, read from the parent's own transcript items (orchestration lives in the chat).

- **Public API:** `STATUS`, `clock`, `deliveryWords`, `isLive`, `isMissionProposal`, `isSubAgentSpawn`, `lastLine`, `missionIdOf`, `modelLabel`, `selfStartedFacts`, `statusOf`, `subAgentRow`, `taskRow`, `workPlanRequest`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxModelLabel](../surface.nxModelLabel/README.md).
- **Owner:** Neyvia / nxSubAgentModel.
- **Files:** [web/src/neyvia/next/nxSubAgentModel.js](../../web/src/neyvia/next/nxSubAgentModel.js).
