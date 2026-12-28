# design_coach

Outside eyes on interface work, using measured defects and live pairwise taste.

- **Public API:** `Coach`, `assess`, `assess_preview`, `brief`, `calibrate`, `compare`, `continuation`, `critic`, `direction`, `enabled`, `for_neyvia`, `is_ui_task`, `issues`, `main`, `presented_pages`, `record_pair`, `reference_screens`, `review_gate`, `settings`, `snapshot`, `trust`, `with_brief`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c8.design.reference-loop`, `design-coach.brief-from-manual`, `design-coach.calibration`, `design-coach.keep-best`, `design-coach.review-loop`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.creative_guard](../backend.creative_guard/README.md), [backend.neyvia_design_taste](../backend.neyvia_design_taste/README.md), [backend.neyvia_ecosystem](../backend.neyvia_ecosystem/README.md), [backend.opencode_page_check](../backend.opencode_page_check/README.md), [backend.project_preview](../backend.project_preview/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.taste_judge_pair](../backend.taste_judge_pair/README.md), [backend.taste_memory](../backend.taste_memory/README.md), [backend.ui_census](../backend.ui_census/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/design_coach.py](../../src/grant_agent/design_coach.py).
