# gate

The stop gate: before Claude Code ends a turn, ask Neyvia whether the contracts for this work still pass.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `tools-depth.feelings.mod-turn-bootstrap`.
- **Dependencies:** [plugin.hooks.client](../plugin.hooks.client/README.md), [plugin.hooks.report](../plugin.hooks.report/README.md), [plugin.hooks.session](../plugin.hooks.session/README.md).
- **Owner:** Neyvia / tools-depth.
- **Files:** [plugins/neyvia/hooks/gate.ts](../../plugins/neyvia/hooks/gate.ts).
