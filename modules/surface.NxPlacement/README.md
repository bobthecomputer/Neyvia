# NxPlacement

A placeholder in the layout; the window placed there is drawn over it.

- **Public API:** `CHAT_TABS`, `NxSurfaces`, `SurfaceSlot`, `bubblePoint`, `peekRect`, `windowIcon`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.panels`.
- **Dependencies:** [surface.NxPanelAppTabs](../surface.NxPanelAppTabs/README.md), [surface.NxStage](../surface.NxStage/README.md), [surface.nxAppSkinModel](../surface.nxAppSkinModel/README.md), [surface.nxApps](../surface.nxApps/README.md), [surface.nxComments](../surface.NxComments/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPlacementModel](../surface.nxPlacementModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSun](../surface.nxSun/README.md), [surface.nxSurfaceSize](../surface.nxSurfaceSize/README.md).
- **Owner:** Neyvia / NxPlacement.
- **Files:** [web/src/neyvia/next/NxPlacement.jsx](../../web/src/neyvia/next/NxPlacement.jsx).

# nxPlacement

Placement (NxPlacement): every app or pane is one window, drawn in one layer over its slot.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.panels`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / design.
- **Files:** [web/src/neyvia/next/nxPlacement.css](../../web/src/neyvia/next/nxPlacement.css).
