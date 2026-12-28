# cua_fast

Deadline-bounded native CUA. COM objects never leave their owning MTA lane.

- **Public API:** `DeadlineLane`, `FastClient`, `MsaaBackend`, `UiaBackend`, `UndispatchedTimeout`, `Win32`, `physical_pixels`, `protected`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.gui.agent-desktop`.
- **Dependencies:** [backend.cua_guard](../backend.cua_guard/README.md), [backend.cua_live_frames](../backend.cua_live_frames/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/cua_fast.py](../../src/grant_agent/cua_fast.py).
