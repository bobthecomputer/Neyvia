# worker_wall

Walled workers: a child that tests, proves or builds gets its own state folder, ports and a stripped environment.

- **Public API:** `free_ports`, `leaks`, `live_roots`, `mark_walled`, `own_service`, `points_at_live`, `refuse_live`, `start_service`, `stop_service`, `strip_live`, `walled_env`, `walled_id`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.script.own-service`, `verify.worker.wall`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/worker_wall.py](../../src/grant_agent/worker_wall.py).
