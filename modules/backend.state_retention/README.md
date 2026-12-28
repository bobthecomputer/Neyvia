# state_retention

How long Neyvia keeps its own working records, and what happens to them after that.

- **Public API:** `old_versions`, `pack`, `run`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `files.cleanup.safe-sweep`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.connected_recall](../backend.connected_recall/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.continuity_capsule](../backend.continuity_capsule/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/state_retention.py](../../src/grant_agent/state_retention.py).
