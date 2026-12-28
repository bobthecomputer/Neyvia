# connected_codex_chats

Read and continue existing Codex chats through the supported app-server API.

- **Public API:** `CodexAppServerError`, `CodexApprovalRequired`, `CodexInputRequired`, `CodexRunCancelled`, `CodexThreadBusy`, `connected_codex_capabilities`, `list_codex_chats`, `read_codex_chat`, `send_codex_chat_message`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.project_programs](../backend.project_programs/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_codex_chats.py](../../src/grant_agent/connected_codex_chats.py).
