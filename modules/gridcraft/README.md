# GridCraft

Agent-usable GridCraft (ArtCraft/storytold, an Excel-style spreadsheet) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.gridcraft.commands`, `neyvia.mod.gridcraft.convert`, `neyvia.mod.gridcraft.info`, `neyvia.mod.gridcraft.judge`, `neyvia.mod.gridcraft.link`, `neyvia.mod.gridcraft.run`, `neyvia.mod.gridcraft.status`, `neyvia.mod.gridcraft.table`, `neyvia.mod.gridcraft.verify`, `neyvia.mod.gridcraft.window`.
- **Manual:** [gridcraft.cl](../../manuals/cl/gridcraft.cl).
- **Contracts:** `run gridcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/gridcraft/gridcraft_mod.py](../../apps/gridcraft/gridcraft_mod.py), [apps/gridcraft/host-contract.json](../../apps/gridcraft/host-contract.json), [apps/gridcraft/manual.cl](../../apps/gridcraft/manual.cl), [apps/gridcraft/neyvia.module.json](../../apps/gridcraft/neyvia.module.json).
