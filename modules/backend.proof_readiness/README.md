# proof_readiness

The self-check's receipt: starting it, reading it, its plain verdict and its fix button.

- **Public API:** `after_local_only`, `area_receipt`, `fix`, `held_back`, `plain`, `run_here`, `run_now`, `start_background`, `status`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manual-checks.native-runtime.status-not-ok-when-nothing-ran`, `manual-checks.proofs-b-desktop.receipt-and-evidence`, `mission-plan.manual.checks-observe-goal`, `proofs.area-receipt`, `proofs.background-readiness`, `selfcheck.every-group-answers`, `selfcheck.fix-button`, `selfcheck.fix-longer`, `selfcheck.unfinished-is-partial`, `verify.self-check.plain`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.self_check](../backend.self_check/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.ui_visibility](../backend.ui_visibility/README.md), [backend.waiting_agents](../backend.waiting_agents/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/proof_readiness.py](../../src/grant_agent/proof_readiness.py).
