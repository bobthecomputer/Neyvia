# NxLivePreview

Live output beside a chat (pane kind "live", target = chat id): only what is happening now.

- **Public API:** `NxLivePreview`.
- **Manual:** [browser.cl](../../manuals/cl/browser.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.run.live`, `preview.proxy.bridge-and-bounds`.
- **Dependencies:** [surface.NxArtifactPane](../surface.NxArtifactPane/README.md), [surface.NxCrewPanel](../surface.NxCrewPanel/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxFilePane](../surface.NxFilePane/README.md), [surface.NxLiveSwap](../surface.NxLiveSwap/README.md), [surface.NxMedia](../surface.NxMedia/README.md), [surface.NxProjectPreview](../surface.NxProjectPreview/README.md), [surface.NxReading](../surface.NxReading/README.md), [surface.NxSideLine](../surface.NxSideLine/README.md), [surface.nxCommandText](../surface.nxCommandText/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxProjectPreviewModel](../surface.nxProjectPreviewModel/README.md), [surface.nxRunViewApi](../surface.nxRunViewApi/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxTransparencyModel](../surface.nxTransparencyModel/README.md).
- **Owner:** Neyvia / NxLivePreview.
- **Files:** [web/src/neyvia/next/NxLivePreview.jsx](../../web/src/neyvia/next/NxLivePreview.jsx).

# nxLivePreview

Live output pane (NxLivePreview.jsx): a terminal that streams, a live server, a fresh frame, the crew's steps.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxLivePreview.css](../../web/src/neyvia/next/nxLivePreview.css).
