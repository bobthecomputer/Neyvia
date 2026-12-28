# check_live_ui

Apply update's real boot check, before and after switching.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `apply.page-check-boot-reads`, `update.apply.blank-guard`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/check_live_ui.mjs](../../scripts/check_live_ui.mjs).
