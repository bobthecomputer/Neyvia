# DeckCraft

Agent-usable DeckCraft (ArtCraft/storytold, a PowerPoint-style slide editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.deckcraft.commands`, `neyvia.mod.deckcraft.convert`, `neyvia.mod.deckcraft.info`, `neyvia.mod.deckcraft.judge`, `neyvia.mod.deckcraft.link`, `neyvia.mod.deckcraft.run`, `neyvia.mod.deckcraft.slides`, `neyvia.mod.deckcraft.status`, `neyvia.mod.deckcraft.verify`, `neyvia.mod.deckcraft.window`.
- **Manual:** [deckcraft.cl](../../manuals/cl/deckcraft.cl).
- **Contracts:** `run deckcraft.verify-greeting()`, `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/deckcraft/deckcraft_mod.py](../../apps/deckcraft/deckcraft_mod.py), [apps/deckcraft/host-contract.json](../../apps/deckcraft/host-contract.json), [apps/deckcraft/manual.cl](../../apps/deckcraft/manual.cl), [apps/deckcraft/neyvia.module.json](../../apps/deckcraft/neyvia.module.json).
