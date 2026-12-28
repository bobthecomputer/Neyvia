# caller_paths

A relative path in a tool call means the caller's own folder (15 Dec 2026).

- **Public API:** `calling_from`, `chat_folder`, `chat_project`, `chat_record`, `closed_to_page`, `elsewhere_refusal`, `full_access_call`, `full_paths`, `in_program`, `leaves_folder`, `on_other_server`, `own_note`, `own_places`, `page_may_read`, `results_folder`, `standing_folder`, `work_folder`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `paths.caller-folder`.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.cua_policy](../backend.cua_policy/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.nas_transfer](../backend.nas_transfer/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.neyvia_files_tools](../backend.neyvia_files_tools/README.md), [backend.neyvia_gamedev](../backend.neyvia_gamedev/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.project_files](../backend.project_files/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/caller_paths.py](../../src/grant_agent/caller_paths.py).
