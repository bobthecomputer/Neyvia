# ui_observer

Browser-first UI observation adapters (Playwright a11y preferred; CDP AX fallback).

- **Public API:** `ReusableBrowserRuntime`, `UiObserver`, `flatten_cdp_ax_tree`, `flatten_playwright_ax`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sv.ui.ax-normalization`.
- **Dependencies:** [backend.installed_browser](../backend.installed_browser/README.md), [backend.proofs_e_sv](../backend.proofs_e_sv/README.md), [backend.ui_graph](../backend.ui_graph/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/ui_observer.py](../../src/grant_agent/ui_observer.py).
