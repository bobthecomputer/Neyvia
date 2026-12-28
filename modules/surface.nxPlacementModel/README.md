# nxPlacementModel

Where an app or pane lives on screen (Paul: "the 3D and all the apps must be usable from the side, or full screen, or in other places if the user moves them, or in a little bubble").

- **Public API:** `MAX_BUBBLES`, `PLACEMENTS`, `PLACEMENT_LABELS`, `closeWindow`, `dropZone`, `findWindow`, `mainDesc`, `moveBubble`, `normalizePrefs`, `openWindow`, `orderWithPanel`, `peekBubble`, `placeWindow`, `prefKey`, `rememberPlacement`, `restoreWindow`, `syncStage`, `windowAt`, `windowKey`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `placement.closeWindow`, `placement.dropZone`, `placement.moveBubble`, `placement.normalizePrefs`, `placement.openWindow`, `placement.orderWithPanel`, `placement.peekBubble`, `placement.placeWindow`, `placement.rememberPlacement`, `placement.restoreWindow`, `placement.syncStage`, `placement.windowKey`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxPlacementModel.
- **Files:** [web/src/neyvia/next/nxPlacementModel.js](../../web/src/neyvia/next/nxPlacementModel.js).
