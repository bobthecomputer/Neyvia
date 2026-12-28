# project_programs

The programs a project brings along for an agent: its hooks, tool servers, plugins and helper commands.

- **Public API:** `Found`, `OwnRights`, `ProgramsWaiting`, `answer`, `claude`, `claude_allowed`, `claude_holds`, `claude_limits`, `claude_says`, `codex`, `codex_allowed`, `codex_arguments`, `codex_says`, `guidance`, `limits`, `look`, `loosens`, `opencode`, `opencode_command_allowed`, `opencode_holds`, `opencode_knows_command`, `refusal`, `worker_hooks`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.connected_sessions.claude_transcript](../backend.connected_sessions.claude_transcript/README.md), [backend.connected_sessions.claude_trust](../backend.connected_sessions.claude_trust/README.md), [backend.external_cli_bridge](../backend.external_cli_bridge/README.md), [backend.harness_mods](../backend.harness_mods/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.project_commands](../backend.project_commands/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/project_programs.py](../../src/grant_agent/project_programs.py).
