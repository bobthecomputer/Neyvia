# browser_mac

What WebKit asks about a page in Neyvia's browser and the web view library leaves out (macOS): which frame of the page goes to an address, why a page did not open, and the page's own questions (`alert`, `confirm`, `prompt`).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src-tauri/src/browser_mac.rs](../../src-tauri/src/browser_mac.rs).
