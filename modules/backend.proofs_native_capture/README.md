# proofs_native_capture

Executable contract for capture ending at its runtime's exit, not pipe EOF.

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `connected.native.capture-exit`, `sessions.run.watchdog`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_native_capture.py](../../src/grant_agent/proofs_native_capture.py).
