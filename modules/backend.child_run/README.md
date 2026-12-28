# child_run

Run one memory-heavy function (video decoding, frame arrays, OCR) in a short-lived child Python process.

- **Public API:** `ChildError`, `call`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `media-review.eyes-whole-video`.
- **Dependencies:** [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/child_run.py](../../src/grant_agent/child_run.py).
