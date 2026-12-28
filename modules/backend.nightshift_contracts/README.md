# nightshift_contracts

CL contracts as Night Shift's completion evidence: a repair counts as done only when the named contracts pass.

- **Public API:** `areas`, `baseline`, `checkout_for`, `contract_rows`, `run_area`, `validate`, `verify`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.contracts-evidence`.
- **Dependencies:** [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_contracts.py](../../src/grant_agent/nightshift_contracts.py).
