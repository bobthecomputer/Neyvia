# trajectory

Read the existing normalized provider transcript; never accept agent-supplied evidence.

- **Public API:** `bounded_steps`, `build`, `chat_key`, `digest`, `is_judge_call`, `judge_observation`, `own_steps`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.claude_transcript](../backend.connected_sessions.claude_transcript/README.md), [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/trajectory_judge/trajectory.py](../../src/grant_agent/trajectory_judge/trajectory.py).
