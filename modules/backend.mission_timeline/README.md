# mission_timeline

Mission activity timeline: one five-stage story for any piece of work, built only from durable records.

- **Public API:** `actor`, `app_of`, `board`, `bus`, `call`, `changed`, `chat`, `conductor`, `event`, `fold`, `gate_path`, `gate_rows`, `http`, `linked_ids`, `mission`, `missions`, `night`, `nightshift_db`, `parallel`, `parallel_parts`, `parse`, `proof`, `read`, `record_gate`, `short`, `timeline`, `turn_changed`, `neyvia.mission.timeline`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `mission-timeline.correction-verified`, `mission-timeline.honest-stages`, `mission-timeline.one-id`, `mission-timeline.owner-actions`, `mission-timeline.push-and-cache`.
- **Dependencies:** [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.neyvia_conductor](../backend.neyvia_conductor/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.neyvia_parallel](../backend.neyvia_parallel/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / mission-timeline.
- **Files:** [src/grant_agent/mission_timeline.py](../../src/grant_agent/mission_timeline.py).
