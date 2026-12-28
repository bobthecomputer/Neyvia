# NxPanes

Each pane's code arrives when it is first opened (or early, from nxPreloadScreens), so the first screen pays for none of them.

- **Public API:** `PRELOAD_PANES`, `PaneView`, `StagePane`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxAgentsOverview](../surface.NxAgentsOverview/README.md), [surface.NxArtifactPane](../surface.NxArtifactPane/README.md), [surface.NxBrowserStage](../surface.NxBrowserStage/README.md), [surface.NxBuilder](../surface.NxBuilder/README.md), [surface.NxFilePane](../surface.NxFilePane/README.md), [surface.NxLivePreview](../surface.NxLivePreview/README.md), [surface.NxMainChat](../surface.NxMainChat/README.md), [surface.NxOutputs](../surface.NxOutputs/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxPaneNote](../surface.NxPaneNote/README.md), [surface.NxPaneObserver](../surface.NxPaneObserver/README.md), [surface.NxPerception](../surface.NxPerception/README.md), [surface.NxPreviewPane](../surface.NxPreviewPane/README.md), [surface.NxQuestionPane](../surface.NxQuestionPane/README.md), [surface.NxRemote](../surface.NxRemote/README.md), [surface.NxReplay](../surface.NxReplay/README.md), [surface.NxRunDeck](../surface.NxRunDeck/README.md), [surface.NxSessionsPane](../surface.NxSessionsPane/README.md), [surface.NxSettings](../surface.NxSettings/README.md), [surface.NxTeamPane](../surface.NxTeamPane/README.md), [surface.NxTerminalPane](../surface.NxTerminalPane/README.md), [surface.NxThread](../surface.NxThread/README.md), [surface.NxUndoPane](../surface.NxUndoPane/README.md), [surface.NxWork](../surface.NxWork/README.md), [surface.NxWorkspaceDiff](../surface.NxWorkspaceDiff/README.md), [surface.NxWorkspacePanel](../surface.NxWorkspacePanel/README.md), [surface.agentview.NxAgentView](../surface.agentview.NxAgentView/README.md), [surface.nxLazyScreen](../surface.nxLazyScreen/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxShellLauncher](../surface.nxShellLauncher/README.md).
- **Owner:** Neyvia / NxPanes.
- **Files:** [web/src/neyvia/next/NxPanes.jsx](../../web/src/neyvia/next/NxPanes.jsx).

# nxPanes

File, artifact, terminal and runtime panes (pane.show).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [updates.cl](../../manuals/cl/updates.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `selfcheck.fix-button`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / updates.
- **Files:** [web/src/neyvia/next/nxPanes.css](../../web/src/neyvia/next/nxPanes.css).
