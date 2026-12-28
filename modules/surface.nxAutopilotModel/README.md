# nxAutopilotModel

Autopilot (plan 15 T17): one intent becomes a checklist; each item runs a manual procedure or its compiled script with executable checks, and only real judgement points go to a model.

- **Public API:** `READ_TOOLS`, `SCOPES`, `agentTurnsOf`, `attributeCalls`, `callPurpose`, `checkLine`, `isLive`, `itemRoute`, `mirrorsPlan`, `newRequestId`, `plainProblem`, `procedureName`, `runSentence`, `scopeOf`, `scopeTools`, `shapeRun`, `statusOf`, `usageOf`, `workerView`.
- **Manual:** [autopilot.cl](../../manuals/cl/autopilot.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `autopilot.attributeCalls`, `autopilot.checkLine`, `autopilot.scopeOf`, `autopilot.scopeTools`, `autopilot.shapeRun`, `chat.autopilot.one-item`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxAutopilotModel.
- **Files:** [web/src/neyvia/next/nxAutopilotModel.js](../../web/src/neyvia/next/nxAutopilotModel.js).
