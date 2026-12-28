# folder_policy

One destination policy for the composer, CLI tools and every chat adapter.

- **Public API:** `change_folder`, `choose`, `choose_folder`, `must_be_there`, `needs_yes`, `observe`, `preferences`, `preview`, `resolve`, `validate`.
- **Manual:** [chat-folders.cl](../../manuals/cl/chat-folders.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.claude_trust](../backend.connected_sessions.claude_trust/README.md), [backend.connected_sessions.folders](../backend.connected_sessions.folders/README.md), [backend.connected_sessions.program_rights](../backend.connected_sessions.program_rights/README.md), [backend.connected_sessions.projectless](../backend.connected_sessions.projectless/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.folder_moves](../backend.folder_moves/README.md), [backend.neyvia_awareness](../backend.neyvia_awareness/README.md), [backend.platform_config](../backend.platform_config/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / chat-folders.
- **Files:** [src/grant_agent/connected_sessions/folder_policy.py](../../src/grant_agent/connected_sessions/folder_policy.py).
