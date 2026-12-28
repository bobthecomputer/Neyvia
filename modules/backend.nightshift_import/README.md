# nightshift_import

Bring in a list of tasks: Neyvia's own form (``- [ ] K1 · Codex · needs: none · What to do``), or one task on each line.

- **Public API:** `import_board`, `parse_board`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_board](../backend.nightshift_board/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/nightshift_import.py](../../src/grant_agent/nightshift_import.py).
