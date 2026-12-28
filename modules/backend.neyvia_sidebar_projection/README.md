# neyvia_sidebar_projection

Transcript-backed sidebar observations; never infer work from titles or folders.

- **Public API:** `observe`, `pinned_first`, `project`, `read_transcript`, `row_items`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.sidebar.classify-once`, `chat.sidebar.history-fill-yields`, `sidebar.state.observed`.
- **Dependencies:** [backend.chat_checks](../backend.chat_checks/README.md), [backend.claude_code_activity](../backend.claude_code_activity/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_story_store](../backend.connected_story_store/README.md), [backend.sidebar_cache](../backend.sidebar_cache/README.md), [backend.summary_signals](../backend.summary_signals/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/neyvia_sidebar_projection.py](../../src/grant_agent/neyvia_sidebar_projection.py).
