# chat_work_recovery

Private, fail-closed plan recovery binding; the saved plan remains authoritative.

- **Public API:** `approval_payload`, `assert_plan_fence`, `check_claim_contract`, `continuation_scope`, `dispatch_record`, `dispatch_successor`, `extend_lineage_locked`, `initialize_successor_gateway`, `invalidate_owner_pause_locked`, `owner_control_scope`, `owner_pause_blocks_admission`, `owner_pause_blocks_run`, `pending_owner_pause_locked`, `pending_successor_locked`, `pin_successor_authority`, `plan_control_fence`, `record_owner_pause_locked`, `record_pause_cancellation_locked`, `require_owner_resume_locked`, `reserve_continuation_locked`, `restore_bound_successor`, `restore_successor`, `resume_paused_locked`, `scope_for_dispatch`, `stop_owned_lineage`, `validate_approval`, `validate_scope_locked`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `recovery.one-canonical-claim`, `recovery.protected-successor`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.action_receipts](../backend.action_receipts/README.md), [backend.agent_call_binding](../backend.agent_call_binding/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.chat_work_quiescence](../backend.chat_work_quiescence/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.cl.continuation_state](../backend.cl.continuation_state/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_agent_ingress](../backend.neyvia_agent_ingress/README.md), [backend.neyvia_sidebar_cleanup](../backend.neyvia_sidebar_cleanup/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_work_recovery.py](../../src/grant_agent/chat_work_recovery.py).
