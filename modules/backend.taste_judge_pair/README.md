# taste_judge_pair

One live pairwise taste entry point, proven separately for each medium.

- **Public API:** `judge`, `proven`, `validation`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `art-direction.intent-proven-or-silent`, `creativity.intent-proven-or-silent`, `design.intent-proven-or-silent`, `options-engine.intent-proven-or-silent`, `options-judges.intent-proven-or-silent`, `taste-harness.intent-proven-or-silent`, `taste.intent-proven-or-silent`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.creative_guard](../backend.creative_guard/README.md), [backend.design_coach](../backend.design_coach/README.md), [backend.taste_fewshot](../backend.taste_fewshot/README.md), [backend.taste_judge](../backend.taste_judge/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/taste_judge_pair.py](../../src/grant_agent/taste_judge_pair.py).
