# NxFilePane

pane.show {kind: "file"}: open any file under Home, the workspace or a project folder, edit it and save (refused when the file changed on disk meanwhile), and see it against the last git commit, unsaved edits included.

- **Public API:** `DiffLines`, `NxFilePane`, `PaneMessage`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxAppFrame](../surface.NxAppFrame/README.md), [surface.NxArtifactPane](../surface.NxArtifactPane/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxMediaPreview](../surface.NxMediaPreview/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxPaneObserver](../surface.NxPaneObserver/README.md), [surface.NxPdfApp](../surface.NxPdfApp/README.md), [surface.nxCuaApi](../surface.nxCuaApi/README.md), [surface.nxDocsApi](../surface.nxDocsApi/README.md), [surface.nxFileDrafts](../surface.nxFileDrafts/README.md), [surface.nxFileTargets](../surface.nxFileTargets/README.md), [surface.nxKeptWords](../surface.nxKeptWords/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPaneObserve](../surface.nxPaneObserve/README.md), [surface.nxPanesApi](../surface.nxPanesApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxWorkspaceModel](../surface.nxWorkspaceModel/README.md).
- **Owner:** Neyvia / NxFilePane.
- **Files:** [web/src/neyvia/next/NxFilePane.jsx](../../web/src/neyvia/next/NxFilePane.jsx).
