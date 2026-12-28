# hermes_integration

Resolve the installed Hermes runtime and read its native plugin inventory.

- **Public API:** `hermes_start`, `plugin_inventory`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `runtime.hermes-metadata`.
- **Dependencies:** [backend.proofs_e_release](../backend.proofs_e_release/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / agents.
- **Files:** [src/grant_agent/hermes_integration.py](../../src/grant_agent/hermes_integration.py).
