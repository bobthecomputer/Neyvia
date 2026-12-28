# turn_completion_codex

Small connected-Codex lifecycle hooks for the shared completion gate.

- **Public API:** `begin`, `bind_gateway`, `finish`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [turn-loop.cl](../../manuals/cl/turn-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `turn-loop.after-turn-error-keeps-reply`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.turn_completion](../backend.turn_completion/README.md), [backend.turn_completion_journal](../backend.turn_completion_journal/README.md), [backend.version_loop](../backend.version_loop/README.md).
- **Owner:** Neyvia / turn-loop.
- **Files:** [src/grant_agent/turn_completion_codex.py](../../src/grant_agent/turn_completion_codex.py).
