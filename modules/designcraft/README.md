# DesignCraft

Agent-usable DesignCraft (ArtCraft/storytold, an InDesign-style page layout app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.designcraft.commands`, `neyvia.mod.designcraft.convert`, `neyvia.mod.designcraft.info`, `neyvia.mod.designcraft.judge`, `neyvia.mod.designcraft.layout`, `neyvia.mod.designcraft.link`, `neyvia.mod.designcraft.run`, `neyvia.mod.designcraft.status`, `neyvia.mod.designcraft.verify`, `neyvia.mod.designcraft.window`.
- **Manual:** [designcraft.cl](../../manuals/cl/designcraft.cl).
- **Contracts:** `run designcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/designcraft/designcraft_mod.py](../../apps/designcraft/designcraft_mod.py), [apps/designcraft/host-contract.json](../../apps/designcraft/host-contract.json), [apps/designcraft/manual.cl](../../apps/designcraft/manual.cl), [apps/designcraft/neyvia.module.json](../../apps/designcraft/neyvia.module.json).
