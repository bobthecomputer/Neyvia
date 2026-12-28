# rea_game

Game target detection and the mod workflow: find the engine and its modding surface, create a mod project, verify a package against the game, apply it to a disposable sandbox copy and run that copy headless.

- **Public API:** `create_mod`, `detect_game`, `read_game`, `sandbox_apply`, `sandbox_receipt`, `sandbox_run`, `tiny_png`, `verify_package`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.mod-assets.luanti-loaded`, `gamedev.mod.create-verify-sandbox`, `gamedev.mod.run-headless`.
- **Dependencies:** [backend.neyvia_game_mods](../backend.neyvia_game_mods/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.rea_formats](../backend.rea_formats/README.md), [backend.read_apart](../backend.read_apart/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/rea_game.py](../../src/grant_agent/rea_game.py).
