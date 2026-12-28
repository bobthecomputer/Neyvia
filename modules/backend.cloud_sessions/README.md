# cloud_sessions

Codex Cloud sessions shared by the desktop, native agents and Neyvia MCP.

- **Public API:** `call`, `preview`, `tool_specs`, `neyvia.cloud.apply`, `neyvia.cloud.configure`, `neyvia.cloud.preview`, `neyvia.cloud.refresh`, `neyvia.cloud.start`, `neyvia.cloud.state`.
- **Manual:** [main-chat-work.cl](../../manuals/cl/main-chat-work.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.durability](../backend.durability/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / main-chat-work.
- **Files:** [src/grant_agent/cloud_sessions.py](../../src/grant_agent/cloud_sessions.py).
