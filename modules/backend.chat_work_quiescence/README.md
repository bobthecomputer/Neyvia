# chat_work_quiescence

Private closed-world continuation checks for synchronous, journalled CL work.

- **Public API:** `inspect`, `inspect_locked`, `inspect_run`, `protected_snapshot`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.turn-records-per-chat`, `recovery.one-canonical-claim`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.action_receipts](../backend.action_receipts/README.md), [backend.agent_call_binding](../backend.agent_call_binding/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.cl.continuation_state](../backend.cl.continuation_state/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.codex_invocation_store](../backend.codex_invocation_store/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.host_request_reconciliation](../backend.host_request_reconciliation/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_work_quiescence.py](../../src/grant_agent/chat_work_quiescence.py).
