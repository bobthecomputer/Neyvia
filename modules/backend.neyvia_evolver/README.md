# neyvia_evolver

Workspace-scoped observation boundary for the frozen Evolver engine.

- **Public API:** `active_jobs`, `call`, `cancel`, `handle_command`, `job`, `start`, `state`, `unavailable`, `neyvia.evolver.apply`, `neyvia.evolver.artifact`, `neyvia.evolver.cancel`, `neyvia.evolver.cycle`, `neyvia.evolver.cycle_status`, `neyvia.evolver.genome`, `neyvia.evolver.job`, `neyvia.evolver.lineage`, `neyvia.evolver.receipt`, `neyvia.evolver.run`, `neyvia.evolver.state`.
- **Manual:** [hill-climb.cl](../../manuals/cl/hill-climb.cl), [local-evolver.cl](../../manuals/cl/local-evolver.cl), [manage.cl](../../manuals/cl/manage.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manage.stop.computer-use-and-hill-climbing`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.evolver_core](../backend.evolver_core/README.md), [backend.evolver_laya](../backend.evolver_laya/README.md), [backend.evolver_workspace](../backend.evolver_workspace/README.md), [backend.failure_words](../backend.failure_words/README.md), [backend.learning_results](../backend.learning_results/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / hill-climb.
- **Files:** [src/grant_agent/neyvia_evolver.py](../../src/grant_agent/neyvia_evolver.py).
