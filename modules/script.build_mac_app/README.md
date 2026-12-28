# build_mac_app

Build the Neyvia Mac app from this checkout: npm run mac-app -- [options]

- **Public API:** `addToFeed`, `filesNaming`, `packUpdate`, `prepareMacSigning`, `serviceEnvironment`, `stagePrivateCommands`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [script.sign_mac_app](../script.sign_mac_app/README.md), [script.stage_evolver_core](../script.stage_evolver_core/README.md), [script.stage_mac_runtime](../script.stage_mac_runtime/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/build_mac_app.mjs](../../scripts/build_mac_app.mjs).
