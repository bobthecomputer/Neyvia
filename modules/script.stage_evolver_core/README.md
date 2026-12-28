# stage_evolver_core

Build and stage the exact native evaluator instead of requiring Cargo on an installed PC.

- **Public API:** `buildPathsRemapped`, `needsNoRuntime`, `remapsBuildPaths`, `shippedProgramEnv`, `stageEvolverCore`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/stage_evolver_core.mjs](../../scripts/stage_evolver_core.mjs).
