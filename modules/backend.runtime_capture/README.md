# runtime_capture

Process-owned capture: an exited runtime, not descendants' pipe EOF, ends a call.

- **Public API:** `capture_input`, `communicate_runtime_events`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `connected.native.capture-exit`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/runtime_capture.py](../../src/grant_agent/runtime_capture.py).
