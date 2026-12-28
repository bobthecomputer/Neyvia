# keep_replies_contracts

Contracts: a reply the model already gave is never lost (plans/41/keep-replies.md).

- **Public API:** `checks`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `turn-loop.cl-sendback-bounded`, `turn-loop.cl-verification-budget-keeps-answer`, `turn-loop.failed-turn-keeps-streamed-text`, `turn-loop.keep-earlier-round-answer`, `turn-loop.live-reply-slot-keeps-earlier-round`, `turn-loop.restart-rebuilds-reply-from-stream`, `turn-loop.save-keeps-text-and-mid-reports`, `turn-loop.saved-mid-reports-shown-once`, `turn-loop.saved-stopped-turn-shows-answer-and-line`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_message_events](../backend.chat_message_events/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.connected_sessions.foreign_live](../backend.connected_sessions.foreign_live/README.md), [backend.connected_sessions.neyvia](../backend.connected_sessions.neyvia/README.md), [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.web_backend_chat](../backend.web_backend_chat/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/keep_replies_contracts.py](../../src/grant_agent/keep_replies_contracts.py).
