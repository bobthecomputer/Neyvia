# evolver_workspace

Keep installed evaluation writes in the workspace admitted by the host.

- **Public API:** `changed_paths`, `output_path`, `owned_paths`, `run_root`, `runtime_identity`, `self_check`, `source_identity`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c5.comparison.cold-state`, `c5.ledger.retention`, `c5.scope.source`.
- **Dependencies:** [backend.behavioral_experiments](../backend.behavioral_experiments/README.md), [backend.evolver_core](../backend.evolver_core/README.md), [backend.experiment_studio](../backend.experiment_studio/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/evolver_workspace.py](../../src/grant_agent/evolver_workspace.py).
