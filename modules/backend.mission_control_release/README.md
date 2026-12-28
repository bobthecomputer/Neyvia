# mission_control_release

Release responsibilities for the control room.

- **Public API:** `build_nas_deploy_readiness_snapshot`, `build_release_readiness_snapshot`, `harness_decision`, `harness_evidence_current`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c5.evidence.boundary`, `c5.promotion.current-source`, `c5.rollback.preimages`.
- **Dependencies:** [backend.behavioral_experiments](../backend.behavioral_experiments/README.md), [backend.durability](../backend.durability/README.md), [backend.evolver_cycle](../backend.evolver_cycle/README.md), [backend.evolver_workspace](../backend.evolver_workspace/README.md), [backend.harness_comparison](../backend.harness_comparison/README.md), [backend.models](../backend.models/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/mission_control_release.py](../../src/grant_agent/mission_control_release.py).
