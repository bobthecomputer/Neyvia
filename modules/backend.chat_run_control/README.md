# chat_run_control

Cancellation and recovery for a single active chat, shared by desktop and web processes.

- **Public API:** `ChatRunCancelled`, `active_chat_run`, `chat_cancellation_requested`, `chat_run_status`, `compact_recorded_results`, `expect_codex_inventory`, `interrupt_runtime_gone`, `note_runtime_process`, `process_alive`, `process_replaced`, `process_started_at`, `record_chat_run_result`, `request_chat_cancellation`, `runtime_processes`, `same_process_start`, `stop_recorded_processes`, `this_worker`, `worker_place`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `connected.run.agent-gone`, `control.result-compaction`, `control.result-retention`.
- **Dependencies:** [backend.chat_stream](../backend.chat_stream/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md), [backend.turn_compartment](../backend.turn_compartment/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/chat_run_control.py](../../src/grant_agent/chat_run_control.py).
