# what_next

What an agent does once a piece of work is done: one next move, from what this PC knows and what the agent says.

- **Public API:** `command`, `limits`, `register_tools`, `step`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift.cl](../../manuals/cl/nightshift.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `autonomy.next.move`.
- **Dependencies:** [backend.agent_message_authority](../backend.agent_message_authority/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_helpers](../backend.neyvia_helpers/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.overseer](../backend.overseer/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.trajectory_judge.__init__](../backend.trajectory_judge.__init__/README.md), [backend.trajectory_judge.quick](../backend.trajectory_judge.quick/README.md), [backend.trajectory_judge.trajectory](../backend.trajectory_judge.trajectory/README.md), [backend.trajectory_judge_tools](../backend.trajectory_judge_tools/README.md), [backend.turn_brief](../backend.turn_brief/README.md), [backend.waiting_agents](../backend.waiting_agents/README.md).
- **Owner:** Neyvia / nightshift.
- **Files:** [src/grant_agent/what_next.py](../../src/grant_agent/what_next.py).
