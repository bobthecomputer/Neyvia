# agents_subthread

A sub-agent's own thread, read from inside its parent chat (orchestration lives in the chat).

- **Public API:** `locate`, `read`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `orchestra.subagent-thread`.
- **Dependencies:** [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.claude_transcript](../backend.connected_sessions.claude_transcript/README.md), [backend.connected_sessions.plan](../backend.connected_sessions.plan/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agents_subthread.py](../../src/grant_agent/agents_subthread.py).
