# proofs_apply_update

Apply update contracts (neyvia_apply.py): sort the changes, build only what changed, reload in place, wait for

- **Public API:** `require`, `runtime_assets_procedure`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `update.apply.blank-guard`, `update.apply.keeps-running-code`, `update.apply.reload`, `update.apply.restart-resume`, `update.apply.safe-point`, `update.apply.sort`, `update.apply.switch-rollback`, `update.mod.tools`, `update.runtime.assets`, `update.ship.one-change`, `update.ship.refuses`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.__init__](../backend.cl.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.neyvia_cl](../backend.neyvia_cl/README.md), [backend.neyvia_updates](../backend.neyvia_updates/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.self_check](../backend.self_check/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_apply_update.py](../../src/grant_agent/proofs_apply_update.py).
