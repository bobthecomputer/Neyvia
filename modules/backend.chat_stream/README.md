# chat_stream

Bounded, authenticated chat event polling shared by web and desktop bridges.

- **Public API:** `StreamCoalescer`, `append_chat_stream`, `begin_chat_stream`, `chat_steer_paths`, `last_stream_event`, `read_chat_stream`, `safe_tool_display`, `stream_command_facts`, `stream_commands`, `stream_compactions`, `stream_turn_record`, `wait_chat_stream`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.command.receipt-facts`, `chat.context.measured-compaction`, `control.stream-frame`, `control.stream-order`, `control.stream-tail`, `native.more`, `proofs-e.chat.desktop-stream`, `proofs-e.chat.safe-display`.
- **Dependencies:** [backend.chat_message_events](../backend.chat_message_events/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md), [backend.proofs_e_chat](../backend.proofs_e_chat/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_stream.py](../../src/grant_agent/chat_stream.py).
