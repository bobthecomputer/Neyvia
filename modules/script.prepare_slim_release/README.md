# prepare_slim_release

Stage a signed desktop base pack and add-ons without installing or downloading anything.

- **Public API:** `REPO`, `buildInstaller`, `externalPackDeclarations`, `makePublic`, `prepareRelease`, `signer`, `signerFromKey`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `release.external-declarations`, `release.signed-envelope`, `release.staging-boundary`.
- **Dependencies:** [script.release-contracts](../script.release-contracts/README.md), [script.stage_evolver_core](../script.stage_evolver_core/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/prepare_slim_release.mjs](../../scripts/prepare_slim_release.mjs).
