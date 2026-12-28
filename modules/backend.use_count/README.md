# use_count

Count delivered facts that later appear in actions; no model judgement.

- **Public API:** `anchors`, `consume`, `current`, `cut_order`, `database`, `fact_lines`, `finished`, `hand`, `normalize`, `observe_event`, `rendered_result`, `report`, `start_turn`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/use_count.py](../../src/grant_agent/use_count.py).
