# motion_review

Motion review (plan 40 idea 54): record an interaction, see its frame timing, compare two recordings.

- **Public API:** `call`, `compare`, `contact_sheet`, `every_frame`, `ffmpeg`, `frame_features`, `frames_video`, `gap_stats`, `import_video`, `judge`, `machine_load`, `main`, `receipt`, `record`, `review`, `review_frames`, `review_video`, `store`, `trace_pictures`, `visible_changes`, `window_summary`, `neyvia.motion.compare`, `neyvia.motion.import`, `neyvia.motion.receipt`, `neyvia.motion.record`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.motion.review-tool`, `media-review.eyes-whole-video`.
- **Dependencies:** [backend.eyes_contract](../backend.eyes_contract/README.md), [backend.installed_browser](../backend.installed_browser/README.md), [backend.local_browser_authority](../backend.local_browser_authority/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md), [backend.perception_video](../backend.perception_video/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/motion_review.py](../../src/grant_agent/motion_review.py).
