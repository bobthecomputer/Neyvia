# mcp_own_servers

The person's own list of tool servers (MCP): one file in Neyvia's own folder, used in every chat.

- **Public API:** `approve_and_save`, `broker_of`, `call`, `file_of`, `home_for`, `missing_keys`, `owner_request`, `propose`, `read`, `refusal`, `started`, `watch`, `neyvia.connections.tool_server`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.caller_paths](../backend.caller_paths/README.md), [backend.durability](../backend.durability/README.md), [backend.mcp_broker](../backend.mcp_broker/README.md), [backend.native_access](../backend.native_access/README.md), [backend.progressive_tools](../backend.progressive_tools/README.md), [backend.project_commands](../backend.project_commands/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/mcp_own_servers.py](../../src/grant_agent/mcp_own_servers.py).
