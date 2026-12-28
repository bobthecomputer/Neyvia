# proofs_d_onboarding

Onboarding semantic contracts and real disposable staging procedures.

- **Public API:** `check_catalog`, `check_download_result`, `check_first_result`, `check_manifest`, `check_pack_status`, `check_recommendation`, `check_saved`, `check_staged_file`, `check_staging_scope`, `check_tour_catalog`, `check_tour_replay`, `check_tour_scenes`, `require`, `safe_destination`, `self_check`, `starter_sources`, `tour_snapshot`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [onboarding.cl](../../manuals/cl/onboarding.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `onboarding.addon-isolation`, `onboarding.addon-recovery`, `onboarding.agent-course`, `onboarding.catalog-integrity`, `onboarding.choices-durable`, `onboarding.first-result`, `onboarding.manifest-safety`, `onboarding.ordered-recommendations`, `onboarding.pause`, `onboarding.resume-reuse`, `onboarding.signature-authority`, `onboarding.tour-catalog`, `onboarding.tour-independent-read`, `onboarding.tour-replay`, `onboarding.verified-staging`, `p22.onboarding.external-source-readiness`, `p22.onboarding.first-run-snapshot`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.addon_runtime](../backend.addon_runtime/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / onboarding.
- **Files:** [src/grant_agent/proofs_d_onboarding.py](../../src/grant_agent/proofs_d_onboarding.py).
