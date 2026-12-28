# proofs_track_history

Self-check for change history, scoped undo, morning/evening summaries and agent plans (ideas 58, 59, 60).

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track.agent-plan`, `track.day-summary`, `track.redo-bound`, `track.replay-pictures`, `track.today-cost`, `track.today-limits`, `track.undo-conflict`, `track.undo-exact-files`, `track.undo-recoverable`, `track.undo-recovery`, `track.undo-scoped`, `track.undo-write-races`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_overview](../backend.agents_overview/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.connected_sessions.plan](../backend.connected_sessions.plan/README.md), [backend.connected_sessions.transparency](../backend.connected_sessions.transparency/README.md), [backend.nightshift_recap](../backend.nightshift_recap/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_track_history.py](../../src/grant_agent/proofs_track_history.py).
