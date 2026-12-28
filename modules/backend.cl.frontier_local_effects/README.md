# frontier_local_effects

Fresh UI-bus postconditions for local chat and sidebar actions.

- **Public API:** `checks_for`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sidebar.sort.preview-confirm-undo`.
- **Dependencies:** [backend.cl.effects](../backend.cl.effects/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.connected_sessions.sidebar_cleanup](../backend.connected_sessions.sidebar_cleanup/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/cl/frontier_local_effects.py](../../src/grant_agent/cl/frontier_local_effects.py).
