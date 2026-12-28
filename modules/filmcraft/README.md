# FilmCraft

Agent-usable FilmCraft (ArtCraft/storytold, a Premiere-style video editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.filmcraft.assemble`, `neyvia.mod.filmcraft.commands`, `neyvia.mod.filmcraft.convert`, `neyvia.mod.filmcraft.cut`, `neyvia.mod.filmcraft.export`, `neyvia.mod.filmcraft.frames`, `neyvia.mod.filmcraft.info`, `neyvia.mod.filmcraft.inspect`, `neyvia.mod.filmcraft.judge`, `neyvia.mod.filmcraft.link`, `neyvia.mod.filmcraft.run`, `neyvia.mod.filmcraft.status`, `neyvia.mod.filmcraft.verify`, `neyvia.mod.filmcraft.window`.
- **Manual:** [filmcraft.cl](../../manuals/cl/filmcraft.cl).
- **Contracts:** `run filmcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** `craft.frames.storyboard`.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/filmcraft/filmcraft_mod.py](../../apps/filmcraft/filmcraft_mod.py), [apps/filmcraft/host-contract.json](../../apps/filmcraft/host-contract.json), [apps/filmcraft/manual.cl](../../apps/filmcraft/manual.cl), [apps/filmcraft/neyvia.module.json](../../apps/filmcraft/neyvia.module.json).
