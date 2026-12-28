# external_cli_bridge

Overlay documented API-key / proxy env from a harness profile (no secrets on disk).

- **Public API:** `build_cli_args`, `emit_event`, `failure_line`, `main`, `not_ready`, `read_only_note`, `run_external_cli`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.native-cli-bridges`, `conn.harness.catalog-sources`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.antigravity_acp](../backend.antigravity_acp/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connections_catalog](../backend.connections_catalog/README.md), [backend.failure_words](../backend.failure_words/README.md), [backend.harness_acp](../backend.harness_acp/README.md), [backend.harness_mcp](../backend.harness_mcp/README.md), [backend.harness_registry](../backend.harness_registry/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.project_programs](../backend.project_programs/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/external_cli_bridge.py](../../src/grant_agent/external_cli_bridge.py).
