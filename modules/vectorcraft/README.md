# VectorCraft

Agent-usable VectorCraft (ArtCraft/storytold, an Illustrator-style vector editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.vectorcraft.commands`, `neyvia.mod.vectorcraft.convert`, `neyvia.mod.vectorcraft.draw`, `neyvia.mod.vectorcraft.icon`, `neyvia.mod.vectorcraft.info`, `neyvia.mod.vectorcraft.judge`, `neyvia.mod.vectorcraft.link`, `neyvia.mod.vectorcraft.run`, `neyvia.mod.vectorcraft.status`, `neyvia.mod.vectorcraft.verify`, `neyvia.mod.vectorcraft.window`.
- **Manual:** [vectorcraft.cl](../../manuals/cl/vectorcraft.cl).
- **Contracts:** `run modules.verify-map()`, `run vectorcraft.verify-greeting()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/vectorcraft/host-contract.json](../../apps/vectorcraft/host-contract.json), [apps/vectorcraft/manual.cl](../../apps/vectorcraft/manual.cl), [apps/vectorcraft/neyvia.module.json](../../apps/vectorcraft/neyvia.module.json), [apps/vectorcraft/vectorcraft_mod.py](../../apps/vectorcraft/vectorcraft_mod.py).
