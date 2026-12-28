# perception_surface

Compact local observations and actions on an owned HDESK window or an agent-side tab.

- **Public API:** `Browser`, `Native`, `call`, `encode`, `handle`, `local_objects`, `render`, `text_change`, `view`, `neyvia.perception.act`, `neyvia.perception.surface`, `neyvia.perception.until`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [perception.cl](../../manuals/cl/perception.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `perception.private-control.delta`.
- **Dependencies:** [backend.cua_adaptation](../backend.cua_adaptation/README.md), [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.window_delta](../backend.window_delta/README.md).
- **Owner:** Neyvia / perception.
- **Files:** [src/grant_agent/perception_surface.py](../../src/grant_agent/perception_surface.py).
