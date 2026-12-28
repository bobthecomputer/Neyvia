# live_change_guard

Hash-bound preflight for worktree-to-live promotions. Never writes live state.

- **Public API:** `annotate`, `digest`, `preview`, `protected`, `stop_message`, `verify_unchanged`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.apply-keeps-live-changes`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.reading_freshness](../backend.reading_freshness/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/live_change_guard.py](../../src/grant_agent/live_change_guard.py).
