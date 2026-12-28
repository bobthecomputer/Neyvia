# harness_registry

Return a stored profile row (never includes secrets).

- **Public API:** `HarnessSpec`, `build_harness_catalog`, `discover_harness_context`, `harness_gateway_environment`, `harness_profile_allowed`, `merge_harness_launch_env`, `read_harness_instruction`, `resolve_harness_profile`, `runtime_picker_choices`, `runtime_subprocess_env`, `runtime_which`, `save_harness_instruction`, `save_harness_profile`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-b.harness.catalog`, `proofs-b.harness.gateway`, `proofs-b.harness.instruction`, `proofs-b.harness.public-profile`.
- **Dependencies:** [backend.antigravity_acp](../backend.antigravity_acp/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.neyvia_version](../backend.neyvia_version/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.project_commands](../backend.project_commands/README.md), [backend.proofs_b_harness](../backend.proofs_b_harness/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_registry.py](../../src/grant_agent/harness_registry.py).
