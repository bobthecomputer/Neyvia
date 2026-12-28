# proofs_autonomous_policy

CL contracts for availability policy; real provider journeys are separate receipts.

- **Public API:** `launch_case`, `next_move_case`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `autonomy.mode.availability`, `autonomy.mode.launch`, `autonomy.mode.legacy`, `autonomy.next.move`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.autonomous_policy](../backend.autonomous_policy/README.md), [backend.connected_sessions.tool_scope](../backend.connected_sessions.tool_scope/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.neyvia_helpers](../backend.neyvia_helpers/README.md), [backend.nightshift_resume](../backend.nightshift_resume/README.md), [backend.proofs_nightshift_loop](../backend.proofs_nightshift_loop/README.md), [backend.what_next](../backend.what_next/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_autonomous_policy.py](../../src/grant_agent/proofs_autonomous_policy.py).
