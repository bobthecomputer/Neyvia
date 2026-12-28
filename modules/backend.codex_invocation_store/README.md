# codex_invocation_store

Private Native execution provenance for Codex inventory frames.

- **Public API:** `InventoryCapacityReached`, `Invocation`, `Recorder`, `begin_internal_host`, `finish_internal_host`, `read_expected`, `read_internal_receipts`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_host_history](../backend.agent_host_history/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.codex_operation_inventory](../backend.codex_operation_inventory/README.md), [backend.durability](../backend.durability/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/codex_invocation_store.py](../../src/grant_agent/codex_invocation_store.py).
