# nxConductorModel

The Conductor (plan 15 T9): one goal becomes a routed task tree.

- **Public API:** `PROFILES`, `checkLines`, `conductorOf`, `durationText`, `mergeJobs`, `phaseOf`, `planProblems`, `routeLine`, `shapeJob`, `taskTone`, `turnKind`.
- **Manual:** [conductor.cl](../../manuals/cl/conductor.cl), [efficiency.cl](../../manuals/cl/efficiency.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conductor.mergeJobs`, `conductor.planProblems`, `conductor.shapeJob`, `conductor.turnKind`, `usage.codex.resumed-run`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxConductorModel.
- **Files:** [web/src/neyvia/next/nxConductorModel.js](../../web/src/neyvia/next/nxConductorModel.js).
