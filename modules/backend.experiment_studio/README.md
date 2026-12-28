# experiment_studio

Isolated, hash-manifested local experiments without source-tree overwrite.

- **Public API:** `ExperimentStudio`, `finish_inline_tasks`, `inline_manual_experiment`, `inline_self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c5.comparison.cold-state`, `c5.inline.applied`.
- **Dependencies:** [backend.behavioral_experiments](../backend.behavioral_experiments/README.md), [backend.cl.manuals](../backend.cl.manuals/README.md), [backend.durability](../backend.durability/README.md), [backend.evolver_workspace](../backend.evolver_workspace/README.md), [backend.file_links](../backend.file_links/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.manual_contracts](../backend.manual_contracts/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/experiment_studio.py](../../src/grant_agent/experiment_studio.py).
