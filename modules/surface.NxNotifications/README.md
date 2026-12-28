# NxNotifications

The bell answers one question: did anything happen that I should look at?

- **Public API:** `NxNotificationBell`, `useNeedsYouQuestions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [proofs.cl](../../manuals/cl/proofs.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `attention.inbox.current`, `attention.mission.review-before-done`, `nightshift.truth.headless-ui`, `notify.centre`, `notify.settings`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.nxNeedsYou](../surface.nxNeedsYou/README.md), [surface.nxNotificationPolicy](../surface.nxNotificationPolicy/README.md), [surface.nxNotifications](../surface.NxNotifications/README.md), [surface.nxNotificationsModel](../surface.nxNotificationsModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxOverviewPresentation](../surface.nxOverviewPresentation/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSidebarRows](../surface.nxSidebarRows/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxTaskAttention](../surface.nxTaskAttention/README.md).
- **Owner:** Neyvia / NxNotifications.
- **Files:** [web/src/neyvia/next/NxNotifications.jsx](../../web/src/neyvia/next/NxNotifications.jsx).

# nxNotifications

Styles nxNotifications with Neyvia's shared theme tokens.

- **Public API:** `NOTIFICATION_KINDS`, `chatOf`, `getNotifications`, `openAttention`, `receiveAttention`, `setShownChat`, `startNotifications`, `syncAttention`, `useNotifications`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `attention.inbox.current`, `attention.mission.review-before-done`, `attention.run.names-chat`, `notify.catchup`, `notify.hidden`, `notify.permission`, `notify.settings`, `settings.pending-service`.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxLineWords](../surface.nxLineWords/README.md), [surface.nxNotificationDelivery](../surface.nxNotificationDelivery/README.md), [surface.nxNotificationPolicy](../surface.nxNotificationPolicy/README.md), [surface.nxNotificationsModel](../surface.nxNotificationsModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxReports](../surface.nxReports/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSummaryCadence](../surface.nxSummaryCadence/README.md).
- **Owner:** Neyvia / nxNotifications.
- **Files:** [web/src/neyvia/next/nxNotifications.css](../../web/src/neyvia/next/nxNotifications.css), [web/src/neyvia/next/nxNotifications.js](../../web/src/neyvia/next/nxNotifications.js).
