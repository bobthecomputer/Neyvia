# taste_memory

Normal-use preferences and delivered facts, kept only in runtime state.

- **Public API:** `add_pick`, `comparison_usage`, `deliveries`, `digest`, `harvest`, `harvest_corrections`, `harvest_design_coach`, `harvest_options`, `harvest_outcomes`, `identity`, `kind_of`, `measured`, `metric`, `observations`, `picks`, `record_delivery`, `remember_comparison`, `state_dir`, `work_kind`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.creative_guard](../backend.creative_guard/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.learning_results](../backend.learning_results/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.taste_fewshot](../backend.taste_fewshot/README.md), [backend.taste_judge_pair](../backend.taste_judge_pair/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/taste_memory.py](../../src/grant_agent/taste_memory.py).
