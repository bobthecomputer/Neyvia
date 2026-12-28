# perception_image

Compact observations from local OCR and measured pixels (all boxes are xywh).

- **Public API:** `cell_change`, `layout`, `location`, `measure_text`, `palette`, `pixel_change`, `project`, `read_image`, `render`, `rgb_frame`, `sprite_grid`, `text_rows`, `trailing_clip`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.manual_state](../backend.manual_state/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/perception_image.py](../../src/grant_agent/perception_image.py).
