# change_history

What agents changed today, and a scoped, recoverable undo of one change or an agent's last minutes.

- **Public API:** `Change`, `Hunk`, `UndoRefused`, `active_seconds`, `apply_hunks`, `apply_replace`, `bound_receipt`, `changes_from_items`, `chat_changes`, `commands_run`, `enabled`, `exact_content`, `host_supported`, `http`, `label`, `limits_today`, `load_receipt`, `local_midnight`, `parse_patch`, `plan`, `preview`, `receipts`, `recorded_items`, `recover`, `recovery_kind`, `recovery_preview`, `redo`, `rehearse`, `restore_saved`, `saved_bytes`, `scan`, `scan_bounded`, `select`, `session_items`, `shown`, `today`, `today_live`, `undo`, `undo_states`, `undone_ids`, `write`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track.redo-bound`, `track.today-cost`, `track.today-limits`, `track.undo-conflict`, `track.undo-exact-files`, `track.undo-recoverable`, `track.undo-recovery`, `track.undo-scoped`, `track.undo-write-races`, `track2.today-read-bounded`, `track2.undo-skips-undone`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.chat_changes](../backend.chat_changes/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.connected_sessions.transparency](../backend.connected_sessions.transparency/README.md), [backend.turn_completion](../backend.turn_completion/README.md), [backend.undo_file_guard](../backend.undo_file_guard/README.md), [backend.usage_report](../backend.usage_report/README.md).
- **Owner:** Neyvia / mission-timeline.
- **Files:** [src/grant_agent/change_history.py](../../src/grant_agent/change_history.py).
