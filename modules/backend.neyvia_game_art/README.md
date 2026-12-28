# neyvia_game_art

Game art tools: one end-to-end tool per 2D job (pixel art, sprite sheets, character animation, cut-outs, scan cleanup).

- **Public API:** `call`, `check`, `place`, `run`, `neyvia.gameart.animate`, `neyvia.gameart.check`, `neyvia.gameart.cutout`, `neyvia.gameart.pixel_art`, `neyvia.gameart.scan`, `neyvia.gameart.sprites`.
- **Manual:** [game-art.cl](../../manuals/cl/game-art.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.procedures.options`.
- **Dependencies:** [backend.caller_paths](../backend.caller_paths/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.kept_files](../backend.kept_files/README.md), [backend.neyvia_forge](../backend.neyvia_forge/README.md), [backend.rust_tools](../backend.rust_tools/README.md).
- **Owner:** Neyvia / game-art.
- **Files:** [src/grant_agent/neyvia_game_art.py](../../src/grant_agent/neyvia_game_art.py).
