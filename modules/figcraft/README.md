# FigCraft

Agent-usable FigCraft (ArtCraft/storytold, a Figma-style interface design app) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.figcraft.commands`, `neyvia.mod.figcraft.components`, `neyvia.mod.figcraft.convert`, `neyvia.mod.figcraft.info`, `neyvia.mod.figcraft.judge`, `neyvia.mod.figcraft.link`, `neyvia.mod.figcraft.run`, `neyvia.mod.figcraft.status`, `neyvia.mod.figcraft.verify`, `neyvia.mod.figcraft.window`.
- **Manual:** [figcraft.cl](../../manuals/cl/figcraft.cl).
- **Contracts:** `run figcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/figcraft/figcraft_mod.py](../../apps/figcraft/figcraft_mod.py), [apps/figcraft/host-contract.json](../../apps/figcraft/host-contract.json), [apps/figcraft/manual.cl](../../apps/figcraft/manual.cl), [apps/figcraft/neyvia.module.json](../../apps/figcraft/neyvia.module.json).
