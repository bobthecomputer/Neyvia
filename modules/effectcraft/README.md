# EffectCraft

Agent-usable EffectCraft (ArtCraft/storytold, an After Effects-style compositor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.effectcraft.commands`, `neyvia.mod.effectcraft.convert`, `neyvia.mod.effectcraft.info`, `neyvia.mod.effectcraft.judge`, `neyvia.mod.effectcraft.link`, `neyvia.mod.effectcraft.run`, `neyvia.mod.effectcraft.sprite`, `neyvia.mod.effectcraft.status`, `neyvia.mod.effectcraft.title`, `neyvia.mod.effectcraft.verify`, `neyvia.mod.effectcraft.window`.
- **Manual:** [effectcraft.cl](../../manuals/cl/effectcraft.cl).
- **Contracts:** `run effectcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.eyes](../backend.eyes/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/effectcraft/effectcraft_mod.py](../../apps/effectcraft/effectcraft_mod.py), [apps/effectcraft/host-contract.json](../../apps/effectcraft/host-contract.json), [apps/effectcraft/manual.cl](../../apps/effectcraft/manual.cl), [apps/effectcraft/neyvia.module.json](../../apps/effectcraft/neyvia.module.json).
