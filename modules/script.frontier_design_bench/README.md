# frontier_design_bench

Run one inexpensive, resumable blind design round through the linked Neyvia pack.

- **Public API:** `Host`, `ballot_prompt`, `build`, `build_all`, `freeze`, `helper`, `host`, `journey_steps`, `prepare`, `read`, `run`, `save`, `site_digest`, `stage_ballot`, `vote`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `design-taste.look.journey`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.design_references](../backend.design_references/README.md), [backend.resource_admission](../backend.resource_admission/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/frontier_design_bench.py](../../scripts/frontier_design_bench.py).
