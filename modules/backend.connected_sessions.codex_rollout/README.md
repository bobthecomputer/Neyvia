# codex_rollout

Read completed Codex items without attaching to the process writing the chat.

- **Public API:** `RolloutReader`, `RolloutUnavailable`, `ViewedPictures`, `open_rollout`, `output_pictures`, `record_payload`, `thread_item`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_chat_media](../backend.connected_chat_media/README.md), [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.connected_sessions.codex_rollout_record](../backend.connected_sessions.codex_rollout_record/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/codex_rollout.py](../../src/grant_agent/connected_sessions/codex_rollout.py).
