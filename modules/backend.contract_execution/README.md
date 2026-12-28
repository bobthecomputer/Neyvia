# contract_execution

Low-overhead Python line execution receipts for measured contract coverage.

- **Public API:** `TraceSession`, `start`, `start_child`, `start_children`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.function-reuse`, `p22.measured-coverage`.
- **Dependencies:** [backend.contract_coverage](../backend.contract_coverage/README.md), [backend.contract_diff](../backend.contract_diff/README.md), [backend.contract_resources](../backend.contract_resources/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/contract_execution.py](../../src/grant_agent/contract_execution.py).
