# perception_video

Decode one explicitly requested video frame with an already installed FFmpeg.

- **Public API:** `at_time`, `decode`, `extract_frame`, `observed_text_tracks`, `stream`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `media-review.eyes-whole-video`.
- **Dependencies:** [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.motion_review](../backend.motion_review/README.md), [backend.video_timeline](../backend.video_timeline/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/perception_video.py](../../src/grant_agent/perception_video.py).
