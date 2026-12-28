# NxTodayCard

"Files changed today" (idea 59), inside Activity: what each chat changed today, with a scoped Undo for one change and for a chat's last ten minutes.

- **Public API:** `MainChatDayCards`, `NxTodayCard`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track.today-cost`, `track.undo-recovery`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxSidebarParts](../surface.NxSidebarParts/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.nxChangesApi](../surface.nxChangesApi/README.md), [surface.nxDashboardModel](../surface.nxDashboardModel/README.md), [surface.nxFolderWords](../surface.nxFolderWords/README.md), [surface.nxLineWords](../surface.nxLineWords/README.md), [surface.nxMissionsModel](../surface.nxMissionsModel/README.md), [surface.nxModelLabel](../surface.nxModelLabel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxReports](../surface.nxReports/README.md), [surface.nxWhen](../surface.nxWhen/README.md).
- **Owner:** Neyvia / NxTodayCard.
- **Files:** [web/src/neyvia/next/NxTodayCard.jsx](../../web/src/neyvia/next/NxTodayCard.jsx).
