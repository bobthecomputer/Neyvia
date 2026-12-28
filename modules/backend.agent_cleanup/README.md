# agent_cleanup

agent_cleanup.py - Neyvia clears away what it made itself (3 Dec 2026; only its own things since 24 Dec).

- **Public API:** `Context`, `disabled_by_env`, `home_dir`, `judge_worktree`, `last_report`, `made_worktrees`, `main`, `measure`, `merged`, `nothing_saved`, `open_file_holders`, `plan`, `read_settings`, `recycle`, `remove_tree`, `save_settings`, `saved_settings`, `schedule`, `self_check`, `set_aside`, `snapshot`, `summary`, `sweep`, `tick`, `tool_result`, `validate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `files.cleanup.safe-sweep`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.sidebar_cleanup](../backend.connected_sessions.sidebar_cleanup/README.md), [backend.durability](../backend.durability/README.md), [backend.mac_open_files](../backend.mac_open_files/README.md), [backend.neyvia_notes_tools](../backend.neyvia_notes_tools/README.md), [backend.neyvia_sidebar_cleanup](../backend.neyvia_sidebar_cleanup/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.state_retention](../backend.state_retention/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.text_encoding](../backend.text_encoding/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/agent_cleanup.py](../../src/grant_agent/agent_cleanup.py).
