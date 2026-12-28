# nightshift_repair

Repair tasks: Night Shift workers that fix Neyvia's own source, verified by the manuals' CL contracts.

- **Public API:** `create`, `request`, `task_args`, `task_id`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.repair-task`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_contracts](../backend.nightshift_contracts/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_repair.py](../../src/grant_agent/nightshift_repair.py).
