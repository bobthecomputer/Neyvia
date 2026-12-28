# version_loop

Adapters for existing loops: snapshot, pause, preserve keepList, deliver best.

- **Public API:** `VersionLoop`, `changed_between`, `confirm_stop_event`, `delivery_text`, `gap_loop`, `gap_record`, `hill_climb_record`, `is_payload`, `loop_value`, `named`, `native_round_checkpoint`, `nightshift_instructions`, `nightshift_loop`, `nightshift_record`, `nightshift_rounds_ended`, `nightshift_run_id`, `option_set_loop`, `option_set_record`, `person_stopped_it`, `publish_claude_delivery`, `publish_codex_delivery`, `request_stop_first`, `stop_is_confirmed`, `stop_notice`, `task_round`, `task_stop`, `turn_answer`, `turn_round`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [turn-loop.cl](../../manuals/cl/turn-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `turn-loop.secret-named-file-never-fails-turn`, `turn-loop.version-error-never-fails-turn`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.nightshift_evidence](../backend.nightshift_evidence/README.md).
- **Owner:** Neyvia / turn-loop.
- **Files:** [src/grant_agent/version_loop.py](../../src/grant_agent/version_loop.py).
