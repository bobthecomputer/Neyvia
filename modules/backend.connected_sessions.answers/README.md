# answers

Confirmed choices, scoped to a connected chat; never replays a consumed approval.

- **Public API:** `answer_receipts`, `mod_message_events`, `mod_message_reply`, `public_answer`, `record_answer`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c2.scoped-delivery`.
- **Dependencies:** [backend.agent_message_authority](../backend.agent_message_authority/README.md), [backend.agent_questions](../backend.agent_questions/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.neyvia](../backend.connected_sessions.neyvia/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/answers.py](../../src/grant_agent/connected_sessions/answers.py).
