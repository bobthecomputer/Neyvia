# nightshift_review

Advisory reading of worker reports. Classification never observes or verifies the outcome.

- **Public API:** `attach`, `context`, `evidence`, `presort`, `report`, `store`, `verdict`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.completion.observed-only`, `nightshift.loop.review-laya-verdict`, `suggest.completion.laya-presort`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.nightshift_recap](../backend.nightshift_recap/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_review.py](../../src/grant_agent/nightshift_review.py).
