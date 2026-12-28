# turn_loop

Plan, act, check, repair: the coach's loop on every route (ideas 28, 31, 37 and 44).

- **Public API:** `Checker`, `TurnLoop`, `builder_of`, `card_command`, `caught_line`, `checker_provider`, `codex_rounds`, `codex_weekly`, `enabled`, `leaked_call`, `parse_verdict`, `safe_finish`, `shown_command`, `start`, `without_notes`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [turn-loop.cl](../../manuals/cl/turn-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `lessons.unseen-done`, `native.saved-turn-keeps-proof`, `turn-loop.after-turn-error-keeps-reply`, `turn-loop.version-error-never-fails-turn`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_changes](../backend.chat_changes/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.git_look](../backend.git_look/README.md), [backend.meditation](../backend.meditation/README.md), [backend.prove.turn](../backend.prove.turn/README.md), [backend.situation_lessons](../backend.situation_lessons/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.turn_completion](../backend.turn_completion/README.md), [backend.turn_messages](../backend.turn_messages/README.md), [backend.version_loop](../backend.version_loop/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/turn_loop.py](../../src/grant_agent/turn_loop.py).
