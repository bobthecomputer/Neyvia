# neyvia_game_mods

Workspace-only mod inventories and portable packages; never install into a game.

- **Public API:** `call`, `chosen`, `inspect`, `pack`, `scoped`, `source`, `neyvia.gamedev.mod_create`, `neyvia.gamedev.mod_film`, `neyvia.gamedev.mod_inspect`, `neyvia.gamedev.mod_pack`, `neyvia.gamedev.mod_receipt`, `neyvia.gamedev.mod_run`, `neyvia.gamedev.mod_sandbox`, `neyvia.gamedev.mod_target`, `neyvia.gamedev.mod_verify`.
- **Manual:** [game-dev.cl](../../manuals/cl/game-dev.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `gamedev.mod.create-verify-sandbox`, `gamedev.mod.film-client`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.neyvia_gamedev](../backend.neyvia_gamedev/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md).
- **Owner:** Neyvia / game-dev.
- **Files:** [src/grant_agent/neyvia_game_mods.py](../../src/grant_agent/neyvia_game_mods.py).
