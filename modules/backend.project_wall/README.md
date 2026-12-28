# project_wall

Compact observed project map stored in the existing private memory scope.

- **Public API:** `project_map_self_check`, `refresh_map`, `skeleton`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.project-ladder`, `memory.project-map-bounded`.
- **Dependencies:** [backend.cue_memory](../backend.cue_memory/README.md), [backend.proofs_e_host](../backend.proofs_e_host/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/project_wall.py](../../src/grant_agent/project_wall.py).
