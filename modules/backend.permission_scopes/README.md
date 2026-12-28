# permission_scopes

Editable permission proposals, owner grants and fresh dispatch enforcement.

- **Public API:** `approval_refusal`, `attach`, `change`, `current`, `device_refusal`, `follow_folder`, `gateway_check`, `host_model`, `host_run`, `in_force`, `limits_lost`, `model_call`, `network_opener`, `network_request`, `owner_command`, `project_key`, `propose`, `refusal`, `require_supported_runtime`, `resource_context`, `snapshot`, `subject_key`, `neyvia.maturity.status`, `neyvia.permissions.check`, `neyvia.permissions.propose`, `neyvia.permissions.status`.
- **Manual:** [control-guards.cl](../../manuals/cl/control-guards.cl), [intent.cl](../../manuals/cl/intent.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl), [settings.cl](../../manuals/cl/settings.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `packs.grant-time`.
- **Dependencies:** [backend.agent_maturity](../backend.agent_maturity/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.durability](../backend.durability/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.outgoing](../backend.outgoing/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.tool_doors](../backend.tool_doors/README.md).
- **Owner:** Neyvia / control-guards.
- **Files:** [src/grant_agent/permission_scopes.py](../../src/grant_agent/permission_scopes.py).
