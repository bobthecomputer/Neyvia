# feel3_checks

The eight chat defects seen in the 1-2 Nov screenshots, and the calm-voice sweep, as checks on one source tree

- **Public API:** `calm_voice`, `context_footer`, `dropped_keystroke`, `exit_not_reported`, `feel_timing_from_input`, `latest_step_unavailable`, `names_defined`, `raw_json_blob`, `run`, `stale_checklist`, `visible_strings`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.fix.commandtext-not-defined`, `chat.fix.context-footer`, `chat.fix.dropped-keystroke`, `chat.fix.exit-not-reported`, `chat.fix.feel-timing`, `chat.fix.latest-step-unavailable`, `chat.fix.raw-json-blob`, `chat.fix.stale-checklist`, `chat.voice.no-internal-labels`.
- **Dependencies:** [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/feel3_checks.py](../../src/grant_agent/feel3_checks.py).
