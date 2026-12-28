# agents_message

Orchestration in the chat: write to a sub-agent and read its own thread; delivery metadata without message text.

- **Public API:** `call`, `deliver_chat`, `deliveries`, `delivery_record`, `exchange`, `fit_items`, `message_subagent`, `queued_words`, `reply_for`, `resume_queued`, `run_ended`, `send_next`, `thread`, `neyvia.agents.message`, `neyvia.agents.thread`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [orchestra.cl](../../manuals/cl/orchestra.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `agents.message.any-session-id`, `c2.scoped-delivery`, `orchestra.message.settles`, `orchestra.subagent-message`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_message_authority](../backend.agent_message_authority/README.md), [backend.agents_subthread](../backend.agents_subthread/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / agents.
- **Files:** [src/grant_agent/agents_message.py](../../src/grant_agent/agents_message.py).
