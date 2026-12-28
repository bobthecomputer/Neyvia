# laya_glance_image

Pixel transcriber for the UI adapter: one screenshot -> Scene v1 nodes.

- **Public API:** `load_rgb`, `reader_version`, `transcribe_image`.
- **Manual:** [laya-glance.cl](../../manuals/cl/laya-glance.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `layag.pixel-before-after`, `media.ellipsis.text-surface`, `media.ocr.image-coordinates`.
- **Dependencies:** [backend.laya_glance_ocr](../backend.laya_glance_ocr/README.md), [backend.perception_ocr](../backend.perception_ocr/README.md).
- **Owner:** Neyvia / laya-glance.
- **Files:** [src/grant_agent/laya_glance_image.py](../../src/grant_agent/laya_glance_image.py).
