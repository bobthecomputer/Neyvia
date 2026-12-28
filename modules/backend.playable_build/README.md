# playable_build

Play this build: a chat's folder says which build its owner can play now, and the side panel plays it.

- **Public API:** `ObserverUnavailable`, `PlayError`, `build_hash`, `command`, `live_input`, `live_switch`, `load`, `observe_behavior`, `offer`, `start`, `view`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.play.behavior`, `chat.play.behavior-rejection`, `chat.play.check-types`, `chat.play.live-strip`, `chat.play.receipt`, `chat.play.run`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_run_view](../backend.connected_run_view/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.play_recent](../backend.play_recent/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/playable_build.py](../../src/grant_agent/playable_build.py).
