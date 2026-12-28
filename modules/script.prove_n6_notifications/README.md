# prove_n6_notifications

Real service-worker handler (notification-worker.js, shared by both workers) in a confined event harness; no OS notification proof claimed.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sidebar.question.notifications`.
- **Dependencies:** [surface.nxNotificationReplyModel](../surface.nxNotificationReplyModel/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/prove_n6_notifications.mjs](../../scripts/prove_n6_notifications.mjs).
