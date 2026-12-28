# runtime_lane_cycle

``workspace_checked``: the caller has decided that this folder may be worked in; otherwise it must lie in ``root``.

- **Public API:** `build_lane_prompt`, `normalize_lane_routes`, `run_runtime_lane_cycle`, `runtime_lane_cycle_receipt_path`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `d.runtime.lane.aliases`.
- **Dependencies:** [backend.models](../backend.models/README.md), [backend.proofs_d_runtime](../backend.proofs_d_runtime/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtime_lane_cycle.py](../../src/grant_agent/runtime_lane_cycle.py).
