# proofs_cl_completion

Outcome contracts for CL completion and stale native references.

- **Public API:** `check_completion`, `check_procedure_goal`, `check_stale_reference`, `check_turn_records`, `require`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.completion-after-effect`, `cl.stale-reference-preserves`, `cl.turn-records-per-chat`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.host](../backend.cl.host/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_intent_plan](../backend.neyvia_intent_plan/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_cl_completion.py](../../src/grant_agent/proofs_cl_completion.py).
