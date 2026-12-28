# rea_javascript

Static JavaScript / Electron application graph: modules, import edges, Electron boundaries (windows, preload, IPC, contextBridge), native add-ons, routes.

- **Public API:** `Source`, `analyze_application`, `collect_sources`, `trace_feature`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.javascript.graph`.
- **Dependencies:** [backend.rea_formats](../backend.rea_formats/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/rea_javascript.py](../../src/grant_agent/rea_javascript.py).
