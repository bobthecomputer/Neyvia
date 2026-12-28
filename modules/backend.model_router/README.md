# model_router

Which model does which step of a chat turn, in one small table Paul can read and change.

- **Public API:** `Router`, `decide`, `disabled_by_env`, `label`, `merged`, `read_settings`, `side_env`, `table`, `validate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.opencode_coach](../backend.opencode_coach/README.md), [backend.project_programs](../backend.project_programs/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/model_router.py](../../src/grant_agent/model_router.py).
