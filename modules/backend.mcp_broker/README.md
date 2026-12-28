# mcp_broker

Outbound MCP broker MVP: discover → describe → call with auth + approval receipts.

- **Public API:** `BrokerReceipt`, `McpOutboundBroker`, `McpServerState`, `McpTransport`, `SseTransportStub`, `StdioJsonRpcTransport`, `StubTransport`, `UnknownMcp`, `call_from_model`, `default_demo_config`, `load_broker_config`, `mcp_tool_specs`, `register_with_progressive_surface`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `runtime.mcp.authorization`, `runtime.mcp.discovery`, `runtime.mcp.host`, `runtime.mcp.progressive`, `runtime.mcp.receipt`.
- **Dependencies:** [backend.mcp_http_transport](../backend.mcp_http_transport/README.md), [backend.mcp_own_servers](../backend.mcp_own_servers/README.md), [backend.mcp_protocol](../backend.mcp_protocol/README.md), [backend.model_tool_intelligence](../backend.model_tool_intelligence/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_version](../backend.neyvia_version/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.progressive_tools](../backend.progressive_tools/README.md), [backend.project_commands](../backend.project_commands/README.md), [backend.proofs_c_runtime](../backend.proofs_c_runtime/README.md), [backend.rea_mcp](../backend.rea_mcp/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/mcp_broker.py](../../src/grant_agent/mcp_broker.py).
