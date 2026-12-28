# main_chat

The main chat: one native Neyvia chat that never ends and knows what every other chat did (UniiChat-style).

- **Public API:** `command`, `feed`, `feed_section`, `first_sentence`, `fold_runs`, `follow`, `is_main`, `laya_failures`, `laya_line`, `left_out`, `lesson_prompt`, `main_id`, `mod_part`, `nap`, `notes_of`, `overview`, `parse_line`, `program_packet`, `record_run`, `repeats`, `run_line`, `set_main`, `shown_to`, `state`, `sweep_outside`, `told`, `turn_section`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.main.feed`, `chat.main.laya`, `chat.main.lesson`, `chat.main.mod`, `chat.main.nap`, `chat.main.packet`, `chat.main.start`, `nightshift.org.colleague-context-scope`.
- **Dependencies:** [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_run_view](../backend.connected_run_view/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.durability](../backend.durability/README.md), [backend.fading_memory](../backend.fading_memory/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.summary_meaning](../backend.summary_meaning/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/main_chat.py](../../src/grant_agent/main_chat.py).
