# managed_local_service

Hash-pinned demand-start lifecycle for local model and tool services.

- **Public API:** `ManagedLocalService`, `ManagedServiceSpec`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `runtime.service.identity`, `runtime.service.installation`, `runtime.service.lifecycle`, `runtime.service.spec`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_c_runtime](../backend.proofs_c_runtime/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/managed_local_service.py](../../src/grant_agent/managed_local_service.py).
