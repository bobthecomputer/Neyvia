# SoundCraft

Agent-usable SoundCraft (ArtCraft/storytold, an Audition-style audio editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.soundcraft.commands`, `neyvia.mod.soundcraft.convert`, `neyvia.mod.soundcraft.info`, `neyvia.mod.soundcraft.judge`, `neyvia.mod.soundcraft.link`, `neyvia.mod.soundcraft.master`, `neyvia.mod.soundcraft.run`, `neyvia.mod.soundcraft.status`, `neyvia.mod.soundcraft.verify`, `neyvia.mod.soundcraft.window`.
- **Manual:** [soundcraft.cl](../../manuals/cl/soundcraft.cl).
- **Contracts:** `run modules.verify-map()`, `run soundcraft.verify-greeting()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.laya_audio_review](../backend.laya_audio_review/README.md), [backend.sfx_review](../backend.sfx_review/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/soundcraft/host-contract.json](../../apps/soundcraft/host-contract.json), [apps/soundcraft/manual.cl](../../apps/soundcraft/manual.cl), [apps/soundcraft/neyvia.module.json](../../apps/soundcraft/neyvia.module.json), [apps/soundcraft/soundcraft_mod.py](../../apps/soundcraft/soundcraft_mod.py).
