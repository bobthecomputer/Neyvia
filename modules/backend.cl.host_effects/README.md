# host_effects

The host's own check for a change no effect module covers, so `do x(...)` alone is enough for every granted tool.

- **Public API:** `checks_for`, `named_files`, `observe`, `snapshot_for`, `told`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.bare-change-host-checked`, `cl.no-dead-ends`.
- **Dependencies:** [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cl/host_effects.py](../../src/grant_agent/cl/host_effects.py).
