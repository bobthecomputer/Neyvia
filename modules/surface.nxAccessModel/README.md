# nxAccessModel

Release QA M16: a chat that runs Read only cannot save anything, and an agent can still say it showed a file.

- **Public API:** `afterPlan`, `asksPicture`, `blockedByReadOnly`, `carriedChoice`, `claimsShown`, `editMode`, `effectiveAccess`, `fullMode`, `hollowClaims`, `isReadOnly`, `keptMode`, `needsWrites`, `pickedMode`, `savedTurnAccess`, `turnAccess`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.access.ask-only-for-files`.
- **Dependencies:** [surface.nxWorkflowModel](../surface.nxWorkflowModel/README.md).
- **Owner:** Neyvia / nxAccessModel.
- **Files:** [web/src/neyvia/next/nxAccessModel.js](../../web/src/neyvia/next/nxAccessModel.js).
