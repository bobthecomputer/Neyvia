# antigravity_acp

Gemini on the person's own Google AI subscription, through Google's own Antigravity agent, with a warning first.

- **Public API:** `accept`, `accepted`, `agent_command`, `call`, `cancel_signin`, `card_overlay`, `cli_path`, `find_cli`, `folder`, `install`, `install_cli`, `install_dir`, `installed`, `launcher_path`, `model_rows`, `only_reads`, `platform_key`, `probe`, `runtime_root`, `signin_status`, `start_signin`, `status`, `subscription_env`, `ui_request`, `neyvia.antigravity.check`, `neyvia.antigravity.status`.
- **Manual:** [antigravity.cl](../../manuals/cl/antigravity.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.antigravity_acp_contracts](../backend.antigravity_acp_contracts/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connections_auth](../backend.connections_auth/README.md), [backend.external_cli_bridge](../backend.external_cli_bridge/README.md), [backend.harness_acp](../backend.harness_acp/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / antigravity.
- **Files:** [src/grant_agent/antigravity_acp.py](../../src/grant_agent/antigravity_acp.py).
