# nxSidebarModel

Sidebar grouping and cleanup rules (plan 07 §4).

- **Public API:** `CLI_BRANCH`, `DEFAULT_CLEANUP`, `OLDER_PROJECT_DAYS`, `agentStatus`, `agentSummary`, `basename`, `buildTree`, `childChatIds`, `cliBranch`, `isNeedsYou`, `kindOf`, `knownProjectFor`, `knownRoots`, `leafState`, `looseFolderName`, `orderAgents`, `placeSession`, `restoreHistoryObservation`, `shouldOfferTidy`, `splitOlderProjects`, `staleCandidates`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.sidebar.render-scales`, `proofs-e.shell.agentSummary`, `proofs-e.shell.buildTree`, `proofs-e.shell.kindOf`, `proofs-e.shell.placeSession`, `proofs-e.shell.shouldOfferTidy`, `proofs-e.shell.staleCandidates`, `sessions.projectless.grouping`.
- **Dependencies:** [surface.nxLiveWorkModel](../surface.nxLiveWorkModel/README.md), [surface.nxProofsEShellContracts](../surface.nxProofsEShellContracts/README.md), [surface.nxSummaryMeaning](../surface.nxSummaryMeaning/README.md).
- **Owner:** Neyvia / nxSidebarModel.
- **Files:** [web/src/neyvia/next/nxSidebarModel.js](../../web/src/neyvia/next/nxSidebarModel.js).
