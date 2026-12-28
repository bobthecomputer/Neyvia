# harness_history

Read-only projections of public CLI transcript formats, never auth/config stores.

- **Public API:** `history_note`, `list_sessions`, `read_session`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.harness.catalog-sources`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/harness_history.py](../../src/grant_agent/connected_sessions/harness_history.py).
