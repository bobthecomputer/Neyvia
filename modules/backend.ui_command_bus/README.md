# ui_command_bus

Durable backend-to-UI commands shared by the web service and model workers.

- **Public API:** `UICommandBus`, `bus_for`, `earlier_installation`, `earlier_installation_in`, `from_before_helpers`, `now`, `prunable`, `state_root`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.turn-records-per-chat`, `p22.gamedev.screen-state-persistence`, `p22.image-studio.pixel-edit-journey`, `p22.settings.preference-journey`, `p22.workspace.output-journey`, `verify.temporary-root.own-state`.
- **Dependencies:** [backend.cl.renderer_effects](../backend.cl.renderer_effects/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.database_changes](../backend.database_changes/README.md), [backend.follow_ups](../backend.follow_ups/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/ui_command_bus.py](../../src/grant_agent/ui_command_bus.py).
