# sfx_review

Deterministic listening for sound effects. No speech, music judgement or models.

- **Public API:** `NoFfmpeg`, `bounded_ears`, `call`, `check`, `decode`, `finish_media`, `inspect_samples`, `listen_output`, `listen_video`, `main`, `onsets`, `policy`, `sync`, `visible_events`, `neyvia.ears.capture`, `neyvia.ears.check`, `neyvia.ears.sync`.
- **Manual:** [laya-video.cl](../../manuals/cl/laya-video.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [soundcraft.cl](../../manuals/cl/soundcraft.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `ears-film.film-mode`, `ears-film.manual`, `media-review.large-metadata`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.ears_film](../backend.ears_film/README.md), [backend.earshot_sounds](../backend.earshot_sounds/README.md), [backend.intent_brief](../backend.intent_brief/README.md), [backend.kept_files](../backend.kept_files/README.md), [backend.laya_audio_review](../backend.laya_audio_review/README.md), [backend.motion_review](../backend.motion_review/README.md), [backend.neyvia_files_tools](../backend.neyvia_files_tools/README.md), [backend.perception_video](../backend.perception_video/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.sfx_planted](../backend.sfx_planted/README.md), [backend.sound_capture](../backend.sound_capture/README.md), [backend.vfx_review](../backend.vfx_review/README.md).
- **Owner:** Neyvia / laya-video.
- **Files:** [src/grant_agent/sfx_review.py](../../src/grant_agent/sfx_review.py).
