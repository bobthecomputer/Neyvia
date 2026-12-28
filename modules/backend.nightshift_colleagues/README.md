# nightshift_colleagues

Colleagues: Builder, Reviewer, Designer and Tester, called by name, each with its own model, preferences and memory

- **Public API:** `brief`, `call`, `called`, `chat_note`, `decisions`, `default`, `enabled`, `forget`, `get`, `initialize`, `learn`, `own_lines`, `project_key`, `request`, `reset`, `result`, `team`, `update`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.org.chat-cards`, `nightshift.org.colleagues`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_recap](../backend.nightshift_recap/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_colleagues.py](../../src/grant_agent/nightshift_colleagues.py).
