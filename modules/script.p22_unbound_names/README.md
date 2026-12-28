# p22_unbound_names

Names a web module uses but never binds, where another web module exports that name.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track2.web-no-unbound-helper`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/p22_unbound_names.cjs](../../scripts/p22_unbound_names.cjs).
