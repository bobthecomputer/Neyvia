# view_sides

Engine side and user side: one model for the Browser and Preview (plan 41 lane L4).

- **Public API:** `agent_name`, `pending_moves`, `preview_show_user`, `show_user`, `side_of`, `take_back`, `neyvia.preview.show_user`.
- **Manual:** [browser.cl](../../manuals/cl/browser.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.chat_projects](../backend.chat_projects/README.md), [backend.cl.renderer_effects](../backend.cl.renderer_effects/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / browser.
- **Files:** [src/grant_agent/view_sides.py](../../src/grant_agent/view_sides.py).
