# proofs_manage

Contracts for "managing everything is simple" (plan 37): What's running › Switched on lists everything Neyvia keeps on,

- **Public API:** `check_list`, `check_model`, `check_remove`, `check_rsi`, `check_stop`, `check_switch`, `checked`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manage.remove.until-new-activity`, `manage.rsi.keep-or-decline`, `manage.stop.computer-use-and-hill-climbing`, `manage.switch.owner-only`, `manage.switched-on.model`, `manage.switched-on.plain-controls`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_overview](../backend.agents_overview/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.follow_ups](../backend.follow_ups/README.md), [backend.neyvia_autopilot](../backend.neyvia_autopilot/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.neyvia_evolver](../backend.neyvia_evolver/README.md), [backend.neyvia_nightshift](../backend.neyvia_nightshift/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_recap](../backend.nightshift_recap/README.md), [backend.proofs_local_session_fixture](../backend.proofs_local_session_fixture/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_manage.py](../../src/grant_agent/proofs_manage.py).
