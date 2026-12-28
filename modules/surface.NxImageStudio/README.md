# NxImageStudio

Image Studio (Studio suite): say what the picture should show, and change it until it is right.

- **Public API:** `NxImageStudio`.
- **Manual:** [image-studio.cl](../../manuals/cl/image-studio.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.studio.cancel-keeps-candidate`.
- **Dependencies:** [surface.NxAppFrame](../surface.NxAppFrame/README.md), [surface.NxComposerPlus](../surface.NxComposerPlus/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxLiveSwap](../surface.NxLiveSwap/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxBus](../surface.nxBus/README.md), [surface.nxComposerModel](../surface.nxComposerModel/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxNewDraft](../surface.nxNewDraft/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPictureFiles](../surface.nxPictureFiles/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxImageStudio.
- **Files:** [web/src/neyvia/next/NxImageStudio.jsx](../../web/src/neyvia/next/NxImageStudio.jsx).

# nxImageStudio

Image Studio: your pictures on the left, the open one in the darkroom, one box under it, and a form beside it for game art and 3D.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxImageStudio.css](../../web/src/neyvia/next/nxImageStudio.css).
