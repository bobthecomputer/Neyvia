# LightCraft

Agent-usable LightCraft (ArtCraft/storytold, a Lightroom-style photo developer) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.lightcraft.commands`, `neyvia.mod.lightcraft.convert`, `neyvia.mod.lightcraft.develop`, `neyvia.mod.lightcraft.info`, `neyvia.mod.lightcraft.judge`, `neyvia.mod.lightcraft.link`, `neyvia.mod.lightcraft.run`, `neyvia.mod.lightcraft.status`, `neyvia.mod.lightcraft.verify`, `neyvia.mod.lightcraft.window`.
- **Manual:** [lightcraft.cl](../../manuals/cl/lightcraft.cl).
- **Contracts:** `run lightcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/lightcraft/host-contract.json](../../apps/lightcraft/host-contract.json), [apps/lightcraft/lightcraft_mod.py](../../apps/lightcraft/lightcraft_mod.py), [apps/lightcraft/manual.cl](../../apps/lightcraft/manual.cl), [apps/lightcraft/neyvia.module.json](../../apps/lightcraft/neyvia.module.json).
