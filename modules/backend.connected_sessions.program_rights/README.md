# program_rights

A program that has the person's sign-in, such as an agent's own script, gives no chat more rights than it has.

- **Public API:** `ask`, `asked_by_program`, `check`, `continuing`, `may_say`, `merged`, `own_mode`, `own_rank`, `rank`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.danger_access](../backend.danger_access/README.md), [backend.neyvia_runtime](../backend.neyvia_runtime/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/program_rights.py](../../src/grant_agent/connected_sessions/program_rights.py).
