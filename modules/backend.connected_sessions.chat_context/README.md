# chat_context

One chat's Context card (UI NxChatCards): its runs' token use, its measured compaction and its fading history.

- **Public API:** `chat_context`, `fading_steps`, `native_receipts`, `usage_summary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.cards.context-facts`, `chat.context.measured-compaction`.
- **Dependencies:** [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.fading_history](../backend.fading_history/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/chat_context.py](../../src/grant_agent/connected_sessions/chat_context.py).
