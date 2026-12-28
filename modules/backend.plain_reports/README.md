# plain_reports

Plain reports: one plain summary per turn, unread results like mail, checked / claimed / felt marks, plain words,

- **Public API:** `asked`, `brief`, `call_tool`, `evidence`, `jargon_hits`, `latest`, `mark`, `mark_read`, `on_turn_end`, `plain_words`, `readable`, `record_turn`, `register_tools`, `send_back`, `stall_line`, `strength`, `summarize_turn`, `triage_question`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_reading](../backend.chat_reading/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.titles](../backend.connected_sessions.titles/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.owner_update_text](../backend.owner_update_text/README.md), [backend.plain_reports_contracts](../backend.plain_reports_contracts/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.summary_signals](../backend.summary_signals/README.md), [backend.waiting_agents](../backend.waiting_agents/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/plain_reports.py](../../src/grant_agent/plain_reports.py).
