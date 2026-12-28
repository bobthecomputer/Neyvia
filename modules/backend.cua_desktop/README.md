# cua_desktop

Private desktop and previsibility-contained fallback; never switches input.

- **Public API:** `AgentDesktop`, `DesktopIsolationError`, `DesktopProcess`, `keep_painting_args`, `keep_painting_env`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.artcraft.window`, `craft.gui.agent-desktop`, `cursor.driver-isolation`.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [backend.craft_gui](../backend.craft_gui/README.md), [backend.cua_bureau](../backend.cua_bureau/README.md), [backend.cua_parked](../backend.cua_parked/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/cua_desktop.py](../../src/grant_agent/cua_desktop.py).
