# addon_runtime

Activate hash-verified add-on payloads; never equate an archive with a runtime.

- **Public API:** `activate`, `active`, `bundled_recipe`, `check_room`, `checksum_error`, `component_state`, `executable`, `for_this_computer`, `inside`, `install_component`, `installation_error`, `payload_root`, `resource_gate`, `run`, `shipped_manifest`, `this_platform`, `undeliverable`, `unzip`, `venv_python`, `wait_for_memory`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.component_install](../backend.component_install/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_onboarding](../backend.neyvia_onboarding/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.source_marketplace](../backend.source_marketplace/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/addon_runtime.py](../../src/grant_agent/addon_runtime.py).
