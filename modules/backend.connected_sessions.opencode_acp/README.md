# opencode_acp

OpenCode's supported ACP transport, with owner-only permission decisions.

- **Public API:** `AcpTurn`, `chat_environment`, `chat_folder`, `command`, `environment`, `free_tier`, `free_tier_message`, `is_free_tier_refusal`, `plain_failure`, `too_old_message`, `usable_default`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.opencode.free-tier-model`, `sessions.opencode.inventory`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.opencode](../backend.connected_sessions.opencode/README.md), [backend.connected_sessions.opencode_history](../backend.connected_sessions.opencode_history/README.md), [backend.connected_sessions.plan_limits](../backend.connected_sessions.plan_limits/README.md), [backend.connected_sessions.transparency](../backend.connected_sessions.transparency/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.failure_words](../backend.failure_words/README.md), [backend.meditation](../backend.meditation/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.opencode_go_key](../backend.opencode_go_key/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/opencode_acp.py](../../src/grant_agent/connected_sessions/opencode_acp.py).
