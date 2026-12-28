# proofs_store

Contracts for the store and the app SDK (plan 37 B17/B18): a mod built into Neyvia can be switched off and stays off,

- **Public API:** `check_broken`, `check_bundled`, `check_module_map`, `check_rollback`, `check_signed`, `check_templates`, `checked`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `app-sdk.templates`, `store.broken-mod.isolated`, `store.bundled-mod.switch`, `store.module-map.own-words`, `store.rollback.saved-copy`, `store.signed-package.evidence`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.module_map](../backend.module_map/README.md), [backend.module_marketplace](../backend.module_marketplace/README.md), [backend.module_plugins](../backend.module_plugins/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.source_marketplace](../backend.source_marketplace/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_store.py](../../src/grant_agent/proofs_store.py).
