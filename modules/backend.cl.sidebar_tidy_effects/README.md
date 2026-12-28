# sidebar_tidy_effects

CL effect family for the sidebar's Tidy (archive stale chats into Fallen leaves) and its undo.

- **Public API:** `checks_for`, `readonly`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sidebar.tidy.archive-undo`.
- **Dependencies:** [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/cl/sidebar_tidy_effects.py](../../src/grant_agent/cl/sidebar_tidy_effects.py).
