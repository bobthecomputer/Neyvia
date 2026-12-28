# ui_visibility

What the owner renderer actually shows, joined to tool feedback.

- **Public API:** `check_feedback`, `feedback`, `invoke`, `join`, `join_mcp`, `join_rpc_error`, `native_prose_feedback`, `observe`, `prose_question`, `record_prose`, `record_prose_classification`, `report_state`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `ui.visibility.agents`, `ui.visibility.browser`, `ui.visibility.freshness`, `ui.visibility.line`.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.proofs_e_host](../backend.proofs_e_host/README.md), [backend.result_stamp](../backend.result_stamp/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/ui_visibility.py](../../src/grant_agent/ui_visibility.py).
