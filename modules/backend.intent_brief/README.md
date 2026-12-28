# intent_brief

One checkable, nonblocking brief for every Neyvia work route.

- **Public API:** `asks_in`, `authored`, `begin_connected`, `begin_pack`, `begin_work`, `bind_session`, `build`, `call_tool`, `card_for`, `context_for`, `decorate_page`, `end_turn`, `extend_policy`, `feed_plan`, `fence`, `inspect`, `is_long`, `live_turn`, `load`, `long_reading`, `manual`, `manual_note`, `mark_turn`, `open_turn`, `path_for`, `policy`, `prepare_context`, `publish_card`, `read_record`, `register_tools`, `runtime_root`, `substantial`, `tool_schemas`, `update`, `validate`, `worth_a_card`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `intent.t3.brief`, `proofs-c.intent.long-prompt-brief`, `proofs-c.intent.one-brief-card-per-turn`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.cl.manuals](../backend.cl.manuals/README.md), [backend.connected_sessions.attachments](../backend.connected_sessions.attachments/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.connected_sessions.seen](../backend.connected_sessions.seen/README.md), [backend.corrections](../backend.corrections/README.md), [backend.durability](../backend.durability/README.md), [backend.first_look](../backend.first_look/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.neyvia_comments](../backend.neyvia_comments/README.md), [backend.neyvia_intent_plan](../backend.neyvia_intent_plan/README.md), [backend.paul_intent_judge](../backend.paul_intent_judge/README.md), [backend.project_brief](../backend.project_brief/README.md), [backend.task_briefing](../backend.task_briefing/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/intent_brief.py](../../src/grant_agent/intent_brief.py).
