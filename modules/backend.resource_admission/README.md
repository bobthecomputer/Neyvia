# resource_admission

Shared host admission, retained wait budgets and priority for dictation.

- **Public API:** `ProcessAdmission`, `ResourceAdmission`, `ResourceLease`, `caller_leads`, `caller_priority`, `chat_titles`, `dictation_priority`, `effective_limits`, `holds_others_up`, `host_lock`, `inherited_resource`, `lead_chats`, `machine_root`, `release_run`, `run_agent`, `sweep_runs`, `useful_wait`, `waiting_for`, `waits_for`, `works_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat-start.dictation-first`, `chat-start.owner-first`, `chat-start.release`, `chat-start.start-watchdog`, `efficiency.machine.admission`, `nightshift-loop.machine.admission`, `nightshift.machine.admission`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.harness_mod_sessions](../backend.harness_mod_sessions/README.md), [backend.native_resource_profiles](../backend.native_resource_profiles/README.md), [backend.nightshift_resources](../backend.nightshift_resources/README.md), [backend.orchestration_planner](../backend.orchestration_planner/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/resource_admission.py](../../src/grant_agent/resource_admission.py).
