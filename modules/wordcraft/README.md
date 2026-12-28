# WordCraft

Agent-usable WordCraft (ArtCraft/storytold, a Word-style word processor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.wordcraft.commands`, `neyvia.mod.wordcraft.compose`, `neyvia.mod.wordcraft.convert`, `neyvia.mod.wordcraft.info`, `neyvia.mod.wordcraft.judge`, `neyvia.mod.wordcraft.link`, `neyvia.mod.wordcraft.revise`, `neyvia.mod.wordcraft.run`, `neyvia.mod.wordcraft.status`, `neyvia.mod.wordcraft.verify`, `neyvia.mod.wordcraft.window`.
- **Manual:** [wordcraft.cl](../../manuals/cl/wordcraft.cl).
- **Contracts:** `run modules.verify-map()`, `run wordcraft.verify-greeting()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/wordcraft/host-contract.json](../../apps/wordcraft/host-contract.json), [apps/wordcraft/manual.cl](../../apps/wordcraft/manual.cl), [apps/wordcraft/neyvia.module.json](../../apps/wordcraft/neyvia.module.json), [apps/wordcraft/wordcraft_mod.py](../../apps/wordcraft/wordcraft_mod.py).
