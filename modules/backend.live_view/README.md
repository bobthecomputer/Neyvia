# live_view

Live view: the owner watches and steers something that runs hidden on the agent desktop, at 60 frames a second.

- **Public API:** `LiveError`, `Relay`, `SocketSource`, `adopt`, `clean_event`, `close`, `command`, `get`, `offer`, `offer_target`, `open_keys`, `open_socket`, `save_recording`, `stream`, `token`, `neyvia.live.offer`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser.live-picture`, `chat.play.live-strip`.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.playable_build](../backend.playable_build/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/live_view.py](../../src/grant_agent/live_view.py).
