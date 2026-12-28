# craft_gui

A Craft app's own window, opened on Neyvia's private agent desktop: LAYA reads it, the agent clicks what LAYA

- **Public API:** `artcraft_exe`, `artcraft_link`, `artcraft_status`, `window`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.artcraft.window`, `craft.gui.agent-desktop`.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.cua_fast](../backend.cua_fast/README.md), [backend.cua_guard](../backend.cua_guard/README.md), [backend.cua_native](../backend.cua_native/README.md), [backend.laya_glance](../backend.laya_glance/README.md), [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.program_links](../backend.program_links/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/craft_gui.py](../../src/grant_agent/craft_gui.py).
