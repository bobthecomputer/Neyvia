# media_review

Media review watcher: review every render and cut as it lands, and raise an alert people and agents can see.

- **Public API:** `Neyvia`, `alert_line`, `alert_markdown`, `alert_payloads`, `black_spans`, `call`, `candidates`, `check_spec`, `contact_sheet`, `deliver`, `describe_frames`, `earshot`, `earshot_install`, `finding_line`, `freeze_spans`, `human_summary`, `laya_frames`, `lit_fraction`, `load_state`, `main`, `now`, `probe`, `raise_alert`, `redeliver`, `review`, `rule_for`, `run`, `sha_file`, `shows_content`, `silences`, `stills_and_repeats`, `story_check`, `story_sheets`, `thumbs`, `tool_receipt`, `tool_review`, `neyvia.media.receipt`, `neyvia.media.review`.
- **Manual:** [media-review.cl](../../manuals/cl/media-review.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `media-review.alert`, `media-review.audio`, `media-review.clean`, `media-review.deliver`, `media-review.earshot-home`, `media-review.frames`, `media-review.manual`, `media-review.receipt`, `media-review.slideshow`, `media-review.spec`, `media-review.text`.
- **Dependencies:** [backend.autopilot_model](../backend.autopilot_model/README.md), [backend.child_run](../backend.child_run/README.md), [backend.durability](../backend.durability/README.md), [backend.earshot_home](../backend.earshot_home/README.md), [backend.laya_audio_review](../backend.laya_audio_review/README.md), [backend.neyvia_outputs](../backend.neyvia_outputs/README.md), [backend.sfx_review](../backend.sfx_review/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / media-review.
- **Files:** [src/grant_agent/media_review.py](../../src/grant_agent/media_review.py).
