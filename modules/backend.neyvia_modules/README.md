# neyvia_modules

Read-only repository module ownership and contract discovery.

- **Public API:** `call`, `handle_command`, `module`, `observed`, `registry`, `neyvia.modules.get`, `neyvia.modules.list`, `neyvia.modules.source`, `neyvia.modules.validate`.
- **Manual:** [modules.cl](../../manuals/cl/modules.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.module-discovery`, `store.bundled-mod.switch`.
- **Dependencies:** [backend.module_map](../backend.module_map/README.md), [backend.module_plugins](../backend.module_plugins/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.source_marketplace](../backend.source_marketplace/README.md).
- **Owner:** Neyvia / modules.
- **Files:** [src/grant_agent/neyvia_modules.py](../../src/grant_agent/neyvia_modules.py).
