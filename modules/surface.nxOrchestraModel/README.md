# nxOrchestraModel

The orchestration document (Paul's own Autopilot): a block page inside the chat that defines a mission — goal, agents, tasks, budget, acceptance — and is also its live control surface.

- **Public API:** `BLOCK_TYPES`, `EFFORTS`, `PERMISSIONS`, `TASK_STATE`, `agentName`, `blockLabel`, `compileDoc`, `compileTaskPrompt`, `diffDoc`, `docFromAutopilot`, `docFromConductor`, `docFromMission`, `emptyDoc`, `forNewVersion`, `formatTokens`, `insertBlock`, `makeBlock`, `matchBlockTypes`, `missionControls`, `moveBlock`, `newBlockId`, `nextTaskKey`, `numbering`, `permissionLabel`, `removeBlock`, `taskStatus`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxMissionsModel](../surface.nxMissionsModel/README.md).
- **Owner:** Neyvia / nxOrchestraModel.
- **Files:** [web/src/neyvia/next/nxOrchestraModel.js](../../web/src/neyvia/next/nxOrchestraModel.js).
