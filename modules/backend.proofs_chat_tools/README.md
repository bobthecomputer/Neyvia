# proofs_chat_tools

Contract conn.chat.tools-reachable: every way Neyvia starts an agent chat can call the tools its instructions name.

- **Public API:** `Failure`, `Stdio`, `check`, `check_claude_launch`, `check_codex`, `check_connected_claude`, `check_connected_codex`, `check_neyvia_agent`, `claude_reach`, `codex_cli_config`, `codex_env`, `codex_reach`, `falsified`, `flag_values`, `launches_claude`, `launches_connected_codex`, `named`, `plugin_servers`, `report`, `require`, `sanitize`, `start_server`, `toml_value`, `verdict`, `neyvia.plan`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.chat.tools-reachable`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.claude_code_mods](../backend.claude_code_mods/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.claude](../backend.connected_sessions.claude/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.lesson_evolver](../backend.lesson_evolver/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_missions](../backend.neyvia_missions/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.proofs_a_providers](../backend.proofs_a_providers/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_chat_tools.py](../../src/grant_agent/proofs_chat_tools.py).
