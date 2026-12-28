# craft_effects

CL effect family for the ArtCraft Craft mods (neyvia.mod.<craft>.*): reads are reads; every write is observed

- **Public API:** `checks_for`, `readonly`, `snapshot_for`, `to_chat`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.chat.outputs`, `craft.effects.grounded`.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.craft_gui](../backend.craft_gui/README.md), [backend.neyvia_gamedev](../backend.neyvia_gamedev/README.md), [backend.neyvia_outputs](../backend.neyvia_outputs/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/cl/craft_effects.py](../../src/grant_agent/cl/craft_effects.py).
