# module_plugins

Trusted, repository-local optional modules; one manifest owns each action.

- **Public API:** `confined`, `definitions`, `dispatch`, `manifests`, `mutability`, `shipped_manifests`, `start_problem`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.parallel.side-by-side`, `p22.mod-lifecycle`, `store.broken-mod.isolated`, `store.bundled-mod.switch`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.module_code](../backend.module_code/README.md), [backend.source_marketplace](../backend.source_marketplace/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/module_plugins.py](../../src/grant_agent/module_plugins.py).
