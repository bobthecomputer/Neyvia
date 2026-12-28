# connected_story_summary

The Story recap (one lead line, then changed / proof / still open / waiting on you), every line cited back to the

- **Public API:** `SummaryRejected`, `context`, `explain`, `no_model`, `present`, `summary`, `validate`, `validate_recap`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.summary.appears-or-says-why`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.autopilot_model](../backend.autopilot_model/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_story](../backend.connected_story/README.md), [backend.durability](../backend.durability/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.plain_reports](../backend.plain_reports/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/connected_story_summary.py](../../src/grant_agent/connected_story_summary.py).
