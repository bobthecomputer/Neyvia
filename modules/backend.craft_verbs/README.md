# craft_verbs

The Craft apps' own verbs for agents: each turns a plain request (a deck of titled slides, a logo from

- **Public API:** `cad_part`, `deck_slides`, `design_layout`, `effect_title`, `fig_components`, `film_cut`, `grid_table`, `light_develop`, `pdf_pack`, `sound_master`, `speak`, `vector_draw`, `word_compose`, `word_revise`.
- **Manual:** [cadcraft.cl](../../manuals/cl/cadcraft.cl), [craft.cl](../../manuals/cl/craft.cl), [deckcraft.cl](../../manuals/cl/deckcraft.cl), [designcraft.cl](../../manuals/cl/designcraft.cl), [effectcraft.cl](../../manuals/cl/effectcraft.cl), [figcraft.cl](../../manuals/cl/figcraft.cl), [filmcraft.cl](../../manuals/cl/filmcraft.cl), [gridcraft.cl](../../manuals/cl/gridcraft.cl), [lightcraft.cl](../../manuals/cl/lightcraft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [pdfcraft.cl](../../manuals/cl/pdfcraft.cl), [photocraft.cl](../../manuals/cl/photocraft.cl), [soundcraft.cl](../../manuals/cl/soundcraft.cl), [vectorcraft.cl](../../manuals/cl/vectorcraft.cl), [wordcraft.cl](../../manuals/cl/wordcraft.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.agent-turn.lessons`, `craft.cadcraft.goal-judged`, `craft.deckcraft.goal-judged`, `craft.designcraft.goal-judged`, `craft.effectcraft.goal-judged`, `craft.figcraft.goal-judged`, `craft.filmcraft.goal-judged`, `craft.gridcraft.goal-judged`, `craft.launch-film.routine`, `craft.lightcraft.goal-judged`, `craft.pdfcraft.goal-judged`, `craft.photocraft.goal-judged`, `craft.photocraft.image-studio-psd`, `craft.soundcraft.goal-judged`, `craft.vectorcraft.goal-judged`, `craft.wordcraft.goal-judged`.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.kept_files](../backend.kept_files/README.md), [backend.laya_craft](../backend.laya_craft/README.md), [backend.proofs_craft_apps](../backend.proofs_craft_apps/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / cadcraft.
- **Files:** [src/grant_agent/craft_verbs.py](../../src/grant_agent/craft_verbs.py).
