# proofs_control_guards

Focused executable CL contracts for reading freshness and live-change preservation.

- **Public API:** `require`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.apply-keeps-live-changes`, `control.reading-freshness`.
- **Dependencies:** [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.connected_sessions.plan_limits](../backend.connected_sessions.plan_limits/README.md), [backend.live_change_guard](../backend.live_change_guard/README.md), [backend.reading_freshness](../backend.reading_freshness/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_control_guards.py](../../src/grant_agent/proofs_control_guards.py).
