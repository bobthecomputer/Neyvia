# runtime_diagnostics

Observed execution facts, without inferring a policy owner from error text.

- **Public API:** `completion_evidence`, `context_observation`, `failure_record`, `said`, `summarize_receipts`, `waiting_words`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.proof_capsules](../backend.proof_capsules/README.md), [backend.tool_receipts](../backend.tool_receipts/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtime_diagnostics.py](../../src/grant_agent/runtime_diagnostics.py).
