# live_app

Live view of an app window on the hidden agent desktop: its own picture up to 60 a second, the owner's input back.

- **Public API:** `AppLive`, `agent_key`, `open_live`, `press_key`, `start_live`, `type_text`, `typed_key`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cua_live_frames](../backend.cua_live_frames/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/live_app.py](../../src/grant_agent/live_app.py).
