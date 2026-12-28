# laya_craft

LAYA judges what the Craft apps make: one Scene v1 domain per output type.

- **Public API:** `JudgeError`, `domain_of`, `film_facts`, `judge_file`, `make_adapter`, `read_brief`, `read_glance`, `transcribe`, `vocabulary`.
- **Manual:** [cadcraft.cl](../../manuals/cl/cadcraft.cl), [craft.cl](../../manuals/cl/craft.cl), [deckcraft.cl](../../manuals/cl/deckcraft.cl), [designcraft.cl](../../manuals/cl/designcraft.cl), [effectcraft.cl](../../manuals/cl/effectcraft.cl), [figcraft.cl](../../manuals/cl/figcraft.cl), [filmcraft.cl](../../manuals/cl/filmcraft.cl), [gridcraft.cl](../../manuals/cl/gridcraft.cl), [lightcraft.cl](../../manuals/cl/lightcraft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [pdfcraft.cl](../../manuals/cl/pdfcraft.cl), [photocraft.cl](../../manuals/cl/photocraft.cl), [soundcraft.cl](../../manuals/cl/soundcraft.cl), [vectorcraft.cl](../../manuals/cl/vectorcraft.cl), [wordcraft.cl](../../manuals/cl/wordcraft.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.agent-turn.lessons`, `craft.cadcraft.goal-judged`, `craft.deckcraft.goal-judged`, `craft.designcraft.goal-judged`, `craft.effectcraft.goal-judged`, `craft.figcraft.goal-judged`, `craft.filmcraft.goal-judged`, `craft.gridcraft.goal-judged`, `craft.launch-film.routine`, `craft.lightcraft.goal-judged`, `craft.pdfcraft.goal-judged`, `craft.photocraft.goal-judged`, `craft.soundcraft.goal-judged`, `craft.texture.seam-vs-detail`, `craft.vectorcraft.goal-judged`, `craft.wordcraft.goal-judged`, `image.laya.check`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.craft_apps](../backend.craft_apps/README.md), [backend.image_budget](../backend.image_budget/README.md), [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.pdf_compat](../backend.pdf_compat/README.md), [backend.scene_core.__init__](../backend.scene_core.__init__/README.md), [backend.video_contracts](../backend.video_contracts/README.md).
- **Owner:** Neyvia / cadcraft.
- **Files:** [src/grant_agent/laya_craft.py](../../src/grant_agent/laya_craft.py).
