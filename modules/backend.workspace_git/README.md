# workspace_git

This chat's git changes for agents: workspace.git.status (read) and workspace.git.commit (writes a commit).

- **Public API:** `commit`, `handlers`, `in_scope`, `read_status`, `scope`, `status`, `status_of_project`, `tool_specs`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `workspace.git.commit-reread`.
- **Dependencies:** [backend.connected_sessions.workspace](../backend.connected_sessions.workspace/README.md), [backend.file_links](../backend.file_links/README.md), [backend.read_only_workspace](../backend.read_only_workspace/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/workspace_git.py](../../src/grant_agent/workspace_git.py).
