# neyvia_items

Neyvia chat turns and chat-stream events as connected-session items.

- **Public API:** `LiveTurn`, `activity_segments`, `compaction_rows`, `hidden_activity`, `merge_calls`, `more_activity_text`, `native_context`, `normalize_tool_call`, `ordinal_of`, `receipt_of`, `route_of`, `saved_activity`, `segments_from`, `seq_for`, `tool_category`, `tool_item`, `tool_title`, `turn_items`, `with_command`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.same-thread-retry`, `chat.command.receipt-facts`, `chat.context.measured-compaction`, `chat.context.window-unknown`, `chat.fix.raw-json-blob`, `chat.plan.gateway-call`, `native.live`, `native.more`, `native.saved-turn-keeps-proof`, `sessions.neyvia.items`, `sessions.neyvia.tools`, `sessions.run.recovery`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_message_events](../backend.chat_message_events/README.md), [backend.connected_sessions.context_parts](../backend.connected_sessions.context_parts/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.connected_sessions.plan](../backend.connected_sessions.plan/README.md), [backend.failure_words](../backend.failure_words/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/neyvia_items.py](../../src/grant_agent/connected_sessions/neyvia_items.py).
