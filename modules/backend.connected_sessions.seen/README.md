# seen

Per-session "last seen" markers, so the session list can show an unread dot.

- **Public API:** `SeenStore`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sessions.broker.unread`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/seen.py](../../src/grant_agent/connected_sessions/seen.py).
