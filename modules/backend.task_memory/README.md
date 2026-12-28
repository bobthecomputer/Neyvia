# task_memory

Private, repo-wide task episodes. Worktrees share the git common-dir identity.

- **Public API:** `RunCapture`, `briefing`, `database_path`, `file_change`, `follow_moved_data`, `get_episode`, `kept_here`, `make_missing_tables`, `query_terms`, `record_episode`, `renew_search_words`, `repo_identity`, `repository_at`, `scope_identity`, `scoped_storage_root`, `search`, `search_budget`, `storage_directory`, `strip_keys`, `strip_secrets`, `upsert_episode_files`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.git_look](../backend.git_look/README.md), [backend.memory_scope](../backend.memory_scope/README.md), [backend.search_words](../backend.search_words/README.md), [backend.service_handover](../backend.service_handover/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_briefing](../backend.task_briefing/README.md), [backend.task_loop](../backend.task_loop/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/task_memory.py](../../src/grant_agent/task_memory.py).
