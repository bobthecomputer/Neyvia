# CadCraft

Agent-usable CadCraft (ArtCraft/storytold, an AutoCAD-style 2D CAD app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.cadcraft.commands`, `neyvia.mod.cadcraft.convert`, `neyvia.mod.cadcraft.info`, `neyvia.mod.cadcraft.judge`, `neyvia.mod.cadcraft.link`, `neyvia.mod.cadcraft.part`, `neyvia.mod.cadcraft.run`, `neyvia.mod.cadcraft.status`, `neyvia.mod.cadcraft.verify`, `neyvia.mod.cadcraft.window`.
- **Manual:** [cadcraft.cl](../../manuals/cl/cadcraft.cl).
- **Contracts:** `run cadcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/cadcraft/cadcraft_mod.py](../../apps/cadcraft/cadcraft_mod.py), [apps/cadcraft/host-contract.json](../../apps/cadcraft/host-contract.json), [apps/cadcraft/manual.cl](../../apps/cadcraft/manual.cl), [apps/cadcraft/neyvia.module.json](../../apps/cadcraft/neyvia.module.json).
