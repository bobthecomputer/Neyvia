# NxOutputs

pane.show {kind: "outputs"} (plan 15 T8): every output an agent or Paul published, of every kind, from the durable registry (artifact.list), not from whatever chat text happens to be on screen.

- **Public API:** `NxOutputs`, `OutputPreview`.
- **Manual:** [media-review.cl](../../manuals/cl/media-review.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [outputs.cl](../../manuals/cl/outputs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `media-review.play`, `outputs.rendered-scratch-artifact-journey`.
- **Dependencies:** [surface.NeyviaMessageBody](../surface.NeyviaMessageBody/README.md), [surface.NxAppFrame](../surface.NxAppFrame/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxFilePane](../surface.NxFilePane/README.md), [surface.NxMediaPreview](../surface.NxMediaPreview/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxPaneObserver](../surface.NxPaneObserver/README.md), [surface.NxPdfApp](../surface.NxPdfApp/README.md), [surface.NxSaveHere](../surface.NxSaveHere/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.nxDocsApi](../surface.nxDocsApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxOutputsApi](../surface.nxOutputsApi/README.md), [surface.nxPanesApi](../surface.nxPanesApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxWhen](../surface.nxWhen/README.md).
- **Owner:** Neyvia / NxOutputs.
- **Files:** [web/src/neyvia/next/NxOutputs.jsx](../../web/src/neyvia/next/NxOutputs.jsx).

# nxOutputs

Outputs panel and the perception view (plan 15 T8, T18).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxOutputs.css](../../web/src/neyvia/next/nxOutputs.css).
