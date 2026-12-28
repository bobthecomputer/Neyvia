# nightshift_resume

Night Shift keeps going through "model is at capacity": the same session is resumed later, never abandoned.

- **Public API:** `blocked_until`, `capacity_error`, `clear`, `delay_seconds`, `hold`, `resume_run`, `retries`, `retries_of`, `schedule`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift.cl](../../manuals/cl/nightshift.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `autonomy.mode.launch`, `capacity.total-budget`, `nightshift.loop.capacity-budget`, `nightshift.loop.capacity-resume`.
- **Dependencies:** [backend.autonomous_policy](../backend.autonomous_policy/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.connected_sessions.titles](../backend.connected_sessions.titles/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift.
- **Files:** [src/grant_agent/nightshift_resume.py](../../src/grant_agent/nightshift_resume.py).
