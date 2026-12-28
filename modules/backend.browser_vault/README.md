# browser_vault

OS-protected profile passwords; agents receive handles, never secret values.

- **Public API:** `auto_sign_in`, `delivery`, `origin`, `request`, `verify`, `wait_action`, `neyvia.browser.vault.fill`, `neyvia.browser.vault.list`, `neyvia.browser.vault.verify`.
- **Manual:** [browser.cl](../../manuals/cl/browser.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser-vault.protected-boundary`.
- **Dependencies:** [backend.browser_site_manuals](../backend.browser_site_manuals/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md).
- **Owner:** Neyvia / browser.
- **Files:** [src/grant_agent/browser_vault.py](../../src/grant_agent/browser_vault.py).
