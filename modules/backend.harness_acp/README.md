# harness_acp

Catalog CLI turns over ACP with a single host-bound, read-only MCP server.

- **Public API:** `model_config_option`, `run`, `select_options`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.harness.catalog-sources`.
- **Dependencies:** [backend.antigravity_acp](../backend.antigravity_acp/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.opencode_acp](../backend.connected_sessions.opencode_acp/README.md), [backend.external_cli_bridge](../backend.external_cli_bridge/README.md), [backend.harness_mcp](../backend.harness_mcp/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_acp.py](../../src/grant_agent/harness_acp.py).
