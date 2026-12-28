# connected_device_bridge

Persist the backend receipt for a Live Review structured-feedback handoff.

- **Public API:** `AppSurfaceCapability`, `BridgeActionDecision`, `BridgeActionRequest`, `CommandCapability`, `ConnectedHostManifest`, `ContinuityStore`, `FileRootScope`, `GitHubAuthCapability`, `HostHealth`, `PermissionGrant`, `ToolCapability`, `bridge_to_payload`, `build_bridge_operation_receipt`, `build_connected_host_manifests`, `build_dual_path_bridge_snapshot`, `build_live_review_structured_feedback_receipt`, `continuity_dispatch`, `continuity_version`, `evaluate_bridge_action`, `load_bridge_audit_events`, `load_bridge_permission_grants`, `load_bridge_receipts`, `manual_github_bridge_actions`, `record_bridge_audit_event`, `same_request_once`, `save_bridge_permission_grants`, `upsert_bridge_permission_grant`.
- **Manual:** [cross-pc.cl](../../manuals/cl/cross-pc.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat-start.visible-failure`, `continuity.retry-once`, `continuity.single-owner`, `continuity.version`, `control.bridge-authority`, `control.bridge-feedback`, `control.bridge-grants`, `control.bridge-receipt`, `control.bridge-snapshot`.
- **Dependencies:** [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.models](../backend.models/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.neyvia_version](../backend.neyvia_version/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / cross-pc.
- **Files:** [src/grant_agent/connected_device_bridge.py](../../src/grant_agent/connected_device_bridge.py).
