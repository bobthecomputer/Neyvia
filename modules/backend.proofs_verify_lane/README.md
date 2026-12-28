# proofs_verify_lane

Verify-lane contracts (1 Nov night run): a release that can check itself, a self-check read as green or red,

- **Public API:** `check_own_service`, `check_plain`, `check_proof`, `check_readers`, `check_release`, `check_stale`, `check_summaries`, `check_temporary_root`, `check_wall`, `require`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.done.shows-proof`, `verify.live.readers`, `verify.needs-you.stale-resolved`, `verify.release.carries-self-check`, `verify.script.own-service`, `verify.self-check.plain`, `verify.summary.appears-or-says-why`, `verify.temporary-root.own-state`, `verify.worker.wall`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_overview](../backend.agents_overview/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.summary_meaning](../backend.summary_meaning/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_verify_lane.py](../../src/grant_agent/proofs_verify_lane.py).
