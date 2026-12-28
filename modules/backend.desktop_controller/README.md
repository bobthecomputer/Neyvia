# desktop_controller

Durable, bounded request queue for controlling the local Neyvia desktop.

- **Public API:** `controller_status`, `desktop_complete`, `desktop_poll`, `submit_controller_request`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/desktop_controller.py](../../src/grant_agent/desktop_controller.py).
