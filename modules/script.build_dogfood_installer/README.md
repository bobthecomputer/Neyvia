# build_dogfood_installer

Build the Windows installer (Neyvia_<version>_x64-setup.exe) from this checkout, for testing on this PC.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [script.stage_evolver_core](../script.stage_evolver_core/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/build_dogfood_installer.mjs](../../scripts/build_dogfood_installer.mjs).
