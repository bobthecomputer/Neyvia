# generate_module_map

Generate or check the source-derived module registry; no test framework.

- **Public API:** `generation_receipt`, `main`, `short_of_space`, `write`, `write_changed`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `modulemap.incremental`, `p22.module-discovery`, `p22.module-registry`, `store.module-map.own-words`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.module_map](../backend.module_map/README.md), [backend.runs_root](../backend.runs_root/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/generate_module_map.py](../../scripts/generate_module_map.py).
