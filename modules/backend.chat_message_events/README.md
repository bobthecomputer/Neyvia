# chat_message_events

Coalesce public assistant deltas into durable messages, preserving event order.

- **Public API:** `AnswerParts`, `answer_parts`, `is_continuation`, `message_events`, `reply_finished`, `stopped_reply`, `with_mid_reports`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_message_events.py](../../src/grant_agent/chat_message_events.py).
