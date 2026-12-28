# nxWorkflowModel

Workflows (plan 33 T8): a reusable one-click pipeline drafted in plain words, run with a check per step, retried, resumed, kept in the library, scheduled or handed to Night Shift.

- **Public API:** `KIND_LABEL`, `accessOf`, `accessRefusal`, `authorityLine`, `canResume`, `checkLine`, `durationText`, `effectOf`, `isLive`, `libraryLine`, `missingInputs`, `newRequestId`, `parseInput`, `shapeRun`, `statusOf`, `stepStatus`, `stepWhat`, `waitSecondsLeft`, `whenText`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.routines.manage`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxWorkflowModel.
- **Files:** [web/src/neyvia/next/nxWorkflowModel.js](../../web/src/neyvia/next/nxWorkflowModel.js).
