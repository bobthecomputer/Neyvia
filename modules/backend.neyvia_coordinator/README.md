# neyvia_coordinator

Bridges durable tasks to background cluster jobs without model polling.

- **Public API:** `NeyviaCoordinator`, `start_coordinator_loop`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.cluster](../backend.cluster/README.md), [backend.crashproof](../backend.crashproof/README.md), [backend.database_changes](../backend.database_changes/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_coordinator.py](../../src/grant_agent/neyvia_coordinator.py).
