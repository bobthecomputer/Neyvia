# agent_call_binding

Private, revocable credentials for an already admitted connected run.

- **Public API:** `credential_scope`, `current_credential`, `issue`, `read_native_binding`, `revoke`, `revoke_run`, `validate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_host_history](../backend.agent_host_history/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_binding](../backend.connected_binding/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.danger_access](../backend.danger_access/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agent_call_binding.py](../../src/grant_agent/agent_call_binding.py).
