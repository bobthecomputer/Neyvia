# agent_host_history

Private complete bound-host history, separate from the active safety ledger.

- **Public API:** `begin`, `finish`, `inventory`, `prepare_origin`, `validate_receipt`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `recovery.complete-host-history`.
- **Dependencies:** [backend.agent_call_binding](../backend.agent_call_binding/README.md), [backend.agent_host_requests](../backend.agent_host_requests/README.md), [backend.codex_operation_inventory](../backend.codex_operation_inventory/README.md), [backend.durability](../backend.durability/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agent_host_history.py](../../src/grant_agent/agent_host_history.py).
