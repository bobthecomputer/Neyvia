# runtime_supervisor

Block only real Hermes CLI launches during hermetic pytest runs.

- **Public API:** `DelegatedRuntimeSupervisor`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a-cli.scheduler.rehome`, `a-cli.scheduler.roles`, `d.runtime.platform.coerce`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.cluster](../backend.cluster/README.md), [backend.durability](../backend.durability/README.md), [backend.execution_truth](../backend.execution_truth/README.md), [backend.models](../backend.models/README.md), [backend.platform_config](../backend.platform_config/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_a_cli](../backend.proofs_a_cli/README.md), [backend.proofs_a_cli_scheduler](../backend.proofs_a_cli_scheduler/README.md), [backend.runtimes.__init__](../backend.runtimes.__init__/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtime_supervisor.py](../../src/grant_agent/runtime_supervisor.py).
