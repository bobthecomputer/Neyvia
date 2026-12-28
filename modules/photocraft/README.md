# PhotoCraft

Agent-usable PhotoCraft (ArtCraft/storytold, a Photoshop-style image editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.photocraft.commands`, `neyvia.mod.photocraft.convert`, `neyvia.mod.photocraft.info`, `neyvia.mod.photocraft.judge`, `neyvia.mod.photocraft.layered_edit`, `neyvia.mod.photocraft.link`, `neyvia.mod.photocraft.run`, `neyvia.mod.photocraft.status`, `neyvia.mod.photocraft.texture`, `neyvia.mod.photocraft.verify`, `neyvia.mod.photocraft.window`.
- **Manual:** [photocraft.cl](../../manuals/cl/photocraft.cl).
- **Contracts:** `run modules.verify-map()`, `run photocraft.verify-greeting()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/photocraft/host-contract.json](../../apps/photocraft/host-contract.json), [apps/photocraft/manual.cl](../../apps/photocraft/manual.cl), [apps/photocraft/neyvia.module.json](../../apps/photocraft/neyvia.module.json), [apps/photocraft/photocraft_mod.py](../../apps/photocraft/photocraft_mod.py).
