# nxDesktopEvents

The desktop app's tray can ask the page to show a pane: "Open Night Shift" sends { kind: "mission", target: "nightshift" }.

- **Public API:** `listenDesktopPanes`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md).
- **Owner:** Neyvia / nxDesktopEvents.
- **Files:** [web/src/neyvia/next/nxDesktopEvents.js](../../web/src/neyvia/next/nxDesktopEvents.js).
