# rea_hashlink_pe

Workspace-only HashLink builds for PE resources; never loads or starts the target.

- **Public API:** `build_embedded_patch`, `build_from`, `embedded_hashlink`, `resource_leaves`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.hashlink.patch-build`.
- **Dependencies:** [backend.rea_formats](../backend.rea_formats/README.md), [backend.rea_hashlink_build](../backend.rea_hashlink_build/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/rea_hashlink_pe.py](../../src/grant_agent/rea_hashlink_pe.py).
