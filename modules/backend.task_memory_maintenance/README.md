# task_memory_maintenance

Rate-limited, hidden local workers; completion checkpoints survive CLI exits.

- **Public API:** `run`, `schedule`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.code_map](../backend.code_map/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.memory_intelligence](../backend.memory_intelligence/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.task_memory_backfill](../backend.task_memory_backfill/README.md), [backend.task_memory_distill](../backend.task_memory_distill/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/task_memory_maintenance.py](../../src/grant_agent/task_memory_maintenance.py).
