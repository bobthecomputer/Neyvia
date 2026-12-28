# nightshift_initiative

Initiative: Night Shift notices failed, stuck or long-waiting work and proposes the next step. It never runs it.

- **Public API:** `approve`, `arm`, `chat_problem`, `chat_runs`, `chat_stuck_seconds`, `chat_wait_seconds`, `chats_on`, `continue_chat`, `dismiss`, `enabled`, `for_chat`, `initialize`, `latest_measurement`, `measure`, `measure_due`, `outcomes`, `proposals`, `request`, `scan`, `scan_chats`, `tick`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c5.daily.loop`, `nightshift.org.initiative`, `nightshift.org.initiative-chats`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.danger_access](../backend.danger_access/README.md), [backend.evolver_cycle](../backend.evolver_cycle/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_resources](../backend.nightshift_resources/README.md), [backend.rsi_policy](../backend.rsi_policy/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_initiative.py](../../src/grant_agent/nightshift_initiative.py).
