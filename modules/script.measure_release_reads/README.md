# measure_release_reads

Compare full and window startup reads on the same read-only UI database snapshot.

- **Public API:** `measure`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/measure_release_reads.py](../../scripts/measure_release_reads.py).
