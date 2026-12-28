# sidebar_cleanup

Observe real workspace/job safety before reversible sidebar cleanup.

- **Public API:** `SidebarSafetyObserver`, `archive_blocker`, `folder_project`, `gone_folder_project`, `known_project`, `normalize_policy`, `stale`, `under`, `updated_epoch`, `worktree_project`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.chat-history-sidebar-journey`, `sidebar.folders.shared-process-scan`.
- **Dependencies:** [backend.project_privacy](../backend.project_privacy/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/sidebar_cleanup.py](../../src/grant_agent/connected_sessions/sidebar_cleanup.py).
