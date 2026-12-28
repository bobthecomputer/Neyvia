# design_coach_ab

Same model, with and without Neyvia: redesign Neyvia's own UI, then judge blind.

- **Public API:** `Service`, `arm_screens`, `judge`, `main`, `prepare`, `record_judged`, `record_verdicts`, `run_arm`, `run_bare`, `run_best2`, `run_neyvia`, `scrub`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `design-coach.ab-blind`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.opencode_page_check](../backend.opencode_page_check/README.md), [backend.ui_census](../backend.ui_census/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/design_coach_ab.py](../../scripts/design_coach_ab.py).
