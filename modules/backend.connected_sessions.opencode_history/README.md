# opencode_history

Project OpenCode's saved native parts without losing tools or edit receipts.

- **Public API:** `activity_times`, `latest_model`, `providers_used`, `read_items`, `saved_context`, `tool_output`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.chat-history-sidebar-journey`, `sessions.read.no-pileup`.
- **Dependencies:** [backend.chat_changes](../backend.chat_changes/README.md), [backend.connected_sessions.context_parts](../backend.connected_sessions.context_parts/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.transparency](../backend.connected_sessions.transparency/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.failure_words](../backend.failure_words/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/opencode_history.py](../../src/grant_agent/connected_sessions/opencode_history.py).
