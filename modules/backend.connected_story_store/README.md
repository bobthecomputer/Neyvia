# connected_story_store

Bounded Story transport. The poll never serializes the transcript's tool details.

- **Public API:** `backfill_navigation`, `helper_changed`, `navigation_failed`, `navigation_page`, `navigation_preview`, `publish`, `read`, `read_failure_fields`, `short`, `task_history`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.sidebar.history-fill-yields`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_run_view](../backend.connected_run_view/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_story](../backend.connected_story/README.md), [backend.connected_story_account](../backend.connected_story_account/README.md), [backend.connected_story_summary](../backend.connected_story_summary/README.md), [backend.connected_task_facts](../backend.connected_task_facts/README.md), [backend.neyvia_sidebar_projection](../backend.neyvia_sidebar_projection/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_story_store.py](../../src/grant_agent/connected_story_store.py).
