# browser_drive

Browser adapter for the shared LAYA loop and observed agent actions.

- **Public API:** `TabDriver`, `begin`, `finish_pending`, `finish_watch`, `leave`, `publish`, `state`, `step`, `watch_model`, `watch_request`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser-drive.fresh`, `browser-drive.watch`, `laya-drive.exact`, `laya-drive.postcheck`.
- **Dependencies:** [backend.browser_retention](../backend.browser_retention/README.md), [backend.browser_site_manuals](../backend.browser_site_manuals/README.md), [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.browser_task](../backend.browser_task/README.md), [backend.laya_drive](../backend.laya_drive/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/browser_drive.py](../../src/grant_agent/browser_drive.py).
