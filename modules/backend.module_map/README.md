# module_map

Generate a navigable module map from source ownership, imports and CL manuals.

- **Public API:** `check`, `configuration_hashes`, `data_description`, `describe`, `documentation`, `drift`, `file_identity`, `generate`, `inventory`, `is_source_file`, `keep_omitted`, `lead_comment`, `manual_facts`, `private_source`, `source_digest`, `source_hashes`, `tool_names`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `modulemap.incremental`, `modulemap.names-drift`, `modulemap.release-parts`, `modulemap.tracked-only`, `p22.module-discovery`, `p22.module-registry`, `release.proof-sources`, `store.module-map.own-words`.
- **Dependencies:** [backend.contract_coverage](../backend.contract_coverage/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.git_look](../backend.git_look/README.md), [backend.module_facts](../backend.module_facts/README.md), [backend.module_plugins](../backend.module_plugins/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_modules](../backend.neyvia_modules/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/module_map.py](../../src/grant_agent/module_map.py).
