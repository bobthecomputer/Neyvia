# engine

Gate, grounded prediction, one continuation, and next-human-message calibration.

- **Public API:** `Capture`, `check`, `continuation`, `grade_next`, `pattern_cl`, `predict`, `quoted_span`, `risk_gate`, `unfinished`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.opencode_coach](../backend.opencode_coach/README.md), [backend.second_look.models](../backend.second_look.models/README.md), [backend.second_look.receipts](../backend.second_look.receipts/README.md), [backend.second_look.store](../backend.second_look.store/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/second_look/engine.py](../../src/grant_agent/second_look/engine.py).
