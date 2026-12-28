# neyvia_intent_plan

Model-authored intent plans; validation and publication make no provider call.

- **Public API:** `claude_context_note`, `claude_turn_args`, `codex_thread_params`, `codex_tools_note`, `intent_instructions`, `native_plan_tool`, `needs_checklist`, `open_plan_steps`, `publish_plan`, `turn_note`, `unticked_notice`, `validate_plan`.
- **Manual:** [connections.cl](../../manuals/cl/connections.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.chat.tools-reachable`, `harness.gateway-fast-path`, `proofs-c.intent.multi-ask-note`, `proofs-c.intent.task-tools`.
- **Dependencies:** [backend.better_options](../backend.better_options/README.md), [backend.cl.goals](../backend.cl.goals/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.connected_sessions.plan](../backend.connected_sessions.plan/README.md), [backend.intent_brief](../backend.intent_brief/README.md), [backend.mission_timeline](../backend.mission_timeline/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_awareness](../backend.neyvia_awareness/README.md), [backend.neyvia_missions](../backend.neyvia_missions/README.md), [backend.paul_manual](../backend.paul_manual/README.md), [backend.proofs_c_intent](../backend.proofs_c_intent/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / connections.
- **Files:** [src/grant_agent/neyvia_intent_plan.py](../../src/grant_agent/neyvia_intent_plan.py).
