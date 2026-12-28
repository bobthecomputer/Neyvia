# app_desks

The integrated app screens (Unity, Roblox, Security, Decompiling): what is on this PC, what is running and what the

- **Public API:** `act`, `call`, `decompile_status`, `desk`, `jobs`, `picture`, `remember`, `report_state`, `roblox_places`, `roblox_status`, `running_rows`, `security_status`, `seen`, `serve_picture`, `start_job`, `stop_job`, `unity_projects`, `unity_status`, `workspace`, `neyvia.decompile.judge`, `neyvia.decompile.status`, `neyvia.roblox.judge`, `neyvia.roblox.status`, `neyvia.security.judge`, `neyvia.security.status`.
- **Manual:** [decompile.cl](../../manuals/cl/decompile.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [roblox.cl](../../manuals/cl/roblox.cl), [security.cl](../../manuals/cl/security.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.app_judges](../backend.app_judges/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_forge](../backend.neyvia_forge/README.md), [backend.neyvia_gamedev](../backend.neyvia_gamedev/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md), [backend.neyvia_redteam](../backend.neyvia_redteam/README.md), [backend.neyvia_unity](../backend.neyvia_unity/README.md), [backend.roblox_run](../backend.roblox_run/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / decompile.
- **Files:** [src/grant_agent/app_desks.py](../../src/grant_agent/app_desks.py).
