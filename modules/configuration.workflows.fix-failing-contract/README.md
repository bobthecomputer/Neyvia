# fix-failing-contract

Look at the weaknesses normal use has shown, store a Night Shift repair task bound to the named CL contracts of a proof area (a worker must make them pass; Night Shift verifies by running them), and read the board back.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [config/workflows/fix-failing-contract.json](../../config/workflows/fix-failing-contract.json).
