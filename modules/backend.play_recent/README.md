# play_recent

The play card's "last run" strip: a few seconds of the most recent run of a chat's build, played back on the card.

- **Public API:** `recording_dir`, `serve`, `stream`, `summary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.play.live-strip`.
- **Dependencies:** [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.live_view](../backend.live_view/README.md), [backend.playable_build](../backend.playable_build/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/play_recent.py](../../src/grant_agent/play_recent.py).
