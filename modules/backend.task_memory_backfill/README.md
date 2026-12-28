# task_memory_backfill

Read-only historical miners and a resumable, private task-memory handoff.

- **Public API:** `Backfill`, `claude_folder`, `connected_episode`, `content`, `conversation_requests`, `diff_files`, `digest`, `edited_from_tool`, `episode`, `file_row`, `git`, `git_episodes`, `in_repo`, `iso`, `json_lines`, `main`, `markdown_episode`, `merge_files`, `read_json`, `relative_path`, `repository`, `request_text`, `result_episode`, `sanitize`, `scrub`, `session_episode`, `symbols`, `timestamp`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.git_look](../backend.git_look/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_loop](../backend.task_loop/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/task_memory_backfill.py](../../src/grant_agent/task_memory_backfill.py).
