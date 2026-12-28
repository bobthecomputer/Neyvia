# proofs_manual_checks_runtime

Contracts that the runtime manuals' own checks observe the goal of their procedure step.

- **Public API:** `check_edge_contracts`, `check_native_applications`, `check_native_runtime`, `check_outputs`, `check_proofs_b_desktop`, `check_python_kernel`, `check_runtime_provider`, `check_status_not_ok`, `check_tools_depth`, `checked`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manual-checks.edge-contracts.status-reads-campaign`, `manual-checks.native-applications.revisions-and-save`, `manual-checks.native-runtime.self-check-receipt`, `manual-checks.native-runtime.status-not-ok-when-nothing-ran`, `manual-checks.outputs.published-and-opened`, `manual-checks.proofs-b-desktop.receipt-and-evidence`, `manual-checks.runtime-provider.child-and-replay`, `manual-checks.tools-depth.cached-and-owned-body`, `manual-checks.tools-depth.python-kernel-session`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.manuals](../backend.cl.manuals/README.md), [backend.cl.renderer_effects](../backend.cl.renderer_effects/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.durability](../backend.durability/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.proof_readiness](../backend.proof_readiness/README.md), [backend.proofs_b_desktop](../backend.proofs_b_desktop/README.md), [backend.python_kernel](../backend.python_kernel/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.self_check](../backend.self_check/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_manual_checks_runtime.py](../../src/grant_agent/proofs_manual_checks_runtime.py).
