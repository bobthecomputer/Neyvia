# proofs_usage

Pure cases for the Usage endpoint contracts: no live scan, process or network. Fixture rollouts, sign-in files and a

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `usage.billing.read-sign-in`, `usage.codex.per-response`, `usage.endpoint.shape`, `usage.native.per-request`, `usage.native.unknown-cache`, `usage.opencode.go-windows`, `usage.opencode.reported-cost`, `usage.plan.api-equivalent-only`, `usage.plan.never-billed`, `usage.price.per-request`.
- **Dependencies:** [backend.contract_gate](../backend.contract_gate/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.usage_report](../backend.usage_report/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_usage.py](../../src/grant_agent/proofs_usage.py).
