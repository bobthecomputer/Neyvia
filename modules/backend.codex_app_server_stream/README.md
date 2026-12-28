# codex_app_server_stream

One bounded Codex app-server turn with observable answer deltas.

- **Public API:** `command_tool_display`, `mcp_startup_seconds`, `run_codex_streamed`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.same-thread-retry`, `capacity.stop-and-deadline`, `chat.command.receipt-facts`, `control.native-question-codex`.
- **Dependencies:** [backend.agent_host_requests](../backend.agent_host_requests/README.md), [backend.better_options](../backend.better_options/README.md), [backend.chat_changes](../backend.chat_changes/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.codex_capacity_retry](../backend.codex_capacity_retry/README.md), [backend.codex_invocation_store](../backend.codex_invocation_store/README.md), [backend.codex_operation_inventory](../backend.codex_operation_inventory/README.md), [backend.connected_sessions.codex](../backend.connected_sessions.codex/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.connected_sessions.titles](../backend.connected_sessions.titles/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.model_usage](../backend.model_usage/README.md), [backend.owner_pause_checkpoint](../backend.owner_pause_checkpoint/README.md), [backend.project_programs](../backend.project_programs/README.md), [backend.turn_messages](../backend.turn_messages/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.ui_visibility](../backend.ui_visibility/README.md), [backend.warm_sessions](../backend.warm_sessions/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/codex_app_server_stream.py](../../src/grant_agent/codex_app_server_stream.py).
