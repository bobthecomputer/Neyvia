# __init__

Non-gating trajectory checkpoints and asynchronous side judging for every connected runtime.

- **Public API:** `JudgeService`, `handle_command`, `observe`, `service_for`, `validate_answer`, `validate_settings`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.field_methods](../backend.field_methods/README.md), [backend.trajectory_judge.admission](../backend.trajectory_judge.admission/README.md), [backend.trajectory_judge.delivery](../backend.trajectory_judge.delivery/README.md), [backend.trajectory_judge.quick](../backend.trajectory_judge.quick/README.md), [backend.trajectory_judge.store](../backend.trajectory_judge.store/README.md), [backend.trajectory_judge.trajectory](../backend.trajectory_judge.trajectory/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/trajectory_judge/__init__.py](../../src/grant_agent/trajectory_judge/__init__.py).
