# agent_host_requests

Durable accounting of authenticated bound-host request execution.

- **Public API:** `begin`, `check_history_contract`, `correlate`, `finish`, `inventory`, `lineage_status`, `prepare_empty`, `request_digest`, `status`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `recovery.complete-host-history`.
- **Dependencies:** [backend.durability](../backend.durability/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agent_host_requests.py](../../src/grant_agent/agent_host_requests.py).
