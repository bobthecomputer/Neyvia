# NxProjectPreview

The page as rendered on this PC, as one picture to mark (phone over Tailscale).

- **Public API:** `BeforeAfter`, `NxProjectPreview`.
- **Manual:** [browser.cl](../../manuals/cl/browser.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `preview.compare.matched-or-missing`, `preview.point.honest-location`, `preview.proxy.bridge-and-bounds`.
- **Dependencies:** [surface.NxArtifactPane](../surface.NxArtifactPane/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxLiveSwap](../surface.NxLiveSwap/README.md), [surface.NxMarks](../surface.NxMarks/README.md), [surface.NxPageAddress](../surface.NxPageAddress/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.nxGenUi](../surface.NxGenUi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxProjectPreviewApi](../surface.nxProjectPreviewApi/README.md), [surface.nxProjectPreviewModel](../surface.nxProjectPreviewModel/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxServiceAuth](../surface.nxServiceAuth/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxProjectPreview.
- **Files:** [web/src/neyvia/next/NxProjectPreview.jsx](../../web/src/neyvia/next/NxProjectPreview.jsx).

# nxProjectPreview

Project preview beside a chat (NxProjectPreview.jsx): the real page at desktop and phone width, one toolbar, one side panel.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxProjectPreview.css](../../web/src/neyvia/next/nxProjectPreview.css).
