# agents_overview_sources

Read orchestration owners into the shared graph without activating workers.

- **Public API:** `orchestration`, `session_subagents`.
- **Manual:** [manage.cl](../../manuals/cl/manage.cl), [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `agents.running-now`, `agents.running-routines`, `manage.stop.computer-use-and-hill-climbing`, `track2.helper-plan-finishes`.
- **Dependencies:** [backend.agents_overview](../backend.agents_overview/README.md), [backend.agents_overview_work](../backend.agents_overview_work/README.md), [backend.app_desks](../backend.app_desks/README.md), [backend.claude_code_activity](../backend.claude_code_activity/README.md), [backend.connected_run_view](../backend.connected_run_view/README.md), [backend.connected_sessions.dashboard](../backend.connected_sessions.dashboard/README.md), [backend.neyvia_autopilot](../backend.neyvia_autopilot/README.md), [backend.neyvia_conductor](../backend.neyvia_conductor/README.md), [backend.neyvia_time_tools](../backend.neyvia_time_tools/README.md), [backend.neyvia_workflows](../backend.neyvia_workflows/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / manage.
- **Files:** [src/grant_agent/agents_overview_sources.py](../../src/grant_agent/agents_overview_sources.py).
