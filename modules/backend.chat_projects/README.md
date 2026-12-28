# chat_projects

Move the current project-less conversation into a new project without losing its identity.

- **Public API:** `copy_files`, `current_chat`, `make_project`, `promote`, `target_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sessions.projectless.make-project`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.platform_config](../backend.platform_config/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_projects.py](../../src/grant_agent/chat_projects.py).
