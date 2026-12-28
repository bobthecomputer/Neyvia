# connected_run_view

What a chat's run is doing, read for the chat screen (orchestration lives in the chat).

- **Public API:** `VersionedItems`, `build`, `clear_media_session`, `codex_profile`, `collect_assets`, `granted_media`, `granted_media_file`, `laya_dispatch`, `laya_steps`, `made_files`, `media_limit`, `progress_points`, `roster`, `run_view`, `task_name`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.main.laya`, `chat.run.assets`, `chat.run.attribution`, `chat.run.board`, `chat.run.coverage`, `chat.run.frame-version`, `chat.run.freshness`, `chat.run.http-output`, `chat.run.laya`, `chat.run.laya-truth`, `chat.run.lifecycle`, `chat.run.now-tip`, `chat.run.preview`, `chat.run.rendered`, `chat.run.roster`, `switch.chat-list-one-scan`.
- **Dependencies:** [backend.agents_subthread](../backend.agents_subthread/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.connected_chat_media](../backend.connected_chat_media/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_story_media](../backend.connected_story_media/README.md), [backend.connected_story_store](../backend.connected_story_store/README.md), [backend.connected_task_progress](../backend.connected_task_progress/README.md), [backend.image_budget](../backend.image_budget/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.local_pages](../backend.local_pages/README.md), [backend.neyvia_files_tools](../backend.neyvia_files_tools/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/connected_run_view.py](../../src/grant_agent/connected_run_view.py).
