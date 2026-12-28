# n6_assets_service

Disposable fixture service for the asset audit (proof/n6-cloud/assets): production HTTP, broker and UI with

- **Public API:** `Rows`, `cache`, `content`, `context`, `iso`, `record`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.proofs_local_session_fixture](../backend.proofs_local_session_fixture/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/n6_assets_service.py](../../scripts/n6_assets_service.py).
