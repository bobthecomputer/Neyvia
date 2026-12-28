# tool_update_question

Settings > Updates > "Ask me first": look for newer agent programs, ask one question, install only after a yes.

- **Public API:** `asking_round`, `looking`, `must_wait`, `new_yes`, `withdraw`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.runtime_updates](../backend.runtime_updates/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_update_question.py](../../src/grant_agent/tool_update_question.py).
