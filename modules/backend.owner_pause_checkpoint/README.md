# owner_pause_checkpoint

Private bounded owner-Pause checkpoint transport, never successor authority.

- **Public API:** `checkpoint_update_chats`, `current_runtime_request`, `prepare_locked`, `record_provider_result`, `result_record`, `update_checkpoint_command`, `update_resume_results`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_call_binding](../backend.agent_call_binding/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.chat_work_recovery](../backend.chat_work_recovery/README.md), [backend.codex_invocation_store](../backend.codex_invocation_store/README.md), [backend.connected_sessions.api](../backend.connected_sessions.api/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/owner_pause_checkpoint.py](../../src/grant_agent/owner_pause_checkpoint.py).
