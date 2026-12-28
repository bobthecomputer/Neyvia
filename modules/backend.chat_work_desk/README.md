# chat_work_desk

Merge desk: when a plan's workers finish, bring their folders together, check the result, offer one change.

- **Public API:** `accept`, `answered`, `control`, `easy_resolve`, `launch`, `left_behind`, `prepare`, `reject`, `resolve`, `resume`, `run_checks`, `set_aside`, `start`, `take_up`, `wanted`, `writers`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat-work.merge-desk`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.landing_clips](../backend.landing_clips/README.md), [backend.neyvia_parallel_git](../backend.neyvia_parallel_git/README.md), [backend.orchestration_planner](../backend.orchestration_planner/README.md), [backend.project_commands](../backend.project_commands/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_work_desk.py](../../src/grant_agent/chat_work_desk.py).
