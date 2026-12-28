# live_browser

Live view of an agent's Obscura tab: the owner watches the page at the engine's frame rate and steers it himself.

- **Public API:** `close_live`, `key_for`, `open_live`, `watch`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser.live-picture`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.browser_obscura](../backend.browser_obscura/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/live_browser.py](../../src/grant_agent/live_browser.py).
