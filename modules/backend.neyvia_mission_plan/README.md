# neyvia_mission_plan

Compile a sectioned Markdown plan into dormant, independently routed tasks.

- **Public API:** `compile_plan`, `from_plan`, `parse_verdict`, `verdict_instructions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `mission-plan.acceptance.verify-all-parsed`.
- **Dependencies:** [backend.better_options](../backend.better_options/README.md), [backend.neyvia_missions](../backend.neyvia_missions/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_mission_plan.py](../../src/grant_agent/neyvia_mission_plan.py).
