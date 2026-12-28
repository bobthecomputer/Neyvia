# waiting_agents

Waiting on Paul: every agent keeps working sensibly when its question or approval gets no answer (19 Nov).

- **Public API:** `call_tool`, `check`, `command`, `decisions`, `evaluate`, `handle`, `owner_call`, `presence`, `public_settings`, `record`, `register_tools`, `save_settings`, `settings`, `sweep`, `sweep_later`, `waiting_now`, `why_line`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_questions](../backend.agent_questions/README.md), [backend.browser_owner_steps](../backend.browser_owner_steps/README.md), [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.danger_access](../backend.danger_access/README.md), [backend.durability](../backend.durability/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.plain_reports](../backend.plain_reports/README.md), [backend.question_context](../backend.question_context/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.trajectory_judge.model](../backend.trajectory_judge.model/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.waiting_agents_contracts](../backend.waiting_agents_contracts/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/waiting_agents.py](../../src/grant_agent/waiting_agents.py).
