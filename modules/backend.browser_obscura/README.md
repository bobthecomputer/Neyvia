# browser_obscura

Explicit non-stealth Obscura CDP process, with no Chromium fallback.

- **Public API:** `EngineMissing`, `ObscuraEngine`, `ProfileWorker`, `Timeouts`, `admission_here`, `cjk_font_dir`, `connect_owned_playwright`, `engine_present`, `local_dev_server`, `loopback_port_free`, `managed_executable`, `proof_ports`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser.action.receipt-verified`, `browser.live-picture`, `browser.release.admission`, `neyvia-core.browser-ports`.
- **Dependencies:** [backend.browser_evaluate](../backend.browser_evaluate/README.md), [backend.browser_ports](../backend.browser_ports/README.md), [backend.browser_render_assets](../backend.browser_render_assets/README.md), [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.browser_verification](../backend.browser_verification/README.md), [backend.live_browser](../backend.live_browser/README.md), [backend.live_view](../backend.live_view/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.local_pages](../backend.local_pages/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_browser_dom](../backend.neyvia_browser_dom/README.md), [backend.perception_browser](../backend.perception_browser/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/browser_obscura.py](../../src/grant_agent/browser_obscura.py).
