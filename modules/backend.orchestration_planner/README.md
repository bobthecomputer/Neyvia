# orchestration_planner

Inline planning contracts for the existing ChatWork scheduler, not another executor.

- **Public API:** `compact_handback`, `contract`, `control`, `drawn_from_its_call`, `execution_guidance`, `handoff`, `instruction_file`, `message`, `observe_stop`, `place_card`, `place_unseen`, `placed_plans`, `plan_items`, `projection`, `ready`, `rescope`, `settle`, `validate`, `with_placed_plans`, `worker_guidance`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat-start.autonomous`, `chat-work.inline-plan-contract`, `chat-work.rescope`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_message](../backend.agents_message/README.md), [backend.better_options](../backend.better_options/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.chat_work_desk](../backend.chat_work_desk/README.md), [backend.chat_work_policy](../backend.chat_work_policy/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.learning_results](../backend.learning_results/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/orchestration_planner.py](../../src/grant_agent/orchestration_planner.py).
