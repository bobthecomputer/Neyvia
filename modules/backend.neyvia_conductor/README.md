# neyvia_conductor

Goal planning and frozen routed DAGs on the existing detached Harness workers.

- **Public API:** `call`, `control_turn`, `cross_check`, `execute`, `handle_command`, `helper_stopped`, `laya_here`, `request`, `rerun_check`, `neyvia.conductor.control`, `neyvia.conductor.get`, `neyvia.conductor.list`, `neyvia.conductor.plan`.
- **Manual:** [conductor.cl](../../manuals/cl/conductor.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c2.conductor-handins`, `conductor.manual.checks-observe-goal`, `conductor.verifier.cross-checked`.
- **Dependencies:** [backend.agents_message](../backend.agents_message/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.titles](../backend.connected_sessions.titles/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.laya_host](../backend.laya_host/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.mission_timeline](../backend.mission_timeline/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.neyvia_runtime](../backend.neyvia_runtime/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.orchestration_planner](../backend.orchestration_planner/README.md), [backend.resource_admission](../backend.resource_admission/README.md), [backend.turn_brief](../backend.turn_brief/README.md), [backend.turn_loop](../backend.turn_loop/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / conductor.
- **Files:** [src/grant_agent/neyvia_conductor.py](../../src/grant_agent/neyvia_conductor.py).
