# goal_loop

Explicit native goal checkpoints; ending a turn does not complete its goal.

- **Public API:** `GoalLoop`, `declares_blocked`, `escalate_blocked`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `native.blocked-escalates`.
- **Dependencies:** [backend.agent_questions](../backend.agent_questions/README.md), [backend.durability](../backend.durability/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/goal_loop.py](../../src/grant_agent/goal_loop.py).
