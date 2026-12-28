# module_facts

What the module map takes from each file, kept so that only changed files are read again.

- **Public API:** `Reader`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `modulemap.incremental`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.runs_root](../backend.runs_root/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/module_facts.py](../../src/grant_agent/module_facts.py).
