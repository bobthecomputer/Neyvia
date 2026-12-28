# codex_stream

Turn one thread's live app-server notifications into connected-session events.

- **Public API:** `ThreadStream`, `now_iso`.
- **Manual:** [efficiency.cl](../../manuals/cl/efficiency.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.run.live`, `p22.sessions.codex-transcript-journal`, `usage.codex.resumed-run`.
- **Dependencies:** [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.transparency](../backend.connected_sessions.transparency/README.md), [backend.model_usage](../backend.model_usage/README.md).
- **Owner:** Neyvia / efficiency.
- **Files:** [src/grant_agent/connected_sessions/codex_stream.py](../../src/grant_agent/connected_sessions/codex_stream.py).
