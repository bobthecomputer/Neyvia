# imagePlaygroundEdits

Image Studio revisions: per-layer adjustments, the edit snapshots undo/redo walks, and the one compositor the canvas export and the provider snapshot share, so what is exported is what the canvas shows.

- **Public API:** `ADJUSTMENTS`, `EXPORT_FORMATS`, `EXPORT_SCALES`, `adjustPatch`, `editableSnapshot`, `exportFileName`, `fitLayerBox`, `isAdjusted`, `layerAdjust`, `layerFilter`, `layerImageStyle`, `resetAdjustPatch`, `restoreEditable`, `sameEdit`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / imagePlaygroundEdits.
- **Files:** [web/src/neyvia/imagePlaygroundEdits.js](../../web/src/neyvia/imagePlaygroundEdits.js).
