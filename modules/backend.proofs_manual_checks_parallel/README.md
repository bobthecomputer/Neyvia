# proofs_manual_checks_parallel

Contracts that the parallel and mission-plan manuals' own checks assert their goal.

- **Public API:** `check_mission_acceptance`, `check_mission_plan`, `check_parallel`, `check_parallel_later_conflict`, `checked`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `mission-plan.acceptance.verify-all-parsed`, `mission-plan.manual.checks-observe-goal`, `parallel.manual.checks-observe-goal`, `parallel.manual.resolved-then-conflict`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.durability](../backend.durability/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_recap](../backend.nightshift_recap/README.md), [backend.proof_verifier](../backend.proof_verifier/README.md), [backend.proofs_local_session_fixture](../backend.proofs_local_session_fixture/README.md), [backend.proofs_orchestra](../backend.proofs_orchestra/README.md), [backend.proofs_parallel_outcomes](../backend.proofs_parallel_outcomes/README.md), [backend.self_check](../backend.self_check/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_manual_checks_parallel.py](../../src/grant_agent/proofs_manual_checks_parallel.py).
