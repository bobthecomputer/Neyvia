# proofs_track2

Self-check for the track2 lane (plan 40 ideas 57-60, wave 42): no web helper used without its import,

- **Public API:** `scan_names`, `self_check`, `unbound_helpers`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track2.helper-plan-finishes`, `track2.landing-clip-recipes`, `track2.today-read-bounded`, `track2.undo-skips-undone`, `track2.voice-reply-local`, `track2.web-no-unbound-helper`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.plan](../backend.connected_sessions.plan/README.md).
- **Owner:** Neyvia / mission-timeline.
- **Files:** [src/grant_agent/proofs_track2.py](../../src/grant_agent/proofs_track2.py).
