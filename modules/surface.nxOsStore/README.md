# nxOsStore

Shell state around the chats: density, what fills the stage (an app or a pane, with the chat docked beside it), the launcher, notices, Night Shift and indicator readings.

- **Public API:** `DENSITIES`, `PANE_KINDS`, `applyPrefs`, `applyReplayedUiActions`, `applyUiAction`, `chatBeside`, `getLookVersions`, `getOs`, `holdSettingsLook`, `initialOsState`, `os`, `reduceUiAction`, `seedFromSnapshot`, `settingsWindows`, `subscribeOs`, `useOs`, `withOverrides`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl), [sidebar.cl](../../manuals/cl/sidebar.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `notify.toasts`, `proofs-e.shell.initial`, `proofs-e.shell.overrides`, `proofs-e.shell.reducer`, `sidebar.question.detached`, `transparency.persistence`, `transparency.transition`, `workflow.panel.in-chat`.
- **Dependencies:** [surface.neyviaPresentationContracts](../surface.neyviaPresentationContracts/README.md), [surface.nxChatPresentation](../surface.nxChatPresentation/README.md), [surface.nxLayoutModel](../surface.nxLayoutModel/README.md), [surface.nxLookModel](../surface.nxLookModel/README.md), [surface.nxMorph](../surface.nxMorph/README.md), [surface.nxPaneObserve](../surface.nxPaneObserve/README.md), [surface.nxPlacementModel](../surface.nxPlacementModel/README.md), [surface.nxProofsEShellContracts](../surface.nxProofsEShellContracts/README.md), [surface.nxSidebarModel](../surface.nxSidebarModel/README.md), [surface.nxStageModel](../surface.nxStageModel/README.md), [surface.nxThemeRegistry](../surface.nxThemeRegistry/README.md), [surface.nxTransparencyModel](../surface.nxTransparencyModel/README.md).
- **Owner:** Neyvia / nxOsStore.
- **Files:** [web/src/neyvia/next/nxOsStore.js](../../web/src/neyvia/next/nxOsStore.js).
