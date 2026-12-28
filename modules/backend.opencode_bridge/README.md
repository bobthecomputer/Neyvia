# opencode_bridge

One `opencode run`: stream its JSON events as Neyvia events and return what happened.

- **Public API:** `emit_event`, `main`, `run_opencode`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.native-cli-bridges`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.harness_mcp](../backend.harness_mcp/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.opencode_coach](../backend.opencode_coach/README.md), [backend.project_programs](../backend.project_programs/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/opencode_bridge.py](../../src/grant_agent/opencode_bridge.py).
